#!/usr/bin/env python3
"""
inkx - Windows Ink-style pen behavior for Linux (X11 / Lubuntu).

Turns a Wacom / UC-Logic / Huion / etc. pen into a "pen-as-finger" tablet:

    quick tap            -> left click
    press & hold still   -> right click
    touch + drag         -> vertical scroll (real mouse wheel -> all apps)
    hover (no touch)     -> move cursor only
    barrel button        -> middle click

HOW IT WORKS
    inkx grabs the pen's evdev node exclusively so the X server's default
    "tip = left-click, drag = select" behavior is suppressed. It then reads
    the raw pen events and synthesizes pointer motion (X WarpPointer),
    button clicks, and scroll (XTEST / uinput) itself. Because scroll is a
    real wheel event, it works in EVERY application, not just GTK/Qt.

REQUIRES
    python3-evdev, python3-xlib, libxi6. /dev/uinput writable (install.sh
    sets this up) for the scroll fallback path.

USAGE
    inkx                       # auto-detect the pen
    inkx --device /dev/input/eventN
    inkx --dry-run             # don't grab/inject, just print decisions
    inkx --config /path/to.conf
"""

import argparse
import glob
import sys
import time

try:
    import evdev
    from evdev import ecodes
except ImportError:
    sys.exit("inkx: python3-evdev is required:  sudo apt install python3-evdev")

try:
    from Xlib import X
    from Xlib.display import Display
    HAS_XLIB = True
except ImportError:
    HAS_XLIB = False


# ---------------------------------------------------------------------------
# Configuration (defaults; overridable via inkx.conf)
# ---------------------------------------------------------------------------
class Config:
    device = None                  # /dev/input/eventN; None = auto-detect
    hold_ms = 550                  # press-and-hold duration -> right click
    hold_move_tolerance_px = 14    # movement under this still counts as "held still"
    tap_max_ms = 350               # release within this window -> tap
    tap_move_tolerance_px = 12     # movement under this still counts as "tap"
    drag_threshold_px = 6          # movement that engages drag-scroll
    scroll_gain_px = 24            # px of drag -> one wheel notch
    scroll_invert = False          # True = "natural scrolling" direction
    right_click_hold_ms = 90       # duration of synthesized right-click press
    enable_logging = True

    @classmethod
    def load(cls, path):
        with open(path) as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key, val = key.strip(), val.strip()
                if not hasattr(cls, key):
                    continue
                cur = getattr(cls, key)
                if isinstance(cur, bool):
                    setattr(cls, key, val.lower() in ("1", "true", "yes", "on"))
                elif isinstance(cur, int):
                    setattr(cls, key, int(val))
                elif isinstance(cur, float):
                    setattr(cls, key, float(val))
                else:
                    setattr(cls, key, val)


def log(msg):
    if Config.enable_logging:
        sys.stderr.write(f"[inkx] {msg}\n")
        sys.stderr.flush()


# ---------------------------------------------------------------------------
# Device discovery
# ---------------------------------------------------------------------------
def looks_like_pen(dev):
    caps = dev.capabilities()
    keys = caps.get(ecodes.EV_KEY, [])
    has_abs = ecodes.ABS_X in caps.get(ecodes.EV_ABS, [])
    if ecodes.BTN_TOOL_PEN in keys and has_abs:
        return True
    name = (dev.name or "").lower()
    return any(k in name for k in ("pen", "stylus", "wacom", "tablet")) \
        and has_abs


def list_pen_devices():
    pens = []
    for path in sorted(glob.glob("/dev/input/event*")):
        try:
            dev = evdev.InputDevice(path)
        except (OSError, PermissionError):
            continue
        if looks_like_pen(dev):
            pens.append((path, dev.name))
    return pens


def auto_detect_pen():
    pens = list_pen_devices()
    if not pens:
        return None
    if len(pens) > 1:
        log("multiple pen-like devices found:")
        for p, n in pens:
            log(f"    {p}  {n}")
        log(f"using the first; override with --device if wrong")
    return pens[0][0]


