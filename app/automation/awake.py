"""Keep the screen on during a run of tests, and tell when the screen is locked.

Found on the overnight run of 2026-10-20 (session 18): with the PC left alone the screen went off / was locked, and
the tests that draw on the screen could not: PassMark's 3D tests never rendered (GPU 0% for 3 x 30 min) and the
7-Zip File Manager window could not be brought to the front. Tests that only compute (CPU, GPU compute, disks) ran.

- keep_awake(): for the length of a run the app asks the system not to sleep and not to turn the screen off
  (so it does not lock after the idle time). It is a request held by the app, never a change of a setting: it ends
  with the run, or when the app ends. Windows: SetThreadExecutionState (on the thread that runs the tests); Linux:
  systemd-inhibit (idle and sleep) while the run lasts; macOS: caffeinate -d -i. Where none is there, nothing.
- screen_locked(): True when the screen is locked (Windows: the input desktop is not the user's "Default" desktop;
  Linux: logind's LockedHint), False when not, None when it cannot be told. A test with needs_desktop is not
  started on a locked screen (app/automation/runner.py): it would wait for its timeout and give nothing.
"""

import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from typing import Callable, Optional

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002
DESKTOP_READOBJECTS = 0x0001
UOI_NAME = 2

LOCKED_ERROR = ("the screen was locked: this test draws on the screen and cannot run while it is locked "
                "(Windows+L, or the lock after the screen went off); leave the PC unlocked and run it again")


def _helper_command(platform: str) -> Optional[list]:
    if platform.startswith("linux") and shutil.which("systemd-inhibit"):
        return ["systemd-inhibit", "--what=idle:sleep", "--who=DetailsBench", "--why=benchmark run",
                "--mode=block", "sleep", "infinity"]
    if platform == "darwin" and shutil.which("caffeinate"):
        return ["caffeinate", "-d", "-i", "-w", str(os.getpid())]
    return None


def _desktop_commands(platform: str) -> list:
    """GNOME and KDE dim and blank the screen by their own idle timers and do not take systemd's idle request for
    that (Fedora GNOME 2026-12-12: dimmed from 44 % to 30 % mid battery test). Each desktop's own tool holds the
    request while it runs: gnome-session-inhibit (GNOME), kde-inhibit (KDE). A request, never a setting."""
    if not platform.startswith("linux"):
        return []
    out = []
    if shutil.which("gnome-session-inhibit"):
        out.append(["gnome-session-inhibit", "--inhibit", "idle:suspend", "--app-id", "DetailsBench",
                    "--reason", "benchmark run", "sleep", "infinity"])
    if shutil.which("kde-inhibit"):
        out.append(["kde-inhibit", "--power", "--screenSaver", "sleep", "infinity"])
    return out


SCREENSAVER = ("org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver", "org.freedesktop.ScreenSaver")


def screensaver_inhibit(bus=None) -> Optional[Callable[[], None]]:
    """The freedesktop screen saver request, which XFCE, Cinnamon, MATE, LXQt (and GNOME and KDE) take: held by this
    app's own D-Bus connection until released. Returns the release, None when no desktop answers."""
    try:
        if bus is None:
            from PySide6.QtDBus import QDBusConnection, QDBusInterface
            conn = QDBusConnection.sessionBus()
            if not conn.isConnected():
                return None
            bus = QDBusInterface(*SCREENSAVER, conn)
            if not bus.isValid():
                return None
        reply = bus.call("Inhibit", "DetailsBench", "benchmark run")
        cookie = reply.arguments()[0] if reply.arguments() else None
        if not isinstance(cookie, int):
            return None
        return lambda: bus.call("UnInhibit", cookie)
    except Exception:
        return None


@contextmanager
def keep_awake(platform: Optional[str] = None, kernel32=None, popen=subprocess.Popen):
    platform = platform or sys.platform
    proc = None
    held = False
    desktop = []
    release = None
    try:
        if platform == "win32":
            try:
                if kernel32 is None:
                    import ctypes
                    kernel32 = ctypes.windll.kernel32
                held = bool(kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED))
            except (OSError, AttributeError):
                held = False
        else:
            command = _helper_command(platform)
            if command:
                try:
                    proc = popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
                except OSError:
                    proc = None
            for extra in _desktop_commands(platform):
                try:
                    desktop.append(popen(extra, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL))
                except OSError:
                    pass
            if platform.startswith("linux") and not desktop:     # other desktops: the freedesktop request
                release = screensaver_inhibit()
        yield held or proc is not None or bool(desktop) or release is not None
    finally:
        if held:
            try:
                kernel32.SetThreadExecutionState(ES_CONTINUOUS)     # back to normal for this thread
            except (OSError, AttributeError):
                pass
        if release is not None:
            try:
                release()
            except Exception:
                pass
        for child in ([proc] if proc is not None else []) + desktop:
            try:
                child.terminate()                                   # our own children only
                child.wait(5)
            except (OSError, subprocess.TimeoutExpired):
                pass


def _windows_locked(user32=None) -> Optional[bool]:
    try:
        import ctypes
        from ctypes import wintypes
        user32 = user32 or ctypes.windll.user32
        user32.OpenInputDesktop.restype = wintypes.HANDLE
        desk = user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
        if not desk:
            return True                 # the lock screen (Winlogon's desktop) cannot be opened by the user
        try:
            name = ctypes.create_unicode_buffer(256)
            needed = wintypes.DWORD(0)
            if not user32.GetUserObjectInformationW(wintypes.HANDLE(desk), UOI_NAME, name, ctypes.sizeof(name),
                                                    ctypes.byref(needed)):
                return None
            return name.value.lower() != "default"
        finally:
            user32.CloseDesktop(wintypes.HANDLE(desk))
    except (OSError, AttributeError, ValueError):
        return None


def _linux_locked(run=subprocess.run) -> Optional[bool]:
    session = os.environ.get("XDG_SESSION_ID")
    if not session or not shutil.which("loginctl"):
        return None
    try:
        done = run(["loginctl", "show-session", session, "-p", "LockedHint"], capture_output=True, text=True,
                   timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return None
    value = (done.stdout or "").strip().partition("=")[2].lower()
    return {"yes": True, "no": False}.get(value)


def screen_locked(platform: Optional[str] = None) -> Optional[bool]:
    platform = platform or sys.platform
    if platform == "win32":
        return _windows_locked()
    if platform.startswith("linux"):
        return _linux_locked()
    return None
