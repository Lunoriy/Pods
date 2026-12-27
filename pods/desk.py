"""The other way round: this computer on the iPhone, as a web page with a live picture, touch, keyboard and power buttons.

The secret stands behind the # of the address, so it never travels over the network. Both sides sign every message with it,
the connection details included. Picture and input then run through WebRTC, which is encrypted.
"""
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import sys

import gi
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib  # noqa: E402

from .phone import lan_address  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
PORT = 47820
MUTTER = "org.gnome.Mutter."
LOGIN = ("org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager")
POWER = {"off": "PowerOff", "restart": "Reboot", "sleep": "Suspend"}
BUTTONS = {0: 272, 1: 273, 2: 274}         # left, right, middle as in linux/input-event-codes.h
KEYS = {"Escape": 0xff1b, "Tab": 0xff09, "Enter": 0xff0d, "Backspace": 0xff08, "Delete": 0xffff, "Left": 0xff51, "Up": 0xff52,
        "Right": 0xff53, "Down": 0xff54, "Home": 0xff50, "End": 0xff57, "PageUp": 0xff55, "PageDown": 0xff56,
        "Super": 0xffeb, **{f"F{i}": 0xffbd + i for i in range(1, 13)}}
MODS = {"ctrl": 0xffe3, "alt": 0xffe9, "shift": 0xffe1, "super": 0xffeb}


def say(*what):
    print("desk:", *what, file=sys.stderr, flush=True)


def keysym(char):
    if char in "\n\r":
        return KEYS["Enter"]
    if char == "\t":
        return KEYS["Tab"]
    code = ord(char)
    if code < 32 or 127 <= code < 160:
        return None
    return Gdk.unicode_to_keyval(code)


class Screen:
    """Picture and input of one monitor, straight from GNOME."""

    def __init__(self, bus, connector, on_node, on_closed):
        self.bus, self.on_closed, self.session, self.size, self.subs, self.down = bus, on_closed, None, (1, 1), [], set()
        self.session = self._call("RemoteDesktop", "/org/gnome/Mutter/RemoteDesktop", "RemoteDesktop", "CreateSession")[0]
        try:
            ident = self._get("RemoteDesktop", self.session, "RemoteDesktop.Session", "SessionId")
            cast = self._call("ScreenCast", "/org/gnome/Mutter/ScreenCast", "ScreenCast", "CreateSession", GLib.Variant(
                "(a{sv})", ({"remote-desktop-session-id": GLib.Variant("s", ident)},)))[0]
            self.stream = self._call("ScreenCast", cast, "ScreenCast.Session", "RecordMonitor", GLib.Variant(
                "(sa{sv})", (connector, {"cursor-mode": GLib.Variant("u", 1)})))[0]
            self.size = self._get("ScreenCast", self.stream, "ScreenCast.Stream", "Parameters").get("size", (1, 1))
            self._on("ScreenCast", self.stream, "ScreenCast.Stream", "PipeWireStreamAdded", lambda args: on_node(args[0]))
            self._on("RemoteDesktop", self.session, "RemoteDesktop.Session", "Closed", lambda _a: self._gone())
            self._call("RemoteDesktop", self.session, "RemoteDesktop.Session", "Start")
        except GLib.Error:
            self.stop()
            raise

    def _call(self, name, path, interface, method, args=None):
        return self.bus.call_sync(MUTTER + name, path, MUTTER + interface, method, args, None, 0, 4000, None).unpack()

    def _get(self, name, path, interface, prop):
        return self.bus.call_sync(MUTTER + name, path, "org.freedesktop.DBus.Properties", "Get",
                                  GLib.Variant("(ss)", (MUTTER + interface, prop)), None, 0, 4000, None).unpack()[0]

    def _on(self, name, path, interface, signal, fn):
        self.subs.append(self.bus.signal_subscribe(MUTTER + name, MUTTER + interface, signal, path, None, 0,
                                                   lambda *a: fn(a[5].unpack())))

    def _gone(self):
        self.session = None
        self.stop()
        self.on_closed()

    def stop(self):
        for sub in self.subs:
            self.bus.signal_unsubscribe(sub)
        self.subs = []
        if self.session:
            for button in list(self.down):
                self.button(button, False)
            self._send("Stop")
            self.session = None

    def _send(self, method, kind=None, *args):
        """Without waiting for the answer. D-Bus keeps the order."""
        if self.session:
            self.bus.call(MUTTER + "RemoteDesktop", self.session, MUTTER + "RemoteDesktop.Session", method,
                          GLib.Variant(kind, args) if kind else None, None, 0, -1, None, None)

    def move(self, x, y):
        w, h = self.size
        self._send("NotifyPointerMotionAbsolute", "(sdd)", self.stream, min(max(x, 0), 1) * (w - 1), min(max(y, 0), 1) * (h - 1))

    def button(self, button, down):
        (self.down.add if down else self.down.discard)(button)
        self._send("NotifyPointerButton", "(ib)", BUTTONS[button], down)

    def scroll(self, dx, dy, end):
        self._send("NotifyPointerAxis", "(ddu)", dx, dy, 4 | bool(end))        # 4: from a finger, 1: finished

    def press(self, sym, mods=()):
        for m in mods:
            self._send("NotifyKeyboardKeysym", "(ub)", MODS[m], True)
        self._send("NotifyKeyboardKeysym", "(ub)", sym, True)
        self._send("NotifyKeyboardKeysym", "(ub)", sym, False)
        for m in reversed(mods):
            self._send("NotifyKeyboardKeysym", "(ub)", MODS[m], False)

    def handle(self, text):
        """One message from the page. Anything odd is dropped."""
        try:
            kind, *a = json.loads(text)
            if kind == "m" and all(math.isfinite(v) for v in a):
                self.move(float(a[0]), float(a[1]))
            elif kind == "b" and a[0] in BUTTONS:
                self.button(a[0], bool(a[1]))
            elif kind == "s" and all(math.isfinite(v) and abs(v) < 5000 for v in a[:2]):
                self.scroll(float(a[0]), float(a[1]), a[2])
            elif kind == "t" and isinstance(a[0], str):
                for sym in filter(None, map(keysym, a[0][:4000])):
                    self.press(sym)
            elif kind == "k":
                sym = KEYS.get(a[0]) or (keysym(a[0]) if len(a[0]) == 1 else None)
                if sym:
                    self.press(sym, [m for m in a[1] if m in MODS])
        except (ValueError, TypeError, IndexError, OverflowError, AttributeError):
            pass


