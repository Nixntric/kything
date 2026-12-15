# Kything

Use a game controller as a mouse and keyboard on the Linux desktop. Handy
from the couch, or anywhere a keyboard and mouse are awkward.

It steps aside while a Steam game is running, so the controller goes back to
being a controller.

## Controls

| Input | Does |
|---|---|
| Left stick | **Push and hold**: move the pointer (dead zone and fine control near the centre) · **Flick** (out and straight back), if turned on: jump to the nearest clickable thing that way ([magnetic pointer](#magnetic-pointer)) |
| Right stick | Scroll, vertically and horizontally (smooth high-resolution scrolling) |
| A / B | Left click / right click |
| X | **Tap**: Enter · **Hold**: Right Ctrl |
| Y | Space |
| LB | Tab |
| RB | Open a new terminal running Claude Code (`claude`) |
| + (Start) | Super (tap to open the overview, or hold with other buttons) |
| − (Select) | Esc |
| D-pad | Arrow keys (repeat when held) |
| Left trigger | Left Ctrl (held while pulled) |
| Right trigger | Backspace (repeats when held) |
| Click left stick (L3) | Show / hide the on-screen keyboard (GNOME) |
| Hold − (Select), press + (Start) | Turn Kything off / on (no Esc is sent); during a Steam game, turns it on until the game ends |

Combos work like a real keyboard: left trigger + right trigger deletes a word,
left trigger + D-pad jumps a word, + and LB together switch apps.

X holding as **Right Ctrl** makes it work as a push-to-talk key for
[Charmspeak](https://github.com/Nixntric/charmspeak), so you can dictate from the couch too.

## Magnetic pointer

Off by default. To turn it on, set `MAGNET = True` near the top of `kything.py`
and run `systemctl --user restart kything`.

Flick the left stick (push it most of the way and let it spring back, in under
0.2 s) and the pointer jumps to the nearest button, link, text field, tab or
icon in that direction, with a brief blue outline so you can see where it
landed. Holding the stick still moves the pointer freely, and small nudges stay
small nudges.

Where the targets come from:

1. **The accessibility tree** of the focused window (AT-SPI), plus GNOME's top
   bar and dock. Exact, and fast (a few hundredths of a second). GTK, Qt and
   GNOME apps report their contents out of the box. **Chromium-based browsers
   and Electron apps** (Brave, Chrome, Signal, VS Code...) only do so when
   started with `--force-renderer-accessibility`, for example by adding it to
   the `Exec=` lines of a copy of their `.desktop` file in
   `~/.local/share/applications`.
2. **A screenshot**, when the window reports fewer than three targets (games,
   canvas apps, Chromium without the flag). Microsoft's
   [OmniParser v2](https://huggingface.co/microsoft/OmniParser-v2.0) detector,
   a small YOLO model trained to box clickable regions, runs on the CPU
   (about 0.3 to 0.7 s for a 4K window). The model is AGPL-3.0 and is not part
   of this repo: `install.sh` downloads it (80 MB) unless you pass
   `--no-vision`.

The focused window's position, the pointer, the jump and the screenshot go
through the bundled GNOME extension, because on Wayland only the shell knows
where windows are.

## Controller overlay

`python3 tools/controller_overlay/overlay.py` shows a live 3D controller in a window, for OBS or for
testing a pad ([details](tools/controller_overlay/README.md)).

## Magicsee R1 ring remote

The Magicsee R1 (a one-hand Bluetooth remote with a stick, A/B/C/D, a trigger
and a bumper) gets its own layout. It works in two of its modes; switch with the
side button held:

- **Mouse mode (side + D), recommended.** Kything takes over the remote's own
  pointer and volume keys and replaces them with smooth movement. The R1 sends
  C, D, trigger and bumper as instant taps here, so **dragging with the bumper
  and holding D to repeat don't work**.
- **Gamepad mode (side + B).** Every button can be held, so dragging and
  repeat work; diagonals are harder to hit.

| Input | Does |
|---|---|
| Joystick | Move the pointer. The R1's stick only reports 8 directions (no tilt, in any mode), so the pointer speeds up over the first third of a second you hold it and changing direction curves smoothly instead of snapping |
| Bumper / trigger | Left click / right click |
| A | Space |
| B | **Tap**: Enter · **Hold**: Right Ctrl (push-to-talk for Charmspeak dictation) |
| C | Show / hide the on-screen keyboard |
| D | Backspace (repeats when held, gamepad mode only) |
| Side button | Nothing (it's the R1's mode key) |

The installer's udev rule (`/etc/udev/rules.d/70-kything-devices.rules`) lets
your user read the R1's mouse, media-key and raw devices so Kything can take them over.

**Testing an R1:** `python3 tools/r1_overlay.py` opens a window that lights up
whatever you press on up to two R1s and shows which mode each is in (it needs
GTK 4 and PyGObject, which GNOME already has). It also works as an OBS overlay:
add it as a Window Capture with a Luma Key, or press **G** for a green
background and use a Chroma Key. **Q** closes it.

## D06 Pro ring touchpad

The "D06 Pro" Bluetooth ring (touchpad, scroll wheel, left/right buttons) works
as a mouse on its own; Kything takes it over to change two things:

| Input | Does |
|---|---|
| Push the scroll wheel | **Tap**: Enter · **Press for about half a second**: start Charmspeak dictation (Right Ctrl stays held after you let go) · **Press again** (or click): stop |
| Touchpad | Pointer, 35% more sensitive (`RING_SPEED`) |

Dictation latches because the ring goes into pairing mode (and disconnects) if
the wheel is held for 3 seconds. It stops by itself after `RING_LATCH_MAX` (2 minutes).
Everything else (clicks, scrolling) passes through unchanged. Other ring mice
can be added by name to `RING_MICE`; `RING_TAP_TIME` sets the tap/hold split.

**Testing an R1:** `python3 tools/r1_overlay.py` opens a window that lights up
whatever you press on up to two R1s and shows which mode each is in (it needs
GTK 4 and PyGObject, which GNOME already has). It also works as an OBS overlay:
add it as a Window Capture with a Luma Key, or press **G** for a green
background and use a Chroma Key. **Q** closes it.

## D06 Pro ring touchpad

The "D06 Pro" Bluetooth ring (touchpad, scroll wheel, left/right buttons) works
as a mouse on its own; Kything takes it over to change two things:

| Input | Does |
|---|---|
| Push the scroll wheel | **Tap**: Enter · **Press for about half a second**: start Charmspeak dictation (Right Ctrl stays held after you let go) · **Press again** (or click): stop |
| Touchpad | Pointer, 35% more sensitive (`RING_SPEED`) |

Dictation latches because the ring goes into pairing mode (and disconnects) if
the wheel is held for 3 seconds. It stops by itself after `RING_LATCH_MAX` (2 minutes).
Everything else (clicks, scrolling) passes through unchanged. Other ring mice
can be added by name to `RING_MICE`; `RING_TAP_TIME` sets the tap/hold split.

Several controllers can be connected at once (say, two R1s, the ring and a
gamepad); they all drive the same pointer and keyboard.

## Install

```bash
git clone https://github.com/Nixntric/kything.git ~/Apps/kything
cd ~/Apps/kything
./install.sh
```

The installer:

1. Creates a Python venv with [`python-evdev`](https://python-evdev.readthedocs.io/).
   For the [magnetic pointer](#magnetic-pointer), turns on GNOME's accessibility
   support, creates a second venv (`.venv-magnet`, with onnxruntime) and
   downloads the screenshot detector (skip with `--no-vision`).
2. Installs a udev rule for supported ring devices like the D06 Pro and Magicsee R1 (asks for your password; cancel the prompt if you own neither).
3. If your user can't write `/dev/uinput` yet, installs a small udev rule
   (`/etc/udev/rules.d/60-kything-uinput.rules`), asking for your password.
   Steam and some other apps ship the same rule, so you may already have access.
4. Installs and starts the `kything` systemd user service, so it runs at every login.
5. On GNOME, installs the bundled extension (screen keyboard and magnetic pointer, see below).
   Log out and back in once for GNOME to load it; skip it with `--no-extension`.

Requirements: Linux with systemd, Python 3.10+, and a controller the kernel
sees as a gamepad. Tested with an 8BitDo Ultimate controller (xpad driver) on
Ubuntu with GNOME on Wayland. Any Xbox-layout pad should work.

## How it works

- Kything picks up every gamepad (anything with an A button and a stick),
  each in its own thread, reads them with evdev, and drives two virtual devices through
  `uinput`: a mouse and a keyboard. It reconnects automatically if the
  controller is unplugged or turns off.
- The controller is **not** grabbed. Other apps still see it normally.
- **Games:** once a second it checks for Steam's game launcher process
  (`reaper SteamLaunch …`). While a game is running, Kything ignores the
  controller and releases anything it was holding. To use the desktop during a
  game anyway (switch windows, click something), hold **−** and press **+**; do
  it again to give the controller back. The next game starts paused again. For
  games launched outside Steam, the same combo turns Kything off by hand.
- The virtual keyboard advertises a standard set of keys (it only ever sends
  the mapped ones). That makes udev treat it as a real keyboard, so apps that
  read keyboards directly, like Charmspeak's hotkey listener, accept it.

### On-screen keyboard extension

`gnome-extension/osk-follow-focus@nick.local` is a small GNOME Shell
extension (GNOME 46–50). Besides the [magnetic pointer's](#magnetic-pointer)
D-Bus service (`org.nick.KythingMagnet`, in `magnet.js`), it does two things:

- **Instant show/hide:** it exposes a D-Bus method
  (`org.nick.OskToggle.Toggle`) that clicking the left stick calls. GNOME's own
  keyboard otherwise only appears when an app asks for it, which many apps
  (browsers, for one) never do. The keyboard stays off at all other times, so
  it won't pop up on its own.
- **Right monitor:** GNOME always opens the keyboard on the primary monitor.
  The extension moves it to the monitor of the window you're working in.

Without the extension, clicking the left stick falls back to switching GNOME's
screen-keyboard setting on and off; the keyboard then appears the next time
you click into a text field.

## Tuning

Constants at the top of `kything.py`; run `systemctl --user restart kything` after editing:

| Constant | Default | Meaning |
|---|---|---|
| `MAX_SPEED` | `1900` | Pointer speed at full tilt (pixels/second) |
| `DEADZONE` | `0.12` | Stick travel ignored around centre (0–1) |
| `CURVE` | `2.2` | Higher = finer control for small stick movements |
| `SCROLL_SPEED` | `18` | Scroll notches/second at full tilt |
| `TAP_TIME` | `0.22` | X released faster than this = Enter, otherwise Ctrl (seconds) |
| `REPEAT_DELAY`, `REPEAT_EVERY` | `0.4`, `0.06` | Key repeat for the right trigger and the D-pad |
| `MAGNET` | `False` | Flicking the left stick jumps to the nearest clickable thing |
| `FLICK_TIME`, `FLICK_MIN` | `0.2`, `0.55` | A flick: back at centre within this long (s), after going at least this far out (0–1) |

How targets are picked (`CONE`, `SIDE_WEIGHT`) is tuned at the top of `magnet.py`,
and the detector's thresholds at the top of `vision.py`.

For the R1: `R1_MIN_SPEED`, `R1_MAX_SPEED`, `R1_RAMP_TIME`, `R1_RAMP_CURVE`, `R1_STEER` and `R1_STEP_HOLD` (a fallback: the pointer normally stops on the R1's own release report) set the
pointer speed-up and smoothing, and `R1_BUTTONS`, `R1_KEYS`, `R1_REPEAT` and `R1_OSK`/`R1_TAP_HOLD` its buttons.

Button mappings are the `BUTTONS`, `KEYS`, `REPEAT_BUTTONS` and `DPAD` tables just below
them, plus `TAP_HOLD` for the Enter/Ctrl button, `LT_KEY`/`RT_KEY` for the triggers,
`SELECT_KEY`, `OSK_BUTTON`, and `MACRO_BUTTON`/`MACRO_CMD` for the RB launcher.

## Uninstall

```bash
./uninstall.sh
```

Removes the service, the udev rule, the extension and the downloaded detector
model, and leaves this folder.

## Licence

MIT, see `LICENSE`.
