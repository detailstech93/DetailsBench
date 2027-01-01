"""Which build of 7-Zip a run used: the version it prints itself and, on Linux, the system's package it came from.

Each Linux system builds 7-Zip its own way (Fedora without the assembler code, Arch with it), so the same PC gives
other numbers on each (GEEKOM 2027-01-02: Fedora 26% under CachyOS). Only what was read is said, never a guess."""

import platform
import re
import subprocess
import sys
from typing import Optional

SEVENZIP = re.compile(r"^7-Zip (?:[\[(]\w+[\])] )?(\d+\.\d+)(?: beta)?(?: \((\w+)\))?", re.M)
NOTE = re.compile(r"(?:^|; )7-Zip: ([^;]+)")


def _out(command) -> str:
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def linux_package(path: str, run=_out) -> Optional[str]:
    """"7zip 26.06-1.1": the installed package this file belongs to; None when it belongs to none."""
    name = run(["pacman", "-Qoq", path])
    found = run(["pacman", "-Q", name.split()[0]]) if name else ""
    found = found or run(["rpm", "-qf", "--qf", "%{name} %{version}-%{release}\n", path])
    if not found:
        owner = re.search(r"^([^\s:,]+)(?::\w+)?: /", run(["dpkg-query", "-S", path]), re.M)
        found = run(["dpkg-query", "-W", "-f", "${Package} ${Version}\n", owner.group(1)]) if owner else ""
    return found.splitlines()[0].strip() if found else None


def sevenzip_note(path: str, output: str, system: str = sys.platform, package=linux_package,
                  os_name=lambda: platform.freedesktop_os_release().get("NAME")) -> Optional[str]:
    """"7-Zip: 26.06 (x64), package 7zip 26.06-1.1 from CachyOS Linux" for the run's note; None when unread."""
    m = SEVENZIP.search(output or "")
    if not m:
        return None
    said = "7-Zip: " + m.group(1) + (f" ({m.group(2)})" if m.group(2) else "")
    if system.startswith("linux"):
        found = package(path)
        if found:
            try:
                name = os_name()
            except OSError:
                name = None
            said += f", package {found}" + (f" from {name}" if name else "")
    return said.replace(";", ",")


def build_in(note: Optional[str]) -> Optional[str]:
    """The build a run's note names ("7-Zip 26.06 (x64), package ..."), None when it names none."""
    m = NOTE.search(note or "")
    return f"7-Zip {m.group(1)}" if m else None
