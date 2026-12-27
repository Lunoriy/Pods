"""State of all AirPods plus the automatic behaviour (ear detection, ducking, notifications)."""
import json
import os
import time

from gi.repository import GLib

from . import audio, models, protocol as p
from .head import Head
from .link import Link

DEFAULTS = {"look": "glass", "autopause": True, "duck": True, "notify": True, "background": True, "smart": False, "gestures": False, "card": True, "turn": 0, "other_way": False, "direct_turn": 0, "direct_files": False, "phone_volume": 1.0, "phone_muted": False,
            "selected": "", "desk": False, "desk_key": ""}


class Settings(dict):
    def __init__(self, path=None):
        super().__init__(DEFAULTS)
        self.path = path or os.path.join(GLib.get_user_config_dir(), "pods", "settings.json")
        try:
            with open(self.path) as f:
                self.update({k: v for k, v in json.load(f).items() if type(v) is type(DEFAULTS.get(k))})
        except (OSError, ValueError, AttributeError):
            pass

    def put(self, key, value):
        self[key] = value
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path + ".tmp", "w") as f:
            os.fchmod(f.fileno(), 0o600)            # holds the key for remote control
            json.dump(dict(self), f, indent=1)
        os.replace(self.path + ".tmp", self.path)


class Pod:
    def __init__(self, path, address, name, model):
        self.path, self.address, self.name, self.model = path, address, name, model
        self.connected = self.busy = False
        self.link, self.state = None, "off"       # off, opening, ready, failed, lost
        self.cells, self.controls, self.info = {}, {}, {}
        self.ear = self.primary = None
        self.sink = None
        self.seen = 0
        self.warned = set()
        self.trail = []             # (time, level) while discharging
        self.head = None

    def minutes_left(self):
        """Rough time until the weaker bud is empty, once enough was measured."""
        if len(self.trail) < 2:
            return None
        (t0, high), (t1, low) = self.trail[0], self.trail[-1]
        if high - low < 2 or t1 - t0 < 240:
            return None
        return round(low * (t1 - t0) / (high - low) / 60)

    @property
    def tracks_head(self):
        return self.model.adaptive or self.model.key == "4"

    @property
    def ready(self):
        return self.state == "ready"

    @property
    def mode(self):
        v = self.controls.get(p.MODE)
        return v[0] if v and v[0] in p.MODE_BIT else None

    def flag(self, ident):
        v = self.controls.get(ident)
        return None if not v or v[0] not in (1, 2) else v[0] == 1

    def value(self, ident, default=0):
        v = self.controls.get(ident)
        return v[0] if v else default

    def modes(self):
        if not self.model.anc:
            return []
        out = [p.TRANSPARENCY, p.ADAPTIVE, p.ANC] if self.model.adaptive else [p.TRANSPARENCY, p.ANC]
        if self.flag(p.ALLOW_OFF) is not False or self.mode == p.OFF:
            out.insert(0, p.OFF)
        return out

    def places(self):
        """{'left': 0/1/2, 'right': …} when it is known which bud is which."""
        if not self.ear:
            return {}
        a, b = self.ear
        if a == b:
            return {"left": a, "right": b}
        if self.primary:
            return {self.primary: a, "right" if self.primary == "left" else "left": b}
        return {}

    def lowest(self):
        return min((c.level for k, c in self.cells.items() if k != "case" and not c.stale), default=None)


