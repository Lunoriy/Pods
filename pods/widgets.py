"""Hand-drawn controls: battery rings, mode glyphs, the sliding selector."""
import colorsys
import math
import os

import cairo
from gi.repository import Gio, Adw, Gdk, GdkPixbuf, GLib, Graphene, Gsk, Gtk, Pango, PangoCairo

from . import protocol as p

ASSETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
_cache = {}


class Art(Gtk.Widget):
    """A product picture with a fixed size, whatever the texture measures."""

    def __init__(self, texture, width, height):
        super().__init__(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER, css_classes=["art"])
        self.texture, self.box = texture, (width, height)

    def do_measure(self, orientation, _for_size):
        size = self.box[orientation == Gtk.Orientation.VERTICAL]
        return size, size, -1, -1

    def do_snapshot(self, snapshot):
        w, h, tw, th = self.get_width(), self.get_height(), self.texture.get_width(), self.texture.get_height()
        s = min(w / tw, h / th)
        area = Graphene.Rect().init((w - tw * s) / 2, (h - th * s) / 2, tw * s, th * s)
        snapshot.append_scaled_texture(self.texture, Gsk.ScalingFilter.TRILINEAR, area)


def art_path(name):
    """A product photo if the user added one, otherwise the neutral placeholder."""
    path = os.path.join(ASSETS, "apple", name + ".png")
    return path if os.path.exists(path) else os.path.join(ASSETS, "placeholder.png")


def picture(name, width, height):
    key = (name, width, height)
    if key not in _cache:
        path = art_path(name)
        pix = GdkPixbuf.Pixbuf.new_from_file_at_scale(path, width * 2, height * 2, True)
        _cache[key] = Gdk.Texture.new_for_pixbuf(pix)
    return Art(_cache[key], width, height)


def dark():
    return Adw.StyleManager.get_default().get_dark()


def dress(window):
    """Puts the chosen look on a window. Without a desktop that blurs (github.com/Lunoriy/liquid-glass) the glass gets a solid ground."""
    look = window.get_application().look
    source = Gio.SettingsSchemaSource.get_default()
    shell = source and source.lookup("org.gnome.shell", True)
    blurs = any(x.startswith(("glas@", "liquid-glass@")) for x in Gio.Settings.new("org.gnome.shell").get_strv("enabled-extensions")) if shell else False
    for css, on in (("glass", look == "glass"), ("solid", not blurs), ("dark", Adw.StyleManager.get_default().get_dark())):
        (window.add_css_class if on else window.remove_css_class)(css)


def person(cr, s=1.0):
    cr.arc(0, -3.6 * s, 3.1 * s, 0, 2 * math.pi)
    cr.fill()
    cr.move_to(-5.6 * s, 6.4 * s)
    cr.curve_to(-5.6 * s, 2.4 * s, -3 * s, .9 * s, 0, .9 * s)
    cr.curve_to(3 * s, .9 * s, 5.6 * s, 2.4 * s, 5.6 * s, 6.4 * s)
    cr.close_path()
    cr.fill()


def star(cr, x, y, r):
    cr.move_to(x, y - r)
    for i in range(1, 5):
        a = -math.pi / 2 + i * math.pi / 2
        cr.curve_to(x, y, x, y, x + r * math.cos(a), y + r * math.sin(a))
    cr.fill()


def glyph(cr, mode, w, h):
    """Draw the symbol for a listening mode, centred, in the current colour."""
    cr.translate(w / 2, h / 2)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    if mode == p.OFF:
        person(cr, 1.15)
    elif mode == p.ANC:
        person(cr, .92)
        cr.set_line_width(2.1)
        for side in (0, math.pi):
            cr.arc(0, 0, 11.6, side - 1.12, side + 1.12)
            cr.stroke()
    elif mode == p.TRANSPARENCY:
        person(cr, .92)
        for ring, n, dot in ((10.2, 16, .95), (13.4, 20, .75)):
            for i in range(n):
                a = 2 * math.pi * (i + .5) / n
                if abs(math.cos(a)) > .38:
                    cr.arc(ring * math.cos(a), ring * math.sin(a), dot, 0, 2 * math.pi)
                    cr.fill()
    elif mode == p.ADAPTIVE:
        person(cr, .92)
        cr.set_line_width(2.1)
        cr.arc(0, 0, 11.6, math.pi - 1.12, math.pi + 1.12)
        cr.stroke()
        cr.arc(0, 0, 11.6, .15, 1.12)
        cr.stroke()
        star(cr, 9.4, -7.2, 5.2)


