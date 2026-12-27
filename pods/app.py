import argparse
import os
import sys

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, VERSION, protocol as p  # noqa: E402
from .desk import Desk  # noqa: E402
from .store import Settings, Store  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))


def stamp():
    """Changes with every update of the installed files"""
    return max((os.stat(os.path.join(HERE, f)).st_mtime_ns for f in os.listdir(HERE) if f.endswith((".py", ".css"))), default=0)


def parser():
    a = argparse.ArgumentParser(prog="pods", description="Control AirPods on Linux")
    a.add_argument("--mode", choices=[*p.MODES, "next"], help="switch noise control")
    a.add_argument("--battery", action="store_true", help="print battery levels")
    a.add_argument("--background", action="store_true", help="start without a window")
    a.add_argument("--demo", action="store_true", help="start with simulated AirPods")
    a.add_argument("--version", action="version", version=VERSION)
    return a


class App(Adw.Application):
    def __init__(self, demo=False):
        flags = Gio.ApplicationFlags.HANDLES_COMMAND_LINE
        super().__init__(application_id=APP_ID, flags=flags | Gio.ApplicationFlags.NON_UNIQUE if demo else flags)
        self.demo, self.window, self.store = demo, None, None
        self.stamp, self.renew = stamp(), False

    def do_startup(self):
        Adw.Application.do_startup(self)
        css = Gtk.CssProvider()
        css.load_from_path(os.path.join(HERE, "style.css"))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1)
        if self.demo:
            from .demo import DemoBluez, DemoLink, DemoMedia
            settings = Settings(os.path.join(GLib.get_user_runtime_dir(), "pods-demo", "settings.json"))
            self.store = Store(settings, DemoBluez, DemoLink, media=DemoMedia)
        else:
            self.store = Store(Settings())
        self.desk = Desk(self.store.settings, self._desk_changed, self._desk_guest)
        self.store.on_notify = self.notify_user
        self.store.on_error = self.error
        self.set_appearance(self.store.settings["look"], False)
        GLib.timeout_add_seconds(3, lambda: self.store.refresh_audio() if self.store.visible or
                                 self.store.active() else True)
        self.hold()

    def do_command_line(self, line):
        args = parser().parse_args(line.get_arguments()[1:])
        if args.mode or args.battery:
            return self._remote(line, args)
        if self.store.settings["desk"] and not self.demo:
            self.desk.start()
        if not args.background:
            self.show()
        return 0

    def do_shutdown(self):
        if self.window:
            self.window.phone.close()
        self.desk.stop()
        Adw.Application.do_shutdown(self)

    def do_activate(self):
        self.show()

    def show(self):
        if not (self.window and self.window.get_visible()) and stamp() != self.stamp:
            self.renew = True               # updated while it ran in the background: main() starts the new version
            self.quit()
            return
        if not self.window:
            from .window import Window
            self.window = Window(self, self.store)
        self.window.present()

    def _desk_changed(self):
        if self.window:
            self.window.phone.desk_changed()

    def _desk_guest(self):
        self.notify_user("desk", "An iPhone is using this computer", "Not you? Open Pods, iPhone, and ask for a new code.")

    def _remote(self, line, args):
        """Shortcut commands. A fresh process first needs a moment to reach the AirPods."""
        fresh = not line.get_is_remote()
        tries = [0]

        def act():
            pod = self.store.active()
            tries[0] += 1
            have = pod and pod.ready and (p.MODE in pod.controls if args.mode else pod.cells)
            if not have and tries[0] < 60 and (pod or fresh and tries[0] < 4):
                return True
            code = 0
            if not have:
                line.printerr_literal("No controllable AirPods connected.\n")
                code = 1
            elif args.battery:
                names = {"left": "Left", "right": "Right", "case": "Case", "headset": "Battery"}
                line.print_literal("".join(f"{names[k]}: {c.level} %{" (charging)" if c.charging else ''}"
                                           f"{" (last seen)" if c.stale else ''}\n" for k, c in pod.cells.items()))
            elif args.mode == "next":
                self.store.next_mode(pod)
            elif p.MODES[args.mode] in pod.modes() or args.mode == "off" and pod.model.anc:
                self.store.pick_mode(pod, p.MODES[args.mode])
            else:
                line.printerr_literal(f"{pod.model.name} does not support this mode.\n")
                code = 1
            line.set_exit_status(code)
            line.done()
            if fresh:
                GLib.timeout_add(500, lambda: self.quit() and False)
            return False
        GLib.timeout_add(150, act)
        return 0

    def set_appearance(self, value, save=True):
        self.look = value
        scheme = {"light": Adw.ColorScheme.FORCE_LIGHT, "auto": Adw.ColorScheme.DEFAULT}
        Adw.StyleManager.get_default().set_color_scheme(scheme.get(value, Adw.ColorScheme.FORCE_DARK))
        from .widgets import dress
        for w in self.get_windows():
            dress(w)
        if save:
            self.store.settings.put("look", value)

    def notify_user(self, kind, title, text):
        if kind == "connected":
            if self.window and self.window.is_active():
                return
            pod = self.store.active()
            if pod and self.store.settings["card"]:
                from .window import Card
                Card(self, pod).present()
                return
        n = Gio.Notification.new(title)
        n.set_body(text)
        n.set_icon(Gio.FileIcon.new(Gio.File.new_for_path(os.path.join(HERE, "assets", "icon.png"))))
        self.send_notification(kind, n)

    def error(self, text):
        if self.window and self.window.get_visible():
            self.window.toast(text)

    @property
    def _autostart_file(self):
        return os.path.join(GLib.get_user_config_dir(), "autostart", APP_ID + ".desktop")

    def autostart(self):
        return os.path.exists(self._autostart_file)

    def set_autostart(self, on):
        if on:
            os.makedirs(os.path.dirname(self._autostart_file), exist_ok=True)
            with open(self._autostart_file, "w") as f:
                f.write(f"[Desktop Entry]\nType=Application\nName=Pods\nIcon={APP_ID}\n"
                        f"Exec={os.path.expanduser('~/.local/bin/pods')} --background\n")
        elif self.autostart():
            os.remove(self._autostart_file)


def main():
    args = parser().parse_args()        # answers --help and typos before GTK starts
    GLib.set_prgname(APP_ID)
    app = App(args.demo)
    code = app.run(sys.argv)
    if app.renew:
        os.execv(sys.executable, [sys.executable, "-m", "pods"] + ["--demo"] * args.demo)
    sys.exit(code)
