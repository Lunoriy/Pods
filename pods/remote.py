"""Control the mirrored iPhone: this computer becomes a Bluetooth LE mouse and keyboard (HID over GATT).

With AssistiveTouch on, iOS shows a pointer for mice. It places the pointer exactly where an absolute mouse says, so
nothing has to be calibrated. Everything goes through the D-Bus API of BlueZ and needs no root. How iOS treats the reports
was measured by the phoneuse and iphone-use projects.
"""
from bisect import bisect_left
import socket
import sys

from gi.repository import Gio, GLib

BLUEZ = "org.bluez"
DEVICE, ADAPTER = "org.bluez.Device1", "org.bluez.Adapter1"
PROPS, OBJECTS = "org.freedesktop.DBus.Properties", "org.freedesktop.DBus.ObjectManager"
SERVICE, CHAR, DESC = "org.bluez.GattService1", "org.bluez.GattCharacteristic1", "org.bluez.GattDescriptor1"
AGENT, ADVERT = "org.bluez.Agent1", "org.bluez.LEAdvertisement1"
ROOT = "/io/github/pods/hid"

KEYS, MOUSE, POINTER, CONSUMER = 1, 2, 3, 4      # report numbers
FULL = 32767                        # the absolute pointer runs from 0 to FULL on both axes
PATIENCE = 10000                    # ms to wait for a pairing in progress, iOS subscribes before BlueZ reports it
REST = 40                           # ms the mouse has to pause before the pointer of the iPhone follows
TICK = 12                           # ms between two reports, about one connection interval
SHORTEST = 60                       # ms a click lasts at least
HOME = 0x0040                       # consumer usage "Menu", the home button of iOS

BUTTONS = "0901 a100 0509 1901 2903 1500 2501 9503 7501 8102 9501 7505 8103 0501 0930 0931 "
# iPhones remember this map. After changing it, the computer may have to be forgotten and paired again on the iPhone.
# The absolute pointer has to come after the relative mouse: iOS takes the button from the last one.
REPORT_MAP = (
    bytes([0x05, 0x01, 0x09, 0x06, 0xA1, 0x01, 0x85, KEYS]) + bytes.fromhex(
        "0507 19e0 29e7 1500 2501 7501 9508 8102"                               # modifiers
        "9501 7508 8101"
        "9505 7501 0508 1901 2905 9102 9501 7503 9101"                          # LEDs, set by the iPhone
        "9506 7508 1500 2565 0507 1900 2965 8100 c0") +                         # six keys
    bytes([0x05, 0x01, 0x09, 0x02, 0xA1, 0x01, 0x85, MOUSE]) + bytes.fromhex(
        BUTTONS + "0938 1581 257f 7508 9503 8106 c0c0") +                       # steps in x and y, wheel
    bytes([0x05, 0x01, 0x09, 0x02, 0xA1, 0x01, 0x85, POINTER]) + bytes.fromhex(
        BUTTONS + "1500 26ff7f 7510 9502 8102 c0c0") +                          # position
    bytes([0x05, 0x0C, 0x09, 0x01, 0xA1, 0x01, 0x85, CONSUMER]) + bytes.fromhex(
        "1500 26ff03 1900 2aff03 7510 9501 8100 c0"))

# How far one step of the relative mouse moves on the screen, in points. Measured by phoneuse, iOS accelerates.
STEPS = (0, 1, 2, 3, 4, 5, 6, 8, 10, 12, 16, 20, 28)
POINTS = (0, 3.6, 6.9, 12.1, 17.6, 25.6, 33.3, 46.6, 62.1, 76.3, 104.1, 141.8, 199.7)

# Linux key codes -> HID usages. These are key positions, the iPhone applies its own layout.
KEYMAP = {code: 0x04 + "abcdefghijklmnopqrstuvwxyz".index(c)
          for row, start in (("qwertyuiop", 16), ("asdfghjkl", 30), ("zxcvbnm", 44)) for code, c in enumerate(row, start)}