ICONS = {   # 24×24, "s" stroke / "f" fill
    "chevron": "s M9.5 5.5l6.5 6.5-6.5 6.5", "back": "s M14.5 5.5L8 12l6.5 6.5", "down": "s M6 9.5l6 6 6-6",
    "check": "s M5 12.8l4.6 4.7L19 7", "moon": "s M19.6 14.4A8 8 0 0 1 9.6 4.4a8 8 0 1 0 10 10z",
    "sun": "s M12 8a4 4 0 1 0 0 8a4 4 0 1 0 0-8zM12 2.8v2M12 19.2v2M2.8 12h2M19.2 12h2M5.5 5.5l1.4 1.4M17.1 17.1l1.4 1.4M18.5 5.5l-1.4 1.4M6.9 17.1l-1.4 1.4",
    "auto": "s M12 4a8 8 0 1 0 0 16a8 8 0 1 0 0-16z|f M12 4a8 8 0 0 1 0 16z",
    "sliders": "s M4 8h7M17 8h3M4 16h3M13 16h7M14 5.4a2.6 2.6 0 1 0 0 5.2a2.6 2.6 0 1 0 0-5.2zM10 13.4a2.6 2.6 0 1 0 0 5.2a2.6 2.6 0 1 0 0-5.2z",
    "speech": "f M12 4C6.9 4 3.2 7.2 3.2 11.3c0 2.2 1.1 4.1 2.9 5.4L5.4 20.4l4.1-2c.8.15 1.6.2 2.5.2 5.1 0 8.800-3.2 8.800-7.300S17.100 4 12 4z",
    "speaker": "f M3.500 9.500v5h3.300l5 4.200V5.300l-5 4.200z|s M15.300 9.200a4 4 0 0 1 0 5.600M18 6.600a7.700 7.700 0 0 1 0 10.800",
    "quiet": "f M5.500 9.500v5h3.300l5 4.200V5.300l-5 4.200z|s M17.300 9.200a4 4 0 0 1 0 5.600",
    "ear": "s M7 10a5.200 5.200 0 0 1 10.400 0c0 3.300-2.800 4.200-3.300 6.900-.4 2.200-1.500 3.400-3.300 3.400a3 3 0 0 1-3-2.800M10 10.200a2.200 2.200 0 0 1 4.400 0c0 1.500-1.400 1.900-1.900 3.300",
    "mic": "f M12 3a3 3 0 0 1 3 3v5.200a3 3 0 0 1-6 0V6a3 3 0 0 1 3-3z|s M6 11.300a6 6 0 0 0 12 0M12 17.300v3.200",
    "press": "s M12 4a8 8 0 1 0 0 16a8 8 0 1 0 0-16z|f M12 8.700a3.300 3.300 0 1 0 0 6.600a3.300 3.300 0 1 0 0-6.600z",
    "timer": "s M12 4.500a8 8 0 1 0 0 16a8 8 0 1 0 0-16zM12 8.500V12.500l2.800 1.700M10 2.500h4",
    "cycle": "s M5 11a7 7 0 0 1 12.200-3.600L19 9.200M19 4.700v4.500h-4.500M19 13a7 7 0 0 1-12.200 3.600L5 14.800M5 19.300v-4.500h4.500",
    "swipe": "s M12 4v16M8 8l4-4 4 4M8 16l4 4 4-4",
    "mute": "f M5.500 9.500v5h3.300l5 4.200V5.300l-5 4.200z|s M4.500 4l15 16",
    "bell": "f M12 3.500a5.500 5.500 0 0 0-5.500 5.500c0 4.700-2 5.700-2 7.200h15c0-1.500-2-2.500-2-7.200A5.500 5.500 0 0 0 12 3.500zM9.700 17.700a2.400 2.400 0 0 0 4.600 0z",
    "info": "s M12 4a8 8 0 1 0 0 16a8 8 0 1 0 0-16zM12 11.300v4.700M12 7.900v.1",
    "case": "f M7.500 5h9A4.500 4.500 0 0 1 21 9.500v.8H3v-.8A4.500 4.500 0 0 1 7.500 5zM3 11.700h18v2.800a4.500 4.500 0 0 1-4.500 4.500h-9A4.500 4.500 0 0 1 3 14.500z",
    "one": "s M9 6.500l3.500-2V19.500", "note": "f M9 17a2.700 2.700 0 1 1-1.700-2.500V5.500l11-2V15a2.700 2.700 0 1 1-1.700-2.500V7.300L9 8.700z",
    "pause": "f M7 5h3.300v14H7zM13.700 5H17v14h-3.300z", "stack": "s M4 8.500l8-4 8 4-8 4zM4 12.500l8 4 8-4M4 16.300l8 4 8-4",
    "off": "s M12 4a8 8 0 1 0 0 16a8 8 0 1 0 0-16zM6.400 6.400l11.200 11.200", "login": "s M13 4h5a1.500 1.500 0 0 1 1.500 1.500v13A1.500 1.500 0 0 1 18 20h-5M4.500 12h10M10.500 8l4 4-4 4",
    "play": "f M7.500 4.800v14.400a.8.8 0 0 0 1.200.7l11.300-7.200a.8.8 0 0 0 0-1.400L8.700 4.100a.8.8 0 0 0-1.200.7z",
    "next": "f M4 6v12l8-6zM12 6v12l8-6z", "prev": "f M20 6v12l-8-6zM12 6v12l-8-6z",
    "target": "s M12 4a8 8 0 1 0 0 16a8 8 0 1 0 0-16z|f M12 9.500a2.500 2.500 0 1 0 0 5a2.500 2.500 0 1 0 0-5z",
    "nod": "s M12 8.500a5 5 0 1 0 0 10a5 5 0 1 0 0-10zM5 9a8 8 0 0 1 14 0M19.500 5.500L19 9l-3.500-.5",
    "wave": "s M4 10.500v3M8 7.500v9M12 4.500v15M16 7.500v9M20 10.500v3", "card": "s M6.500 4.500h11a2 2 0 0 1 2 2v11a2 2 0 0 1-2 2h-11a2 2 0 0 1-2-2v-11a2 2 0 0 1 2-2zM8.500 15.500h7",
    "full": "s M14.500 4.500h5v5M9.500 19.500h-5v-5M19.500 4.500l-6 6M4.500 19.500l6-6", "swap": "s M8 19V5M4 9l4-4 4 4M16 5v14M12 15l4 4 4-4",
    "screen": "s M5 4.500h14a1.500 1.500 0 0 1 1.500 1.500v8a1.500 1.500 0 0 1-1.500 1.500H5a1.500 1.500 0 0 1-1.500-1.500V6A1.500 1.500 0 0 1 5 4.500zM12 15.500V19M8.500 19.500h7",
    "home": "s M4.5 11L12 4.500l7.500 6.500M6.500 9.500V18a1.500 1.500 0 0 0 1.500 1.500h8a1.500 1.500 0 0 0 1.500-1.500V9.500",
    "apps": "s M9.500 7.500h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-8a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2zM4.500 15.500V6.500a2 2 0 0 1 2-2h9",
    "flip": "s M4 12a8 8 0 0 1 14-5.300L20 9M20 4.500V9h-4.500M20 12a8 8 0 0 1-14 5.300L4 15M4 19.500V15h4.500",
    "tap": "s M9.500 13V6.200a1.700 1.700 0 0 1 3.400 0V11l4.600 1a2 2 0 0 1 1.600 2.200l-.6 3.800a3 3 0 0 1-3 2.500h-3a3 3 0 0 1-2.500-1.300L6.500 14.500a1.500 1.500 0 0 1 2.300-1.900z",
    "keyboard": "s M4.500 6.500h15a1.500 1.500 0 0 1 1.500 1.500v8a1.500 1.500 0 0 1-1.500 1.500h-15A1.500 1.500 0 0 1 3 16V8a1.500 1.500 0 0 1 1.500-1.500zM8.500 14.200h7M7 10.200v.1M10.300 10.200v.1M13.700 10.200v.1M17 10.200v.1",
}


