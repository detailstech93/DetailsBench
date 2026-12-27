"""Whether the app runs as administrator, and starting it again as administrator (Windows only).

The owner asked for it on 2026-10-19: tests started from the phone (remote mode) must not wait for someone to
press Yes on a Windows administrator prompt at the PC. That prompt shows on Windows' secure desktop and nothing
remote can answer it, so the owner answers it once at the PC: "Restart as administrator" starts the app again
through the normal UAC prompt (ShellExecute "runas", nothing bypasses it), and the old window closes. While the
app runs as administrator, the tools it starts elevated (PassMark through app/frames/admin_helper.py, PresentMon
through app/frames/elevated.py) start without a prompt. Only until the app closes: the next start is normal.
"""

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable, List, Optional, Sequence, Tuple

REMOTE_ON_FLAG = "--remote-on"         # remote mode was on before the restart: switch it on again (new code)
REMOTE_OPEN_FLAG = "--open-remote"     # the Remote button asked for the restart: open the Remote window again
INSTALL_FLAG = "--install-tests"       # + "id1,id2": tests ticked for "Install selected" before the restart
ERROR_CANCELLED = 1223
_TEST_ID = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")


def is_elevated(platform: str = sys.platform) -> bool:
    if platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def restart_command(remote_on: bool = False, install_ids: Sequence[str] = (),
                    open_remote: bool = False) -> Tuple[str, str, str]:
    """(program, parameters, folder) that start this app again: the packaged app, or Python with scripts/main.py."""
    extra: List[str] = [REMOTE_ON_FLAG] if remote_on else []
    if open_remote and not remote_on:
        extra.append(REMOTE_OPEN_FLAG)
    ids = [i for i in install_ids if _TEST_ID.match(i)]
    if ids:
        extra += [INSTALL_FLAG, ",".join(ids)]
    if getattr(sys, "frozen", False):
        return sys.executable, subprocess.list2cmdline(extra), str(Path(sys.executable).parent)
    root = Path(__file__).resolve().parents[1]
    return sys.executable, subprocess.list2cmdline(["-I", str(root / "scripts" / "main.py")] + extra), str(root)


def relaunch_elevated(remote_on: bool = False, startfile: Optional[Callable] = None,
                      install_ids: Sequence[str] = (), open_remote: bool = False) -> Optional[str]:
    """Start the app again through the UAC prompt; None when it started, else why not ("declined" when the
    owner pressed No)."""
    program, params, folder = restart_command(remote_on, install_ids, open_remote)
    start = startfile or getattr(os, "startfile", None)
    if start is None:
        return "only on Windows"
    try:
        start(program, "runas", params, folder)
    except OSError as e:
        if getattr(e, "winerror", None) == ERROR_CANCELLED:
            return "declined"
        return str(e)
    return None


def saved_share(letter: str) -> Optional[str]:
    """The share Windows connects as this drive letter at the user's sign-in (\\\\server\\share), or None."""
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Network\\" + letter) as key:
            return str(winreg.QueryValueEx(key, "RemotePath")[0]) or None
    except (ImportError, OSError):
        return None


def connect_share(letter: str, share: str) -> int:
    """Connect the share as this letter for this sign-in only, not remembered, with the name Windows has saved;
    never asks. 0 or Windows' error number."""
    import ctypes
    from ctypes import wintypes

    class NetResource(ctypes.Structure):
        _fields_ = [("dwScope", wintypes.DWORD), ("dwType", wintypes.DWORD), ("dwDisplayType", wintypes.DWORD),
                    ("dwUsage", wintypes.DWORD), ("lpLocalName", wintypes.LPWSTR), ("lpRemoteName", wintypes.LPWSTR),
                    ("lpComment", wintypes.LPWSTR), ("lpProvider", wintypes.LPWSTR)]
    disk, temporary = 1, 4
    what = NetResource(dwType=disk, lpLocalName=letter + ":", lpRemoteName=share)
    return int(ctypes.WinDLL("mpr").WNetAddConnection2W(ctypes.byref(what), None, None, temporary))


def connect_own_drive(folder: object, elevated: Optional[bool] = None, share_of: Callable = saved_share,
                      connect: Callable = connect_share) -> Optional[str]:
    """As administrator, Windows hides the network drives the user connected (Olares, 2026-12-26: the library on Z:
    could not be reached). Connect the folder's own drive again here, as Microsoft advises (KB 3035277). None: nothing
    to do; else what was done."""
    found = re.match(r"^([A-Za-z]):[\\/]", str(folder))
    if not found or not (is_elevated() if elevated is None else elevated) or os.path.exists(found.group(0)):
        return None
    letter = found.group(1).upper()
    share = share_of(letter)
    if not share:
        return None
    error = connect(letter, share)
    return f"{letter}: connected as administrator" if not error else f"{letter}: not connected (Windows error {error})"


def started_since(before: float) -> List[int]:
    """Our children that run this app's program since then: the app started again. Windows gives no pid for it, and
    closing ends our other children (Olares, 2026-12-26: the new one was ended too, the app never came back)."""
    import psutil
    found = []
    for child in psutil.Process().children():
        try:
            # 2 s: Linux gives a start up to 1.01 s early (its boot time is in whole seconds)
            if child.name().lower() == Path(sys.executable).name.lower() and child.create_time() >= before - 2:
                found.append(child.pid)
        except psutil.Error:
            pass
    return found


def remote_on_requested(argv: Optional[List[str]] = None) -> bool:
    return REMOTE_ON_FLAG in (sys.argv if argv is None else argv)[1:]


def remote_open_requested(argv: Optional[List[str]] = None) -> bool:
    """The restart came from the Remote button (owner, 2026-10-21: carry on where I stopped)."""
    return REMOTE_OPEN_FLAG in (sys.argv if argv is None else argv)[1:]


def install_requested(argv: Optional[List[str]] = None) -> List[str]:
    """The test ids to install after a restart as administrator (only plain ids; the install still asks first)."""
    args = (sys.argv if argv is None else argv)[1:]
    if INSTALL_FLAG not in args:
        return []
    at = args.index(INSTALL_FLAG) + 1
    return [i for i in args[at].split(",") if _TEST_ID.match(i)] if at < len(args) else []
