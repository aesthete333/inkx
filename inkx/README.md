# inkx

Windows Ink-style pen behavior for **Linux / Lubuntu (X11)**. Gives a Wacom /
UC-Logic / Huion / etc. pen the "tablet feel" you get on Windows and iPad:

| Pen action | Result |
|---|---|
| Quick tap (down → up) | **Left click** |
| Press & hold still | **Right click** |
| Touch + drag | **Scroll** (real mouse wheel → works in *every* app) |
| Hover (no contact) | Move cursor only |
| Barrel button | Middle click |

No handwriting-to-text, no on-screen keyboard — just the parts of Windows Ink
that actually make a pen feel like a pen.

---

## How it works (read this once)

`inkx` **grabs the pen's evdev node exclusively**, which suppresses the X
server's default behavior (tip = left-click, drag = select text). It then reads
the raw pen events and synthesizes everything itself:

- **Cursor motion** → `XWarpPointer`
- **Clicks** → XTEST extension (`XTestFakeInput`)
- **Scroll** → XTEST wheel buttons (falls back to a `uinput` virtual mouse)

Because scroll is emitted as a genuine mouse-wheel event, it scrolls in **every**
application — Firefox, Chromium, LibreOffice, LXQt file manager, terminals — not
just apps that understand touch gestures.

> ⚠️ **Trade-off:** because the pen is grabbed exclusively, if the daemon dies
> the pen stops responding until `inkx` restarts. The systemd unit
> (`Restart=on-failure`) handles this automatically. Worst case, a real mouse or
> keyboard is still fully functional.

---

## Requirements

- Lubuntu (or any X11 desktop — not Wayland)
- A pen tablet recognized by the kernel as an evdev device (essentially all of them)
- `python3`, `python3-evdev`, `python3-xlib`, `libxi6`
- Membership in the `input` group; writable `/dev/uinput` (the installer sets both up)

---

## Install

```bash
cd inkx
chmod +x install.sh
./install.sh
```

The installer:
1. Installs the system dependencies.
2. Adds you to the `input` group.
3. Adds a udev rule so `/dev/uinput` is group-writable (the scroll fallback).
4. Copies `inkx.py` → `~/.local/bin/inkx`.
5. Copies `inkx.conf` → `~/.config/inkx/inkx.conf` (if not already present).
6. Installs + enables a `systemd --user` service.

**You must log out and back in once** so the `input` group membership takes effect.

---

## Use

```bash
# list detected pen devices
inkx --list

# try it without grabbing/injecting (just prints what it WOULD do)
inkx --dry-run

# start the service
systemctl --user start inkx

# watch the log
journalctl --user -u inkx -f
```

To run it manually (foreground, useful for tuning):

```bash
inkx --device /dev/input/event5    # pick a specific device
```

Auto-start on login is already enabled by the installer. To stop / disable:

```bash
systemctl --user stop inkx
systemctl --user disable inkx
```

---

## Configuration

Edit `~/.config/inkx/inkx.conf`. The most useful knobs:

| Key | Default | What it does |
|---|---|---|
| `hold_ms` | `550` | Hold still this long → right-click |
| `tap_max_ms` | `350` | Release this fast → left-click (tap) |
| `drag_threshold_px` | `6` | Movement that engages scroll |
| `scroll_gain_px` | `24` | Pen units per wheel notch (lower = faster scroll) |
| `scroll_invert` | `false` | `true` = natural scrolling |

Tune these, then `systemctl --user restart inkx`.

---

## Troubleshooting

**"inkx: no pen device found"**
Run `inkx --list`. If nothing shows, your tablet may report under a generic
name; force it with `--device /dev/input/eventN`. Find the right node with
`cat /proc/bus/input/devices | grep -A6 -i name`.

**Pen goes completely dead**
The daemon holds an exclusive grab. If it crashed, `systemctl --user restart
inkx` restores it. The unit auto-restarts on failure, so this should be rare.

**No right-click on hold**
Increase `hold_move_tolerance_px` — your hand is drifting past the threshold
before the timer fires. Or increase `hold_ms` if it fires too eagerly.

**Scroll is too fast / too slow**
Adjust `scroll_gain_px`. Halve it to double scroll speed.

**Clicks work but scroll doesn't**
You're probably missing XTEST. Check the log for `injection: uinput` (vs
`XTEST`). If it says `NONE`, ensure `/dev/uinput` is writable and you're in the
`input` group (re-login after install). The uinput fallback emits real wheel
events too, so it should still work everywhere.

**Multi-monitor mapping is off**
This version maps the whole pen area to the primary screen's full geometry. For
per-monitor mapping, restrict with `xsetwacom` MapToOutput on the original
device — but note that since `inkx` grabs the node, `xsetwacom` settings on that
device won't apply. File an issue if you need multi-monitor support; it's a
small addition.

---

## Uninstall

```bash
systemctl --user disable --now inkx
rm ~/.config/systemd/user/inkx.service && systemctl --user daemon-reload
rm ~/.local/bin/inkx
rm -rf ~/.config/inkx
sudo rm /etc/udev/rules.d/80-inkx-uinput.rules && sudo udevadm control --reload-rules
# (optional) leave the input group:  sudo gpasswd -d $USER input
```

---

## Files

```
inkx/
├── inkx.py          # the daemon (standalone, ~300 lines)
├── inkx.conf        # default config with comments
├── inkx.service     # systemd --user unit
├── install.sh       # one-shot installer
└── README.md        # this file
```