class Icon(Gtk.Widget):
    """A line icon in the current text colour."""

    def __init__(self, name, size=24, weight=2.0):
        super().__init__(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.side, self.stroke = size, Gsk.Stroke.new(weight)
        self.stroke.set_line_cap(Gsk.LineCap.ROUND)
        self.stroke.set_line_join(Gsk.LineJoin.ROUND)
        self.set_name_(name)

    def set_name_(self, name):
        self.parts = [(p[0], Gsk.Path.parse(p[2:])) for p in ICONS[name].split("|")]
        self.queue_draw()

    def do_measure(self, _orientation, _for_size):
        return self.side, self.side, -1, -1

    def do_snapshot(self, snapshot):
        k = self.side / 24
        snapshot.translate(Graphene.Point().init((self.get_width() - self.side) / 2, (self.get_height() - self.side) / 2))
        snapshot.scale(k, k)
        for kind, path in self.parts:
            if kind == "s":
                snapshot.append_stroke(path, self.stroke, self.get_color())
            else:
                snapshot.append_fill(path, Gsk.FillRule.WINDING, self.get_color())


class Ring(Gtk.Box):
    """Battery ring with the real product inside."""
    SIZE = 62

    def __init__(self, art, label, size=(24, 34)):
        super().__init__(spacing=10, hexpand=True, halign=Gtk.Align.CENTER, css_classes=["battery"])
        self.cell, self.shown = None, 0.0
        self.area = Gtk.DrawingArea(content_width=self.SIZE, content_height=self.SIZE, valign=Gtk.Align.CENTER)
        self.area.set_draw_func(self._draw)
        self.over = Gtk.Overlay(child=self.area)
        self.over.add_overlay(picture(art, *size))
        self.label = Gtk.Label(label=label, css_classes=["ring-label"], xalign=0)
        self.percent = Gtk.Label(css_classes=["percent"], xalign=0)
        self.place = Gtk.Label(css_classes=["ring-place"], xalign=0)
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER)
        for w in (self.label, self.percent, self.place):
            text.append(w)
        self.append(self.over)
        self.append(text)
        self.anim = Adw.TimedAnimation.new(self, 0, 0, 900, Adw.CallbackAnimationTarget.new(self._tick))
        self.anim.set_easing(Adw.Easing.EASE_OUT_CUBIC)

    def _tick(self, value):
        self.shown = value
        self.area.queue_draw()

    def update(self, cell, place):
        note = "Last seen" if cell and cell.stale else "Charging" if cell and cell.charging else \
            {p.IN_EAR: "In ear", p.OUT: "Outside", p.IN_CASE: "In case"}.get(place, "")
        self.place.set_label(note)
        self.place.set_visible(bool(note))
        if cell == self.cell and self.percent.get_label():
            return
        self.cell = cell
        self.percent.set_label("–" if not cell else f"{'≈' if cell.rough else ''}{cell.level} %")
        self.set_opacity(.5 if not cell or cell.stale else 1)
        self.anim.pause()
        self.anim.set_value_from(self.shown)
        self.anim.set_value_to(cell.level if cell else 0)
        self.anim.play()

    def _draw(self, _a, cr, w, h):
        d, r = dark(), min(w, h) / 2 - 4
        cr.set_line_width(4.2)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_source_rgba(*((1, 1, 1, .13) if d else (.1, .15, .3, .09)))
        cr.arc(w / 2, h / 2, r, 0, 2 * math.pi)
        cr.stroke()
        if not self.cell or self.shown < .5:
            return
        low = self.cell.level <= 20 and not self.cell.charging
        color = ((1, .27, .23) if d else (1, .23, .19)) if low else ((.19, .82, .35) if d else (.20, .78, .35))
        cr.set_source_rgb(*color)
        cr.arc(w / 2, h / 2, r, -math.pi / 2, -math.pi / 2 + 2 * math.pi * self.shown / 100)
        cr.stroke()
        if self.cell.charging:
            for clear in (True, False):
                for i, (a, b) in enumerate(((1, -5), (-3.4, .8), (-.5, .8), (-1, 5), (3.4, -.8), (.5, -.8))):
                    (cr.line_to if i else cr.move_to)(w / 2 + a * 1.25, 5.8 + b * 1.25)
                cr.close_path()
                cr.set_operator(cairo.OPERATOR_CLEAR if clear else cairo.OPERATOR_OVER)
                cr.set_line_width(5)
                cr.stroke() if clear else cr.fill()


