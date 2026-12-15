#!/usr/bin/env python3
"""R1 Overlay: live button test / OBS overlay for Magicsee R1 ring remotes.

Shows two R1 slots side by side; each R1 that connects takes the first free
slot and keeps it (matched by its Bluetooth address) when it reconnects.
Everything pressed lights up. Works in the R1's mouse mode (hold the side
button + D) and gamepad mode (side + B), and shows which one it's in.

Reads the remote's raw HID reports (/dev/hidraw*), which Kything's grab of its
input devices doesn't block. Needs Kything's udev rule
(packaging/70-kything-devices.rules) so your user may read them.

Keys in the window: G = toggle black/green background, Q/Esc = quit.
"""
import glob, math, os, select, sys, threading, time

import cairo
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gtk, Gdk, GLib

R1_HID_ID = "0005:0000004C:0000014C"
SLOTS = 2
FLASH = 0.2        # mouse-mode C/D/trigger/bumper send press+release at once: light this long
STEP_HOLD = 0.15   # mouse-mode stick: a direction shows as held this long after a jump
                   # (fallback: letting go sends an all-zero report, which clears it at once)
# gamepad-mode report (ID 4): 12 button bits, then 2-bit X and Y (0..2, 1 = centre)
GAMEPAD_BITS = {9: "A", 0: "B", 8: "C", 1: "D", 6: "TRIGGER", 7: "BUMPER"}  # TR2, A, TL2, B, TL, TR
GAMEPAD_ONLY = {3, 4, 6, 7, 8, 9}
MOUSEMODE_PAD_BITS = {0: "A", 1: "B"}


def hid_info(hidraw):
    try:
        lines = open(f"/sys/class/hidraw/{hidraw}/device/uevent").read().splitlines()
    except OSError:
        return {}
    return dict(l.split("=", 1) for l in lines if "=" in l)


class Pad:
    def __init__(self):
        self.uniq = None        # Bluetooth address of the R1 in this slot
        self.connected = False
        self.mode = "mouse"     # guess until the remote gives itself away
        self.gx = self.gy = 0   # gamepad-mode stick, -1/0/1
        self.steps = {}         # mouse mode: (axis, sign) -> time of last jump
        self.held = set()       # buttons with real press/release
        self.flash = {}         # button -> light-until time
        self.other_mode = 0.0   # time keyboard-node keys were last seen (unsupported mode)

    def stick(self, now):
        if self.mode == "gamepad":
            return self.gx, self.gy
        def axis(a):
            for sign in (1, -1):
                t = self.steps.get((a, sign))
                if t is not None and now - t < STEP_HOLD:
                    return sign
            return 0
        return axis("x"), axis("y")

    def lit(self, now):
        return self.held | {k for k, t in self.flash.items() if now < t}


class State:
    def __init__(self):
        self.lock = threading.Lock()
        self.pads = [Pad() for _ in range(SLOTS)]

    def slot_for(self, uniq):
        for p in self.pads:
            if p.uniq == uniq:
                return p
        for p in self.pads:
            if not p.connected:
                p.uniq = uniq
                return p
        return None


def handle(p, rep, now):
    """Apply one raw HID report (first byte = report ID) to pad p."""
    rid = rep[0]
    if rid == 1 and len(rep) >= 4:            # mouse: buttons, X, Y (signed bytes)
        p.mode = "mouse"
        for bit, name in ((0, "TRIGGER"), (1, "BUMPER")):
            if rep[1] >> bit & 1:
                p.flash[name] = now + FLASH
        if not any(rep[1:4]):
            p.steps.clear()                   # all-zero report = stick let go
        for a, v in (("x", rep[2]), ("y", rep[3])):
            v = v - 256 if v > 127 else v
            if v:
                sign = 1 if v > 0 else -1
                p.steps[(a, sign)] = now
                p.steps.pop((a, -sign), None)
    elif rid == 2 and len(rep) >= 2:          # media keys: bit 0 vol+, bit 1 vol-
        if rep[1] & 3:
            p.mode = "mouse"
        if rep[1] & 1:
            p.flash["C"] = now + FLASH
        if rep[1] & 2:
            p.flash["D"] = now + FLASH
    elif rid == 3 and len(rep) >= 4:          # keyboard: only used by other modes
        if any(rep[2:]):
            p.other_mode = now
    elif rid == 4 and len(rep) >= 3:          # gamepad
        v = rep[1] | rep[2] << 8
        bits = {i for i in range(12) if v >> i & 1}
        x, y = v >> 12 & 3, v >> 14 & 3
        if bits & GAMEPAD_ONLY or 2 in (x, y):
            p.mode = "gamepad"
        if p.mode == "gamepad":
            p.gx, p.gy = x - 1, y - 1
            p.held = {GAMEPAD_BITS[i] for i in bits if i in GAMEPAD_BITS}
        else:
            p.held = {MOUSEMODE_PAD_BITS[i] for i in bits if i in MOUSEMODE_PAD_BITS}


