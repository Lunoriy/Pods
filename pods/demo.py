"""Simulated AirPods, so every model can be tried without hardware."""
import os
from gi.repository import GLib

from . import models, protocol as p


class DemoBluez:
    powered = True

    def __init__(self, on_change, _on_advert):
        self.on_change = on_change
        self.devices = {}
        for i, key in enumerate(("5", "2", "pro3", "4anc", "3", "max2")):
            m = models.BY_KEY[key]
            self.devices[f"/demo/{key}"] = ({"Address": f"00:00:00:00:00:{i:02X}", "Alias": m.name.split(" (")[0],
                                             "Connected": i == 0}, m)

    def airpods(self):
        return [(k, d, m) for k, (d, m) in self.devices.items()]

    def scan(self, on):
        pass

    def set_alias(self, path, name):
        self.devices[path][0]["Alias"] = name

    def _set(self, path, on, done):
        def later():
            for k, (d, _m) in self.devices.items():
                d["Connected"] = on and k == path
            done(None)
            return False
        GLib.timeout_add(700, later)

    def connect(self, path, done):
        self._set(path, True, done)

    def disconnect(self, path, done):
        self._set(path, False, done)


class DemoLink:
    def __init__(self, address, on_state, on_event):
        self.event, self.alive = on_event, True
        headset = address.endswith("05")

        def start():
            if not self.alive:
                return False
            on_state("ready", "")
            on_event("battery", [("headset", p.Cell(82))] if headset else
                     [("left", p.Cell(94)), ("right", p.Cell(88)), ("case", p.Cell(61, True))])
            on_event("ear", (0, 0))
            for ident, v in ((p.MODE, 4), (p.CONVERSATION, 1), (p.PERSONAL_VOLUME, 2), (p.ALLOW_OFF, 1),
                             (p.ADAPTIVE_LEVEL, 50), (p.CYCLE, 14), (p.TONE_VOLUME, 77), (p.CASE_SOUND, 1),
                             (p.VOLUME_SWIPE, 1), (p.ONE_BUD, 2), (p.SLEEP, 2)):
                on_event("control", (ident, bytes((v, 0, 0, 0))))
            on_event("info", {"model": "DEMO", "firmware": "9A000", "serial": "DEMO0000"})
            return False
        GLib.timeout_add(300, start)

    def send(self, packet):
        event = p.parse(packet)
        if event:
            GLib.timeout_add(80, lambda: self.alive and self.event(*event) and False)
        return True

    def close(self):
        self.alive = False


class DemoMedia:
    def __init__(self, on_change):
        self.on_change = on_change
        self.now = {"player": "demo", "title": "Midnight City Lights", "artist": "Pods Demo", "art": "file://" + os.environ.get("PODS_DEMO_COVER", ""), "playing": True}

    @property
    def playing(self):
        return self.now["playing"]

    def refresh(self):
        pass

    def command(self, method):
        self.now = {**self.now, "playing": False if method == "Pause" else not self.playing if method == "PlayPause" else True}
        self.on_change()
