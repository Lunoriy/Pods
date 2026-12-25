"""iPhone next to the AirPods: AirPlay mirroring (received by UxPlay) and exchanging files over the local network."""
import hmac
import html
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from gi.repository import GLib

HERE = os.path.dirname(os.path.abspath(__file__))


class Mirror:
    """Runs UxPlay while wanted and shows its pictures through a GStreamer paintable.

    States: off, missing (no UxPlay), waiting (visible for the iPhone), live, failed
    """

    def __init__(self, on_change):
        self.on_change, self.state, self.client = on_change, "off", ""
        self.paintable, self.pipeline, self.proc, self.timer = None, None, None, 0
        self.name = GLib.get_host_name()
        self.path = os.path.join(GLib.get_user_runtime_dir(), f"pods-mirror-{os.getpid()}.sock")

    def _set(self, state):
        if state != self.state:
            self.state = state
            self.on_change()

    @staticmethod
    def decoder():
        """iPhones do not say that their pictures come in order. Left alone, decoders hold back one or two of them."""
        import gi
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst
        Gst.init(None)
        for name in ("nvh264dec", "vah264dec"):         # only there if the graphics card can do it
            if Gst.ElementFactory.find(name):
                return name + " compliance=flexible"
        return "avdec_h264" if Gst.ElementFactory.find("avdec_h264") else "decodebin"

    def command(self):
        return ["setpriv", "--pdeathsig", "TERM", "stdbuf", "-oL", "uxplay", "-n", self.name, "-nh",
                "-s", "1920x1080@60", "-fps", "60", "-vsync", "no", "-vd", self.decoder(),
                "-vs", f"unixfdsink socket-path={self.path} sync=false async=false"]

    def start(self):
        if self.proc:
            return
        if not shutil.which("uxplay"):
            return self._set("missing")
        self._forget_socket()
        try:
            self.proc = subprocess.Popen(self.command(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.STDOUT, text=True, errors="replace")
        except OSError:
            return self._set("failed")
        threading.Thread(target=self._listen, args=(self.proc,), daemon=True).start()
        self.timer = GLib.timeout_add(300, self._look)
        self._set("waiting")

    def stop(self):
        proc, self.proc = self.proc, None
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        self._drop()
        if proc:
            proc.terminate()
            try:
                proc.wait(2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        self._forget_socket()
        self.client = ""
        self._set("off")

    def _forget_socket(self):
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass

    def _listen(self, proc):
        for line in proc.stdout:
            print("uxplay:", line.rstrip(), file=sys.stderr, flush=True)
            found = re.search(r"connection request from (.+) \(\S+\) with deviceID", line)
            if found:
                GLib.idle_add(self._named, proc, found[1])
        GLib.idle_add(self._ended, proc)

    def _named(self, proc, name):
        if proc is self.proc:
            self.client = name
            self.on_change()

    def _ended(self, proc):
        if proc is self.proc:           # it stopped by itself
            self.stop()
            self._set("failed")

    # -- pictures
    def _look(self):
        """UxPlay opens a new socket for every connection, so keep looking for it."""
        if not self.pipeline and os.path.exists(self.path):
            self._build()
        elif self.pipeline and self.state != "live" and self.paintable.get_intrinsic_width() > 1:
            self._set("live")
        return True

    def _build(self):
        import gi
        gi.require_version("Gst", "1.0")
        from gi.repository import Gst
        Gst.init(None)
        try:
            self.pipeline = Gst.parse_launch(
                f"unixfdsrc socket-path={self.path} ! queue leaky=downstream max-size-buffers=2 max-size-time=0 "
                "max-size-bytes=0 ! videoconvert n-threads=2 ! gtk4paintablesink name=sink sync=false")
        except GLib.Error:
            self.stop()
            return self._set("failed")
        self.paintable = self.pipeline.get_by_name("sink").props.paintable
        bus = self.pipeline.get_bus()
        bus.add_signal_watch()
        bus.connect("message::error", lambda *_: self._lost())
        bus.connect("message::eos", lambda *_: self._lost())
        self.pipeline.set_state(Gst.State.PLAYING)

    def _lost(self):
        self._drop()
        if self.proc:
            self._set("waiting")

    def _drop(self):
        if self.pipeline:
            from gi.repository import Gst
            self.pipeline.get_bus().remove_signal_watch()
            self.pipeline.set_state(Gst.State.NULL)
        self.pipeline = self.paintable = None


def lan_address():
    """IPv4 address of a real network card. VPN and container addresses are of no use to the iPhone."""
    try:
        links = json.loads(subprocess.run(["ip", "-j", "-4", "addr", "show", "up"], capture_output=True, text=True,
                                          timeout=3).stdout or "[]")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None
    for link in links:
        if os.path.exists(f"/sys/class/net/{link.get('ifname')}/device"):
            for a in link.get("addr_info", ()):
                if a.get("scope") == "global":
                    return a["local"]
    return None


def free_name(folder, name):
    """A safe file name inside `folder` that does not exist yet."""
    name = re.sub(r"[\x00-\x1f\x7f/\\]", "_", os.path.basename(name.replace("\\", "/"))).strip().lstrip(".")
    stem, ext = os.path.splitext(name or "File")
    stem, ext = stem.encode()[:180].decode(errors="ignore"), ext.encode()[:20].decode(errors="ignore")
    path, n = os.path.join(folder, stem + ext), 2
    while os.path.lexists(path) or os.path.lexists(path + ".part"):
        path, n = os.path.join(folder, f"{stem} {n}{ext}"), n + 1
    return path


class Exchange:
    """Small web page for the iPhone. Reachable only while open and only with the secret in its address."""

    def __init__(self, on_file, on_text, folder=None, address=None):
        self.on_file, self.on_text = on_file, on_text       # called on the main loop
        self.folder = folder or GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOWNLOAD) or os.path.expanduser("~")
        self.address, self.server, self.url, self.offers = address, None, None, []

    def start(self):
        if self.server:
            return True
        address = self.address or lan_address()
        if not address:
            return False
        key, outer = secrets.token_urlsafe(16), self

        class Handler(BaseHTTPRequestHandler):
            timeout = 30
            server_version, sys_version = "Pods", ""

            def log_message(self, *_):
                pass

            def _route(self):
                parts = self.path.split("/")
                ok = len(parts) > 2 and hmac.compare_digest(parts[1].encode(), key.encode())
                if not ok:
                    self._answer(404, b"")
                return parts[2:] if ok else None

            def _answer(self, code, body, kind="text/plain; charset=utf-8", **more):
                self.send_response(code)
                for k, v in {"Content-Type": kind, "Content-Length": len(body), "Cache-Control": "no-store",
                             "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
                             "Connection": "close", **more}.items():
                    self.send_header(k, str(v))
                self.end_headers()
                self.wfile.write(body)
                self.close_connection = True

            def do_GET(self):
                parts = self._route()
                if parts is None:
                    return
                offers = list(outer.offers)
                if parts == [""]:
                    rows = "".join(f'<a class="row" href="get/{i}" download>{html.escape(os.path.basename(f))}<b>Get</b></a>'
                                   for i, f in enumerate(offers))
                    with open(os.path.join(HERE, "assets", "drop.html"), encoding="utf-8") as f:
                        page = f.read()
                    page = page.replace("{{name}}", html.escape(GLib.get_host_name())).replace(
                        "{{files}}", rows or '<p class="none">Nothing is shared on the computer yet.</p>')
                    self._answer(200, page.encode(), "text/html; charset=utf-8")
                elif len(parts) == 2 and parts[0] == "get" and parts[1].isascii() and parts[1].isdigit() \
                        and int(parts[1]) < len(offers):
                    try:
                        with open(offers[int(parts[1])], "rb") as f:
                            size = os.fstat(f.fileno()).st_size
                            self.send_response(200)
                            self.send_header("Content-Type", "application/octet-stream")
                            self.send_header("Content-Length", str(size))
                            self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(
                                os.path.basename(offers[int(parts[1])]), safe=""))
                            self.end_headers()
                            shutil.copyfileobj(f, self.wfile, 1 << 20)
                    except OSError:
                        self.close_connection = True
                else:
                    self._answer(404, b"")

            def do_POST(self):
                parts = self._route()
                if parts is None:
                    return
                length = self.headers.get("Content-Length", "")
                if not length.isdigit():
                    return self._answer(411, b"")
                length = int(length)
                if parts == ["text"] and length <= 200_000:
                    GLib.idle_add(outer.on_text, self.rfile.read(length).decode("utf-8", "replace"))
                    return self._answer(200, b"ok")
                if parts != ["file"]:
                    return self._answer(404, b"")
                if length > shutil.disk_usage(outer.folder).free - (1 << 30):
                    return self._answer(507, "Not enough disk space.".encode())
                with outer.lock:
                    path = free_name(outer.folder, urllib.parse.unquote(self.headers.get("X-Name", "")))
                    out = open(path + ".part", "xb")
                try:
                    with out:
                        while length:
                            chunk = self.rfile.read(min(length, 1 << 20))
                            if not chunk:
                                raise ConnectionError
                            out.write(chunk)
                            length -= len(chunk)
                    os.rename(path + ".part", path)
                except OSError:                 # also a broken connection: do not leave half a file behind
                    os.unlink(path + ".part")
                    self.close_connection = True
                    return
                GLib.idle_add(outer.on_file, path)
                self._answer(200, b"ok")

        self.lock = threading.Lock()
        try:
            self.server = ThreadingHTTPServer((address, 0), Handler)
        except OSError:
            return False
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://{address}:{self.server.server_address[1]}/{key}/"
        return True

    def stop(self):
        server, self.server, self.url, self.offers = self.server, None, None, []
        if server:
            server.shutdown()
            server.server_close()


def qr(text):
    """Rows of booleans, or None without qrencode."""
    try:
        out = subprocess.run(["qrencode", "-t", "ASCII", "-m", "0", "-l", "M", "-o", "-"], input=text, capture_output=True,
                             text=True, timeout=4)
    except (OSError, subprocess.TimeoutExpired):
        return None
    rows = [[line[i] == "#" for i in range(0, len(line), 2)] for line in out.stdout.split("\n") if line]
    return rows if out.returncode == 0 and rows else None
