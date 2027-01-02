"""Remote start in the app (plan Phase D): the window that switches the server on and off, and the answers the page
gets (app/remote/server.py). Every answer is made on the Qt thread (MainThread), as if the owner had pressed the
buttons on the Tests screen; nothing on the PC waits for a click when the page starts a run:
- every test for this PC that the app runs by itself is listed on the page (tests run by hand, a typed score or a
  Steam game played by hand, are not shown: owner, 2026-10-21); the ones that cannot start from there are shown with
  the reason and cannot be ticked (a license still to accept, not installed); llama-benchy's settings (model,
  depths, MTP, ...) are chosen on the page, from LM Studio's own list of models;
- tests that ask Windows for administrator rights (PassMark: once per run; game benchmarks: PresentMon at each run)
  can be started, with a warning: the UAC prompt shows on the PC and someone must press Yes there;
- the counts come from the page, game tests use the game preset chosen last on the PC, a stress test its last
  length;
- the start question is answered by the page's Start button (its text is kept in the log);
- LibreHardwareMonitor is used only when it already runs (otherwise the run goes ahead without CPU sensors; its
  question would wait at the PC);
- the page follows the run: the test and run going on now, each test's state and scores so far, the time gone and
  left, and the report when it is written (shown on the page, with the earlier reports of the reports folder);
- a missing test with a one-click install (a vendor zip, an LM Studio model, winget, Linux's package manager:
  its password is still typed at the PC) can be installed from the page, one or several at once ("Install
  several", the PC's Install selected): the page shows the same question the PC asks, and the owner's Install
  there is the answer (app/ui/install_flow.py, app/ui/run_all.py); a license can be read and accepted there too.
"""

import logging
import re
import sys
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import QObject, QThread, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QFont, QGuiApplication
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel,
                               QLayout, QPushButton, QSpinBox, QVBoxLayout)

from app.automation.runner import SKIPPED_BY_USER
from app.catalog import GROUPS, TestEntry
from app.remote import server as remote
from app.ui.tests_page import SCANNING_TEXT, elapsed_text, progress_percent, test_place

logger = logging.getLogger(__name__)

SETTINGS_KEY = "remote_start"          # settings.json: {"port": ..., "local_only": ..., "phone": ...}; never "on"
GROUP_TITLES = dict(GROUPS)
# a report in the reports folder, or in one run's folder there (app/report_set.py): "<run folder>/<name>.html"
REPORT_NAME = re.compile(r"^(?:[\w\-. ]{1,100}/)?[\w\-. ]{1,200}\.html$")
MAX_REPORTS = 15
TITLE = re.compile(r"<title>(?:Benchmark report: )?(.*?)</title>", re.S)


LONG_CHOICES = ("Go on", "Skip")      # the long test's question on the phone page


def report_title(path: Path) -> str:
    """What a report is about (the tests, from its <title>), for the page's list; "" when unreadable."""
    import html
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            head = f.read(8192)
    except OSError:
        return ""
    m = TITLE.search(head)
    return html.unescape(m.group(1)).strip()[:160] if m else ""


def tests_key(entries: List[TestEntry]) -> str:
    """Changes when a test is installed, removed or its license accepted: the page then reads the tests again."""
    import zlib
    parts = []
    for e in entries:
        lic = getattr(e.ref, "license", None)
        parts.append(f"{e.id}:{e.state}:{bool(lic) and bool(e.ref.license_ok())}")
    return format(zlib.crc32("|".join(parts).encode("utf-8")), "08x")
ADMIN_WARNING = ("Windows asks once for administrator rights at the start, on the PC: someone must press Yes there "
                 "(No: each such test asks for itself).")
GAME_WARNING = ("A game: it opens on the PC's screen, and Windows asks for administrator rights on the PC at each "
                "run (frame capture): someone must press Yes there.")

GREEN, GREY = "#2e7d32", "#616161"
_SWITCH = ("QPushButton {{ background: {0}; color: white; font-size: 15px; font-weight: bold; border: 3px solid {3}; "
           "border-radius: 8px; padding: 10px 18px; }} QPushButton:hover {{ background: {1}; }} "
           "QPushButton:pressed {{ background: {2}; padding-top: 13px; padding-bottom: 7px; }}")
SWITCH_ON = _SWITCH.format(GREEN, "#388e3c", "#1b5e20", GREEN)
SWITCH_OFF = _SWITCH.format(GREY, "#757575", "#424242", GREY)
SWITCH_FLASH = 450                     # ms the switch glows after a click: the click was taken
SWITCH_ON_FLASH = _SWITCH.format(GREEN, "#388e3c", "#1b5e20", "#b9f6ca")
SWITCH_OFF_FLASH = _SWITCH.format(GREY, "#757575", "#424242", "#e0e0e0")
PILL = "QLabel {{ background: {0}; color: white; font-weight: bold; border-radius: 10px; padding: 3px 12px; }}"
CARD = "QFrame#card { border: 1px solid #c8ced8; border-radius: 8px; }"
BUTTON = "QPushButton { padding: 6px 14px; }"


class MainThread(QObject):
    """Runs a function on the Qt thread for the server's threads and waits for its answer."""
    call = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.call.connect(self._run)

    @Slot(object)
    def _run(self, job):
        job()

    def run(self, fn: Callable, timeout: float = 20.0):
        if QThread.currentThread() is self.thread():
            return fn()
        box, done = {}, threading.Event()

        def job():
            try:
                box["value"] = fn()
            except Exception as e:
                box["error"] = e
            finally:
                done.set()
        self.call.emit(job)
        if not done.wait(timeout):
            raise TimeoutError("the app on the PC is busy")
        if "error" in box:
            raise box["error"]
        return box["value"]


def remote_listing(entries: List[TestEntry], platform: str = sys.platform,
                   elevated: Optional[bool] = None) -> List[Tuple[TestEntry, str, str]]:
    """Every test for this PC that the app runs by itself as (entry, why it cannot start from the page or "", a
    warning or ""), in the order of the Tests screen's groups. Tests run by hand (score typed, game played) are left
    out. No administrator warning while the app runs as administrator (nothing asks then)."""
    from app import elevation
    from app.catalog import AUTOMATIC
    from app.ui.run_tests import game_of
    asks = platform == "win32" and not (elevation.is_elevated(platform) if elevated is None else elevated)
    out = []
    for e in entries:
        if not e.compatible:
            continue                            # not for this PC at all
        # a Steam built-in benchmark the app walks itself is shown too (owner, 2026-11-13: only Cyberpunk was)
        steam_auto = e.source == "steam" and e.mode == AUTOMATIC and game_of(e) is not None
        if e.waits_for_typed_score() or (e.source != "workload" and not steam_auto):
            continue                            # run by hand at the PC: not shown on the phone (owner, 2026-10-21)
        ref, why, warning = e.ref, "", ""
        if e.hung and e.refused:
            why = f"{e.refused}. Try it again at the PC."
        elif e.refused:
            why = f"Not supported on this PC: {e.refused}"
        elif not e.can_run():
            why = f"Not ready on the PC: {e.state_reason or e.state}"[:160]
        elif getattr(ref, "license", None) and not ref.license_ok():
            why = "Its license agreement is not accepted yet: read it with Accept license."
        elif asks and game_of(e) is not None:
            warning = GAME_WARNING
        elif asks and getattr(ref, "needs_admin", False):
            warning = ADMIN_WARNING
        out.append((e, why, warning))
    order = {g: i for i, (g, _) in enumerate(GROUPS)}
    return sorted(out, key=lambda x: (order.get(x[0].group, len(order)), x[0].name.lower()))


