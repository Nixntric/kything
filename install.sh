#!/usr/bin/env bash
# Padmouse installer. Safe to re-run.
#   ./install.sh                 install + start the service (+ GNOME extension if on GNOME)
#   ./install.sh --no-extension  skip the on-screen-keyboard GNOME extension
set -euo pipefail
APP="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
cd "$APP"
EXT=1
for a in "$@"; do
    case "$a" in
        --no-extension) EXT=0 ;;
        -h|--help) sed -n '2,4p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown option: $a" >&2; exit 2 ;;
    esac
done
bold() { printf '\n\033[1m==> %s\033[0m\n' "$*"; }

bold "Python environment"
command -v python3 >/dev/null || { echo "python3 is required" >&2; exit 1; }
[ -x .venv/bin/python ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
echo "OK."

bold "Virtual input access (/dev/uinput)"
if [ -w /dev/uinput ]; then
    echo "Already writable."
else
    echo "Installing a udev rule so your user can create virtual input devices (asks for your password)."
    pkexec sh -c "install -Dm644 '$APP/packaging/60-padmouse-uinput.rules' /etc/udev/rules.d/60-padmouse-uinput.rules &&
                  udevadm control --reload && udevadm trigger --name-match=uinput"
    sleep 1
    [ -w /dev/uinput ] || echo "Still not writable; log out and back in, then re-run."
fi

bold "systemd user service"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
mkdir -p "$UNIT_DIR"
# replace (not write through) any old symlinked unit
rm -f "$UNIT_DIR/padmouse.service"
sed "s|@APP@|$APP|g" packaging/padmouse.service.in > "$UNIT_DIR/padmouse.service"
systemctl --user daemon-reload
systemctl --user reenable padmouse.service
systemctl --user restart padmouse.service
echo "Running. Logs: journalctl --user -u padmouse -f"

if [ "$EXT" = 1 ] && command -v gnome-extensions >/dev/null; then
    bold "GNOME extension (instant on-screen keyboard on LT)"
    UUID=osk-follow-focus@nick.local
    DEST="${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/$UUID"
    if diff -rq "gnome-extension/$UUID" "$DEST" >/dev/null 2>&1; then
        echo "Already installed."
    else
        mkdir -p "$DEST"
        cp "gnome-extension/$UUID/"* "$DEST/"
        echo "Installed. Log out and back in once for GNOME to load it."
    fi
    python3 - "$UUID" <<'PY'
import ast, subprocess, sys
key = ["org.gnome.shell", "enabled-extensions"]
cur = ast.literal_eval(subprocess.check_output(["gsettings", "get", *key], text=True)
                       .strip().removeprefix("@as "))
if sys.argv[1] not in cur:
    subprocess.check_call(["gsettings", "set", *key, str(cur + [sys.argv[1]])])
PY
fi

bold "Done"
echo "Plug in a controller: left stick moves the pointer. Select+Start turns padmouse on/off."
