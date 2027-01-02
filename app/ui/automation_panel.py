"""Run tab section for automated command-line tools (Phase 5).

The plan runs in an AutomationWorker (QThread), never on the GUI thread. Every
automated run starts a NEW session (is_manual=False; is_test when every selected
tool is a self-test). Emergency stop: the button or Ctrl+Shift+X while this
window has focus. There is no system-wide hotkey. A stop or timeout terminates only
the process tree the app itself started.

llama-benchy (AI, against LM Studio) is listed with the tool specs; its model is picked from LM Studio's
models before each plan, and the confirmation warns not to use LM Studio for anything else meanwhile.

Screenshots on failure are off by default (they capture the whole desktop) and
are kept only in the run folder. Qt may grab the screen only on the GUI thread,
so the worker asks the panel for one and waits at most 10 s for it.
"""

import logging
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QThread, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QMessageBox,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from app import notify
from app.all_workloads import load_workloads
from app.automation.plan_text import plan_overview
from app.automation import journal as plan_journal
from app.stats import AVERAGE_WITHIN
from app.automation.runner import (REST_SECONDS, AutomationRunner, PlanItem, RunSummary, averages_text, rests_before,
                                   plan_averages)
from app.short_text import first_sentences, with_details
from app.telemetry import sources as telemetry_sources

logger = logging.getLogger(__name__)
RETRIES = 1                 # a failed measured run is run once more (Tests screen and Automated runs plans)
LONG_ASK_SECONDS = 120      # owner 2026-12-13: nobody at the PC in a long line: the question goes on by itself
EXTRA_RUNS = 2              # at most this many extra runs when the scores vary a lot

STOP_SHORTCUT = "Ctrl+Shift+X"


TELEMETRY_TIP = ("Every second during each run: CPU load and memory (psutil), NVIDIA GPU temperature, clocks, "
                 "power and load (nvidia-smi), and CPU temperature, power and clocks when LibreHardwareMonitor "
                 "runs with its Remote Web Server on. Sources that are not available are listed, never "
                 "recorded as 0. Saved as telemetry.csv in each run folder.")


def _cool(stop, say):
    from app.environment.conditions import cool_down
    return cool_down(stop, say)


class AutomationWorker(QThread):
    progress = Signal(str)
    step = Signal(int, int, str)                # runs finished, runs planned, what is happening
    finished_plan = Signal(object)              # RunSummary, or an error str
    screenshot_requested = Signal(str, object)  # path, threading.Event
    long_asked = Signal(str, object)            # text, {"done": threading.Event, "go_on": bool}

    def __init__(self, db, session_id: int, plan: List[PlanItem], output_root: Path,
                 cooldown_seconds: float, take_screenshots: bool, telemetry: Optional[Callable] = None,
                 **resume):
        super().__init__()
        self.stop_event = threading.Event()
        self.asks = False
        self.runner = AutomationRunner(
            db, session_id, plan, output_root, cooldown_seconds=cooldown_seconds,
            stop_event=self.stop_event, on_progress=self.progress.emit,
            screenshot=self._screenshot if take_screenshots else None, telemetry=telemetry,
            on_step=self.step.emit, cool=_cool, ask_long=self._ask_long, on_test_over=notify.one_over,
            rest_seconds=REST_SECONDS, **resume)

    def stop(self):
        self.stop_event.set()

    def skip(self):
        """End only the test going on; the plan goes on with the next one."""
        return self.runner.skip_test()

    def _ask_long(self, text: str) -> bool:
        """A single test's first run was long: the panel asks (GUI thread); Stop ends the wait."""
        answer = {"done": threading.Event(), "go_on": True}
        if not self.asks:                   # nobody connected to ask (game captures): it goes on
            return True
        self.long_asked.emit(text, answer)
        while not answer["done"].wait(0.5):
            if self.stop_event.is_set():
                return False
        return answer["go_on"]

    def _screenshot(self, path: Path) -> bool:
        done = threading.Event()
        self.screenshot_requested.emit(str(path), done)
        return done.wait(10) and Path(path).is_file()

    def run(self):
        try:
            self.finished_plan.emit(self.runner.run())
        except Exception as e:   # e.g. database error; the runs already stored stay stored
            logger.exception("Automated plan failed")
            self.finished_plan.emit(f"plan aborted: {e}")


def _spec_value(wl, name: str):
    """timeout_seconds / verified from the tool spec, or from the workload itself (llama-benchy)."""
    spec = getattr(wl, "spec", None)
    return getattr(spec, name) if spec is not None else getattr(wl, name)


def mark_fit(models: list, sizes=None, ram=..., card=...):
    """Each model LM Studio has that most likely does not fit gets its warning in "fit" (owner, 2026-10-22: the 27B
    was chosen on a 15 GB board and LM Studio refused to load it); a model whose size is unknown gets none."""
    from app.ai import lmstudio, model_fit
    try:
        sizes = (sizes or lmstudio.model_sizes)()
    except Exception:
        sizes = {}
    if not any(m.get("id") in sizes for m in models):
        return
    ram = model_fit.ram_gb() if ram is ... else ram          # ...: read this computer's
    card = model_fit.card_gb() if card is ... else card      # None: no graphics card of its own
    for m in models:
        if m.get("id") in sizes:
            m["fit"] = model_fit.warning(f"{sizes[m['id']]:.1f} GB", ram, card).replace(" Download it anyway?", "")


def _arch_fields(native: str, arch: str) -> dict:
    """The program's architecture and whether it ran emulated, for the session manifest (the report reads it)."""
    from app.emulation import is_emulated
    return {"architecture": arch, "compatibility": {"comparable_to_native": not is_emulated(native, arch)}}


