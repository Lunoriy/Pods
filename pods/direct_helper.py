"""Talks to the iPhone for direct.py: screen, sound, touches and keys over Apple's own developer services.

Runs as a process of its own, with the Python that has pymobiledevice3 (https://github.com/doronz88/pymobiledevice3).
Everything about the protocol is its work. The app is on the other end of an inherited socket, nothing listens on a port.

To the app:   4 bytes length, 1 byte kind, content. Kinds: 0 JSON, 1 key picture, 2 picture (HEVC, Annex B), 3 sound (PCM)
From the app: one JSON object per line. {"touch": [[finger, x, y, down], …], "move": bool}, {"keys": [usage, …]},
              {"button": name}, {"refresh": 1}, {"files": 1} (may download Apple's developer files)
"""
import asyncio
import contextlib
import glob
import json
import logging
import signal
import socket
import sys
from collections import deque

from packaging.version import Version
from pymobiledevice3 import exceptions as errors, usbmux
from pymobiledevice3.common import get_home_folder
from pymobiledevice3.lockdown import create_using_usbmux
from pymobiledevice3.pair_records import iter_remote_paired_identifiers
from pymobiledevice3.remote.core_device.display_service import DisplayService, is_media_in_use_error
from pymobiledevice3.remote.core_device.hid_service import HID_BUTTON_STATE_DOWN, HID_BUTTON_STATE_UP, TouchscreenContact
from pymobiledevice3.remote.core_device.screen_stream import ScreenStreamServer, _SubState
from pymobiledevice3.remote.tunnel_service import RemotePairingLockdownService
from pymobiledevice3.remote.userspace_tunnel import UserspaceRsdTunnel, UserspaceTunnelUnavailableError
from pymobiledevice3.services.amfi import AmfiService
from pymobiledevice3.services.cryptexd import fetch_cryptex_ddi
from pymobiledevice3.services.mobile_image_mounter import auto_mount
from pymobiledevice3.services.os_trace import OsTraceService

JSON, KEY, PICTURE, SOUND = range(4)
OLDEST = Version("27.0")
SETTLE = .5                 # s until iOS accepts touches after the stream started
log = logging.getLogger("pods.direct")


class Tell(Exception):
    """Not connected, and this is why. Try again after `wait` seconds."""

    def __init__(self, state, wait=2.0, **more):
        super().__init__(state)
        self.state, self.wait, self.more = state, wait, more


def annex_b(data):
    """Pictures come as length + unit, decoders want start codes."""
    out, i = [], 0
    while i + 4 <= len(data):
        size = int.from_bytes(data[i:i + 4], "big")
        out.append(data[i + 4:i + 4 + size])
        i += 4 + size
    return out


def focus(line):
    """Whether a line of the log says that Do Not Disturb or another focus is on now, None if it is about something else"""
    _, found, rest = line.partition("Delivering active mode update:")
    _, found, mode = rest.partition("activeModeIdentifier=")
    return not mode.startswith(("(null)", "<")) if found else None


def plugged(root="/sys/bus/usb/devices"):
    """Whether an iPhone or iPad hangs on the cable. While it starts up, usbmuxd fails to talk to it and never tries again."""
    for path in glob.glob(root + "/*/idVendor"):
        with contextlib.suppress(OSError):
            with open(path) as vendor, open(path[:-6] + "Product") as product:
                if vendor.read().strip() == "05ac" and product.read().startswith("12a"):
                    return True
    return False


class Out:
    def __init__(self, writer):
        self.writer = writer

    def send(self, kind, data):
        self.writer.write(len(data).to_bytes(4, "big") + bytes([kind]))
        self.writer.write(data)

    def tell(self, **what):
        log.info("%s", what)
        self.send(JSON, json.dumps(what).encode())


