import os, socket, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import gi
gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import Gdk, GLib, GObject
from pods import models, protocol as p
from pods.head import Head
from pods.link import Link
from pods.store import Settings, Store

X = bytes.fromhex


class Protocol(unittest.TestCase):
    def test_battery(self):
        kind, cells = p.parse(X("04000400040003020164020104016301010801110201"))
        self.assertEqual(kind, "battery")
        self.assertEqual(cells, [("right", p.Cell(100)), ("left", p.Cell(99, True)), ("case", p.Cell(17))])

    def test_lost_case_and_truncated(self):
        self.assertEqual(p.parse(X("040004000400010801000401"))[1], [("case", None)])
        for n in range(22):
            p.parse(X("04000400040003020164020104016301010801110201")[:n])

    def test_info(self):
        raw = X("040004001d0002d5000400") + b"AirPods Pro\0A3048\0Apple Inc.\0XYZ\x0061.1\x0061.1\x001.0.0\0app\0L1\0R1\0"
        info = p.parse(raw)[1]
        self.assertEqual((info["model"], info["serial"], info["firmware"], info["serial_right"]), ("A3048", "XYZ", "61.1", "R1"))

    def test_commands(self):
        self.assertEqual(p.control(p.MODE, p.ANC), X("0400040009000d02000000"))
        self.assertEqual(p.rename("Ä"), X("040004001a00010200c384"))
        with self.assertRaises(ValueError):
            p.rename("x" * 33)

    def test_advert(self):
        product, cells = p.parse_advert(X("0719010f2020a94600") + bytes(18))
        self.assertEqual(product, 0x200F)
        self.assertEqual({k: c.level for k, c in cells.items()}, {"left": 90, "right": 100, "case": 60})
        self.assertTrue(cells["case"].charging)

    def test_models(self):
        self.assertEqual(models.identify("bluetooth:v004Cp200FdD415").key, "2")
        self.assertEqual(models.identify("bluetooth:v004Cp2036d242F").key, "5")
        self.assertIsNone(models.identify("usb:v054Cp0CE6d0100", (), "DualSense"))
        self.assertIsNone(models.identify("bluetooth:v004Cp2009d0001", (), "Studio3"))


class FakeBluez:
    powered = True

    def __init__(self, *_):
        self.up = True

    def airpods(self):
        return [("/x", {"Address": "AA:BB", "Alias": "Test", "Connected": self.up}, models.BY_KEY["5"])]

    def scan(self, on): pass


class FakePlayers:
    def __init__(self): self.log, self.paused = [], []
    def pause(self): self.log.append("pause")
    def resume(self): self.log.append("play")


class FakeMedia:
    def __init__(self, cb): self.cb, self.playing, self.now, self.log = cb, False, None, []
    def command(self, c): self.log.append(c)
    def set(self, on): self.playing = on; self.cb()


def spin(ms):
    loop = GLib.MainLoop()
    GLib.timeout_add(ms, loop.quit)
    loop.run()


