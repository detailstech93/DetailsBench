"""Ends a stuck Windows WMI host (owner 2026-12-02: "Fix and run" before a session).

WmiPrvSE.exe runs WMI providers for the programs that ask; a program can leave one busy for hours (on the owner's
PC 3-4 % of the whole CPU in every run since 2026-11; Intel's own forum ties it to Intel Graphics Software). Ending
it is what Task Manager's End task does, and Windows starts a new one the next time a program asks: on 2026-12-02
the load went with it and the PC's rest fell from ~11.5 % to ~7 %.

The host runs as a Windows service account, so ending it needs administrator rights: one helper is started through
the Windows UAC prompt (app/frames/elevated.py, the person presses Yes), while the person is at the PC, and lives
while the app does. It takes no commands: when the app leaves the file "ask" in its folder it ends only Windows' own
WmiPrvSE.exe (System32\\wbem) using at least REST_LIMIT % of the whole CPU, and writes what it ended to "done.json".
It ends itself when the app closes or leaves the file "stop".
"""

import json
import logging
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import List, Optional

from app.environment.conditions import REST_LIMIT, STUCK_WMI

logger = logging.getLogger(__name__)
MEASURE_SECONDS = 3.0
# owner 2026-12-02 (s169): with Intel Graphics Software running, an ended host was busy again at once (it keeps
# asking): try twice, SETTLE_SECONDS apart, then say what keeps it busy instead of ending it before every test
TRIES = 2
SETTLE_SECONDS = 10.0
ANSWER_SECONDS = 60.0
# owner 2026-12-02 (only this service, and never when the tests run on an Intel graphics card): it keeps WmiPrvSE
# busy while it runs (Intel's forum, staff confirmed; on this PC ending the host helped only with it stopped). The
# helper stops it for a session and starts it again when the run ends, or when the app closes
BUSY_MAKERS = ("IntelGraphicsSoftwareService",)
STOP_SECONDS = 20.0


def _service_status(name: str) -> Optional[str]:
    try:
        import psutil
        return psutil.win_service_get(name).status()
    except Exception:
        return None


def pause_services(run=subprocess.run, status=_service_status, sleep=time.sleep, names=BUSY_MAKERS) -> List[str]:
    """Stop the running ones (sc.exe stop); the names stopped."""
    stopped = []
    for name in names:
        if status(name) != "running":
            continue
        try:
            run(["sc.exe", "stop", name], capture_output=True, timeout=30)
        except Exception as e:
            logger.warning("Could not stop %s: %s", name, e)
            continue
        waited = 0.0
        while status(name) != "stopped" and waited < STOP_SECONDS:
            sleep(0.5)
            waited += 0.5
        if status(name) == "stopped":
            stopped.append(name)
        else:
            logger.warning("%s did not stop", name)
    return stopped


def resume_services(names, run=subprocess.run) -> List[str]:
    started = []
    for name in names:
        try:
            run(["sc.exe", "start", name], capture_output=True, timeout=30)
            started.append(name)
        except Exception as e:
            logger.warning("Could not start %s again: %s", name, e)
    return started


def _wmi_path() -> str:
    return os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "wbem", STUCK_WMI).lower()


def busy_hosts(ps=None, sleep=time.sleep, path: Optional[str] = None) -> List[dict]:
    """Windows' own WMI hosts using at least REST_LIMIT % of the whole CPU over MEASURE_SECONDS."""
    if ps is None:
        import psutil as ps
    path = path or _wmi_path()
    hosts = []
    for p in ps.process_iter(["name"]):
        try:
            if (p.info.get("name") or "").lower() == STUCK_WMI.lower() and (p.exe() or "").lower() == path:
                p.cpu_percent(None)
                hosts.append(p)
        except Exception:
            pass
    if not hosts:
        return []
    sleep(MEASURE_SECONDS)
    cores = max(1, ps.cpu_count() or 1)
    out = []
    for p in hosts:
        try:
            share = p.cpu_percent(None) / cores
        except Exception:
            continue
        if share >= REST_LIMIT:
            out.append({"pid": p.pid, "share": round(share, 1), "process": p})
    return out