def find_language_models(read_models=None, start_server=None, sizes=None) -> Tuple[Optional[list], str]:
    """(LM Studio's language models, loaded ones first, "") or (None, why there are none to measure). No window: the
    phone page asks too. Reads LM Studio's local server once (5 s limit)."""
    from app.ai import lmstudio
    read = read_models or lmstudio.read_models
    try:
        models = read()
    except (OSError, ValueError) as e:
        started = (start_server or lmstudio.start_server)()     # not running yet: started like the fixed models'
        try:
            models = read() if started is None else None
        except (OSError, ValueError) as again:
            e, started = again, None
        if models is None:
            return None, (f"LM Studio's server is not reachable: {e}\n"
                          + (f"lms server start: {started}\n" if started else "")
                          + "Start it in LM Studio (Developer tab), or with: lms server start")
    models = [m for m in models if m.get("type") in (None, "llm", "vlm")]
    models.sort(key=lambda m: m.get("state") != "loaded")
    mark_fit(models, sizes)
    return (models, "") if models else (None, "LM Studio lists no language models.")


def language_models(parent, read_models=None, start_server=None, sizes=None) -> Optional[list]:
    """find_language_models, its reason shown in a window."""
    models, why = find_language_models(read_models, start_server, sizes)
    if models is None:
        QMessageBox.warning(parent, "llama-benchy", why)
    return models


def choose_llama_settings(parent, current=None, read_models=None, dialog=None, start_server=None,
                          sizes=None) -> Optional[dict]:
    """Model, pp, tg, depths, concurrency and prefix caching for llama-benchy; None when cancelled."""
    from app.ui.llama_benchy_dialog import LlamaBenchyDialog
    models = language_models(parent, read_models, start_server, sizes)
    if models is None:
        return None
    box = (dialog or LlamaBenchyDialog)(models, current, parent)
    return box.values() if box.exec() == QDialog.Accepted else None


def find_reports(summary) -> list:
    """(title, path) of the reports written by the runs of a finished plan (llama-benchy, storage tools)."""
    from app.ai.llama_benchy import REPORT_FILE as AI_REPORT
    from app.storage.disk_tools import REPORT_FILE as STORAGE_REPORT
    out = []
    for rec in getattr(summary, "records", []) or []:
        for name in (AI_REPORT, STORAGE_REPORT):
            path = Path(rec.run_dir) / name if rec.run_dir else None
            if path and path.is_file():
                kind = "warm-up" if rec.is_warmup else f"run {rec.run_index}"
                out.append((f"{rec.workload_id} ({kind})", path))
    return out


def failed_tests(records) -> List[str]:
    """The tests to offer a problem report for. A run that ended on a result page whose score is typed by the owner
    (Geekbench 6 on Linux: no score printed, only the page's link) did not fail (owner, Fedora s9 2026-11-19: "Did
    not complete: geekbench6_cpu" showed although the 3 runs uploaded). Nor one this PC does not support, or whose own
    window stood open (owner, 2026-12-29: there is nothing to fix in the app)."""
    from app.library.failures import CANNOT_RUN, NOT_SUPPORTED, OPEN_WINDOW
    from app.problem_report import FAILED
    from app.ui.run_tests import RESULT_PAGE
    return sorted({rec.workload_id for rec in records if rec.result.status in FAILED
                   and not RESULT_PAGE.search(rec.result.error or "")
                   and not any(x in (rec.result.error or "") for x in (*CANNOT_RUN, *NOT_SUPPORTED, OPEN_WINDOW))})


