"""The Windows desktop as a simulation script sees it: our processes, their windows, keys, close.

Only processes started by the script (the launched one and its descendants, collected while it runs)
are ever looked at, sent keys or closed. Keys go through SendInput, which types into whatever window
has the focus, so every key chord is sent only after checking that the focused window belongs to one of
those processes; otherwise nothing is sent (the caller fails the run). Windows' focus rules may refuse
to bring our window to the front; then too no key is sent.
"""

import ctypes
import os
import subprocess
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Set, Tuple

import psutil

from app.automation.process import terminate_tree

WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000

VK = {"alt": 0x12, "ctrl": 0x11, "shift": 0x10, "enter": 0x0D, "esc": 0x1B, "tab": 0x09, "space": 0x20,
      "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27, "backspace": 0x08, "home": 0x24, "end": 0x23}
VK.update({f"f{i}": 0x6F + i for i in range(1, 13)})
MODIFIERS = ("ctrl", "alt", "shift")
# keys whose scan code has the 0xE0 prefix (sent with KEYEVENTF_EXTENDEDKEY)
EXTENDED = {VK[k] for k in ("up", "down", "left", "right", "home", "end")}


def parse_chord(chord: str) -> Optional[List[int]]:
    """'alt+t' -> [VK_MENU, 'T']: modifiers first. None for a name not in the table (nothing guessed)."""
    codes = []
    for part in chord.lower().split("+"):
        if part in VK:
            codes.append(VK[part])
        elif len(part) == 1 and (part.isascii() and part.isalnum()):
            codes.append(ord(part.upper()))
        else:
            return None
    return codes or None


@dataclass(frozen=True)
class Window:
    hwnd: int
    pid: int
    cls: str
    title: str


class Win32Desktop:
    """The real desktop (Windows only)."""

    def __init__(self):
        from ctypes import wintypes as w
        self.w = w
        self.user32 = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._enum = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
        self.user32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
        self.user32.GetWindowThreadProcessId.restype = w.DWORD
        self.user32.GetForegroundWindow.restype = w.HWND
        self.user32.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        self.user32.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]

    # processes
    def start(self, command: List[str], cwd: Optional[str]) -> psutil.Process:
        proc = subprocess.Popen(command, cwd=cwd, shell=False, stdin=subprocess.DEVNULL)
        return psutil.Process(proc.pid)

    def tree(self, root: psutil.Process) -> List[psutil.Process]:
        try:
            return [root] + root.children(recursive=True)
        except psutil.Error:
            return []

    def terminate(self, procs: Iterable[psutil.Process]) -> List[int]:
        done = []
        for p in procs:
            try:
                if p.is_running():        # psutil also checks the pid was not reused
                    done += terminate_tree(p.pid, grace=5)
            except psutil.Error:
                pass
        return done

    # windows
    def _pid_of(self, hwnd) -> Tuple[int, int]:
        pid = self.w.DWORD()
        thread = self.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return pid.value, thread

    def _text(self, hwnd) -> str:
        n = self.user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        self.user32.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def _class(self, hwnd) -> str:
        buf = ctypes.create_unicode_buffer(256)
        self.user32.GetClassNameW(hwnd, buf, 256)
        return buf.value

    def windows(self, pids: Set[int]) -> List[Window]:
        out = []

        def each(hwnd, _):
            pid, _thread = self._pid_of(hwnd)
            if pid in pids and self.user32.IsWindowVisible(hwnd):
                out.append(Window(int(hwnd), pid, self._class(hwnd), self._text(hwnd)))
            return True
        self.user32.EnumWindows(self._enum(each), 0)
        return out

    def controls(self, hwnd: int) -> Dict[int, str]:
        """Control id -> text of a window's child controls (standard Win32 dialogs; id 0 left out)."""
        out: Dict[int, str] = {}

        def each(child, _):
            cid = self.user32.GetDlgCtrlID(child)
            if cid:
                out.setdefault(cid, self._text(child))
            return True
        self.user32.EnumChildWindows(hwnd, self._enum(each), 0)
        return out

    def foreground_pid(self) -> Optional[int]:
        hwnd = self.user32.GetForegroundWindow()
        return self._pid_of(hwnd)[0] if hwnd else None

    def front(self) -> Tuple[int, Optional[int]]:
        """(window, process) in front; (0, None) when there is none."""
        hwnd = self.user32.GetForegroundWindow()
        return (int(hwnd), self._pid_of(hwnd)[0]) if hwnd else (0, None)

    def area(self, hwnd: int) -> int:
        r = self.w.RECT()
        return (r.right - r.left) * (r.bottom - r.top) if self.user32.GetWindowRect(hwnd, ctypes.byref(r)) else 0

    def program(self, pid: Optional[int], parent: int) -> Tuple[str, bool]:
        """(name of the program, whether `parent` started it)."""
        try:
            proc = psutil.Process(pid)
            return proc.name(), parent in [p.pid for p in proc.parents()]
        except (psutil.Error, TypeError, ValueError):
            return "nothing", False

    def focus(self, hwnd: int) -> None:
        """Ask Windows to bring the window to the front (it may refuse; the caller checks)."""
        fg = self.user32.GetForegroundWindow()
        mine = self.kernel32.GetCurrentThreadId()
        other = self._pid_of(fg)[1] if fg else 0
        attached = bool(other and other != mine and self.user32.AttachThreadInput(mine, other, True))
        try:
            if fg != hwnd:      # an Alt tap lifts Windows' foreground lock for a program in the background
                self.user32.keybd_event(0x12, 0, 0, 0)
                self.user32.keybd_event(0x12, 0, 2, 0)        # KEYEVENTF_KEYUP
            self.user32.ShowWindow(hwnd, 9)           # SW_RESTORE
            self.user32.BringWindowToTop(hwnd)
            self.user32.SetForegroundWindow(hwnd)
            # laptop 2026-11-27: a remote-desktop window in front ("This is a non-commercial session") kept the
            # game behind; a minimize + restore activates a window where SetForegroundWindow was refused
            if self.user32.GetForegroundWindow() != hwnd:
                self.user32.ShowWindow(hwnd, 6)       # SW_MINIMIZE
                self.user32.ShowWindow(hwnd, 9)       # SW_RESTORE
                self.user32.SwitchToThisWindow(hwnd, True)
        finally:
            if attached:
                self.user32.AttachThreadInput(mine, other, False)

    def _input_types(self):
        w = self.w

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD), ("time", w.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t)]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD), ("dwFlags", w.DWORD),
                        ("time", w.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT), ("pad", ctypes.c_byte * 32)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", w.DWORD), ("u", _U)]
        return KEYBDINPUT, MOUSEINPUT, INPUT

    def press(self, codes: List[int]) -> None:
        """Press the keys in order, release them in reverse (one SendInput call: nothing can come between)."""
        KEYBDINPUT, _, INPUT = self._input_types()
        events = [(c, 0) for c in codes] + [(c, KEYEVENTF_KEYUP) for c in reversed(codes)]
        arr = (INPUT * len(events))()
        for i, (code, flags) in enumerate(events):
            arr[i].type = INPUT_KEYBOARD
            arr[i].u.ki = KEYBDINPUT(code, self.user32.MapVirtualKeyW(code, 0), flags, 0, 0)
        self.user32.SendInput(len(events), arr, ctypes.sizeof(INPUT))

    def _scan_keys(self, codes: List[int], up: bool) -> None:
        """Key down or up by scan code only: games that read the keyboard directly (DirectInput, raw input)
        see these, unlike virtual-key-only events."""
        KEYBDINPUT, _, INPUT = self._input_types()
        order = list(reversed(codes)) if up else list(codes)
        arr = (INPUT * len(order))()
        for i, code in enumerate(order):
            flags = KEYEVENTF_SCANCODE | (KEYEVENTF_KEYUP if up else 0) | \
                (KEYEVENTF_EXTENDEDKEY if code in EXTENDED else 0)
            arr[i].type = INPUT_KEYBOARD
            arr[i].u.ki = KEYBDINPUT(0, self.user32.MapVirtualKeyW(code, 0), flags, 0, 0)
        self.user32.SendInput(len(order), arr, ctypes.sizeof(INPUT))

    def key_down(self, codes: List[int]) -> None:
        """Hold keys (a route's "hold" step); key_up must follow (the route player always sends it)."""
        self._scan_keys(codes, up=False)

    def key_up(self, codes: List[int]) -> None:
        self._scan_keys(codes, up=True)

    def mouse_move(self, dx: int, dy: int) -> None:
        """Move the mouse relative to where it is (games turn the camera by this)."""
        _, MOUSEINPUT, INPUT = self._input_types()
        arr = (INPUT * 1)()
        arr[0].type = INPUT_MOUSE
        arr[0].u.mi = MOUSEINPUT(int(dx), int(dy), 0, MOUSEEVENTF_MOVE, 0, 0)
        self.user32.SendInput(1, arr, ctypes.sizeof(INPUT))

    def mouse_to(self, x: int, y: int) -> None:
        """Put the mouse on a point of the primary screen (the screenshot's pixels)."""
        _, MOUSEINPUT, INPUT = self._input_types()
        width, height = self.user32.GetSystemMetrics(0), self.user32.GetSystemMetrics(1)
        arr = (INPUT * 1)()
        arr[0].type = INPUT_MOUSE
        arr[0].u.mi = MOUSEINPUT(int(x * 65535 / max(1, width - 1)), int(y * 65535 / max(1, height - 1)), 0,
                                 MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE, 0, 0)
        self.user32.SendInput(1, arr, ctypes.sizeof(INPUT))

    def mouse_button(self, down: bool) -> None:
        """Left button down or up where the mouse is. A click is down, a short wait, up: a game that looks at
        the mouse once per frame misses a down and up sent together (RDR2's menu, 2026-10-19)."""
        _, MOUSEINPUT, INPUT = self._input_types()
        arr = (INPUT * 1)()
        arr[0].type = INPUT_MOUSE
        arr[0].u.mi = MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN if down else MOUSEEVENTF_LEFTUP, 0, 0)
        self.user32.SendInput(1, arr, ctypes.sizeof(INPUT))

    def close(self, hwnd: int) -> None:
        self.user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)

    def command(self, hwnd: int, item: int) -> None:
        """Choose a menu item by its id (WM_COMMAND), as a click on it does."""
        self.user32.PostMessageW(hwnd, WM_COMMAND, item, 0)

    def screenshot(self, path) -> Tuple[int, int]:
        """Save the primary screen as a PNG (GDI; an exclusive-fullscreen game may come out black)."""
        gdi32 = ctypes.WinDLL("gdi32")
        width, height = self.user32.GetSystemMetrics(0), self.user32.GetSystemMetrics(1)
        screen = self.user32.GetDC(0)
        mem = gdi32.CreateCompatibleDC(screen)
        bmp = gdi32.CreateCompatibleBitmap(screen, width, height)
        try:
            gdi32.SelectObject(mem, bmp)
            gdi32.BitBlt(mem, 0, 0, width, height, screen, 0, 0, 0x00CC0020)       # SRCCOPY
            header = (ctypes.c_uint32 * 10)(40, width, (-height) & 0xFFFFFFFF, 1 | (32 << 16), 0, 0, 0, 0, 0, 0)
            pixels = ctypes.create_string_buffer(width * height * 4)
            gdi32.GetDIBits(mem, bmp, 0, height, pixels, header, 0)
        finally:
            gdi32.DeleteObject(bmp)
            gdi32.DeleteDC(mem)
            self.user32.ReleaseDC(0, screen)
        bgra = pixels.raw
        from app.simulation import display_capture
        if display_capture.mostly_black(bgra):
            # a game drawn straight to the display (RDR2 on a NucBox K10, 2026-11-13): read the display itself
            try:
                shown = display_capture.capture()
            except Exception as e:          # not offered (locked screen, remote session...): the GDI picture
                shown = None
                if not getattr(self, "_capture_failed", False):
                    self._capture_failed = True
                    import logging
                    logging.getLogger(__name__).warning("Display capture not available: %s", e)
            if shown is not None:
                width, height, bgra = shown
        bgra = mask_outside(bgra, width, height, self._front_rect())
        write_png(path, width, height, bgra)
        return width, height

    def _front_rect(self) -> Optional[Tuple[int, int, int, int]]:
        """(left, top, right, bottom) of the window in front, or None when there is none."""
        hwnd = self.user32.GetForegroundWindow()
        r = self.w.RECT()
        if not hwnd or not self.user32.GetWindowRect(hwnd, ctypes.byref(r)):
            return None
        return r.left, r.top, r.right, r.bottom