KEYMAP |= {2 + i: 0x1E + i for i in range(10)} | {59 + i: 0x3A + i for i in range(10)} | {
    28: 0x28, 1: 0x29, 14: 0x2A, 15: 0x2B, 57: 0x2C, 12: 0x2D, 13: 0x2E, 26: 0x2F, 27: 0x30, 43: 0x31, 39: 0x33, 40: 0x34,
    41: 0x35, 51: 0x36, 52: 0x37, 53: 0x38, 58: 0x39, 87: 0x44, 88: 0x45, 110: 0x49, 102: 0x4A, 104: 0x4B, 111: 0x4C,
    107: 0x4D, 109: 0x4E, 106: 0x4F, 105: 0x50, 108: 0x51, 103: 0x52, 98: 0x54, 55: 0x55, 74: 0x56, 78: 0x57, 96: 0x58,
    79: 0x59, 80: 0x5A, 81: 0x5B, 75: 0x5C, 76: 0x5D, 77: 0x5E, 71: 0x5F, 72: 0x60, 73: 0x61, 82: 0x62, 83: 0x63, 86: 0x64}
# Control acts as Command, as everybody copying and pasting expects
MODIFIERS = {29: 0x08, 97: 0x80, 42: 0x02, 54: 0x20, 56: 0x04, 100: 0x40}


def between(value, table, result):
    """Straight lines between measured points, flat behind the last one"""
    i = bisect_left(table, value)
    if i == 0 or i == len(table):
        return result[min(i, len(table) - 1)]
    return result[i - 1] + (result[i] - result[i - 1]) * (value - table[i - 1]) / (table[i] - table[i - 1])


def step(dx, dy):
    """The mouse step for a distance in points, and what it really covers. Never too far, or a drag would tremble."""
    far = (dx * dx + dy * dy) ** .5
    if far < POINTS[1]:
        return 0, 0, 0, 0
    size = between(far, POINTS, STEPS)
    x, y = int(size * dx / far), int(size * dy / far)
    if not x and not y:
        x, y = (0, 1 if dy > 0 else -1) if abs(dy) > abs(dx) else (1 if dx > 0 else -1, 0)
    size = (x * x + y * y) ** .5
    covers = between(size, STEPS, POINTS)
    return x, y, covers * x / size, covers * y / size


def place(x, y, turn=0):
    """Position on the picture -> position for the iPhone, both 0…1. turn: 1 and 2 for a picture lying on its side"""
    x, y = min(1, max(0, x)), min(1, max(0, y))
    return ((x, y), (1 - y, x), (y, 1 - x))[turn]


XML = f"""<node>
<interface name="{OBJECTS}"><method name="GetManagedObjects"><arg type="a{{oa{{sa{{sv}}}}}}" direction="out"/></method></interface>
<interface name="{CHAR}">
 <method name="ReadValue"><arg type="a{{sv}}" direction="in"/><arg type="ay" direction="out"/></method>
 <method name="WriteValue"><arg type="ay" direction="in"/><arg type="a{{sv}}" direction="in"/></method>
 <method name="AcquireNotify"><arg type="a{{sv}}" direction="in"/><arg type="h" direction="out"/><arg type="q" direction="out"/></method>
 <method name="StartNotify"/><method name="StopNotify"/>
 <property name="UUID" type="s" access="read"/><property name="Service" type="o" access="read"/>
 <property name="Flags" type="as" access="read"/><property name="NotifyAcquired" type="b" access="read"/></interface>
<interface name="{DESC}">
 <method name="ReadValue"><arg type="a{{sv}}" direction="in"/><arg type="ay" direction="out"/></method>
 <property name="UUID" type="s" access="read"/><property name="Characteristic" type="o" access="read"/>
 <property name="Flags" type="as" access="read"/></interface>
<interface name="{SERVICE}"><property name="UUID" type="s" access="read"/><property name="Primary" type="b" access="read"/></interface>
<interface name="{ADVERT}"><method name="Release"/>
 <property name="Type" type="s" access="read"/><property name="ServiceUUIDs" type="as" access="read"/>
 <property name="Appearance" type="q" access="read"/><property name="Includes" type="as" access="read"/>
 <property name="Discoverable" type="b" access="read"/></interface>
<interface name="{AGENT}"><method name="Release"/><method name="Cancel"/>
 <method name="RequestConfirmation"><arg type="o" direction="in"/><arg type="u" direction="in"/></method>
 <method name="RequestAuthorization"><arg type="o" direction="in"/></method>
 <method name="AuthorizeService"><arg type="o" direction="in"/><arg type="s" direction="in"/></method></interface>
</node>"""
INFO = {i.name: i for i in Gio.DBusNodeInfo.new_for_xml(XML).interfaces}