class AutomationPanel(QGroupBox):
    """`get_profile()` gives the selected RunProfile; `get_environment()` a dict or None;
    `on_session_changed()` is called after a plan ends (history refresh)."""

    def __init__(self, db, get_profile: Callable, get_environment: Callable[[], Optional[dict]],
                 on_session_changed: Callable[[], None] = lambda: None,
                 loader: Callable[[], Tuple[list, List[str]]] = load_workloads,
                 output_root: Optional[Path] = None, parent=None):
        super().__init__("Automated runs (command-line tools)", parent)
        self.db = db
        self.get_profile = get_profile
        self.get_environment = get_environment
        self.on_session_changed = on_session_changed
        self.loader = loader
        db_path = getattr(db, "db_path", None)
        if output_root is None and isinstance(db_path, str):
            output_root = Path(db_path).resolve().parent / "automation_runs"
        self.output_root = output_root
        self.workloads: list = []
        self.worker: Optional[AutomationWorker] = None
        self.line_password = False             # a line of tests and games asked for it at its start (run_tests)
        self.last_session_id: Optional[int] = None
        self.last_summary = None
        self.reports: list = []
        self.on_plan_finished: Optional[Callable[[int, str], None]] = None    # set by the Tests screen
        self.on_not_started: Optional[Callable[[], None]] = None     # the same, while the sensors are prepared
        self.on_unfinished: Callable[[int], None] = lambda runs: None    # runs left of an interrupted plan (0: none)
        self.on_failures: Optional[Callable[[str, int], None]] = None    # a test did not complete: offer a report
        self.on_step_report: Optional[Callable[[int, int, str], None]] = None  # each step (a test's report)
        self.asking = False          # the "start these runs?" question is open (after the sensors were prepared)
        self.step: Tuple[int, int, str] = (0, 0, "")                          # progress of the running plan

        layout = QVBoxLayout(self)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Run", "Tool", "Availability", "Command"])
        header = self.table.horizontalHeader()
        for col in (0, 1, 2):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.setMaximumHeight(150)
        layout.addWidget(self.table)
        self.errors_label = QLabel("")
        self.errors_label.setWordWrap(True)
        self.errors_label.setStyleSheet("color: #b45309;")
        layout.addWidget(self.errors_label)

        row = QHBoxLayout()
        self.reload_btn = QPushButton("Reload tool specs")
        self.reload_btn.clicked.connect(self.reload)
        self.screenshot_box = QCheckBox("Screenshot on failure (whole desktop, kept in the run folder)")
        self.telemetry_box = QCheckBox("Record telemetry")
        self.telemetry_box.setChecked(True)
        self.telemetry_box.setToolTip(TELEMETRY_TIP)
        self.run_btn = QPushButton("Run automated...")
        self.run_btn.clicked.connect(lambda: self.start_plan())
        self.stop_btn = QPushButton(f"Emergency stop ({STOP_SHORTCUT})")
        self.stop_btn.setEnabled(False)
        self.stop_btn.setStyleSheet("QPushButton:enabled { color: white; background: #b91c1c; }")
        self.stop_btn.clicked.connect(self.emergency_stop)
        row.addWidget(self.reload_btn)
        row.addWidget(self.screenshot_box, 1)
        row.addWidget(self.telemetry_box)
        from app.ui.lhm_setup import LhmPreflight
        self.lhm = LhmPreflight(lambda text: self.status_label.setText(text), self)
        row.addWidget(self.run_btn)
        self.report_btn = QPushButton("Show report")
        self.report_btn.setToolTip("Results tables of the last plan's runs that write a report (llama-benchy, "
                                   "DiskSpd, fio; the .md file in each run folder).")
        self.report_btn.setEnabled(False)
        self.report_btn.clicked.connect(lambda: self.show_report())
        row.addWidget(self.report_btn)
        self.resume_btn = QPushButton("Resume interrupted plan...")
        self.resume_btn.setToolTip("A plan was still running when the app ended (crash, power loss or forced "
                                   "close). Resume it in the same session, or discard it.")
        self.resume_btn.setVisible(False)
        self.resume_btn.clicked.connect(lambda: self.resume_plan())
        row.addWidget(self.resume_btn)
        row.addWidget(self.stop_btn)
        layout.addLayout(row)
        self.status_label = QLabel("Idle. A system-wide stop hotkey is not available; "
                                   f"{STOP_SHORTCUT} works while this window has focus.")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        # the Ctrl+Shift+X shortcut lives in MainWindow (one shortcut stops every panel)
        self.reload()

    # ---- tool list -------------------------------------------------------
    def reload(self):
        try:
            self.workloads, errors = self.loader()
        except Exception as e:
            logger.exception("Could not load tool specs")
            self.workloads, errors = [], [f"could not load tool specs: {e}"]
        self.table.setRowCount(len(self.workloads))
        for r, wl in enumerate(self.workloads):
            available, detail = wl.availability()
            check = QTableWidgetItem("")
            check.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled if available else Qt.NoItemFlags)
            check.setCheckState(Qt.Unchecked)
            self.table.setItem(r, 0, check)
            name = wl.display_name + (" [test]" if wl.is_test else "")
            self.table.setItem(r, 1, QTableWidgetItem(name))
            self.table.setItem(r, 2, QTableWidgetItem(detail))
            self.table.setItem(r, 3, QTableWidgetItem(wl.describe_command() or "-"))
        self.errors_label.setText("Spec errors (files skipped):\n" + "\n".join(errors) if errors else "")
        self.update_resume()

    # ---- unattended runs: resume after a crash -------------------------------
    def journal_path(self) -> Optional[Path]:
        return Path(self.output_root) / plan_journal.JOURNAL_NAME if self.output_root is not None else None

    def unfinished_plan(self) -> Optional[dict]:
        path = self.journal_path()
        return plan_journal.read_journal(path) if path is not None and path.is_file() else None

    def update_resume(self):
        data = None if self.is_running() else self.unfinished_plan()
        self.resume_btn.setVisible(data is not None)
        if data is not None:
            left = plan_journal.remaining_runs(data)
            self.resume_btn.setText(f"Resume interrupted plan ({left} run(s) left)...")
        self.on_unfinished(plan_journal.remaining_runs(data) if data is not None else 0)

    def ask_resume(self, text: str) -> str:
        """'resume', 'later' or 'discard'."""
        from app.ui.long_question import ask_buttons
        return ask_buttons(self, "Resume the line of tests", text, [("Resume", "resume"), ("Discard", "discard"),
                                                                    ("Later", "later")]) or "later"

    def resume_plan(self) -> bool:
        what = self.ask_to_resume()
        return what is not None and self.run_resumed(what)

    def ask_to_resume(self) -> Optional[dict]:
        """The interrupted plan when the owner wants it to go on, else None (discarded, or left for later)."""
        if self.is_running() or self.lhm.busy() or self.db is None:
            return None
        data = self.unfinished_plan()
        if data is None:
            self.update_resume()
            return None
        plan, done, interrupted, missing = plan_journal.plan_from_journal(data, self.workloads)
        left = [p.workload for p in plan
                if sum(k[0] == p.workload.id for k in done) < p.repetitions + p.warmup_runs]
        runs = plan_journal.remaining_runs(data)
        points = []
        if interrupted:
            points.append(f"The run in progress ({interrupted[0]}, {'warm-up' if interrupted[2] else 'run'} "
                         f"{interrupted[1]}) is stored as failed; it has no result.")
        if missing:
            points.append("Not available now, skipped: " + ", ".join(missing))
        session_gone = self.db.get_session(int(data["session_id"])) is None
        if session_gone:
            points.append("Its session is no longer in the database, so it cannot be resumed; Discard removes it.")
        warnings = [wl.warning for wl in left if getattr(wl, "warning", None)]
        points += first_sentences(warnings)
        text = "\n\n".join([
            f"{len(left)} test{'' if len(left) == 1 else 's'} left",
            f"{runs} run{'' if runs == 1 else 's'}, in session #{data['session_id']} of "
            f"{str(data.get('created') or '?').replace('T', ' ')[:16]}.\n"
            f"Do not use the computer while they run. To stop: the red button or {STOP_SHORTCUT}."]
            + (["Before you start:\n" + "\n".join("• " + p for p in points)] if points else []))
        details = "\n".join(["Still to run:"] + [wl.display_name for wl in left] + [""] + list(dict.fromkeys(warnings)))
        choice = self.ask_resume(with_details(text, details))
        if choice == "discard":
            plan_journal.PlanJournal(self.journal_path()).finish()
            self.status_label.setText("Interrupted plan discarded; the runs already stored stay stored.")
            self.update_resume()
            return None
        if choice != "resume":
            return None
        if session_gone:
            self.status_label.setText("The interrupted plan cannot be resumed: its session was deleted.")
            return None
        return {"data": data, "plan": plan, "done": done, "interrupted": interrupted, "left": left}

    def run_resumed(self, what: dict, tools_ready: bool = False) -> bool:
        """what: ask_to_resume's answer."""
        if self.telemetry_box.isChecked() and not tools_ready:      # the same sensors as the runs before it
            started = []

            def go():
                started.append(self.run_resumed(what, True))
                callback, self.on_not_started = self.on_not_started, None
                if callback is not None and not started[0]:
                    callback()
            self.lhm.ensure(go)
            return bool(started and started[0])
        if self.is_running():
            return False
        data, plan, done, interrupted = what["data"], what["plan"], what["done"], what["interrupted"]
        sid = int(data["session_id"])
        if not self._rest_check(what["left"], lambda: True)[0]:     # owner 2026-12-28: as at the start of any run
            return False
        self.last_session_id, self.last_summary = sid, None
        self.plan_profile = None                # a resumed plan takes no queued tests (its counts are not known)
        self._start_worker(sid, plan, float(data.get("cooldown_seconds") or 0),
                           done=done, interrupted=interrupted, stamp=data["stamp"])
        self.status_label.setText(f"Resuming session #{sid}...")
        return True

    def ask_permissions(self, workloads):
        """What the run needs from the system, asked before its 30 s rest check (owner 2026-12-25, G2 Plus: the
        password came after it, with nobody at the PC any more)."""
        if any(getattr(wl, "needs_admin", False) for wl in workloads):
            # one UAC prompt now for the whole run, so nobody has to stay at the PC (declined: each such test
            # asks for itself)
            from app.frames import admin_helper
            if admin_helper.session() is None:     # a line of games may already have one: it stays theirs
                self.status_label.setText("Asking Windows once for administrator permission for this run...")
                why = admin_helper.begin()
                self._own_helper = why is None
                if why:
                    self.status_label.setText(f"No administrator helper ({why}); each test that needs it will ask.")
        if not self.line_password:              # a line asked at its start, for all its tests
            self.ask_password()

    def ask_password(self):
        """Linux: CPU package power needs root since the CVE-2020-8694 fix: one password for the whole run."""
        from app.telemetry import rapl_helper
        if (self.telemetry_box.isChecked() and rapl_helper.current() is None and not rapl_helper.kept()
                and rapl_helper.needed()):
            self.status_label.setText("Asking once for your password to read the CPU's power during this run...")
            why = rapl_helper.begin()
            if why:
                self.status_label.setText(f"CPU package power is not recorded in this run ({why}).")

    def _end_permissions(self):
        """The run is over, or was cancelled in its rest check: what it asked for ends with it (a line's stays)."""
        from app.frames import admin_helper
        if getattr(self, "_own_helper", False):
            admin_helper.end()
        self._own_helper = False
        if not self.line_password:
            from app.telemetry import rapl_helper
            rapl_helper.end()                   # the CPU power reader (Linux)

    def _start_worker(self, sid: int, plan, cooldown: float, **resume):
        self.plan_workloads = [item.workload for item in plan]
        self.worker = AutomationWorker(self.db, sid, plan, self.output_root, cooldown,
                                       self.screenshot_box.isChecked(),
                                       telemetry_sources.new_sampler if self.telemetry_box.isChecked() else None,
                                       journal=plan_journal.PlanJournal(self.journal_path()), **resume)
        self.worker.progress.connect(self._on_progress)
        runner = self.worker.runner
        left = [s for s in runner._schedule() if (s[0].workload.id, s[1], s[2]) not in runner.done]
        self.step = (0, len(left), "Starting...")
        self.worker.step.connect(self._on_step)
        self.worker.screenshot_requested.connect(self._on_screenshot_requested)
        self.worker.long_asked.connect(self._on_long_asked)
        self.worker.asks = True
        self.worker.finished_plan.connect(self._on_finished)
        self._set_running(True)
        self.on_unfinished(0)
        self.plan_started_at, self.plan_ended_at = time.monotonic(), None     # for the remote page's times
        self.worker.start()

    def set_checked(self, workload_id: str, checked: bool = True):
        for r, wl in enumerate(self.workloads):
            if wl.id == workload_id:
                self.table.item(r, 0).setCheckState(Qt.Checked if checked else Qt.Unchecked)

    def selected_workloads(self) -> list:
        # an unavailable tool is never selected, even if its box was set in code
        return [wl for r, wl in enumerate(self.workloads)
                if self.table.item(r, 0).flags() & Qt.ItemIsUserCheckable
                and self.table.item(r, 0).checkState() == Qt.Checked]

    # ---- plan --------------------------------------------------------------
    def build_plan(self, workloads, profile, extra_runs: int = 0) -> List[PlanItem]:
        # a workload with fixed_counts (warmups, runs) ignores the profile: a stress test runs once for its minutes
        # (no retry and no extra runs for it: a stress run is long and has no score to compare); one with no_warmup
        # follows the profile's runs without a warm-up (Geekbench: its own gap between workloads, each run uploads)
        plan = []
        for wl in workloads:
            fixed = getattr(wl, "fixed_counts", None)
            warmups, runs = fixed or (0 if getattr(wl, "no_warmup", False) else profile.warmup_runs,
                                      profile.repetitions)
            plan.append(PlanItem(wl, repetitions=runs, warmup_runs=warmups,
                                 timeout_seconds=_spec_value(wl, "timeout_seconds"),
                                 retries=0 if fixed else RETRIES, max_extra_runs=0 if fixed else extra_runs))
        return plan

    def run_time(self, wl) -> tuple:
        """(seconds of one run, "this PC" | "rough" | "set" | "") for the expected time before a run."""
        if callable(getattr(wl, "minutes", None)) and getattr(wl, "fixed_counts", None):
            return wl.minutes() * 60, "set"                 # a stress test: the minutes chosen
        from app.catalog import run_minutes
        from data.test_catalog import expected_minutes
        if self._typical is None:
            try:
                self._typical = self.db.typical_run_seconds() if self.db is not None else {}
            except Exception:
                logger.exception("Could not read this PC's run times")
                self._typical = {}
        minutes, source = run_minutes(wl.id, "", expected_minutes(wl.id), self._typical)
        return (minutes * 60 if minutes else None), source

    _typical = None                         # read once per plan (overview)

    def overview(self, plan: List[PlanItem], cooldown: int) -> dict:
        self._typical = None
        times = [self.run_time(p.workload) for p in plan]
        return plan_overview([{"display_name": p.workload.display_name,
                               "expected_seconds": t[0], "time_source": t[1],
                               "command": p.workload.describe_command(),
                               "repetitions": p.repetitions, "warmup_runs": p.warmup_runs,
                               "timeout_seconds": int(p.timeout_seconds),
                               "verified": _spec_value(p.workload, "verified"), "is_test": p.workload.is_test}
                              for p, t in zip(plan, times)], cooldown,
                             REST_SECONDS * sum(rests_before(p.workload) for p in plan[1:]))

    def choose_settings(self, workload) -> Optional[dict]:
        return choose_llama_settings(self, workload.settings_now())

    def report_text(self) -> str:
        """Every report of the last plan, each under its run's title, one after another."""
        parts = []
        for title, path in self.reports:
            try:
                text = path.read_text(encoding="utf-8")
                parts.append(f"## {title}\n\n" + "\n".join("###" + line[1:] if line.startswith("# ") else line
                                                         for line in text.splitlines()) + "\n")
            except OSError as e:
                parts.append(f"## {title}\n\nReport not readable: {e}\n")
        return "\n".join(parts)

    def show_report(self):
        from app.ui.llama_benchy_dialog import ReportDialog
        if self.reports:
            ReportDialog(f"Reports: session #{self.last_session_id}", self.report_text(), self).exec()

    @staticmethod
    def short_question(info: dict, workloads, warnings: List[str]) -> str:
        """What matters before a run; every command, time limit and whole warning is in the details, and so are the
        names of the tests not verified yet (owner 2026-12-24: one wall of WARNING lines)."""
        parts = [f"Run {len(workloads)} test{'' if len(workloads) == 1 else 's'}",
                 f"{info['total_runs']} run{'' if info['total_runs'] == 1 else 's'}, {info['short_time']}.\n"
                 f"Do not use the computer while they run. To stop: the red button or {STOP_SHORTCUT}."]
        points = first_sentences(warnings)
        if info["skipped"]:
            points.append("Skipped, not found: " + ", ".join(info["skipped"]))
        new = sum(1 for wl in workloads if not _spec_value(wl, "verified"))
        if new:
            points.append(f"{new} test{' is' if new == 1 else 's are'} not verified on a real computer yet.")
        if points:
            parts.append("Before you start:\n" + "\n".join("• " + p for p in points))
        return "\n\n".join(parts)

    def confirm(self, text: str) -> bool:
        from app.ui.long_question import ask_buttons
        return ask_buttons(self, "Run tests", text, [("Start", True), ("Cancel", False)], default=1) is True

    def _benchmarks_used(self, workloads) -> List[dict]:
        from app.emulation import program_arch
        from app.environment.hardware import app_data_drive
        from app.frames.provision import native_arch
        native = native_arch()
        drive = app_data_drive((self.get_environment() or {}).get("hardware"))
        return [{"name": wl.id, "display_name": wl.display_name, "version": wl.version(),
                 "executable_path": wl.executable()[0],
                 "detection_method": "tool spec " + wl.executable()[1],
                 **_arch_fields(native, program_arch(wl)),
                 **({"model": wl.model} if getattr(wl, "model", None) else {}),
                 # a disk test measures the drive of the app's data (app/storage/disk_tools.py)
                 **({"drive": drive} if drive and getattr(wl, "benchmark_type", "") == "storage" else {})}
                for wl in workloads]

    def _create_session(self, workloads, profile, conditions: Optional[dict] = None) -> int:
        from app.manifest import TRUST_RULE, build_manifest, git_commit
        name = f"Automated {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        is_test = all(wl.is_test for wl in workloads)
        sid = self.db.create_session(name, "Automated command-line runs", is_test=is_test, is_manual=False)
        manifest = build_manifest(
            {"id": sid, "name": name, "is_test": is_test, "is_manual": False},
            run_settings=profile.settings(), environment=self.get_environment(),
            benchmarks_used=self._benchmarks_used(workloads),
            commit=git_commit(), conditions=conditions, trust_rule=TRUST_RULE)
        try:
            self.db.save_session_manifest(sid, manifest)
        except Exception:
            logger.exception("Could not save session manifest")
        return sid

    def start_plan(self, tools_ready: bool = False, workloads: Optional[list] = None, profile=None,
                   extra_runs: int = 0, confirm: Optional[Callable[[str], bool]] = None,
                   settings: Optional[Dict[str, dict]] = None) -> bool:
        """Run the ticked tools, or `workloads` with `profile` (the Tests screen passes both). `confirm`: what
        answers the start question instead of the dialog (remote start: the owner pressed Start on the page).
        `settings`: {test id: its settings} already chosen (a test queued while a game ran): not asked again."""
        if self.is_running() or self.lhm.busy():
            return False
        if self.db is None or self.output_root is None:
            self.status_label.setText("No database available; nothing was run.")
            return False
        if workloads is None:
            workloads = self.selected_workloads()
        else:
            workloads = [wl for wl in workloads if wl.availability()[0]]   # never run a tool that is gone
        if not workloads:
            self.status_label.setText("Tick at least one available tool first.")
            return False
        # (not for idle power alone: it brings its own quiet readings)
        if self.telemetry_box.isChecked() and not tools_ready and not all(hasattr(wl, "new_sampler") for wl in workloads):
            # LibreHardwareMonitor for CPU sensors: asks to download/start it only when it is not running.
            started = []

            def go():
                started.append(self.start_plan(True, workloads, profile, extra_runs, confirm, settings))
                callback, self.on_not_started = self.on_not_started, None
                if callback is not None and not started[0]:
                    callback()                       # cancelled after the wait: whoever waits for this run is told
            self.lhm.ensure(go)
            return bool(started and started[0])      # empty: it asks or downloads first, the run starts later
        chosen = {}
        for wl in workloads:
            if hasattr(wl, "configure") and getattr(wl, "asks_settings", True):   # llama-benchy: chosen every plan
                picked = (settings or {}).get(wl.id) or self.choose_settings(wl)
                if not picked:
                    self.status_label.setText("No llama-benchy settings chosen; nothing was run.")
                    return False
                wl.configure(picked)
                chosen[wl.id] = picked
        profile = profile or self.get_profile()
        plan = self.build_plan(workloads, profile, extra_runs)
        for item in plan:
            item.settings = chosen.get(item.workload.id)      # kept in the journal to resume after a crash
        info = self.overview(plan, int(profile.cooldown_seconds))
        details = (info["text"] + f"\n\nRun settings from profile {profile.name!r}. A new session is created. "
                f"Emergency stop: the red button or {STOP_SHORTCUT}.")
        details += ("\n\nA run that fails is stored as failed and run once more."
                 + (f" Up to {extra_runs} extra run(s) are added until the average of every score is known to "
                    f"±{AVERAGE_WITHIN:g}%." if extra_runs and any(p.max_extra_runs for p in plan) else ""))
        warnings = [wl.warning for wl in workloads if getattr(wl, "warning", None)]
        if warnings:
            details += "\n\nWARNING: " + "\n".join(warnings)
        text = with_details(self.short_question(info, workloads, warnings), details)
        ready, now = self._rest_check(workloads, lambda: (confirm or self.confirm)(text))
        if not ready:
            return False
        sid = self._create_session(workloads, profile, now)
        self.last_session_id, self.last_summary = sid, None
        self.plan_profile, self.plan_extra_runs = profile, extra_runs      # what a queued test gets (Queue next)
        self._start_worker(sid, plan, profile.cooldown_seconds)
        self.status_label.setText(f"Running in session #{sid} ({info['total_runs']} runs)...")
        return True

    def run_once_more(self, sid: int, wl, run_index: int, tools_ready: bool = False) -> bool:
        """One more measured run of a test in its finished session (a typed score: its average is known only after
        the runs), with the same sensors, password and rest check before it as the first ones."""
        from app.library.readings import session_folder
        if self.is_running() or self.lhm.busy() or self.db is None or not wl.availability()[0]:
            return False
        folder = session_folder(self.output_root, sid, (self.db.get_session(sid) or {}).get("created_at"))
        if folder is None:                          # its readings must stand beside the other runs'
            self.status_label.setText("The run folder of this session is gone; no run was added.")
            return False
        if self.telemetry_box.isChecked() and not tools_ready:
            started = []

            def go():
                started.append(self.run_once_more(sid, wl, run_index, True))
                callback, self.on_not_started = self.on_not_started, None
                if callback is not None and not started[0]:
                    callback()
            self.lhm.ensure(go)
            return bool(started and started[0])
        if not self._rest_check([wl], lambda: True)[0]:
            return False
        plan = [PlanItem(wl, repetitions=run_index, warmup_runs=0, timeout_seconds=_spec_value(wl, "timeout_seconds"),
                         retries=RETRIES)]
        self.last_session_id, self.last_summary = sid, None
        self.plan_profile = None                    # takes no queued tests, like a resumed plan
        self._start_worker(sid, plan, 0, done={(wl.id, i, False) for i in range(1, run_index)},
                           stamp=folder.name.split("_", 2)[2])
        self.status_label.setText(f"Running in session #{sid} (one more run)...")
        return True

    def _rest_check(self, workloads, confirm: Callable[[], bool]) -> Tuple[bool, Optional[dict]]:
        """The start question, what the run needs from the system, then the 30 s rest check: (go on, the conditions)."""
        from app.environment import conditions as pc_now
        # owner 2026-12-14: asked BEFORE the 30 s rest check; then it starts by itself when every check is OK, and
        # only a CHECK stops it with a simple window (check_dialog): one Yes, then nobody has to stay at the PC
        self.asking = True
        try:
            confirmed = confirm()
            if confirmed:
                self.ask_permissions(workloads)
            now = None
            self.check_timed_out = False          # a new run: its own 4 + 4 minutes when nobody answers
            while confirmed:
                from app.ui.tests_page import RestStopped, resting
                try:
                    # KDE's input question only when a test presses keys (GEEKOM 2027-01-02: it held back a line of
                    # 28 tests that never touch the mouse)
                    unasked = {} if any(getattr(wl, "sends_input", False) for wl in workloads) else \
                        {"kde": lambda: None}
                    now = pc_now.timed_check(tick=resting(self.window(), [wl.id for wl in workloads], self), **unasked)
                    if workloads and all(wl.id == "idle_power" for wl in workloads):
                        now["items"] = pc_now.idle_items(now["items"], os.cpu_count())
                    # a program that runs once only (PassMark 12, Olares One 2026-12-29: its window stood open and all
                    # 49 runs failed at once)
                    still_open = [getattr(wl, "open_item", lambda: None)() for wl in workloads]
                    now["items"] = now["items"] + list({i["name"]: i for i in still_open if i}.values())
                except RestStopped:               # Stop during the rest check: nothing is run
                    now, confirmed = None, False
                except Exception:                 # a check that fails must never stop a run
                    logger.exception("Could not read the PC's conditions")
                    now = None
                self.rest_left = None
                from app.ui.tests_page import rest_done
                if rest_done(self.window()):      # Stop in its last second
                    confirmed = False
                if not confirmed:
                    break
                from app.ui import check_dialog
                if not check_dialog.problems((now or {}).get("items")):
                    break
                choice = self.ask_check(now["items"])
                if choice == check_dialog.RUN:
                    break
                if choice == check_dialog.CANCEL:
                    confirmed = False
        finally:
            self.asking = False
            self.check_question = None
        if not confirmed:
            from app.ui.tests_page import rested
            rested(self.window(), False)
            self._end_permissions()
            self.status_label.setText("Cancelled; nothing was run.")
            return False, None
        return True, now

    def can_queue(self) -> bool:
        """A plan started from this panel runs: tests can be queued into it (not a resumed one: its counts are
        not known here), nor beside a test whose score is typed."""
        return (self.is_running() and getattr(self, "plan_profile", None) is not None and not self.typed_runs()
                and not self.worker.stop_event.is_set())

    def typed_runs(self) -> bool:
        """A test whose score is typed runs: it is alone from its start to its score (owner 2026-12-25). So is one
        tried again after it hung the graphics card (owner 2027-01-02)."""
        return self.is_running() and any(getattr(wl, "typed_score", False) is True or getattr(wl, "hung_before", False) is True
                                         for wl in getattr(self, "plan_workloads", []))

    def queue_workloads(self, workloads) -> Tuple[List[str], Dict[str, str]]:
        """Queue next (owner, 2026-10-23): add tests to the plan going on, with its counts; they run after the
        planned ones, in the same session and report. (names queued, {name: why not})."""
        refused: Dict[str, str] = {}
        if not self.can_queue():
            return [], {wl.display_name: "no run is going on" for wl in workloads}
        ready, back = [], []
        for wl in workloads:
            if self.worker.runner.undrop(wl.id):
                back.append(wl.display_name)    # taken out of the line earlier: back in its place
            elif not wl.availability()[0]:
                refused[wl.display_name] = "not available"
            elif hasattr(wl, "configure") and getattr(wl, "asks_settings", True):
                settings = self.choose_settings(wl)
                if not settings:
                    refused[wl.display_name] = "no settings chosen"
                    continue
                wl.configure(settings)
                ready.append((wl, settings))
            else:
                ready.append((wl, None))
        if not ready:
            return back, refused
        plan = self.build_plan([wl for wl, _ in ready], self.plan_profile, self.plan_extra_runs)
        for item, (_, settings) in zip(plan, ready):
            item.settings = settings
        taken, why = self.worker.runner.queue(plan)
        names = {item.workload.id: item.workload.display_name for item in plan}
        refused.update({names[wid]: text for wid, text in why.items()})
        if taken:
            self.plan_workloads += [item.workload for item in taken]
            try:
                self.db.add_manifest_benchmarks(self.last_session_id,
                                                self._benchmarks_used([item.workload for item in taken]))
            except Exception:
                logger.exception("Could not store the queued tests in the session manifest")
            done, total, text = self.step
            self.step = (done, total + sum(item.repetitions + item.warmup_runs for item in taken), text)
        return back + [item.workload.display_name for item in taken], refused

    def run_progress(self):
        """(fraction done, seconds left) of the run going on now, for a workload that knows it (a stress test
        runs for set minutes), else None."""
        for wl in getattr(self, "plan_workloads", []):
            progress = getattr(wl, "progress", None)
            if progress is not None:
                return progress
        return None

    def is_running(self) -> bool:
        return self.worker is not None and self.worker.isRunning()

    def emergency_stop(self):
        if self.is_running():
            self.worker.stop()
            self.status_label.setText("Stopping: the current run is being terminated...")

    def drop_queued(self, wid: str) -> Optional[str]:
        """Skip on a test in line: out of the plan before it starts. None when done, else why not."""
        if not self.is_running():
            return "no run is going on"
        runner = self.worker.runner
        runs = runner.not_run_yet(wid)[0]
        why = runner.drop(wid)
        if why is None and runs:                # the count goes down at once, not when the run reaches it
            done, total, text = self.step
            self.step = (done, max(done, (total or 0) - runs), text)
        return why

    def skip_test(self):
        """Skip button: only the test going on ends (stored as skipped); the rest of the plan goes on."""
        if self.is_running():
            self.worker.skip()

    def shutdown(self, wait_ms: int = 15000):
        """Called from closeEvent: stop and wait (the child tree is terminated within ~5 s)."""
        if self.is_running():
            self.worker.stop()
            self.worker.wait(wait_ms)
        from app.frames import admin_helper
        admin_helper.end()
        from app.telemetry import rapl_helper
        rapl_helper.end(force=True)

    def _set_running(self, running: bool):
        self.run_btn.setEnabled(not running)
        self.reload_btn.setEnabled(not running)
        self.table.setEnabled(not running)
        self.telemetry_box.setEnabled(not running)
        self.stop_btn.setEnabled(running)
        self.resume_btn.setEnabled(not running)

    @Slot(str)
    def _on_progress(self, message: str):
        self.status_label.setText(message)

    @Slot(int, int, str)
    def _on_step(self, done: int, total: int, text: str):
        try:                                    # a test taken out of the line is not counted while it waits
            total -= self.worker.runner.dropped_runs()
        except Exception:
            pass
        self.step = (done, max(done, total), text)
        if self.on_step_report is not None:
            try:
                self.on_step_report(done, total, text)
            except Exception:                   # a report never stops the run
                logger.exception("Could not write a test's report")

    @Slot(str, object)
    def _on_screenshot_requested(self, path: str, done: threading.Event):
        try:
            screen = QGuiApplication.primaryScreen()
            if screen is not None:
                screen.grabWindow(0).save(path, "PNG")
        except Exception:
            logger.exception("Screenshot failed")
        finally:
            done.set()

    long_question = None                    # (text, answer, box) while a long test's question waits
    check_question = None                   # the CHECK window before a run (check_dialog), also answered on the phone

    def ask_check(self, items) -> str:
        from app.ui import check_dialog
        choice, self.check_timed_out = check_dialog.ask(self, items, lambda d: setattr(self, "check_question", d),
                                                        getattr(self, "check_timed_out", False))
        return choice

    def answer_check(self, choice: str) -> bool:
        """The CHECK window's answer from the phone; False when it is not open."""
        dialog, self.check_question = self.check_question, None
        return dialog is not None and dialog.answer(choice)

    @Slot(str, object)
    def _on_long_asked(self, text: str, answer: dict):
        """Asked at the PC and on the phone page (owner, 2026-11-17); the first answer counts, the other closes."""
        box = QMessageBox(QMessageBox.Question, "This test takes long",
                          text + ".\n\nGo on and wait for all its runs?", QMessageBox.Yes | QMessageBox.No, self)
        box.setDefaultButton(QMessageBox.Yes)
        self.long_question = (text, answer, box)
        box.finished.connect(lambda _code: self.answer_long(box.standardButton(box.clickedButton()) == QMessageBox.Yes))
        box.left = LONG_ASK_SECONDS
        box.countdown = QTimer(box)

        def tick():
            box.left -= 1
            if box.left <= 0:
                box.countdown.stop()
                self.answer_long(True)
            else:
                box.setInformativeText(f"Goes on by itself in {box.left} s.")
        box.countdown.timeout.connect(tick)
        box.setInformativeText(f"Goes on by itself in {box.left} s.")
        box.countdown.start(1000)
        box.open()

    def answer_long(self, go_on: bool) -> bool:
        """The long test's answer (PC or phone); False when no question waits."""
        if self.long_question is None:
            return False
        _text, answer, box = self.long_question
        self.long_question = None
        answer["go_on"] = go_on
        answer["done"].set()
        box.close()
        return True

    @Slot(object)
    def _on_finished(self, summary):
        self.answer_long(False)                 # stopped while it asked: the question goes away
        self._end_permissions()
        self.plan_ended_at = time.monotonic()
        self._set_running(False)
        self.last_summary = summary
        self.reports = find_reports(summary)
        self.report_btn.setEnabled(bool(self.reports))
        if isinstance(summary, RunSummary):
            counts = {}
            for rec in summary.records:
                counts[rec.result.status] = counts.get(rec.result.status, 0) + 1
            parts = ", ".join(f"{n} {status}" for status, n in sorted(counts.items())) or "no runs"
            text = f"Session #{self.last_session_id} done: {parts}."
            if summary.stopped:
                text += f" Stopped; {summary.not_started} run(s) not started."
            try:
                averages = averages_text(plan_averages(self.db.get_runs(self.last_session_id, include_test=True)))
            except Exception:
                logger.exception("Could not compute the averages")
                averages = ""
            if averages:
                text += "\n" + averages
        else:
            text = f"Session #{self.last_session_id}: {summary}"
            notify.failed("The run", summary)
        self.status_label.setText(text)
        self.update_resume()
        self.on_session_changed()
        if self.on_plan_finished is not None and self.last_session_id is not None:
            callback, self.on_plan_finished = self.on_plan_finished, None     # one plan, one callback
            callback(self.last_session_id, text)
        else:                                   # started from Advanced: no line of tests follows
            notify.run_over(bool(getattr(summary, "stopped", False)))
        if isinstance(summary, RunSummary) and self.on_failures is not None:
            failed = failed_tests(summary.records)
            if failed:
                names = {wl.id: wl.display_name or wl.id for wl in self.workloads}
                self.on_failures(f"Did not complete: {', '.join(names.get(i, i) for i in failed)}.",
                                 self.last_session_id)