def mask_outside(bgra: bytes, width: int, height: int, rect) -> bytes:
    """Black everywhere outside rect (the window in front), so only its words are read; positions stay the screen's.

    GEEKOM, 2026-11-18: RDR2 at 1280x720 in a window waited on its "Running benchmark tests" alert for the whole run
    while the app's own Stop button and a report open in Edge ("Average") were read as the game's words. A window
    covering the whole screen, or none, leaves the picture as it is."""
    if not rect:
        return bgra
    left, top = max(0, rect[0]), max(0, rect[1])
    right, bottom = min(width, rect[2]), min(height, rect[3])
    if right <= left or bottom <= top or (left, top, right, bottom) == (0, 0, width, height):
        return bgra
    out = bytearray(len(bgra))
    for y in range(top, bottom):
        a, b = (y * width + left) * 4, (y * width + right) * 4
        out[a:b] = bgra[a:b]
    return bytes(out)


def write_png(path, width: int, height: int, bgra: bytes) -> None:
    """Minimal PNG writer (RGB, no dependencies) for top-down BGRA rows."""
    import struct
    import zlib
    rows = bytearray()
    for y in range(height):
        row = bgra[y * width * 4:(y + 1) * width * 4]
        rgb = bytearray(width * 3)
        rgb[0::3], rgb[1::3], rgb[2::3] = row[2::4], row[1::4], row[0::4]
        rows += b"\x00" + rgb

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", zlib.compress(bytes(rows), 6)) + chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)


def default_desktop():
    """Windows: the Win32 desktop. Linux: an X11 session (app/simulation/x11_desktop.py), else None."""
    if os.name == "nt":
        return Win32Desktop()
    import sys
    if sys.platform.startswith("linux"):
        from app.simulation.x11_desktop import X11Desktop
        return X11Desktop.open()
    return None