def end_busy(ps=None, sleep=time.sleep, path: Optional[str] = None) -> List[dict]:
    """End the busy WMI hosts; [{"pid", "share"}] of those ended."""
    ended = []
    for host in busy_hosts(ps, sleep, path):
        try:
            host["process"].terminate()
            ended.append({"pid": host["pid"], "share": host["share"]})
        except Exception as e:
            logger.warning("Could not end WmiPrvSE.exe %s: %s", host["pid"], e)
    return ended


def end_and_check(ps=None, sleep=time.sleep, path: Optional[str] = None) -> dict:
    """End the busy hosts, wait SETTLE_SECONDS and look again, at most TRIES times: {"ended": [{"pid", "share"}],
    "tries": n, "back": a host was busy again after the last try}."""
    ended, back, tries = [], False, 0
    for tries in range(1, TRIES + 1):
        now = end_busy(ps, sleep, path)
        if not now:
            return {"ended": ended, "tries": tries - 1, "back": False}
        ended += now
        sleep(SETTLE_SECONDS)
        back = bool(busy_hosts(ps, sleep, path))
        if not back:
            break
    return {"ended": ended, "tries": tries, "back": back}


def serve(app_pid: int, folder: Path, ps=None, sleep=time.sleep, every: float = 0.5,
          pause=None, resume=None) -> None:
    """The elevated helper: answers each "ask" until the app closes or leaves "stop". The ask's text is one of three
    fixed words: "" ends a busy WMI host, "pause" stops BUSY_MAKERS, "resume" starts again what it stopped (also
    done when it ends)."""
    if ps is None:
        import psutil as ps
    pause, resume = pause or pause_services, resume or resume_services
    ask, done, stop = folder / "ask", folder / "done.json", folder / "stop"
    paused: List[str] = []
    try:
        while ps.pid_exists(app_pid) and not stop.exists():
            if ask.exists():
                try:
                    what = ask.read_text(encoding="utf-8").strip()
                    ask.unlink()
                except OSError:
                    what = ""
                if what == "pause":
                    paused += [n for n in pause() if n not in paused]
                    result = {"paused": paused}
                elif what == "resume":
                    result = {"resumed": resume(paused)}
                    paused = []
                else:
                    result = end_and_check(ps, sleep)
                tmp = folder / "done.tmp"
                tmp.write_text(json.dumps(result), encoding="utf-8")
                os.replace(tmp, done)
            sleep(every)
    finally:
        if paused:
            resume(paused)