def reader(state, on_change):
    open_fds = {}   # fd -> (path, uniq)
    while True:
        known = {v[0] for v in open_fds.values()}
        for path in glob.glob("/dev/hidraw*"):
            if path in known:
                continue
            info = hid_info(os.path.basename(path))
            if info.get("HID_ID") != R1_HID_ID:
                continue
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue   # no access: install Kything's udev rule
            uniq = info.get("HID_UNIQ") or path
            open_fds[fd] = (path, uniq)
            with state.lock:
                p = state.slot_for(uniq)
                if p:
                    p.connected = True
                    p.held.clear(); p.flash.clear(); p.steps.clear()
                    p.gx = p.gy = 0
            on_change()
        r, _, _ = select.select(list(open_fds), [], [], 0.5)
        for fd in r:
            path, uniq = open_fds[fd]
            try:
                rep = os.read(fd, 64)
                if not rep:
                    raise OSError
            except BlockingIOError:
                continue
            except OSError:
                os.close(fd)
                del open_fds[fd]
                with state.lock:
                    for p in state.pads:
                        if p.uniq == uniq:
                            p.connected = False
                            p.held.clear(); p.flash.clear(); p.steps.clear()
                on_change()
                continue
            with state.lock:
                p = next((p for p in state.pads if p.uniq == uniq), None)
                if p:
                    handle(p, rep, time.monotonic())
            on_change()


# --- drawing -----------------------------------------------------------------
PW, H = 300, 440           # one panel; canvas = SLOTS panels wide
W = PW * SLOTS
LINE = (1, 1, 1)
DIM = (0.45, 0.45, 0.45)
ON = (0.35, 0.85, 1.0)
WARN = (1.0, 0.75, 0.3)


