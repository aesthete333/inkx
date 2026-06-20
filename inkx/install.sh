#!/usr/bin/env bash
#
# install.sh - install inkx for the current user on Lubuntu / X11.
#
# What it does:
#   1. Installs system deps (python3-evdev, python3-xlib, libxi6).
#   2. Adds you to the `input` group (needed to read the pen's evdev node).
#   3. Sets up a udev rule so /dev/uinput is group-writable (scroll fallback).
#   4. Copies inkx.py -> ~/.local/bin/inkx (executable).
#   5. Copies inkx.conf -> ~/.config/inkx/inkx.conf (only if absent).
#   6. Installs the systemd --user service and enables it.
#
# Re-run safely; existing config is preserved.
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "==> inkx installer for Lubuntu / X11"
echo

# --- root check -----------------------------------------------------------
if [ "$(id -u)" -eq 0 ]; then
    echo "Don't run this as root. Run it as your normal user; it will use"
    echo "sudo only for the parts that need it."
    exit 1
fi

# --- 1. dependencies ------------------------------------------------------
echo "==> [1/6] installing dependencies (sudo required)"
sudo apt-get update -qq
sudo apt-get install -y python3 python3-evdev python3-xlib libxi6

# --- 2. input group -------------------------------------------------------
echo "==> [2/6] ensuring user is in the 'input' group"
if id -nG "$USER" | grep -qw input; then
    echo "    already in input group"
else
    sudo usermod -aG input "$USER"
    echo "    added $USER to input. You must LOG OUT and back in for this"
    echo "    to take effect (or run: su - \$USER)."
fi

# --- 3. uinput rule (scroll fallback) -------------------------------------
echo "==> [3/6] configuring /dev/uinput permissions (scroll fallback)"
UDEV_RULE=/etc/udev/rules.d/80-inkx-uinput.rules
if [ ! -f "$UDEV_RULE" ]; then
    echo 'KERNEL=="uinput", GROUP="input", MODE="0660"' | sudo tee "$UDEV_RULE" >/dev/null
    sudo udevadm control --reload-rules
    sudo udevadm trigger /dev/uinput
    echo "    wrote $UDEV_RULE"
else
    echo "    $UDEV_RULE already present"
fi

# --- 4. install the daemon ------------------------------------------------
echo "==> [4/6] installing inkx to ~/.local/bin"
mkdir -p "$HOME/.local/bin"
cp "$SCRIPT_DIR/inkx.py" "$HOME/.local/bin/inkx"
chmod +x "$HOME/.local/bin/inkx"
echo "    -> $HOME/.local/bin/inkx"

# --- 5. config ------------------------------------------------------------
echo "==> [5/6] installing config"
mkdir -p "$HOME/.config/inkx"
if [ -f "$HOME/.config/inkx/inkx.conf" ]; then
    echo "    keeping existing $HOME/.config/inkx/inkx.conf"
else
    cp "$SCRIPT_DIR/inkx.conf" "$HOME/.config/inkx/inkx.conf"
    echo "    -> $HOME/.config/inkx/inkx.conf"
fi

# --- 6. systemd user service ---------------------------------------------
echo "==> [6/6] installing systemd --user service"
SVC_DIR="$HOME/.config/systemd/user"
mkdir -p "$SVC_DIR"
cp "$SCRIPT_DIR/inkx.service" "$SVC_DIR/inkx.service"
systemctl --user daemon-reload
systemctl --user enable inkx.service
echo "    installed & enabled (not started yet)"
echo
echo "==> DONE"
echo
echo "Next steps:"
echo "  1. LOG OUT and back in (for the input group to take effect)."
echo "  2. Find your pen:        ~/.local/bin/inkx --list"
echo "  3. Test in dry-run:      ~/.local/bin/inkx --dry-run"
echo "  4. Start the service:    systemctl --user start inkx"
echo "  5. Check status/log:     journalctl --user -u inkx -f"
echo
echo "If your pen stops responding, the daemon died; restart with:"
echo "  systemctl --user restart inkx"
