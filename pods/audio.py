"""Media players (MPRIS) and the output volume (PipeWire through pactl)."""
import json
import math
import os
import struct
import subprocess
import threading
import urllib.parse
import urllib.request
import wave

from gi.repository import Gio, GLib

MPRIS = "org.mpris.MediaPlayer2"


def _pactl(*args):
    r = subprocess.run(["pactl", *args], capture_output=True, text=True, timeout=5)
    if r.returncode:
        raise OSError(r.stderr.strip())
    return r.stdout


def _later(work, done=None):
    def run():
        try:
            result = work()
        except (OSError, ValueError, subprocess.SubprocessError):
            result = None
        if done:
            GLib.idle_add(lambda: done(result) and False)
    threading.Thread(target=run, daemon=True).start()


def find_sink(address):
    mark = address.replace(":", "_").lower()
    for s in json.loads(_pactl("-f", "json", "list", "sinks")):
        if "bluez" in s["name"] and mark in s["name"].lower().replace(":", "_"):
            level = max(int(v["value_percent"].strip(" %")) for v in s["volume"].values())
            return {"name": s["name"], "volume": level,
                    "default": _pactl("get-default-sink").strip() == s["name"]}
    return None


def query(address, done):
    _later(lambda: find_sink(address), done)


def set_volume(sink, percent):
    _later(lambda: _pactl("set-sink-volume", sink, f"{int(percent)}%"))


def make_default(sink, done):
    _later(lambda: _pactl("set-default-sink", sink), lambda _r: done())


class Players:
    """Pauses what is playing and later resumes exactly those players."""

    def __init__(self):
        self.paused = []

    def _bus(self):
        return Gio.bus_get_sync(Gio.BusType.SESSION)

    def _call(self, dest, path, iface, method, args, reply=None):
        return self._bus().call_sync(dest, path, iface, method, args, reply and GLib.VariantType(reply),
                                     Gio.DBusCallFlags.NO_AUTO_START, 800, None)

    def pause(self):
        try:
            names = self._call("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
                               "ListNames", None, "(as)").unpack()[0]
        except GLib.Error:
            return
        for name in names:
            # playerctld only mirrors other players
            if not name.startswith(MPRIS + ".") or name.endswith(".playerctld"):
                continue
            try:
                status = self._call(name, "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties", "Get",
                                    GLib.Variant("(ss)", (MPRIS + ".Player", "PlaybackStatus")), "(v)").unpack()[0]
                if status == "Playing":
                    self._call(name, "/org/mpris/MediaPlayer2", MPRIS + ".Player", "Pause", None)
                    if name not in self.paused:
                        self.paused.append(name)
            except GLib.Error:
                continue

    def resume(self):
        names, self.paused = self.paused, []
        for name in names:
            try:
                self._call(name, "/org/mpris/MediaPlayer2", MPRIS + ".Player", "Play", None)
            except GLib.Error:
                pass


class Media:
    """What is playing right now, from any MPRIS player."""

    def __init__(self, on_change):
        self.on_change, self.now, self._due = on_change, None, 0
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.bus.signal_subscribe(None, "org.freedesktop.DBus.Properties", "PropertiesChanged", "/org/mpris/MediaPlayer2",
                                  None, Gio.DBusSignalFlags.NONE, lambda *_: self.refresh())
        self.bus.signal_subscribe("org.freedesktop.DBus", "org.freedesktop.DBus", "NameOwnerChanged", None, MPRIS,
                                  Gio.DBusSignalFlags.MATCH_ARG0_NAMESPACE, lambda *_: self.refresh())
        self.refresh()

    def refresh(self):
        if not self._due:                       # players tend to send several signals at once
            self._due = GLib.timeout_add(120, self._start)

    def _start(self):
        self._due = 0
        _later(self._read, self._done)
        return False

    def _done(self, now):
        if now != self.now:
            self.now = now
            self.on_change()

    def _call(self, name, iface, method, args=None):
        return self.bus.call_sync(name, "/org/mpris/MediaPlayer2" if name.startswith(MPRIS) else "/org/freedesktop/DBus",
                                  iface, method, args, None, Gio.DBusCallFlags.NO_AUTO_START, 900, None)

    def _read(self):
        best = None
        try:
            names = self._call("org.freedesktop.DBus", "org.freedesktop.DBus", "ListNames").unpack()[0]
        except GLib.Error:
            return None
        for name in sorted(n for n in names if n.startswith(MPRIS + ".") and not n.endswith(".playerctld")):
            try:
                d = self._call(name, "org.freedesktop.DBus.Properties", "GetAll",
                               GLib.Variant("(s)", (MPRIS + ".Player",))).unpack()[0]
            except GLib.Error:
                continue
            meta = d.get("Metadata") or {}
            title = meta.get("xesam:title")
            if not title or d.get("PlaybackStatus") == "Stopped":
                continue
            artist = meta.get("xesam:artist") or []
            item = {"player": name, "title": str(title), "art": str(meta.get("mpris:artUrl") or ""),
                    "artist": ", ".join(artist) if isinstance(artist, list) else str(artist),
                    "playing": d.get("PlaybackStatus") == "Playing"}
            if best is None or item["playing"] and not best["playing"] or \
                    item["playing"] == best["playing"] and self.now and name == self.now["player"]:
                best = item
        return best

    @property
    def playing(self):
        return bool(self.now and self.now["playing"])

    def command(self, method):
        """PlayPause, Next, Previous or Pause"""
        if self.now:
            self.bus.call(self.now["player"], "/org/mpris/MediaPlayer2", MPRIS + ".Player", method, None, None,
                          Gio.DBusCallFlags.NO_AUTO_START, 1500, None, None)
            GLib.timeout_add(350, lambda: self.refresh() and False)


def load_cover(url, done):
    """Fetch the cover the player named. done(bytes or None) runs on the main loop."""
    def work():
        kind = urllib.parse.urlparse(url)
        if kind.scheme == "file":
            with open(urllib.parse.unquote(kind.path), "rb") as f:
                return f.read(8_000_000)
        if kind.scheme == "https":
            with urllib.request.urlopen(url, timeout=6) as r:
                return r.read(8_000_000)
        return None
    _later(work, done)


def find_sound(path, side):
    """Three rising chirps on one stereo channel, starting softly."""
    rate, frames = 44100, bytearray()
    for n in range(6):
        for i in range(int(rate * .42)):
            t = i / rate
            v = 0.0
            if t < .26:
                v = math.sin(2 * math.pi * (1900 * t + 2600 * t * t)) * math.sin(math.pi * t / .26) * min(1, .25 + n * .15)
            k = int(v * 26000)
            frames += struct.pack("<hh", k if side != "right" else 0, k if side != "left" else 0)
    with wave.open(path, "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(bytes(frames))


def play_find(sink, side, done):
    def work():
        path = os.path.join(GLib.get_user_runtime_dir(), f"pods-find-{side}.wav")
        find_sound(path, side)
        try:
            _pactl("set-sink-volume", sink["name"], "75%")
            subprocess.run(["paplay", "--device=" + sink["name"], path], capture_output=True, timeout=12)
        finally:
            _pactl("set-sink-volume", sink["name"], f"{sink['volume']}%")
            os.remove(path)
        return True
    _later(work, done)
