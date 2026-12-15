#!/usr/bin/env python3
"""Gamepad -> mouse (+ a few keys).

Left stick moves the pointer, right stick scrolls.
A = left click, B = right click, Y = Space, LB = Tab,
X = tap for Enter, hold for Right Ctrl (push-to-talk for Charmspeak),
+ (Start) = Super, - (Select) = Esc, L3 (click left stick) = show/hide
GNOME's on-screen keyboard, left trigger = Left Ctrl (held while pulled),
right trigger = Backspace, RB = open a terminal running Claude Code.
D-pad = arrow keys (right trigger and D-pad repeat when held).
Pauses itself while a Steam game is running; hold - (Select) and press +
(Start) to toggle it by hand (during a game this turns it back on until the game
ends, e.g. to switch windows).
Uses every connected gamepad at once (each reconnects if unplugged); a Magicsee
R1 ring remote gets its own layout (see R1_* below), and ring mice like the
D06 Pro get a faster pointer and a dictation wheel click (see RING_*).
The controller is NOT grabbed, so games still see it normally.
"""
import math
import os
import select
import shlex
import subprocess
import sys
import threading
import time

import evdev
from evdev import ecodes as e

DEADZONE = 0.12      # fraction of full stick throw ignored around centre
MAX_SPEED = 1900.0   # pixels/second at full deflection
CURVE = 2.2          # >1 = finer control near centre
RATE = 125           # pointer updates per second
# Magnetic pointer: flick the left stick (out and back quickly) to jump to the nearest
# clickable thing in that direction; push and hold still moves the pointer freely.
# Off by default: set to True to turn it on.
MAGNET = False
FLICK_TIME = 0.2     # stick back at centre within this long (s) = a flick
FLICK_MIN = 0.55     # ... and it went at least this far out (small nudges stay nudges)
SCROLL_SPEED = 18.0  # wheel notches/second at full right-stick deflection
REPEAT_DELAY = 0.4   # D-pad/trigger hold before repeating (s)
REPEAT_EVERY = 0.06  # D-pad/trigger repeat interval (s)
TRIGGER_ON, TRIGGER_OFF = 0.4, 0.25  # trigger press/release thresholds (hysteresis)
LT_KEY = e.KEY_LEFTCTRL     # left trigger: held while pulled
RT_KEY = e.KEY_BACKSPACE    # right trigger: tap, repeats while held
TAP_TIME = 0.22     # X released quicker than this (and alone) = Enter

# Button codes follow the xpad driver (Xbox-layout pads, incl. 8BitDo in XInput mode):
# BTN_SOUTH = A, BTN_EAST = B, BTN_NORTH = X, BTN_WEST = Y (the kernel's NORTH/WEST
# names are swapped relative to the printed labels on these pads).
# Pads in Switch mode (hid-nintendo, vendor 057e, e.g. the 8BitDo reporting as "Pro
# Controller") label by position instead (top = BTN_NORTH, left = BTN_WEST) and have
# digital ZL/ZR (BTN_TL2/BTN_TR2) instead of analog ABS_Z/ABS_RZ; run() translates
# them to the xpad codes above so the same physical buttons keep the same bindings.
NINTENDO_VENDOR = 0x057e
# 8BitDo Ultimate Bluetooth over its 2.4G dongle in D-Input mode (receiver beta 1.02,
# hold - and B): the right stick is Z/RZ and the triggers are BRAKE/GAS, so without this
# a centred right stick reads as a half-pulled trigger. The face buttons are numbered by
# label (bottom = BTN_EAST, right = BTN_SOUTH). Paddles: left BTN_Z, right BTN_C.
DINPUT_IDS = {(0x2dc8, 0x6007), (0x2dc8, 0x6012)}   # 6012: Ultimate 2, or the Ultimate's dongle with the motion patch
DINPUT_AXES = {e.ABS_Z: e.ABS_RX, e.ABS_RZ: e.ABS_RY, e.ABS_BRAKE: e.ABS_Z, e.ABS_GAS: e.ABS_RZ}
DINPUT_BUTTONS = {e.BTN_SOUTH: e.BTN_EAST, e.BTN_EAST: e.BTN_SOUTH,
                  e.BTN_NORTH: e.BTN_WEST, e.BTN_WEST: e.BTN_NORTH}
STEAM_VENDOR = 0x28de      # Valve: Steam Input's virtual gamepads
BUTTONS = {e.BTN_SOUTH: e.BTN_LEFT, e.BTN_EAST: e.BTN_RIGHT}   # -> mouse device
KEYS = {e.BTN_WEST: e.KEY_SPACE, e.BTN_START: e.KEY_LEFTMETA, e.BTN_TL: e.KEY_TAB}
REPEAT_BUTTONS = {}  # button -> key, held = key repeat
TAP_HOLD = e.BTN_NORTH  # X: tap = Enter, hold = Right Ctrl
SELECT_KEY = e.KEY_ESC  # - (Select): sent on release, unless used for the toggle combo
OSK_BUTTON = e.BTN_THUMBL  # L3: show/hide the screen keyboard
MACRO_BUTTON = e.BTN_TR    # RB: open a terminal running Claude Code
# claude_autotrust.py runs `claude` and answers its "trust this folder?" prompt (asked
# every time in the home folder) with Yes, so the window lands at the question box.
AUTOTRUST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tools", "claude_autotrust.py")
MACRO_CMD = ["gnome-terminal", "--window", "--", "bash", "-ic",
             f"python3 {shlex.quote(AUTOTRUST)}; exec bash"]