# ---------------------------------------------------------------------------
# Screen: maps pen ABS coords -> screen pixels
# ---------------------------------------------------------------------------
class Screen:
    def __init__(self, display=None):
        self.x_min = self.x_max = self.y_min = self.y_max = 0
        if display is not None:
            try:
                scr = display.screen()
                self.w = scr.width_in_pixels
                self.h = scr.height_in_pixels
            except Exception:
                self.w, self.h = 1920, 1080
        else:
            self.w, self.h = 1920, 1080

    def set_ranges(self, x_min, x_max, y_min, y_max):
        self.x_min, self.x_max = x_min, x_max
        self.y_min, self.y_max = y_min, y_max

    def map(self, abs_x, abs_y):
        rng_x = max(1, self.x_max - self.x_min)
        rng_y = max(1, self.y_max - self.y_min)
        sx = int(round((abs_x - self.x_min) / rng_x * (self.w - 1)))
        sy = int(round((abs_y - self.y_min) / rng_y * (self.h - 1)))
        return sx, sy


# ---------------------------------------------------------------------------
# Injector: delivers motion, clicks, scroll to X
# ---------------------------------------------------------------------------
class Injector:
    """Motion always goes via X WarpPointer (the pen is grabbed, so X stops
    moving the cursor on its own). Buttons + scroll use XTEST; if XTEST is
    unavailable we fall back to a uinput virtual mouse."""

    def __init__(self, display=None, allow_uinput=True):
        self.display = display
        self.root = display.screen().root if display else None
        self.xtest = self._probe_xtest(display)
        self.ui = None
        if not self.xtest and allow_uinput:
            self.ui = self._open_uinput()
        log(f"injection: {'XTEST' if self.xtest else ('uinput' if self.ui else 'NONE')}")

    @staticmethod
    def _probe_xtest(display):
        if display is None:
            return False
        try:
            display.xtest_query_version()   # ensures ext is loaded
            return True
        except Exception as e:
            log(f"XTEST unavailable ({e})")
            return False

    @staticmethod
    def _open_uinput():
        try:
            from evdev import UInput
            return UInput(
                events={
                    ecodes.EV_KEY: [ecodes.BTN_LEFT, ecodes.BTN_MIDDLE, ecodes.BTN_RIGHT],
                    ecodes.EV_REL: [ecodes.REL_WHEEL, ecodes.REL_HWHEEL],
                },
                name="inkx-mouse",
            )
        except Exception as e:
            log(f"uinput unavailable ({e})")
            return None

    # -- motion ---------------------------------------------------------
    def warp(self, sx, sy):
        if self.display is None:
            return
        try:
            self.root.warp_pointer(sx, sy)
            self.display.flush()
        except Exception:
            pass

    # -- buttons --------------------------------------------------------
    def button(self, b, press):
        """b is 1=left 2=middle 3=right."""
        if self.xtest:
            evtype = X.ButtonPress if press else X.ButtonRelease
            try:
                self.display.xtest_fake_input(evtype, detail=b)
                self.display.flush()
            except Exception as e:
                log(f"XTEST button failed ({e})")
        elif self.ui is not None:
            code = {1: ecodes.BTN_LEFT, 2: ecodes.BTN_MIDDLE, 3: ecodes.BTN_RIGHT}[b]
            self.ui.write(ecodes.EV_KEY, code, 1 if press else 0)
            self.ui.syn()

    def click(self, b, hold_s=0.01):
        self.button(b, True)
        time.sleep(hold_s)
        self.button(b, False)

    # -- scroll ---------------------------------------------------------
    def scroll(self, notches):
        """Emit `notches` wheel clicks; sign = direction. notches is int."""
        if notches == 0:
            return
        direction = notches > 0            # True = up
        if Config.scroll_invert:
            direction = not direction
        button = 4 if direction else 5     # XTEST: 4=WheelUp 5=WheelDown
        n = abs(notches)
        if self.xtest:
            for _ in range(n):
                try:
                    self.display.xtest_fake_input(X.ButtonPress, detail=button)
                    self.display.xtest_fake_input(X.ButtonRelease, detail=button)
                except Exception as e:
                    log(f"XTEST scroll failed ({e})")
            self.display.flush()
        elif self.ui is not None:
            val = 1 if direction else -1
            for _ in range(n):
                self.ui.write(ecodes.EV_REL, ecodes.REL_WHEEL, val)
                self.ui.syn()