def asks_settings(entry: TestEntry) -> bool:
    """llama-benchy: its model and settings are chosen before every run (the fixed models have theirs)."""
    return hasattr(entry.ref, "configure") and bool(getattr(entry.ref, "asks_settings", True))


ADMIN_NOTICE = (
    "The app is not running as administrator.\n\n"
    "If you want every test to run remotely, restart the app as administrator first. PassMark and the game "
    "benchmarks need administrator rights: without them Windows asks on this PC (a UAC prompt), and nobody can "
    "answer it remotely, so the run waits there.\n\n"
    "The other tests run remotely either way.")


def admin_notice(platform: str = sys.platform, elevated: Optional[bool] = None) -> Optional[str]:
    """The notice the Remote button shows first (owner, 2026-10-20), or None (not Windows, or already admin)."""
    if platform != "win32":
        return None
    from app import elevation
    return None if (elevation.is_elevated(platform) if elevated is None else elevated) else ADMIN_NOTICE


def admin_first(window, choose: Optional[Callable[[str], bool]] = None, restart: Optional[Callable] = None,
                notice: Callable[[], Optional[str]] = admin_notice) -> bool:
    """The Remote button, before its window: the notice, if any, with Restart as administrator or Continue. True
    when the app is restarting (this window closes; the remote window is not opened)."""
    text = notice()
    if not text:
        return False
    if choose is None:
        def choose(message: str) -> bool:
            from PySide6.QtWidgets import QMessageBox
            box = QMessageBox(QMessageBox.Information, "Remote: administrator rights", message, parent=window)
            again = box.addButton("Restart as administrator", QMessageBox.AcceptRole)
            box.addButton("Continue", QMessageBox.RejectRole)
            box.exec()
            return box.clickedButton() is again
    if not choose(text):
        return False
    if restart is None:
        from app.ui import admin_restart

        def restart():                          # the notice was the question: no second one
            return admin_restart.restart(window, ask=lambda w, t: True, open_remote=True)
    return bool(restart())


def remote_entries(entries: List[TestEntry], platform: str = sys.platform) -> List[TestEntry]:
    """The tests the page may start."""
    return [e for e, why, _ in remote_listing(entries, platform) if not why]


def game_lists(w) -> dict:
    """{test id: that game's own lists} (presets.page_game_lists); none while a run is going, so its game's
    settings are not read in the middle of it (the page then shows the common lists)."""
    from app.games import presets, screen_modes
    from app.ui import run_tests
    if run_tests.running(w):
        return {}
    entries = [e for e in w.tests_page.entries if e.group == "game" and run_tests.game_of(e)]
    offered = run_tests.read_offered([run_tests.game_of(e) for e in entries], w.frame_panel.data_dir)
    screens, main = screen_modes.resolutions(), screen_modes.main_screen()
    out = {}
    for e in entries:
        app_id = run_tests.game_of(e)[0]
        lists = presets.page_game_lists(app_id, (offered.get(app_id) or (None, None))[0], screens)
        # the sizes the game's card on the PC offers: not beyond the screen's own, the well-known ones, short names
        sizes = [r for r in lists["resolutions"] if not screen_modes.beyond_screen(r[0], main)]
        lists["resolutions"] = short_words("resolution", [r for r in sizes if r[0] in run_tests.PresetBox.COMMON] or sizes)
        out[e.id] = lists
    return out


def short_words(key: str, pairs: list) -> list:
    """[value, text] pairs in the words of the PC's game cards ("1080p", "Off")."""
    from app.ui.run_tests import PresetBox
    return [[v, PresetBox.SHORT.get((key, v), text)] for v, text in pairs]


def _page_presets(entries, game_presets: Optional[dict], game_sets: Optional[dict]) -> Tuple[dict, dict]:
    """({Steam id: preset}, {Steam id: [preset, ...]}) of the games, from what the page sent by test id."""
    from app.games import presets
    from app.ui import run_tests
    chosen = {run_tests.game_of(e)[0]: presets.GamePreset.from_dict((game_presets or {}).get(e.id))
              for e in entries if run_tests.game_of(e) and e.id in (game_presets or {})}
    sets = {run_tests.game_of(e)[0]: [presets.GamePreset.from_dict(p) for p in game_sets[e.id]]
            for e in entries if run_tests.game_of(e) and (game_sets or {}).get(e.id)}
    chosen.update({app_id: several[0] for app_id, several in sets.items()})
    return chosen, sets


def cannot_run(window, ids: List[str], game_presets: Optional[dict] = None, game_sets: Optional[dict] = None) -> dict:
    """{"texts": a warning for each run the page asks for that this PC was found not to run, "others": the line has
    other runs, "nvidia": the NVIDIA App changes game settings here, or ""}: asked on the phone before the start
    (owner 2026-12-30)."""
    from app.environment import nvidia_app
    from app.ui import run_tests
    entries = [e for e in remote_entries(window.tests_page.entries) if e.id in ids]
    games = [g for g in (run_tests.game_of(e) for e in entries) if g]
    if not games or not game_presets:
        return {"texts": [], "others": False, "nvidia": ""}
    chosen, sets = _page_presets(entries, game_presets, game_sets)
    p = run_tests.Prepared([], entries, run_tests.RunChoice(1, 0, 0, None, game_presets=chosen, game_sets=sets or None),
                           games, run_tests.read_offered(games, window.frame_panel.data_dir))
    found = run_tests.cannot_run(window, p)
    return {"texts": [f"{name}: {why}" for _, _, name, why in found],
            "others": bool(found) and run_tests.leave_out(p, found) is not None,
            "nvidia": f"{nvidia_app.TEXT}\n\n{nvidia_app.HOW}" if nvidia_app.optimizes_games() else ""}


