"""The cat window: a small cat that watches the screen while nopaws is frozen.

Runs unprivileged in the user's session (`nopaws cat`), through XWayland, and
follows the daemon's read-only event socket. It never takes input: the window
is override-redirect with an empty input shape.
"""

import logging
import math
import os
import random
import signal
import threading
from pathlib import Path

log = logging.getLogger(__name__)

ART_DIR = Path(__file__).parent / "art"
FRAMES = ("watch", "blink", "alert", "hiss", "point", "camera", "smug", "bye", "duck")

WIN_W, WIN_H = 420, 320
CAT = 230  # drawn size of the cat at scale 1.0
PEEK_SCALE = 0.6
PEEK_SHOWN = 0.6  # share of the cat's width inside the window while peeking
PEEK_TOP = 16
JUMP_MARGIN = 16

ALERT_MS = 700
CYCLE_MS = 1400
SMUG_MS = 2000
BYE_MS = 1400
BLINK_MS = 200
BLINK_EVERY_MS = (4000, 8000)
TICK_MS = 16  # ~60 fps, only while something moves
SLIDE_S = 0.9  # peek in or back to peeking
JUMP_S = 1.0  # jump out
BUBBLE_S = 0.6  # bubble pops in
FADE_S = 0.3  # bubble goes away
DUCK_S = 0.9  # slide out after waving bye


def bubble_text(camera: bool) -> str | None:
    if camera:
        return "Hey! Paws off!\n📸 Smile, you're on camera."
    return "Hey! Paws off!"


def anchor(
    workarea: tuple[int, int, int, int], width: int, height: int, margin: int = 24
) -> tuple[int, int]:
    """Top-left window position that puts a width×height window top-right."""
    x, y, w, _h = workarea
    return x + w - width - margin, y


class CatModel:
    """Turns event-socket states into the cat's pose."""

    def __init__(self) -> None:
        self.pose = "hidden"
        self.camera = False

    def apply(self, event: dict) -> str:
        state = event.get("state")
        if state == "frozen" or (state in ("touched", "quiet") and "camera" in event):
            self.camera = event.get("camera") is True
        if state == "frozen":
            self.pose = "peek"
        elif state == "touched":
            self.pose = "jump"
        elif state == "quiet":
            self.pose = "peek"
        elif state == "unfrozen":
            self.pose = "hidden"
        return self.pose


# --- animation math (no GTK) ---------------------------------------------


def ease_out_cubic(t: float) -> float:
    return 1 - (1 - t) ** 3


def ease_in_cubic(t: float) -> float:
    return t**3


def ease_out_back(t: float) -> float:
    c1 = 1.4  # slight overshoot (~8%)
    c3 = c1 + 1
    return 1 + c3 * (t - 1) ** 3 + c1 * (t - 1) ** 2


class Tween:
    """One animated number."""

    def __init__(self, value: float) -> None:
        self.value = value
        self._anim: tuple[float, float, float, float, object] | None = None

    def to(self, target: float, dur: float, ease, now: float) -> None:
        if dur <= 0:
            self.value, self._anim = target, None
        else:
            self._anim = (self.value, target, now, dur, ease)

    def step(self, now: float) -> bool:
        """Advance to `now`; True while still moving."""
        if self._anim is None:
            return False
        start, end, t0, dur, ease = self._anim
        t = min(1.0, (now - t0) / dur)
        self.value = start + (end - start) * ease(t)
        if t >= 1.0:
            self.value, self._anim = end, None
            return False
        return True


def peek_center() -> tuple[float, float]:
    s = CAT * PEEK_SCALE
    return WIN_W - PEEK_SHOWN * s + s / 2, PEEK_TOP + s / 2


def jump_center() -> tuple[float, float]:
    return WIN_W - JUMP_MARGIN - CAT / 2, WIN_H - JUMP_MARGIN - CAT / 2


def out_center() -> tuple[float, float]:
    s = CAT * PEEK_SCALE
    return WIN_W + s / 2 + 2, PEEK_TOP + s / 2


