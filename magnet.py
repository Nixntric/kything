#!/usr/bin/python3
"""Kything's magnetic pointer: a flick of the left stick jumps to the nearest
clickable thing in that direction.

Runs as a helper process (system python3: it needs PyGObject's AT-SPI bindings,
which Kything's venv doesn't have). Kything writes one command per line:

  start          the stick just left the centre: remember the pointer, refresh targets
  flick DX DY    a quick flick in direction (DX, DY): jump to the best target

Targets come from the focused window's accessibility tree (AT-SPI: GTK, Qt,
GNOME Shell's own top bar, and Chromium/Electron apps started with
--force-renderer-accessibility). Where that finds next to nothing (games,
canvas apps), a small UI detector looks at a screenshot instead (vision.py).
Window positions, the pointer, warping and screenshots go through the shell
extension (org.nick.KythingMagnet), because Wayland apps can't see them.
"""
import json
import math
import os
import sys
import time

import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, Gio, GLib  # noqa: E402

S, R = Atspi.StateType, Atspi.Role

CONE = math.radians(40)     # targets further off the flick direction than this are ignored
SIDE_WEIGHT = 2.5           # sideways distance counts this much more than distance ahead
MIN_JUMP = 12               # px: closer than this (centre to pointer) = where we already are
TARGETS_TTL = 1.5           # s: reuse a target list this fresh
WALK_NODES = 6000           # accessibility nodes visited per window, at most
WALK_TIME = 0.5             # s per window, at most
MIN_APP_TARGETS = 3         # fewer than this from AT-SPI -> try the screenshot detector
DEBUG = os.environ.get("KYTHING_DEBUG") == "1"

CLICK_ROLES = {
    R.PUSH_BUTTON, R.TOGGLE_BUTTON, R.CHECK_BOX, R.RADIO_BUTTON, R.LINK, R.MENU_ITEM,
    R.CHECK_MENU_ITEM, R.RADIO_MENU_ITEM, R.MENU, R.COMBO_BOX, R.ENTRY, R.PASSWORD_TEXT,
    R.PAGE_TAB, R.LIST_ITEM, R.SLIDER, R.SPIN_BUTTON, R.TREE_ITEM, R.TABLE_CELL, R.ICON,
    R.SWITCH if hasattr(R, "SWITCH") else R.TOGGLE_BUTTON,
    R.PUSH_BUTTON_MENU if hasattr(R, "PUSH_BUTTON_MENU") else R.PUSH_BUTTON,
}
# Focusable but not something you'd click on (or far too big to be "a target").
NOT_TARGETS = {
    R.FRAME, R.WINDOW, R.APPLICATION, R.DOCUMENT_WEB, R.DOCUMENT_FRAME, R.SCROLL_PANE,
    R.VIEWPORT, R.TERMINAL, R.FILLER, R.TABLE, R.LIST, R.TREE, R.TREE_TABLE, R.TOOL_BAR,
    R.MENU_BAR, R.PAGE_TAB_LIST, R.INTERNAL_FRAME, R.REDUNDANT_OBJECT, R.SCROLL_BAR,
    R.LIST_BOX if hasattr(R, "LIST_BOX") else R.LIST,
}


def log(*a):
    if DEBUG:
        print("magnet:", *a, file=sys.stderr, flush=True)


class Shell:
    """The extension's D-Bus side."""

    def __init__(self):
        self.proxy = Gio.DBusProxy.new_for_bus_sync(
            Gio.BusType.SESSION, Gio.DBusProxyFlags.DO_NOT_LOAD_PROPERTIES, None,
            "org.nick.KythingMagnet", "/org/nick/KythingMagnet", "org.nick.KythingMagnet", None)

    def call(self, method, args=None, timeout=1000):
        return self.proxy.call_sync(method, args, Gio.DBusCallFlags.NONE, timeout, None).unpack()

    def focus(self):
        return json.loads(self.call("FocusInfo")[0])

    def pointer(self):
        return self.call("Pointer")

    def warp(self, x, y):
        self.call("Warp", GLib.Variant("(dd)", (float(x), float(y))))

    def highlight(self, r):
        self.call("Highlight", GLib.Variant("(iiii)", tuple(int(v) for v in r)))

    def screenshot(self, r):
        return self.call("Screenshot", GLib.Variant("(iiii)", tuple(int(v) for v in r)), 3000)[0]


def is_target(acc, role, states):
    if not (states.contains(S.SENSITIVE) or states.contains(S.ENABLED)):
        return False
    if role in CLICK_ROLES:
        return True
    return states.contains(S.FOCUSABLE) and role not in NOT_TARGETS