def remote_start(window, ids: List[str], repetitions: int, warmup_runs: int, cooldown_seconds: int,
                 launch: Optional[Callable] = None, stress_minutes: Optional[int] = None,
                 game_presets: Optional[dict] = None, shutdown_after: bool = False,
                 defer: bool = False, test_settings: Optional[dict] = None,
                 game_sets: Optional[dict] = None, cannot: Optional[str] = None) -> Tuple[bool, str]:
    """Start the tests the page picked, like Run selected on the Tests screen but without its windows.
    game_presets: {test id: preset dict} chosen on the page's Games section (none: the last preset).
    test_settings: {test id: its settings}, for a test that asks them before a run (llama-benchy).
    game_sets: {test id: [preset dict, ...]}, a game run once with each, one after another (owner 2026-12-25).
    cannot: "without" leaves out the runs this PC was found not to run, as answered on the phone."""
    from app.ui import run_tests
    from app.ui.automation_panel import EXTRA_RUNS
    panel, page = window.automation_panel, window.tests_page
    if panel.is_running() or window.frame_panel.is_running() or page.busy:
        return False, "A run is already going on; wait for it or stop it first."
    if panel.lhm.busy():
        return False, "The PC is getting its CPU sensors ready (or asks about them); start again in a moment."
    if getattr(page, "scanning", False):
        return False, "The app is scanning this PC for tests; start when the scan ends."
    offered = {e.id: e for e in remote_entries(page.entries)}
    missing = [i for i in ids if i not in offered]
    if missing:
        return False, "These tests cannot start from here now: " + ", ".join(missing)
    entries = [offered[i] for i in ids]
    if any(e.group == "game" for e in entries) and any(e.group != "game" for e in entries):
        return False, "Games and tests do not run together: start the games from the Games section."
    unset = [e.name for e in entries if asks_settings(e) and not (test_settings or {}).get(e.id)]
    if unset:                               # else its window would open at the PC
        return False, "Choose the settings first: " + ", ".join(unset)
    data_dir = window.frame_panel.data_dir
    games = [g for g in (run_tests.game_of(e) for e in entries) if g]
    if games and kde_line():                # every listed game is driven with keys and clicks
        return False, KDE_NOT_ALLOWED
    preset, per_game, sets = None, None, {}
    if games:
        from app.games import presets, screen_modes
        chosen, sets = _page_presets(entries, game_presets, game_sets)
        offered_now = run_tests.read_offered(games, data_dir)
        for app_id, several in sets.items():    # before anything starts, not in the middle of the line
            choices = (offered_now.get(app_id) or (None, None))[0]
            for p in several:
                lacks = presets.missing(app_id, choices, p)
                if lacks:
                    return False, (f"{dict(games)[app_id]} ({run_tests.settings_name(app_id, p, choices)}): the game "
                                   f"does not have {', '.join(lacks)}. Remove these settings from the line.")
        desktop = screen_modes.desktop_resolution()
        for app_id, p in [(a, p) for a, first in chosen.items() for p in sets.get(a, [first])]:
            if (desktop and p.resolution not in (presets.KEEP, desktop)
                    and presets.desktop_only(app_id, p.upscaler, p.frame_gen)):
                return False, (f"{dict(games)[app_id]}: FSR frame generation runs only at the desktop's resolution, "
                               f"{desktop} now. Choose {desktop}, or another frame generation.")
        preset = next(iter(chosen.values()), None) or run_tests.last_preset(data_dir)
        per_game = chosen or None
        run_tests.save_preset(data_dir, games, preset, offered_now, per_game)
    minutes = None
    if any(e.id.startswith("stress_") for e in entries):
        from app.stress.workload import DEFAULT_MINUTES, stress_minutes as last_minutes
        # the page's choice; none: 10 minutes in a run of several tests (owner, 2026-10-20), else the last length
        minutes = stress_minutes or (DEFAULT_MINUTES if len(entries) > 1 else last_minutes())
    from app.ui import shutdown_after as power
    shutdown = bool(shutdown_after) and power.why_not_offered() is None
    choice = run_tests.RunChoice(repetitions, warmup_runs, cooldown_seconds, preset, minutes, EXTRA_RUNS, per_game,
                                 shutdown, game_sets=sets or None)
    run_tests._save_plan(data_dir, entries, choice)
    lhm = panel.lhm
    try:
        lhm_ready = lhm.platform_name != "win32" or lhm.running()
    except Exception:
        lhm_ready = False
    tools_ready = not lhm_ready                     # not running: no question at the PC, no CPU sensors

    def confirm(text: str) -> bool:
        logger.info("Run started from the remote page:\n%s", text)
        return True

    def go(fn):
        """defer: answer the phone at once and start right after (owner 2026-12-02, s170: the PC measures its rest
        for 30 s first, and the phone closed the request while it waited)."""
        if not defer:
            return fn

        def later(*args, **kwargs):
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, lambda: fn(*args, **kwargs))
            return True
        return later
    if sets or any(e.source == "steam" for e in entries):   # Steam games each run alone, in line, as from the PC's dialog
        prepared = run_tests.Prepared([e for e in entries if e.source != "steam"],
                                      [e for e in entries if e.source == "steam"], choice, games,
                                      offered_now, confirmed=True, order=list(ids),
                                      tools_ready=tools_ready)
        if cannot == "without":
            prepared = run_tests.leave_out(prepared, run_tests.cannot_run(window, prepared))
            if prepared is None:
                return False, "Nothing was run."
            entries, sets = prepared.automatic + prepared.others, prepared.choice.game_sets or {}
        started = go(launch or run_tests.begin)(window, prepared)
    else:
        started = go(launch or run_tests.launch)(window, entries, choice, confirm=confirm, tools_ready=tools_ready,
                                                 **({"settings": test_settings} if test_settings else {}))
    if not started:
        return False, panel.status_label.text() or "Not started."
    count = len(entries) + sum(len(several) - 1 for several in sets.values())
    window.status_label.setText(f"Started from the remote page: {count} test(s).")
    note = "" if lhm_ready or not panel.telemetry_box.isChecked() else \
        (f" Without {'the drive temperature' if getattr(lhm, 'arch', '') == 'arm64' else 'CPU temperature and power'}: "
         "LibreHardwareMonitor is not running on the PC. Switch Remote off and on "
         "there to start it.")
    admin = [e for e in entries if any(warning for _, _, warning in remote_listing([e]))]
    if admin:
        note += " Windows will ask for administrator rights on the PC: someone must press Yes there."
    if defer:
        note += " The PC first measures itself at rest for 30 s."
    if shutdown:
        note += " The PC shuts down when the run ends, once everything is saved (60 s to cancel at the PC)."
    return True, f"Started {count} test(s), {repetitions} measured run(s) each.{note}"


def _score(value) -> str:
    return f"{value:,.2f}".rstrip("0").rstrip(".") if isinstance(value, float) else str(value)


def _playable(db, test_id: str, good: List[dict]) -> Optional[List[str]]:
    """[word, colour] of a game's runs so far, for the phone; None for any other test."""
    from app.playable import verdict
    if not good or good[0].get("unit") != "FPS":
        return None
    try:
        runs = [{**r, "metrics": {k: {"value": v} for k, (v, _) in
                                 db.get_result_metrics(r["id"]).items()}} for r in good]
        found = verdict(runs)
    except Exception:
        logger.exception("Could not judge %s", test_id)
        return None
    return list(found[:2]) if found else None


def line_tests(rows: List[dict]) -> List[dict]:
    """The runs of a line for the page: each game once, with its settings under it (picture approved 2026-12-26)."""
    return [{"id": f"{r['id']}|{r['settings']}" if r["settings"] else r["id"], "name": r["name"],
             "settings": r["settings"], "state": r["state"], "text": r["text"], "can_unqueue": r["state"] == "queued"}
            for r in rows]


def plan_tests(panel, db, running: bool, line=()) -> List[dict]:
    """Each test of the plan going on now (or the last one): its state, runs and scores so far; then the tests
    queued but not taken in yet, and the ones waiting in line after the run (line: [Waiting])."""
    runner = getattr(getattr(panel, "worker", None), "runner", None)
    sid = getattr(panel, "last_session_id", None)
    if runner is None or sid is None or getattr(runner, "session_id", sid) != sid:
        return []
    try:
        rows = (db.get_session(sid) or {}).get("results", [])
    except Exception:
        logger.exception("Could not read the session's results")
        rows = []
    # a game in line runs after the plan is over: the plan's last test is done, not "running now" (owner, NucBox
    # K10 2026-11-13: Cyberpunk 3/3 showed as running while Far Cry 6 ran)
    running = running and getattr(panel, "is_running", lambda: True)()
    now = panel.step[2] if running else ""
    out = []
    dropped = getattr(runner, "dropped", set())
    for item in list(runner.plan) + list(getattr(runner, "_queued", [])):
        wl = item.workload
        name = wl.display_name
        mine = [r for r in rows if r.get("benchmark_name") == wl.id]
        measured = [r for r in mine if not r.get("is_warmup")]
        good = [r for r in measured if (r.get("status") or "completed") == "completed" and r.get("score") is not None]
        skipped = any(r.get("status") == "skipped" and str(r.get("note") or "").startswith(SKIPPED_BY_USER)
                      for r in mine)             # a skip during a warm-up is stored as a warm-up row
        if skipped or (wl.id in dropped and not mine):
            state = "skipped"                   # owner, 2026-10-21: it said "running" after the skip
        elif running and now.startswith(name + ":"):
            state = "running"
        elif running:
            state = ("waiting" if not mine else "running" if len(measured) < item.repetitions
                     else "done" if good else "failed")       # red as soon as it is over (owner, 2026-10-22)
        else:
            state = "done" if good else "failed" if measured else "not run"
        scores = [float(r["score"]) for r in good]
        out.append({"id": wl.id, "name": name, "state": state, "can_unqueue": running and state == "waiting",
                    "runs": len(measured), "planned": item.repetitions,
                    "warmups": item.warmup_runs, "failed": len(measured) - len(good),
                    "scores": [_score(s) for s in scores], "unit": (good[0].get("unit") if good else "") or "",
                    "average": _score(sum(scores) / len(scores)) if scores else "",
                    "playable": _playable(db, wl.id, good)})
    for w in line:                              # each runs on its own after the run (a game, ...)
        out.append({"id": w.entry.id, "name": w.name, "state": "queued", "can_unqueue": True, "runs": 0,
                    "planned": 0, "warmups": 0, "failed": 0, "scores": [], "unit": "", "average": ""})
    return out


