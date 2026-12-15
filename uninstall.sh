#!/usr/bin/env bash
# Removes the kything service, udev rules and GNOME extension. Leaves this folder.
set -uo pipefail
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
systemctl --user disable --now kything.service 2>/dev/null
rm -f "$UNIT_DIR/kything.service"
systemctl --user daemon-reload

UUID=osk-follow-focus@nick.local
if command -v gnome-extensions >/dev/null; then
    gnome-extensions disable "$UUID" 2>/dev/null
    python3 - "$UUID" <<'PY'
import ast, subprocess, sys
key = ["org.gnome.shell", "enabled-extensions"]
cur = ast.literal_eval(subprocess.check_output(["gsettings", "get", *key], text=True)
                       .strip().removeprefix("@as "))
if sys.argv[1] in cur:
    subprocess.check_call(["gsettings", "set", *key, str([u for u in cur if u != sys.argv[1]])])
PY
fi
rm -rf "${XDG_DATA_HOME:-$HOME/.local/share}/gnome-shell/extensions/$UUID"
rm -rf "${XDG_DATA_HOME:-$HOME/.local/share}/kything/models"

RULES=()
for r in /etc/udev/rules.d/60-kything-uinput.rules /etc/udev/rules.d/70-kything-devices.rules \
         /etc/udev/rules.d/70-kything-r1.rules; do
    [ -e "$r" ] && RULES+=("$r")
done
[ ${#RULES[@]} -gt 0 ] && pkexec rm -f "${RULES[@]}"
echo "Kything uninstalled."