class Picture:
    """Sends the picture of a Screen through WebRTC and receives input on the same connection."""

    def __init__(self, node, address, on_offer, on_input, on_lost):
        for name in ("Gst", "GstWebRTC", "GstSdp"):
            gi.require_version(name, "1.0")
        from gi.repository import Gst, GstSdp, GstWebRTC
        Gst.init(None)
        self.Gst, self.Sdp, self.Rtc = Gst, GstSdp, GstWebRTC
        self.address, self.on_offer, self.on_lost, self.asked, self.sent = address, on_offer, on_lost, False, False
        self.pipe = Gst.parse_launch(
            f"pipewiresrc path={node} do-timestamp=true keepalive-time=500 ! video/x-raw,max-framerate=60/1 "
            "! queue leaky=downstream max-size-buffers=1 max-size-time=0 max-size-bytes=0 "
            "! videoconvertscale n-threads=4 ! video/x-raw,width=[160,2560],height=[64,1600],pixel-aspect-ratio=1/1 "
            f"! {self.encoder()} ! video/x-h264,profile=constrained-baseline ! h264parse "
            "! rtph264pay config-interval=-1 aggregate-mode=zero-latency pt=96 "
            "! capsfilter name=out caps=application/x-rtp,media=video,encoding-name=H264,payload=96 "
            "! webrtcbin name=rtc bundle-policy=max-bundle")
        self.rtc = self.pipe.get_by_name("rtc")
        way = self.rtc.emit("get-transceiver", 0)
        if way:
            way.set_property("direction", GstWebRTC.WebRTCRTPTransceiverDirection.SENDONLY)
            way.set_property("do-nack", True)
        self.rtc.connect("notify::ice-gathering-state", lambda *_: self._gathered())
        self.rtc.connect("notify::connection-state", lambda *_: self._connection())
        self.pipe.get_by_name("out").get_static_pad("src").connect("notify::caps", lambda *_: self._ask())
        bus = self.pipe.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", self._error)
        self.pipe.set_state(Gst.State.READY)
        self.channel = self.rtc.emit("create-data-channel", "input", None)
        self.channel.connect("on-message-string", lambda _c, text: on_input(text))
        self.pipe.set_state(Gst.State.PLAYING)

    def encoder(self):
        if self.Gst.ElementFactory.find("nvh264enc"):
            return "nvh264enc preset=p3 tune=ultra-low-latency zerolatency=true rc-mode=cbr bitrate=14000 gop-size=-1"
        return "x264enc tune=zerolatency speed-preset=veryfast bitrate=9000 key-int-max=600"

    def _error(self, _bus, message):
        say(message.parse_error()[0].message)
        self.on_lost()

    def _connection(self):
        state = self.rtc.get_property("connection-state")
        say("connection", state.value_nick)
        if state in (self.Rtc.WebRTCPeerConnectionState.FAILED, self.Rtc.WebRTCPeerConnectionState.CLOSED):
            GLib.idle_add(lambda: self.on_lost() and False)

    def _ask(self):
        """The offer has to wait until the encoder has told its format."""
        if self.asked or not self.pipe.get_by_name("out").get_static_pad("src").get_current_caps():
            return
        self.asked = True
        GLib.idle_add(lambda: self.rtc.emit("create-offer", None, self.Gst.Promise.new_with_change_func(self._offered)) and False)

    def _offered(self, promise):
        promise.wait()
        reply = promise.get_reply()             # owns the offer: without this name, it would be freed too early
        offer = reply.get_value("offer")
        self.rtc.emit("set-local-description", offer, self.Gst.Promise.new())
        del offer, reply

    def _gathered(self):
        if self.rtc.get_property("ice-gathering-state") == self.Rtc.WebRTCICEGatheringState.COMPLETE and not self.sent:
            self.sent = True
            GLib.idle_add(self._send_offer)

    def _send_offer(self):
        mine = self.rtc.get_property("local-description")       # has to outlive its text
        text = mine.sdp.as_text()
        del mine
        self.on_offer(self._tidy(text))
        return False

    def _tidy(self, sdp):
        """Only the address in the local network, and a profile name every iPhone accepts."""
        lines = [line for line in sdp.splitlines() if not line.startswith("a=candidate:") or line.split()[4] == self.address]
        return re.sub(r"profile-level-id=\w+", "profile-level-id=42e01f", "\r\n".join(lines) + "\r\n")

    def answer(self, sdp):
        ok, message = self.Sdp.SDPMessage.new_from_text(sdp)
        if ok == self.Sdp.SDPResult.OK:
            theirs = self.Rtc.WebRTCSessionDescription.new(self.Rtc.WebRTCSDPType.ANSWER, message)
            self.rtc.emit("set-remote-description", theirs, self.Gst.Promise.new())

    def stop(self):
        self.pipe.get_bus().remove_signal_watch()
        self.pipe.set_state(self.Gst.State.NULL)