class Screen(ScreenStreamServer):
    """The stream of pymobiledevice3 without its web server."""

    def __init__(self, rsd, out):
        super().__init__(rsd)
        self.out, self.todo, self.some, self._rsd, self.focus = out, deque(), asyncio.Event(), rsd, None

    def give(self, what):
        """Only the newest of several waiting finger positions counts."""
        if what.get("move") and self.todo and self.todo[-1].get("move"):
            self.todo[-1] = what
        else:
            self.todo.append(what)
        self.some.set()

    async def _hands(self):
        await asyncio.wait_for(self._stream_ready.wait(), 20)
        await asyncio.sleep(SETTLE)
        try:
            await self._ensure_hid()        # or the first click would have to wait for it
        except Exception:
            log.warning("touches are not ready yet", exc_info=True)
        while True:
            await self.some.wait()
            self.some.clear()
            while self.todo:
                what = self.todo.popleft()
                try:
                    await asyncio.wait_for(self._do(what), 8)
                except Exception as e:
                    log.warning("the iPhone did not take an input: %s", type(e).__name__)
                    self.todo.clear()
                    await self._stop_hid()

    async def _do(self, what):
        if "touch" in what:
            await self._ensure_hid()
            await self._uhs.send_multitouch([TouchscreenContact(*map(int, t[:3]), bool(t[3])) for t in what["touch"]],
                                            service_id=self._touch_service_id)
        elif "keys" in what:                # connecting a keyboard hides the one on the screen, so not before it is used
            await self._ensure_keyboard()
            await self._uhs.send_keyboard(self._kb_service_id, what["keys"])
        elif what.get("button") == "do-not-disturb":        # generic desktop 0x9B, the moon key of Apple's keyboards
            await self._ensure_hid()
            await self._indigo.send_button(1, 0x9B, HID_BUTTON_STATE_DOWN)
            await asyncio.sleep(.05)
            await self._indigo.send_button(1, 0x9B, HID_BUTTON_STATE_UP)
        elif "button" in what:
            await self._handle_button(json.dumps({"name": what["button"]}).encode())
        elif "refresh" in what:
            self._request_recovery_idr(reason="app")

    async def _pictures(self, queue):
        while True:
            message = await queue.get()
            kind, data = message[4], message[5:]
            if kind <= 2:
                units = annex_b(data)
                if kind != 1:               # the decoder may be a new one that has not seen the parameters
                    seen = {(u[0] >> 1) & 63 for u in units if u}
                    units = [p for n, p in ((32, self._vps_nal), (33, self._sps_nal), (34, self._pps_nal))
                             if p and n not in seen] + units
                self.out.send(PICTURE if kind == 1 else KEY, b"".join(b"\0\0\0\1" + u for u in units))
                await self.out.writer.drain()
            elif kind == 4:
                self._shape()
            elif kind == 5:
                self.out.tell(silent=not json.loads(data)["online"])

    async def _sound(self, queue):
        while True:
            self.out.send(SOUND, (await queue.get())[4:])
            await self.out.writer.drain()

    async def _ears(self):
        """Sound comes all the time, also silence. Restarting the picture does not bring it back."""
        wait = 4
        while True:
            before = self._audio_rtp_packets_received
            await asyncio.sleep(wait)
            if self._audio_rtp_packets_received != before or self._device_silent:
                wait = 4
                continue
            log.info("the sound stopped, starting it again")
            with contextlib.suppress(Exception):
                async with self._audio_lock:
                    await self._stop_audio_stream()
                await asyncio.wait_for(self._ensure_audio_stream(), 10)
            wait = min(60, wait * 2)

    async def _moon(self):
        """There is no way to ask for Do Not Disturb, but its service writes every change to the log. Only that service is read."""
        while True:
            with contextlib.suppress(Exception):
                async with contextlib.AsyncExitStack() as stack:
                    ask, read = OsTraceService(self._rsd), OsTraceService(self._rsd)
                    stack.push_async_callback(ask.close)
                    stack.push_async_callback(read.close)
                    names = (await asyncio.wait_for(ask.get_pid_list(), 10))["Payload"]
                    pid = next(int(k) for k, v in names.items() if v.get("ProcessName") == "donotdisturbd")
                    async for entry in read.syslog(pid=pid):
                        on = focus(str(entry.message))
                        if on is not None and on != self.focus:
                            self.focus = on
                            self.out.tell(focus=on)
            await asyncio.sleep(5)

    def _shape(self):
        self.out.tell(shape=self._display_size, rotation=self._display_rotation)

    async def _cable(self, serial):
        """Pulling the cable shows here first."""
        while serial in [d.serial for d in await usbmux.list_devices()]:
            await asyncio.sleep(1)

    async def run(self, name, serial=None):
        await self._resolve_display()
        self.out.tell(state="stream", name=name, cable=bool(serial))
        self._shape()
        pictures, sound = asyncio.Queue(64), asyncio.Queue(20)
        fresh = _SubState()
        fresh.mark_needs_key(asyncio.get_running_loop().time())
        self._subscribers[pictures], self._audio_subscribers[sound] = fresh, None
        tasks = [asyncio.create_task(c) for c in (self._pictures(pictures), self._sound(sound))]
        try:
            try:
                await asyncio.wait_for(self._eager_stream_start(), 25)
            except asyncio.TimeoutError:
                raise Tell("locked", 4) from None
            tasks += [asyncio.create_task(c) for c in (
                self._hands(), self._stall_watchdog(), self._decoder_refresh_loop(), self._keep_awake_loop(),
                self._display_monitor_loop(), self._ears(), self._moon())]
            ends = [tasks[0], tasks[2], asyncio.create_task(self._device_disconnected.wait())]
            if serial:
                ends.append(asyncio.create_task(self._cable(serial)))
            tasks += ends[2:]
            done, _ = await asyncio.wait(ends, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()               # shows what went wrong, if it did
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await self._finish()

    async def _finish(self):
        """Give the iPhone back: until told to stop, it stays observed and keeps its camera blocked."""
        worker, self._hid_worker_task = self._hid_worker_task, None
        if worker:
            worker.cancel()
        steps = [self._stop_hid(), self._stop_active_stream(), self._stop_audio_stream()]
        if not self._device_disconnected.is_set():
            steps.append(DisplayService.stop_all_streams(self._rsd))
        for step in steps:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(step, 3)
        for task in list(self._pli_tasks):
            task.cancel()


class Link:
    """Finds the iPhone and prepares it, over and over until there was a connection. The app then starts a new helper."""

    def __init__(self, out):
        self.out, self.screen, self.allowed, self.last = out, None, asyncio.Event(), None
        self.unseen = 0

    def tell(self, state, **more):
        if (state, more) != self.last:
            self.last = (state, more)
            self.out.tell(state=state, **more)

    def got(self, what):
        if "files" in what:
            self.allowed.set()
        elif self.screen:
            self.screen.give(what)

    async def run(self):
        while True:
            try:
                await self._once()
                why = Tell("nophone", 1)
            except Tell as e:
                why = e
            except Exception as e:
                why = self._explain(e)
            if self.screen:                 # a second connection in the same process hung with a real iPhone
                self.out.tell(state=why.state, again=True, **why.more)
                await self.out.writer.drain()
                return
            self.tell(why.state, **why.more)
            if why.state == "files":
                await self.allowed.wait()
            else:
                await asyncio.sleep(why.wait)

    @staticmethod
    def _explain(e):
        log.warning("not connected", exc_info=e)
        if is_media_in_use_error(e):
            return Tell("busy", 5)
        if isinstance(e, errors.PasswordRequiredError) or "locked" in str(e).lower():
            return Tell("locked", 3)
        if isinstance(e, (errors.PairingError, errors.NotPairedError)):
            return Tell("trust", 4)
        if isinstance(e, errors.DeveloperModeIsNotEnabledError):
            return Tell("devmode", 4)
        if isinstance(e, errors.DeviceVersionNotSupportedError):
            return Tell("old", 10)
        if isinstance(e, (errors.ConnectionFailedError, errors.NoDeviceConnectedError, errors.DeviceNotFoundError)):
            return Tell("nophone", 2)
        return Tell("failed", 12, text=(str(e) or type(e).__name__)[:200])      # restarting often can wedge the iPhone

    async def _once(self):
        try:
            cables = [d.serial for d in await usbmux.list_devices() if d.connection_type == "USB"]
        except (errors.PyMobileDevice3Exception, OSError):      # the service behind the cable only runs while one is plugged in
            cables = []
        self.unseen = self.unseen + 1 if not cables and plugged() else 0
        known = list(iter_remote_paired_identifiers())
        if cables:
            serial = cables[0]
            name = await self._prepare(serial, known)
            self.tell("preparing")
            tunnel = UserspaceRsdTunnel(serial=serial, autopair=False, remotepairing_fallback=False)
        elif known:
            serial, name = None, "iPhone"
            tunnel = UserspaceRsdTunnel(serial=known[0], remotepairing=True)
        else:
            raise Tell("replug" if self.unseen > 3 else "nophone", 2)
        try:
            rsd = await tunnel.aopen()
        except (errors.DeviceNotFoundError, UserspaceTunnelUnavailableError):
            raise Tell("replug" if self.unseen > 1 else "nophone", 2) from None
        async with contextlib.AsyncExitStack() as stack:
            stack.push_async_callback(tunnel.aclose)
            if Version(rsd.product_version) < OLDEST:
                raise Tell("old", 10, version=rsd.product_version)
            try:
                rsd.get_service_port(DisplayService.SERVICE_NAME)
            except errors.InvalidServiceError:
                await self._files(rsd)
                raise Tell("preparing", 1) from None            # its services are listed anew with the next connection
            self.last = None
            self.screen = Screen(rsd, self.out)
            await self.screen.run(name, serial)

    async def _prepare(self, serial, known):
        phone = await create_using_usbmux(serial=serial, autopair=False, connection_type="USB")
        try:
            if Version(phone.product_version) < OLDEST:
                raise Tell("old", 10, version=phone.product_version)
            if not phone.paired:
                self.tell("trust")
                await phone.close()
                phone = await create_using_usbmux(serial=serial, autopair=True, connection_type="USB", pair_timeout=60)
            if not await phone.get_developer_mode_status():
                with contextlib.suppress(Exception):            # iOS hides the switch until somebody asks for it
                    await AmfiService(phone).reveal_developer_mode_option_in_ui()
                raise Tell("devmode", 4)
            if serial not in known:
                await self._remember(phone)
            return phone.all_values.get("DeviceName") or "iPhone"
        finally:
            await phone.close()

    @staticmethod
    async def _remember(phone):
        """A key for later, so that the cable is only needed once."""
        try:
            service = await RemotePairingLockdownService.create(phone)
            try:
                await asyncio.wait_for(service.connect(autopair=True), 15)
            finally:
                await service.close()
        except errors.RemotePairingCompletedError:
            pass
        except Exception:
            log.warning("no key for Wi-Fi", exc_info=True)

    async def _files(self, rsd):
        """The services belong to Apple's developer files. They stay on the iPhone until it restarts."""
        if not (get_home_folder() / "Xcode_iOS_DDI_Cryptex" / "BuildManifest.plist").exists() and not self.allowed.is_set():
            raise Tell("files")
        self.tell("preparing", files=True)
        await asyncio.to_thread(fetch_cryptex_ddi)
        try:
            await auto_mount(rsd)
        except errors.AlreadyMountedError:
            raise Tell("failed", 15, text="Restart your iPhone, then try again.") from None


async def main(fd):
    reader, writer = await asyncio.open_connection(sock=socket.socket(fileno=fd), limit=1 << 20)
    link = Link(Out(writer))

    async def listen():
        with contextlib.suppress(OSError):
            while line := await reader.readline():
                link.got(json.loads(line))
    work, ears, over = asyncio.create_task(link.run()), asyncio.create_task(listen()), asyncio.Event()
    for s in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(s, over.set)
    end = asyncio.create_task(over.wait())
    await asyncio.wait((work, ears, end), return_when=asyncio.FIRST_COMPLETED)
    for task in (work, ears, end):          # the app is gone: say goodbye to the iPhone properly
        task.cancel()
    await asyncio.wait((work, ears, end), timeout=14)


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="direct: %(name)s: %(message)s")
    log.setLevel(logging.INFO)
    asyncio.run(main(int(sys.argv[1])))
