#!/usr/bin/env python3
"""Gamepad -> mouse (+ a few keys).

Left stick moves the pointer, right stick scrolls.
A = left click, B = right click, Y = Space, X = Backspace, LB = Tab,
+ (Start) = Super, LT = show/hide GNOME's on-screen keyboard,
RB = tap for Enter, hold for Right Ctrl (push-to-talk for Charmspeak).
L3 (click left stick) = Esc, right trigger = Left Ctrl (held while pulled).
D-pad = arrow keys (X and D-pad repeat when held).
Pauses itself while a Steam game is running; hold - (Select) and press +
(Start) to toggle it by hand.
Finds the first connected gamepad and reconnects if it's unplugged.
The controller is NOT grabbed, so games still see it normally.
"""
import os
import select
import subprocess
import sys
import time

import evdev
from evdev import ecodes as e

DEADZONE = 0.12      # fraction of full stick throw ignored around centre
MAX_SPEED = 1900.0   # pixels/second at full deflection
CURVE = 2.2          # >1 = finer control near centre
RATE = 125           # pointer updates per second
SCROLL_SPEED = 18.0  # wheel notches/second at full right-stick deflection
REPEAT_DELAY = 0.4   # D-pad/trigger hold before repeating (s)
REPEAT_EVERY = 0.06  # D-pad/trigger repeat interval (s)
TRIGGER_ON, TRIGGER_OFF = 0.4, 0.25  # trigger press/release thresholds (hysteresis)
TRIGGER_KEY = e.KEY_LEFTCTRL  # right trigger: held while pulled
TAP_TIME = 0.22     # RB released quicker than this (and alone) = Enter

# Button codes follow the xpad driver (Xbox-layout pads, incl. 8BitDo in XInput mode):
# BTN_SOUTH = A, BTN_EAST = B, BTN_NORTH = X, BTN_WEST = Y (the kernel's NORTH/WEST
# names are swapped relative to the printed labels on these pads).
BUTTONS = {e.BTN_SOUTH: e.BTN_LEFT, e.BTN_EAST: e.BTN_RIGHT}   # -> mouse device
KEYS = {e.BTN_WEST: e.KEY_SPACE, e.BTN_START: e.KEY_LEFTMETA, e.BTN_TL: e.KEY_TAB,
        e.BTN_THUMBL: e.KEY_ESC}  # -> keyboard device
REPEAT_BUTTONS = {e.BTN_NORTH: e.KEY_BACKSPACE}  # held = key repeat
TAP_HOLD = e.BTN_TR  # RB: tap = Enter, hold = Right Ctrl
# (hat axis, direction) -> key
DPAD = {
    (e.ABS_HAT0Y, -1): e.KEY_UP,
    (e.ABS_HAT0Y, 1): e.KEY_DOWN,
    (e.ABS_HAT0X, -1): e.KEY_LEFT,
    (e.ABS_HAT0X, 1): e.KEY_RIGHT,
}


def find_pad():
    for path in evdev.list_devices():
        try:
            d = evdev.InputDevice(path)
        except OSError:
            continue
        caps = d.capabilities()
        if e.BTN_SOUTH in caps.get(e.EV_KEY, []) and e.ABS_X in dict(caps.get(e.EV_ABS, [])):
            return d
        d.close()
    return None


def norm(v, info):
    mid = (info.max + info.min) / 2
    half = (info.max - info.min) / 2
    return max(-1.0, min(1.0, (v - mid) / half))


def shape(x, y):
    mag = (x * x + y * y) ** 0.5
    if mag < DEADZONE:
        return 0.0, 0.0
    scaled = ((min(mag, 1.0) - DEADZONE) / (1 - DEADZONE)) ** CURVE
    return x / mag * scaled, y / mag * scaled


def game_running():
    """True while Steam has a game launched (its 'reaper SteamLaunch' wrapper)."""
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                argv = f.read().split(b"\0")
        except OSError:
            continue
        if argv[0].endswith(b"reaper") and b"SteamLaunch" in argv[1:3]:
            return True
    return False


OSK_SCHEMA = ["org.gnome.desktop.a11y.applications", "screen-keyboard-enabled"]


def toggle_osk():
    """Show/hide GNOME's screen keyboard right away via the osk-follow-focus@nick.local
    shell extension. Without the extension, fall back to flipping the a11y setting
    (keyboard then pops up on the next text field)."""
    try:
        r = subprocess.run(["gdbus", "call", "--session", "--dest", "org.nick.OskToggle",
                            "--object-path", "/org/nick/OskToggle",
                            "--method", "org.nick.OskToggle.Toggle"],
                           capture_output=True, timeout=2)
        if r.returncode == 0:
            return
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        cur = subprocess.run(["gsettings", "get", *OSK_SCHEMA], capture_output=True,
                             text=True, timeout=2).stdout.strip()
        new = "false" if cur == "true" else "true"
        subprocess.run(["gsettings", "set", *OSK_SCHEMA, new], timeout=2)
        print("kything: screen keyboard", "on" if new == "true" else "off", flush=True)
    except (OSError, subprocess.SubprocessError):
        pass