# ---------------------------------------------------------------------------
# State machine
# ---------------------------------------------------------------------------
IDLE, PENDING, SCROLLING, HOLD_FIRED = "IDLE", "PENDING", "SCROLLING", "HOLD_FIRED"


class Inkx:
    def __init__(self, device_path, dry_run=False):
        self.dry_run = dry_run
        self.device_path = device_path
        self.dev = None
        self.injector = None
        self.screen = None
        # latest pen coords
        self.cx = self.cy = 0
        self.has_contact = False
        # state
        self.state = IDLE
        self.down_at = 0.0
        self.down_x = self.down_y = 0     # position at contact
        self.prev_x = self.prev_y = 0     # position at previous frame (for scroll delta)
        self.scroll_accum = 0.0           # fractional wheel notches

    # -- setup ----------------------------------------------------------
    def open_device(self):
        try:
            self.dev = evdev.InputDevice(self.device_path)
        except (FileNotFoundError, PermissionError) as e:
            sys.exit(f"inkx: cannot open {self.device_path}: {e}")
        log(f"opened {self.dev.name!r} @ {self.device_path}")

        self.screen = Screen(self.injector.display if self.injector else None)
        caps = self.dev.capabilities(absinfo=True)
        for code, ai in caps.get(ecodes.EV_ABS, []):
            if code == ecodes.ABS_X:
                self.screen.set_ranges(ai.minimum, ai.maximum,
                                       self.screen.y_min, self.screen.y_max)
            elif code == ecodes.ABS_Y:
                self.screen.set_ranges(self.screen.x_min, self.screen.x_max,
                                       ai.minimum, ai.maximum)
        log(f"screen {self.screen.w}x{self.screen.h}  "
            f"x[{self.screen.x_min}..{self.screen.x_max}] "
            f"y[{self.screen.y_min}..{self.screen.y_max}]")

    def grab(self):
        if self.dry_run:
            log("dry-run: not grabbing")
            return
        try:
            self.dev.grab()
            log("device grabbed exclusively")
        except OSError as e:
            sys.exit(f"inkx: cannot grab {self.device_path}: {e}. "
                     "Another process may be using it.")

    def release(self):
        if self.dev is None:
            return
        try:
            self.dev.ungrab()
        except OSError:
            pass

    def setup_injector(self):
        if self.dry_run:
            self.injector = Injector(display=None, allow_uinput=False)
            return
        display = None
        if HAS_XLIB:
            try:
                display = Display()
            except Exception as e:
                log(f"cannot open X display ({e}); injection disabled")
        self.injector = Injector(display=display)

    # -- event loop -----------------------------------------------------
    def run(self):
        self.setup_injector()
        self.open_device()
        self.grab()
        log(f"running (dry_run={self.dry_run}). Ctrl-C / kill to stop.")
        try:
            for event in self.dev.read_loop():
                self.dispatch(event)
        except KeyboardInterrupt:
            log("stopping")
        finally:
            self.release()

    def dispatch(self, ev):
        if ev.type == ecodes.EV_ABS:
            if ev.code == ecodes.ABS_X:
                self.cx = ev.value
            elif ev.code == ecodes.ABS_Y:
                self.cy = ev.value
            return
        if ev.type == ecodes.EV_KEY:
            if ev.code == ecodes.BTN_TOUCH:
                self.has_contact = bool(ev.value)
                if ev.value:
                    self.on_down()
                else:
                    self.on_up()
                return
            if ev.code == ecodes.BTN_STYLUS and ev.value:
                # barrel button = middle click
                log("  -> MIDDLE (barrel)")
                if not self.dry_run:
                    self.injector.click(2)
                return
            return
        if ev.type == ecodes.EV_SYN and ev.code == ecodes.SYN_REPORT:
            self.frame()

    # -- contact transitions -------------------------------------------
    def on_down(self):
        self.state = PENDING
        self.down_at = time.monotonic()
        self.down_x = self.prev_x = self.cx
        self.down_y = self.prev_y = self.cy
        self.scroll_accum = 0.0
        log(f"DOWN  abs=({self.cx},{self.cy})")

    def on_up(self):
        log(f"UP    state={self.state}")
        if self.state == PENDING:
            elapsed_ms = (time.monotonic() - self.down_at) * 1000.0
            moved = abs(self.cx - self.down_x) + abs(self.cy - self.down_y)
            if elapsed_ms <= Config.tap_max_ms and moved <= Config.tap_move_tolerance_px:
                self.fire_left_click()
            else:
                log(f"  no-op (held {elapsed_ms:.0f}ms, moved {moved}px)")
        self.state = IDLE

    # -- per-frame ------------------------------------------------------
    def frame(self):
        sx, sy = self.screen.map(self.cx, self.cy)
        if self.state in (IDLE, PENDING):
            # cursor tracks the pen while hovering and while deciding.
            if not self.dry_run:
                self.injector.warp(sx, sy)

        if self.state == PENDING:
            elapsed_ms = (time.monotonic() - self.down_at) * 1000.0
            moved = abs(self.cx - self.down_x) + abs(self.cy - self.down_y)
            if elapsed_ms >= Config.hold_ms and moved <= Config.hold_move_tolerance_px:
                self.fire_right_click()
                self.state = HOLD_FIRED
            elif moved >= Config.drag_threshold_px:
                log("  -> SCROLL engaged")
                self.state = SCROLLING
                # re-baseline so scroll starts from here
                self.prev_x, self.prev_y = self.cx, self.cy

        elif self.state == SCROLLING:
            dx = self.cx - self.prev_x
            dy = self.cy - self.prev_y
            self.prev_x, self.prev_y = self.cx, self.cy
            # use the larger axis so diagonal strokes still feel natural,
            # but vertical dominates (the user asked for "scroll down").
            delta = dy if abs(dy) >= abs(dx) else dx
            self.scroll_accum += delta / Config.scroll_gain_px
            notches = int(self.scroll_accum)        # truncate toward zero
            if notches != 0:
                self.scroll_accum -= notches
                if not self.dry_run:
                    self.injector.scroll(notches)

        elif self.state == HOLD_FIRED:
            # keep the cursor pinned where the right-click fired so the
            # context menu appears under the pen.
            pass

    # -- actions --------------------------------------------------------
    def fire_left_click(self):
        log("  -> LEFT click (tap)")
        if self.dry_run:
            return
        self.injector.click(1)

    def fire_right_click(self):
        log("  -> RIGHT click (hold)")
        if self.dry_run:
            return
        self.injector.click(3, hold_s=Config.right_click_hold_ms / 1000.0)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser(description="Windows Ink-style pen daemon for X11.")
    ap.add_argument("--device", help="/dev/input/eventN (default: auto-detect)")
    ap.add_argument("--config", help="path to inkx.conf")
    ap.add_argument("--dry-run", action="store_true",
                    help="don't grab/inject, just print decisions")
    ap.add_argument("--list", action="store_true", help="list pen devices and exit")
    args = ap.parse_args()

    if args.config:
        Config.load(args.config)

    if args.list:
        pens = list_pen_devices()
        if not pens:
            print("no pen-like devices found")
        for p, n in pens:
            print(f"{p}\t{n}")
        return

    if not HAS_XLIB and not args.dry_run:
        sys.exit("inkx: python3-xlib is required:  sudo apt install python3-xlib")

    device = args.device or Config.device or auto_detect_pen()
    if not device:
        sys.exit("inkx: no pen device found. Use --device or run `inkx --list`.")

    Inkx(device, dry_run=args.dry_run).run()


if __name__ == "__main__":
    main()