class Guest:
    """One web page. Until its first signed message it is told nothing but a random number."""

    def __init__(self, desk, socket):
        self.desk, self.socket, self.nonce, self.theirs = desk, socket, secrets.token_hex(16), None
        self.got = self.sent = 0
        self.screen = self.picture = None
        socket.connect("message", self._message)
        socket.connect("closed", lambda _s: desk.left(self))
        socket.send_text(json.dumps({"nonce": self.nonce}))
        self.timer = GLib.timeout_add_seconds(10, self._too_late)

    def _too_late(self):
        self.timer = 0
        self.close()
        return False

    def _mac(self, way, number, body):
        text = "\n".join((way, self.nonce, self.theirs, str(number), body))
        return hmac.new(self.desk.key.encode(), text.encode(), hashlib.sha256).hexdigest()

    def tell(self, **body):
        if self.socket.get_state().value_nick != "open":
            return
        text, self.sent = json.dumps(body), self.sent + 1
        self.socket.send_text(json.dumps({"body": text, "mac": self._mac("pc", self.sent, text)}))

    def _message(self, _socket, _kind, data):
        try:
            message = json.loads(data.get_data())
            body, mac = message["body"], message["mac"]
            if self.theirs is None:
                self.theirs = str(message["nonce"])
            good = hmac.compare_digest(self._mac("phone", self.got + 1, body).encode(), mac.encode())
            order = json.loads(body)
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.close()
        if not good:
            return self.close(4001, "code")
        self.got += 1
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
            self.desk.enter(self)
        self._do(order)

    def _do(self, order):
        what = order.get("do")
        if what == "view":
            self.view(order.get("monitor"))
        elif what == "answer" and self.picture:
            self.picture.answer(str(order.get("sdp")))
        elif what == "power":
            self.desk.power(order.get("way"), lambda error: self.tell(say=error) if error else self.tell(done=order.get("way")))

    def view(self, monitor):
        self.hide()
        try:
            names = [name for name, _title in self.desk.monitors()]
            if not names:
                return self.tell(blind="No screen is connected to this computer.")
            chosen = monitor if monitor in names else names[0]
            self.screen = Screen(self.desk.session_bus(), chosen, self._node, self._blind)
            self.tell(monitors=self.desk.monitors(), monitor=chosen, name=GLib.get_host_name())
        except GLib.Error as e:
            say(e.message)
            self.tell(name=GLib.get_host_name(), blind="The screen is not available right now.")

    def _node(self, node):
        screen = self.screen
        try:
            self.picture = Picture(node, self.desk.address, lambda sdp: self.tell(offer=sdp), screen.handle, self._blind)
        except (GLib.Error, AttributeError, TypeError) as e:
            say(e)
            self._blind()

    def _blind(self):
        self.hide()
        self.tell(blind="The picture has stopped.")

    def hide(self):
        picture, self.picture, screen, self.screen = self.picture, None, self.screen, None
        if picture:
            picture.stop()
        if screen:
            screen.stop()

    def close(self, code=1000, why=None):
        self.hide()
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        if self.socket.get_state().value_nick == "open":
            self.socket.close(code, why)