class Store:
    def __init__(self, settings, backend=None, link=Link, players=None, media=None):
        self.settings, self.link_type = settings, link
        self.players = players or audio.Players()
        self.pods, self.watchers = {}, []
        self.scene, self.sleep_at, self._sleep = None, 0, 0
        self._was_playing, self._smart = False, 0
        self.on_gesture = lambda kind: None
        self.finding = None
        self.media = None
        self.media = (media or audio.Media)(self._media_changed)
        self.on_notify = self.on_error = lambda *a: None
        self.visible = False
        self.ducked = None
        self.wanted_mode = {}
        if backend is None:
            from .bluez import Bluez
            backend = Bluez
        self.bluez = None
        self.bluez = backend(self.sync, self.advert)
        self.sync()

    # -- plumbing
    def changed(self):
        for fn in self.watchers:
            fn()

    def current(self):
        pods = list(self.pods.values())
        for test in (lambda q: q.path == self.settings["selected"], lambda q: q.connected):
            for q in pods:
                if test(q):
                    return q
        return pods[0] if pods else None

    def active(self):
        """What shortcuts act on: connected AirPods, the selected ones first."""
        now = self.current()
        if now and now.connected:
            return now
        return next((q for q in self.pods.values() if q.connected), None)

    def sync(self):
        if not self.bluez:
            return
        found = self.bluez.airpods()
        for path in set(self.pods) - {f[0] for f in found}:
            self._drop(self.pods.pop(path))
        for path, d, model in found:
            pod = self.pods.get(path)
            if not pod:
                pod = self.pods[path] = Pod(path, d["Address"], "", model)
            pod.model = model
            pod.name = d.get("Alias") or d.get("Name") or model.name
            up = bool(d.get("Connected"))
            if up != pod.connected:
                pod.connected = up
                if up:
                    self.settings["selected"] = path     # follow the pair in use, saved on click only
                    self.open(pod)
                    self.scene = None
                else:
                    self._drop(pod)
        self._scan()
        self.changed()

    def _drop(self, pod):
        if pod.link:
            pod.link.close()
        pod.link, pod.state, pod.sink, pod.ear, pod.connected = None, "off", None, None, False
        pod.controls, pod.warned = {}, set()
        pod.trail, pod.head = [], None
        pod.cells = {k: p.Cell(c.level, False, True) for k, c in pod.cells.items()}
        self.players.paused.clear()
        self.ducked = None

    def _scan(self):
        self.bluez.scan(self.visible and bool(self.pods) and not any(q.connected or q.busy for q in self.pods.values()))

    def set_visible(self, on):
        self.visible = on
        self._scan()
        self.refresh_audio()

    def open(self, pod):
        if pod.link:
            pod.link.close()
        pod.state = "opening"
        pod.link = self.link_type(pod.address, lambda s, why: self._link_state(pod, s, why),
                                  lambda kind, value: self.event(pod, kind, value))

    def _link_state(self, pod, state, _why):
        pod.state = state
        if state == "ready":
            self.refresh_audio()
            pod.head = None
            self._track(pod)
        elif state == "lost" and pod.connected:
            GLib.timeout_add_seconds(3, lambda: pod.state == "lost" and pod.connected and self.open(pod) and False)
        self.changed()

    # -- incoming
    def advert(self, product, cells):
        model = models.BY_PRODUCT.get(product)
        mine = [q for q in self.pods.values() if q.model is model and not q.connected]
        if len(mine) == 1 and cells:
            mine[0].cells.update(cells)
            mine[0].seen = time.monotonic()
            self.changed()

    def event(self, pod, kind, value):
        if kind == "battery":
            first = not any(not c.stale and not c.rough for c in pod.cells.values())
            buds = [n for n, _ in value if n in ("left", "right")]
            pod.primary = buds[0] if buds else None
            for name, cell in value:
                old = pod.cells.get(name)
                if cell:
                    pod.cells[name] = cell
                elif old:
                    pod.cells[name] = p.Cell(old.level, False, True)
            self._trail(pod)
            self._battery_notes(pod, first)
        elif kind == "head":
            if pod.head:
                gesture = pod.head.feed(time.monotonic(), value)
                if gesture:
                    self.media.command("PlayPause" if gesture == "nod" else "Next")
                    self.on_gesture(gesture)
            return                      # arrives many times a second, the picture reads it by itself
        elif kind == "ear":
            before, pod.ear = pod.ear, value
            self._track(pod)
            if before and self.settings["autopause"] and pod.sink and pod.sink["default"]:
                was, now = before.count(p.IN_EAR), value.count(p.IN_EAR)
                if now < was:
                    self.players.pause()
                elif now > was:
                    self.players.resume()
        elif kind == "control":
            pod.controls[value[0]] = value[1]
            if value[0] == p.MODE:
                self.wanted_mode.pop(pod.path, None)
        elif kind == "speech":
            self._duck(pod, value)
        elif kind == "info":
            pod.info = value
        self.changed()

    def _battery_notes(self, pod, first):
        if not self.settings["notify"]:
            return
        label = {"left": "Left", "right": "Right", "case": "Case", "headset": "Battery"}
        text = " · ".join(f"{label[k]} {pod.cells[k].level} %" for k in label
                          if k in pod.cells and not pod.cells[k].stale)
        if first and text:
            self.on_notify("connected", f"{pod.name} connected", text)
        low = pod.lowest()
        if low is None:
            return
        for limit in (10, 20):
            if low <= limit and limit not in pod.warned:
                pod.warned.update({limit, 20})
                if not first or low <= 10:
                    self.on_notify("battery", f"{pod.name}: battery low", f"{low} % left")
                break
        if low > 25:
            pod.warned.clear()

    def _trail(self, pod):
        cells = [c for k, c in pod.cells.items() if k != "case" and not c.stale and not c.rough]
        level = min((c.level for c in cells), default=None)
        if level is None or any(c.charging for c in cells) or pod.trail and level > pod.trail[-1][1]:
            pod.trail = []
        elif not pod.trail or level < pod.trail[-1][1]:
            pod.trail = pod.trail[-11:] + [(time.monotonic(), level)]

    # -- head gestures
    def _track(self, pod):
        want = bool(self.settings["gestures"] and pod.tracks_head and pod.ready and pod.ear and p.IN_EAR in pod.ear)
        if want != bool(pod.head) and pod.link and pod.link.send(p.HEAD_START if want else p.HEAD_STOP):
            pod.head = Head() if want else None

    def set_gestures(self, on):
        self.settings.put("gestures", on)
        for pod in self.pods.values():
            if pod.ready:
                self._track(pod)
        self.changed()

    # -- music decides the mode
    def _media_changed(self):
        if self.media and self.media.playing != self._was_playing:
            self._was_playing = self.media.playing
            if self._smart:
                GLib.source_remove(self._smart)
            # a short gap between two songs must not switch anything
            self._smart = GLib.timeout_add(700 if self._was_playing else 4000, self._apply_smart)
        self.changed()

    def _apply_smart(self):
        self._smart = 0
        pod = self.active()
        if self.settings["smart"] and pod and pod.ready and pod.model.anc and pod.ear and p.IN_EAR in pod.ear:
            mode = p.ANC if self.media.playing else p.TRANSPARENCY
            if pod.mode != mode:
                self.set_mode(pod, mode)
        return False

    # -- scenes
    def start_scene(self, pod, name):
        """focus, out, talk or sleep. Volume only ever goes down. The same scene again ends it."""
        ended = self.scene == name
        self._end_sleep()
        self.scene = None if ended else name
        if not ended:
            mode = {"focus": p.ANC, "sleep": p.ANC, "talk": p.TRANSPARENCY,
                    "out": p.ADAPTIVE if pod.model.adaptive else p.TRANSPARENCY}[name]
            if pod.model.anc and pod.ready and pod.mode != mode:
                self.set_mode(pod, mode)
            if pod.model.adaptive and pod.ready and name in ("focus", "out"):
                self.control(pod, p.CONVERSATION, 1 if name == "out" else 2)
            limit = {"focus": 45, "sleep": 20}.get(name)
            if limit and pod.sink and pod.sink["volume"] > limit:
                self.set_volume(pod, limit)
            if name == "talk" and self.media.playing:
                self.media.command("Pause")
            if name == "sleep":
                self.sleep_at = time.monotonic() + 30 * 60
                self._sleep = GLib.timeout_add_seconds(30 * 60, self._asleep)
        self.changed()

    def _end_sleep(self):
        if self._sleep:
            GLib.source_remove(self._sleep)
        self._sleep, self.sleep_at = 0, 0

    def _asleep(self):
        self._sleep, self.sleep_at, self.scene = 0, 0, None
        if self.media.playing:
            self.media.command("Pause")
        self.changed()
        return False

    # -- find a bud by sound
    def find(self, pod, side):
        """Refuses while any bud may be in an ear: with one bud in use AirPods mix both channels into it."""
        if self.finding:
            return
        if not pod.connected or not pod.sink:
            self.on_error("Connect the AirPods to find them.")
        elif not pod.ear or p.IN_EAR in pod.ear:
            self.on_error("Der Suchton ist laut. Nimm zuerst beide AirPods aus den Ohren.")
        elif pod.places().get(side) == p.IN_CASE:
            self.on_error("This AirPod is in the case.")
        else:
            self.finding = side

            def done(_ok):
                self.finding = None
                self.refresh_audio()
                self.changed()
            audio.play_find(dict(pod.sink), side, done)
            self.changed()

    def _duck(self, pod, level):
        """Conversation Awareness: 1/2 speech starts, 3 and up it ends."""
        if level in (1, 2) and not self.ducked and self.settings["duck"] and pod.sink:
            self.ducked = (pod.sink["name"], pod.sink["volume"])
            audio.set_volume(pod.sink["name"], max(10, pod.sink["volume"] * .35))
        elif level > 2 and self.ducked:
            audio.set_volume(*self.ducked)
            self.ducked = None

    # -- outgoing
    def control(self, pod, ident, *values):
        if not (pod.link and pod.ready and pod.link.send(p.control(ident, *values))):
            self.on_error("The AirPods are not responding right now.")
            self.changed()
            return False
        pod.controls[ident] = bytes(values) + bytes(4 - len(values))
        return True

    def pick_mode(self, pod, mode):
        """A mode chosen by hand ends the running scene."""
        self._end_sleep()
        self.scene = None
        return self.set_mode(pod, mode)

    def set_mode(self, pod, mode):
        before = pod.controls.get(p.MODE)
        if mode == p.OFF and pod.flag(p.ALLOW_OFF) is False:
            self.control(pod, p.ALLOW_OFF, 1)
        if not self.control(pod, p.MODE, mode):
            return False
        token = self.wanted_mode[pod.path] = object()

        def check():
            if self.wanted_mode.get(pod.path) is token:      # never confirmed
                del self.wanted_mode[pod.path]
                if before:
                    pod.controls[p.MODE] = before
                else:
                    pod.controls.pop(p.MODE, None)
                self.on_error("The mode did not change. Put both AirPods in and try again.")
                self.changed()
            return False
        GLib.timeout_add(3000, check)
        self.changed()
        return True

    def next_mode(self, pod):
        modes = [m for m in pod.modes() if m != p.OFF]
        if not modes:
            return None
        now = pod.mode
        mode = modes[(modes.index(now) + 1) % len(modes)] if now in modes else modes[0]
        return mode if self.set_mode(pod, mode) else None

    def rename(self, pod, name):
        if not (pod.link and pod.ready and pod.link.send(p.rename(name))):
            self.on_error("Connect the AirPods to rename them.")
            return
        pod.name = name
        self.bluez.set_alias(pod.path, name)
        self.changed()

    def toggle_connection(self, pod):
        if pod.busy:
            return
        pod.busy = True
        self._scan()

        def done(error):
            pod.busy = False
            if error:
                self.on_error("Could not connect. Open the case near the computer.")
            self.sync()
        (self.bluez.disconnect if pod.connected else self.bluez.connect)(pod.path, done)
        self.changed()

    # -- audio
    def refresh_audio(self):
        for pod in self.pods.values():
            if pod.connected and not self.ducked:
                def got(sink, pod=pod):
                    if pod.connected and not self.ducked and sink != pod.sink:
                        pod.sink = sink
                        self.changed()
                audio.query(pod.address, got)
        return True

    def set_volume(self, pod, percent):
        if pod.sink:
            pod.sink["volume"] = int(percent)
            audio.set_volume(pod.sink["name"], percent)

    def use_as_output(self, pod):
        if pod.sink:
            audio.make_default(pod.sink["name"], self.refresh_audio)