def _queueable(entry, host) -> bool:
    from app.ui.install_flow import queueable
    return queueable(entry, host)


KDE_NOT_ALLOWED = ("KDE has not always allowed the app to control input, so games cannot start from the phone: "
                   "at the PC, press Install on a game (or start one) and tick 'Always allow'.")


def kde_line(state=None) -> str:
    """Plan "KDE input from the phone" step 1 (owner 2026-12-11, B9): said before a start, as nobody is at the PC."""
    from app.environment import conditions
    try:
        found = (state or conditions.kde_input_state)()
    except Exception:
        return ""
    return KDE_NOT_ALLOWED if found and not found[1] else ""


def asking_check(window):
    """The panel whose CHECK window waits before a run: the tests' or, since 2026-12-17 (owner), a game's."""
    for name in ("automation_panel", "frame_panel"):
        panel = getattr(window, name, None)
        if getattr(panel, "check_question", None) is not None:
            return panel
    return None


def battery_line(window) -> str:
    """Plan 3.4: the battery test on the phone: live while it runs, else the newest result."""
    try:
        from app import battery_test as bt
        from app.ui.battery_dialog import result_line
        box = getattr(window, "battery_dialog", None)
        if box is not None and box.running():
            return "Battery test: " + box.state.text()
        found = bt.results(window.frame_panel.data_dir)
        return ("Last battery test: " + result_line(found[0])) if found else ""
    except Exception:           # never break the phone page over it
        return ""