class Behaviour(unittest.TestCase):
    def setUp(self):
        self.ours, self.buds = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.buds.settimeout(2)
        link = lambda a, s, e: Link(a, s, e, opener=lambda _a: self.ours, pause=.02)
        self.players = FakePlayers()
        self.store = Store(Settings(os.path.join(tempfile.mkdtemp(), "s.json")), FakeBluez, link, self.players, FakeMedia)
        self.pod = self.store.current()
        spin(1000)
        self.assertEqual([self.buds.recv(99) for _ in range(3)], [p.HANDSHAKE, p.FEATURES, p.NOTIFY])

    def tearDown(self):
        self.pod.link and self.pod.link.close()
        self.buds.close()

    def say(self, hexa):
        self.buds.send(X(hexa))
        spin(60)

    def test_mode_confirmed_and_reverted(self):
        errors = []
        self.store.on_error = errors.append
        self.assertTrue(self.pod.ready)
        self.say("0400040009000d03000000")
        self.assertEqual(self.pod.mode, p.TRANSPARENCY)
        self.store.set_mode(self.pod, p.ANC)
        self.assertEqual(self.buds.recv(99), p.control(p.MODE, p.ANC))
        self.say("0400040009000d02000000")
        spin(3100)
        self.assertEqual((self.pod.mode, errors), (p.ANC, []))
        self.store.set_mode(self.pod, p.ADAPTIVE)
        spin(3200)
        self.assertEqual((self.pod.mode, len(errors)), (p.ANC, 1))

    def test_ear_detection(self):
        self.pod.sink = {"name": "s", "volume": 50, "default": True}
        self.say("0400040006000000")
        self.say("0400040006000001")
        self.say("0400040006000000")
        self.assertEqual(self.players.log, ["pause", "play"])

    def test_disconnect_keeps_last_battery(self):
        self.say("04000400040003020164020104016301010801110201")
        self.store.bluez.up = False
        self.store.sync()
        self.assertEqual(self.pod.cells["left"], p.Cell(99, False, True))
        self.assertEqual(self.pod.state, "off")

    def test_scenes(self):
        self.say("0400040009000d03000000")
        self.store.scene = None
        self.store.media.playing = True
        self.store.start_scene(self.pod, "sleep")
        self.assertEqual(self.buds.recv(99), p.control(p.MODE, p.ANC))
        self.assertTrue(self.store.sleep_at)
        self.store._asleep()
        self.assertEqual((self.store.media.log, self.store.scene), (["Pause"], None))

    def test_music_switches_mode(self):
        self.store.settings["smart"] = True
        self.say("0400040009000d03000000")
        self.say("0400040006000000")
        self.store.media.set(True)
        spin(900)
        self.assertEqual(self.buds.recv(99), p.control(p.MODE, p.ANC))

    def test_find_never_plays_into_an_ear(self):
        from pods import audio
        played, real = [], audio.play_find
        audio.play_find = lambda sink, side, done: played.append(side)
        try:
            self.pod.sink = {"name": "s", "volume": 50, "default": True}
            self.store.find(self.pod, "left")                 # nothing known yet
            for ears in ("0000", "0001", "0002"):
                self.say("040004000600" + ears)
                self.store.find(self.pod, "left")
            self.assertEqual(played, [])
            self.say("0400040006000101")
            self.store.find(self.pod, "left")
            self.assertEqual(played, ["left"])
        finally:
            audio.play_find = real

    def test_gestures_only_in_ear(self):
        self.store.set_gestures(True)
        self.assertIsNone(self.pod.head)
        self.say("0400040006000001")
        self.assertEqual(self.buds.recv(99), p.HEAD_START)
        self.say("0400040006000101")
        self.assertEqual(self.buds.recv(99), p.HEAD_STOP)
        self.assertIsNone(self.pod.head)

    def test_time_left(self):
        self.pod.trail = [(0, 80), (1200, 70)]
        self.assertEqual(self.pod.minutes_left(), 140)
        self.pod.trail = [(0, 80), (1200, 79)]
        self.assertIsNone(self.pod.minutes_left())


class Gestures(unittest.TestCase):
    def run_head(self, side, up, seconds=3):
        h = Head()
        return [g for i in range(seconds * 25) if (g := h.feed(i / 25, (0, 0, 0, side(i / 25), up(i / 25))))]

    def test_kinds(self):
        import math
        wave = lambda t: int(2500 * math.sin(2 * math.pi * 2 * t)) if 1 < t < 2.2 else 0
        still = lambda t: 60
        self.assertEqual(self.run_head(still, wave), ["nod"])
        self.assertEqual(self.run_head(wave, still), ["shake"])
        self.assertEqual(self.run_head(still, still), [])
        self.assertEqual(self.run_head(lambda t: 3000 if t > 1.5 else 0, still), [])       # just looking aside

    def test_parse(self):
        raw = bytearray(p.HEADER + bytes([0x17, 0]) + bytes(60))
        raw[45:47] = (-1000).to_bytes(2, "little", signed=True)
        raw[53:55] = (700).to_bytes(2, "little", signed=True)
        self.assertEqual(p.parse(bytes(raw)), ("head", (0, -1000, 0, 0, 700)))


