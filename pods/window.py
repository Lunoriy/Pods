import os
import time

from gi.repository import Adw, Gdk, GdkPixbuf, GLib, Gtk, Pango

from . import audio, phone, protocol as p
from .widgets import Backdrop, Code, Gallery, Icon, Modes, Phone, Ring, Selector, glyph, picture, tint

MODE_NAMES = {p.OFF: "Off", p.TRANSPARENCY: "Transparency", p.ADAPTIVE: "Adaptive", p.ANC: "Noise Cancel­lation"}
SHORT = {**MODE_NAMES, p.ANC: "ANC"}
SPIN = {"3": "3", "4": "5", "5": "5", "pro3": "pro3", "max2": "max"}      # AirPods 4 and 5 share their shape
V, H = Gtk.Orientation.VERTICAL, Gtk.Orientation.HORIZONTAL


def label(text="", *css, **kw):
    kw.setdefault("xalign", 0)
    return Gtk.Label(label=text, css_classes=list(css), **kw)


def box(orientation, *children, spacing=0, css=(), **kw):
    b = Gtk.Box(orientation=orientation, spacing=spacing, css_classes=list(css), **kw)
    for c in children:
        b.append(c)
    return b


class Row(Gtk.Box):
    """List row: coloured symbol, title, optional note, control."""

    def __init__(self, title, sub="", control=None, icon=None, color="blue"):
        super().__init__(spacing=13, css_classes=["row"])
        if icon:
            self.append(box(H, Icon(icon, 19, 2.1), css=["badge", color], valign=Gtk.Align.CENTER))
        texts = box(V, label(title, "title", wrap=True), hexpand=True, valign=Gtk.Align.CENTER, spacing=1)
        if sub:
            texts.append(label(sub, "sub", wrap=True))
        self.append(texts)
        if control:
            control.set_valign(Gtk.Align.CENTER)
            control.update_property([Gtk.AccessibleProperty.LABEL], [title])
            self.append(control)


def icon_button(icon, tip, action, css="round", size=21, weight=2.0):
    b = Gtk.Button(css_classes=[css], child=Icon(icon, size, weight), tooltip_text=tip, valign=Gtk.Align.CENTER)
    b.update_property([Gtk.AccessibleProperty.LABEL], [tip])
    b.connect("clicked", lambda _b: action())
    return b


class Page(Gtk.Box):
    """A screen bound to one pair of AirPods. Controls refresh through update()."""

    def __init__(self, window, pod):
        super().__init__(orientation=V, spacing=12, margin_start=20, margin_end=20, margin_bottom=26)
        self.window, self.store, self.pod = window, window.store, pod
        self.updating, self.refreshers, self.timers = False, [], {}

    def scale(self, send, delay=140):
        """Slider that sends at most every `delay` ms and is left alone while it is being dragged."""
        w = Gtk.Scale.new_with_range(H, 0, 100, 1)
        w.set_draw_value(False)

        def fire():
            self.timers.pop(w, None)
            send(w.get_value())
            return False

        def moved(_w):
            if not self.updating and w not in self.timers:
                self.timers[w] = GLib.timeout_add(delay, fire)
        w.connect("value-changed", moved)
        return w

    def follow(self, scale, get):
        self.refreshers.append(lambda: scale in self.timers or scale.set_value(get()))

    def update(self):
        self.updating = True
        try:
            for fn in self.refreshers:
                fn()
        finally:
            self.updating = False


class Tile(Gtk.Button):
    """Control Center tile: lights up when on. One tap switches or goes to the next choice."""

    def __init__(self, icon, title, color, tap, state, when=lambda: True):
        self.face = box(H, Icon(icon, 21, 2.1), css=["tile-face", color], valign=Gtk.Align.CENTER)
        self.note = label("", "sub", ellipsize=Pango.EllipsizeMode.END, max_width_chars=14)
        texts = box(V, label(title, "tile-title", wrap=True, lines=2, ellipsize=Pango.EllipsizeMode.END, max_width_chars=14), self.note,
                    valign=Gtk.Align.CENTER, hexpand=True)
        super().__init__(css_classes=["cc"], child=box(H, self.face, texts, spacing=10))
        self.title, self.state, self.when = title, state, when
        self.connect("clicked", lambda _b: tap())

    def update(self):
        on, note = self.state()
        (self.add_css_class if on else self.remove_css_class)("on")
        self.note.set_label(note)
        self.update_property([Gtk.AccessibleProperty.LABEL], [f"{self.title}: {note}"])
        self.set_visible(self.when())