# --- entry point --------------------------------------------------------


def missing_frames(art_dir: Path) -> list[str]:
    return [f"{n}.webp" for n in FRAMES if not (art_dir / f"{n}.webp").is_file()]


def main(events_path: str, art_dir: Path | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    art_dir = Path(art_dir) if art_dir is not None else ART_DIR
    missing = missing_frames(art_dir)
    if missing:
        log.error("cat art missing in %s: %s", art_dir, ", ".join(missing))
        return 1

    os.environ.setdefault("GDK_BACKEND", "x11")
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        gi.require_version("GdkPixbuf", "2.0")
        gi.require_version("Pango", "1.0")
        gi.require_version("PangoCairo", "1.0")
        gi.require_foreign("cairo")
        from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # noqa: F401
    except (ImportError, ValueError) as e:
        log.error("GTK 3 with cairo is not available: %s", e)
        return 1

    if Gdk.Display.get_default() is None:
        log.error("no display to draw the cat on")
        return 1

    frames = {}
    for name in FRAMES:
        path = art_dir / f"{name}.webp"
        try:
            frames[name] = GdkPixbuf.Pixbuf.new_from_file(str(path))
        except GLib.Error as e:
            log.error("cannot load %s: %s", path, e.message)
            return 1

    from nopaws import catclient

    cat = _CatWindow(frames)
    stop = threading.Event()

    def on_state(event: dict) -> None:
        GLib.idle_add(cat.on_event, event)

    follower = threading.Thread(
        target=catclient.follow, args=(events_path, on_state, stop), daemon=True,
        name="nopaws-cat-follow",
    )
    follower.start()

    def quit_(*_a):
        Gtk.main_quit()
        return GLib.SOURCE_REMOVE

    for sig in (signal.SIGINT, signal.SIGTERM):
        _signal_add(sig, quit_)
    log.info("cat is watching %s", events_path)
    try:
        Gtk.main()
    finally:
        stop.set()
    return 0


def _signal_add(sig: int, fn) -> None:
    import gi
    from gi.repository import GLib

    try:
        gi.require_version("GLibUnix", "2.0")
        from gi.repository import GLibUnix

        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, sig, fn)
    except (ImportError, ValueError, AttributeError):
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, fn)