DOCUMENTS = {R.DOCUMENT_WEB, R.DOCUMENT_FRAME}


def doc_factor(doc, coord):
    """Chromium reports a web page's contents in different units (device pixels)
    from its own toolbar etc. (its UI units). The page fills its parent container
    exactly, so the size ratio converts one into the other. 1.0 if they agree."""
    try:
        parent = doc.get_parent()
        d, p = doc.get_extents(coord), parent.get_extents(coord)
    except (GLib.Error, AttributeError):
        return 1.0
    if min(d.width, d.height, p.width, p.height) < 10:
        return 1.0
    fx, fy = p.width / d.width, p.height / d.height
    if abs(fx - fy) / max(fx, fy) > 0.03 or abs(fx - 1) < 0.03:
        return 1.0
    return (fx + fy) / 2


def walk(root, coord, budget_nodes=WALK_NODES, budget_time=WALK_TIME):
    """(x, y, w, h) of every showing, clickable node under root, in coord space
    (web page contents converted to the units of the window around them)."""
    out = []
    stack = [(root, 1.0)]
    end = time.monotonic() + budget_time
    seen = 0
    while stack and seen < budget_nodes and time.monotonic() < end:
        acc, k = stack.pop()
        seen += 1
        try:
            states = acc.get_state_set()
            if acc is not root and not states.contains(S.SHOWING):
                continue   # hidden: so is everything inside it
            role = acc.get_role()
            if role in DOCUMENTS and coord == Atspi.CoordType.WINDOW:
                k *= doc_factor(acc, coord)
            if acc is not root and is_target(acc, role, states):
                ext = acc.get_extents(coord)
                if ext.width > 1 and ext.height > 1:
                    out.append((ext.x * k, ext.y * k, ext.width * k, ext.height * k))
            n = acc.get_child_count()
        except GLib.Error:
            continue
        for i in range(min(n, 500) - 1, -1, -1):
            try:
                child = acc.get_child_at_index(i)
            except GLib.Error:
                continue
            if child is not None:
                stack.append((child, k))
    log(f"walked {seen} nodes, {len(out)} targets")
    return out


def find_frame(info):
    """The AT-SPI frame of the focused window (same pid; the active one, or same title)."""
    desktop = Atspi.get_desktop(0)
    candidates = []
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if app is None:
            continue
        try:
            if app.get_process_id() != info.get("pid"):
                continue
            for j in range(app.get_child_count()):
                fr = app.get_child_at_index(j)
                if fr is not None:
                    candidates.append(fr)
        except GLib.Error:
            continue
    title = info.get("title", "")
    for test in (lambda f: f.get_state_set().contains(S.ACTIVE),
                 lambda f: (f.get_name() or "") == title):
        for fr in candidates:
            try:
                if test(fr):
                    return fr
            except GLib.Error:
                continue
    return candidates[0] if len(candidates) == 1 else None


def window_mapping(frame, info):
    """(ox, oy, scale): screen = origin + WINDOW coordinate * scale.
    Toolkits disagree on what WINDOW coordinates are relative to: the visible
    frame (GTK4) or the whole surface including client-side shadows (Chromium),
    and Chromium counts in its own units (x1.42 here under fractional scaling).
    Compare the accessible frame's size with both rects: the one it matches in
    proportion is the origin, and the size ratio is the scale."""
    fx, fy, fw, fh = info["frame"]
    bx, by, bw, bh = info["buffer"]
    try:
        ext = frame.get_extents(Atspi.CoordType.WINDOW)
        w, h = ext.width, ext.height
    except GLib.Error:
        return fx, fy, 1.0
    if w < 10 or h < 10:
        return fx, fy, 1.0
    best = None
    for ox, oy, rw, rh in ((fx, fy, fw, fh), (bx, by, bw, bh)):
        sx, sy = rw / w, rh / h
        mismatch = abs(sx - sy) / max(sx, sy)
        if best is None or mismatch < best[0]:
            best = (mismatch, ox, oy, (sx + sy) / 2)
    _, ox, oy, scale = best
    if abs(scale - 1) < 0.02:
        scale = 1.0
    log(f"mapping: origin ({ox},{oy}) scale {scale:.3f} (accessible frame {w}x{h})")
    return ox, oy, scale


def inside(r, area):
    cx, cy = r[0] + r[2] / 2, r[1] + r[3] / 2
    return area[0] <= cx < area[0] + area[2] and area[1] <= cy < area[1] + area[3]