# (hat axis, direction) -> key
DPAD = {
    (e.ABS_HAT0Y, -1): e.KEY_UP,
    (e.ABS_HAT0Y, 1): e.KEY_DOWN,
    (e.ABS_HAT0X, -1): e.KEY_LEFT,
    (e.ABS_HAT0X, 1): e.KEY_RIGHT,
}


# --- Magicsee R1 (ring remote) -------------------------------------------------
# It has modes (hold the side button + a letter). Both of these work; Kything
# tells them apart from what the remote sends and grabs its mouse/media nodes so
# its own pointer jumps and volume keys don't reach the desktop.
#   Mouse mode (side + D): stick = 28 px jumps ~10/s on its "Mouse" node (8-way),
#     A = BTN_SOUTH, B = BTN_EAST (real holds), C/D = volume up/down and
#     trigger/bumper = left/right click (press+release arrive together: no holds).
#   Gamepad mode (side + B): stick = 2-bit ABS_X/Y (0..2, 8-way),
#     A = BTN_Y + BTN_TR2, B = BTN_A, C = BTN_X + BTN_TL2, D = BTN_B,
#     trigger = BTN_TL, bumper = BTN_TR (all real holds).
# The side button is only the mode key and sends nothing.
R1_GAMEPAD_MAP = {e.BTN_TR2: "A", e.BTN_SOUTH: "B", e.BTN_TL2: "C", e.BTN_EAST: "D",
                  e.BTN_TL: "trigger", e.BTN_TR: "bumper"}
R1_GAMEPAD_ONLY = {e.BTN_TR2, e.BTN_TL2, e.BTN_TL, e.BTN_TR, e.BTN_NORTH, e.BTN_WEST}
R1_MOUSEMODE_PAD = {e.BTN_SOUTH: "A", e.BTN_EAST: "B"}
R1_MOUSEMODE_OTHER = {e.BTN_LEFT: "trigger", e.BTN_RIGHT: "bumper",
                      e.KEY_VOLUMEUP: "C", e.KEY_VOLUMEDOWN: "D"}
# what each R1 control does
R1_BUTTONS = {"bumper": e.BTN_LEFT, "trigger": e.BTN_RIGHT}   # -> mouse device
R1_KEYS = {"A": e.KEY_SPACE}
R1_TAP_HOLD = "B"    # tap = Enter, hold = Right Ctrl (Charmspeak push-to-talk), like X on the pad
R1_REPEAT = {"D": e.KEY_BACKSPACE}   # (repeats only in gamepad mode: mouse mode has no holds)
R1_OSK = "C"                         # show/hide the on-screen keyboard
R1_MIN_SPEED = 650.0   # pixels/second when the stick is first pushed (it's on/off, no tilt)
R1_MAX_SPEED = 2300.0  # ...reached after holding for R1_RAMP_TIME
R1_RAMP_TIME = 0.3     # seconds
R1_RAMP_CURVE = 1.0    # 1 = even speed-up; >1 = stays slow longer
R1_STEER = 0.12        # seconds to swing to a new direction: turns curve instead of snapping
R1_STEP_HOLD = 0.15    # mouse mode: a direction counts as held this long after its last jump
                       # (jumps come every ~0.1 s). Only a fallback: letting go of the stick
                       # sends an all-zero report (raw HID only; evdev drops it) that stops
                       # the pointer at once.

# --- Ring mice (e.g. the "D06 Pro" ring touchpad) ---------------------------------
# Kything takes over these mice: motion is scaled by RING_SPEED, the wheel click
# (BTN_MIDDLE) becomes tap = Enter / longer press = start Charmspeak dictation
# (Right Ctrl, latched: press again to stop),
# everything else passes through. They're never paused (they're just mice).
RING_MICE = ("D06 Pro Mouse",)
RING_SPEED = 2.7       # touchpad/pointer sensitivity multiplier for fast swipes
# Precision: slow finger movement gets a lower multiplier so you can land on small
# targets (at 2.7x every touchpad count is ~3 px, so slow approaches overshoot).
# Below RING_SLOW_BELOW counts/s the multiplier is RING_SLOW_GAIN; above
# RING_FAST_ABOVE it's RING_SPEED; smooth blend in between.
RING_SLOW_GAIN = 1.4
RING_SLOW_BELOW = 250.0
RING_FAST_ABOVE = 1500.0
RING_TAP_TIME = 0.35   # wheel click released quicker than this = Enter; longer = start dictating
RING_DOUBLE_TIME = 0.3 # two quick wheel clicks this close = open a Claude terminal (the
                       # single-click Enter waits this long to make sure it's not a double)