class Gallery(Gtk.Widget):
    """Product stage. The first picture turns under the finger, the others are reached with dots or arrows."""
    FRAMES = 40

    def __init__(self, spin, stills, width=430, height=222):
        super().__init__(css_classes=["gallery"], overflow=Gtk.Overflow.HIDDEN)
        self.box = (width, height)
        self.spin = []
        folder = os.path.join(ASSETS, "apple", "spin", spin or "-")
        if spin and os.path.isdir(folder):
            if spin not in _cache:
                _cache[spin] = [Gdk.Texture.new_from_filename(os.path.join(folder, n)) for n in sorted(os.listdir(folder))]
            self.spin = _cache[spin]
        self.stills = [self._still(n) for n in stills]
        self.count = len(self.stills) + bool(self.spin)
        self.angle, self.page, self.base, self.on_page = 0.0, 0.0, 0.0, lambda i: None
        self.target = 0
        self.slide = Adw.SpringAnimation.new(self, 0, 0, Adw.SpringParams.new(.9, 1, 260),
                                             Adw.CallbackAnimationTarget.new(self._set_page))
        self.throw = Adw.TimedAnimation.new(self, 0, 0, 1100, Adw.CallbackAnimationTarget.new(self._set_angle))
        self.throw.set_easing(Adw.Easing.EASE_OUT_QUINT)
        drag = Gtk.GestureDrag()
        drag.connect("drag-begin", self._begin)
        drag.connect("drag-update", self._move)
        drag.connect("drag-end", self._end)
        self.add_controller(drag)
        self.speed, self.last = 0.0, (0, 0.0)
        self.set_cursor(Gdk.Cursor.new_from_name("grab"))

    @staticmethod
    def _still(name):
        key = ("still", name)
        if key not in _cache:
            _cache[key] = Gdk.Texture.new_from_filename(art_path(name))
        return _cache[key]

    def _set_page(self, v):
        self.page = v
        self.queue_draw()

    def _set_angle(self, v):
        self.angle = v
        self.queue_draw()

    def turning(self):
        return bool(self.spin) and self.target == 0

    def go(self, index):
        index = max(0, min(self.count - 1, index))
        self.target = index
        self.slide.pause()
        self.slide.set_value_from(self.page)
        self.slide.set_value_to(index)
        self.slide.play()
        self.on_page(index)

    def welcome(self):
        """One gentle turn when the AirPods appear."""
        if self.spin and self.get_mapped():
            self.throw.pause()
            self.throw.set_duration(1700)
            self.throw.set_value_from(self.angle - self.FRAMES)
            self.throw.set_value_to(round(self.angle / self.FRAMES) * self.FRAMES)
            self.throw.play()

    def _begin(self, _g, _x, _y):
        self.throw.pause()
        self.slide.pause()
        self.base, self.speed = (self.angle if self.turning() else self.page), 0.0
        self.last = (GLib.get_monotonic_time(), 0.0)

    def _move(self, _g, dx, _dy):
        now = GLib.get_monotonic_time()
        if now > self.last[0]:
            self.speed = .6 * self.speed + .4 * (dx - self.last[1]) / (now - self.last[0]) * 1e6
            self.last = (now, dx)
        if self.turning():
            self._set_angle(self.base + dx / 9)
        else:
            goal = self.base - dx / max(1, self.get_width())
            edge = max(0, min(self.count - 1, goal))
            self._set_page(edge + (goal - edge) * .3)      # rubber band at the ends

    def _end(self, _g, dx, _dy):
        if self.turning():
            self.throw.set_duration(1100)
            self.throw.set_value_from(self.angle)
            self.throw.set_value_to(self.angle + max(-45, min(45, self.speed / 9 * .32)))
            self.throw.play()
        else:
            step = -1 if dx > 60 or self.speed > 500 else 1 if dx < -60 or self.speed < -500 else 0
            self.go(self.target + step)

    def do_measure(self, orientation, _for_size):
        if orientation == Gtk.Orientation.VERTICAL:
            return self.box[1], self.box[1], -1, -1
        return 200, self.box[0], -1, -1

    def do_snapshot(self, snapshot):
        w, h = self.get_width(), self.get_height()
        pictures = ([self.spin[int(self.angle) % len(self.spin)]] if self.spin else []) + self.stills
        for i, texture in enumerate(pictures):
            offset = i - self.page
            if abs(offset) >= 1:
                continue
            tw, th = texture.get_width(), texture.get_height()
            room = 1 if self.spin and i == 0 else .9
            s = min(w / tw, h * room / th) * (1 - .22 * abs(offset))
            snapshot.push_opacity(1 - abs(offset) ** 1.4)
            snapshot.append_scaled_texture(texture, Gsk.ScalingFilter.TRILINEAR, Graphene.Rect().init(
                (w - tw * s) / 2 + offset * w * .8, (h - th * s) / 2, tw * s, th * s))
            snapshot.pop()


