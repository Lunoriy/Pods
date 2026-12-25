import os, socket, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from gi.repository import GLib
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


if __name__ == "__main__":
    unittest.main()