# The D06 drops into pairing mode (and disconnects) when the wheel is held 3 s, so
# dictation latches instead of needing a hold: Right Ctrl stays down after release
# until the next wheel press (or any click, or RING_LATCH_MAX seconds).
RING_LATCH_MAX = 120.0
DEBUG_RING = os.environ.get("KYTHING_DEBUG") == "1"   # log ring button events

def find_pads(skip=()):
    """Every connected gamepad (anything with an A button and a stick) not in skip."""
    pads = []
    for path in evdev.list_devices():
        if path in skip:
            continue
        try:
            d = evdev.InputDevice(path)
        except OSError:
            continue
        caps = d.capabilities()
        # Steam Input's own virtual pads ("Microsoft X-Box 360 pad N", Valve vendor id,
        # no phys) just mirror a real pad we already read: driving the desktop from both
        # doubled every stick movement and made - + toggle twice (= not at all)
        steam_virtual = d.info.vendor == STEAM_VENDOR and not d.phys
        if (not steam_virtual and e.BTN_SOUTH in caps.get(e.EV_KEY, [])
                and e.ABS_X in dict(caps.get(e.EV_ABS, []))):
            pads.append(d)
        else:
            d.close()
    return pads


def find_ring_mice(skip=()):
    mice = []
    for path in evdev.list_devices():
        if path in skip:
            continue
        try:
            d = evdev.InputDevice(path)
        except OSError:
            continue
        if d.name in RING_MICE:
            mice.append(d)
        else:
            d.close()
    return mice


def is_r1(pad):
    """Magicsee R1 ring remote, in its gamepad mode (hold side button + B)."""
    return pad.name.startswith("Magicsee R1")


class SHARED:
    manual_off = False   # toggled by - + on a full pad; applies to every controller
    game_on = False      # - + during a Steam game: drive the desktop anyway (until it ends)


def kything_active(in_game):
    return SHARED.game_on if in_game else not SHARED.manual_off


class MagnetHelper:
    """magnet.py, run with the system python (it needs PyGObject for AT-SPI). One per
    Kything process, shared by every pad; restarted if it dies."""
    SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "magnet.py")

    def __init__(self):
        self.proc = None
        self.lock = threading.Lock()

    @staticmethod
    def python():
        # .venv-magnet (system site packages + onnxruntime) also runs the screenshot
        # detector; without it, plain system python3 does the accessibility part alone
        venv = os.path.join(os.path.dirname(MagnetHelper.SCRIPT), ".venv-magnet", "bin", "python")
        return venv if os.path.exists(venv) else "/usr/bin/python3"

    def send(self, line):
        with self.lock:
            try:
                if self.proc is None or self.proc.poll() is not None:
                    self.proc = subprocess.Popen([self.python(), self.SCRIPT],
                                                 stdin=subprocess.PIPE, text=True, bufsize=1)
                self.proc.stdin.write(line + "\n")
            except OSError as err:
                print(f"kything: magnet helper: {err}", flush=True)
                self.proc = None


MAGNET_HELPER = MagnetHelper()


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


def run_macro():
    """Open a new terminal window with `claude` already running (same as typing
    it and pressing Enter, but can't misfire into another window if the new
    terminal doesn't get focus). Leaves a shell open when Claude exits."""
    try:
        subprocess.Popen(MACRO_CMD, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True, cwd=os.path.expanduser("~"))
    except OSError as err:
        print("kything: macro failed:", err, flush=True)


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
    for k in list(KEYS.values()) + list(R1_KEYS.values()) + list(R1_REPEAT.values()) + [e.KEY_RIGHTCTRL, LT_KEY, RT_KEY, SELECT_KEY]:
        kb.write(e.EV_KEY, k, 0)
    kb.syn()


def tap(kb, key, value):
    kb.write(e.EV_KEY, key, value)
    kb.syn()