class Modes(Gtk.Box):
    """Round listening-mode buttons as in Control Center."""

    def __init__(self, on_pick):
        super().__init__(homogeneous=True)
        self.on_pick, self.items, self.buttons = on_pick, None, {}

    def fill(self, items):
        if [i[0] for i in items] == self.items:
            return
        self.items, self.buttons = [i[0] for i in items], {}
        while c := self.get_first_child():
            self.remove(c)
        for value, label, draw in items:
            area = Gtk.DrawingArea(content_width=34, content_height=34, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)

            def paint(a, cr, w, h, draw=draw):
                c = a.get_color()
                cr.set_source_rgba(c.red, c.green, c.blue, c.alpha)
                cr.translate(w / 2, h / 2)
                cr.scale(1.12, 1.12)
                cr.translate(-w / 2, -h / 2)
                draw(cr, w, h)
            area.set_draw_func(paint)
            text = Gtk.Label(label=label, css_classes=["mode-label"], wrap=True, justify=Gtk.Justification.CENTER, yalign=0)
            face = Gtk.Box(css_classes=["mode-face"], halign=Gtk.Align.CENTER)
            area.set_hexpand(True)
            face.append(area)
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            inner.append(face)
            inner.append(text)
            b = Gtk.Button(css_classes=["mode"], child=inner)
            b.update_property([Gtk.AccessibleProperty.LABEL], [label])
            b.connect("clicked", lambda _b, v=value: self.on_pick(v))
            self.append(b)
            self.buttons[value] = b

    def select(self, value):
        for v, b in self.buttons.items():
            (b.add_css_class if v == value else b.remove_css_class)("on")


