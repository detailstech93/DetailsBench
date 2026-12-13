"""CPU package power on Linux with one password per run (owner 2026-12-11, every Linux, Intel and AMD).

Since the CVE-2020-8694 fix only root may read the RAPL energy counters (/sys/class/powercap/intel-rapl:N/
energy_uj; AMD CPUs use the same files). Instead of changing their permissions (a udev rule or chmod would undo that
security fix for every program), the app asks once at the start of a run of tests, through the desktop's own
password window (pkexec), to start a tiny reader as root that does one thing: it answers "read this file" for the
RAPL counter files only, and ends when the run ends or the app closes (its input closes).

Safety: the reader is the system's own /usr/bin/python3 (root-owned) with -I and its fixed code as an argument,
never a file the user could change; each path is checked against the RAPL file names and must resolve inside
/sys/devices (no link elsewhere); it reads, never writes. Declined or no pkexec: the run goes on and CPU package
power is not recorded, as before.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
from typing import Optional

PYTHON = "/usr/bin/python3"
CODE = r'''
import json, os, re, sys
ok = re.compile(r"^/sys/class/powercap/intel-rapl:\d+(:\d+)?/(name|energy_uj|max_energy_range_uj|constraint_0_power_limit_uw)$")
print(json.dumps({"ready": True}), flush=True)
for line in sys.stdin:
    path = line.strip()
    real = os.path.realpath(path)
    if not ok.match(path) or not real.startswith("/sys/devices/"):
        print(json.dumps({"error": "refused"}), flush=True)
        continue
    try:
        with open(real) as f:
            print(json.dumps({"text": f.read(64)}), flush=True)
    except OSError as e:
        print(json.dumps({"error": str(e)}), flush=True)
'''


class RaplHelper:
    def __init__(self, popen=subprocess.Popen, which=shutil.which):
        self.popen, self.which = popen, which
        self.proc = None
        self.lock = threading.Lock()

    def start(self) -> Optional[str]:
        """None when the reader runs, else why not."""
        pkexec = self.which("pkexec")
        if not pkexec:
            return "pkexec is not installed"
        if not os.path.exists(PYTHON):
            return f"{PYTHON} is not there"
        try:
            self.proc = self.popen([pkexec, PYTHON, "-I", "-c", CODE], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, text=True, bufsize=1)
            first = self.proc.stdout.readline()     # waits for the password window
        except OSError as e:
            return str(e)
        if not first or not json.loads(first).get("ready"):
            self.stop()
            return "the password was not given"
        return None

    def read_text(self, path: str) -> str:
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                raise PermissionError("the CPU power reader has ended")
            self.proc.stdin.write(path + "\n")
            self.proc.stdin.flush()
            reply = json.loads(self.proc.stdout.readline() or "{}")
        if "text" not in reply:
            raise PermissionError(reply.get("error") or "no reply")
        return reply["text"]

    def stop(self):
        proc, self.proc = self.proc, None
        if proc is None:
            return
        try:
            proc.stdin.close()                      # the reader's loop ends on end of input
            proc.wait(5)
        except (OSError, subprocess.TimeoutExpired, ValueError):
            pass


_session: Optional[RaplHelper] = None
# owner 2026-12-13: a run started from the phone asked for the password at the PC 30 s later, with nobody there.
# Remote mode asks once as it is switched on (the owner is at the PC then) and keeps the reader while it is on;
# declined there: runs do not ask again until Remote is switched off.
_kept = False


def keep(on: bool, running: bool = False) -> Optional[str]:
    """Remote mode on: ask now (once) and keep the reader past each run. Off: stopped now, or by the end of the run
    going on (running), which still reads it."""
    global _kept
    _kept = on
    if on and _session is None and needed():
        return begin()
    if not on and not running:
        end()
    return None


def kept() -> bool:
    return _kept


def needed(platform: str = sys.platform) -> bool:
    """Linux whose RAPL counters exist but are root-only, and this app is not root."""
    if not platform.startswith("linux") or os.geteuid() == 0:
        return False
    from app.telemetry.sources import RaplSource
    ok, why = RaplSource(use_helper=False).available()
    return not ok and "root only" in why


def begin(helper: Optional[RaplHelper] = None) -> Optional[str]:
    global _session
    if _session is not None:
        return None
    helper = helper or RaplHelper()
    why = helper.start()
    if why is None:
        _session = helper
    return why


def current() -> Optional[RaplHelper]:
    return _session


def end(force: bool = False):
    """The run is over (kept while Remote mode is on), or force: the app closes."""
    global _session
    if _kept and not force:
        return
    helper, _session = _session, None
    if helper is not None:
        helper.stop()