def run(pad, ui, kb):
    dinput = (pad.info.vendor, pad.info.product) in DINPUT_IDS
    axis_map = DINPUT_AXES if dinput else {}
    absinfo = {axis_map.get(c, c): i for c, i in pad.capabilities()[e.EV_ABS]}
    # digital sticks (range 0..2) report 0 = full up-left until first moved: start centred
    stick = {c: norm(absinfo[c].value, absinfo[c]) if absinfo[c].max - absinfo[c].min > 2 else 0.0
             for c in (e.ABS_X, e.ABS_Y, e.ABS_RX, e.ABS_RY) if c in absinfo}
    acc_x = acc_y = 0.0
    acc_wv = acc_wh = 0.0   # hi-res wheel accumulators (120 = one notch)
    sent_wv = sent_wh = 0   # hi-res units since last full notch
    dpad_held = {}          # held repeating key -> next repeat time
    rz = absinfo.get(e.ABS_RZ)
    lz = absinfo.get(e.ABS_Z)
    keycaps = set(pad.capabilities().get(e.EV_KEY, []))
    swap_xy = pad.info.vendor == NINTENDO_VENDOR
    xy_swap = {e.BTN_NORTH: e.BTN_WEST, e.BTN_WEST: e.BTN_NORTH} if swap_xy else {}
    if dinput:
        xy_swap = DINPUT_BUTTONS
    digital_triggers = {}   # digital ZL/ZR -> fake 0..1 trigger axis
    if lz is None and e.BTN_TL2 in keycaps:
        lz = evdev.AbsInfo(0, 0, 1, 0, 0, 0)
        digital_triggers[e.BTN_TL2] = e.ABS_Z
    if rz is None and e.BTN_TR2 in keycaps:
        rz = evdev.AbsInfo(0, 0, 1, 0, 0, 0)
        digital_triggers[e.BTN_TR2] = e.ABS_RZ
    lt_down = False
    rt_down = False
    th_down = None           # time X went down (undecided tap/hold)
    th_ctrl = False          # X is currently acting as Right Ctrl

    def promote():
        """X is being held with something else -> it's Ctrl."""
        nonlocal th_down, th_ctrl
        if th_down is not None and not th_ctrl:
            tap(kb, e.KEY_RIGHTCTRL, 1)
            th_ctrl = True
    select_down = False     # - (Select) held: + (Start) then toggles instead of Super
    select_used = False     # Start was pressed during this Select hold -> no Esc
    start_toggled = False
    in_game = game_running()
    next_game_check = time.monotonic() + 1.0
    was_active = True
    dt = 1.0 / RATE
    last = time.monotonic()
    flick_t0 = None          # when the left stick left the centre
    flick_peak = (0.0, 0.0)  # furthest it got since then
    print(f"kything: using {pad.name} ({pad.path})", flush=True)
    while True:
        r, _, _ = select.select([pad.fd], [], [], dt)
        if r:
            for ev in pad.read():
                if ev.type == e.EV_KEY:
                    if ev.code in digital_triggers:
                        if ev.value == 2:
                            continue
                        ev.type, ev.code = e.EV_ABS, digital_triggers[ev.code]
                    elif ev.code in xy_swap:
                        ev.code = xy_swap[ev.code]
                elif ev.type == e.EV_ABS:
                    ev.code = axis_map.get(ev.code, ev.code)
                if ev.type == e.EV_KEY and ev.code == e.BTN_SELECT:
                    if ev.value == 1:
                        select_down, select_used = True, False
                    elif ev.value == 0:
                        select_down = False
                        if not select_used and was_active and kything_active(in_game):
                            promote()
                            tap(kb, SELECT_KEY, 1)
                            tap(kb, SELECT_KEY, 0)
                    continue
                if ev.type == e.EV_KEY and ev.code == e.BTN_START and ev.value in (0, 1):
                    if ev.value == 1 and select_down:
                        start_toggled = select_used = True
                        if in_game:
                            SHARED.game_on = not SHARED.game_on
                            print("kything: - + during game ->",
                                  "desktop" if SHARED.game_on else "game", flush=True)
                            notify("On during game: controller drives the desktop too"
                                   if SHARED.game_on else "Off: the game has the controller")
                        else:
                            SHARED.manual_off = not SHARED.manual_off
                            notify("Off: controller left alone" if SHARED.manual_off
                                   else "On: controller drives the desktop")
                        continue
                    if ev.value == 0 and start_toggled:
                        start_toggled = False
                        continue
                    # otherwise + is Super (KEYS, below)
                if ev.type == e.EV_ABS and ev.code in stick:
                    stick[ev.code] = norm(ev.value, absinfo[ev.code])
                    continue
                if not (was_active and kything_active(in_game)):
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
                        tap(kb, LT_KEY, 1)
                    elif t <= TRIGGER_OFF and lt_down:
                        lt_down = False
                        tap(kb, LT_KEY, 0)
                    continue
                if ev.type == e.EV_ABS and ev.code == e.ABS_RZ and rz:
                    t = (ev.value - rz.min) / (rz.max - rz.min)
                    if t >= TRIGGER_ON and not rt_down:
                        rt_down = True
                        promote()
                        tap(kb, RT_KEY, 1)
                        tap(kb, RT_KEY, 0)
                        dpad_held[RT_KEY] = time.monotonic() + REPEAT_DELAY
                    elif t <= TRIGGER_OFF and rt_down:
                        rt_down = False
                        dpad_held.pop(RT_KEY, None)
                    continue
                if ev.type == e.EV_KEY and ev.code == OSK_BUTTON:
                    if ev.value == 1:
                        toggle_osk()
                    continue
                if ev.type == e.EV_KEY and ev.code == MACRO_BUTTON:
                    if ev.value == 1:
                        run_macro()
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
                SHARED.game_on = False   # each game starts paused
                print("kything:", "game started, pausing" if g else "game ended, resuming",
                      flush=True)
        active = kything_active(in_game)
        if active != was_active:
            was_active = active
            if not active:
                release_all(ui, kb)
                dpad_held.clear()
                th_down, th_ctrl = None, False
                rt_down = lt_down = False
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
        if MAGNET:
            sx, sy = stick[e.ABS_X], stick[e.ABS_Y]
            mag = math.hypot(sx, sy)
            if mag > DEADZONE:
                if flick_t0 is None:
                    flick_t0, flick_peak = now, (sx, sy)
                    MAGNET_HELPER.send("start")
                elif mag > math.hypot(*flick_peak):
                    flick_peak = (sx, sy)
            elif flick_t0 is not None:
                if now - flick_t0 <= FLICK_TIME and math.hypot(*flick_peak) >= FLICK_MIN:
                    MAGNET_HELPER.send(f"flick {flick_peak[0]:.3f} {flick_peak[1]:.3f}")
                flick_t0 = None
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