class Controls(Page):
    """The one and only sheet. Everything is a tap away, nothing opens another menu."""

    def __init__(self, window, pod):
        super().__init__(window, pod)
        self.set_margin_top(9)
        self.set_margin_bottom(28)
        m, store, app = pod.model, self.store, window.get_application()
        self.tiles = []
        live = lambda: pod.ready                    # noqa: E731

        def flag(icon, title, color, ident, when=live):
            return Tile(icon, title, color, lambda: (store.control(pod, ident, 2 if pod.flag(ident) else 1), store.changed()),
                        lambda: (pod.flag(ident) is True, "On" if pod.flag(ident) else "Off"), when)

        def own(icon, title, color, key, flip=None, note=("Off", "On"), when=lambda: True):
            put = flip or (lambda v: (store.settings.put(key, v), store.changed()))
            return Tile(icon, title, color, lambda: put(not store.settings[key]),
                        lambda: (bool(store.settings[key]), note[bool(store.settings[key])]), when)

        def pick(icon, title, color, ident, names):
            now = lambda: min(pod.value(ident), len(names) - 1)        # noqa: E731
            return Tile(icon, title, color, lambda: (store.control(pod, ident, (now() + 1) % len(names)), store.changed()),
                        lambda: (now() > 0, names[now()]), live)

        first, more = [], []
        if m.adaptive:
            first.append(flag("speech", "Conversation Awareness", "blue", p.CONVERSATION))
        first.append(own("ear", "Ear Detection", "green", "autopause", note=("Off", "Pauses music")))
        if m.anc:
            first.append(own("note", "Music Auto", "pink", "smart", note=("Off", "ANC with music")))
        if pod.tracks_head:
            first.append(own("nod", "Head Gestures", "indigo", "gestures", store.set_gestures, ("Off", "Nod = pause")))
        if not m.headset:
            first.append(pick("mic", "Microphone", "red", p.MIC, ("Automatic", "Always right", "Always left")))
        if m.adaptive:
            first.append(flag("wave", "Personalized Volume", "teal", p.PERSONAL_VOLUME))
            more += [own("quiet", "Duck When Talking", "teal", "duck"),
                     flag("moon", "Pause on Sleep", "indigo", p.SLEEP, lambda: pod.ready and p.SLEEP in pod.controls),
                     flag("off", "Offer “Off” mode", "gray", p.ALLOW_OFF)]
        if m.anc and not m.headset:
            more.append(flag("one", "One-AirPod ANC", "blue", p.ONE_BUD))
        if m.swipe:
            more.append(flag("swipe", "Volume Swipe", "teal", p.VOLUME_SWIPE))
        if m.press:
            more += [pick("press", "Press Speed", "orange", p.CLICK_SPEED, ("Standard", "Slower", "Slowest")),
                     pick("timer", "Hold Time", "orange", p.HOLD_TIME, ("Standard", "Shorter", "Shortest"))]
        if m.case_sound:
            more.append(flag("case", "Case Sounds", "gray", p.CASE_SOUND))
        more += [own("bell", "Notifications", "red", "notify"), own("card", "Connection Card", "blue", "card"),
                 own("stack", "Run in Background", "blue", "background"),
                 Tile("login", "Start at Login", "green", lambda: (app.set_autostart(not app.autostart()), store.changed()),
                      lambda: (app.autostart(), "On" if app.autostart() else "Off"))]

        self.append(Gtk.Box(css_classes=["grabber"], halign=Gtk.Align.CENTER))
        self.append(self._grid(first))

        look = Selector(lambda v: (app.set_appearance(v), store.changed()), 36, "look")
        look.fill([("auto", "Automatic", None), ("light", "Light", None), ("dark", "Dark", None)])
        self.refreshers.append(lambda: look.select(store.settings["appearance"]))
        self.append(look)

        if not m.headset:
            self.find = {}
            row = box(H, box(V, label("Find AirPod", "tile-title"), label("Plays a locating sound.", "sub"), hexpand=True,
                             valign=Gtk.Align.CENTER), spacing=8, css=["tile", "finder"])
            for side, text in (("left", "Left"), ("right", "Right")):
                self.find[side] = Gtk.Button(label=text, css_classes=["chip"], valign=Gtk.Align.CENTER)
                self.find[side].connect("clicked", lambda _b, side=side: store.find(pod, side))
                row.append(self.find[side])
            self.append(row)
            self.refreshers.append(lambda: (row.set_visible(pod.connected and pod.sink is not None), [
                b.set_sensitive(not store.finding) for b in self.find.values()]))

        extra = box(V, self._grid(more), spacing=12)
        if m.anc:
            chips = box(H, spacing=6, homogeneous=True)
            for mode in pod.modes():
                b = Gtk.Button(css_classes=["chip", "small"], child=label("Transp." if mode == p.TRANSPARENCY else SHORT[mode], xalign=.5), tooltip_text=SHORT[mode])
                b.connect("clicked", lambda _b, bit=p.MODE_BIT[mode]: self._cycle(bit))
                self.refreshers.append(lambda b=b, bit=p.MODE_BIT[mode]: (
                    b.add_css_class if pod.value(p.CYCLE) & bit else b.remove_css_class)("on"))
                chips.append(b)
            hold = box(V, label("Press and hold switches between" if not m.headset else "Button switches between", "tile-title"), chips,
                       spacing=10, css=["tile", "pad"])
            self.refreshers.append(lambda: hold.set_visible(pod.ready and p.CYCLE in pod.controls))
            extra.append(hold)
        name = Gtk.Entry(css_classes=["name"], max_length=32, tooltip_text="AirPods name")
        name.set_text(pod.name)
        name.connect("activate", lambda _e: self._rename(name))
        self.refreshers.append(lambda: name.set_sensitive(pod.ready))
        extra.append(name)
        self.info = label("", "caption2", xalign=.5, justify=Gtk.Justification.CENTER, wrap=True, selectable=True)
        self.refreshers.append(lambda: self.info.set_label(" · ".join(
            x for x in (m.name, pod.info.get("model"), pod.info.get("firmware"), pod.info.get("serial")) if x)))
        extra.append(self.info)
        self.more = Gtk.Revealer(child=extra, transition_duration=320)
        toggle = Gtk.Button(label="More", css_classes=["plain"], halign=Gtk.Align.CENTER)

        def unfold(_b):
            on = not self.more.get_reveal_child()
            self.more.set_reveal_child(on)
            self.get_ancestor(Gtk.ScrolledWindow).set_min_content_height(min(720, window.get_height() - 130) if on else -1)
            toggle.set_label("Less" if on else "More")
        toggle.connect("clicked", unfold)
        self.append(self.more)
        cut = Gtk.Button(label="Disconnect", css_classes=["plain", "danger"], halign=Gtk.Align.CENTER)
        cut.connect("clicked", lambda _b: (window.sheet.close(), store.toggle_connection(pod)))
        self.refreshers.append(lambda: cut.set_visible(pod.connected))
        self.append(box(H, toggle, cut, halign=Gtk.Align.CENTER, spacing=20))
        self.update()

    def _grid(self, tiles):
        flow = Gtk.FlowBox(homogeneous=True, min_children_per_line=2, max_children_per_line=2, row_spacing=9, column_spacing=9,
                           selection_mode=Gtk.SelectionMode.NONE)
        for t in tiles:
            child = Gtk.FlowBoxChild(child=t, focusable=False)
            t.bind_property("visible", child, "visible")
            flow.append(child)
        self.tiles += tiles
        return flow

    def _cycle(self, bit):
        mask = self.pod.value(p.CYCLE) ^ bit
        if bin(mask).count("1") < 2:
            return self.window.toast("At least two modes must be on.")
        self.store.control(self.pod, p.CYCLE, mask)
        self.store.changed()

    def _rename(self, entry):
        name = entry.get_text().strip()
        if name and name != self.pod.name:
            try:
                self.store.rename(self.pod, name)
                self.window.toast(f"Renamed to “{name}”.")
            except ValueError as e:
                self.window.toast(str(e))

    def update(self):
        super().update()
        for t in self.tiles:
            t.update()


