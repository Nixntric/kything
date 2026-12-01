#!/usr/bin/env python3
"""Gamepad -> mouse.

Left stick moves the pointer, A = left click, B = right click.
Finds the first connected gamepad and reconnects if it's unplugged.
The controller is NOT grabbed, so games still see it normally.
"""
import select
import sys
import time

import evdev
from evdev import ecodes as e

DEADZONE = 0.12      # fraction of full stick throw ignored around centre
MAX_SPEED = 1400.0   # pixels/second at full deflection
CURVE = 2.2          # >1 = finer control near centre
RATE = 125           # pointer updates per second

BUTTONS = {e.BTN_SOUTH: e.BTN_LEFT, e.BTN_EAST: e.BTN_RIGHT}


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


def run(pad, ui):
    absinfo = {c: i for c, i in pad.capabilities()[e.EV_ABS]}
    sx = norm(absinfo[e.ABS_X].value, absinfo[e.ABS_X])
    sy = norm(absinfo[e.ABS_Y].value, absinfo[e.ABS_Y])
    acc_x = acc_y = 0.0
    dt = 1.0 / RATE
    last = time.monotonic()
    print(f"padmouse: using {pad.name} ({pad.path})", flush=True)
    while True:
        r, _, _ = select.select([pad.fd], [], [], dt)
        if r:
            for ev in pad.read():
                if ev.type == e.EV_ABS and ev.code == e.ABS_X:
                    sx = norm(ev.value, absinfo[e.ABS_X])
                elif ev.type == e.EV_ABS and ev.code == e.ABS_Y:
                    sy = norm(ev.value, absinfo[e.ABS_Y])
                elif ev.type == e.EV_KEY and ev.code in BUTTONS and ev.value in (0, 1):
                    ui.write(e.EV_KEY, BUTTONS[ev.code], ev.value)
                    ui.syn()
        now = time.monotonic()
        if now - last < dt:
            continue
        step = now - last
        last = now
        vx, vy = shape(sx, sy)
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


def main():
    ui = evdev.UInput(
        {e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE], e.EV_REL: [e.REL_X, e.REL_Y]},
        name="padmouse virtual mouse",
    )
    waiting = False
    while True:
        pad = find_pad()
        if pad is None:
            if not waiting:
                print("padmouse: waiting for a controller...", flush=True)
                waiting = True
            time.sleep(2)
            continue
        waiting = False
        try:
            run(pad, ui)
        except OSError:
            print("padmouse: controller disconnected", flush=True)
            for b in BUTTONS.values():  # don't leave a button stuck down
                ui.write(e.EV_KEY, b, 0)
            ui.syn()
            time.sleep(1)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