def r1_siblings(pad):
    """The R1's other input nodes (Mouse, Consumer Control, Keyboard): same BT address."""
    found = []
    for path in evdev.list_devices():
        if path == pad.path:
            continue
        try:
            d = evdev.InputDevice(path)
        except OSError:
            continue
        if pad.uniq and d.uniq == pad.uniq and d.name.startswith("Magicsee R1"):
            found.append(d)
        else:
            d.close()
    return found


def r1_hidraw(pad):
    """Open the R1's raw HID node (for its release report), or None."""
    for node in os.listdir("/sys/class/hidraw"):
        try:
            with open(f"/sys/class/hidraw/{node}/device/uevent") as f:
                info = f.read()
        except OSError:
            continue
        if pad.uniq and f"HID_UNIQ={pad.uniq}\n" in info:
            try:
                return os.open(f"/dev/{node}", os.O_RDONLY | os.O_NONBLOCK)
            except OSError as err:
                print(f"kything: can't read R1 raw HID ({err}); install the udev rule",
                      flush=True)
    return None


def run_r1(pad, ui, kb):
    """Magicsee R1 in mouse or gamepad mode (see the R1_* notes at the top): the
    8-way stick drives a smooth pointer that speeds up the longer it's held."""
    devs = {pad.fd: pad}
    sib_paths = set()
    next_sib_scan = 0.0
    mode = "mouse"          # guess until the remote gives itself away
    pad_sx = pad_sy = 0     # gamepad-mode stick, -1/0/1 (starts centred)
    steps = {}              # mouse mode: (axis, sign) -> time of the last jump
    held_since = None       # when the stick left centre
    vx = vy = 0.0           # current pointer velocity (px/s), eased toward the stick
    acc_x = acc_y = 0.0
    repeat = {}             # key -> next repeat time
    th_down = None          # time B went down (undecided tap/hold)
    th_ctrl = False         # B is currently acting as Right Ctrl
    in_game = game_running()
    next_game_check = time.monotonic() + 1.0
    was_active = True
    dt = 1.0 / RATE
    last = time.monotonic()
    hid = r1_hidraw(pad)    # raw reports: motion + the release report evdev hides
    print(f"kything: using {pad.name} ({pad.path}, {pad.uniq}) as R1"
          + ("" if hid is not None else " (no raw HID: stops by timeout)"), flush=True)

    def promote():
        """B held long enough, or used with another input -> it's Ctrl."""
        nonlocal th_ctrl
        if th_down is not None and not th_ctrl:
            tap(kb, e.KEY_RIGHTCTRL, 1)
            th_ctrl = True

    def press(name, value):
        nonlocal th_down, th_ctrl
        if name == R1_TAP_HOLD:
            if value:
                th_down, th_ctrl = time.monotonic(), False
            elif th_down is not None:
                if th_ctrl:
                    tap(kb, e.KEY_RIGHTCTRL, 0)
                else:
                    tap(kb, e.KEY_ENTER, 1)
                    tap(kb, e.KEY_ENTER, 0)
                th_down, th_ctrl = None, False
            return
        if value:
            promote()
        if name == R1_OSK:
            if value:
                toggle_osk()
        elif name in R1_BUTTONS:
            ui.write(e.EV_KEY, R1_BUTTONS[name], value)
            ui.syn()
        elif name in R1_KEYS:
            tap(kb, R1_KEYS[name], value)
        elif name in R1_REPEAT:
            key = R1_REPEAT[name]
            if value:
                tap(kb, key, 1)
                tap(kb, key, 0)
                repeat[key] = time.monotonic() + REPEAT_DELAY
            else:
                repeat.pop(key, None)

    try:
        while True:
            now = time.monotonic()
            if now >= next_sib_scan:   # the other nodes can appear a moment after the pad
                next_sib_scan = now + 2.0
                for d in r1_siblings(pad):
                    if d.path in sib_paths:
                        d.close()
                        continue
                    sib_paths.add(d.path)
                    if d.name.endswith(("Mouse", "Consumer Control")):
                        try:
                            d.grab()   # keep its jumps/volume keys off the desktop
                        except OSError as err:
                            print(f"kything: couldn't grab {d.name}: {err}", flush=True)
                    devs[d.fd] = d
            r, _, _ = select.select(list(devs) + ([hid] if hid is not None else []), [], [], dt)
            active = was_active
            for fd in r:
                if fd == hid:
                    try:
                        rep = os.read(hid, 64)
                    except BlockingIOError:
                        continue
                    except OSError:
                        os.close(hid)
                        hid = None
                        continue
                    if len(rep) >= 4 and rep[0] == 1:   # mouse report: buttons, x, y
                        mode = "mouse"
                        t = time.monotonic()
                        x = rep[2] - 256 if rep[2] > 127 else rep[2]
                        y = rep[3] - 256 if rep[3] > 127 else rep[3]
                        if not (rep[1] or x or y):
                            steps.clear()       # stick let go: stop now
                        for code, v in ((e.REL_X, x), (e.REL_Y, y)):
                            if v:
                                sign = 1 if v > 0 else -1
                                steps[(code, sign)] = t
                                steps.pop((code, -sign), None)
                    continue
                d = devs[fd]
                try:
                    events = list(d.read())
                except OSError:
                    if d is pad:
                        raise
                    del devs[fd]           # a sibling went away; rescan later
                    sib_paths.discard(d.path)
                    continue
                for ev in events:
                    if d is pad:
                        if ev.type == e.EV_ABS and ev.code in (e.ABS_X, e.ABS_Y):
                            mode = "gamepad"
                            if ev.code == e.ABS_X:
                                pad_sx = ev.value - 1   # 0/1/2 -> -1/0/1
                            else:
                                pad_sy = ev.value - 1
                            continue
                        if ev.type != e.EV_KEY or ev.value not in (0, 1):
                            continue
                        if ev.code in R1_GAMEPAD_ONLY:
                            mode = "gamepad"
                        name = (R1_GAMEPAD_MAP if mode == "gamepad"
                                else R1_MOUSEMODE_PAD).get(ev.code)
                    else:
                        if ev.type == e.EV_REL and ev.code in (e.REL_X, e.REL_Y) and ev.value:
                            mode = "mouse"
                            if hid is not None:
                                continue        # raw HID already has it
                            steps[(ev.code, 1 if ev.value > 0 else -1)] = time.monotonic()
                            steps.pop((ev.code, -1 if ev.value > 0 else 1), None)
                            continue
                        if ev.type != e.EV_KEY or ev.value not in (0, 1):
                            continue
                        name = R1_MOUSEMODE_OTHER.get(ev.code)
                        if name:
                            mode = "mouse"
                    if name and active:
                        press(name, ev.value)
            now = time.monotonic()
            if now >= next_game_check:
                next_game_check = now + 1.0
                g = game_running()
                if g != in_game:
                    in_game = g
                    SHARED.game_on = False
            active = kything_active(in_game)
            if active != was_active:
                was_active = active
                if not active:
                    release_all(ui, kb)
                    repeat.clear()
                    th_down, th_ctrl = None, False
                acc_x = acc_y = vx = vy = 0.0
            if not active:
                last = now
                continue
            if th_down is not None and now - th_down >= TAP_TIME:
                promote()
            for key, due in list(repeat.items()):
                if now >= due:
                    tap(kb, key, 1)
                    tap(kb, key, 0)
                    repeat[key] = now + REPEAT_EVERY
            if now - last < dt:
                continue
            step, last = now - last, now
            if mode == "gamepad":
                sx, sy = pad_sx, pad_sy
            else:
                def axis(code):
                    for sign in (1, -1):
                        t = steps.get((code, sign))
                        if t is not None and now - t < R1_STEP_HOLD:
                            return sign
                    return 0
                sx, sy = axis(e.REL_X), axis(e.REL_Y)
            if sx or sy:
                if held_since is None:
                    held_since = now
                ramp = min(1.0, (now - held_since) / R1_RAMP_TIME) ** R1_RAMP_CURVE
                speed = R1_MIN_SPEED + (R1_MAX_SPEED - R1_MIN_SPEED) * ramp
                n = (2 ** 0.5 if sx and sy else 1.0)
                tx, ty = sx / n * speed, sy / n * speed   # target velocity
                if not (vx or vy):
                    vx, vy = tx * 0.5, ty * 0.5           # start moving at once
                a = min(1.0, step / R1_STEER)             # ease toward the target
                vx += (tx - vx) * a
                vy += (ty - vy) * a
                acc_x += vx * step
                acc_y += vy * step
                mx, my = int(acc_x), int(acc_y)
                acc_x -= mx
                acc_y -= my
                if mx or my:
                    ui.write(e.EV_REL, e.REL_X, mx)
                    ui.write(e.EV_REL, e.REL_Y, my)
                    ui.syn()
            else:
                held_since = None
                acc_x = acc_y = vx = vy = 0.0   # stop dead when let go
    finally:
        if hid is not None:
            os.close(hid)
        for d in devs.values():
            if d is not pad:
                try:
                    d.close()   # also releases the grab
                except OSError:
                    pass