class Backdrop(Gtk.Widget):
    """The cover, enlarged and blurred, behind the player."""

    def __init__(self):
        super().__init__(hexpand=True, overflow=Gtk.Overflow.HIDDEN)
        self.texture = None

    def set_texture(self, texture):
        self.texture = texture
        self.queue_draw()

    def do_measure(self, orientation, _for_size):
        return (78, 78, -1, -1) if orientation == Gtk.Orientation.VERTICAL else (100, 400, -1, -1)

    def do_snapshot(self, snapshot):
        if not self.texture:
            return
        w, h = self.get_width(), self.get_height()
        side = w + 80
        snapshot.push_blur(34)
        snapshot.append_texture(self.texture, Graphene.Rect().init(-40, (h - side) / 2, side, side))
        snapshot.pop()
        shade = Gdk.RGBA()
        shade.parse("rgba(12,12,18,.36)")
        snapshot.append_color(shade, Graphene.Rect().init(0, 0, w, h))


def tint(pixbuf):
    """A lively colour from a picture as (r, g, b), or None for grey ones."""
    small = pixbuf.scale_simple(12, 12, GdkPixbuf.InterpType.BILINEAR)
    data, step, row = small.get_pixels(), small.get_n_channels(), small.get_rowstride()
    best, total = [0.0, 0.0, 0.0], 0.0
    for y in range(12):
        for x in range(12):
            c = [v / 255 for v in data[y * row + x * step:y * row + x * step + 3]]
            weight = (max(c) - min(c)) ** 2 + 1e-6
            total += weight
            best = [b + v * weight for b, v in zip(best, c)]
    h, s, v = colorsys.rgb_to_hsv(*(b / total for b in best))
    return tuple(round(255 * c) for c in colorsys.hsv_to_rgb(h, min(1, max(.45, s)), max(.75, v))) if s > .12 else None


class Code(Gtk.DrawingArea):
    """QR code, always dark on white so that cameras can read it."""

    def __init__(self, rows):
        super().__init__(content_width=228, content_height=228, halign=Gtk.Align.CENTER)
        self.set_draw_func(self._draw, rows)

    def _draw(self, _a, cr, w, h, rows):
        cr.set_source_rgb(1, 1, 1)
        rounded(cr, 0, 0, w, h, 26)
        cr.fill()
        cell = (min(w, h) - 2 * 24) // len(rows)
        off = (min(w, h) - cell * len(rows)) / 2
        cr.set_antialias(cairo.ANTIALIAS_NONE)
        cr.set_source_rgb(.05, .05, .08)
        for y, line in enumerate(rows):
            for x, on in enumerate(line):
                if on:
                    cr.rectangle(off + x * cell, off + y * cell, cell, cell)
        cr.fill()