class ExchangeTest(unittest.TestCase):
    def test_everything(self):
        import http.client, tempfile, urllib.parse as u
        from pods import phone
        with tempfile.TemporaryDirectory() as d:
            files, texts = [], []
            x = phone.Exchange(files.append, texts.append, d, "127.0.0.1")
            self.assertTrue(x.start())
            url = u.urlparse(x.url)

            def ask(method, path, body=None, **head):
                c = http.client.HTTPConnection(url.hostname, url.port, timeout=5)
                c.request(method, path, body, head)
                r = c.getresponse()
                return r.status, r.read()
            try:
                self.assertEqual(ask("GET", "/")[0], 404)
                self.assertEqual(ask("GET", "/wrong/")[0], 404)
                self.assertEqual(ask("POST", "/wrong/file", b"x")[0], 404)
                self.assertEqual(ask("GET", url.path)[0], 200)
                for name in ("../../böse.txt", "böse.txt", ".bashrc", ""):
                    self.assertEqual(ask("POST", url.path + "file", b"hallo", **{"X-Name": u.quote(name)})[0], 200)
                self.assertEqual(sorted(os.listdir(d)), ["File", "bashrc", "böse 2.txt", "böse.txt"])
                self.assertEqual(ask("GET", url.path + "get/0")[0], 404)
                x.offers = [os.path.join(d, "böse.txt")]
                self.assertEqual(ask("GET", url.path + "get/0"), (200, b"hallo"))
                self.assertEqual(ask("GET", url.path + "get/../../etc/passwd")[0], 404)
                self.assertEqual(ask("POST", url.path + "text", "Grüße".encode())[0], 200)
                s = socket.create_connection((url.hostname, url.port))      # upload that breaks off
                s.sendall(f"POST {url.path}file HTTP/1.1\r\nX-Name: halb\r\nContent-Length: 999\r\n\r\nabc".encode())
                s.close()
                spin(300)
                self.assertEqual((len(files), texts), (4, ["Grüße"]))
                self.assertEqual(len(os.listdir(d)), 4)
            finally:
                x.stop()