def run_ring_mouse(dev, ui, kb):
    """Pass a ring mouse through, faster; wheel click: tap = Enter, double tap =
    Claude terminal, longer press = dictate (Right Ctrl latched on until the next
    wheel press or click)."""
    dev.grab()   # its own events would otherwise reach the desktop too
    print(f"kything: using {dev.name} ({dev.path}) as ring mouse", flush=True)
    acc_x = acc_y = 0.0
    fx = fy = 0         # this frame's raw motion
    speed = 0.0         # smoothed finger speed, counts/s
    last_frame = time.monotonic()
    down_at = None      # wheel click went down at (None = up)
    latched = None      # Right Ctrl latched on since (None = not dictating)
    stopping = False    # this wheel press is the one that stopped dictation
    pending = None      # a quick wheel tap's Enter waits here (release time) for a 2nd tap
    second = False      # this wheel press came soon enough to make a double tap

    def flush():
        """Send a waiting single-tap Enter now."""
        nonlocal pending
        if pending is not None:
            pending = None
            tap(kb, e.KEY_ENTER, 1)
            tap(kb, e.KEY_ENTER, 0)

    def start():
        nonlocal latched
        if latched is None:
            flush()   # a 2nd press held down = Enter, then dictate
            tap(kb, e.KEY_RIGHTCTRL, 1)
            latched = time.monotonic()

    def stop():
        nonlocal latched
        if latched is not None:
            tap(kb, e.KEY_RIGHTCTRL, 0)
            latched = None

    try:
        while True:
            now = time.monotonic()
            due = []
            if down_at is not None and latched is None and not stopping:
                due.append(down_at + RING_TAP_TIME)
            if latched is not None:
                due.append(latched + RING_LATCH_MAX)
            if pending is not None and not second:
                due.append(pending + RING_DOUBLE_TIME)
            r, _, _ = select.select([dev.fd], [], [], max(0.0, min(due) - now) if due else None)
            now = time.monotonic()
            if down_at is not None and not stopping and now - down_at >= RING_TAP_TIME:
                start()      # held long enough: dictating (before the 3 s pairing hold)
            if latched is not None and now - latched >= RING_LATCH_MAX:
                stop()
            if pending is not None and not second and now - pending >= RING_DOUBLE_TIME:
                flush()      # no second tap came: it was a plain Enter
            if not r:
                continue
            for ev in dev.read():
                if ev.type == e.EV_SYN:
                    if fx or fy:
                        t = time.monotonic()
                        dt = min(max(t - last_frame, 0.005), 0.05)
                        last_frame = t
                        inst = math.hypot(fx, fy) / dt
                        # new swipe after a pause starts from its own speed
                        speed = inst if dt >= 0.05 else 0.7 * speed + 0.3 * inst
                        k = min(max((speed - RING_SLOW_BELOW)
                                    / (RING_FAST_ABOVE - RING_SLOW_BELOW), 0.0), 1.0)
                        k = k * k * (3 - 2 * k)   # smoothstep
                        gain = RING_SLOW_GAIN + (RING_SPEED - RING_SLOW_GAIN) * k
                        acc_x += fx * gain
                        acc_y += fy * gain
                        vx, vy = int(acc_x), int(acc_y)
                        acc_x -= vx
                        acc_y -= vy
                        if vx:
                            ui.write(e.EV_REL, e.REL_X, vx)
                        if vy:
                            ui.write(e.EV_REL, e.REL_Y, vy)
                        if DEBUG_RING:
                            print(f"kything-debug: move {fx:+d},{fy:+d} dt={dt*1000:.0f}ms "
                                  f"speed={speed:.0f} gain={gain:.2f}", flush=True)
                        fx = fy = 0
                    ui.syn()
                elif ev.type == e.EV_REL and ev.code == e.REL_X:
                    fx += ev.value
                elif ev.type == e.EV_REL and ev.code == e.REL_Y:
                    fy += ev.value
                elif ev.type == e.EV_REL:
                    ui.write(e.EV_REL, ev.code, ev.value)   # wheel, as is
                elif ev.type == e.EV_KEY and ev.value in (0, 1):
                    if DEBUG_RING:
                        print(f"kything-debug: {dev.name} key {ev.code} = {ev.value} "
                              f"(dictating={latched is not None})", flush=True)
                    if ev.code == e.BTN_MIDDLE:
                        if ev.value:
                            down_at = time.monotonic()
                            stopping = latched is not None
                            stop()
                            second = (pending is not None and not stopping
                                      and down_at - pending < RING_DOUBLE_TIME)
                        elif down_at is not None:
                            if not stopping and latched is None:   # quick tap
                                if second:
                                    pending = None
                                    print("kything: ring double click -> Claude terminal", flush=True)
                                    run_macro()
                                else:
                                    flush()
                                    pending = time.monotonic()
                            down_at, stopping, second = None, False, False
                    else:
                        if ev.value:
                            stop()   # don't turn the click into Ctrl+click
                            flush()  # keep Enter before the click
                        ui.write(e.EV_KEY, ev.code, ev.value)
    finally:
        stop()
        flush()


