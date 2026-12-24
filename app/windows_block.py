"""Windows' Smart App Control, named where it stops something (GEEKOM, 2026-12-23: Git, numpy, cffi blocked; the app
said "numpy is not installed", so installing again could not help). It blocks unsigned files Microsoft's cloud does
not know. Only read here: the app never changes a protection."""

import importlib.util
import os
from typing import Callable, Optional

POLICY = r"SYSTEM\CurrentControlSet\Control\CI\Policy"
NAME = "Smart App Control"
BLOCKED = 0xC0E90002            # a program ends with this when one of its libraries is blocked ("Bad Image")


def smart_app_control_on() -> bool:
    if os.name != "nt":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, POLICY) as key:
            return winreg.QueryValueEx(key, "VerifiedAndReputablePolicyState")[0] == 1      # 0 off, 2 evaluation
    except OSError:
        return False


def import_problem(module: str, error: BaseException, on: Callable[[], bool] = smart_app_control_on,
                   find: Callable = importlib.util.find_spec) -> str:
    """Why this library did not import: not installed, blocked by Windows, or broken."""
    if find(module) is None:
        return f"{module} is not installed"
    if on():
        return f"Windows ({NAME}) blocks {module}, which this test needs; installing it again does not help"
    lines = [line.strip() for line in str(error).splitlines() if line.strip()]
    return f"{module} is installed but does not load: {(lines[-1] if lines else type(error).__name__)[:200]}"


def exit_text(code: Optional[int]) -> str:
    """"exit code N", and what it means when Windows blocked one of the program's files."""
    if code is not None and code & 0xFFFFFFFF == BLOCKED:
        return f"Windows ({NAME}) blocked one of its files"
    return f"exit code {code}"