class Desk:
    """States: off, offline (no network), waiting, live"""

    def __init__(self, settings, on_change=lambda: None, on_guest=lambda: None, address=None, port=PORT):
        self.settings, self.on_change, self.on_guest, self.fixed, self.port = settings, on_change, on_guest, address, port
        self.server, self.address, self.guest, self.timer, self.guests, self.bus = None, None, None, 0, set(), None

    @property
    def key(self):
        if not self.settings["desk_key"]:
            self.settings.put("desk_key", secrets.token_urlsafe(16))
        return self.settings["desk_key"]

    @property
    def state(self):
        return "off" if not self.timer else "live" if self.guest else "waiting" if self.server else "offline"

    @property
    def url(self):
        return f"http://{self.address}:{self.port}/#{self.key}" if self.server else None

    def start(self):
        if not self.timer:
            self.timer = GLib.timeout_add_seconds(15, self._look)
            self._look()

    def stop(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self._close()
        self.on_change()

    def renew(self):
        """A new secret. Every page opened with the old one is locked out."""
        self.settings.put("desk_key", "")
        for guest in list(self.guests):
            guest.close(4001, "code")
        self.on_change()

    def _look(self):
        """Follows the network: later at start, and to a new address."""
        address = self.fixed or lan_address()
        if address != self.address or address and not self.server:
            self._close()
            if address:
                self._listen(address)
            self.on_change()
        return True

    def _listen(self, address):
        gi.require_version("Soup", "3.0")
        from gi.repository import Soup
        server = Soup.Server()
        server.add_handler("/", self._page)
        server.add_websocket_handler("/ws", None, None, lambda _s, _m, _p, socket: self.guests.add(Guest(self, socket)))
        try:
            server.listen(Gio.InetSocketAddress.new_from_string(address, self.port), 0)
        except GLib.Error as e:
            return say(e.message)
        self.server, self.address = server, address

    def _close(self):
        for guest in list(self.guests):
            guest.close()
        self.guests, self.guest = set(), None
        if self.server:
            self.server.disconnect()
        self.server = self.address = None

    def _page(self, _server, message, path, _query):
        from gi.repository import Soup
        file = {"/": ("desk.html", "text/html; charset=utf-8"), "/icon.png": ("icon.png", "image/png")}.get(path)
        head = message.get_response_headers()
        for k, v in (("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"), ("X-Content-Type-Options", "nosniff"),
                     ("X-Frame-Options", "DENY")):
            head.replace(k, v)
        if not file or message.get_method() != "GET":
            return message.set_status(404, None)
        with open(os.path.join(HERE, "assets", file[0]), "rb") as f:
            message.set_status(200, None)
            message.set_response(file[1], Soup.MemoryUse.COPY, f.read())

    # -- the pages
    def enter(self, guest):
        """One at a time, the newest wins."""
        old, self.guest = self.guest, guest
        if old and old is not guest:
            old.close(4002, "other")
        self.on_guest()
        self.on_change()

    def left(self, guest):
        guest.close()
        self.guests.discard(guest)
        if self.guest is guest:
            self.guest = None
            self.on_change()

    # -- the computer
    def session_bus(self):
        self.bus = self.bus or Gio.bus_get_sync(Gio.BusType.SESSION, None)
        return self.bus

    def monitors(self):
        """[(connector, name)], the main one first"""
        state = self.session_bus().call_sync(MUTTER + "DisplayConfig", "/org/gnome/Mutter/DisplayConfig", MUTTER + "DisplayConfig",
                                             "GetCurrentState", None, None, 0, 4000, None).unpack()
        names = {m[0][0]: m[2].get("display-name") or m[0][2] for m in state[1]}
        return [(m[0], names.get(m[0], m[0])) for logical in sorted(state[2], key=lambda one: not one[4]) for m in logical[5][:1]]

    def power(self, way, done):
        """done(error text or None)"""
        def finished(bus, result):
            try:
                bus.call_finish(result)
                done(None)
            except GLib.Error as e:
                Gio.DBusError.strip_remote_error(e)
                say(e.message)
                done(e.message)
        try:
            if way == "lock":
                self.session_bus().call("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver", "org.gnome.ScreenSaver", "Lock",
                                        None, None, 0, 8000, None, finished)
            elif way in POWER:
                Gio.bus_get_sync(Gio.BusType.SYSTEM, None).call(*LOGIN, POWER[way], GLib.Variant("(b)", (False,)), None, 0,
                                                                8000, None, finished)
        except GLib.Error as e:
            done(e.message)