def pad_hidraw(pad):
    """Path of the raw HID node of the same HID device as pad, or None."""
    event = os.path.basename(pad.path)
    try:
        nodes = os.listdir(f"/sys/class/input/{event}/device/device/hidraw")
    except OSError:
        return None
    return f"/dev/{nodes[0]}" if nodes else None


# hid-nintendo only reads full-mode input reports (id 0x30). It asks the pad to switch
# when it connects, but that request sometimes times out ("timeout waiting for input
# report" in the kernel log): the pad then stays in simple HID mode (id 0x3f reports),
# the driver drops all of it, and the evdev node stays silent although it's "connected".
# Output report 0x01: counter, neutral rumble, subcommand 0x03 (set input mode) = 0x30.
SWITCH_FULL_MODE = bytes([0x01, 0x00, 0x00, 0x01, 0x40, 0x40, 0x00, 0x01, 0x40, 0x40,
                          0x03, 0x30])
SWITCH_CHECK_EVERY = 3.0   # seconds between checks (first one after the driver's setup)


def switch_mode_watchdog(pad):
    """Thread: keep a Switch-mode pad in full report mode for as long as it's connected."""
    path = pad_hidraw(pad)
    if path is None:
        return
    try:
        fd = os.open(path, os.O_RDWR | os.O_NONBLOCK)
    except OSError as err:
        print(f"kything: can't open {path} to check the pad's report mode ({err})",
              flush=True)
        return
    try:
        while True:
            time.sleep(SWITCH_CHECK_EVERY)
            while select.select([fd], [], [], 0)[0]:   # drop what queued while asleep
                os.read(fd, 64)
            seen = set()
            end = time.monotonic() + 0.25
            while time.monotonic() < end:
                if select.select([fd], [], [], 0.05)[0]:
                    seen.add(os.read(fd, 64)[:1])
            if b"\x3f" in seen and b"\x30" not in seen:
                print(f"kything: {pad.name} stuck in simple HID mode, switching it to "
                      "full mode", flush=True)
                os.write(fd, SWITCH_FULL_MODE)
    except OSError:
        pass   # pad gone
    finally:
        os.close(fd)