def app_targets(info):
    frame = find_frame(info)
    if frame is None:
        log("no accessible frame for", info.get("wmclass"))
        return []
    if info.get("x11"):
        rects = walk(frame, Atspi.CoordType.SCREEN)
    else:
        ox, oy, k = window_mapping(frame, info)
        rects = [(ox + x * k, oy + y * k, w * k, h * k)
                 for x, y, w, h in walk(frame, Atspi.CoordType.WINDOW)]
    area = info["frame"]
    big = area[2] * area[3] * 0.5
    return [r for r in rects if inside(r, area) and r[2] * r[3] < big]


def shell_targets():
    """GNOME Shell's own clickables (top bar etc.); its coordinates are real screen ones."""
    desktop = Atspi.get_desktop(0)
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        try:
            if app is not None and app.get_name() == "gnome-shell":
                # top bar items and the dock; not window surfaces or whole panels
                return [r for r in walk(app, Atspi.CoordType.SCREEN, 3000, 0.25)
                        if r[2] <= 400 and r[3] <= 300]
        except GLib.Error:
            continue
    return []


def choose(px, py, dx, dy, targets):
    """Best target from (px, py) in direction (dx, dy): close ahead, little sideways."""
    norm = math.hypot(dx, dy)
    if not norm:
        return None
    dx, dy = dx / norm, dy / norm
    cos_cone = math.cos(CONE)
    best, best_score = None, None
    for r in targets:
        x, y, w, h = r
        if x <= px < x + w and y <= py < y + h:
            continue   # the one we're on (or a container around it)
        cx, cy = x + w / 2, y + h / 2
        vx, vy = cx - px, cy - py
        dist = math.hypot(vx, vy)
        if dist < MIN_JUMP:
            continue
        ahead = vx * dx + vy * dy
        if ahead <= 0 or ahead / dist < cos_cone:
            continue
        side = abs(vx * dy - vy * dx)
        score = ahead + SIDE_WEIGHT * side
        if best_score is None or score < best_score:
            best, best_score = r, score
    return best


class Magnet:
    def __init__(self):
        self.shell = Shell()
        self.vision = None          # loaded on first need (vision.py)
        self.vision_failed = False
        self.targets = []
        self.targets_at = 0.0
        self.start = None           # pointer when the stick left the centre

    def refresh(self):
        t0 = time.monotonic()
        info = self.shell.focus()
        targets = []
        if "frame" in info:
            targets = app_targets(info)
            if len(targets) < MIN_APP_TARGETS:
                targets += self.vision_targets(info)
        targets += shell_targets()
        self.targets, self.targets_at = targets, time.monotonic()
        log(f"{len(targets)} targets in {time.monotonic() - t0:.3f}s ({info.get('wmclass')})")

    def vision_targets(self, info):
        if self.vision_failed:
            return []
        if self.vision is None:
            try:
                sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                import vision
                self.vision = vision.Detector()
            except Exception as err:   # model or onnxruntime missing: AT-SPI only
                print(f"magnet: screenshot detector unavailable ({err})", file=sys.stderr, flush=True)
                self.vision_failed = True
                return []
        x, y, w, h = info["frame"]
        mx, my, mw, mh = info.get("window_monitor", info["monitor"])
        x0, y0 = max(x, mx), max(y, my)       # only the part that's on its monitor
        x1, y1 = min(x + w, mx + mw), min(y + h, my + mh)
        if x1 - x0 < 32 or y1 - y0 < 32:
            return []
        path = self.shell.screenshot((x0, y0, x1 - x0, y1 - y0))
        found = self.vision.detect(path, (x1 - x0, y1 - y0))
        return [(bx + x0, by + y0, bw, bh) for bx, by, bw, bh in found]

    def handle(self, line):
        parts = line.split()
        if not parts:
            return
        if parts[0] == "start":
            self.start = self.shell.pointer()
            self.refresh()
        elif parts[0] == "flick" and len(parts) == 3:
            dx, dy = float(parts[1]), float(parts[2])
            px, py = self.start or self.shell.pointer()
            self.start = None
            if time.monotonic() - self.targets_at > TARGETS_TTL:
                self.refresh()
            r = choose(px, py, dx, dy, self.targets)
            log(f"flick ({dx:.2f},{dy:.2f}) from ({px:.0f},{py:.0f}) -> {r}")
            if r:
                self.shell.warp(r[0] + r[2] / 2, r[1] + r[3] / 2)
                self.shell.highlight(r)
                self.targets_at = 0.0   # the click that likely follows changes things


def main():
    magnet = None
    for line in sys.stdin:
        try:
            if magnet is None:
                magnet = Magnet()
            magnet.handle(line)
        except GLib.Error as err:
            # extension not loaded yet (needs a re-login after install), or an app hung
            print(f"magnet: {err.message}", file=sys.stderr, flush=True)
            magnet = None


if __name__ == "__main__":
    main()