class RemoteTest(unittest.TestCase):
    """The touch screen against a stand-in for BlueZ on a private bus."""

    def setUp(self):
        from gi.repository import Gio
        from pods import remote
        self.Gio, self.r = Gio, remote
        self.daemon = Gio.TestDBus.new(Gio.TestDBusFlags.NONE)
        self.daemon.up()
        flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
        self.bluez, self.mine = (Gio.DBusConnection.new_for_address_sync(self.daemon.get_bus_address(), flags, None, None)
                                 for _ in range(2))
        self.calls, self.paired = [], True
        names = {"/": [remote.OBJECTS], "/org/bluez": ["org.bluez.AgentManager1"],
                 "/hci0": ["org.bluez.GattManager1", "org.bluez.LEAdvertisingManager1"]}
        arg = lambda t, d="in": f'<arg type="{t}" direction="{d}"/>'
        methods = {"GetManagedObjects": arg("a{oa{sa{sv}}}", "out"), "RegisterAgent": arg("o") + arg("s"),
                   "RequestDefaultAgent": arg("o"), "UnregisterAgent": arg("o"), "GetAll": arg("s") + arg("a{sv}", "out"),
                   "Get": arg("s") * 2 + arg("v", "out"), "Set": arg("s") * 2 + arg("v"), "Disconnect": "",
                   "RegisterApplication": arg("o") + arg("a{sv}"), "UnregisterApplication": arg("o"),
                   "RegisterAdvertisement": arg("o") + arg("a{sv}"), "UnregisterAdvertisement": arg("o")}
        body = "".join(f'<method name="{k}">{v}</method>' for k, v in methods.items())
        for path, ifaces in names.items():
            for i in ifaces:
                info = Gio.DBusNodeInfo.new_for_xml(f'<node><interface name="{i}">{body}</interface></node>').interfaces[0]
                self.bluez.register_object(path, info, self._bluez, None, None)
        info = Gio.DBusNodeInfo.new_for_xml(f'<node><interface name="{remote.DEVICE}"><method name="Disconnect"/>'
                                            '<property name="Alias" type="s" access="read"/><property name="Paired" type="b" '
                                            'access="read"/><property name="Trusted" type="b" access="readwrite"/></interface></node>').interfaces[0]
        self.bluez.register_object("/phone", info, self._bluez,
                                   lambda *a: {"Alias": GLib.Variant("s", "Test iPhone"), "Paired": GLib.Variant("b", self.paired),
                                               "Trusted": GLib.Variant("b", False)}[a[4]],
                                   lambda *a: self.calls.append(("Set", a[4])) or True)
        Gio.bus_own_name_on_connection(self.bluez, "org.bluez", Gio.BusNameOwnerFlags.NONE, None, None)
        self.remote = remote.Remote(lambda: None, self.mine)
        self.remote.start()
        self.wait(lambda: self.remote.state == "waiting")

    def tearDown(self):
        self.remote.stop()
        spin(50)
        for c in (self.bluez, self.mine):
            c.set_exit_on_close(False)
            c.close_sync(None)
        self.daemon.down()

    def _bluez(self, _b, _s, path, _i, method, args, call):
        self.calls.append((method, args.unpack()))
        out = None
        if method == "GetManagedObjects":
            v = GLib.Variant
            out = v("(a{oa{sa{sv}}})", ({"/hci0": {"org.bluez.Adapter1": {"Powered": v("b", True)}, "org.bluez.GattManager1": {},
                                                   "org.bluez.LEAdvertisingManager1": {}}},))
        call.return_value(out)

    def wait(self, test):
        for _ in range(100):
            if test():
                return
            spin(20)
        self.fail("timeout")

    def ask(self, path, iface, method, args):
        got = []

        def done(bus, res):
            try:
                got.append(bus.call_with_unix_fd_list_finish(res))
            except GLib.Error as e:
                got.append(e)
        self.bluez.call_with_unix_fd_list(self.mine.get_unique_name(), path, iface, method, args, None,
                                          self.Gio.DBusCallFlags.NONE, 3000, None, None, done)
        self.wait(lambda: got)
        return got[0]

    def subscribe(self, report):
        args = GLib.Variant("(a{sv})", ({"device": GLib.Variant("o", "/phone"), "mtu": GLib.Variant("q", 185)},))
        answer = self.ask(self.remote.inputs[report].path, self.r.CHAR, "AcquireNotify", args)
        if isinstance(answer, GLib.Error):
            return answer
        s = socket.socket(fileno=answer.out_fd_list.get(answer[0].unpack()[0]) if hasattr(answer, "out_fd_list")
                          else answer[1].get(answer[0].unpack()[0]))
        s.settimeout(1)
        return s

    def test_tree(self):
        tree = self.ask(self.r.ROOT, self.r.OBJECTS, "GetManagedObjects", None)[0].unpack()[0]
        chars = [v[self.r.CHAR] for v in tree.values() if self.r.CHAR in v]
        self.assertEqual(sum("notify" in c["Flags"] for c in chars), 4)
        path = next(k for k, v in tree.items() if v.get(self.r.CHAR, {}).get("UUID", "").startswith("00002a4b"))
        for offset in (0, 100):                 # long values are read in pieces
            got = self.ask(path, self.r.CHAR, "ReadValue", GLib.Variant("(a{sv})", ({"offset": GLib.Variant("q", offset)},)))
            self.assertEqual(bytes(got[0].unpack()[0]), self.r.REPORT_MAP[offset:])

    def test_pointer_and_keys(self):
        pointer, mouse, keys = (self.subscribe(r) for r in (self.r.POINTER, self.r.MOUSE, self.r.KEYS))
        self.assertEqual((self.remote.state, self.remote.name), ("ready", "Test iPhone"))

        def read(sock):
            sock.setblocking(False)
            out = []
            while True:
                try:
                    out.append(sock.recv(99))
                except BlockingIOError:
                    return out
        spot = lambda r: (r[0], round(int.from_bytes(r[1:3], "little") / self.r.FULL, 3), round(int.from_bytes(r[3:5], "little") / self.r.FULL, 3))
        signed = lambda b: b - 256 if b > 127 else b
        for x in (.1, .3, .5):
            self.remote.hover(x, .25)
            spin(20)
        self.assertEqual(read(pointer), [])     # the mouse is still on its way
        spin(60)
        self.assertEqual([spot(r) for r in read(pointer)], [(0, .5, .25)])
        self.remote.down(.5, .25)               # a click in no time still lasts a moment, and stays in place
        self.remote.up()
        self.assertEqual([spot(r) for r in read(pointer)], [(1, .5, .25)])
        spin(120)
        self.assertEqual([spot(r) for r in read(pointer)], [(0, .5, .25)])
        self.assertTrue(all(r == bytes(4) for r in read(mouse)))
        self.remote.down(.2, .8)                # somewhere else: first go there, then press
        self.assertEqual([spot(r) for r in read(pointer)], [(0, .2, .8)])
        spin(130)
        self.assertEqual([spot(r) for r in read(pointer)], [(1, .2, .8)])
        for i in range(1, 11):
            self.remote.move(.2, .8 - i * .04)
            spin(12)
        spin(100)
        self.assertEqual(read(pointer), [])     # setting the position would end the touch
        steps = [signed(r[2]) for r in read(mouse)]
        self.assertTrue(all(v <= 0 for v in steps))
        self.assertAlmostEqual(sum(self.r.between(-v, self.r.STEPS, self.r.POINTS) for v in steps), .4 * 844, delta=4)
        self.remote.release()
        up = spot(read(pointer)[0])
        self.assertEqual(up[:2], (0, .2))
        self.assertAlmostEqual(up[2], .4, delta=.01)
        read(mouse)
        self.remote.other_way = True
        self.remote.down(.2, up[2])
        self.remote.move(.3, .5)
        spin(30)
        self.remote.release()
        self.assertEqual([r[0] for r in read(mouse)], [1, 0])
        self.assertEqual([spot(r) for r in read(pointer)], [(1, .3, .5), (0, .3, .5)])
        self.remote.key(29, True)
        self.remote.key(46, True)               # Ctrl+C arrives as Command+C
        self.remote.key(46, True)
        self.remote.release()
        self.assertEqual([keys.recv(99) for _ in range(3)], [X("0800000000000000"), X("0800060000000000"), bytes(8)])
        pointer.close()
        self.wait(lambda: self.remote.state == "waiting")

    def test_gestures(self):
        pointer, hand = self.subscribe(self.r.POINTER), self.r.Hand(self.remote)

        def seen():
            pointer.setblocking(False)
            out = []
            while True:
                try:
                    r = pointer.recv(99)
                except BlockingIOError:
                    return out
                out.append((r[0], round(int.from_bytes(r[3:5], "little") / self.r.FULL, 2)))
        hand.scroll(.5, .5, 0, .01)             # too little to be more than an accidental tap
        spin(300)
        self.assertEqual(seen(), [])
        hand.scroll(.5, .5, 0, .2)
        spin(900)
        got = seen()
        self.assertEqual(got[:2], [(0, .5), (1, .5)])
        self.assertEqual((len(got), got[2][0]), (3, 0))
        self.assertAlmostEqual(got[2][1], .3, delta=.02)
        hand.scroll(.5, .5, 0, 1.5)             # longer than the screen
        spin(1900)
        got = seen()
        self.assertGreater(sum(b for b, _ in got), 1)
        self.assertTrue(all(.02 < y < .98 for _, y in got))
        hand.flick(.5, .5, 0, .2)               # part of a notch
        spin(450)
        self.assertEqual(seen(), [])
        steps = self.subscribe(self.r.MOUSE)
        hand.flick(.5, .5, 0, 1)
        spin(500)
        got = seen()
        self.assertEqual([b for b, _ in got], [0, 1, 0])
        self.assertAlmostEqual(got[1][1] - got[2][1], .11, delta=.02)
        steps.setblocking(False)
        moves = []
        while True:
            try:
                moves.append(steps.recv(99))
            except BlockingIOError:
                break
        ends = [256 - m[2] if m[2] else 0 for m in moves[-3:]]
        self.assertGreaterEqual(sum(ends), 8, ends)     # full speed until it lets go: 3 steps, 12 points, in 12 ms
        hand.switcher()
        spin(1300)
        got = seen()
        self.assertEqual(got[-2], (1, 1))
        self.assertAlmostEqual(got[-1][1], .58, delta=.02)

    def test_strangers_get_nothing(self):
        self.paired = False
        self.addCleanup(setattr, self.r, "PATIENCE", self.r.PATIENCE)
        self.r.PATIENCE = 400
        self.assertIsInstance(self.subscribe(self.r.POINTER), GLib.Error)
        self.assertEqual(self.remote.state, "waiting")

    def test_subscribes_while_pairing(self):
        self.paired = False
        GLib.timeout_add(700, lambda: setattr(self, "paired", True))
        self.assertIsInstance(self.subscribe(self.r.POINTER), socket.socket)
        self.assertEqual(self.remote.state, "ready")

    def test_pairing_needs_a_yes(self):
        seen = []
        for ok in (False, True):
            self.remote.on_pair = lambda name, code, answer: (seen.append((name, code)), answer(ok))
            got = self.ask(self.r.ROOT + "/agent", self.r.AGENT, "RequestConfirmation", GLib.Variant("(ou)", ("/phone", 4711)))
            self.assertEqual(isinstance(got, GLib.Error), not ok)
        self.assertEqual(seen, [("Test iPhone", "004711")] * 2)
        self.wait(lambda: ("Set", "Trusted") in self.calls)

    def test_withdraws(self):
        self.subscribe(self.r.POINTER)
        self.remote.stop()
        spin(200)
        names = [c[0] for c in self.calls]
        self.assertIn("UnregisterAdvertisement", names)
        self.assertIn("UnregisterApplication", names)
        self.assertNotIn("Disconnect", names)   # would also cut off music

    def test_places(self):
        place = self.r.place
        self.assertEqual(place(-3, 9), (0, 1))
        self.assertEqual([place(.25, .5, t) for t in range(3)], [(.25, .5), (.5, .25), (.5, .75)])
        self.assertEqual(self.r.step(1, 1)[:2], (0, 0))
        for d in (4, 30, 90, 500):
            x, y, cx, cy = self.r.step(-d, d / 3)
            self.assertLessEqual(-cx, d + .1)
            self.assertLess(x, 0)