class _CatWindow:
    """GTK side. Only touched from the GTK main loop."""

    def __init__(self, frames: dict) -> None:
        import cairo
        from gi.repository import Gdk, GLib, Gtk

        self._Gdk, self._GLib, self._Gtk, self._cairo = Gdk, GLib, Gtk, cairo
        self.frames = frames
        self.model = CatModel()
        self.frame = "watch"
        self._gen = 0  # bumped on every phase change; stale timers check it
        self._tick_id: int | None = None
        self._cycle = 0

        ox, oy = out_center()
        self.cx, self.cy = Tween(ox), Tween(oy)
        self.scale = Tween(PEEK_SCALE)
        self.bubble = Tween(0.0)

        win = Gtk.Window(type=Gtk.WindowType.POPUP)
        win.set_default_size(WIN_W, WIN_H)
        win.set_size_request(WIN_W, WIN_H)
        win.set_title("nopaws cat")
        win.set_app_paintable(True)
        win.set_accept_focus(False)
        win.set_keep_above(True)
        win.set_skip_taskbar_hint(True)
        win.set_skip_pager_hint(True)
        visual = win.get_screen().get_rgba_visual()
        if visual is not None:
            win.set_visual(visual)
        else:
            log.warning("no RGBA visual: the cat will have a box around it")
        win.connect("draw", self._draw)
        self.win = win

    # time ---------------------------------------------------------------

    def _now(self) -> float:
        return self._GLib.get_monotonic_time() / 1e6

    def _later(self, ms: int, fn) -> None:
        gen = self._gen

        def run():
            if gen == self._gen:
                fn()
            return self._GLib.SOURCE_REMOVE

        self._GLib.timeout_add(ms, run)

    def _animate(self) -> None:
        if self._tick_id is None:
            self._tick_id = self._GLib.timeout_add(TICK_MS, self._tick)
        self.win.queue_draw()

    def _tick(self) -> bool:
        now = self._now()
        moving = [t.step(now) for t in (self.cx, self.cy, self.scale, self.bubble)]
        self.win.queue_draw()
        if any(moving):
            return True
        self._tick_id = None
        return False

    def _set_frame(self, name: str) -> None:
        self.frame = name
        self.win.queue_draw()

    # events -------------------------------------------------------------

    def on_event(self, event: dict) -> bool:
        before = self.model.pose
        pose = self.model.apply(event)
        state = event.get("state")
        if state == "frozen" and before == "hidden":
            self._peek(from_out=True)
        elif state == "touched" and before != "jump":
            self._jump()
        elif state == "touched":
            self.win.queue_draw()  # the bubble may now mention the camera
        elif state == "quiet" and before == "jump":
            self._quiet()
        elif state == "quiet" and before == "hidden":
            self._peek(from_out=True)  # connected mid-lock, after the jump
        elif state == "unfrozen" and before != "hidden":
            self._leave()
        log.debug("event %s: %s -> %s", state, before, pose)
        return self._GLib.SOURCE_REMOVE

    # phases -------------------------------------------------------------

    def _show(self) -> None:
        if self.win.get_visible():
            return
        Gdk = self._Gdk
        display = Gdk.Display.get_default()
        monitor = display.get_primary_monitor() or display.get_monitor(0)
        wa = monitor.get_workarea()
        # margin 0: the cat peeks in from the very edge of the screen
        self.win.move(*anchor((wa.x, wa.y, wa.width, wa.height), WIN_W, WIN_H, margin=0))
        self.win.show_all()
        gdk_win = self.win.get_window()
        if gdk_win is not None:
            gdk_win.input_shape_combine_region(self._cairo.Region(), 0, 0)

    def _peek(self, from_out: bool = False) -> None:
        self._gen += 1
        now = self._now()
        if from_out:
            ox, oy = out_center()
            self.cx.to(ox, 0, None, now)
            self.cy.to(oy, 0, None, now)
            self.scale.to(PEEK_SCALE, 0, None, now)
            self.bubble.to(0.0, 0, None, now)
        self._show()
        self._set_frame("watch")
        px, py = peek_center()
        self.cx.to(px, SLIDE_S, ease_out_cubic, now)
        self.cy.to(py, SLIDE_S, ease_out_cubic, now)
        self.scale.to(PEEK_SCALE, SLIDE_S, ease_out_cubic, now)
        self.bubble.to(0.0, FADE_S, ease_out_cubic, now)
        self._animate()
        self._next_blink()

    def _next_blink(self) -> None:
        def blink():
            self._set_frame("blink")
            self._later(BLINK_MS, unblink)

        def unblink():
            self._set_frame("watch")
            self._next_blink()

        self._later(random.randint(*BLINK_EVERY_MS), blink)

    def _jump(self) -> None:
        self._gen += 1
        if not self.win.get_visible():
            self._peek(from_out=True)
            self._gen += 1
        self._set_frame("alert")
        self._later(ALERT_MS, self._jump_out)

    def _jump_out(self) -> None:
        now = self._now()
        jx, jy = jump_center()
        self.cx.to(jx, JUMP_S, ease_out_cubic, now)
        self.cy.to(jy, JUMP_S, ease_out_cubic, now)
        self.scale.to(1.0, JUMP_S, ease_out_back, now)
        self.bubble.to(1.0, BUBBLE_S, ease_out_back, now)
        self._animate()
        self._cycle = 0
        self._cycle_frame()

    def _cycle_frame(self) -> None:
        poses = ["hiss", "point"] + (["camera"] if self.model.camera else [])
        self._set_frame(poses[self._cycle % len(poses)])
        self._cycle += 1
        self._later(CYCLE_MS, self._cycle_frame)

    def _quiet(self) -> None:
        self._gen += 1
        self._set_frame("smug")
        self.bubble.to(0.0, FADE_S, ease_out_cubic, self._now())
        self._animate()
        self._later(SMUG_MS, self._peek)

    def _leave(self) -> None:
        self._gen += 1
        self._set_frame("bye")
        self.bubble.to(0.0, FADE_S, ease_out_cubic, self._now())
        self._animate()
        self._later(BYE_MS, self._duck)

    def _duck(self) -> None:
        self._set_frame("duck")
        now = self._now()
        ox, _oy = out_center()
        self.cx.to(ox + CAT * (self.scale.value - PEEK_SCALE) / 2, DUCK_S, ease_in_cubic, now)
        self._animate()
        self._later(int(DUCK_S * 1000) + 50, self.win.hide)

    # drawing ------------------------------------------------------------

    def _draw(self, _widget, cr) -> bool:
        cairo = self._cairo
        cr.set_operator(cairo.OPERATOR_SOURCE)
        cr.set_source_rgba(0, 0, 0, 0)
        cr.paint()
        cr.set_operator(cairo.OPERATOR_OVER)
        if self.bubble.value > 0.01:
            self._draw_bubble(cr, self.bubble.value)
        self._draw_cat(cr)
        return True

    def _draw_cat(self, cr) -> None:
        pb = self.frames[self.frame]
        size = CAT * self.scale.value
        cr.save()
        cr.translate(self.cx.value - size / 2, self.cy.value - size / 2)
        cr.scale(size / pb.get_width(), size / pb.get_height())
        self._Gdk.cairo_set_source_pixbuf(cr, pb, 0, 0)
        cr.paint()
        cr.restore()

    def _draw_bubble(self, cr, k: float) -> None:
        from gi.repository import Pango, PangoCairo

        GLib = self._GLib
        lines = bubble_text(self.model.camera).split("\n")
        markup = f"<b><span size='large'>{GLib.markup_escape_text(lines[0])}</span></b>"
        for extra in lines[1:]:
            markup += "\n" + GLib.markup_escape_text(extra)
        layout = PangoCairo.create_layout(cr)
        layout.set_font_description(Pango.FontDescription("Sans 12"))
        layout.set_markup(markup, -1)
        tw, th = layout.get_pixel_size()

        pad, r = 12, 14
        w, h = tw + 2 * pad, th + 2 * pad
        jx, jy = jump_center()
        # bottom-right corner sits just left of and above the jumped cat's head
        right = min(jx - CAT * 0.05, WIN_W - 8)
        left = max(8, right - w)
        top = max(8, jy - CAT / 2 - h + 6)
        tail_x, tail_y = right - 36, top + h + 16

        cr.save()
        # pop: scale around the tail tip
        cr.translate(tail_x, tail_y)
        cr.scale(k, k)
        cr.translate(-tail_x, -tail_y)

        cr.new_sub_path()
        cr.arc(left + w - r, top + r, r, -math.pi / 2, 0)
        cr.arc(left + w - r, top + h - r, r, 0, math.pi / 2)
        cr.line_to(tail_x + 4, top + h)
        cr.line_to(tail_x, tail_y)
        cr.line_to(tail_x - 14, top + h)
        cr.arc(left + r, top + h - r, r, math.pi / 2, math.pi)
        cr.arc(left + r, top + r, r, math.pi, 3 * math.pi / 2)
        cr.close_path()
        cr.set_source_rgba(1, 1, 1, 0.96)
        cr.fill_preserve()
        cr.set_source_rgba(0.12, 0.12, 0.12, 1)
        cr.set_line_width(2.5)
        cr.stroke()

        cr.move_to(left + pad, top + pad)
        cr.set_source_rgba(0.1, 0.1, 0.1, 1)
        PangoCairo.show_layout(cr, layout)
        cr.restore()