class RemoteApi:
    """What the page asks (app/remote/server.py), answered on the Qt thread."""

    def __init__(self, window, main: MainThread):
        self.window, self.main = window, main
        self.models_shown: set = set()      # LM Studio's models the page was given: only these are accepted back

    def info(self) -> dict:
        return self.main.run(self._info)

    def _info(self) -> dict:
        w = self.window
        si = w.system_info or {}
        specs = [(k, str(si.get(key))) for k, key in (("Processor", "cpu_brand"), ("Cores", "core_count"),
                                                     ("Memory (GB)", "ram_size_gb"), ("Graphics", "gpu_name"),
                                                     ("System", "operating_system")) if si.get(key) is not None]
        from app.ui.run_tests import unfit_models
        unfit = unfit_models(w.tests_page.entries)      # warned on the phone before a run (owner, 2026-11-19)
        tests = [{"id": e.id, "name": e.name, "group": GROUP_TITLES.get(e.group, e.group.title()), "fit": unfit.get(e.id, ""),
                  "section": "games" if e.group == "game" else "tests",
                  "minutes": max(1, round(e.expected_minutes)) if e.expected_minutes else None,
                  "rough": e.time_source == "rough", "verified": bool(e.verified), "can_start": not why,
                  "why": why, "warning": warning, "install": self._can_install(e),
                  "settings": not why and asks_settings(e),
                  "queueable": self._can_install(e) and _queueable(e, w.tests_page.host),
                  "license": bool(e.can_run() and getattr(e.ref, "license", None) and not e.ref.license_ok())}
                 for e, why, warning in remote_listing(w.tests_page.entries)]
        profile = w.selected_profile()
        from app.games import presets
        from app.ui import shutdown_after
        from app.ui.run_tests import game_of, game_presets, last_preset
        games = presets.page_choices(presets.main_gpu(str(si.get("gpu_name") or "").split(", ")))
        games["modes"], games["resolutions"] = (short_words("mode", games["modes"]),
                                                short_words("resolution", games["resolutions"]))
        data_dir = w.frame_panel.data_dir
        last, mine = last_preset(data_dir), {e.id: game_of(e) for e in w.tests_page.entries if e.group == "game"}
        own = game_presets(data_dir, [g for g in mine.values() if g])       # each game's own last settings, as its card
        games["last_of"] = {i: presets.page_first(own[g[0]]) for i, g in mine.items() if g}
        games["per_game"] = game_lists(w)
        games["last"] = presets.page_first(last)
        return {"specs": specs, "tests": tests, "games": games,
                "defaults": {"repetitions": max(1, int(profile.repetitions)), "warmup_runs": int(profile.warmup_runs),
                             "cooldown_seconds": int(profile.cooldown_seconds)},
                "shutdown": shutdown_after.why_not_offered() or "",      # "": the page offers the box
                "note": "A failed run is stored as failed and run once more; uneven scores get up to a few extra "
                        "runs."}

    def _can_install(self, e: TestEntry) -> bool:
        from app.catalog import MISSING
        from app.ui.install_flow import REMOTE_KINDS
        from app.ui.tests_page import install_plan
        if not e.compatible or e.state != MISSING:
            return False
        try:
            plan = install_plan(e, self.window.tests_page.host)
        except Exception:
            return False
        return plan is not None and plan.get("kind", "winget") in REMOTE_KINDS

    def _entry(self, test_id: str) -> Tuple[Optional[TestEntry], object]:
        page = self.window.tests_page
        return next((e for e in page.entries if e.id == test_id), None), page.host

    def question(self, test_id: str, what: str) -> Tuple[bool, str]:
        """The question the PC would ask before an install or about a license, to show on the page."""
        if what == "install_many":
            return self._many_question(test_id)
        entry, host = self.main.run(lambda: self._entry(test_id))
        if entry is None:
            return False, "No such test on this PC."
        if what == "license":
            lic = getattr(entry.ref, "license", None)
            if not lic or entry.ref.license_ok():
                return False, "Nothing to accept for this test."
            return True, lic[2]()
        if not self.main.run(lambda: self._can_install(entry)):
            return False, "This test cannot be installed from here."
        from app.ui.install_flow import question_text
        text, why = question_text(entry, host)          # winget is asked here, off the Qt thread
        return (True, text) if text else (False, f"Cannot be installed from here: {why}")

    def act(self, test_id: str, what: str) -> Tuple[bool, str]:
        """The owner answered Yes on the page: accept the license, or start the install (no window at the PC)."""
        if what == "install_many":
            return self.main.run(lambda: self._many_start(test_id))

        def run():
            w = self.window
            entry, _ = self._entry(test_id)
            if entry is None:
                return False, "No such test on this PC."
            if what == "license":
                lic = getattr(entry.ref, "license", None)
                if not lic:
                    return False, "Nothing to accept for this test."
                try:
                    entry.ref.accept_license()
                except (OSError, ValueError) as e:
                    return False, f"The answer could not be saved: {e}"
                logger.info("License of %s accepted from the remote page", lic[1])
                return True, f"{lic[1]}: license accepted."
            if not self._can_install(entry):
                return False, "This test cannot be installed from here."
            if self._busy() and entry.id in w.queued_installs():   # "Skip (in line n)" (owner, 2026-11-19)
                ok, text = w.dequeue_install(entry)
                if ok:
                    logger.info("Install of %s taken out of the line from the remote page", entry.id)
                return ok, text
            if self._busy() and w.install_queue_open(entry):     # it waits in line (owner, 2026-10-22)
                ok, text = w.queue_install(entry, remote=True)
                if ok:
                    logger.info("Install of %s put in line from the remote page", entry.id)
                return ok, text
            if self._busy():
                return False, "Something is going on at the PC; wait for it first."
            if not w.install_flow.start(entry, confirmed=True):
                return False, "The install did not start."
            logger.info("Install of %s started from the remote page", entry.id)
            return True, f"Installing {entry.name}: follow it under Now."
        return self.main.run(run)

    def settings(self, test_id: str) -> dict:
        """llama-benchy's settings window for the page: LM Studio's models (its server started if needed, read off
        the Qt thread), the values used last, and the note the PC's window shows."""
        entry, busy = self.main.run(lambda: (self._entry(test_id)[0], self._busy()))
        if entry is None or not asks_settings(entry):
            return {"ok": False, "text": "This test has no settings to choose."}
        if busy:
            return {"ok": False, "text": "Something is going on at the PC; wait for it first."}
        from app.ai.llama_benchy import WARNING
        from app.ui.automation_panel import find_language_models
        models, why = find_language_models()
        if models is None:
            return {"ok": False, "text": why}
        self.models_shown = {m["id"] for m in models}
        return {"ok": True, "note": WARNING, "current": entry.ref.settings_now(),
                "models": [{"id": m["id"], "fit": m.get("fit") or "",
                            "label": f"{m['id']} ({m.get('quantization') or '?'}, {m.get('state') or '?'})"}
                           for m in models]}

    def _busy(self) -> bool:
        w = self.window
        return bool(w.tests_page.busy or w.automation_panel.is_running() or w.install_flow.busy()
                    or w.run_all_flow.busy())

    def _many(self, ids: List[str]) -> List[TestEntry]:
        return [e for e in (self._entry(i)[0] for i in ids) if e is not None and self._can_install(e)]

    def _many_question(self, ids: List[str]) -> Tuple[bool, str]:
        """Install several: the same list Install selected shows at the PC (winget is asked here, off the Qt
        thread)."""
        from app.ui import run_all
        entries, host = self.main.run(lambda: (self._many(ids), self.window.tests_page.host))
        if not entries:
            return False, "None of these tests can be installed from here."
        items, steam = run_all.collect(entries, host)
        run_all.check_items(items)
        if not any(not i.problem for i in items):
            return False, "Nothing can be installed: " + " ".join(i.line()[2:] for i in items)
        text = run_all.question(items, steam, install_only=True)
        if any(i.plan["kind"] == "linux" and not i.problem for i in items):
            from app.short_text import add_note
            from app.ui.install_flow import LINUX_NOTE
            text = add_note(text, LINUX_NOTE)
        return True, text

    def _many_start(self, ids: List[str]) -> Tuple[bool, str]:
        if self._busy():
            return False, "Something is going on at the PC; wait for it first."
        entries = self._many(ids)
        if not entries:
            return False, "None of these tests can be installed from here."
        if not self.window.run_all_flow.start(entries, install_only=True, confirmed=True):
            return False, "The installs did not start."
        logger.info("Install of %s started from the remote page", ", ".join(e.id for e in entries))
        return True, f"Installing {len(entries)} test(s) one after the other: follow it under Now."

    def state(self) -> dict:
        return self.main.run(self._state)

    def _state(self) -> dict:
        out = self._state_core()
        out["battery"] = battery_line(self.window)
        out["kde_input"] = kde_line()
        from app.ui import folder_check
        out["folders"] = folder_check.missing(self.window, idle=not out["running"])
        return out

    def _state_core(self) -> dict:
        w = self.window
        page, panel = w.tests_page, w.automation_panel
        report = getattr(w, "last_report_path", None)
        report = Path(report) if report and Path(report).is_file() else None
        out = {"running": False, "text": page.progress_label.text() if not page.progress_box.isHidden() else "",
               "percent": None, "report": bool(report), "report_name": report.name if report else "",
               "step": "", "elapsed": "", "left": "", "tests": []}
        running = False
        resting = getattr(page, "rest_locked", False)
        if resting:                                 # the 30 s rest check before a run: counted down, Start locked
            out.update(running=True, text=page.progress_label.text(), can_skip=False,
                       percent=page.progress_bar.value())       # owner 2026-12-26: the phone's bar stood full
        elif page.busy:
            s = page.get_state()
            running = s.running
            percent = progress_percent(s)
            out.update(running=s.running, text=s.text, percent=percent, can_skip=s.running and page.can_skip(),
                       skip_what=getattr(page, "skip_what", "test"))
            if s.running and s.total:
                what = {"game": "Game", "download": "Install"}.get(out["skip_what"], "Run")
                out["step"] = (f"{what} {min(s.done + 1, s.total)} of {s.total}" if s.counts else
                               test_place(s).capitalize())
        line = page.line_view(page.get_state() if page.busy else None) if hasattr(page, "line_view") else None
        if line and running:                # where the line is, as on the Tests screen (owner 2026-12-26)
            out.update(text=line["head"], step=line["under"], percent=line["percent"])
        try:                                # battery or charger, plan, mode: always (owner 2026-12-14)
            from app.telemetry.sources import power_now, power_parts
            out["power"] = power_parts(power_now())
        except Exception:
            out["power"] = []
        started = getattr(panel, "plan_started_at", None)
        if started is not None and not resting and (running or panel.is_running() or getattr(panel, "plan_ended_at", None)):
            ended = None if running else getattr(panel, "plan_ended_at", None)
            gone = (ended or time.monotonic()) - started
            out["elapsed"] = elapsed_text(gone)
            p = out["percent"]
            if running and p and 0 < p < 100 and gone > 5:
                out["left"] = "about " + elapsed_text(gone * (100 - p) / p)
        if line and running:
            out.update(elapsed=line["gone"], left=line["left"])
        if line and all(r["id"] for r in line["rows"]):
            out["tests"] = line_tests(line["rows"])
        else:
            out["tests"] = plan_tests(panel, w.db, running, getattr(w, "run_line", []) if running else [])
        out["can_queue"] = self._phone_queueable()
        box = getattr(page, "shutdown_box", None)
        if box is not None:                     # the box on the Tests screen, changed here too (owner, 2026-10-24)
            out["shutdown_box"] = {"on": box.isChecked(), "offered": box.isEnabled(),
                                   "why": "" if box.isEnabled() else box.toolTip()}
        listed = self.reports()
        out["newest_report"] = listed[0]["name"] if listed else ""     # also after the app started again
        out["tests_key"] = tests_key(page.entries)
        from app.ui import shutdown_after
        out["shutdown_pending"] = shutdown_after.pending()      # the 60 s countdown: the page offers to cancel it
        out["shutdown_left"] = shutdown_after.seconds_left()    # and shows it (owner, 2026-10-21)
        out["scanning"] = bool(getattr(page, "scanning", False)) and not running
        out["queue_open"] = bool(w.install_queue_open()) if hasattr(w, "install_queue_open") else False
        out["queued"] = dict(w.queued_installs()) if hasattr(w, "queued_installs") else {}
        flow = getattr(w, "run_all_flow", None)     # owner, 2026-11-13: installed ones kept their Install button
        out["installed"] = list(getattr(flow, "installed_ids", [])) if flow is not None and flow.busy() else []
        from app.frames import windows_prompt
        out["windows_question"] = windows_prompt.asked()     # a Firewall question over a game (2026-11-13)
        long = getattr(panel, "long_question", None)        # a test far over its usual time (2026-11-17)
        if long and not out["windows_question"]:
            out["windows_question"] = {"title": "This test takes long", "choices": list(LONG_CHOICES),
                                       "text": long[0] + ". Go on and wait for all its runs?"}
        checking = asking_check(w)
        check = getattr(checking, "check_question", None)   # the PC is not ready for the run (2026-12-14)
        if check is not None and not out["windows_question"]:
            from app.ui import check_dialog
            items = getattr(check, "items", [])
            found = check_dialog.problems(items)
            out["windows_question"] = {"title": check_dialog.title(found), "choices": list(check_dialog.CHOICES),
                                       "text": check_dialog.phone_text(found, len(items) - len(found))}
        if out["scanning"]:
            out["text"] = SCANNING_TEXT
        elif not running and not page.busy and getattr(w, "start_problem", ""):
            out["text"] = w.start_problem       # e.g. every chosen game left out (2026-12-03)
        return out

    def start(self, ids, repetitions, warmup_runs, cooldown_seconds, stress_minutes=None,
              game_presets=None, shutdown_after=False, test_settings=None, game_sets=None, cannot=None) -> Tuple[bool, str]:
        for s in (test_settings or {}).values():    # the name goes to LM Studio's `lms load`: only from its own list
            if s["model"] not in self.models_shown:
                return False, f"{s['model']} is not in LM Studio's list: open the settings again and choose a model."
        return self.main.run(lambda: remote_start(self.window, ids, repetitions, warmup_runs, cooldown_seconds,
                                                  stress_minutes=stress_minutes, game_presets=game_presets,
                                                  shutdown_after=shutdown_after, defer=True,
                                                  test_settings=test_settings, game_sets=game_sets, cannot=cannot))

    def cannot_run(self, ids, game_presets=None, game_sets=None) -> dict:
        return self.main.run(lambda: cannot_run(self.window, ids, game_presets, game_sets))

    def _phone_queueable(self) -> List[str]:
        """Queue next from the phone (owner, 2026-10-24): the automatic tests that join the run going on with no
        window at the PC: not a game, not one with its own settings menu (unless it is back from a Skip in line,
        its settings kept), not one with a license still to accept."""
        page, panel = self.window.tests_page, self.window.automation_panel
        if not page.busy or not panel.can_queue():
            return []
        dropped = getattr(getattr(panel.worker, "runner", None), "dropped", set())
        out = []
        for e in page.entries:
            if e.source != "workload" or not page.queueable(e):
                continue
            if e.id not in dropped and asks_settings(e):
                continue
            lic = getattr(e.ref, "license", None)
            if lic and not e.ref.license_ok():
                continue
            out.append(e.id)
        return out

    def queue(self, test_id: str) -> Tuple[bool, str]:
        def run():
            if test_id not in self._phone_queueable():
                return False, "This test cannot be queued from here now (it needs someone at the PC, or the run ended)."
            from app.ui.run_tests import queue_tests
            names = queue_tests(self.window, [self._entry(test_id)[0]], licenses=lambda w, e: e)
            if names:
                logger.info("%s queued from the remote page", test_id)
            return bool(names), self.window.status_label.text()
        return self.main.run(run)

    def unqueue(self, test_id: str) -> Tuple[bool, str]:
        def run():
            wid, one, settings = test_id.partition("|")         # one of a game's runs in line (line_tests)
            entry = self._entry(wid)[0]
            if entry is None:
                return False, "No such test on this PC."
            if not self.window.tests_page.busy:
                return False, "Nothing is running."
            from app.ui.run_tests import unqueue
            why = unqueue(self.window, entry, settings if one else None)
            if why is None:
                logger.info("%s taken out of the line from the remote page", test_id)
            return why is None, self.window.status_label.text()
        return self.main.run(run)

    def answer_windows(self, choice: str) -> Tuple[bool, str]:
        """The owner's tap on a Windows question over a game: clicked on the PC by the game's menu steps."""
        from app.frames import windows_prompt
        from app.ui import check_dialog
        panel = asking_check(self.window)
        if panel is not None and choice in check_dialog.CHOICES:
            if not self.main.run(lambda: panel.answer_check(choice)):
                return False, "That question is no longer on the PC's screen."
            logger.info("Before the run: %s tapped on the phone page", choice)
            return True, f"{choice}: done."
        if choice in LONG_CHOICES:
            panel = self.window.automation_panel
            if not self.main.run(lambda: panel.answer_long(choice == LONG_CHOICES[0])):
                return False, "That question is no longer on the PC's screen."
            logger.info("Long test: %s tapped on the phone page", choice)
            return True, f"{choice}: done."
        if not windows_prompt.answer(choice):
            return False, "That question is no longer on the PC's screen."
        logger.info("Windows question over the game: %s tapped on the phone page", choice)
        return True, f"{choice}: clicking it on the PC..."

    def check_folders(self) -> str:
        from app.ui import folder_check
        folder_check.look(self.window, now=True)
        return "Checking the folders..."

    def set_shutdown(self, on: bool) -> Tuple[bool, str]:
        def run():
            box = getattr(self.window.tests_page, "shutdown_box", None)
            if box is None or not box.isEnabled():
                return False, (box.toolTip() if box is not None else "") or "Shutting down is not offered here."
            box.setChecked(on)
            logger.info("Shut down when the run ends: %s (remote page)", "on" if on else "off")
            return True, ("The PC shuts down when the run ends (and the tests in line), once everything is saved."
                          if on else "The PC stays on when the run ends.")
        return self.main.run(run)

    def stop(self) -> str:
        def stop():
            page = self.window.tests_page
            from app.ui import shutdown_after
            if shutdown_after.cancel_pending():
                return "The shutdown is cancelled: the computer stays on."
            if not page.busy:
                return "Nothing is running."
            page._stop()
            self.window.emergency_stop_all()
            return "Stopping: the current run is being cut off."
        return self.main.run(stop)

    def skip(self) -> str:
        def skip():
            page = self.window.tests_page
            if not page.skip():
                return "Nothing to skip: Skip works while a plan of several tests runs."
            if getattr(page, "skip_what", "test") == "download":
                return "Skipping the download going on; the next one in line starts."
            if getattr(page, "skip_what", "test") == "game":
                return "Skipping the game going on (its settings and saves are put back); the next one starts."
            return "Skipping the test going on; the other tests go on."
        return self.main.run(skip)

    def _folder(self) -> Optional[Path]:
        from app.ui import reports_folder
        return self.main.run(lambda: reports_folder.folder(self.window))

    def reports(self) -> List[dict]:
        """The newest reports in the reports folder (name and time), newest first."""
        folder = self._folder()
        if folder is None or not folder.is_dir():
            return []
        found = []
        for p in list(folder.glob("*.html")) + list(folder.glob("*/*.html")):
            name = p.relative_to(folder).as_posix()
            try:
                if p.is_file() and REPORT_NAME.match(name) and ".." not in name.split("/"):
                    found.append((p.stat().st_mtime, name))
            except OSError:
                continue
        found.sort(reverse=True)
        return [{"name": n, "time": time.strftime("%Y-%m-%d %H:%M", time.localtime(t)),
                 "title": report_title(folder / n)} for t, n in found[:MAX_REPORTS]]

    def report(self, name: Optional[str] = None) -> Optional[str]:
        """The last report written (no name), or one of reports() by its name; None when there is none."""
        if name is None:
            last = self.main.run(lambda: getattr(self.window, "last_report_path", None))
            if last and Path(last).is_file():
                return Path(last).read_text(encoding="utf-8", errors="replace")
            listed = self.reports()
            if not listed:
                return None
            name = listed[0]["name"]
        # a report in the reports folder or one run's folder in it, never another file; not only the newest listed:
        # a run of 42 tests links its Summary to 42 reports beside it (plan 4.4)
        folder = self._folder()
        if folder is None or not REPORT_NAME.match(name) or ".." in name.replace("\\", "/").split("/"):
            return None
        path = folder / name
        try:
            inside = path.resolve().is_relative_to(folder.resolve())
        except OSError:
            return None
        return path.read_text(encoding="utf-8", errors="replace") if inside and path.is_file() else None