HELPER = """
import json, socket, sys
s = socket.socket(fileno=int(sys.argv[1])); f = s.makefile("rwb")
def tell(**what):
    d = json.dumps(what).encode(); f.write(len(d).to_bytes(4, "big") + bytes(1) + d); f.flush()
tell(state="devmode")
for line in f:
    what = json.loads(line)
    if "end" in what: break
    if "moon" in what: tell(focus=what["moon"]); continue
    if "lose" in what: tell(state="nophone", again=True); break
    tell(state="failed", text=json.dumps(what))
"""


class DirectTest(unittest.TestCase):
    def setUp(self):
        from pods import direct, remote
        self.d, self.said = direct, []
        self.direct = direct.Direct(lambda: self.said.append(self.direct.state))
        self.hand = remote.Hand(self.direct)
        self.direct.command = lambda fd: [sys.executable, "-c", HELPER, str(fd)]
        self.addCleanup(self.direct.stop)

    def test_talks_to_the_helper(self):
        self.direct.start()
        for _ in range(100):
            spin(20)
            if self.direct.state == "devmode":
                break
        self.assertEqual(self.said, ["nophone", "devmode"])
        self.direct.send(files=1)
        spin(200)
        self.assertEqual((self.direct.state, self.direct.text), ("failed", '{"files": 1}'))
        proc = self.direct.proc
        self.direct.stop()
        self.assertEqual(proc.wait(3), 0)       # notices by itself that nobody listens
        self.direct.start()
        self.direct.send(end=1)
        spin(500)
        self.assertEqual((self.direct.state, self.direct.sock), ("failed", None))

    def test_begins_afresh_after_a_lost_connection(self):
        self.direct.start()
        spin(300)
        first = self.direct.proc
        self.direct.send(lose=1)
        spin(1200)
        self.assertIsNot(self.direct.proc, first)
        self.assertEqual((first.poll(), self.direct.state), (0, "devmode"))
        self.assertNotIn("off", self.said)
        self.assertNotIn("failed", self.said)

    def test_no_sound(self):
        def fails():
            raise GLib.Error("no loudspeaker")
        self.direct._speaker = fails
        self.direct._push(self.d.SOUND, bytes(8))
        self.direct._push(self.d.SOUND, bytes(8))
        self.direct._push(self.d.PICTURE, b"x")         # useless without a complete one before it
        self.assertEqual(self.direct.backlog, [])
        self.direct._push(self.d.KEY, b"a")
        self.direct._push(self.d.PICTURE, b"b")
        self.assertEqual(self.direct.backlog, [b"a", b"b"])

    def test_missing(self):
        self.direct.command = lambda fd: ["/nowhere/python"]
        self.direct.start()
        self.assertEqual(self.direct.state, "missing")

    def screen(self, rotation=0, size=(1170, 2532), shape=(1170, 2532)):
        class Inner(GObject.Object, Gdk.Paintable):
            do_get_intrinsic_width = lambda self: size[0]
            do_get_intrinsic_height = lambda self: size[1]
        self.direct.paintable = self.d.Picture(Inner())
        self.direct.paintable.fit(shape, rotation)
        self.sent, self.when = [], []
        self.direct.send = lambda **what: (self.sent.append(what), self.when.append(GLib.get_monotonic_time() / 1e6))
        return self.direct.paintable

    def test_touches(self):
        self.screen()
        self.hand.down(.5, .25)
        self.hand.move(.5, .25)                 # nothing new
        self.hand.move(.5, 2)
        self.hand.up()
        self.hand.up()
        self.assertEqual([(w["touch"], w["move"]) for w in self.sent], [
            ([[0, 32768, 16384, True]], False), ([[0, 32768, 65535, True]], True), ([[0, 32768, 65535, False]], False)])
        self.sent.clear()
        self.hand.pinch(.25, .5)
        self.direct.release()
        self.assertEqual([[t[0] for t in w["touch"]] for w in self.sent], [[0, 1], [0, 1]])
        self.assertEqual(self.sent[0]["touch"][1][1:], [49151, 32768, True])

    def test_wheel(self):
        self.screen()
        self.hand.flick(.5, .5, 0, 1)
        spin(40)
        self.hand.flick(.5, .5, 0, 1)           # a second one while the first is on its way
        self.hand.flick(.5, .5, 0, 1)
        spin(500)
        swipes, touch = [], []
        for w, when in zip(self.sent, self.when):
            touch.append((w["touch"][0][2] / 65535, when))
            if not w["touch"][0][3]:
                swipes.append(touch)
                touch = []
        self.assertEqual([round(s[0][0] - s[-1][0], 2) for s in swipes], [.11, .22])
        for s in swipes:                        # still fast when it lets go: about one screen per second
            self.assertGreater((s[-4][0] - s[-2][0]) / (s[-4][1] - s[-2][1]) * -1, .6)
            self.assertLess(s[-1][1] - s[-2][1], .005)
        self.sent.clear()
        self.hand.scroll(.5, .5, 0, .1)
        spin(60)
        self.hand.let_go()
        spin(40)
        self.assertEqual([w["touch"][0][3] for w in self.sent][-2:], [True, False])

    def test_edges(self):
        self.screen()
        for pull, x in ((self.hand.notifications, .3), (self.hand.control_center, .92)):
            self.sent.clear()
            pull()
            spin(400)
            spots = [w["touch"][0] for w in self.sent]
            self.assertLess(spots[0][2], 200)               # begins right at the edge
            self.assertGreater(spots[-1][2], 30000)
            self.assertEqual({round(s[1] / 65535, 2) for s in spots}, {x})
            self.assertFalse(spots[-1][3])

    def test_focus(self):
        import ast
        with open(os.path.join(self.d.HERE, "direct_helper.py")) as f:              # its other parts need pymobiledevice3
            part = next(n for n in ast.parse(f.read()).body if getattr(n, "name", "") == "focus")
        names = {}
        exec(compile(ast.Module([part], []), "helper", "exec"), names)
        line = "Delivering active mode update: pid=794, activeModeIdentifier=%s, connection=<BSXPC>"
        self.assertIs(names["focus"](line % "(null)"), False)
        self.assertIs(names["focus"](line % "com.apple.donotdisturb.mode.default"), True)
        self.assertIsNone(names["focus"]("Handling state update: (null)"))
        self.direct.start()
        spin(300)
        self.assertIsNone(self.direct.focus)
        for on in (True, False):
            self.direct.send(moon=on)
            spin(200)
            self.assertIs(self.direct.focus, on)

    def test_loudness(self):
        try:
            self.direct.sound = self.d.gst().parse_launch("appsrc name=in ! volume name=volume ! fakesink")
        except GLib.Error:
            self.skipTest("no GStreamer elements")
        out = self.direct.sound.get_by_name("volume")
        self.direct.loud(.5, True)
        self.assertEqual((out.props.volume, out.props.mute), (.125, True))

    def test_shapes(self):
        p = self.screen(size=(1184, 2544))      # padded to multiples of 16
        self.assertEqual((p.get_intrinsic_width(), p.get_intrinsic_height()), (1170, 2532))
        self.assertEqual(p.native(.1, .2), (.1, .2))
        p = self.screen(rotation=90)            # lying down, but still sent upright
        self.assertEqual((p.get_intrinsic_width(), p.get_intrinsic_height()), (2532, 1170))
        self.assertEqual(p.native(1, 0), (0, 0))        # its top left corner is now at the top right
        p = self.screen(rotation=-90)
        self.assertEqual(p.native(0, 1), (0, 0))
        p = self.screen(rotation=90, size=(2532, 1170))
        self.assertEqual((p.get_intrinsic_width(), p.native(.1, .2)), (2532, (.1, .2)))

    def test_shrunken_pictures(self):
        def lines(w, h, inside=30):
            return lambda y: bytes([inside]) * w + b"\x80" * (1000 - w) if y < h else b"\x80" * 1000
        self.assertEqual(self.d.filled(lines(1000, 2000), 1000, 2000), (1, 1))
        w, h = self.d.filled(lines(570, 930), 1000, 2000)
        self.assertAlmostEqual(w, .57, delta=.002)
        self.assertAlmostEqual(h, .465, delta=.002)
        self.assertEqual(self.d.filled(lines(1000, 2000, 128), 1000, 2000), (1, 1))     # a gray screen is no shrunken one

    def test_keys(self):
        self.screen()
        self.direct.key(29, True)               # Control alone does not bring up a keyboard
        self.assertEqual(self.sent, [])
        self.direct.key(46, True)
        self.direct.key(46, True)
        self.direct.release()
        self.direct.release()
        self.assertEqual([w["keys"] for w in self.sent], [[0xE3, 0x06], []])


if __name__ == "__main__":
    unittest.main()