class Phone(Gtk.Widget):
    """An iPhone body around the live picture, or around a lock screen while waiting."""

    def __init__(self):
        super().__init__(hexpand=True, css_classes=["iphone"])
        self.paintable, self.bare, self.wide, self.signals = None, False, False, []
        self.on_shape = lambda wide: None
        self.pinches = False
        self.hand, self.on_idle_click, self.area, self.mouse = None, lambda: None, (0, 0, 1, 1), (0, 0)
        GLib.timeout_add_seconds(5, self._clock)
        drag = Gtk.GestureDrag(button=1)
        drag.connect("drag-begin", self._press)
        drag.connect("drag-update", lambda g, dx, dy: self.hand and self.hand.move(*self._spot(self.start[0] + dx, self.start[1] + dy)))
        drag.connect("end", lambda *_: self.hand and self.hand.up())
        self.add_controller(drag)
        click = Gtk.GestureClick(button=0)
        click.connect("pressed", self._other)
        self.add_controller(click)
        wheel = Gtk.EventControllerScroll(flags=Gtk.EventControllerScrollFlags.BOTH_AXES)
        wheel.connect("scroll", self._wheel)
        wheel.connect("scroll-end", lambda _c: self.hand and self.hand.let_go())
        self.add_controller(wheel)
        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._hover)
        self.add_controller(motion)

    def _spot(self, x, y):
        """Widget position -> fraction of the picture. The frame counts as its edge, so swipes can start there."""
        ax, ay, w, h = self.area
        return (x - ax) / w, (y - ay) / h

    def _hover(self, _c, x, y):
        self.mouse = (x, y)
        if self.hand:
            self.hand.hover(*self._spot(x, y))

    def _press(self, _g, x, y):
        self.start = (x, y)
        if self.hand:
            two = self.pinches and _g.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK
            (self.hand.pinch if two else self.hand.down)(*self._spot(x, y))
        elif self.paintable:
            self.on_idle_click()

    def _other(self, gesture, _n, x, y):
        button = gesture.get_current_button()
        if self.hand and button == 3:
            self.hand.hold(*self._spot(x, y))
        elif self.hand and button == 2:
            self.hand.remote.home()

    def _wheel(self, controller, dx, dy):
        if not self.hand:
            return False
        if controller.get_unit() == Gdk.ScrollUnit.SURFACE:
            self.hand.scroll(*self._spot(*self.mouse), dx / self.area[2], dy / self.area[3])
        else:
            self.hand.flick(*self._spot(*self.mouse), dx, dy)
        return True

    def _clock(self):
        if not self.paintable and self.get_mapped():
            self.queue_draw()
        return True

    def show(self, paintable):
        if paintable is self.paintable:
            return
        for s in self.signals:
            self.paintable.disconnect(s)
        self.paintable, self.signals = paintable, []
        if paintable:
            self.signals = [paintable.connect("invalidate-contents", lambda *_: self.queue_draw()),
                            paintable.connect("invalidate-size", lambda *_: self._shape())]
        self._shape()

    def _shape(self):
        wide = self.paintable is not None and self.paintable.get_intrinsic_width() > self.paintable.get_intrinsic_height()
        if wide != self.wide:
            self.wide = wide
            self.on_shape(wide)
        self.queue_draw()

    def set_bare(self, on):
        self.bare = on
        self.queue_draw()

    def do_measure(self, orientation, _for_size):
        return (240, 640, -1, -1) if orientation == Gtk.Orientation.VERTICAL else (160, 380, -1, -1)

    def do_snapshot(self, snapshot):
        w, h = self.get_width(), self.get_height()
        pw, ph = (self.paintable.get_intrinsic_width(), self.paintable.get_intrinsic_height()) if self.paintable else (0, 0)
        if pw < 2 or ph < 2:
            pw, ph = 1179, 2556
        pad = 0 if self.bare else 11
        s = min((w - 2 * pad) / pw, (h - 2 * pad) / ph)
        sw, sh = pw * s, ph * s
        x, y = (w - sw) / 2, (h - sh) / 2
        self.area = (x, y, sw, sh)
        radius = 0 if self.bare else min(sw, sh) * .125
        screen = Graphene.Rect().init(x, y, sw, sh)
        if self.bare:
            snapshot.append_color(color("#000"), Graphene.Rect().init(0, 0, w, h))
        else:
            for grow, tone in ((pad, "#8f939c"), (pad - 1.6, "#2b2d33"), (pad - 3, "#000")):
                r = Graphene.Rect().init(x - grow, y - grow, sw + 2 * grow, sh + 2 * grow)
                snapshot.push_rounded_clip(clip(r, radius + grow))
                snapshot.append_color(color(tone), r)
                snapshot.pop()
        snapshot.push_rounded_clip(clip(screen, radius))
        if self.paintable:
            snapshot.translate(Graphene.Point().init(x, y))
            self.paintable.snapshot(snapshot, sw, sh)
            snapshot.translate(Graphene.Point().init(-x, -y))
        else:
            self._lock_screen(snapshot, screen, x, y, sw, sh)
        snapshot.pop()

    def _lock_screen(self, snapshot, area, x, y, w, h):
        def stop(offset, value):
            s = Gsk.ColorStop()
            s.offset, s.color = offset, color(value)
            return s
        point = Graphene.Point
        snapshot.append_linear_gradient(area, point().init(x, y), point().init(x + w, y + h), [
            stop(0, "#2f6bff"), stop(.38, "#7a5cff"), stop(.7, "#ff6fa5"), stop(1, "#ffb067")])
        cr = snapshot.append_cairo(area)
        cr.set_source_rgb(0, 0, 0)
        rounded(cr, x + w * .35, y + h * .014, w * .3, w * .088, w)
        cr.fill()
        now = GLib.DateTime.new_now_local()
        days, months = "Monday Tuesday Wednesday Thursday Friday Saturday Sunday", "January February March April May June July August September October November December"
        day = f"{days.split()[now.get_day_of_week() - 1]}, {months.split()[now.get_month() - 1]} {now.get_day_of_month()}"
        for text, size, top, weight, alpha in ((day, .052, .1, Pango.Weight.SEMIBOLD, .92),
                                               (now.format("%H:%M"), .25, .128, Pango.Weight.BOLD, .96)):
            layout = self.create_pango_layout(text)
            font = Pango.FontDescription()
            font.set_family("Inter Variable,Inter,Adwaita Sans,sans-serif")
            font.set_absolute_size(w * size * Pango.SCALE)
            font.set_weight(weight)
            layout.set_font_description(font)
            tw, _th = layout.get_pixel_size()
            cr.set_source_rgba(1, 1, 1, alpha)
            cr.move_to(x + (w - tw) / 2, y + h * top)
            PangoCairo.show_layout(cr, layout)
        cr.new_path()
        cr.set_source_rgba(1, 1, 1, .9)
        rounded(cr, x + w * .33, y + h * .981, w * .34, 4, 2)
        cr.fill()