class RemoteControl:
    """The server's on/off switch for the main window (off when the app starts and when it closes)."""

    def __init__(self, window, server_class=remote.RemoteServer):
        self.window = window
        self.main = MainThread(window)
        self.api = RemoteApi(window, self.main)
        self.server_class = server_class
        self.server = None

    def settings(self) -> dict:
        from app.paths import load_settings
        try:
            value = load_settings(self.window.frame_panel.data_dir)[0].get(SETTINGS_KEY)
        except Exception:
            value = None
        value = value if isinstance(value, dict) else {}
        port = value.get("port")
        return {"port": port if isinstance(port, int) and 1024 <= port <= 65535 else remote.DEFAULT_PORT,
                "local_only": value.get("local_only") is True, "phone": str(value.get("phone") or "")}

    def running(self) -> bool:
        return self.server is not None and self.server.running()

    def start(self, local_only: bool, port: int) -> Tuple[bool, str]:
        self.stop()
        server = self.server_class(self.api, local_only=local_only, port=port)
        server.came_to(self.settings()["phone"])
        try:
            server.start()
        except OSError as e:
            return False, f"Remote mode could not open port {port}: {e}"
        self.server = server
        try:                                # Linux: the CPU power password now, while the owner is at the PC
            from app.telemetry import rapl_helper
            why = rapl_helper.keep(True)
            if why:
                logger.info("CPU package power not recorded while Remote mode is on: %s", why)
        except Exception:
            logger.exception("CPU power reader for Remote mode")
        self._start_sensors()
        self._save(server, port)
        return True, ""

    def _save(self, server, port: int):
        try:
            from app.paths import save_setting
            save_setting(self.window.frame_panel.data_dir, SETTINGS_KEY,
                         {"port": port, "local_only": server.local_only, "phone": server.phone_host})
        except (OSError, ValueError):
            logger.exception("Could not save the remote start settings")

    def _start_sensors(self):
        """Windows: LibreHardwareMonitor's question now, while the owner is at the PC. A run started from the phone
        cannot ask it: Windows' prompt shows on its secure desktop, which nothing remote can answer (Olares s265 and
        s266, 2026-12-26: no CPU temperature or power)."""
        panel = getattr(self.window, "automation_panel", None)
        lhm = getattr(panel, "lhm", None)
        if lhm is None or not panel.telemetry_box.isChecked():
            return
        lhm.declined = False                    # an earlier No was for that run; switching Remote on asks again
        try:
            lhm.ensure(lambda: None)
        except Exception:
            logger.exception("CPU sensors for Remote mode")

    def stop(self):
        server, self.server = self.server, None
        if server is not None:
            server.stop()
            now = self.settings()
            if server.phone_host != now["phone"]:       # for the notes' links after the next start
                self._save(server, now["port"])
            from app.telemetry import rapl_helper
            is_running = getattr(getattr(self.window, "automation_panel", None), "is_running", None)
            rapl_helper.keep(False, running=bool(is_running and is_running()))