class Player(Gtk.Overlay):
    """Now playing, on a blurred copy of the cover."""

    def __init__(self, window):
        super().__init__(css_classes=["player"], overflow=Gtk.Overflow.HIDDEN)
        self.window, self.media, self.url = window, window.store.media, None
        self.back = Backdrop()
        self.set_child(self.back)
        self.cover = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, css_classes=["cover"], overflow=Gtk.Overflow.HIDDEN,
                                 can_shrink=True)
        self.blank = box(H, Icon("note", 26), css=["cover", "blank"], halign=Gtk.Align.CENTER)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, hhomogeneous=True, valign=Gtk.Align.CENTER)
        self.stack.set_size_request(54, 54)
        self.stack.add_named(self.blank, "blank")
        self.stack.add_named(self.cover, "cover")
        self.title = label("", "song", ellipsize=Pango.EllipsizeMode.END)
        self.artist = label("", "artist", ellipsize=Pango.EllipsizeMode.END)
        self.play = Icon("play", 26)
        play = Gtk.Button(css_classes=["media"], child=self.play, tooltip_text="Play", valign=Gtk.Align.CENTER)
        play.connect("clicked", lambda _b: self.media.command("PlayPause"))
        self.add_overlay(box(H, self.stack, box(V, self.title, self.artist, hexpand=True, valign=Gtk.Align.CENTER, spacing=1),
                             icon_button("prev", "Previous", lambda: self.media.command("Previous"), "media", 24), play,
                             icon_button("next", "Next", lambda: self.media.command("Next"), "media", 24),
                             spacing=5, css=["player-row"]))

    def update(self):
        now = self.media.now
        self.set_visible(bool(now))
        url = now["art"] if now else ""
        if now:
            self.title.set_label(now["title"])
            self.artist.set_label(now["artist"])
            self.artist.set_visible(bool(now["artist"]))
            self.play.set_name_("pause" if now["playing"] else "play")
        if url != self.url:
            self.url = url
            if url:
                audio.load_cover(url, lambda data, url=url: self._show(url, data))
            else:
                self._show(url, None)

    def _show(self, url, data):
        if url != self.url:
            return
        texture = color = None
        if data:
            try:
                loader = GdkPixbuf.PixbufLoader()
                loader.connect("size-prepared", lambda l, w, h: l.set_size(*(max(1, int(v * min(1, 400 / max(w, h)))) for v in (w, h))))
                loader.write(data)
                loader.close()
                pix = loader.get_pixbuf()
                texture, color = Gdk.Texture.new_for_pixbuf(pix), tint(pix)
            except GLib.Error:
                pass
        self.cover.set_paintable(texture)
        self.back.set_texture(texture)
        (self.add_css_class if texture else self.remove_css_class)("lit")
        self.stack.set_visible_child_name("cover" if texture else "blank")
        self.window.glow(color)