def flat(uuid):
    return f"0000{uuid}-0000-1000-8000-00805f9b34fb"


def note(*what):
    """Goes to the journal. Only about the connection, never what is typed or touched."""
    print("remote:", *what, file=sys.stderr, flush=True)


class Input:
    """An input report: BlueZ hands out one end of a socket, every packet becomes a notification."""

    def __init__(self, path, size):
        self.path, self.empty, self.device = path, bytes(size), None
        self.sock, self.watch = None, 0

    def open(self, device, on_gone):
        self.close()
        self.sock, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.sock.setblocking(False)
        self.device = device

        def hung_up(*_):
            self.watch = 0
            self.close()
            on_gone()
            return False
        self.watch = GLib.io_add_watch(self.sock.fileno(), GLib.PRIORITY_DEFAULT, GLib.IOCondition.HUP | GLib.IOCondition.ERR,
                                       hung_up)
        return theirs

    def close(self):
        if self.watch:
            GLib.source_remove(self.watch)
        if self.sock:
            self.sock.close()
        self.sock, self.watch, self.device = None, 0, None

    def send(self, data):
        try:
            return bool(self.sock) and self.sock.send(data) == len(data)
        except OSError:
            return False


class Remote:
    """States: off, unavailable, waiting (visible for the iPhone), ready"""

    nimble = False          # it takes time to get the pointer somewhere else

    def __init__(self, on_change, bus=None):
        self.on_change, self.bus = on_change, bus
        self.on_pair = lambda name, code, answer: answer(False)     # code is None when there is nothing to compare
        self.state, self.name = "off", ""
        self.adapter, self.ids, self.values = None, [], {}
        self.inputs = {KEYS: Input(None, 8), MOUSE: Input(None, 4), POINTER: Input(None, 5), CONSUMER: Input(None, 2)}
        self.wanted, self.watching = False, 0
        self.size, self.other_way, self.timer = (390, 844), False, 0
        self.asking = None
        self._forget_pointer()

    def _set(self, state):
        if state != self.state:
            note("state", state)
            self.state = state
            self.on_change()

    # -- the GATT tree
    def _tree(self):
        read, secret = ["read"], ["encrypt-read"]
        report = "2a4d"
        return ((("1812"), (
            ("2a4a", read, bytes([0x11, 0x01, 0x00, 0x03]), None),                      # HID information
            ("2a4b", secret, REPORT_MAP, None),
            ("2a4c", ["write-without-response"], b"\0", None),                          # control point
            ("2a4e", ["read", "write-without-response"], b"\1", None),                  # protocol mode: reports
            (report, ["encrypt-read", "notify"], bytes(8), (KEYS, 1)),
            (report, ["encrypt-read", "encrypt-write", "write-without-response"], b"\0", (KEYS, 2)),
            (report, ["encrypt-read", "notify"], bytes(4), (MOUSE, 1)),
            (report, ["encrypt-read", "notify"], bytes(5), (POINTER, 1)),
            (report, ["encrypt-read", "notify"], bytes(2), (CONSUMER, 1)))),
            ("180f", (("2a19", read, b"\x64", None),)),                                 # battery
            ("180a", (("2a29", read, b"Pods", None),                                    # device information
                      ("2a50", read, bytes([0x02, 0x6B, 0x1D, 0x46, 0x02, 0x03, 0x00]), None))))

    def _build(self):
        s, o, b, strings = (lambda v: GLib.Variant("s", v)), (lambda v: GLib.Variant("o", v)), \
            (lambda v: GLib.Variant("b", v)), (lambda v: GLib.Variant("as", v))
        self.objects, self.values = {}, {}
        for i, (uuid, chars) in enumerate(self._tree()):
            service = f"{ROOT}/s{i}"
            self.objects[service] = {SERVICE: {"UUID": s(flat(uuid)), "Primary": b(True)}}
            for j, (kind, flags, value, ref) in enumerate(chars):
                path = f"{service}/c{j}"
                props = {"UUID": s(flat(kind)), "Service": o(service), "Flags": strings(flags)}
                self.values[path] = value
                if ref:
                    self.objects[path + "/d0"] = {DESC: {"UUID": s(flat("2908")), "Characteristic": o(path), "Flags": strings(["read"])}}
                    self.values[path + "/d0"] = bytes(ref)
                if "notify" in flags:
                    props["NotifyAcquired"] = b(False)
                    self.inputs[ref[0]].path = path
                self.objects[path] = {CHAR: props}
        self.advert = {"Type": s("peripheral"), "ServiceUUIDs": strings([flat("1812")]), "Includes": strings(["local-name"]),
                       "Appearance": GLib.Variant("q", 0x03C2), "Discoverable": b(True)}

    def _export(self, path, iface):
        self.ids.append(self.bus.register_object(path, INFO[iface], self._called, self._read_property, None))

    # -- switching on and off
    def start(self):
        if self.wanted:
            return
        self.wanted = True
        if not self.bus:
            try:
                self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
            except GLib.Error:
                return self._set("unavailable")
        self._build()
        self._export(ROOT, OBJECTS)
        self._export(ROOT + "/advert", ADVERT)
        self._export(ROOT + "/agent", AGENT)
        for path, ifaces in self.objects.items():
            self._export(path, next(iter(ifaces)))
        self.watching = Gio.bus_watch_name_on_connection(self.bus, BLUEZ, Gio.BusNameWatcherFlags.NONE,
                                                         lambda *_: self._register(), lambda *_: self._gone())

    def _ask(self, path, iface, method, args=None, done=None):
        def finish(bus, result):
            try:
                value, error = bus.call_finish(result).unpack(), None
            except GLib.Error as e:
                value, error = None, e.message
            if done:
                done(value, error)
        self.bus.call(BLUEZ, path, iface, method, args, None, Gio.DBusCallFlags.NONE, 20000, None, finish)

    def _register(self):
        def found(value, _error):
            if not self.wanted:
                return
            tree = value[0] if value else {}
            self.adapter = next((k for k, v in tree.items() if v.get(ADAPTER, {}).get("Powered") and
                                 "org.bluez.GattManager1" in v and "org.bluez.LEAdvertisingManager1" in v), None)
            if not self.adapter:
                return self._set("unavailable")
            none = {}
            self._ask("/org/bluez", "org.bluez.AgentManager1", "RegisterAgent", GLib.Variant("(os)", (ROOT + "/agent", "DisplayYesNo")),
                      lambda _v, e: e or self._ask("/org/bluez", "org.bluez.AgentManager1", "RequestDefaultAgent",
                                                   GLib.Variant("(o)", (ROOT + "/agent",))))
            self._ask(self.adapter, "org.bluez.GattManager1", "RegisterApplication", GLib.Variant("(oa{sv})", (ROOT, none)), shown)

        def shown(_value, error):
            if error or not self.wanted:
                return self._set("unavailable" if self.wanted else "off")
            self._ask(self.adapter, "org.bluez.LEAdvertisingManager1", "RegisterAdvertisement",
                      GLib.Variant("(oa{sv})", (ROOT + "/advert", {})),
                      lambda _v, e: self.wanted and self.state != "ready" and self._set("unavailable" if e else "waiting"))
        self._ask("/", OBJECTS, "GetManagedObjects", None, found)

    def stop(self):
        """Takes the mouse and keyboard away. The iPhone stays connected: after hanging up it may take half a
        minute to come back, and its sound may be playing on this computer."""
        if not self.wanted:
            return
        self.release()
        self.wanted = False
        self._answer(False)
        for i in self.inputs.values():
            i.close()
        if self.watching:
            Gio.bus_unwatch_name(self.watching)
            self.watching = 0
        if self.adapter:
            one = GLib.Variant("(o)", (ROOT + "/advert",))
            self._ask(self.adapter, "org.bluez.LEAdvertisingManager1", "UnregisterAdvertisement", one)
            self._ask(self.adapter, "org.bluez.GattManager1", "UnregisterApplication", GLib.Variant("(o)", (ROOT,)))
            self._ask("/org/bluez", "org.bluez.AgentManager1", "UnregisterAgent", GLib.Variant("(o)", (ROOT + "/agent",)))
        for n in self.ids:
            self.bus.unregister_object(n)
        self.ids, self.adapter, self.name = [], None, ""
        if self.bus:
            self.bus.flush_sync()
        self._set("off")

    def _gone(self):
        for i in self.inputs.values():
            i.close()
        self._forget_pointer()
        self.adapter = None
        self._answer(False)
        if self.wanted:
            self._set("unavailable")

    # -- requests from BlueZ
    def _read_property(self, _bus, _sender, path, iface, name):
        if iface == ADVERT:
            return self.advert.get(name)
        return self.objects.get(path, {}).get(iface, {}).get(name)

    def _called(self, _bus, _sender, path, iface, method, args, call):
        args = args.unpack()
        if method in ("ReadValue", "WriteValue"):
            options = args[-1]
            note(method, path[len(ROOT):], options.get("link", "?"), "offset", options.get("offset", 0), "mtu", options.get("mtu", "?"))
        elif iface != OBJECTS:
            note(method, path[len(ROOT):])
        if method == "GetManagedObjects":
            call.return_value(GLib.Variant("(a{oa{sa{sv}}})", (self.objects,)))
        elif method == "ReadValue":
            value = self.values.get(path, b"")[args[0].get("offset", 0):]
            call.return_value(GLib.Variant("(ay)", (value,)))
        elif method == "AcquireNotify":
            self._subscribe(path, args[0], call)
        elif iface == AGENT and method.startswith("Request"):
            self._pair(args[0], args[1] if len(args) > 1 else None, call)
        elif method == "AuthorizeService":
            self._paired(args[0], lambda ok: self._reply(call, ok))
        else:
            if method == "Cancel":
                self._answer(False)
            call.return_value(None)             # LEDs, suspend, protocol mode: nothing to do

    @staticmethod
    def _reply(call, ok):
        if ok:
            call.return_value(None)
        else:
            call.return_dbus_error("org.bluez.Error.Rejected", "Not allowed")

    def _paired(self, device, done, patience=0):
        """An iPhone that is turned away does not ask again before the next connection, so give it some time."""
        def got(value, _error):
            if value and (value[0].get("Paired") or value[0].get("Bonded")):
                done(value[0])
            elif patience > 0 and self.wanted:
                GLib.timeout_add(200, lambda: self._paired(device, done, patience - 200) and False)
            else:
                done(None)
        self._ask(device, PROPS, "GetAll", GLib.Variant("(s)", (DEVICE,)), got)

    def _subscribe(self, path, options, call):
        report = next((i for i in self.inputs.values() if i.path == path), None)
        device = options.get("device", "")

        def go(props):
            note("subscribe", path[len(ROOT):], "paired", bool(props))
            if not props or not report or not self.wanted:
                return call.return_dbus_error("org.bluez.Error.NotPermitted", "Pair first")
            theirs = report.open(device, self._hung_up)
            fds = Gio.UnixFDList.new()
            fds.append(theirs.fileno())         # keeps its own copy
            theirs.close()
            call.return_value_with_unix_fd_list(GLib.Variant("(hq)", (0, options.get("mtu", 23))), fds)
            if report is self.inputs[POINTER]:
                self.name = str(props.get("Alias") or props.get("Name") or "iPhone")
                self._forget_pointer()
                self._set("ready")
        if device:
            self._paired(device, go, PATIENCE)
        else:
            go(None)

    def _hung_up(self):
        if self.wanted and not self.inputs[POINTER].sock:
            self._forget_pointer()
            self._set("waiting")

    # -- pairing: the user compares the code and decides
    def _pair(self, device, code, call):
        self._answer(False)
        self.asking = call

        def answer(ok):
            if self.asking is call:
                if ok:
                    self._ask(device, PROPS, "Set", GLib.Variant("(ssv)", (DEVICE, "Trusted", GLib.Variant("b", True))))
                self._answer(ok)
        self._ask(device, PROPS, "Get", GLib.Variant("(ss)", (DEVICE, "Alias")),
                  lambda v, _e: self.asking is call and self.on_pair(
                      v[0] if v else "iPhone", None if code is None else f"{code:06d}", answer))

    def _answer(self, ok):
        call, self.asking = self.asking, None
        if call:
            self._reply(call, ok)

    # -- the pointer. Positions are fractions of the screen
    def _forget_pointer(self):
        """phase: free, aiming (the pointer has to arrive before it may press) or holding"""
        self.phase, self.lifting = "free", False
        self.at, self.sent, self.since = (.5, .5), None, 0
        self.pressed, self.modifiers = [], 0

    def _point(self, pos, button):
        x, y = (round(v * FULL) for v in pos)
        self.inputs[POINTER].send(bytes([button]) + x.to_bytes(2, "little") + y.to_bytes(2, "little"))
        self.sent = pos

    def _run(self):
        if not self.timer:
            self.timer = GLib.timeout_add(TICK, self._tick)

    def hover(self, x, y):
        """The pointer comes along when the mouse pauses. Chasing it all the way would show a second one trailing behind,
        and the iPhone would have to send every step as a new picture."""
        if self.phase == "free" and (x, y) != self.at:
            self.at, self.since = (x, y), GLib.get_monotonic_time() // 1000 + REST
            self._run()

    def down(self, x, y):
        again = self.phase == "holding"
        self._lift()
        self.at = (x, y)
        now = GLib.get_monotonic_time() // 1000
        far = max(abs(a - b) for a, b in zip(self.at, self.sent)) if self.sent else 1
        # iOS drops a press that also moves the pointer. A tiny rest is made up for as a drag.
        if far > .01:
            self._point(self.at, 0)
        self.phase, self.since = "aiming", now + (100 if far > .05 else 40 if far > .01 or again else 0)
        self._run()
        if self.since == now:
            self._press()

    def move(self, x, y):
        if self.phase != "free" and not self.lifting:
            self.at = (x, y)

    def up(self):
        if self.phase != "free":
            self.lifting = True

    def _press(self):
        self.phase, self.since, self.waited = "holding", GLib.get_monotonic_time() // 1000, 0
        self.touch = self.origin = self.sent
        self.rest, self.pace = (0, 0), 0
        if self.other_way:
            self.inputs[MOUSE].send(bytes([1, 0, 0, 0]))
        else:
            self._point(self.sent, 1)

    def _tick(self):
        now = GLib.get_monotonic_time() // 1000
        if self.phase == "aiming":
            if now >= self.since:
                self._press()
        elif self.phase == "holding":
            ahead = sum((r + (a - o) * s) ** 2 for r, a, o, s in zip(self.rest, self.at, self.origin, self.size)) ** .5
            # Lift right with the last big step. After a short rest or a tiny step, iOS sees no momentum.
            arrived = self.lifting and not self.other_way and ahead < .6 * self.pace or self._drag()
            self.waited += self.lifting
            if self.lifting and now - self.since >= SHORTEST and (arrived or self.waited > 6):
                self._lift()
        elif self.at != self.sent:
            if now >= self.since:
                self._point(self.at, 0)
        else:
            self.timer = 0
            return False
        return True

    def _drag(self):
        """A held pointer only follows relative steps: iOS ends the touch when the position is set. Returns whether it arrived."""
        if self.other_way:
            if self.at != self.touch:
                self._point(self.at, 1)
                self.touch = self.at
            return True
        self.rest = tuple(r + (a - o) * s for r, a, o, s in zip(self.rest, self.at, self.origin, self.size))
        self.origin = self.at
        x, y, *covers = step(*self.rest)
        self.inputs[MOUSE].send(bytes([0, x & 0xFF, y & 0xFF, 0]))      # also without motion, the rhythm counts
        self.rest = tuple(r - c for r, c in zip(self.rest, covers))
        self.pace = sum(c * c for c in covers) ** .5
        self.touch = tuple(min(1, max(0, t + c / s)) for t, c, s in zip(self.touch, covers, self.size))
        return sum(r * r for r in self.rest) < POINTS[1] ** 2

    def _lift(self):
        if self.phase == "holding":
            if self.other_way:
                self.inputs[MOUSE].send(bytes(4))
            self._point(self.touch, 0)
            self.at = self.touch                # stay until the mouse moves again
        self.phase, self.lifting = "free", False

    # -- keys
    def key(self, code, pressed):
        """code: Linux key code. Returns whether the iPhone gets it."""
        if code in MODIFIERS:
            bit = MODIFIERS[code]
            self.modifiers = self.modifiers | bit if pressed else self.modifiers & ~bit
        elif code in KEYMAP:
            usage = KEYMAP[code]
            if pressed == (usage in self.pressed):
                return True                     # key repeat is up to the iPhone
            if pressed:
                self.pressed = (self.pressed + [usage])[-6:]
            else:
                self.pressed.remove(usage)
        else:
            return False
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
        self.inputs[KEYS].send(bytes([self.modifiers, 0]) + bytes(self.pressed).ljust(6, b"\0"))

    def release(self):
        """Lift everything, for example when the window loses the focus."""
        self._lift()
        if self.pressed or self.modifiers:
            self.pressed, self.modifiers = [], 0
            self._send_keys()

    def consumer(self, usage):
        self.inputs[CONSUMER].send(usage.to_bytes(2, "little"))
        GLib.timeout_add(45, lambda: self.inputs[CONSUMER].send(bytes(2)) and False)

    def home(self):
        self.consumer(HOME)

    def button(self, name):
        self.consumer({"volume-up": 0xE9, "volume-down": 0xEA}[name])