class Overlay(Gtk.ApplicationWindow):
    def __init__(self, app, state):
        super().__init__(application=app, title="R1 Overlay")
        self.state = state
        self.green = False
        self.set_default_size(W, H)
        self.pic = Gtk.Picture(content_fit=Gtk.ContentFit.CONTAIN, can_shrink=True)
        self.set_child(self.pic)
        self.css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.pending = False
        self.refresh()
        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)
        GLib.timeout_add(50, self._tick)  # expire flashes / mouse-mode stick holds

    def _tick(self):
        self.refresh()
        return True

    def on_key(self, _c, keyval, _code, _mods):
        name = (chr(keyval) if keyval < 256 else "").lower()
        if name == "g":
            self.green = not self.green
            self.refresh()
        elif name == "q" or keyval == 0xFF1B:
            self.close()
        return True

    def refresh(self):
        if not self.pending:
            self.pending = True
            GLib.idle_add(self._render)

    def _render(self):
        self.pending = False
        scale = 2
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, W * scale, H * scale)
        cr = cairo.Context(surf)
        cr.scale(scale, scale)
        cr.set_source_rgb(*((0, 1, 0) if self.green else (0, 0, 0)))
        cr.paint()
        with self.state.lock:
            now = time.monotonic()
            pads = [(p.connected, *p.stick(now), p.lit(now), p.uniq, p.mode, p.other_mode)
                    for p in self.state.pads]
        for i, pad in enumerate(pads):
            cr.save()
            cr.translate(i * PW, 0)
            self.draw_pad(cr, i + 1, *pad, bg=(0, 1, 0) if self.green else (0, 0, 0))
            cr.restore()
        surf.flush()
        tex = Gdk.MemoryTexture.new(W * scale, H * scale,
                                    Gdk.MemoryFormat.B8G8R8A8_PREMULTIPLIED,
                                    GLib.Bytes.new(bytes(surf.get_data())), surf.get_stride())
        self.pic.set_paintable(tex)
        self.css.load_from_string(f"window {{ background: {'lime' if self.green else 'black'}; }}")
        return False

    def draw_pad(self, cr, n, connected, sx, sy, btn, uniq, mode, other_mode, bg=(0, 0, 0)):
        line = LINE if connected else DIM
        cx = PW / 2
        cr.set_line_width(2.5)

        def stroke(on=False):
            if on:
                cr.set_source_rgb(*ON)
                cr.fill_preserve()
            cr.set_source_rgb(*line)
            cr.stroke()

        def rrect(x, y, w, h, r):
            cr.new_sub_path()
            cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
            cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
            cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
            cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
            cr.close_path()

        def label(text, x, y, size=16, dark=False, colour=None):
            cr.select_font_face("Sans", 0, 1)
            cr.set_font_size(size)
            ext = cr.text_extents(text)
            cr.move_to(x - ext.width / 2 - ext.x_bearing, y - ext.height / 2 - ext.y_bearing)
            cr.set_source_rgb(*((0, 0, 0) if dark else (colour or line)))
            cr.show_text(text)
            cr.new_path()

        # header
        status = (f"R1 #{n}  ·  {mode} mode" if connected
                  else f"R1 #{n}  ·  not connected")
        label(status, cx, 22, 14)

        # finger ring (behind the body, top)
        rrect(cx - 30, 44, 60, 40, 12)
        cr.set_source_rgb(*line); cr.stroke()

        # body: rounded capsule
        bx, by, bw, bh = cx - 80, 70, 160, 300
        rrect(bx, by, bw, bh, 78)
        cr.set_source_rgb(*bg); cr.fill_preserve()   # hide the ring behind it
        cr.set_source_rgb(*line); cr.set_line_width(2); cr.stroke(); cr.set_line_width(2.5)

        # side (mode) button on the left edge: sends nothing, never lights
        rrect(bx - 9, by + 70, 12, 46, 5)
        stroke()
        label("M", bx - 22, by + 93, 12, colour=DIM)

        # trigger + bumper sit on the back: drawn as tabs on the right edge
        for key, y, txt in (("BUMPER", by + 40, "bumper"), ("TRIGGER", by + 115, "trigger")):
            on = key in btn
            rrect(bx + bw - 4, y, 16, 56, 6)
            stroke(on)
            cr.save()
            cr.translate(bx + bw + 26, y + 28)
            cr.rotate(math.pi / 2)
            label(txt, 0, 0, 12, colour=ON if on else line)
            cr.restore()

        # joystick: 8-way digital, so the knob snaps to the edge
        jx, jy = cx, by + 82
        cr.arc(jx, jy, 46, 0, 2 * math.pi)
        stroke()
        moved = bool(sx or sy)
        k = 24 / (math.sqrt(2) if sx and sy else 1)
        cr.arc(jx + sx * k, jy + sy * k, 22, 0, 2 * math.pi)
        stroke(moved)

        # face buttons, laid out like the remote: A B / C D
        for key, dx, dy in (("A", -1, 0), ("B", 1, 0), ("C", -1, 1), ("D", 1, 1)):
            x, y = cx + dx * 32, by + 178 + dy * 62
            on = key in btn
            cr.arc(x, y, 23, 0, 2 * math.pi)
            stroke(on)
            label(key, x, y, 18, dark=on)

        if connected and time.monotonic() - other_mode < 4:
            label("This mode isn't supported.", cx, by + bh + 32, 12, colour=WARN)
            label("Side + D = mouse mode, side + B = gamepad.", cx, by + bh + 50, 12, colour=WARN)


def main():
    state = State()
    app = Gtk.Application(application_id="local.nick.R1Overlay")
    win_ref = {}

    def changed():
        w = win_ref.get("w")
        if w:
            GLib.idle_add(w.refresh)

    def activate(app):
        w = Overlay(app, state)
        win_ref["w"] = w
        w.present()

    app.connect("activate", activate)
    threading.Thread(target=reader, args=(state, changed), daemon=True).start()
    sys.exit(app.run([]))


if __name__ == "__main__":
    main()
