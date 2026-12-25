"""The control channel to one pair of AirPods. Runs in a thread, reports on the GTK main loop."""
import socket
import threading
import time

from gi.repository import GLib

from . import protocol as p


def bluetooth_socket(address):
    s = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_SEQPACKET, socket.BTPROTO_L2CAP)
    try:
        s.settimeout(8)
        s.connect((address, p.PSM))
        s.settimeout(None)
    except BaseException:
        s.close()
        raise
    return s


class Link:
    def __init__(self, address, on_state, on_event, opener=bluetooth_socket, attempts=4, pause=2.0):
        self.address, self._state, self._event = address, on_state, on_event
        self._open, self._attempts, self._pause = opener, attempts, pause
        self._sock, self._closed, self._lock = None, threading.Event(), threading.Lock()
        threading.Thread(target=self._run, daemon=True, name="aap").start()

    def _tell(self, fn, *args):
        def call():
            if not self._closed.is_set():
                fn(*args)
            return False
        GLib.idle_add(call)

    def _run(self):
        error = None
        for n in range(self._attempts):
            if self._closed.wait(self._pause if n else self._pause / 2):
                return
            try:
                sock = self._open(self.address)
                break
            except OSError as e:
                error = e
        else:
            self._tell(self._state, "failed", str(error))
            return
        with self._lock:
            if self._closed.is_set():
                sock.close()
                return
            self._sock = sock
        reason = "Connection closed"
        try:
            for packet in (p.HANDSHAKE, p.FEATURES, p.NOTIFY):
                sock.send(packet)
                time.sleep(.25)
            self._tell(self._state, "ready", "")
            while data := sock.recv(2048):
                event = p.parse(data)
                if event:
                    self._tell(self._event, *event)
        except OSError as e:
            reason = str(e)
        self._tell(self._state, "lost", reason)
        with self._lock:
            self._sock = None
        sock.close()

    def send(self, packet):
        with self._lock:
            if not self._sock:
                return False
            try:
                self._sock.send(packet)
                return True
            except OSError:
                return False

    def close(self):
        self._closed.set()
        with self._lock:
            if self._sock:
                try:
                    self._sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
