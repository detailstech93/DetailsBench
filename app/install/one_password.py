"""Linux: one password for a whole line of installs, asked at its start (owner 2026-11-19, again 2026-12-23: on a
Raspberry Pi every app of "install all" asked at its turn).

pkexec asks for every command (apt-get update, then apt-get install, then the next program's package), and a program
downloaded later may need a package of its own. So the app starts its root helper once (app/telemetry/rapl_helper.py:
the system's package manager and the app's own package names only), every install of the line goes through it, and it
ends with the line. Google Chrome is a file, not a package name: its SHA-256 from Google's list is fixed on the
helper's command line, and the helper installs its own copy only when it matches.

A password that is not given is not asked for again in that line: what needs it says so, the other installs go on.
It is a helper of its own, apart from the one of Remote mode or of a run, which that mode or run ends itself.
"""

import subprocess
import threading
from typing import Dict, List, Optional

from app.install.linux_admin import as_root
from app.telemetry import rapl_helper

WAIT_SECONDS = 900                  # an unanswered password window, as each install waited before
DECLINED = "cancelled (password prompt declined)"

_helper: Optional[rapl_helper.RaplHelper] = None
_declined = False
_lock = threading.Lock()            # held while the password is asked


def new_helper(files: Optional[Dict[str, str]] = None) -> rapl_helper.RaplHelper:
    return rapl_helper.RaplHelper(allow=rapl_helper.allowed_packages(), files=files)


def _acquire() -> bool:
    """A worker waits for the password being asked; the window's own thread never does."""
    return _lock.acquire(blocking=threading.current_thread() is not threading.main_thread())


def begin(commands: List[List[str]], files: Optional[Dict[str, str]] = None) -> Optional[str]:
    """Ask now when one of `commands` needs root and nothing covers it yet. None, or why there is no helper (then
    each command asks for itself, unless the password was declined)."""
    global _helper, _declined
    roots = [c for c in commands if as_root(c) is not None]
    if not roots:
        return None
    if not _acquire():
        return "the password is already being asked"
    try:
        if _declined:
            return DECLINED
        if _helper is not None or rapl_helper.no_password(roots):       # asked already, or Remote mode installs it
            return None
        helper = new_helper(files)
        timer = threading.Timer(WAIT_SECONDS, helper.give_up)
        timer.daemon = True
        timer.start()
        try:
            why = rapl_helper.responsive(helper.start)
        finally:
            timer.cancel()
        if why is None:
            _helper = helper
        elif why == rapl_helper.NOT_GIVEN:
            _declined = True
            return DECLINED
        return why
    finally:
        _lock.release()


def helping() -> bool:
    return _helper is not None


def declined() -> bool:
    return _declined


def run(rest: List[str]) -> Optional[subprocess.CompletedProcess]:
    """`rest` (a command without its pkexec or sudo) by the line's helper; None: no helper, or it refused."""
    helper = _helper
    return helper.run_root(rest) if helper is not None else None


def end(run_follows: bool = False):
    """The line is over: the helper ends, and the next line asks again. run_follows: it stays for that run instead, as
    the reader of the CPU's power only (rapl_helper.adopt)."""
    global _helper, _declined
    if not _acquire():                          # still asking: ends once that is answered
        threading.Thread(target=end, args=(run_follows,), daemon=True, name="one-password-end").start()
        return
    try:
        helper, _helper, _declined = _helper, None, False
    finally:
        _lock.release()
    if helper is not None and not (run_follows and rapl_helper.adopt(helper)):
        helper.stop()