def notify(msg):
    try:
        subprocess.Popen(["notify-send", "-a", "Kything", "-t", "2000", "Kything", msg],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


def release_all(ui, kb):
    """Make sure nothing we generated is left held down."""
    for b in BUTTONS.values():
        ui.write(e.EV_KEY, b, 0)
    ui.syn()
    for k in list(KEYS.values()) + [e.KEY_RIGHTCTRL, TRIGGER_KEY]:
        kb.write(e.EV_KEY, k, 0)
    kb.syn()


def tap(kb, key, value):
    kb.write(e.EV_KEY, key, value)
    kb.syn()


def run(pad, ui, kb):
    absinfo = {c: i for c, i in pad.capabilities()[e.EV_ABS]}
    stick = {c: norm(absinfo[c].value, absinfo[c])
             for c in (e.ABS_X, e.ABS_Y, e.ABS_RX, e.ABS_RY) if c in absinfo}
    acc_x = acc_y = 0.0
    acc_wv = acc_wh = 0.0   # hi-res wheel accumulators (120 = one notch)
    sent_wv = sent_wh = 0   # hi-res units since last full notch
    dpad_held = {}          # held repeating key -> next repeat time
    rz = absinfo.get(e.ABS_RZ)
    lz = absinfo.get(e.ABS_Z)
    lt_down = False
    rt_down = False
    th_down = None           # time RB went down (undecided tap/hold)
    th_ctrl = False          # RB is currently acting as Right Ctrl

    def promote():
        """RB is being held with something else -> it's Ctrl."""
        nonlocal th_down, th_ctrl
        if th_down is not None and not th_ctrl:
            tap(kb, e.KEY_RIGHTCTRL, 1)
            th_ctrl = True
    select_down = False     # - (Select) held: + (Start) then toggles instead of Super
    start_toggled = False
    manual_off = False
    in_game = game_running()
    next_game_check = time.monotonic() + 1.0
    was_active = True
    dt = 1.0 / RATE
    last = time.monotonic()
    print(f"kything: using {pad.name} ({pad.path})", flush=True)
    while True:
        r, _, _ = select.select([pad.fd], [], [], dt)
        if r:
            for ev in pad.read():
                if ev.type == e.EV_KEY and ev.code == e.BTN_SELECT:
                    select_down = ev.value != 0
                    continue
                if ev.type == e.EV_KEY and ev.code == e.BTN_START and ev.value in (0, 1):
                    if ev.value == 1 and select_down:
                        start_toggled = True
                        manual_off = not manual_off
                        notify("Off: controller left alone" if manual_off
                               else "On: controller drives the desktop")
                        continue
                    if ev.value == 0 and start_toggled:
                        start_toggled = False
                        continue
                    # otherwise + is Super (KEYS, below)
                if ev.type == e.EV_ABS and ev.code in stick:
                    stick[ev.code] = norm(ev.value, absinfo[ev.code])
                    continue
                if not (was_active and not manual_off):
                    continue
                if ev.type == e.EV_KEY and ev.code == TAP_HOLD and ev.value in (0, 1):
                    if ev.value == 1:
                        th_down, th_ctrl = time.monotonic(), False
                    elif th_down is not None:
                        if th_ctrl:
                            tap(kb, e.KEY_RIGHTCTRL, 0)
                        else:
                            tap(kb, e.KEY_ENTER, 1)
                            tap(kb, e.KEY_ENTER, 0)
                        th_down, th_ctrl = None, False
                    continue
                if ev.type == e.EV_ABS and ev.code == e.ABS_Z and lz:
                    t = (ev.value - lz.min) / (lz.max - lz.min)
                    if t >= TRIGGER_ON and not lt_down:
                        lt_down = True
                        toggle_osk()
                    elif t <= TRIGGER_OFF:
                        lt_down = False
                    continue
                if ev.type == e.EV_ABS and ev.code == e.ABS_RZ and rz:
                    t = (ev.value - rz.min) / (rz.max - rz.min)
                    if t >= TRIGGER_ON and not rt_down:
                        rt_down = True
                        tap(kb, TRIGGER_KEY, 1)
                    elif t <= TRIGGER_OFF and rt_down:
                        rt_down = False
                        tap(kb, TRIGGER_KEY, 0)
                    continue
                if (ev.type == e.EV_KEY and ev.value == 1) or (
                        ev.type == e.EV_ABS and ev.code in (e.ABS_HAT0X, e.ABS_HAT0Y) and ev.value):
                    promote()
                if ev.type == e.EV_ABS and ev.code in stick:
                    stick[ev.code] = norm(ev.value, absinfo[ev.code])
                elif ev.type == e.EV_ABS and ev.code in (e.ABS_HAT0X, e.ABS_HAT0Y):
                    for d in (-1, 1):
                        key = DPAD[(ev.code, d)]
                        if ev.value == d and key not in dpad_held:
                            tap(kb, key, 1)
                            tap(kb, key, 0)
                            dpad_held[key] = time.monotonic() + REPEAT_DELAY
                        elif ev.value != d:
                            dpad_held.pop(key, None)
                elif ev.type == e.EV_KEY and ev.code in BUTTONS and ev.value in (0, 1):
                    ui.write(e.EV_KEY, BUTTONS[ev.code], ev.value)
                    ui.syn()
                elif ev.type == e.EV_KEY and ev.code in KEYS and ev.value in (0, 1):
                    tap(kb, KEYS[ev.code], ev.value)
                elif ev.type == e.EV_KEY and ev.code in REPEAT_BUTTONS and ev.value in (0, 1):
                    key = REPEAT_BUTTONS[ev.code]
                    if ev.value == 1:
                        tap(kb, key, 1)
                        tap(kb, key, 0)
                        dpad_held[key] = time.monotonic() + REPEAT_DELAY
                    else:
                        dpad_held.pop(key, None)
        now = time.monotonic()
        if now >= next_game_check:
            next_game_check = now + 1.0
            g = game_running()
            if g != in_game:
                in_game = g
                print("kything:", "game started, pausing" if g else "game ended, resuming",
                      flush=True)
        active = not manual_off and not in_game
        if active != was_active:
            was_active = active
            if not active:
                release_all(ui, kb)
                dpad_held.clear()
                th_down, th_ctrl = None, False
                rt_down = False
            acc_x = acc_y = acc_wv = acc_wh = 0.0
            last = now
        if not active:
            continue
        if th_down is not None and now - th_down >= TAP_TIME:
            promote()
        for key, due in list(dpad_held.items()):
            if now >= due:
                tap(kb, key, 1)
                tap(kb, key, 0)
                dpad_held[key] = now + REPEAT_EVERY
        if now - last < dt:
            continue
        step = now - last
        last = now
        vx, vy = shape(stick[e.ABS_X], stick[e.ABS_Y])
        if vx or vy:
            acc_x += vx * MAX_SPEED * step
            acc_y += vy * MAX_SPEED * step
            mx, my = int(acc_x), int(acc_y)
            acc_x -= mx
            acc_y -= my
            if mx or my:
                ui.write(e.EV_REL, e.REL_X, mx)
                ui.write(e.EV_REL, e.REL_Y, my)
                ui.syn()
        else:
            acc_x = acc_y = 0.0

        # right stick -> smooth (hi-res) scrolling; stick up = scroll up
        hx, hy = shape(stick.get(e.ABS_RX, 0.0), stick.get(e.ABS_RY, 0.0))
        if hx or hy:
            promote()  # Ctrl+scroll = zoom
            acc_wv += -hy * SCROLL_SPEED * 120 * step
            acc_wh += hx * SCROLL_SPEED * 120 * step
            wv, wh = int(acc_wv), int(acc_wh)
            acc_wv -= wv
            acc_wh -= wh
            if wv or wh:
                if wv:
                    ui.write(e.EV_REL, e.REL_WHEEL_HI_RES, wv)
                    sent_wv += wv
                    notches = int(sent_wv / 120)
                    if notches:
                        ui.write(e.EV_REL, e.REL_WHEEL, notches)
                        sent_wv -= notches * 120
                if wh:
                    ui.write(e.EV_REL, e.REL_HWHEEL_HI_RES, wh)
                    sent_wh += wh
                    notches = int(sent_wh / 120)
                    if notches:
                        ui.write(e.EV_REL, e.REL_HWHEEL, notches)
                        sent_wh -= notches * 120
                ui.syn()
        else:
            acc_wv = acc_wh = 0.0


def main():
    ui = evdev.UInput(
        {e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE],
         e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL, e.REL_HWHEEL,
                    e.REL_WHEEL_HI_RES, e.REL_HWHEEL_HI_RES]},
        name="kything virtual mouse",
    )
    kb = evdev.UInput(
        {e.EV_KEY: sorted(set(
            list(KEYS.values()) + list(DPAD.values()) + [e.KEY_RIGHTCTRL, e.KEY_ENTER, TRIGGER_KEY]
            # Advertise (never sent) the basic keyboard block ESC..D so udev tags this
            # as a keyboard (seat-user access) and Charmspeak (voice typing) accepts it as a
            # hotkey source (it wants RIGHTCTRL + KEY_A).
            + list(range(e.KEY_ESC, e.KEY_D + 1))))},
        name="kything virtual keys",
    )
    waiting = False
    while True:
        pad = find_pad()
        if pad is None:
            if not waiting:
                print("kything: waiting for a controller...", flush=True)
                waiting = True
            time.sleep(2)
            continue
        waiting = False
        try:
            run(pad, ui, kb)
        except OSError:
            print("kything: controller disconnected", flush=True)
            release_all(ui, kb)  # don't leave a button stuck down
            time.sleep(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
