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

This PC > Read power (owner 2026-12-24): the same reader, started by the user before any test for the live tiles, and
kept until the app closes, so the runs after it do not ask again (hold()).

Remote mode (owner 2026-12-13): started once as Remote is switched on, the same helper also runs the app's own
installs from the phone, no prompt at the PC. Only the system's package manager (root-owned, in /usr/bin or
/usr/sbin: dnf, apt-get, zypper, pacman), only the app's install forms, only package names from the app's own list
fixed on its command line at start (allowed_packages). Anything else is refused and asks with pkexec as before.
A line of installs at the PC uses one of its own (owner 2026-12-23, app/install/one_password.py): also HandBrake's
Flatpak from Flathub, and Google Chrome's downloaded package, only when the helper's own copy of it has the SHA-256
fixed on its command line.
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
# The password window shows this command's first 38 and last 37 characters (polkit's pkexec.c, cmdline_short): they
# are words, not code (owner, 2027-01-02, CachyOS: "python3 -I -c import hashlib ... flush=True) [] {}").
READS, INSTALLS = "reads the CPU power, changes nothing.", "installs only the tests' own programs"
CODE = r'''# DetailsBench
import hashlib, json, os, re, shutil, stat, subprocess, sys, tempfile
ok = re.compile(r"^/sys/class/powercap/intel-rapl:\d+(:\d+)?/(name|energy_uj|max_energy_range_uj|constraint_0_power_limit_uw)$")
allow = set(json.loads(sys.argv[1])) if len(sys.argv) > 1 else set()
files = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
name_ok = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
FORMS = {"dnf": [["install", "-y"]], "apt-get": [["update"], ["install", "-y"]],
         "pacman": [["-S", "--noconfirm", "--needed"]], "zypper": [["--non-interactive", "install"]],
         "flatpak": [["install", "-y", "--noninteractive", "flathub"]]}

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
        return bool(names) and all((name_ok.match(n) and n in allow) or n in files for n in names)
    return False

def own_copy(path, folder):
    # read once into a folder only root writes, so what is checked is what is installed
    source = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(source, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            return None
        copy, digest = os.path.join(folder, os.path.basename(path)), hashlib.sha256()
        with open(copy, "wb") as out:
            for block in iter(lambda: f.read(1 << 20), b""):
                digest.update(block)
                out.write(block)
    return copy if digest.hexdigest() == files[path] else None

print(json.dumps({"ready": True}), flush=True)
for line in sys.stdin:
    if line.startswith("{"):
        asked = json.loads(line)
        if asked.get("lock"):                       # the installs are over: from here it only reads, for good
            allow.clear()
            files.clear()
            print(json.dumps({"locked": True}), flush=True)
            continue
        argv = asked.get("run") or []
        if not install_ok(argv):
            print(json.dumps({"error": "refused"}), flush=True)
            continue
        folder = None
        try:
            if any(a in files for a in argv):
                folder = tempfile.mkdtemp(prefix="detailsbench-", dir="/var/tmp")
                os.chmod(folder, 0o755)             # apt reads the file as its own user
                argv = [own_copy(a, folder) if a in files else a for a in argv]
                if None in argv:
                    print(json.dumps({"error": "refused"}), flush=True)
                    continue
            done = subprocess.run(argv, capture_output=True, text=True, timeout=1800)
            print(json.dumps({"code": done.returncode, "out": done.stdout[-4000:], "err": done.stderr[-4000:]}),
                  flush=True)
        except (OSError, subprocess.TimeoutExpired) as e:
            print(json.dumps({"error": str(e)}), flush=True)
        finally:
            if folder:
                shutil.rmtree(folder, ignore_errors=True)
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


NOT_GIVEN = "the password was not given"


class RaplHelper:
    def __init__(self, popen=subprocess.Popen, which=shutil.which, allow=(), files=None):
        self.popen, self.which = popen, which
        self.allow = sorted(allow)              # package names it may install (Remote mode, a line of installs); none for a run
        self.files = dict(files or {})          # {path: SHA-256} of downloaded packages it may install
        self.proc = None
        self.lock = threading.Lock()

    def start(self) -> Optional[str]:
        """None when the reader runs, else why not."""
        pkexec = self.which("pkexec")
        prefix = [pkexec]
        if not pkexec:
            if not self.allow:
                return "pkexec is not installed"
            from app.install.linux_admin import admin_prefix    # installs: sudo with the app's password window
            prefix, why = admin_prefix(self.which)
            if why:
                return why
        if not os.path.exists(PYTHON):
            return f"{PYTHON} is not there"
        try:
            self.proc = self.popen([*prefix, PYTHON, "-I", "-c", CODE, json.dumps(self.allow), json.dumps(self.files),
                                    INSTALLS if self.allow or self.files else READS],
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, text=True, bufsize=1)
            first = self.proc.stdout.readline()     # waits for the password window
        except OSError as e:
            return str(e)
        if not first or not json.loads(first).get("ready"):
            self.stop()
            return NOT_GIVEN
        return None

    def give_up(self):
        """Nobody answered the password window: close it (start() then says it was not given)."""
        try:
            if self.proc is not None:
                self.proc.kill()
        except OSError:
            pass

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

    def lock_down(self) -> bool:
        """The installs are over: its root side forgets every package and file it may install and cannot get them
        back, so what is left is the reader a run starts (owner 2026-12-24: one password for the installs and the run
        after them). False: it did not say so, end it."""
        try:
            with self.lock:
                if self.proc is None or self.proc.poll() is not None:
                    return False
                self.proc.stdin.write(json.dumps({"lock": True}) + "\n")
                self.proc.stdin.flush()
                locked = json.loads(self.proc.stdout.readline() or "{}").get("locked") is True
        except (OSError, ValueError):
            return False
        if locked:
            self.allow, self.files = [], {}
        return locked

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
_held = False               # started by This PC's Read power: kept until the app closes
_older = []                 # readers a wider one took over from: the live tiles may still read through them


def allowed_packages() -> set:
    """Every package name the app itself installs on Linux (any distribution): the only names the Remote helper may
    install (owner 2026-12-13, vault "Plan - Remote root helper for installs")."""
    from data.installers import HANDBRAKE_CLI, INSTALLERS
    from app.install.chrome_linux import ARCH_NEEDS
    from app.pro.handbrake import FLATPAK_ID
    from app.pro.passmark import NCURSES5_PACKAGES
    from app.pro.opencl import INTEL_PACKAGES, MESA_PACKAGES, ROCM_PACKAGES, card_maker, packages
    from app.pro.linux_gl import WAYLAND_BUILDS
    from app.ui.run_all import LIBATOMIC
    names = {"mangohud", *ARCH_NEEDS, *NCURSES5_PACKAGES.values(), *MESA_PACKAGES.values(),
             *(p for names in (*INTEL_PACKAGES.values(), *ROCM_PACKAGES.values()) for p in names), *WAYLAND_BUILDS.values(),
             *LIBATOMIC.values(), *HANDBRAKE_CLI["linux"].values(), FLATPAK_ID, "flatpak"}
    if card_maker() == "nvidia":            # its name carries the running driver's version
        from app.install.plans import this_host
        names.update(packages(this_host().family, "nvidia"))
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
    return all(argv[0].endswith("pkexec") and only_packages(argv[1:], helper.allow) for argv in commands)


def only_packages(rest, allow) -> bool:
    """`rest` (a command without its pkexec or sudo): the package manager with names from `allow` only?"""
    if len(rest) < 2 or os.path.basename(rest[0]) not in ("dnf", "apt-get", "zypper", "pacman"):
        return False
    return {a for a in rest[1:] if not a.startswith("-") and a not in ("install", "update")} <= set(allow)


def wanted(platform: str = sys.platform) -> bool:
    """Remote mode: the helper also installs the app's packages, so any Linux user that is not root wants it."""
    return platform.startswith("linux") and os.geteuid() != 0


def keep(on: bool, running: bool = False) -> Optional[str]:
    """Remote mode on: ask now (once) and keep the helper past each run: CPU power and the app's own installs from
    the phone. Off: stopped now, or by the end of the run going on (running), which still reads it."""
    global _kept, _session
    _kept = on
    if on and _held and _session is not None and not _session.allow:
        reader, _session = _session, None       # This PC's reader installs nothing: Remote needs one that may
        why = begin(RaplHelper(allow=allowed_packages()))
        if why:
            _session = reader
        else:
            _older.append(reader)
        return why
    if on and _session is None and wanted():
        return begin(RaplHelper(allow=allowed_packages()))
    if not on and not running:
        end()
    return None


def hold() -> Optional[str]:
    """This PC's Read power: ask now and keep the reader until the app closes. None when it reads, else why not."""
    global _held
    why = begin() if current() is None else None
    if why is None:
        _held = True
    return why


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
    if QCoreApplication.instance() is None or threading.current_thread() is not threading.main_thread():
        return fn()                         # a worker: no window waits for it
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


def adopt(helper: RaplHelper) -> bool:
    """The installs' helper, locked down, reads the CPU's power in the run that follows. False: that run has or needs
    none (end it)."""
    global _session
    if _session is not None or _asking or not needed() or not helper.lock_down():
        return False
    _session = helper
    return True


def current() -> Optional[RaplHelper]:
    global _session
    proc = getattr(_session, "proc", None)
    if proc is not None and proc.poll() is not None:
        _session = None                     # it ended by itself: the next run asks again
    return _session


def end(force: bool = False):
    """The run is over (kept while Remote mode is on), or force: the app closes."""
    global _session, _held
    if _kept and not force:
        return
    if _held and not force and _session is not None and (not _session.allow or _session.lock_down()):
        return                              # Remote's helper stays as a reader only
    _held = False
    while _older:
        _older.pop().stop()
    helper, _session = _session, None
    if helper is not None:
        helper.stop()