def serve(pad, ui, kb):
    try:
        if pad.name in RING_MICE:
            run_ring_mouse(pad, ui, kb)
        elif is_r1(pad):
            run_r1(pad, ui, kb)
        else:
            if pad.info.vendor == NINTENDO_VENDOR:
                threading.Thread(target=switch_mode_watchdog, args=(pad,),
                                 daemon=True).start()
            run(pad, ui, kb)
    except OSError:
        print(f"kything: {pad.name} disconnected", flush=True)
        release_all(ui, kb)  # don't leave a button stuck down
    finally:
        try:
            pad.close()
        except OSError:
            pass


def main():
    ui = evdev.UInput(
        {e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE, e.BTN_SIDE, e.BTN_EXTRA],
         e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL, e.REL_HWHEEL,
                    e.REL_WHEEL_HI_RES, e.REL_HWHEEL_HI_RES]},
        name="kything virtual mouse",
    )
    kb = evdev.UInput(
        {e.EV_KEY: sorted(set(
            list(KEYS.values()) + list(DPAD.values()) + list(R1_KEYS.values())
            + list(R1_REPEAT.values())
            + [e.KEY_RIGHTCTRL, e.KEY_ENTER, LT_KEY, RT_KEY, SELECT_KEY]
            # Advertise (never sent) the basic keyboard block ESC..D so udev tags this
            # as a keyboard (seat-user access) and Charmspeak (voice typing) accepts it as a
            # hotkey source (it wants RIGHTCTRL + KEY_A).
            + list(range(e.KEY_ESC, e.KEY_D + 1))))},
        name="kything virtual keys",
    )
    # Every connected controller gets its own thread, so several (e.g. two R1s,
    # a ring mouse and a full gamepad) all work at once; they share one pointer and keyboard.
    threads = {}   # device path -> thread
    waiting = False
    while True:
        threads = {p: t for p, t in threads.items() if t.is_alive()}
        for pad in find_pads(skip=threads) + find_ring_mice(skip=threads):
            t = threading.Thread(target=serve, args=(pad, ui, kb), daemon=True)
            threads[pad.path] = t
            t.start()
        if not threads and not waiting:
            print("kything: waiting for a controller...", flush=True)
        waiting = not threads
        time.sleep(2)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