def color(text):
    c = Gdk.RGBA()
    c.parse(text)
    return c


def clip(rect, radius):
    r = Gsk.RoundedRect()
    r.init_from_rect(rect, radius)
    return r


def rounded(cr, x, y, w, h, r):
    r = min(r, h / 2, w / 2)
    for cx, cy, a in ((x + w - r, y + r, -.5), (x + w - r, y + h - r, 0), (x + r, y + h - r, .5), (x + r, y + r, 1)):
        cr.arc(cx, cy, r, a * math.pi, (a + .5) * math.pi)
    cr.close_path()


class Selector(Gtk.Overlay):
    """iOS-style segmented control: a pill slides behind a row of toggle buttons."""

    def __init__(self, on_pick, height=78, css="modes"):
        super().__init__()
        self.on_pick, self.items, self.buttons = on_pick, [], {}
        self.current, self.pos, self.setting = None, 0.0, False
        self.track = Gtk.DrawingArea(content_height=height)
        self.track.set_draw_func(self._draw)
        self.set_child(self.track)
        self.row = Gtk.Box(homogeneous=True, css_classes=["selector", css])
        self.add_overlay(self.row)
        self.anim = Adw.SpringAnimation.new(self, 0, 0, Adw.SpringParams.new(.86, 1, 420),
                                            Adw.CallbackAnimationTarget.new(self._tick))

    def _tick(self, v):
        self.pos = v
        self.track.queue_draw()

    def fill(self, items):
        """items: [(value, label, draw or None)]"""
        if [i[:2] for i in items] == self.items:
            return
        self.items = [i[:2] for i in items]
        while c := self.row.get_first_child():
            self.row.remove(c)
        self.buttons, first = {}, None
        for value, label, draw in items:
            b = Gtk.ToggleButton(css_classes=["segment"], tooltip_text=label)
            b.update_property([Gtk.AccessibleProperty.LABEL], [label])
            if draw:
                area = Gtk.DrawingArea(content_width=34, content_height=34, halign=Gtk.Align.CENTER,
                                       valign=Gtk.Align.CENTER)

                def paint(a, cr, w, h, draw=draw):
                    c = a.get_color()
                    cr.set_source_rgba(c.red, c.green, c.blue, c.alpha)
                    draw(cr, w, h)
                area.set_draw_func(paint)
                b.connect("state-flags-changed", lambda _b, _f, a=area: a.queue_draw())
                text = Gtk.Label(label=label, css_classes=["mode-label"], ellipsize=Pango.EllipsizeMode.END)
                stack = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3, valign=Gtk.Align.CENTER)
                stack.append(area)
                stack.append(text)
                b.set_child(stack)
            else:
                b.set_child(Gtk.Label(label=label))
            if first:
                b.set_group(first)
            first = first or b
            b.connect("toggled", self._toggled, value)
            self.row.append(b)
            self.buttons[value] = b
        value, self.current = self.current, None
        self.select(value, False)

    def _toggled(self, button, value):
        if button.get_active() and not self.setting:
            self.select(value)
            self.on_pick(value)

    def select(self, value, animate=True):
        if value == self.current:
            return
        had, self.current = self.current, value
        self.setting = True
        for v, b in self.buttons.items():
            b.set_active(v == value)
        self.setting = False
        if value in self.buttons:
            goal = float([i[0] for i in self.items].index(value))
            self.anim.pause()
            if animate and had in self.buttons and self.get_mapped():
                self.anim.set_value_from(self.pos)
                self.anim.set_value_to(goal)
                self.anim.play()
            else:
                self.pos = goal
        self.track.queue_draw()

    def _draw(self, _a, cr, w, h):
        d, big, clear = dark(), h > 50, self.get_root().has_css_class("glass")
        cr.set_source_rgba(*((1, 1, 1, .075) if d else (0, 0, 0, .05)))
        rounded(cr, 0, 0, w, h, 20 if big else h / 2)
        cr.fill()
        if self.current not in self.buttons:
            return
        gap = 4 if big else 2.5
        seg = (w - 2 * gap) / len(self.items)
        x, ih, r = gap + self.pos * seg, h - 2 * gap, 16 if big else h / 2 - gap
        for i, a in ((4, .015), (3, .02), (2, .03), (1, .05)):
            cr.set_source_rgba(0, 0, 0, 0 if clear else a * (2 if d else 1))
            rounded(cr, x - i / 2, gap + .5, seg + i, ih + i / 2, r)
            cr.fill()
        cr.set_source_rgba(*((1, 1, 1, .22) if clear else (.36, .36, .38, 1) if d else (1, 1, 1, 1)))
        rounded(cr, x, gap, seg, ih, r)
        cr.fill()