SCENES = (("focus", "Focus", "target"), ("out", "Outside", "sun"), ("talk", "Talk", "speech"), ("sleep", "Sleep", "moon"))


class HomePage(Page):
    def __init__(self, window, pod):
        super().__init__(window, pod)
        m, store = pod.model, self.store
        self.set_margin_top(56)

        # name, status, product
        self.name = label("", "hero-name", ellipsize=Pango.EllipsizeMode.END)
        title = Gtk.Button(css_classes=["titlebutton"], halign=Gtk.Align.CENTER, tooltip_text="Switch AirPods",
                           child=box(H, self.name, Icon("down", 20, 2.4), spacing=5))
        title.connect("clicked", lambda _b: window.choose())
        self.dot = Gtk.Box(css_classes=["dot"], valign=Gtk.Align.CENTER)
        self.status = label("", "hero-sub")
        stills = [f"{m.art}-hero"] if m.headset else [f"{m.art}-hero", f"{m.art}-case"]
        spin = SPIN.get(m.art)
        if not spin and not m.headset:
            stills.insert(0, f"{m.art}-pair")
        if m.headset and spin:
            stills = []
        self.gallery = Gallery(spin, stills, height=196)
        self.append(box(V, title, box(H, self.dot, self.status, spacing=7, halign=Gtk.Align.CENTER), self.gallery, spacing=2))

        self.banner = box(H, label("Audio is playing, but the controls are unreachable. Quit other AirPods apps "
                                   "such as Podwave.", hexpand=True, wrap=True), css=["banner"], spacing=12)
        retry = Gtk.Button(label="Retry", css_classes=["pill"], valign=Gtk.Align.CENTER)
        retry.connect("clicked", lambda _b: (store.open(pod), store.changed()))
        self.banner.append(retry)
        self.append(self.banner)

        # battery
        self.rings = {}
        cells = Gtk.Box()
        for i, (key, text, pic, size) in enumerate((("headset", "Battery", "hero", (32, 36)),) if m.headset else
                                                   (("left", "Left", "left", (24, 34)), ("right", "Right", "right", (24, 34)),
                                                    ("case", "Case", "case", (31, 31)))):
            if i:
                cells.append(Gtk.Box(css_classes=["vline"]))
            self.rings[key] = Ring(f"{m.art}-{pic}", text, size)
            cells.append(self.rings[key])
            if key == "case":
                tap = Gtk.GestureClick()
                tap.connect("released", lambda *_: self.gallery.go(0 if self.gallery.target else self.gallery.count - 1))
                self.rings[key].add_controller(tap)
                self.rings[key].set_cursor(Gdk.Cursor.new_from_name("pointer"))
                self.rings[key].set_tooltip_text("Show the case")
        self.append(box(V, cells, css=["tile", "batteries"]))

        self.connect_button = Gtk.Button(css_classes=["pill", "big"])
        self.connect_button.connect("clicked", lambda _b: store.toggle_connection(pod))
        self.append(self.connect_button)

        # noise control
        self.noise = None
        if m.anc:
            self.modes = Modes(lambda v: store.pick_mode(pod, v))
            level = self.scale(lambda v: store.control(pod, p.ADAPTIVE_LEVEL, int(v)))
            self.follow(level, lambda: pod.value(p.ADAPTIVE_LEVEL, 50))
            level.set_tooltip_text("More noise on the left, less on the right")
            self.adaptive = Gtk.Revealer(child=box(V, level, margin_top=8), transition_duration=280,
                                         transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
            self.noise = box(V, self.modes, self.adaptive, css=["tile", "pad"])
            self.append(self.noise)

        # scenes
        self.scenes = {}
        row = box(H, spacing=8, homogeneous=True)
        for key, text, icon in SCENES:
            if key in ("out", "talk") and not m.anc:
                continue
            b = Gtk.Button(css_classes=["scene"], child=box(H, Icon(icon, 17, 2.2), label(text), spacing=6, halign=Gtk.Align.CENTER))
            b.connect("clicked", lambda _b, key=key: store.start_scene(pod, key))
            self.scenes[key] = b
            row.append(b)
        self.scene_row = row
        self.append(row)

        # music and volume
        self.player = Player(window)
        self.append(self.player)
        volume = self.scale(lambda v: store.set_volume(pod, v), 60)
        volume.add_css_class("thick")
        volume.set_hexpand(True)
        self.follow(volume, lambda: pod.sink["volume"] if pod.sink else 0)
        icon = Icon("speaker", 22)
        icon.set_halign(Gtk.Align.START)
        icon.set_margin_start(17)
        icon.set_can_target(False)
        icon.add_css_class("volume-icon")
        self.volume = Gtk.Overlay(child=volume)
        self.volume.add_overlay(icon)
        self.output = Gtk.Button(label="Play sound on these AirPods", css_classes=["pill", "quiet", "big"])
        self.output.connect("clicked", lambda _b: store.use_as_output(pod))
        self.append(self.volume)
        self.append(self.output)

        self.was_ready, self.turned = pod.ready, 0.0
        self.add_tick_callback(self._follow_head)
        self.update()

    def _follow_head(self, *_):
        """With head gestures on, the picture turns along with the head."""
        head = self.pod.head
        goal = head.yaw / 9 if head else 0.0
        if self.gallery.turning() and abs(goal - self.turned) > .3:
            self.gallery._set_angle(self.gallery.angle + goal - self.turned)
            self.turned = goal
        return True

    def _state(self):
        pod = self.pod
        if pod.busy:
            return "Disconnecting …" if pod.connected else "Connecting …"
        if not pod.connected:
            return "Nearby" if any(c.rough for c in pod.cells.values()) else "Not connected"
        if self.store.sleep_at:
            return f"Music stops in {max(1, round((self.store.sleep_at - time.monotonic()) / 60))} min left"
        left = pod.minutes_left()
        if left:
            return f"About {left // 60} h {left % 60} min left" if left >= 60 else f"About {left} min left"
        return "Connected"

    def update(self):
        super().update()
        pod = self.pod
        self.name.set_label(pod.name)
        state = self._state()
        self.status.set_label(state if pod.name == pod.model.name else f"{pod.model.name} · {state}")
        self.dot.set_css_classes(["dot", "on"] if pod.connected else ["dot"])
        self.banner.set_visible(pod.connected and pod.state == "failed")
        places = pod.places()
        for key, ring in self.rings.items():
            ring.update(pod.cells.get(key), places.get(key))
        self.connect_button.set_visible(not pod.connected)
        self.connect_button.set_sensitive(not pod.busy)
        self.connect_button.set_label("Connecting …" if pod.busy else "Connect")
        if self.noise:
            self.noise.set_visible(pod.ready)
            self.modes.fill([(m, SHORT[m], lambda cr, w, h, m=m: glyph(cr, m, w, h)) for m in pod.modes()])
            self.modes.select(pod.mode)
            self.adaptive.set_reveal_child(pod.mode == p.ADAPTIVE)
        self.scene_row.set_visible(pod.connected and (pod.ready or not pod.model.anc))
        for key, b in self.scenes.items():
            (b.add_css_class if self.store.scene == key else b.remove_css_class)("on")
        self.player.update()
        self.volume.set_visible(pod.sink is not None and pod.sink["default"])
        self.output.set_visible(pod.sink is not None and not pod.sink["default"])
        if pod.ready and not self.was_ready:
            self.gallery.welcome()
        self.was_ready = pod.ready


class PhonePage(Gtk.Box):
    """The iPhone screen, live. The receiver runs only while this page is open."""

    def __init__(self, window):
        super().__init__(orientation=V, spacing=14, margin_top=60, margin_bottom=24, margin_start=20, margin_end=20)
        self.window = window
        self.mirror = phone.Mirror(self.update)
        self.share = phone.Exchange(self._file, self._text)
        self.screen = Phone()
        self.screen.on_shape = window.fit_phone
        self.screen.set_vexpand(True)
        self.title = label("", "phone-title", xalign=.5)
        self.note = label("", "hero-sub", xalign=.5, wrap=True, justify=Gtk.Justification.CENTER)
        self.head = box(V, self.title, self.note, spacing=3)
        self.full = Gtk.Button(css_classes=["pill", "quiet"], child=box(H, Icon("full", 18, 2.2), label("Full Screen"), spacing=7),
                               tooltip_text="Full screen (F11)")
        self.full.connect("clicked", lambda _b: window.fullscreen())
        send = Gtk.Button(css_classes=["pill"], child=box(H, Icon("swap", 18, 2.2), label("Files"), spacing=7))
        send.connect("clicked", lambda _b: self.exchange())
        self.actions = box(H, self.full, send, spacing=10, halign=Gtk.Align.CENTER)
        for w in (self.head, self.screen, self.actions):
            self.append(w)
        self.update()

    def update(self):
        m = self.mirror
        live = m.state == "live"
        self.screen.show(m.paintable if live else None)
        self.head.set_visible(not live)
        self.full.set_visible(live)
        self.title.set_label({"missing": "UxPlay is missing", "failed": "Receiver stopped"}.get(m.state, "Mirror iPhone"))
        self.note.set_label({
            "missing": "Install it with: sudo pacman -S uxplay",
            "failed": "Is UxPlay already running elsewhere? Switch to AirPods and back.",
        }.get(m.state, f"{m.client} is connecting …" if m.client else
              f"Open Control Center, tap Screen Mirroring ⧉ and choose “{m.name}”."))

    def _file(self, path):
        folder = os.path.basename(self.share.folder)
        self.window.toast(f"“{os.path.basename(path)}” is in {folder}.")

    def _text(self, text):
        self.get_clipboard().set(text)
        self.window.toast("Text from your iPhone is on the clipboard.")

    def exchange(self):
        """Sheet with a QR code. The web page behind it disappears together with the sheet."""
        if not self.share.start():
            return self.window.toast("No local network found.")
        code = phone.qr(self.share.url)
        offered = label("", "sub", xalign=.5, wrap=True, justify=Gtk.Justification.CENTER)
        pick = Gtk.Button(label="Share files with iPhone", css_classes=["pill", "big"])

        def chosen(dialog, result):
            try:
                files = dialog.open_multiple_finish(result)
            except GLib.Error:
                return
            self.share.offers += [f.get_path() for f in files if f.get_path() and f.get_path() not in self.share.offers]
            offered.set_label("Shared: " + ", ".join(os.path.basename(f) for f in self.share.offers) +
                              ". Reload the page on your iPhone.")
        pick.connect("clicked", lambda _b: Gtk.FileDialog(title="Files for iPhone").open_multiple(self.window, None, chosen))
        body = box(V, Gtk.Box(css_classes=["grabber"], halign=Gtk.Align.CENTER), label("Scan with your iPhone camera", "sheet-title", xalign=.5),
                   Code(code) if code else label(self.share.url, "sub", selectable=True, wrap=True),
                   label("Send photos, files and text back and forth. Both devices must be on the same network. "
                         "The page disappears as soon as you close this.", "sub", xalign=.5, wrap=True, justify=Gtk.Justification.CENTER),
                   offered, pick, css=["sheetbody"], spacing=14)
        self.window.open_sheet(body, "Files").connect("closed", lambda _s: self.share.stop())

    def open(self):
        self.mirror.start()

    def close(self):
        self.share.stop()
        self.mirror.stop()


class Card(Gtk.Window):
    """The card that greets the AirPods, like on the iPhone."""

    def __init__(self, app, pod):
        super().__init__(application=app, title="AirPods connected", decorated=False, resizable=False, css_classes=["pods", "greeting"])
        if Adw.StyleManager.get_default().get_dark():
            self.add_css_class("dark")
        m = pod.model
        self.set_size_request(400, -1)
        gallery = Gallery(SPIN.get(m.art), [] if SPIN.get(m.art) else [f"{m.art}-hero"], 320, 170)
        rings = box(H, homogeneous=True)
        for key, text, pic in ((("headset", "Battery", "hero"),) if m.headset else (("left", "Left", "left"), ("right", "Right", "right"),
                                                                                    ("case", "Case", "case"))):
            if pod.cells.get(key):
                r = Ring(f"{m.art}-{pic}", text, (24, 32))
                r.update(pod.cells[key], None)
                rings.append(r)
        self.set_child(Gtk.WindowHandle(child=box(V, label(pod.name, "phone-title", xalign=.5, ellipsize=Pango.EllipsizeMode.END),
                                                  gallery, rings, spacing=12, css=["greeting-body"])))
        click = Gtk.GestureClick()
        click.connect("released", lambda *_: (self.destroy(), app.show()))
        self.add_controller(click)
        gallery.connect("map", lambda *_: GLib.idle_add(gallery.welcome) and None)
        GLib.timeout_add(5000, lambda: self.destroy() or False)


class Window(Adw.ApplicationWindow):
    def __init__(self, app, store):
        super().__init__(application=app, title="Pods", default_width=460, default_height=850, css_classes=["pods"])
        self.set_size_request(400, 560)
        monitors = Gdk.Display.get_default().get_monitors()
        room = min((monitors.get_item(i).get_geometry().height for i in range(monitors.get_n_items())), default=1000)
        self.normal = (460, max(560, min(900, room - 110)))
        self.set_default_size(*self.normal)
        self.store, self.home, self.sheet, self.panel = store, None, None, None

        self.lights = box(H, spacing=8, css=["lights"], valign=Gtk.Align.CENTER)
        for css, sign, tip, fn in (("close", "×", "Close", self.close), ("mini", "−", "Minimize", self.minimize),
                                   ("zoom", "+", "Maximize", self._zoom)):
            b = Gtk.Button(css_classes=["light", css], tooltip_text=tip, child=Gtk.Label(label=sign), valign=Gtk.Align.CENTER)
            b.connect("clicked", lambda _b, fn=fn: fn())
            self.lights.append(b)
        self.tabs = Selector(self.go, 34, "look")
        self.tabs.set_size_request(172, -1)
        self.tabs.set_valign(Gtk.Align.CENTER)
        self.tabs.fill([("pods", "AirPods", None), ("phone", "iPhone", None)])
        self.tabs.select("pods", False)
        self.more = icon_button("sliders", "Controls", self.controls)
        self.bar = Gtk.CenterBox(css_classes=["bar"], start_widget=self.lights, center_widget=self.tabs, end_widget=self.more)

        self.body = Adw.Bin()
        self.scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                           child=Adw.Clamp(maximum_size=480, child=self.body))
        self.scroller.get_vadjustment().connect("value-changed", lambda *_: self._edge())
        self.phone = PhonePage(self)
        self.views = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, transition_duration=340)
        self.views.add_named(self.scroller, "pods")
        self.views.add_named(self.phone, "phone")
        over = Gtk.Overlay(child=self.views)
        self.handle = Gtk.WindowHandle(valign=Gtk.Align.START, child=self.bar)
        over.add_overlay(self.handle)
        self.tinted = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), self.tinted, Gtk.STYLE_PROVIDER_PRIORITY_USER + 2)
        self.toasts = Adw.ToastOverlay(child=over)
        self.set_content(self.toasts)

        Adw.StyleManager.get_default().connect("notify::dark", lambda *_: self._dark())
        self._dark()
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._key)
        self.add_controller(keys)
        store.watchers.append(self.update)
        self.connect("notify::visible", lambda *_: (store.set_visible(self.get_visible()), self._receive()))
        self.connect("notify::fullscreened", lambda *_: self._full())
        self.connect("close-request", self._closing)
        self.update()

    def go(self, view):
        self.tabs.select(view)
        self.views.set_visible_child_name(view)
        self.more.set_visible(view == "pods")
        self._edge()
        self._receive()

    def _receive(self):
        """Nobody can mirror to this computer unless the iPhone page is on screen."""
        if self.get_visible() and self.views.get_visible_child_name() == "phone":
            self.phone.open()
        else:
            self.phone.close()

    def _full(self):
        on = self.is_fullscreen()
        self.handle.set_visible(not on)
        self.phone.actions.set_visible(not on)
        for side in ("top", "bottom", "start", "end"):
            self.phone.set_property("margin-" + side, 0 if on else {"top": 60, "bottom": 24}.get(side, 20))
        self.phone.screen.set_bare(on)

    def fit_phone(self, wide):
        """Follow the iPhone when it is turned."""
        if not self.is_fullscreen() and not self.is_maximized():
            self.set_default_size(*((940, 580) if wide else self.normal))

    def glow(self, color):
        """The music colours the room."""
        rgb = "{}, {}, {}".format(*color) if color else None
        self.tinted.load_from_string(
            f"window.pods {{ --g1: rgba({rgb}, .62); --g1z: rgba({rgb}, 0); }}" if rgb else "")

    def _edge(self):
        """Fade the content out behind the window buttons once it scrolls below them."""
        under = self.views.get_visible_child_name() == "pods" and self.scroller.get_vadjustment().get_value() > 4
        (self.bar.add_css_class if under else self.bar.remove_css_class)("under")

    def open_sheet(self, child, title):
        if self.sheet:
            self.sheet.force_close()
        sheet = Adw.Dialog(title=title, content_width=430, presentation_mode=Adw.DialogPresentationMode.BOTTOM_SHEET, child=child)
        self.sheet = sheet

        def closed(_s):
            if self.sheet is sheet:
                self.sheet = self.panel = None
        sheet.connect("closed", closed)
        sheet.present(self)
        return sheet

    def controls(self):
        pod = self.store.current()
        if pod:
            panel = Controls(self, pod)
            self.open_sheet(Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True, child=panel,
                                                css_classes=["sheetscroll"], overflow=Gtk.Overflow.HIDDEN),
                            "Controls")
            self.panel = panel

    def _empty(self):
        on = self.store.bluez.powered
        settings = Gtk.Button(label="Open Bluetooth", css_classes=["pill", "big"], margin_top=18)
        settings.connect("clicked", lambda _b: GLib.spawn_async(["gnome-control-center", "bluetooth"],
                                                                flags=GLib.SpawnFlags.SEARCH_PATH))
        note = ("Open the case, hold the button until the light flashes white, then pair the AirPods." if on
                else "Turn on Bluetooth to control your AirPods.")
        return box(V, picture("5-case", 190, 160),
                   label("No AirPods found" if on else "Bluetooth is off", "empty-title", xalign=.5),
                   label(note, "hero-sub", xalign=.5, wrap=True, justify=Gtk.Justification.CENTER), settings,
                   valign=Gtk.Align.CENTER, spacing=8, margin_start=34, margin_end=34)

    def choose(self):
        """Sheet from the bottom with all paired AirPods."""
        rows = box(V, css=["tile"], overflow=Gtk.Overflow.HIDDEN)
        now = self.store.current()
        for i, pod in enumerate(self.store.pods.values()):
            if i:
                rows.append(Gtk.Box(css_classes=["sep"]))
            low = pod.lowest() if pod.connected else None
            sub = f"Connected · {low} %" if low is not None else "Connected" if pod.connected else pod.model.name
            mark = box(H, Icon("check", 19, 2.7), css=["mark"], valign=Gtk.Align.CENTER)
            mark.set_opacity(pod is now)
            texts = box(V, label(pod.name, "title", ellipsize=Pango.EllipsizeMode.END), label(sub, "sub"), hexpand=True,
                        valign=Gtk.Align.CENTER, spacing=1)
            b = Gtk.Button(css_classes=["rowbutton"], child=box(H, picture(f"{pod.model.art}-hero", 46, 46), texts, mark,
                                                               spacing=14, css=["row"]))
            b.connect("clicked", lambda _b, pod=pod: (self.sheet.close(), self.store.settings.put("selected", pod.path),
                                                      self.store.changed()))
            rows.append(b)
        self.open_sheet(box(V, Gtk.Box(css_classes=["grabber"], halign=Gtk.Align.CENTER),
                            label("My AirPods", "sheet-title", xalign=.5), rows, css=["sheetbody"], spacing=12), "My AirPods")

    def _closing(self, _w):
        if self.store.settings["background"]:
            self.set_visible(False)
            return True
        self.get_application().quit()
        return False

    def _zoom(self):
        self.unmaximize() if self.is_maximized() else self.maximize()

    def _dark(self):
        on = Adw.StyleManager.get_default().get_dark()
        (self.add_css_class if on else self.remove_css_class)("dark")

    def _key(self, _c, key, _code, mods):
        if key == Gdk.KEY_F11 or key == Gdk.KEY_Escape and self.is_fullscreen():
            if self.is_fullscreen():
                self.unfullscreen()
            elif self.phone.mirror.state == "live":
                self.fullscreen()
            return True
        if mods & Gdk.ModifierType.CONTROL_MASK:
            if key == Gdk.KEY_w:
                self.close()
            elif key == Gdk.KEY_q:
                self.get_application().quit()
            else:
                return False
            return True
        return False

    def toast(self, text):
        self.toasts.dismiss_all()
        self.toasts.add_toast(Adw.Toast(title=GLib.markup_escape_text(text), timeout=4))

    def update(self):
        now = self.store.current()
        self.more.set_visible(bool(now) and self.views.get_visible_child_name() == "pods")
        if self.panel and self.panel.pod is now:
            self.panel.update()
        elif self.panel:
            self.sheet.force_close()
        if not now:
            self.home = None
            self.body.set_child(self._empty())
        elif not self.home or self.home.pod is not now or self.home.model is not now.model:
            self.home = HomePage(self, now)
            self.home.model = now.model
            self.body.set_child(self.home)
        else:
            self.home.update()