def _muted(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("color: palette(placeholder-text);")
    return label


class RemoteDialog(QDialog):
    """The remote mode window: one big switch, then the address and the code to type on the phone."""


    def __init__(self, control: RemoteControl, parent=None):
        super().__init__(parent)
        self.control = control
        self.setWindowTitle("Remote mode")
        self.setStyleSheet(CARD)
        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        # the window is never smaller than its content: with only a minimum width set, a Wayland desktop (Radxa
        # board, GNOME, 2026-10-21) kept the short "off" height when remote mode came on and squashed every row
        layout.setSizeConstraint(QLayout.SetMinimumSize)

        top = QHBoxLayout()
        title = QLabel("Remote mode")
        font = QFont(title.font())
        font.setPointSize(max(font.pointSize(), 10) + 6)
        font.setBold(True)
        title.setFont(font)
        self.pill = QLabel()
        top.addWidget(title)
        top.addStretch(1)
        top.addWidget(self.pill)
        layout.addLayout(top)
        layout.addWidget(_muted("Start and follow tests from a phone or another computer on the same Wi-Fi or "
                                "network, or from anywhere through Tailscale (use the 100.x address below; nothing "
                                "else from outside is let in). Off when the app starts and when it closes."))

        self.switch = QPushButton()                  # the on/off switch of remote mode
        self.switch.setCheckable(True)
        self.switch.setMinimumHeight(52)
        self.switch.setMinimumWidth(500)             # keeps the window about 520 wide
        self.switch.setCursor(Qt.PointingHandCursor)
        self.switch.clicked.connect(self.toggle)
        layout.addWidget(self.switch)

        self.folders = QLabel()                      # a NAS folder not there: said here at once, gone once it is back
        self.folders.setWordWrap(True)
        self.folders.setStyleSheet("border: 2px solid #FFA51F; border-radius: 8px; padding: 8px;")
        self.folders.setVisible(False)
        layout.addWidget(self.folders)
        self._folders_timer = QTimer(self)
        self._folders_timer.timeout.connect(self._show_folders)
        self._folders_timer.start(500)

        self.card = QFrame()
        self.card.setObjectName("card")
        grid = QGridLayout(self.card)
        grid.setColumnStretch(1, 1)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.addWidget(QLabel("1. On the phone open:"), 0, 0, 1, 3)
        self.address = QLabel()
        self.address.setTextInteractionFlags(Qt.TextSelectableByMouse)
        big = QFont(self.address.font())
        big.setPointSize(max(big.pointSize(), 10) + 4)
        big.setBold(True)
        self.address.setFont(big)
        self.copy_address = QPushButton("Copy")
        self.open_here = QPushButton("Open here")
        self.open_here.setToolTip("Open the page in this PC's browser")
        self.wsl_hint = QLabel()            # under WSL: why the phone cannot reach these addresses
        self.wsl_hint.setWordWrap(True)
        self.wsl_hint.setVisible(False)
        where = QVBoxLayout()
        where.addWidget(self.address)
        where.addWidget(self.wsl_hint)
        grid.addLayout(where, 1, 0, 1, 2)
        buttons = QHBoxLayout()
        buttons.addWidget(self.copy_address)
        buttons.addWidget(self.open_here)
        grid.addLayout(buttons, 1, 2)
        grid.addWidget(QLabel("2. Type this code:"), 2, 0, 1, 3)
        self.code = QLabel()
        code_font = QFont("Consolas")
        code_font.setStyleHint(QFont.Monospace)
        code_font.setPointSize(max(big.pointSize(), 10) + 8)
        code_font.setBold(True)
        code_font.setLetterSpacing(QFont.AbsoluteSpacing, 6)
        self.code.setFont(code_font)
        self.code.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.copy_code = QPushButton("Copy")
        grid.addWidget(self.code, 3, 0, 1, 2)
        grid.addWidget(self.copy_code, 3, 2, Qt.AlignLeft)
        grid.addWidget(_muted("The code is new every time remote mode is switched on. Windows may ask to allow the "
                              "app through the firewall: that answer is yours (the app never changes firewall "
                              "rules)."), 4, 0, 1, 3)
        self.copy_address.clicked.connect(lambda: self._copy(self.first_address()))
        self.copy_code.clicked.connect(lambda: self._copy(self.control.server.code if self.control.running() else ""))
        self.open_here.clicked.connect(self._open_here)
        layout.addWidget(self.card)

        box = QGroupBox("Settings")
        form = QGridLayout(box)
        form.setColumnStretch(1, 1)
        saved = control.settings()
        self.local_only = QCheckBox("This PC only (127.0.0.1: other devices cannot open it)")
        self.local_only.setChecked(saved["local_only"])
        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setValue(saved["port"])
        self.port.setMaximumWidth(110)
        form.addWidget(self.local_only, 0, 0, 1, 3)
        form.addWidget(QLabel("Port:"), 1, 0)
        form.addWidget(self.port, 1, 1, Qt.AlignLeft)
        form.addWidget(QLabel("Reports:"), 2, 0)
        self.reports = QLabel()
        self.reports.setWordWrap(True)
        self.reports.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.change_reports = QPushButton("Change...")
        self.change_reports.clicked.connect(self._change_reports)
        form.addWidget(self.reports, 2, 1)
        form.addWidget(self.change_reports, 2, 2)
        from app import elevation
        elevated = elevation.is_elevated()
        self.admin = QPushButton("Restart as administrator")
        self.admin.clicked.connect(self._restart_as_admin)
        self.admin.setVisible(sys.platform == "win32" and not elevated)
        if sys.platform == "win32":
            form.addWidget(QLabel("Prompts:"), 3, 0)
            form.addWidget(_muted("The app runs as administrator: PassMark and games ask nothing on the PC."
                                  if elevated else "PassMark and games make Windows ask for administrator rights on "
                                  "the PC. Restart as administrator once here, and they ask nothing."), 3, 1)
            form.addWidget(self.admin, 3, 2)
        layout.addWidget(box)

        self.message = QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        bottom = QHBoxLayout()
        bottom.addStretch(1)
        close = QPushButton("Close")
        close.setMinimumWidth(100)
        close.clicked.connect(self.reject)
        bottom.addWidget(close)
        layout.addLayout(bottom)
        for b in (self.copy_address, self.open_here, self.copy_code, self.change_reports, self.admin, close):
            b.setStyleSheet(BUTTON)
            b.setAutoDefault(False)
        self.switch.setAutoDefault(False)
        self.refresh()

    def first_address(self) -> str:
        if not self.control.running():
            return ""
        addresses = self.control.server.addresses()
        return addresses[0] if addresses else f"http://127.0.0.1:{self.control.server.port}/"

    def _copy(self, text: str):
        if text:
            QGuiApplication.clipboard().setText(text)
            self.message.setText(f"Copied: {text}")

    def _open_here(self):
        if self.control.running():
            QDesktopServices.openUrl(QUrl(f"http://127.0.0.1:{self.control.server.port}/"))

    def _change_reports(self):
        from app.ui import reports_folder
        window = self.control.window
        reports_folder.choose(window, always=True)
        self.refresh()

    def _restart_as_admin(self):
        if self.control.window.restart_as_admin():
            self.accept()

    def _show_folders(self):
        from app.ui import folder_check
        window = self.control.window
        found = folder_check.missing(window, idle=not getattr(getattr(window, "tests_page", None), "busy", False))
        # a gvfs path has no spaces: without a place to break it the window would grow with it
        text = "\n".join(f"{f['name']} folder cannot be reached:\n" + f["folder"].replace("/", "/\u200b")
                           .replace(",", ",\u200b") + f"\n{f['until']}" for f in found)
        if text:
            text += "\nTurn on the NAS or connect its share: this leaves by itself."
        if text != self.folders.text():
            self.folders.setText(text)
            self.folders.setMinimumHeight(self.folders.heightForWidth(self.switch.minimumWidth()) if text else 0)
            self.folders.setVisible(bool(text))
            self.layout().invalidate()
            self.layout().activate()
            self.resize(self.width(), max(self.minimumHeight(), self.sizeHint().height()))

    def toggle(self) -> bool:
        on = self.control.running()
        self.switch.setText("Switching off..." if on else "Switching on...")   # seen at once: the click was taken
        self.switch.setEnabled(False)
        QApplication.processEvents()
        try:
            return self._toggle()
        finally:
            self.switch.setEnabled(True)
            self.switch.setStyleSheet(SWITCH_ON_FLASH if self.control.running() else SWITCH_OFF_FLASH)
            QTimer.singleShot(SWITCH_FLASH, self._unflash)

    def _unflash(self):
        try:
            self.switch.setStyleSheet(SWITCH_ON if self.control.running() else SWITCH_OFF)
        except RuntimeError:
            pass                                # the window was closed meanwhile

    def _toggle(self) -> bool:
        if self.control.running():
            self.control.stop()
            self.message.setText("Remote mode is off: the page no longer answers.")
        else:
            from app.ui import reports_folder
            reports_folder.choose(self.control.window)     # the first time: where all reports go
            ok, why = self.control.start(self.local_only.isChecked(), self.port.value())
            self.message.setText(why if not ok else "")
            if ok:                      # now, while the owner is at the PC
                from app.ui import folder_check
                folder_check.look(self.control.window, now=True)
        self.refresh()
        return self.control.running()

    def refresh(self):
        from app.ui import reports_folder
        on = self.control.running()
        self.switch.setChecked(on)
        self.switch.setText("ON  ·  click to switch off" if on else "OFF  ·  click to switch on")
        self.switch.setStyleSheet(SWITCH_ON if on else SWITCH_OFF)
        self.pill.setText("ON" if on else "OFF")
        self.pill.setStyleSheet(PILL.format(GREEN if on else GREY))
        self.local_only.setEnabled(not on)
        self.port.setEnabled(not on)
        folder = reports_folder.folder(self.control.window)
        self.reports.setText(str(folder) if folder else "(no data folder)")
        self.card.setVisible(on)
        if not on:
            self.address.setText("")
            self.code.setText("")
            self.adjustSize()
            return
        addresses = self.control.server.addresses()
        self.address.setText("\n".join(a.rstrip("/") for a in addresses) if addresses else
                             f"http://127.0.0.1:{self.control.server.port} (no network address: this PC only)")
        # every address whole (owner 2026-12-02: the second line, the Tailscale 100.x one, was cut in half)
        self.address.setMinimumHeight(self.address.sizeHint().height())
        from app.remote.server import wsl_note
        from app.ui.run_tests import on_wsl
        note = "" if self.control.server.local_only else wsl_note(addresses, sys.platform.startswith("linux") and on_wsl())
        self.wsl_hint.setText(note)
        self.wsl_hint.setVisible(bool(note))
        self.code.setText(self.control.server.code)
        self.layout().activate()
        self.adjustSize()
