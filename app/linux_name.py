"""The app's own program name on Linux (owner 2026-12-11, KDE input plan): KDE remembers "Always allow" for input by
the name a program gives (KWin xwaylandeiscontext.cpp), and a venv's interpreter is named "python", so the yes covered
every Python program. The app starts itself once more through a link named "detailsbench" next to its interpreter, in
its own .venv (no system change); Linux then names the program after the link, and KDE asks for "detailsbench" only."""

import os
import sys
from pathlib import Path
from typing import Callable, List, Optional

NAME = "detailsbench"
DONE = "DETAILSBENCH_NAMED"         # set before the restart: never a second one


def own_name(argv: List[str], executable: str = sys.executable, platform: str = sys.platform,
             environ: Optional[dict] = None, in_venv: Optional[bool] = None,
             execv: Callable = os.execv) -> bool:
    """Restart through the link when it is not the name yet; False when nothing is done (not Linux, not the app's
    own venv, already named, or the link cannot be made: the app then runs as before)."""
    environ = os.environ if environ is None else environ
    in_venv = (sys.prefix != sys.base_prefix) if in_venv is None else in_venv
    exe = Path(executable)
    if not platform.startswith("linux") or not in_venv or environ.get(DONE) or exe.name == NAME:
        return False
    link = exe.parent / NAME
    try:
        if not link.is_symlink():
            link.symlink_to(exe.name)               # relative: the venv's interpreter in the same folder
        if not os.access(link, os.X_OK):
            return False
    except OSError:
        return False
    environ[DONE] = "1"
    execv(str(link), [str(link)] + list(argv))
    return True
