"""BlueZ over D-Bus: finds AirPods, connects them and listens for their battery adverts."""
from gi.repository import Gio, GLib

from . import models, protocol

BLUEZ, DEVICE, ADAPTER = "org.bluez", "org.bluez.Device1", "org.bluez.Adapter1"
PROPS, OBJECTS = "org.freedesktop.DBus.Properties", "org.freedesktop.DBus.ObjectManager"
NEAR = -72   # dBm; weaker adverts probably belong to somebody else


class Bluez:
    """Calls on_change() when a device appears, changes or goes, on_advert(product, cells) for adverts."""

    def __init__(self, on_change, on_advert):
        self.on_change, self.on_advert = on_change, on_advert
        self.objects, self.adapters = {}, {}
        self.scanning = None
        self.bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        for iface, signal, fn in ((PROPS, "PropertiesChanged", self._changed),
                                  (OBJECTS, "InterfacesAdded", self._added),
                                  (OBJECTS, "InterfacesRemoved", self._removed)):
            self.bus.signal_subscribe(BLUEZ, iface, signal, None, None, Gio.DBusSignalFlags.NONE, fn)
        Gio.bus_watch_name_on_connection(self.bus, BLUEZ, Gio.BusNameWatcherFlags.NONE,
                                         lambda *_: self.reload(), lambda *_: self._gone())

    def reload(self):
        try:
            tree = self.bus.call_sync(BLUEZ, "/", OBJECTS, "GetManagedObjects", None,
                                      GLib.VariantType("(a{oa{sa{sv}}})"), Gio.DBusCallFlags.NONE, 5000, None).unpack()[0]
        except GLib.Error:
            tree = {}
        self.objects = {k: dict(v[DEVICE]) for k, v in tree.items() if DEVICE in v}
        self.adapters = {k: dict(v[ADAPTER]) for k, v in tree.items() if ADAPTER in v}
        self.on_change()

    def _gone(self):
        self.objects, self.adapters, self.scanning = {}, {}, None
        self.on_change()

    @property
    def powered(self):
        return any(a.get("Powered") for a in self.adapters.values())

    def airpods(self):
        """[(path, properties, model)] for every paired set."""
        found = []
        for path, d in self.objects.items():
            if d.get("Paired"):
                model = models.identify(d.get("Modalias"), d.get("UUIDs", ()), d.get("Name", ""))
                if model:
                    found.append((path, d, model))
        return found

    # -- signals
    def _changed(self, _bus, _sender, path, _iface, _signal, args):
        iface, new, gone = args.unpack()
        store = self.objects if iface == DEVICE else self.adapters if iface == ADAPTER else None
        if store is None or path not in store:
            return
        store[path].update(new)
        for key in gone:
            store[path].pop(key, None)
        self._advert(store[path], new)
        if iface == ADAPTER or store[path].get("Paired"):
            if set(new) - {"RSSI", "ManufacturerData", "TxPower", "Discovering"}:
                self.on_change()

    def _added(self, _bus, _sender, _path, _iface, _signal, args):
        path, ifaces = args.unpack()
        if DEVICE in ifaces:
            self.objects[path] = dict(ifaces[DEVICE])
            self._advert(self.objects[path], ifaces[DEVICE])
            if self.objects[path].get("Paired"):
                self.on_change()
        if ADAPTER in ifaces:
            self.adapters[path] = dict(ifaces[ADAPTER])
            self.on_change()

    def _removed(self, _bus, _sender, _path, _iface, _signal, args):
        path, ifaces = args.unpack()
        if (DEVICE in ifaces and self.objects.pop(path, {}).get("Paired")) or \
           (ADAPTER in ifaces and self.adapters.pop(path, None) is not None):
            self.on_change()

    def _advert(self, device, new):
        raw = new.get("ManufacturerData", {}).get(models.APPLE)
        if raw and device.get("RSSI", -127) >= NEAR:
            seen = protocol.parse_advert(bytes(raw))
            if seen:
                self.on_advert(*seen)

    # -- actions
    def _call(self, path, iface, method, args=None, done=None, timeout=30000):
        def finish(bus, res):
            error = None
            try:
                bus.call_finish(res)
            except GLib.Error as e:
                error = e.message.split(": ", 1)[-1]
            if done:
                done(error)
        self.bus.call(BLUEZ, path, iface, method, args, None, Gio.DBusCallFlags.NONE, timeout, None, finish)

    def connect(self, path, done):
        self._call(path, DEVICE, "Connect", None, done)

    def disconnect(self, path, done):
        self._call(path, DEVICE, "Disconnect", None, done)

    def set_alias(self, path, name):
        self._call(path, PROPS, "Set", GLib.Variant("(ssv)", (DEVICE, "Alias", GLib.Variant("s", name))))

    def scan(self, on):
        """Listen for LE adverts. BlueZ ends our session by itself when the app exits."""
        if not on and self.scanning:
            self._call(self.scanning, ADAPTER, "StopDiscovery")
            self.scanning = None
        elif on and not self.scanning:
            path = next((k for k, a in self.adapters.items() if a.get("Powered")), None)
            if path:
                self.scanning = path
                flt = {"Transport": GLib.Variant("s", "le"), "DuplicateData": GLib.Variant("b", True)}
                self._call(path, ADAPTER, "SetDiscoveryFilter", GLib.Variant("(a{sv})", (flt,)))
                self._call(path, ADAPTER, "StartDiscovery", None, self._scan_started)

    def _scan_started(self, error):
        if error:
            self.scanning = None
