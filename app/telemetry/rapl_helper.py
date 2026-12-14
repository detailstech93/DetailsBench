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

Remote mode (owner 2026-12-13): started once as Remote is switched on, the same helper also runs the app's own
installs from the phone, no prompt at the PC. Only the system's package manager (root-owned, in /usr/bin or
/usr/sbin: dnf, apt-get, zypper, pacman), only the app's install forms, only package names from the app's own list
fixed on its command line at start (allowed_packages). Anything else is refused and asks with pkexec as before.
Running the whole app as root was ruled out (Wayland refuses root GUI clients; vault Log 2026-12-13).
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
import json, os, re, stat, subprocess, sys
ok = re.compile(r"^/sys/class/powercap/intel-rapl:\d+(:\d+)?/(name|energy_uj|max_energy_range_uj|constraint_0_power_limit_uw)$")
allow = set(json.loads(sys.argv[1])) if len(sys.argv) > 1 else set()
name_ok = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
FORMS = {"dnf": [["install", "-y"]], "apt-get": [["update"], ["install", "-y"]],
         "pacman": [["-S", "--noconfirm", "--needed"]], "zypper": [["--non-interactive", "install"]]}

def install_ok(argv):
    if not argv or not os.path.isabs(argv[0]):
        return False
    real = os.path.realpath(argv[0])
    try:
        st = os.stat(real)
    except OSError:
        return False
    if (os.path.dirname(real) not in ("/usr/bin", "/usr/sbin", "/bin", "/sbin") or st.st_uid != 0
            or st.st_mode & (stat.S_IWGRP | stat.S_IWOTH) or os.path.basename(argv[0]) not in FORMS):
        return False
    for form in FORMS[os.path.basename(argv[0])]:
        rest = argv[1:]
        if rest[:len(form)] != form:
            continue
        names = rest[len(form):]
        if form == ["update"]:
            return not names
        return bool(names) and all(name_ok.match(n) and n in allow for n in names)
    return False

print(json.dumps({"ready": True}), flush=True)
for line in sys.stdin:
    if line.startswith("{"):
        argv = json.loads(line).get("run") or []
        if not install_ok(argv):
            print(json.dumps({"error": "refused"}), flush=True)
            continue
        try:
            done = subprocess.run(argv, capture_output=True, text=True, timeout=1800)
            print(json.dumps({"code": done.returncode, "out": done.stdout[-4000:], "err": done.stderr[-4000:]}),
                  flush=True)
        except (OSError, subprocess.TimeoutExpired) as e:
            print(json.dumps({"error": str(e)}), flush=True)
        continue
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
    def __init__(self, popen=subprocess.Popen, which=shutil.which, allow=()):
        self.popen, self.which = popen, which
        self.allow = sorted(allow)              # package names it may install (Remote mode); none for a run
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
            self.proc = self.popen([pkexec, PYTHON, "-I", "-c", CODE, json.dumps(self.allow)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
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

    def run_root(self, argv):
        """An install command the helper may run (its own check: the package manager, the app's install form, the
        app's own package names), as subprocess.CompletedProcess; None when refused or ended: ask as before.
        shortcut: power readings wait while an install runs (installs and runs rarely overlap); a second channel
        if they ever must."""
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                return None
            self.proc.stdin.write(json.dumps({"run": list(argv)}) + "\n")
            self.proc.stdin.flush()
            reply = json.loads(self.proc.stdout.readline() or "{}")
        if "code" not in reply:
            return None
        return subprocess.CompletedProcess(argv, reply["code"], reply.get("out", ""), reply.get("err", ""))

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


def allowed_packages() -> set:
    """Every package name the app itself installs on Linux (any distribution): the only names the Remote helper may
    install (owner 2026-12-13, vault "Plan - Remote root helper for installs")."""
    from data.installers import INSTALLERS
    from app.pro.passmark import NCURSES5_PACKAGES
    from app.pro.geekbench import OPENCL_PACKAGES
    from app.pro.linux_gl import WAYLAND_BUILDS
    from app.ui.run_all import LIBATOMIC
    names = {"mangohud", *NCURSES5_PACKAGES.values(), *OPENCL_PACKAGES.values(), *WAYLAND_BUILDS.values(),
             *LIBATOMIC.values()}
    for entry in INSTALLERS.values():
        linux = entry.get("linux") if isinstance(entry, dict) else None
        if isinstance(linux, dict):
            names.update(v for v in (linux.get("packages") or {}).values() if isinstance(v, str))
    return names


def no_password(commands) -> bool:
    """True when the Remote helper will run every one of these install commands itself, so no prompt comes at the PC
    (for the texts; the helper still checks each command on its own side)."""
    helper = _session
    if helper is None or not helper.allow or not commands:
        return False
    for argv in commands:
        if len(argv) < 3 or not argv[0].endswith("pkexec") or os.path.basename(argv[1]) not in (
                "dnf", "apt-get", "zypper", "pacman"):
            return False
        names = [a for a in argv[2:] if not a.startswith("-") and a not in ("install", "update")]
        if not set(names) <= set(helper.allow):
            return False
    return True


def wanted(platform: str = sys.platform) -> bool:
    """Remote mode: the helper also installs the app's packages, so any Linux user that is not root wants it."""
    return platform.startswith("linux") and os.geteuid() != 0


def keep(on: bool, running: bool = False) -> Optional[str]:
    """Remote mode on: ask now (once) and keep the helper past each run: CPU power and the app's own installs from
    the phone. Off: stopped now, or by the end of the run going on (running), which still reads it."""
    global _kept
    _kept = on
    if on and _session is None and wanted():
        return begin(RaplHelper(allow=allowed_packages()))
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


def responsive(fn):
    """fn() in a thread while a Qt window keeps answering: the password window can stay open long, and GNOME calls a
    window that does not answer for ~5 s "not responding" (owner 2026-12-14: a Python error-like window at each
    run's password). Without a Qt application it just calls fn."""
    try:
        from PySide6.QtCore import QCoreApplication, QEventLoop
    except ImportError:
        return fn()
    if QCoreApplication.instance() is None:
        return fn()
    import threading
    out = {}

    def call():
        try:
            out["value"] = fn()
        except BaseException as e:          # raised again on the window's thread
            out["error"] = e
    worker = threading.Thread(target=call, daemon=True)
    worker.start()
    while worker.is_alive():
        QCoreApplication.processEvents(QEventLoop.AllEvents, 50)
        worker.join(0.05)
    if "error" in out:
        raise out["error"]
    return out.get("value")


_asking = False


def begin(helper: Optional[RaplHelper] = None) -> Optional[str]:
    global _session
    if _session is not None:
        return None
    helper = helper or RaplHelper()
    global _asking
    if _asking:                             # the window answers clicks while the password waits: never ask twice
        return "the password is already being asked"
    _asking = True
    try:
        why = responsive(helper.start)
    finally:
        _asking = False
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