class Hand:
    """Gestures on the picture, in fractions of its width and height."""

    def __init__(self, remote):
        self.remote, self.wide, self.turn = remote, False, 0
        self.timer, self.path = 0, []
        self.pos, self.goal, self.still, self.touching, self.done = None, None, 0, False, False
        self.swing, self.owed, self.turned, self.end, self.mouse = None, (0, 0), 0, None, (.5, .5)

    def _at(self, x, y):
        return place(x, y, self.turn if self.wide else 0)

    def shape(self, wide):
        self.wide = wide
        self.remote.size = (844, 390) if wide and not self.turn else (390, 844)

    def hover(self, x, y):
        if not self.timer:
            self.remote.hover(*self._at(x, y))

    def stop(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.remote.up()
        self.timer, self.path, self.pos, self.swing, self.owed = 0, [], None, None, (0, 0)

    def down(self, x, y):
        self.stop()
        self.remote.down(*self._at(x, y))

    def pinch(self, x, y):
        """Two fingers, only over the direct connection"""
        self.stop()
        self.remote.down(*self._at(x, y), 2)

    def move(self, x, y):
        self.remote.move(*self._at(x, y))

    def up(self):
        self.remote.up()

    # -- prepared gestures
    def play(self, path):
        """path: [(x, y)], one point every 10 ms"""
        self.stop()
        self.path, self.begun = list(path), GLib.get_monotonic_time()
        self.remote.down(*self._at(*self.path[0]))
        self.timer = GLib.timeout_add(10, self._next)

    def _next(self):
        if self.remote.phase == "aiming":
            self.begun = GLib.get_monotonic_time()
            return True
        now = (GLib.get_monotonic_time() - self.begun) // 10000         # by the clock, timers may come late
        self.remote.move(*self._at(*self.path[min(now, len(self.path) - 1)]))
        if now < len(self.path):
            return True
        self.timer, self.path = 0, []
        self.remote.up()
        return False

    def hold(self, x, y):
        self.play([(x, y)] * 70)

    def switcher(self):
        """Up from the lower edge, and rest: shows the open apps."""
        up = [(.5, 1 - .42 * (1 - (1 - i / 24) ** 2)) for i in range(25)]
        self.play(up + [up[-1]] * 50)

    def pull(self, x, down):
        """From the upper edge: notifications on the left and in the middle, Control Center on the right"""
        self.play([(x, .002)] * 4 + [(x, .002 + down * i / 18) for i in range(1, 19)])

    def notifications(self):
        self.pull(.3, .7)

    def control_center(self):
        self.pull(.92, .5)

    # -- every notch of a wheel is a short, quick swipe. iOS adds the momentum, and apps like TikTok turn the page
    def flick(self, x, y, nx, ny):
        """nx, ny: notches, also parts of them"""
        now = GLib.get_monotonic_time() // 1000
        if self.path:
            return
        if self.timer and not self.swing:
            self.stop()
        if now - self.turned > 400 and not self.swing:
            self.owed = 0, 0
        self.turned, self.mouse = now, (x, y)
        self.owed = self.owed[0] + nx, self.owed[1] + ny
        if not self.swing and self._wind():
            self.timer = GLib.timeout_add(10, self._swing)

    def _wind(self):
        """Begin a swipe for all notches so far. Many at once make it longer and faster."""
        axis = abs(self.owed[1]) >= abs(self.owed[0])
        notches = max(-3, min(3, self.owed[axis]))
        if abs(notches) < .5:
            return False
        self.owed = 0, 0
        way = -notches * (.11 if axis else .24)
        spot = list(self.mouse)
        if not self.remote.nimble and self.end and max(abs(a - b) for a, b in zip(self.end[:2], spot)) < .3 \
                and GLib.get_monotonic_time() // 1000 - self.end[2] < 700:
            spot = list(self.end[:2])           # go on from there instead of travelling back first
        if not .08 < spot[axis] + way < .92:
            spot[axis] = .5 - way / 2 if abs(way) > .3 else .75 if way < 0 else .25
        spot = [min(.92, max(.08, v)) for v in spot]
        self.swing = [spot, axis, way, 90 + 15 * (abs(notches) - 1), None]
        self.remote.down(*self._at(*spot))
        return True

    def _swing(self):
        spot, axis, way, lasts, begun = self.swing
        now = GLib.get_monotonic_time() // 1000
        if begun is None:
            if self.remote.phase == "aiming":
                return True
            self.swing[4] = begun = now
        if begun:
            part = min(1, (now - begun) / lasts)
            pos = list(spot)
            pos[axis] += way * part
            self.remote.move(*self._at(*pos))
            if part < 1:
                return True
            self.remote.up()
            self.end, self.swing[4] = (*pos, now), 0
        if not self.remote.nimble and self.remote.phase != "free":      # the last step is still on its way
            return True
        if self._wind():
            return True
        self.timer, self.swing = 0, None
        return False

    # -- fingers on a touchpad hold the page
    def let_go(self):
        self.done = True

    def scroll(self, x, y, dx, dy):
        if self.path or self.swing:
            return
        self.done = False
        if self.pos is None:
            self.pos = self.goal = (min(.88, max(.12, x)), min(.8, max(.2, y)))
            self.touching = False
        self.goal = (self.goal[0] - dx, self.goal[1] - dy)
        # iOS takes a press that hardly moves for a tap, so wait for a real distance
        if not self.touching and max(abs(a - b) for a, b in zip(self.goal, self.pos)) < .025:
            if not self.timer:
                self.timer = GLib.timeout_add(250, self._forget)
            return
        if not self.touching:
            if self.timer:
                GLib.source_remove(self.timer)
            self.touching, self.still = True, 0
            self.remote.down(*self._at(*self.pos))
            self.timer = GLib.timeout_add(10, self._pull)
        self.still = 0

    def _forget(self):
        self.timer, self.pos = 0, None
        return False

    def _pull(self):
        if self.remote.phase == "aiming":
            return True
        quick = 1 if self.done else .7 if self.remote.nimble else .26
        step = [(g - p) * quick for g, p in zip(self.goal, self.pos)]
        self.pos = tuple(p + s for p, s in zip(self.pos, step))
        if not all(.06 < p < .94 for p in self.pos):        # out of room: lift and go on from the other side
            rest = [g - p for g, p in zip(self.goal, self.pos)]
            self.remote.up()
            self.pos = tuple(.5 if .06 < p < .94 else .82 if r < 0 else .18 for p, r in zip(self.pos, rest))
            self.goal = tuple(p + r for p, r in zip(self.pos, rest))
            self.remote.down(*self._at(*self.pos))
            return True
        self.remote.move(*self._at(*self.pos))
        self.still = self.still + 1 if max(map(abs, step)) < .0006 else 0
        if self.still < 7 and not self.done:
            return True
        self.remote.up()
        self.timer, self.pos = 0, None
        return False