class Fixer:
    """The app's side: start() asks for administrator rights once (the UAC prompt); fix() has the helper end a busy
    WMI host and returns what it ended, None when the helper does not run."""

    def __init__(self, folder: Optional[Path] = None, launch=None, clock=time.monotonic, sleep=None):
        if folder is None:
            from app.paths import get_data_dir
            folder = get_data_dir() / "wmi_fix"
        if sleep is None:
            from app.environment.conditions import wait as sleep     # the window keeps drawing while it waits
        self.folder, self.launch, self.clock, self.sleep = Path(folder), launch, clock, sleep
        self._thread: Optional[threading.Thread] = None
        self._started = threading.Event()
        self.outcome = None                 # the helper's end (app/frames/elevated.ElevatedOutcome)
        self.wanted = False                 # this session's person chose "Fix and run": fix before each test too
        self.gave_up = False                # it came back after TRIES tries: not tried again in this session
        self.paused: List[str] = []         # BUSY_MAKERS the helper stopped for this run
        self.pause_checked = False          # this session's pause was decided (once per session)

    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive() and self._started.is_set()

    def start(self, wait_seconds: float = 120.0) -> bool:
        """True when the helper runs (the person pressed Yes on the UAC prompt)."""
        if self.running():
            return True
        if sys.platform != "win32" and self.launch is None:
            return False
        self.folder.mkdir(parents=True, exist_ok=True)
        for name in ("ask", "done.json", "stop"):
            try:
                (self.folder / name).unlink()
            except OSError:
                pass
        self._started.clear()
        launch = self.launch
        if launch is None:
            from app.frames.elevated import run_elevated
            launch = run_elevated
        root = str(Path(__file__).resolve().parents[2])
        args = ["-m", "app.environment.wmi_fix", "--serve", str(os.getpid()), str(self.folder)]

        def run():
            self.outcome = launch(sys.executable, args, root, 7 * 24 * 3600.0, show=0,
                                  on_started=self._started.set)
            logger.info("WMI fix helper ended: %s", self.outcome)
        self._thread = threading.Thread(target=run, name="pcbm-wmi-fix", daemon=True)
        self._thread.start()
        end = self.clock() + wait_seconds
        while self.clock() < end and self._thread.is_alive() and not self._started.is_set():
            self.sleep(0.1)
        return self.running()

    def fix(self) -> Optional[dict]:
        return self.command("")

    def command(self, what: str) -> Optional[dict]:
        if not self.running():
            return None
        done = self.folder / "done.json"
        try:
            done.unlink()
        except OSError:
            pass
        (self.folder / "ask").write_text(what, encoding="utf-8")
        end = self.clock() + ANSWER_SECONDS
        while self.clock() < end:
            if done.exists():
                try:
                    return json.loads(done.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
            self.sleep(0.2)
        return None


_FIXER: Optional[Fixer] = None        # one helper for the app, made on first use


def fixer() -> Fixer:
    global _FIXER
    if _FIXER is None:
        _FIXER = Fixer()
    return _FIXER


FIX_CHOICE = "fix"


def offer(now: Optional[dict], platform: str = sys.platform) -> bool:
    """Show "Fix and run" before a session: Windows, and the rest check saw a busy WMI host."""
    programs = (now or {}).get("other_cpu_idle_programs") or {}
    return platform == "win32" and programs.get(STUCK_WMI, 0.0) >= REST_LIMIT


def fix_now(now: dict, measure=None) -> str:
    """The person pressed "Fix and run": start the helper (UAC), end the busy host, measure the rest again and keep
    the new rest in `now` (the session's runs are measured against it); what happened, for the status line."""
    from app.environment import conditions
    f = fixer()
    f.wanted = True
    if not f.start():
        text = "The fix needs administrator rights (the Windows prompt was declined); running without it."
        now.setdefault("items", []).append(conditions._item(
            "Stuck WMI host", "not ended: the Windows administrator prompt was declined", False,
            "end WmiPrvSE.exe in Task Manager, or update / remove the program that leaves it busy"))
        return text
    paused = pause_once(f)
    if paused:
        now.setdefault("items", []).append(conditions._item("Intel Graphics Software", paused, True))
    result = f.fix()
    if not result or not result.get("ended"):
        return _join(paused, f"No busy {STUCK_WMI} now; one that gets stuck is ended before each test.")
    said = describe(result)
    if result.get("back"):
        f.gave_up = True
        now.setdefault("items", []).append(conditions._item("Stuck WMI host", said, False, BACK_ADVICE))
        return _join(paused, said)
    before = now.get("other_cpu_idle")
    after = (measure or (lambda: conditions.other_rest(reads=10)))()
    items = [i for i in now.get("items", []) if i.get("name") != "Other programs at rest"]
    if after:
        now["other_cpu_idle"], now["other_cpu_idle_programs"] = after[0], after[1]
        items.append(conditions.rest_item(*after))
    text = (said[0].upper() + said[1:] + "; other programs at rest "
            + (f"{before:.1f}% -> {after[0]:.1f}%" if before is not None and after else "measured again"))
    items.append(conditions._item("Stuck WMI host", text, True))
    now["items"] = items
    return _join(paused, text)


def _join(*parts: str) -> str:
    text = "; ".join(p for p in parts if p)
    return text[:1].upper() + text[1:]


def tests_on_intel_gpu(names=None) -> bool:
    """Every graphics card of the PC is Intel's (integrated or Arc): its tests run on one (unknown: so too)."""
    if names is None:
        from app.system_info import get_gpu_names
        names = get_gpu_names()
    return not names or all("intel" in n.lower() for n in names)


def pause_once(f: "Fixer", intel=None) -> str:
    """Once a session: stop BUSY_MAKERS unless the tests run on an Intel graphics card; the line for the report."""
    if f.pause_checked or not f.running():
        return ""
    f.pause_checked = True
    if f.paused:
        return ""
    if (intel or tests_on_intel_gpu)():
        return ("Intel Graphics Software left running: the tests run on an Intel graphics card (it keeps "
                f"{STUCK_WMI} busy, about 4% of the CPU)")
    result = f.command("pause") or {}
    f.paused = list(result.get("paused") or [])
    return ("Intel Graphics Software's service stopped for the run (it keeps " + STUCK_WMI + " busy); it is started "
            "again when the run ends") if f.paused else ""


def after_run(line_done: bool) -> None:
    """A run ended (the Tests screen): with no test left in line, start again what the helper stopped."""
    f = _FIXER
    if f is None or not line_done:
        return
    f.pause_checked = False
    if f.paused:
        result = f.command("resume")
        logger.info("Started again after the run: %s", (result or {}).get("resumed", f.paused))
        f.paused = []


def ask_start(parent, title: str, text: str, now: Optional[dict], ask_plain, platform: str = sys.platform) -> bool:
    """The question before a session started at the PC (owner 2026-12-02: always, also when nothing is busy yet, so
    the choice is made while the person is there): on Windows "Fix and run" when the rest check saw a busy WMI host,
    else "Run, fix if needed"; elsewhere the panel's own Yes / No (ask_plain)."""
    fixer().wanted = fixer().gave_up = fixer().pause_checked = False
    if platform != "win32":
        return ask_plain(text)
    from app.ui.long_question import ask_buttons
    fix = "Fix and run" if offer(now, platform) else "Run, fix if needed"
    text += (f"\n\n{fix}: Windows asks once for administrator rights; then a {STUCK_WMI} (Windows' WMI host) "
             f"busy at rest, above {REST_LIMIT:g}% of the CPU, is ended now and before each test.")
    choice = ask_buttons(parent, title, text, [(fix, FIX_CHOICE), ("Run", True), ("Cancel", False)], default=2)
    if choice == FIX_CHOICE:
        said = fix_now(now)
        logger.info(said)
        if hasattr(parent, "status_label"):
            parent.status_label.setText(said)
    return bool(choice)


def choose_remote(fix: bool) -> str:
    """A start from the phone: the page's "fix" box. Nobody may be at the PC, so the Windows prompt is not waited
    for: the fix works once someone presses Yes there (or at once when an earlier start already did)."""
    f = fixer()
    f.wanted, f.gave_up, f.pause_checked = bool(fix), False, False
    if not fix or f.running():
        return ""
    from app.elevation import is_elevated       # the app runs as administrator: Windows does not ask again
    if not f.start(wait_seconds=10.0 if is_elevated() else 0.0):
        return (f" Fixing a stuck {STUCK_WMI} needs Windows' administrator prompt at the PC; until Yes is pressed "
                "there, nothing is fixed.")
    return ""


def before_test(cool, stop, say) -> str:
    """The step before each test: the cooling wait, then (when chosen) the WMI fix; the run's "Before it" note."""
    cooled = cool(stop, say)
    fixed = fix_before_test()
    if fixed:
        say(fixed[0].upper() + fixed[1:])
    return "; ".join(p for p in (cooled, fixed) if p)


def fix_before_test() -> str:
    """Between tests, when the person chose "Fix and run": end a busy WMI host; the line for the run's note."""
    f = fixer()
    if not f.wanted or not f.running():
        return ""
    paused = pause_once(f)                  # a start from the phone: its first test
    if f.gave_up:
        return paused
    result = f.fix()
    if not result or not result.get("ended"):
        return paused
    if result.get("back"):
        f.gave_up = True
    return "; ".join(p for p in (paused, describe(result)) if p)


BACK_ADVICE = "close Intel Graphics Software or stop its service (IntelGraphicsSoftwareService), then run again"


def describe(result: dict) -> str:
    """One line for the report: what the fix ended and whether it stayed away."""
    shares = ", ".join(f"{e['share']:.1f}%" for e in result["ended"])
    tries = result.get("tries", 1)
    if result.get("back"):
        return (f"{STUCK_WMI} came back after {tries} tries ({shares} of the CPU): a program keeps it busy (often "
                "Intel Graphics Software); close it or stop its service. Not tried again in this session")
    return f"ended a stuck {STUCK_WMI} ({shares} of the CPU" + (f", {tries} tries)" if tries > 1 else ")")


if __name__ == "__main__" and len(sys.argv) == 4 and sys.argv[1] == "--serve":
    logging.basicConfig(level=logging.INFO)
    serve(int(sys.argv[2]), Path(sys.argv[3]))
