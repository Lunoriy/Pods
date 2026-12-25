"""The iPhone without AirPlay and Bluetooth: Apple's developer services deliver the screen and take real touches.

Needs iOS 27, Developer Mode and the package pymobiledevice3, which lives in a folder of its own. direct_helper.py does the
talking, this side shows the pictures and has the same methods as remote.Remote, so that remote.Hand can steer both.
"""
import json
import os
import socket
import subprocess
import sys
import threading

from gi.repository import Gdk, GLib, GObject, Graphene

from .remote import KEYMAP, MODIFIERS

HERE = os.path.dirname(os.path.abspath(__file__))
JSON, KEY, PICTURE, SOUND = range(4)
GRAY = bytes(range(121, 136))
FULL = 65535
CODEC = "video/x-h265,stream-format=byte-stream,alignment=au"


def gst():
    import gi
    gi.require_version("Gst", "1.0")
    gi.require_version("GstVideo", "1.0")
    from gi.repository import Gst
    Gst.init(None)
    return Gst


def python():
    return os.path.join(GLib.get_user_data_dir(), "pods-airpods", "direct", "bin", "python")


def filled(row, width, height):
    """Under load the iPhone draws its screen smaller into the top left corner and fills up with gray, for some pictures.
    row(y) gives the brightness of a line. Returns the part of width and height that is in use."""
    rows = [height * (2 * i + 1) // 64 for i in range(32)]
    wide = [len(row(y).rstrip(GRAY)) for y in rows]
    if max(wide[-3:]) > width * .02:        # nearly always: there is something at the lower edge
        return 1, 1
    used = [i for i, w in enumerate(wide) if w > width * .02]
    if not used:
        return 1, 1
    low, high = rows[used[-1]], rows[used[-1] + 1]
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (middle, high) if len(row(middle).rstrip(GRAY)) > width * .02 else (low, middle)
    lengths = sorted(wide[i] for i in used)
    w, h = lengths[len(lengths) * 4 // 5] / width, high / height
    return (w, h) if .2 < w < .92 and .2 < h < .92 else (1, 1)


class Picture(GObject.Object, Gdk.Paintable):
    """Shows only the used part of the pictures, upright."""

    def __init__(self, inner):
        super().__init__()
        self.inner, self.part, self.content, self.rotation = inner, (1, 1), (1, 1), 0
        inner.connect("invalidate-contents", lambda *_: self.invalidate_contents())
        inner.connect("invalidate-size", lambda *_: self.invalidate_size())

    def fit(self, shape, rotation):
        """shape: size of the display. Pictures are padded to multiples of 16."""
        self.shape, self.rotation = shape, rotation
        self.invalidate_size()

    shape = None

    def _size(self):
        w, h = self.inner.get_intrinsic_width(), self.inner.get_intrinsic_height()
        if self.shape and w > 1 and h > 1:
            sw, sh = self.shape if (self.shape[0] > self.shape[1]) == (w > h) else self.shape[::-1]
            scale = min(1, w / sw)
            return min(w, round(sw * scale)), min(h, round(sh * scale))
        return w, h

    @property
    def turned(self):
        """Quarter turns clockwise. Pictures that already come in the other format are upright."""
        if not self.shape or (self.shape[0] > self.shape[1]) != (self.inner.get_intrinsic_width() > self.inner.get_intrinsic_height()):
            return 0
        return self.rotation // 90 % 4

    def native(self, x, y):
        """Position on the upright picture -> position on the iPhone's display, 0…1"""
        x, y = min(1, max(0, x)), min(1, max(0, y))
        return ((x, y), (y, 1 - x), (1 - x, 1 - y), (1 - y, x))[self.turned]

    def do_get_intrinsic_width(self):
        return self._size()[self.turned % 2]

    def do_get_intrinsic_height(self):
        return self._size()[1 - self.turned % 2]

    def do_snapshot(self, snapshot, width, height):
        turned, (w, h) = self.turned, self._size()
        iw, ih = self.inner.get_intrinsic_width(), self.inner.get_intrinsic_height()
        if w < 1 or h < 1 or iw < 1 or ih < 1:
            return
        part = self.part if self.part != (1, 1) else (w / iw, h / ih)
        a, b = (height, width) if turned % 2 else (width, height)
        snapshot.save()
        snapshot.translate(Graphene.Point().init(width / 2, height / 2))
        snapshot.rotate(90 * turned)
        snapshot.translate(Graphene.Point().init(-a / 2, -b / 2))
        snapshot.push_clip(Graphene.Rect().init(0, 0, a, b))
        self.inner.snapshot(snapshot, a / part[0], b / part[1])
        snapshot.pop()
        snapshot.restore()


class Direct:
    """States: off, missing (no package), nophone, replug, trust, devmode, files, locked, busy, old, preparing, failed,
    stream (connected, no picture yet), live"""

    phase, size, nimble = "holding", (390, 844), True       # for Hand: touches need no preparation

    def __init__(self, on_change):
        self.on_change, self.state, self.name, self.text = on_change, "off", "iPhone", ""
        self.paintable = self.pipeline = self.src = self.sound = None
        self.proc = self.old = self.sock = None
        self.timer, self.decoder, self.backlog, self.lock = 0, 0, [], threading.Lock()
        self.shape, self.rotation, self.cable, self.silent = None, 0, False, False
        self.focus = None                   # Do Not Disturb, unknown until it changes for the first time
        self.fingers, self.spot, self.pressed, self.modifiers, self.typing = 0, (0, 0), [], 0, False
        self.version, self.again, self.volume, self.muted = "", False, 1.0, False

    @property
    def on(self):
        return self.state in ("stream", "live")

    def _set(self, state):
        if state != self.state:
            self.state = state
            self.on_change()

    # -- the helper
    def command(self, fd):
        return [python(), "-I", os.path.join(HERE, "direct_helper.py"), str(fd)]

    def start(self):
        if self.sock or self.timer:
            return
        if not os.path.exists(self.command(0)[0]):
            return self._set("missing")
        if self.old and self.old.poll() is None:            # still saying goodbye to the iPhone
            self.timer = GLib.timeout_add(150, self._again)
            return
        gst()                               # here, two threads must not do it at the same time
        mine, theirs = socket.socketpair()
        try:
            self.proc = subprocess.Popen(self.command(theirs.fileno()), stdin=subprocess.DEVNULL, pass_fds=[theirs.fileno()])
        except OSError:
            mine.close()
            return self._set("missing")
        finally:
            theirs.close()
        self.sock = mine
        threading.Thread(target=self._listen, args=(mine,), daemon=True).start()
        self._set("nophone")

    def _again(self):
        self.timer = 0
        self.start()
        return False

    def stop(self, quiet=False):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        sock, self.sock = self.sock, None
        if sock:
            sock.shutdown(socket.SHUT_RDWR)                 # the helper ends when nobody listens any more
            sock.close()
            self.old, self.proc = self.proc, None
            GLib.timeout_add_seconds(20, self._make_sure, self.old)
        self._drop()
        self.again = False
        if not quiet:
            self._set("off")

    @staticmethod
    def _make_sure(proc):
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        return False

    def send(self, **what):
        if self.sock:
            try:
                self.sock.sendall(json.dumps(what).encode() + b"\n")
            except OSError:
                pass

    def _listen(self, sock):
        try:
            with sock.makefile("rb") as stream:
                while len(head := stream.read(5)) == 5:
                    data = stream.read(int.from_bytes(head[:4], "big"))
                    if head[4] == JSON:
                        GLib.idle_add(self._told, sock, json.loads(data))
                    elif sock is self.sock:
                        self._push(head[4], data)
        except (OSError, ValueError):
            pass
        GLib.idle_add(self._ended, sock)

    def _ended(self, sock):
        if sock is self.sock:               # it stopped by itself
            again, text = self.again, self.text
            self.stop(quiet=again)
            if again:                       # after a lost connection, begin afresh
                self.timer = GLib.timeout_add(300, self._again)
            else:
                self.text = text
                self._set("failed")

    def _told(self, sock, what):
        if sock is not self.sock:
            return
        if "state" in what:
            state, self.text = what["state"], what.get("text", "")
            self.version, self.again = what.get("version", ""), what.get("again", False)
            if state == "stream":
                self.name, self.cable = what["name"], what["cable"]
                self._build()
            else:
                self._drop()
            if self.state == state:
                self.on_change()
            self._set(state)
        if "shape" in what:
            self.shape, self.rotation = what["shape"], what["rotation"]
            if self.paintable:
                self.paintable.fit(self.shape, self.rotation)
        if "silent" in what:
            self.silent = what["silent"]
            self.on_change()
        if "focus" in what:
            self.focus = what["focus"]
            self.on_change()

    # -- pictures and sound
    @staticmethod
    def decoders():
        return [d for d in ("nvh265dec", "vah265dec", "avdec_h265") if gst().ElementFactory.find(d)]

    def _build(self):
        Gst = gst()
        self._drop(keep=True)
        found = self.decoders()
        if not found:
            self.text = "A decoder for HEVC is missing: sudo pacman -S gst-libav gst-plugins-bad"
            return self._set("failed")
        try:
            self.pipeline = Gst.parse_launch(
                f"appsrc name=in is-live=true format=time do-timestamp=true caps={CODEC} ! h265parse ! "
                f"{found[self.decoder % len(found)]} ! video/x-raw ! queue name=q leaky=downstream max-size-buffers=2 "
                "max-size-time=0 max-size-bytes=0 ! videoconvert n-threads=2 ! gtk4paintablesink name=sink sync=false")
        except GLib.Error as e:
            self.text = e.message
            return self._set("failed")
        self.paintable = Picture(self.pipeline.get_by_name("sink").props.paintable)
        self.paintable.fit(self.shape, self.rotation)
        self.paintable.connect("invalidate-contents", self._shown)
        self.pipeline.get_by_name("q").get_static_pad("src").add_probe(Gst.PadProbeType.BUFFER, self._look, self.paintable)
        bus = self.pipeline.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", self._broken)
        self.pipeline.set_state(Gst.State.PLAYING)
        with self.lock:
            self.src = self.pipeline.get_by_name("in")
            for data in self.backlog:
                self.src.emit("push-buffer", Gst.Buffer.new_wrapped(data))
            self.backlog = []

    def _shown(self, *_):
        if self.state == "stream" and self.paintable.get_intrinsic_width() > 1:
            self._set("live")

    def _broken(self, _bus, message):
        """Another decoder may cope, and any needs a complete picture to begin with."""
        print("direct: decoder:", message.parse_error()[0].message, file=sys.stderr, flush=True)
        self.decoder += 1
        self._build()
        self._set("stream")
        self.on_change()
        self.send(refresh=1)

    def _push(self, kind, data):
        with self.lock:
            if kind == SOUND:
                if self.sound is None:
                    try:
                        self.sound = self._speaker()
                        self.loud(self.volume, self.muted)
                    except GLib.Error as e:     # the picture matters more
                        print("direct: no sound:", e.message, file=sys.stderr, flush=True)
                        self.sound = False
                if not self.sound:
                    return
                target = self.sound.get_by_name("in")
            else:
                target = self.src
                if target is None:          # the window is still building the pipeline
                    self.backlog = [data] if kind == KEY else self.backlog + [data] if self.backlog else []
                    return
            target.emit("push-buffer", gst().Buffer.new_wrapped(data))

    def loud(self, volume, muted):
        """How loud the iPhone sounds on this computer"""
        self.volume, self.muted = volume, muted
        if self.sound:
            out = self.sound.get_by_name("volume")
            out.props.volume, out.props.mute = volume ** 3, muted       # ears are not linear

    @staticmethod
    def _speaker():
        Gst = gst()
        line = Gst.parse_launch(
            "appsrc name=in is-live=true format=time do-timestamp=true caps=audio/x-raw,format=S16LE,rate=48000,channels=2,"
            "layout=interleaved ! queue leaky=downstream max-size-time=200000000 ! audioconvert ! audioresample ! "
            "volume name=volume ! autoaudiosink")
        line.set_state(Gst.State.PLAYING)
        return line

    @staticmethod
    def _look(pad, info, picture):
        """Runs for every picture, before it is shown."""
        from gi.repository import Gst, GstVideo
        caps, buffer = pad.get_current_caps(), info.get_buffer()
        video = GstVideo.VideoInfo.new_from_caps(caps) if caps else None
        if video and video.finfo.format in (GstVideo.VideoFormat.NV12, GstVideo.VideoFormat.I420):
            meta = GstVideo.buffer_get_video_meta(buffer)
            stride, offset = (meta.stride[0], meta.offset[0]) if meta else (video.stride[0], video.offset[0])
            picture.part = filled(lambda y: buffer.extract_dup(offset + y * stride, video.width), video.width, video.height)
        return Gst.PadProbeReturn.OK

    def _drop(self, keep=False):
        """keep: what has arrived already, and the sound"""
        with self.lock:
            pipeline, self.pipeline, self.src = self.pipeline, None, None
            sound = None
            if not keep:
                sound, self.sound, self.backlog = self.sound, None, []
        if pipeline:
            pipeline.get_bus().remove_signal_watch()
        for line in filter(None, (pipeline, sound)):
            line.set_state(gst().State.NULL)
        self.paintable = None
        self.fingers, self.pressed, self.modifiers, self.typing, self.silent, self.focus = 0, [], 0, False, False, None

    # -- touches, positions are fractions of the picture
    def _touch(self, down, move=False):
        if not self.paintable:
            return
        x, y = self.spot
        spots = [(x, y), (1 - x, 1 - y)][:self.fingers]
        self.send(touch=[[i, *(round(v * FULL) for v in self.paintable.native(*s)), down] for i, s in enumerate(spots)], move=move)

    def hover(self, x, y):
        pass

    def down(self, x, y, fingers=1):
        """With two fingers, the second one mirrors the first around the middle: pinch and turn."""
        self.up()
        if fingers > 1 and self.modifiers:      # Control only chose the gesture
            self.hold_modifiers(False, False, False)
            if self.typing:
                self._send_keys()
        self.fingers, self.spot = fingers, (min(1, max(0, x)), min(1, max(0, y)))
        self._touch(True)

    def move(self, x, y):
        spot = min(1, max(0, x)), min(1, max(0, y))
        if self.fingers and spot != self.spot:
            self.spot = spot
            self._touch(True, True)

    def up(self):
        if self.fingers:
            self._touch(False)
            self.fingers = 0

    # -- keys
    def key(self, code, pressed):
        """code: Linux key code. Returns whether the iPhone gets it."""
        if code in MODIFIERS:
            bit = MODIFIERS[code]
            self.modifiers = self.modifiers | bit if pressed else self.modifiers & ~bit
        elif code in KEYMAP:
            usage = KEYMAP[code]
            if pressed == (usage in self.pressed):
                return True                 # key repeat is up to the iPhone
            self.pressed.append(usage) if pressed else self.pressed.remove(usage)
            self.typing = True
        else:
            return False
        if self.typing:                     # a keyboard hides the one on the screen, Control alone should not
            self._send_keys()
        return True

    def hold_modifiers(self, control, shift, alt):
        """Catch up with keys that went down before this window got the keyboard."""
        for held, bits, usual in ((control, 0x88, 0x08), (shift, 0x22, 0x02), (alt, 0x44, 0x04)):
            if not held:
                self.modifiers &= ~bits
            elif not self.modifiers & bits:
                self.modifiers |= usual

    def _send_keys(self):
        self.send(keys=[0xE0 + i for i in range(8) if self.modifiers >> i & 1] + self.pressed)

    def release(self):
        """Lift everything, for example when the window loses the focus."""
        self.up()
        if self.pressed or self.modifiers:
            self.pressed, self.modifiers = [], 0
            if self.typing:
                self._send_keys()

    def home(self):
        self.button("home")

    def button(self, name):
        self.send(button=name)
