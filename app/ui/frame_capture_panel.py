"""Run tab section for frame capture with PresentMon (Phase 6).

The user selects the official PresentMon once (kept in settings.json), starts the
game themselves, picks its process, and confirms. Each capture run shows a UAC
prompt; the app stays non-elevated. Runs go through AutomationWorker (QThread) into a new
session: score = average FPS, 1% low and the other numbers in result_metrics.

The process list is read in a worker thread and shown only; just the chosen
process name (and pid for the capture) is used, nothing else is stored.

"Benchmark game..." does it all for one installed Steam game (app/frames/game_benchmark.py): one
UAC prompt for PresentMon, the game is launched through Steam, its process is found by itself, and
the warmup and measured windows are captured and stored without any further step.
"""

import dataclasses
import logging
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from PySide6.QtCore import QThread, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QSpinBox, QVBoxLayout,
)

from app import notify
from app.automation.runner import PlanItem, RunSummary
from app.automation.workload import WorkloadResult
from app.frames import provision
from app.frames.presentmon import (
    CAPTURE_FLAGS_VERIFIED, SETTING_KEY, FrameCaptureWorkload, check_presentmon_path,
)
from app.paths import get_data_dir, load_settings, save_setting
from app.short_text import MORE, with_details
from app.telemetry import sources as telemetry_sources
from data.game_routes import route_for
from data.game_start_keys import ends_at_loading, menu_steps_for, start_keys_for
from app.ui.automation_panel import STOP_SHORTCUT, TELEMETRY_TIP, AutomationWorker

logger = logging.getLogger(__name__)


REMOTE_WARNING = ("WARNING: this is a Remote Desktop session. PresentMon recorded no frames in one on the "
                  "test machine; run the capture at the computer's own screen.")
# asked once, the first time a game is benchmarked on Linux (the owner's choice of 2026-10-19)
LINUX_CONSENT_TEXT = ("Measure games with MangoHud?\n\n"
                      "The app starts Steam itself with MangoHud on, for that Steam only; a Steam already open is asked "
                      "to exit first, so close your own games. Nothing in Steam's or MangoHud's settings is changed. "
                      "You are asked only this once." + MORE +
                      "Game benchmarks on Linux measure with MangoHud. For that, the app starts Steam itself, "
                      "with MangoHud switched on for that Steam only (the environment variable MANGOHUD=1 and the "
                      "app's own MangoHud settings). Nothing in Steam's settings or your MangoHud settings is "
                      "changed, and nothing stays switched on after that Steam exits.\n\n"
                      "Several games in a row use that same Steam. If Steam is already open without MangoHud "
                      "(opened by you), the app asks it to exit by itself (steam -shutdown, like Steam menu > "
                      "Exit) and starts it again with MangoHud; close your own games first. While that Steam is "
                      "open, other Vulkan games you start from it also load MangoHud, without its overlay.")


def is_remote_session() -> bool:
    """True inside a Remote Desktop session (GetSystemMetrics SM_REMOTESESSION); False elsewhere or on error."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.user32.GetSystemMetrics(0x1000))
    except (OSError, AttributeError):
        return False


def read_os_release(path: str = "/etc/os-release") -> dict:
    """KEY=value pairs of /etc/os-release ({} when missing)."""
    data = {}
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.startswith("#"):
                key, value = line.split("=", 1)
                data[key.strip()] = value.strip().strip('"')
    except OSError:
        pass
    return data


def run_commands(commands: List[List[str]], runner: Optional[Callable] = None) -> str:
    """Run each argv in order (no shell); stop at the first failure. pkexec 126/127 = prompt declined; sudo -A
    (app/install/linux_admin.py) says so on its error output. Several commands as root ask for one password together
    (app/install/one_password.py), unless a line of installs asked already."""
    from app.install import one_password
    from app.install.linux_admin import as_root
    from app.telemetry.rapl_helper import allowed_packages, only_packages
    roots = [rest for rest in map(as_root, commands) if rest is not None]
    if (runner is None and len(roots) > 1 and not one_password.helping() and not one_password.declined()
            and all(only_packages(rest, allowed_packages()) for rest in roots)):
        one_password.begin(commands)
        try:
            return _run_each(commands, subprocess.run)
        finally:
            one_password.end()
    return _run_each(commands, runner or subprocess.run)


def _run_each(commands: List[List[str]], runner: Callable) -> str:
    from app.install import one_password
    from app.install.linux_admin import as_root, is_sudo
    from app.telemetry import rapl_helper
    for argv in commands:
        # owner 2026-12-13: with Remote mode on, the helper its password started runs the app's own installs (no
        # prompt at the PC); anything it refuses asks as before
        helper = rapl_helper.current() if argv and argv[0].endswith("pkexec") else None
        rest = as_root(argv)
        if rest is not None and one_password.declined():
            return one_password.DECLINED
        res = one_password.run(rest) if rest is not None else None
        if res is None and helper is not None:
            res = helper.run_root(argv[1:])
        try:
            res = res or runner(argv, capture_output=True, text=True, timeout=900)
        except Exception as e:
            return f"failed: {e}"
        if res.returncode in (126, 127) and argv and argv[0].endswith("pkexec"):
            return one_password.DECLINED
        said = (res.stderr or "").lower()
        if res.returncode != 0 and is_sudo(argv) and ("no password was provided" in said
                                                         or "a password is required" in said):
            return "cancelled (password window closed)"
        if res.returncode != 0 and is_sudo(argv) and ("incorrect password" in said or "password attempts" in said):
            return "the password was not accepted"
        if res.returncode != 0:
            tail = (res.stderr or res.stdout or "").strip().splitlines()[-1:] or [""]
            return f"failed (exit code {res.returncode}): {tail[0]}"
    return "done"


def list_processes() -> List[Tuple[str, int]]:
    """(name, pid) of running processes, sorted by name; never this app or system pids."""
    import psutil
    own = os.getpid()
    out = []
    for proc in psutil.process_iter(["name", "pid"]):
        name, pid = proc.info.get("name"), proc.info.get("pid")
        if name and pid not in (0, 4, own):
            out.append((name, pid))
    return sorted(out, key=lambda item: (item[0].lower(), item[1]))


def measured_span_text(spec) -> str:
    """How much of a whole benchmark is measured. SOTTR (2026-11-20): from the load into it to the load before its
    results (~178 s), more than the ~157 s its own result covers, so the same frames on every system."""
    if ends_at_loading(getattr(spec, "app_id", None)):
        return ("is measured all of it, from the load into it to the load before its results (the game's own "
                "result leaves out part of it)")
    return (f"(about {spec.benchmark_seconds} s) is measured from its start, the span the game's own result "
            f"covers")



class ProcessListWorker(QThread):
    ready = Signal(list)

    def __init__(self, lister: Callable[[], List[Tuple[str, int]]]):
        super().__init__()
        self.lister = lister

    def run(self):
        try:
            self.ready.emit(self.lister())
        except Exception:
            logger.exception("Could not list processes")
            self.ready.emit([])


class TaskWorker(QThread):
    """Runs one slow call (network, download, signature check, package install) off the GUI thread."""
    done = Signal(object)

    def __init__(self, fn: Callable[[], object]):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn())
        except Exception as e:
            logger.exception("Background task failed")
            self.done.emit(e)


def game_launch_args(app_id, forced: Optional[Dict[str, object]] = None) -> List[str]:
    """Fixed launch flags from the game's settings adapter and its menu steps, plus the forced values for
    a game forced with launch arguments (an unknown value adds nothing; ForcedSettings.apply refuses it)."""
    from app.games.settings_file import adapter_for
    from data.game_start_keys import menu_launch_args
    adapter = adapter_for(app_id)
    if adapter is None:
        return menu_launch_args(app_id)
    args = list(getattr(adapter.module, "LAUNCH_ARGS", []))
    if adapter.base == "launch" and forced:
        args += adapter.module.launch_args(forced)
    return args + [a for a in menu_launch_args(app_id) if a not in args]


def launch_url_text(spec) -> str:
    if spec.launch_args:
        return f"steam://run/{spec.app_id}//{' '.join(spec.launch_args)}/"
    return f"steam://rungameid/{spec.app_id}"


def settings_problem(rec) -> Optional[str]:
    """Why a benchmark must not start with these settings (refused or not written as asked), or None."""
    if rec.refused:
        return "settings not forced: " + "; ".join(f"{k}: {why}" for k, why in rec.refused.items())
    if rec.mismatch_before_launch:
        return "settings not as written: " + ", ".join(
            f"{k} is {a!r}, not {e!r}" for k, (e, a) in rec.mismatch_before_launch.items())
    return None


def wrong_screen(forced, capture) -> Optional[str]:
    """Why the runs did not use the chosen resolution, for a game whose screen shows it (the five games in full
    screen: Borderlands 3 2026-11-17, the others 2026-12-03); None when it matched or cannot be told (screen mode
    unknown)."""
    want = (getattr(forced, "requested", None) or {}).get("resolution")
    mod = getattr(getattr(forced, "adapter", None), "module", None)
    mode = getattr(capture, "display_mode", None)
    if not want or not getattr(mod, "SCREEN_SHOWS_RESOLUTION", False) or not mode \
            or "resolution" in (forced.record.refused or {}) or str(mode).split(" ")[0] == want:
        return None
    return f"the screen was {mode} during the benchmark, not the chosen {want}"


def mark_unverified(capture, rec, each_run: bool = False, screen: Optional[str] = None):
    """Runs measured with settings the game did not keep are not valid results (no score). each_run: each run was
    checked on its own after it (GameBenchmark.settings_guard), so a change found at the end is the last run's.
    screen: why the game did not run at the chosen resolution (wrong_screen); every run is then not valid."""
    if screen:
        for w in getattr(capture, "windows", []):
            if w.result.status == "completed":
                w.result = WorkloadResult(status="invalid", error=screen, command=w.result.command)
        capture.message += "; " + screen
    if getattr(rec, "unchecked", None):
        capture.message += "; not checked after the run: " + ", ".join(rec.unchecked)
    if rec.mismatch_after_run is None:
        why = "the game settings could not be checked after the run"
    elif rec.mismatch_after_run:
        why = "the game did not keep the forced settings: " + ", ".join(
            f"{k} was {a!r}, not {e!r}" for k, (e, a) in rec.mismatch_after_run.items())
    else:
        return
    if not (each_run and rec.mismatch_after_run):
        for w in getattr(capture, "windows", []):
            if w.result.status == "completed":
                w.result = WorkloadResult(status="invalid", error=why, command=w.result.command)
    capture.message += "; " + why


def add_conditions(capture, conditions: List[str], forced: Optional[Dict[str, object]] = None,
                   run_dir=None) -> None:
    """The test conditions on every completed window's note, for the game report (app/report.py). With run_dir (the
    settings are known to be the ones asked), also on a run the graphics card's memory was not enough for."""
    from app.frames.game_benchmark import OUT_OF_MEMORY
    parts = []
    if conditions:
        parts.append("Settings used: " + ", ".join(conditions))
    if forced:
        parts.append("Forced: " + ", ".join(f"{k} {v}" for k, v in forced.items()))
    if not parts:
        return
    for w in getattr(capture, "windows", []):
        if w.result.status == "completed":
            w.result.note = "; ".join(x for x in [w.result.note] + parts if x)
        elif run_dir is not None and str(w.result.error or "").startswith(OUT_OF_MEMORY):
            w.result.ran_with = "; ".join(([] if conditions else ["Settings used: not read"]) + parts
                                          + [f"Run folder: {run_dir}"])


class GameBenchmarkWorker(QThread):
    """Records one game benchmark, then stores its windows through AutomationRunner (no GUI access)."""
    progress = Signal(str)
    finished_plan = Signal(object)              # RunSummary, or an error str

    def __init__(self, spec, run_dir: Path, create_session: Callable, db, output_root: Path,
                 telemetry: Optional[Callable] = None, benchmark_factory: Optional[Callable] = None,
                 forced=None, saves=None, cool: Optional[Callable] = None):
        super().__init__()
        self.cool = cool                        # before the game starts: wait while the PC is hot (trust fix 3b)
        self.saves = saves                      # app.games.save_guard.SaveGuard, or None
        self.forced = forced                    # app.games.settings_file.ForcedSettings, or None
        import threading
        self.stop_event = threading.Event()
        self.spec = spec
        self.run_dir = run_dir
        self.create_session = create_session
        self.db = db
        self.output_root = output_root
        self.telemetry = telemetry
        self.benchmark_factory = benchmark_factory
        self.session_id: Optional[int] = None
        self.capture_message = ""
        self.refuse: Optional[str] = None       # why the game must not be started at all

    def stop(self):
        self.stop_event.set()

    def conditions(self, capture) -> List[str]:
        from app.games.settings_file import game_conditions
        try:
            return game_conditions(self.spec.app_id, getattr(capture, "display_mode", None),
                                   since=getattr(self, "started", None))
        except Exception:
            logger.exception("Could not read the game's settings for the report")
            return []

    def run(self):
        from app.automation.runner import AutomationRunner
        from app.frames.game_benchmark import GameBenchmark, plan_for
        if self.refuse:
            self.finished_plan.emit(f"failed: {self.refuse}")
            return
        try:
            if self.cool is not None:
                try:
                    self.cool(self.stop_event, self.progress.emit)
                except Exception:               # a wait that fails must never stop a test
                    logger.exception("Cooling wait not possible")
                if self.stop_event.is_set():
                    self.finished_plan.emit("stopped: stopped while waiting for the PC to cool; the game was not "
                                            "started")
                    return
            if self.forced is not None:
                self.progress.emit("Writing the forced game settings...")
                try:
                    rec = self.forced.apply()
                except (OSError, ValueError) as e:
                    self.forced.finish()                 # puts back whatever was written before the error
                    self.finished_plan.emit(f"failed: the game settings could not be forced ({e}); "
                                            "the game was not started")
                    return
                problem = settings_problem(rec)
                if problem:
                    self.forced.finish()
                    self.finished_plan.emit(f"failed: {problem}; your settings were put back and the game "
                                            "was not started")
                    return
            if self.saves is not None:
                self.progress.emit("Copying the game's save folder...")
                try:
                    self.saves.begin()
                except (OSError, ValueError) as e:
                    if self.forced is not None:
                        self.forced.finish()
                    self.finished_plan.emit(f"failed: {e}; the game was not started")
                    return
            factory = self.benchmark_factory or GameBenchmark
            capture, conditions, bench = None, [], None
            self.started = time.time()          # the game's own report is the one written after this
            try:
                bench = factory(self.spec, self.run_dir, self.stop_event, self.progress.emit,
                                sampler_factory=self.telemetry)
                if self.forced is not None and hasattr(bench, "settings_guard"):
                    bench.settings_guard = self.forced
                capture = bench.run()
                # what the game ran with, read before a forced file is put back (owner, 2026-10-23)
                conditions = self.conditions(capture)
            finally:
                if self.forced is not None:          # the game is closed by now: check, then put the file back
                    self.forced.finish(stopped=self.stop_event.is_set())
                if self.saves is not None:
                    note = self.saves.finish()
                    self.progress.emit(note)
                    if capture is not None:
                        capture.message = f"{capture.message}; {note}"
            if self.forced is not None:
                mark_unverified(capture, self.forced.record,
                                each_run=getattr(bench, "settings_guard", None) is not None,
                                screen=wrong_screen(self.forced, capture))
            rec = getattr(self.forced, "record", None)
            screen = wrong_screen(self.forced, capture) if rec is not None else None
            kept = rec is not None and rec.mismatch_after_run is not None and not rec.mismatch_after_run and not screen
            add_conditions(capture, conditions, getattr(self.forced, "requested", None),
                           self.run_dir if kept else None)
            if capture.status != "recorded":
                self.finished_plan.emit(f"{capture.status}: {capture.message}; nothing was stored")
                return
            self.capture_message = capture.message
            self.progress.emit(capture.message + "; storing the runs...")
            self.session_id = self.create_session(capture)
            runner = AutomationRunner(self.db, self.session_id, plan_for(capture, self.spec), self.output_root,
                                      on_progress=self.progress.emit)
            self.finished_plan.emit(runner.run())
        except Exception as e:
            logger.exception("Game benchmark failed")
            self.finished_plan.emit(f"failed: {e}")


class FrameCapturePanel(QGroupBox):
    def __init__(self, db, get_profile: Callable, get_environment: Callable[[], Optional[dict]],
                 on_session_changed: Callable[[], None] = lambda: None, data_dir: Optional[Path] = None,
                 lister: Callable[[], List[Tuple[str, int]]] = list_processes,
                 output_root: Optional[Path] = None, parent=None,
                 detector: Optional[Callable] = None, planner: Optional[Callable] = None,
                 downloader: Optional[Callable] = None, arch: Optional[str] = None,
                 platform_name: str = sys.platform, remote_check: Optional[Callable[[], bool]] = None,
                 games: Callable[[], List[dict]] = lambda: []):
        super().__init__("Frame capture (PresentMon)", parent)
        self.db = db
        self.get_profile = get_profile
        self.get_environment = get_environment
        self.on_session_changed = on_session_changed
        self.data_dir = data_dir or get_data_dir()
        self.lister = lister
        db_path = getattr(db, "db_path", None)
        if output_root is None and isinstance(db_path, str):
            output_root = Path(db_path).resolve().parent / "automation_runs"
        self.output_root = output_root
        self.workload_factory = FrameCaptureWorkload     # tests swap in a fake elevated runner
        self.platform_name = platform_name
        self.remote_check = remote_check or is_remote_session
        self.arch = arch or provision.native_arch()
        self.detector = detector or (lambda: provision.find_local(self.arch, self.data_dir,
                                                                  self._setting_path()))
        self.planner = planner or (lambda: provision.plan_download(self.arch))
        self.downloader = downloader or (lambda choice: provision.download_presentmon(choice, self.data_dir))
        self.detected: Optional[provision.Found] = None
        self._task: Optional[TaskWorker] = None
        self.command_runner = run_commands
        self.worker: Optional[AutomationWorker] = None
        self._list_worker: Optional[ProcessListWorker] = None
        self.last_session_id: Optional[int] = None
        self.last_summary = None
        self.on_game_finished: Optional[Callable[[Optional[int], object], None]] = None   # set by the Tests screen
        self.on_own_game: Optional[Callable[[Optional[int], object], None]] = None   # a game started from this panel
        self.games = games
        self._after_tool: Optional[Callable[[], object]] = None
        self.on_not_started: Optional[Callable[[], None]] = None     # the game waited (a tool, the sensors), then did not start
        self.benchmark_factory = None                    # tests swap in a fake GameBenchmark
        self.linux_which = None                          # tests swap in a fake shutil.which (Linux games)
        self.x11_check = None                            # tests swap in a fake X11 session check
        self.session_env = None                          # tests swap in a fake environment (Wayland or X11)
        self.forced_factory = None                       # tests swap in a fake ForcedSettings
        self.settings_reader = None                      # tests swap in a fake read_for_dialog
        from app.ui.game_settings_dialog import GameSettingsDialog
        self.settings_dialog_factory = lambda *a: GameSettingsDialog(*a, parent=self)
        from app.ui.game_settings_dialog import DECLARED_NOTE, NOT_RECORDED
        self.declared_dialog_factory = lambda *a: GameSettingsDialog(*a, parent=self, note=DECLARED_NOTE,
                                                                     keep=NOT_RECORDED)

        layout = QVBoxLayout(self)
        row1 = QHBoxLayout()
        self.path_label = QLabel("")
        self.path_label.setWordWrap(True)
        self.select_btn = QPushButton("Select PresentMon...")
        self.select_btn.clicked.connect(self.select_presentmon)
        row1.addWidget(self.path_label, 1)
        row1.addWidget(self.select_btn)
        layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.addWidget(QLabel("Game process:"))
        self.process_combo = QComboBox()
        self.process_combo.setMinimumWidth(260)
        row2.addWidget(self.process_combo, 1)
        self.refresh_btn = QPushButton("Refresh list")
        self.refresh_btn.clicked.connect(self.refresh_processes)
        row2.addWidget(self.refresh_btn)
        row2.addWidget(QLabel("Seconds:"))
        self.seconds_spin = QSpinBox()
        self.seconds_spin.setRange(10, 600)
        self.seconds_spin.setValue(60)
        row2.addWidget(self.seconds_spin)
        self.telemetry_box = QCheckBox("Record telemetry")
        self.telemetry_box.setChecked(True)
        self.telemetry_box.setToolTip(TELEMETRY_TIP)
        row2.addWidget(self.telemetry_box)
        from app.ui.lhm_setup import LhmPreflight
        self.lhm = LhmPreflight(lambda text: self.status_label.setText(text), self, self.data_dir,
                                arch=self.arch, platform_name=self.platform_name)
        self.capture_btn = QPushButton("Capture frames...")
        self.capture_btn.clicked.connect(lambda: self.start_capture())
        row2.addWidget(self.capture_btn)
        self.stop_btn = QPushButton(f"Emergency stop ({STOP_SHORTCUT})")
        self.stop_btn.setEnabled(False)
        self.stop_btn.setStyleSheet("QPushButton:enabled { color: white; background: #b91c1c; }")
        self.stop_btn.clicked.connect(self.emergency_stop)
        row2.addWidget(self.stop_btn)
        layout.addLayout(row2)

        row3 = QHBoxLayout()
        row3.addWidget(QLabel("Game (Steam):"))
        self.game_combo = QComboBox()
        self.game_combo.setMinimumWidth(260)
        row3.addWidget(self.game_combo, 1)
        self.game_combo.currentIndexChanged.connect(lambda _i: self._show_game_settings_state())
        row3.addWidget(QLabel("Skip first (s):"))
        self.settle_spin = QSpinBox()
        self.settle_spin.setRange(0, 600)
        self.settle_spin.setValue(30)
        self.settle_spin.setToolTip("Loading screens and menus at the start are not measured.")
        row3.addWidget(self.settle_spin)
        self.still_box = QCheckBox("Still scene")
        self.still_box.setToolTip("Games with no built-in benchmark: load your save during the skipped seconds, "
                                  "then do not touch the keyboard or mouse. A run in which they are used is "
                                  "marked invalid, so every run measures the same still scene.")
        row3.addWidget(self.still_box)
        self.game_btn = QPushButton("Benchmark game...")
        self.game_btn.setToolTip("Starts PresentMon (one UAC prompt), launches the game through Steam, finds its "
                                 "process and captures every run by itself.")
        self.game_btn.clicked.connect(lambda: self.benchmark_game())
        self.game_settings_btn = QPushButton("Game settings...")
        self.game_settings_btn.setToolTip("Graphics settings forced and checked for every benchmark of this game "
                                          "(resolution, preset, DLSS, Frame Generation, ray tracing).")
        self.game_settings_btn.clicked.connect(lambda: self.edit_game_settings())
        row3.addWidget(self.game_settings_btn)
        self.save_folder_btn = QPushButton("Save folder...")
        self.save_folder_btn.setToolTip("The selected game's save folder: copied before every benchmark of the "
                                        "game and put back after, so a benchmark save or an autosave never "
                                        "replaces yours. Nothing is deleted.")
        self.save_folder_btn.clicked.connect(lambda: self.pick_save_folder())
        row3.addWidget(self.save_folder_btn)
        row3.addWidget(self.game_btn)
        layout.addLayout(row3)

        self.status_label = QLabel("Benchmark game... does everything for a Steam game. For any other program: "
                                   "start it, refresh the list, pick its process and press Capture frames....")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self.show_path()
        self.refresh_games()
        self._show_game_settings_state()
        self.auto_detect()

    # ---- PresentMon path ------------------------------------------------------
    def is_windows(self) -> bool:
        return self.platform_name == "win32"

    def _setting_path(self) -> Optional[str]:
        settings, _ = load_settings(self.data_dir)
        value = settings.get(SETTING_KEY)
        return value if isinstance(value, str) else None

    def presentmon_path(self) -> Optional[str]:
        """The file chosen by the user, else the one found automatically (Intel install or our download)."""
        chosen = self._setting_path()
        if chosen or self.detected is None:
            return chosen
        return self.detected.path

    def show_path(self):
        if not self.is_windows():
            self.path_label.setText("PresentMon is Windows-only. On Linux the frame tool is MangoHud "
                                    "(capture with MangoHud is not implemented yet).")
            return
        path = self.presentmon_path()
        problem = check_presentmon_path(path)
        if problem:
            if self._setting_path():
                self.path_label.setText(f"PresentMon: {problem}")
            else:
                self.path_label.setText("PresentMon: not on this PC yet; Capture frames... offers to download it.")
            return
        source = "" if self._setting_path() else f" [{self.detected.source}]"
        emulated = ("  x64 build under ARM64 emulation (unverified)"
                    if self.detected is not None and self.detected.emulated else "")
        flags = "" if CAPTURE_FLAGS_VERIFIED else "  (capture flags not yet verified on this machine)"
        if self.remote_check():
            flags += "\n" + REMOTE_WARNING
        self.path_label.setText(f"PresentMon: {path}{source}{emulated}{flags}")

    # ---- automatic detection, download (Windows) and install (Linux) ------------
    def _run_task(self, fn, on_done) -> bool:
        if self._task is not None and self._task.isRunning():
            return False
        self._task = TaskWorker(fn)
        self._task.done.connect(on_done)
        self._task.start()
        return True

    def auto_detect(self):
        if self.is_windows():
            self._run_task(self.detector, self._on_detected)

    @Slot(object)
    def _on_detected(self, found):
        if isinstance(found, provision.Found) and found.path:
            self.detected = found
        self.show_path()

    def confirm_download(self, text: str) -> bool:
        from app.ui.long_question import ask_yes_no
        return ask_yes_no(self, "Install", text)

    def download_tool(self) -> bool:
        """Look again for PresentMon, else offer the download; on success the capture continues."""
        if not self.is_windows():
            self.install_mangohud()
            return False
        self.status_label.setText("PresentMon is not on this PC; looking again, then reading the official "
                                  "PresentMon release list (GitHub)...")

        def detect_or_plan():
            found = self.detector()
            if isinstance(found, provision.Found) and found.path:
                return found
            return self.planner()
        return self._run_task(detect_or_plan, self._on_planned)

    @Slot(object)
    def _on_planned(self, choice):
        if isinstance(choice, provision.Found):
            self.detected = choice
            self.show_path()
            self._continue_after_tool()
            return
        if not isinstance(choice, provision.AssetChoice) or choice.error:
            self.status_label.setText(f"Download not possible: {getattr(choice, 'error', choice)}")
            self._no_tool()
            return
        emulated = ("\n\nThis PC is ARM64. Intel publishes no native ARM64 build, so the x64 build runs "
                    "under Windows x64 emulation. This is not verified on ARM hardware." if choice.emulated else "")
        text = with_details(
                f"Frame capture needs PresentMon\n\n"
                f"It is not on this PC: {choice.size / 1048576:.1f} MB from Intel's releases on GitHub.{emulated}\n\n"
                f"No: nothing is downloaded and nothing is captured.",
                f"Download {choice.name} (PresentMon {choice.version}, {choice.size / 1048576:.1f} MB)\n"
                f"from {choice.url}\nSHA-256 {choice.sha256}\n\n"
                f"Kept only if the size, the SHA-256 published by GitHub and the Intel signature all match. "
                f"Saved under {provision.tools_dir(self.data_dir)}.")
        if not self.confirm_download(text):
            self.status_label.setText("Download cancelled; nothing was captured.")
            self._no_tool()
            return
        self.status_label.setText(f"Downloading {choice.name}...")
        self._run_task(lambda: self.downloader(choice), self._on_downloaded)

    @Slot(object)
    def _on_downloaded(self, found):
        if not isinstance(found, provision.Found) or found.error:
            self.status_label.setText(f"Download failed, nothing kept: {getattr(found, 'error', found)}")
            self._no_tool()
            return
        self.detected = found
        self.show_path()
        self.status_label.setText(f"PresentMon {found.version} ready: " + "; ".join(found.notes or ["verified"]))
        self._continue_after_tool()

    def _continue_after_tool(self):
        after = self._after_tool            # kept until it has started: the line of games waits for it (installing)
        try:
            (after or self.start_capture)()
        finally:
            if self._after_tool is after:
                self._after_tool = None
        self._waited()

    def _no_tool(self):
        self._after_tool = None
        self._waited()

    def _waited(self):
        """A tool was waited for: whoever waits for the game (its line) is told when it did not start after all."""
        if self.lhm.active() or self.installing():
            return
        callback, self.on_not_started = self.on_not_started, None
        if callback is not None and not self.is_running():
            callback()

    def install_mangohud(self, os_release: Optional[dict] = None, which: Callable = shutil.which):
        from app.frames.linux_install import mangohud_install_plan
        self._install_linux_tool("MangoHud", mangohud_install_plan, os_release, which)

    def install_tesseract(self, os_release: Optional[dict] = None, which: Callable = shutil.which):
        """Tesseract reads the game's menus for menu steps on Linux (app/frames/screen_text.py)."""
        from app.frames.linux_install import tesseract_install_plan
        from app.install import distrobox
        if distrobox.immutable() and not which("tesseract"):
            # Bazzite / Silverblue: dnf on the system fails (owner 2026-12-15: two passwords, nothing installed); the
            # app's own box gets it with no password and a starter in ~/.local/bin, as for the tests' packages
            commands, why = distrobox.commands(["tesseract", "tesseract-langpack-eng"], which=which)
            if why:
                self.status_label.setText(f"Tesseract: {why}")
                return
            text = ("Install Tesseract (reads the game's menus) in the app's own box (distrobox " + distrobox.BOX
                    + "): no password, nothing changed on the system. It takes a few minutes the first time.")
            if not self.confirm_download(text):
                self.status_label.setText("Install cancelled.")
                return
            self.status_label.setText("Installing Tesseract in the app's box... (press Benchmark again when it "
                                      "says done)")
            self._installing = "Tesseract"
            self._run_task(lambda: self.command_runner(commands), self._on_installed)
            return
        self._install_linux_tool("Tesseract", tesseract_install_plan, os_release, which)

    def _install_linux_tool(self, name: str, make_plan, os_release, which):
        plan = make_plan(read_os_release() if os_release is None else os_release, which, self.arch)
        if plan.error:
            self.status_label.setText(f"{name}: {plan.error}")
            return
        if not plan.command:
            self.status_label.setText(plan.note or f"{name} already installed.")
            return
        commands = ([plan.update_command] if plan.needs_update_first else []) + [plan.command]
        text = with_details(f"Install {name} with the system package manager?\n\nThe system asks for your password "
                            "(pkexec)." + (f"\n\n{plan.note}" if plan.note else ""),
                            "\n".join(subprocess.list2cmdline(c) for c in commands))
        if not self.confirm_download(text):
            self.status_label.setText("Install cancelled.")
            return
        self.status_label.setText(f"Installing {name}...")
        self._installing = name
        self._run_task(lambda: self.command_runner(commands), self._on_installed)

    def installing(self) -> bool:
        """A tool for the game is being installed (the game's card shows it, then the game starts)."""
        # _installing is cleared when its answer arrives (_on_installed); _after_tool: PresentMon for this start
        return bool(getattr(self, "_installing", None) or self._after_tool)

    @Slot(object)
    def _on_installed(self, result):
        name, self._installing = getattr(self, "_installing", None) or "MangoHud", None
        after, self._after_install = getattr(self, "_after_install", None), None
        self.status_label.setText(f"{name} install: {result}")
        if result == "done" and after is not None:
            self.status_label.setText(f"{name} installed; starting the game...")
            after()
        elif after is not None and getattr(self, "on_game_finished", None) is not None:
            self.on_game_finished = None        # the game never started: a later one must not open its report
        self._waited()

    def ask_presentmon_file(self) -> str:
        path, _ = QFileDialog.getOpenFileName(self, "Select the official PresentMon executable", "",
                                              "Programs (*.exe)")
        return path

    def select_presentmon(self):
        path = self.ask_presentmon_file()
        if not path:
            return
        problem = check_presentmon_path(path)
        if problem:
            self.status_label.setText(f"Not saved: {problem}")
            return
        try:
            save_setting(self.data_dir, SETTING_KEY, str(Path(path)))
        except (OSError, ValueError) as e:
            self.status_label.setText(f"Not saved: {e}")
            return
        self.show_path()
        self.status_label.setText("PresentMon path saved.")

    # ---- processes -------------------------------------------------------------
    def refresh_processes(self):
        if self._list_worker is not None and self._list_worker.isRunning():
            return
        self.refresh_btn.setEnabled(False)
        self._list_worker = ProcessListWorker(self.lister)
        self._list_worker.ready.connect(self._on_processes)
        self._list_worker.start()

    @Slot(list)
    def _on_processes(self, processes):
        self.refresh_btn.setEnabled(True)
        self.process_combo.clear()
        for name, pid in processes:
            self.process_combo.addItem(f"{name} (pid {pid})", (name, pid))
        self.status_label.setText(f"{len(processes)} processes listed (not stored).")

    # ---- capture ------------------------------------------------------------------
    def confirm(self, text: str) -> bool:
        from app.ui.long_question import ask_yes_no
        return ask_yes_no(self, "Capture frames?", text)

    def _create_session(self, workload, profile) -> int:
        from app.manifest import build_manifest, git_commit
        name = f"Frame capture {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        sid = self.db.create_session(name, f"PresentMon capture of {workload.process_name}", is_manual=False)
        settings = dict(profile.settings(), capture_seconds=workload.seconds)
        manifest = build_manifest(
            {"id": sid, "name": name, "is_test": False, "is_manual": False},
            run_settings=settings, environment=self.get_environment(),
            benchmarks_used=[{"name": workload.id, "display_name": workload.display_name,
                              "version": workload.version(), "executable_path": workload.presentmon_path,
                              "detection_method": "selected by the user"}],
            commit=git_commit())
        try:
            self.db.save_session_manifest(sid, manifest)
        except Exception:
            logger.exception("Could not save session manifest")
        return sid

    def start_capture(self, tools_ready: bool = False) -> bool:
        if self.is_running() or self.lhm.busy():
            return False
        if self.db is None or self.output_root is None:
            self.status_label.setText("No database available; nothing was captured.")
            return False
        if not self.is_windows():
            self.status_label.setText("Frame capture on Linux (MangoHud) is not implemented yet; nothing was captured.")
            return False
        target = self.process_combo.currentData()
        if not target:
            self.status_label.setText("Pick the game process first (Refresh list).")
            return False
        path = self.presentmon_path()
        problem = check_presentmon_path(path)
        if problem:
            if self._setting_path():
                self.status_label.setText(f"{problem}. Use 'Select PresentMon...' to choose it again.")
            elif not self._download_then(lambda: self.start_capture()):  # asks first; continues when ready
                self.status_label.setText("Still looking for PresentMon; press Capture frames... again in a moment.")
            return False
        if self.telemetry_box.isChecked() and not tools_ready:
            # LibreHardwareMonitor for CPU sensors: asks to download/start it only when it is not running.
            started = []
            self.lhm.ensure(lambda: started.append(self.start_capture(tools_ready=True)))
            return bool(started and started[0])      # empty: it asks or downloads first, the capture starts later
        name, pid = target
        workload = self.workload_factory(path, name, seconds=self.seconds_spin.value(), process_id=pid)
        profile = self.get_profile()
        runs = profile.warmup_runs + profile.repetitions
        text = (f"Capture {workload.seconds} s of frames from {name} (pid {pid}): "
                f"{profile.warmup_runs} warmup + {profile.repetitions} measured captures "
                f"(profile {profile.name!r}), cooldown {profile.cooldown_seconds} s.\n\n"
                f"Command (runs elevated):\n{workload.describe_command()}\n\n"
                f"Windows will show a UAC prompt for EACH of the {runs} captures; declining one cancels the rest. "
                f"Only PresentMon is started and stopped; the game is never touched.")
        text = with_details(
            f"Capture {workload.seconds} s of frames from {name}\n\n"
            f"{profile.warmup_runs} warm-up + {profile.repetitions} measured captures. Windows asks for administrator "
            f"rights for each of the {runs}; declining one cancels the rest."
            + ("" if CAPTURE_FLAGS_VERIFIED else
               "\n\nWARNING: the capture flags are not yet verified with this PresentMon (--help).")
            + (f"\n\n{REMOTE_WARNING}" if self.remote_check() else ""), text)
        if not self.confirm(text):
            self.status_label.setText("Cancelled; nothing was captured.")
            return False
        sid = self._create_session(workload, profile)
        self.last_session_id, self.last_summary = sid, None
        plan = [PlanItem(workload, repetitions=profile.repetitions, warmup_runs=profile.warmup_runs)]
        self.worker = AutomationWorker(self.db, sid, plan, self.output_root, profile.cooldown_seconds, False,
                                       telemetry_sources.new_sampler if self.telemetry_box.isChecked() else None)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished_plan.connect(self._on_finished)
        self._set_running(True)
        self.status_label.setText(f"Capturing in session #{sid}...")
        self.worker.start()
        return True

    def _download_then(self, after: Callable[[], object]) -> bool:
        self._after_tool = after
        if self.download_tool():
            return True
        self._after_tool = None
        return False

    # ---- whole game benchmark ---------------------------------------------------
    def refresh_games(self):
        """Installed Steam games (not Steam tools) from the latest discovery."""
        current = self.game_combo.currentData()
        self.game_combo.clear()
        try:
            games = [g for g in (self.games() or []) if g.get("installed") is True and g.get("kind") != "tool"]
        except Exception:
            logger.exception("Could not read the game list")
            games = []
        for game in sorted(games, key=lambda g: str(g.get("name", "")).lower()):
            self.game_combo.addItem(f"{game.get('name')} ({game.get('app_id')})", game)
        if current is not None:
            index = next((i for i in range(self.game_combo.count())
                          if (self.game_combo.itemData(i) or {}).get("app_id") == current.get("app_id")), -1)
            if index >= 0:
                self.game_combo.setCurrentIndex(index)

    def _show_game_settings_state(self):
        game = self.game_combo.currentData()
        ok = bool(game) and self.can_force(game.get("app_id"))
        self.game_settings_btn.setEnabled(bool(game) and not self.is_running())
        if not ok:
            self.game_settings_btn.setToolTip("Records the settings you set in this game (declared, not checked). "
                                              "Forcing settings is supported for: Cyberpunk 2077, Borderlands 3, Red Dead Redemption 2, The Witcher 3, Far Cry 6, Counter-Strike 2, DOOM (2016).")

    def can_force(self, app_id) -> bool:
        """The game's settings can be forced here (Linux: through its Proton prefix)."""
        from app.games.proton import supported
        from app.games.settings_file import adapter_for
        return supported(adapter_for(app_id), self.platform_name)

    def declared_settings_for(self, app_id) -> Dict[str, object]:
        from app.games.settings_file import DECLARED_KEY
        if self.can_force(app_id):
            return {}
        settings, _ = load_settings(self.data_dir)
        every = settings.get(DECLARED_KEY)
        chosen = every.get(str(app_id)) if isinstance(every, dict) else None
        return dict(chosen) if isinstance(chosen, dict) else {}

    def _save_choice(self, key: str, app_id: str, selection: dict) -> bool:
        settings, _ = load_settings(self.data_dir)
        every = settings.get(key)
        every = dict(every) if isinstance(every, dict) else {}
        every[app_id] = selection
        try:
            save_setting(self.data_dir, key, every)
        except (OSError, ValueError) as e:
            self.status_label.setText(f"Game settings not saved: {e}")
            return False
        return True

    def save_folder_for(self, app_id) -> Optional[str]:
        from app.games.save_guard import SAVE_FOLDERS_KEY
        every = load_settings(self.data_dir)[0].get(SAVE_FOLDERS_KEY)
        folder = every.get(str(app_id)) if isinstance(every, dict) else None
        return str(folder) if folder else None

    def pick_save_folder(self) -> bool:
        from app.games.save_guard import SAVE_FOLDERS_KEY
        game = self.game_combo.currentData()
        if not game:
            self.status_label.setText("Pick a game first.")
            return False
        app_id = str(game.get("app_id"))
        folder = QFileDialog.getExistingDirectory(self, "Select the game's save folder",
                                                  self.save_folder_for(app_id) or "")
        if not folder:
            return False
        if not self._save_choice(SAVE_FOLDERS_KEY, app_id, folder):
            return False
        self.status_label.setText(f"Saves of this game are copied before each run and put back after: {folder}")
        return True

    def forced_settings_for(self, app_id) -> Dict[str, object]:
        from app.games.settings_file import saved_choice
        if not self.can_force(app_id):
            return {}
        settings, _ = load_settings(self.data_dir)
        return saved_choice(settings, app_id)

    def edit_game_settings(self) -> bool:
        return self._ask_game_settings() == "saved"

    def _ask_game_settings(self) -> str:
        """Show the settings window for the selected game: "saved", "cancelled" or "unavailable"."""
        from app.games.settings_file import SAVED_KEY, read_for_dialog
        from app.ui.game_settings_dialog import describe
        game = self.game_combo.currentData()
        if not game:
            return "unavailable"
        app_id = str(game.get("app_id"))
        from app.games.settings_file import DECLARED_KEY
        if not self.can_force(app_id):
            from app.ui.game_settings_dialog import DECLARED_CHOICES
            dialog = self.declared_dialog_factory(str(game.get("name")), DECLARED_CHOICES, {},
                                                  self.declared_settings_for(app_id))
            if not dialog.exec():
                return "cancelled"
            selection = dialog.selection()
            if not self._save_choice(DECLARED_KEY, app_id, selection):
                return "unavailable"
            self.status_label.setText(f"{game.get('name')}: declared settings: {describe(selection) or 'none'}")
            return "saved"
        try:
            choices, current = (self.settings_reader or read_for_dialog)(app_id, self.data_dir)
        except (OSError, ValueError) as e:
            self.status_label.setText(f"Game settings: {e}")
            return "unavailable"
        dialog = self.settings_dialog_factory(str(game.get("name")), choices, current,
                                              self.forced_settings_for(app_id))
        if not dialog.exec():
            return "cancelled"
        selection = dialog.selection()
        if not self._save_choice(SAVED_KEY, app_id, selection):
            return "unavailable"
        self.status_label.setText(f"{game.get('name')}: forced settings: {describe(selection) or 'none'}")
        return "saved"

    def select_game(self, app_id) -> bool:
        for i in range(self.game_combo.count()):
            if str((self.game_combo.itemData(i) or {}).get("app_id")) == str(app_id):
                self.game_combo.setCurrentIndex(i)
                return True
        return False

    def benchmark_game(self, tools_ready: bool = False, ask_settings: bool = True,
                       counts: Optional[Tuple[int, int]] = None, confirmed: bool = False) -> bool:
        """ask_settings False: the settings already chosen (Tests screen preset) are used without the settings
        window; counts (warm-up, measured) replace the profile's. confirmed: a game in a line of games the owner
        already started (the first one asked): no question, so the line goes on alone."""
        """PresentMon and (with telemetry) LibreHardwareMonitor first, then one confirmation; the rest is automatic."""
        if self.is_running() or self.lhm.busy():
            return False
        if self.db is None or self.output_root is None:
            self.status_label.setText("No database available; nothing was captured.")
            return False
        linux = self.platform_name.startswith("linux")
        if not self.is_windows() and not linux:
            self.status_label.setText("Game benchmarks run on Windows (PresentMon) and Linux (MangoHud).")
            return False
        game = self.game_combo.currentData()
        if not game:
            self.status_label.setText("No installed Steam game found (Steam tab, or rescan).")
            return False
        # owner 2026-12-15: a tool the game needs (MangoHud, Tesseract) is installed, then the game starts by itself
        self._after_install = lambda: self.benchmark_game(tools_ready, ask_settings, counts, confirmed=True)
        if linux:
            path = self.linux_ready()
            if path is None:
                return False
        else:
            path = self.presentmon_path()
            problem = check_presentmon_path(path)
            if problem:
                if self._setting_path():
                    self.status_label.setText(f"{problem}. Use 'Select PresentMon...' to choose it again.")
                elif not self._download_then(lambda: self.benchmark_game(tools_ready, ask_settings, counts, confirmed)):
                    self.status_label.setText("Still looking for PresentMon; press Benchmark game... again in a "
                                              "moment.")
                return False
        if self.is_windows() and self.telemetry_box.isChecked() and not tools_ready:
            started = []

            def go():
                started.append(self.benchmark_game(tools_ready=True, ask_settings=ask_settings, counts=counts,
                                                   confirmed=confirmed))
                callback, self.on_not_started = self.on_not_started, None
                if callback is not None and not started[0]:
                    callback()                  # cancelled after the wait, as in AutomationPanel.start_plan
            self.lhm.ensure(go)
            return bool(started and started[0])
        from app.frames.game_benchmark import GameBenchmarkSpec
        profile = self.get_profile()
        if counts is not None:
            profile = dataclasses.replace(profile, warmup_runs=counts[0], repetitions=counts[1])
        appids = [str(g.get("app_id")) for g in (self.games() or [])]
        spec = GameBenchmarkSpec(game_name=str(game.get("name")), app_id=str(game.get("app_id")),
                                 install_path=str(game.get("install_path")), discovered_appids=appids,
                                 presentmon_path=path, seconds=self.seconds_spin.value(),
                                 warmup_runs=profile.warmup_runs, repetitions=profile.repetitions,
                                 settle_seconds=self.settle_spin.value(),
                                 launch_args=game_launch_args(game.get("app_id")),
                                 start_keys=start_keys_for(game.get("app_id")),
                                 version=str(game["version"]) if game.get("version") else None)
        steps = menu_steps_for(spec.app_id)
        if steps:
            from app.frames.menu_steps import step_problems
            if step_problems(steps):
                logger.warning("Menu steps for %s not used: %s", spec.app_id, step_problems(steps))
            else:
                spec.steps = steps
                from data.game_start_keys import benchmark_seconds_for, quit_steps_for, relaunches_for
                spec.benchmark_seconds = benchmark_seconds_for(spec.app_id)
                quit_steps = quit_steps_for(spec.app_id)
                spec.quit_steps = None if not quit_steps or step_problems(quit_steps, marked=False) else quit_steps
                spec.relaunches = relaunches_for(spec.app_id)
        route = route_for(spec.app_id)
        if route:
            from app.frames.route import route_problems
            if route_problems(route):
                logger.warning("Route for %s not used: %s", spec.app_id, route_problems(route))
            else:
                # nothing before the route starts is measured, and it does not start inside the skipped seconds: they
                # are for the menus and the save (God of War needed 120 s, owner 2026-12-22)
                spec.settle_seconds = max(spec.settle_seconds, int(route["loop_from"]))
                spec.route = dict(route, loop_from=spec.settle_seconds)
                # whole passes, so every run measures the same part of the route
                spec.seconds = -(-spec.seconds // route["loop_seconds"]) * route["loop_seconds"]
        # a still scene is only for a game the app does not drive itself (no menu steps, keys or route)
        spec.still = bool(self.still_box.isChecked() and not linux and not (spec.steps or spec.start_keys or spec.route))
        if linux and (spec.steps or spec.start_keys or spec.route) and not self.linux_steps_ready(spec):
            return False
        self._after_install = None
        fitted = None
        whole = spec.whole_benchmark      # measured whole, once per launch (Linux too: owner, 2026-11-19)
        if spec.steps and spec.benchmark_seconds and not whole:
            from app.frames.game_benchmark import fit_to_benchmark
            fitted = fit_to_benchmark(spec, spec.benchmark_seconds)
        total = spec.settle_seconds + spec.seconds * spec.count
        from app.games.settings_file import adapter_for
        from app.ui.game_settings_dialog import describe
        if (ask_settings and self.can_force(spec.app_id)
                and self._ask_game_settings() == "cancelled"):
            self.status_label.setText("Cancelled; nothing was started.")
            return False
        # Linux: a Proton game's settings are read and written inside its Wine prefix (app/games/proton.py)
        forced_values = self.forced_settings_for(spec.app_id)
        declared = self.declared_settings_for(spec.app_id)
        spec.launch_args = game_launch_args(spec.app_id, forced_values)
        by_launch = getattr(adapter_for(spec.app_id), "base", None) == "launch"
        from app.frames.game_benchmark import is_remote_session
        remote = ("WARNING: this is a Remote Desktop session. The game draws to the remote screen (for example "
                  "32 Hz), so its FPS is not this PC's: the runs are recorded but stored as invalid, without a "
                  "score. Run it at the PC itself (or after disconnecting Remote Desktop) for real results.\n\n"
                  if is_remote_session() else "")
        text = (remote + f"Benchmark {spec.game_name} automatically:\n\n"
                f"1. PresentMon starts elevated: ONE UAC prompt for the whole benchmark. It records only the "
                f"programs (.exe) in the game's folder:\n   {spec.install_path}\n"
                f"2. {launch_url_text(spec)} is opened."
                + (" The arguments apply to this launch only; Steam may ask you to allow them."
                   if spec.launch_args else "") + "\n"
                + (f"3. The game is started {spec.count} times, and each time its whole benchmark "
                   f"{measured_span_text(spec)}. "
                   f"The first run is the warm-up and is not counted (shaders and files load the first time); the "
                   f"other {spec.repetitions} are averaged. The game's own numbers are shown next to the app's.\n"
                   if whole else
                   f"3. The app waits about {spec.wait_seconds():.0f} s. The first {spec.settle_seconds} s of the "
                   f"game (loading, menus) are not measured, then {spec.warmup_runs} warmup + {spec.repetitions} "
                   f"measured runs of {spec.seconds} s each (profile {profile.name!r}), {total} s of game time.\n")
                + ("   The app goes through the game's menus to its built-in benchmark by itself: before each key "
                   "it reads the screen (Windows' own text recognition) and presses only when the expected word "
                   "is there, and only into the game. Measuring starts when the benchmark starts"
                   + ("." if whole else f"; the {spec.settle_seconds} s above count from then.")
                   + " If a word does not come, nothing is guessed: "
                   "the run stops and the screenshot is kept. Keep the game in front and use borderless window "
                   "or windowed mode (an exclusive full screen may read as black). These steps are not checked "
                   "on a real run yet.\n"
                   + (f"   The game's benchmark runs about {spec.benchmark_seconds} s, then shows its results; "
                      + ("its results screen is kept for the report each time." if whole else
                         "every window ends before that.")
                      + (f" Changed for this game: {fitted}." if fitted else "") + "\n"
                      if spec.benchmark_seconds else "")
                   if spec.steps else
                   f"   The app presses {', '.join(c for _, c in spec.start_keys)} in the game to reach the scene "
                   f"(only while the game is in front; these keys are not checked on a real run yet). Keep the "
                   f"game in front.\n" if spec.start_keys else
                   (f"   Still scene: load your save during the first {spec.settle_seconds} s and keep the game "
                    f"in front, then do not touch the keyboard or mouse until the game closes. The app sends "
                    f"nothing to the game; a run in which the keyboard or mouse is used is marked invalid.\n"
                    if spec.still else
                    f"   Get to the scene you want to measure during the first {spec.settle_seconds} s and keep the "
                    f"game in front.\n")) +
                f"4. Then the app closes the game: first like clicking its close button, by force after 30 s. "
                f"Unsaved progress in the game is lost. Only processes started inside the game's folder are "
                f"closed, never Steam or anything else. PresentMon then ends by itself and the runs are stored.\n\n"
                f"PresentMon: {path}")
        if forced_values and by_launch:
            text += ("\n\nForced game settings: " + describe(forced_values) + ".\nThey are passed as the launch "
                     "arguments above; nothing is written before the launch. After the run the app reads the "
                     "game's settings files to check them (runs are not valid if the game used other values; "
                     "values the files do not hold are recorded as not checked)."
                     + (" The game may save them when it closes, so its settings files are copied first and put "
                        "back afterwards." if getattr(adapter_for(spec.app_id).module, "RESTORE", False) else
                        " The app only reads that game's settings file; if the game saves the values, set them "
                        "back in its menu."))
        elif forced_values:
            text += ("\n\nForced game settings: " + describe(forced_values) + ".\nBefore the launch the app copies "
                     "the game's settings file into the run folder, writes these values and checks them; it does "
                     "not start the game if one cannot be written. After the run it checks them again (runs are "
                     "not valid if the game changed them) and puts your own file back.")
        elif declared:
            text += ("\n\nGame settings declared by you (not checked; this game's settings cannot be forced): "
                     + describe(declared) + ".")
        else:
            text += "\n\nNo game settings are forced (Game settings... to choose them); the game's own are used."
        if spec.route:
            from app.frames.route import describe_route
            text += ("\n\nRoute (the app plays the game while it measures): "
                     + describe_route(spec.route) + ".\nBefore that: " + spec.route.get("start", "load your save")
                     + ". Keys and mouse go only to the game while it is in front; held keys are released when "
                     "another window comes to the front. Do not touch the mouse or keyboard while it runs."
                     + ("" if spec.route.get("verified") else
                        "\nThis route is a draft not yet watched on a real run: watch it and stop the run if the "
                        "character does something unexpected."))
        if linux:
            text = self.linux_text(spec, profile, total, declared, forced_values, by_launch)
        save_folder = None if linux else self.save_folder_for(spec.app_id)
        if save_folder:
            text += (f"\n\nYour saves in {save_folder} are copied before the run and put back after it "
                     "(nothing is deleted).")
        text = with_details(self.short_game_text(spec, linux, remote, total, forced_values, declared, save_folder),
                            text)
        from app.environment import conditions as pc_now
        from app.ui import check_dialog
        from app.ui.tests_page import RestStopped, rest_done, rested, resting
        # owner 2026-12-15: as the tests (2026-12-14): asked BEFORE the 30 s rest check, then it starts by itself;
        # only a CHECK stops it, with the tests' simple window
        open_now = self.game_open(spec.install_path)
        if open_now:
            # owner 2026-12-15 (BC-250): Steam updated itself, started SOTTR again on its own, and the 30 s rest
            # check then measured the game as "other programs". A game already open is said plainly instead.
            say = (f"{spec.game_name} is already open ({', '.join(open_now)}). Close it, then run again. "
                   "Nothing was started.")
            self.status_label.setText(say)
            QMessageBox.information(self, "Benchmark game", say)
            return False
        if confirmed:
            logger.info("Game in a line of games, started without a question: %s", text)
        elif not self.confirm(text):
            self.status_label.setText("Cancelled; nothing was started.")
            return False
        self.user_stopped = False
        self.check_timed_out = False          # a new game: its own 4 + 4 minutes when nobody answers
        while True:
            try:
                # owner 2026-12-21: its seconds left in the line's progress line too (it read the sensors' text)
                now = pc_now.timed_check(tick=resting(self.window(), getattr(self, "rest_ids", []), self))
            except RestStopped:               # Stop during the rest check: the game is not started
                now = "stopped"
            except Exception:                 # a check that fails must never stop a run
                logger.exception("Could not read the PC's conditions")
                now = None
            self.rest_left = None
            if rest_done(self.window()) or now == "stopped":
                rested(self.window(), False)
                self.user_stopped = True        # a line of games ends here too (owner 2026-12-15)
                self.status_label.setText("Stopped; nothing was started.")
                return False
            if not check_dialog.problems((now or {}).get("items")):
                break
            choice = self.ask_check(now["items"])
            if choice == check_dialog.RUN:
                break
            if choice == check_dialog.CANCEL:
                rested(self.window(), False)
                self.status_label.setText("Cancelled; nothing was started.")
                return False
        environment = self.get_environment()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        run_dir = self.output_root / f"game_{spec.app_id}_{stamp}"

        forced = None
        if forced_values:
            from app.games.settings_file import ForcedSettings
            forced = (self.forced_factory or ForcedSettings)(spec.app_id, forced_values, run_dir, self.data_dir)

        saves = None
        if save_folder:
            from app.games.save_guard import SaveGuard
            saves = SaveGuard(spec.app_id, save_folder, run_dir, self.data_dir)

        def create_session(capture) -> int:
            return self._create_game_session(spec, profile, environment, capture, forced, declared, now)
        self.worker = GameBenchmarkWorker(spec, run_dir, create_session, self.db, self.output_root,
                                          telemetry_sources.new_sampler if self.telemetry_box.isChecked() else None,
                                          self.benchmark_factory, forced, saves,
                                          cool=lambda stop, say: pc_now.cool_down(stop, say, into=now))
        if confirmed and self.remote_check():       # in a line nobody reads the warning above
            from app.frames.game_benchmark import REMOTE_STOP
            self.worker.refuse = REMOTE_STOP
        self.last_session_id, self.last_summary = None, None
        self.worker.progress.connect(self._on_progress)
        self.worker.finished_plan.connect(self._on_finished)
        self._set_running(True)
        self.status_label.setText(f"Benchmarking {spec.game_name}...")
        self.worker.start()
        return True

    def game_open(self, folder: str) -> List[str]:
        """The names of the programs from the game's folder running now (none when it cannot be read)."""
        from app.frames.game_close import processes_in_folder
        return sorted({os.path.basename(i.exe) for i in processes_in_folder(folder).values()})

    check_question = None       # the CHECK window before a game, also answered on the phone (owner 2026-12-17)

    def ask_check(self, items) -> str:
        from app.ui import check_dialog
        try:
            choice, self.check_timed_out = check_dialog.ask(self, items, lambda d: setattr(self, "check_question", d),
                                                            getattr(self, "check_timed_out", False))
        finally:
            self.check_question = None
        return choice

    def answer_check(self, choice: str) -> bool:
        """The CHECK window's answer from the phone; False when it is not open."""
        dialog, self.check_question = self.check_question, None
        return dialog is not None and dialog.answer(choice)

    def linux_ready(self) -> Optional[str]:
        """MangoHud's path when a Linux game run can start, else None (the status says why). The first time, the
        owner is asked once whether the app may start Steam itself with MangoHud (app/frames/mangohud_run.py)."""
        from app.frames import mangohud_run as mh
        which = self.linux_which or shutil.which
        mangohud = which("mangohud")
        if not mangohud:
            self.status_label.setText("Game benchmarks on Linux measure with MangoHud, which is not installed. "
                                      "Install it, then press Benchmark game... again.")
            self.install_mangohud(which=which)
            return None
        if not load_settings(self.data_dir)[0].get(mh.CONSENT_KEY):
            if not self.confirm(LINUX_CONSENT_TEXT):
                self.status_label.setText("Not allowed; nothing was started. Game benchmarks on Linux need the app "
                                          "to start Steam with MangoHud.")
                return None
            try:
                save_setting(self.data_dir, mh.CONSENT_KEY, True)
            except (OSError, ValueError) as e:
                logger.warning("Could not save the MangoHud choice: %s", e)
        return mangohud

    def linux_steps_ready(self, spec) -> bool:
        """Menu steps / start keys on Linux need an X11 session and (for menu steps) Tesseract to read the screen;
        a missing Tesseract is offered for install, like MangoHud."""
        from app.simulation.x11_desktop import session_problem
        problem = (self.x11_check or session_problem)()
        if problem:
            self.status_label.setText(f"{spec.game_name}'s benchmark goes through its menus: {problem}. Nothing "
                                      "was started.")
            return False
        which = self.linux_which or shutil.which
        if spec.steps and not which("tesseract"):
            self.status_label.setText(f"{spec.game_name}'s benchmark goes through its menus, which the app reads "
                                      "with Tesseract (not installed). Install it, then press Benchmark again.")
            self.install_tesseract(which=which)
            return False
        return True

    def _wayland(self) -> bool:
        from app.simulation.x11_desktop import is_wayland
        return is_wayland(self.session_env)

    @staticmethod
    def _linux_route_text(route) -> str:
        from app.frames.route import describe_route
        return ("   Route (the app plays the game while it measures): " + describe_route(route) + ". Before that: "
                + route.get("start", "load your save") + ". Keys go through XTEST and the mouse turns the camera "
                "with relative moves, only while the game's window is the active one; held keys are released when "
                "another window comes to the front. Do not touch the mouse or keyboard while it runs. Not yet "
                "checked on a real Linux PC (whether the game turns its camera with these mouse moves too).\n"
                + ("" if route.get("verified") else
                   "   This route is a draft not yet watched on a real run: watch it and stop the run if the "
                   "character does something unexpected.\n"))

    @staticmethod
    def _wayland_note() -> str:
        return ("   Wayland session: the app reads the game's own window through XWayland and sends keys only while "
                "that window is in front and has the keyboard. The game must run through XWayland (Proton's "
                "default; not with PROTON_ENABLE_WAYLAND). Your desktop may ask once to allow remote input: allow "
                "it. Not yet checked on a real Wayland desktop.\n")

    def short_game_text(self, spec, linux: bool, remote: str, total: int, forced_values, declared,
                        save_folder) -> str:
        """What matters before a game's benchmark; each step, address and path is in the details."""
        from app.ui.game_settings_dialog import describe
        from app.ui.tests_page import elapsed_text
        drives = spec.steps or spec.start_keys or getattr(spec, "route", None)
        lines = [f"The game is started {spec.count} times and its whole benchmark is measured; "
                 f"{spec.warmup_runs} warm-up, not counted." if spec.whole_benchmark else
                 f"{spec.warmup_runs} warm-up + {spec.repetitions} measured runs of {spec.seconds} s, about "
                 f"{elapsed_text(total)} of game time.",
                 "The app plays by itself: keep the game in front and do not touch the mouse or keyboard." if drives else
                 f"Load the scene you want to measure in the first {spec.settle_seconds} s and keep the game in front"
                 + (", then do not touch the mouse or keyboard." if getattr(spec, "still", False) else "."),
                 "Steam is started again with MangoHud if it is open without it." if linux else
                 "Windows asks once for administrator rights (PresentMon).",
                 "The app closes the game at the end: unsaved progress in it is lost."
                 + (" Your saves are copied before and put back after." if save_folder else ""),
                 f"Game settings: {describe(forced_values)}." if forced_values else
                 f"Game settings declared by you, not checked: {describe(declared)}." if declared else
                 "Game settings: the game's own."]
        route = getattr(spec, "route", None)
        if route:
            lines.append("Before that: " + route.get("start", "load your save") + ".")
            if not route.get("verified"):
                lines.append("WARNING: the route is a draft not yet watched on a real run. Watch it and stop the run if "
                             "the character does something unexpected.")
        if self.remote_check() and not remote:
            lines.append(REMOTE_WARNING)
        return f"Benchmark {spec.game_name} automatically\n\n" + remote + "\n".join(lines)

    def linux_text(self, spec, profile, total: int, declared, forced_values=None, by_launch=False) -> str:
        from app.ui.game_settings_dialog import describe
        return (f"Benchmark {spec.game_name} automatically (Linux, MangoHud):\n\n"
                f"1. The app uses the Steam it started with MangoHud (MANGOHUD=1 and the app's own MangoHud "
                f"settings; nothing in Steam's settings is changed): if Steam is closed it starts it; if Steam is "
                f"open without MangoHud it asks it to exit first (steam -shutdown). Then it asks Steam to "
                f"launch the game (steam -applaunch {spec.app_id}"
                + (" " + " ".join(spec.launch_args) if spec.launch_args else "") + ").\n"
                + (f"2. The game is started {spec.count} times, and each time MangoHud logs its frames and its whole "
                   f"benchmark {measured_span_text(spec)}; its results page is kept for the report and the game's own numbers are shown "
                   f"next to the app's. {spec.warmup_runs} warm-up run(s) first, not counted; the other "
                   f"{spec.repetitions} are averaged. " if getattr(spec, "whole_benchmark", False) else
                   f"2. MangoHud logs every frame for about {spec.wait_seconds():.0f} s from the game's first frames. "
                   f"The first {spec.settle_seconds} s (loading, menus) are not measured, then {spec.warmup_runs} "
                   f"warmup + {spec.repetitions} measured runs of {spec.seconds} s each (profile {profile.name!r}), "
                   f"{total} s of game time. ")
                + ("The app goes through the game's menus to its built-in benchmark by itself: before each key it "
                   "reads the screen (Tesseract) and presses only when the expected word is there, and only while "
                   "the game's window is the active one (X11). Measuring starts when the benchmark starts"
                   + ("." if getattr(spec, "whole_benchmark", False) else
                      f"; the {spec.settle_seconds} s above count from then.")
                   + " If a word does not come, nothing is guessed: "
                   "the run stops and the screenshot is kept. Keep the game in front (borderless or windowed). "
                   "Not yet checked on a real Linux PC.\n" if spec.steps else
                   f"The app presses {', '.join(c for _, c in spec.start_keys)} in the game (only while it is the "
                   "active window). Keep the game in front.\n" if spec.start_keys else
                   f"Get to the scene you want to measure during the first {spec.settle_seconds} s.\n")
                + (self._linux_route_text(spec.route) if getattr(spec, "route", None) else "")
                + (self._wayland_note() if (spec.steps or spec.start_keys or getattr(spec, "route", None))
                   and self._wayland() else "")
                + f"3. Then the app closes the game: only processes started from the game's folder (for Proton: the "
                f"ones whose command line names it), politely first, by force after 30 s. Unsaved progress is "
                f"lost. Steam stays open for the next game.\n\n"
                "MangoHud works with Vulkan games: Proton games and native Vulkan ones. A native OpenGL game writes "
                "no log (the run then says so). Not yet checked on a real Linux PC.\n\n"
                + (("Forced game settings: " + describe(forced_values) + ".\n"
                    + ("They are passed as the launch arguments above; after the run the app reads the game's "
                       "settings files to check them." if by_launch else
                       "Before the launch the app copies the game's settings file (for a Proton game: inside its "
                       "own Wine prefix, steamapps/compatdata/" + str(spec.app_id) + "/pfx) into the run folder, "
                       "writes these values and checks them; after the run it checks them again and puts your own "
                       "file back. Not yet checked on a real Linux PC.")) if forced_values else
                   "Game settings declared by you (not checked): " + describe(declared) + "." if declared else
                   "No game settings are forced (Game settings... to choose them); the game's own are used."))

    def _create_game_session(self, spec, profile, environment, capture, forced=None, declared=None,
                             conditions=None) -> int:
        from app.frames.presentmon import workload_id_for
        from app.games.settings_file import declared_record
        from app.manifest import build_manifest, git_commit
        name = f"{spec.game_name} {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        process = capture.process[0] if capture.process else "?"
        mangohud = os.path.basename(spec.presentmon_path) == "mangohud"       # Linux
        tool = "MangoHud" if mangohud else "PresentMon"
        sid = self.db.create_session(name, f"Game benchmark of {spec.game_name} (Steam {spec.app_id}), "
                                           f"{tool} capture of {process}", is_manual=False)
        settings = dict(profile.settings(), capture_seconds=spec.seconds, settle_seconds=spec.settle_seconds,
                        steam_app_id=spec.app_id, game_process=process,
                        game_settings=forced.record.to_dict() if forced is not None else
                        declared_record(declared) if declared else None)
        version = None
        try:
            from app.benchmark_manager import get_pe_version
            version = None if mangohud else get_pe_version(spec.presentmon_path)
        except Exception:
            pass
        manifest = build_manifest(
            {"id": sid, "name": name, "is_test": False, "is_manual": False},
            run_settings=settings, environment=environment,
            # the game itself, by the name its runs are stored under: the report shows the game's full name
            # (owner, 2026-11-11: "Red Dead Redemption 2", not "frames_rdr2")
            benchmarks_used=[{"name": workload_id_for(capture.process[0] if capture.process else spec.game_name),
                              "display_name": spec.game_name, "version": spec.version,
                              "detection_method": f"Steam app {spec.app_id}"},
                             {"name": tool.lower(), "display_name": tool, "version": version,
                              "executable_path": spec.presentmon_path, "detection_method": "found or downloaded"}],
            commit=git_commit(), conditions=conditions)
        try:
            self.db.save_session_manifest(sid, manifest)
        except Exception:
            logger.exception("Could not save session manifest")
        return sid

    def is_running(self) -> bool:
        return self.worker is not None and self.worker.isRunning()

    def emergency_stop(self):
        if self.is_running():
            self.worker.stop()
            self.status_label.setText("Stopping: PresentMon is being terminated...")

    def shutdown(self, wait_ms: int = 15000):
        if self.is_running():
            self.worker.stop()
            self.worker.wait(wait_ms)
        if self._list_worker is not None and self._list_worker.isRunning():
            self._list_worker.wait(5000)
        if self._task is not None and self._task.isRunning():
            self._task.wait(60000)          # a download or signature check; never cut a file write short

    def _set_running(self, running: bool):
        for w in (self.capture_btn, self.select_btn, self.refresh_btn, self.process_combo, self.seconds_spin,
                  self.telemetry_box, self.game_combo, self.settle_spin, self.still_box, self.game_btn, self.game_settings_btn,
                  self.save_folder_btn):
            w.setEnabled(not running)
        if not running:
            self._show_game_settings_state()
        self.stop_btn.setEnabled(running)

    @Slot(str)
    def _on_progress(self, message: str):
        self.status_label.setText(message)

    @Slot(object)
    def _on_finished(self, summary):
        self._set_running(False)
        self.last_summary = summary
        if isinstance(self.worker, GameBenchmarkWorker):
            self.last_session_id = self.worker.session_id
        if isinstance(summary, RunSummary):
            parts = []
            for rec in summary.records:
                r = rec.result
                kind = "warmup" if rec.is_warmup else f"run {rec.run_index}"
                low = (r.metrics or {}).get("low_1pct_fps")
                if r.status == "completed":
                    parts.append(f"{kind}: {r.score:.1f} fps" + (f", 1% low {low[0]:.1f}" if low else ""))
                else:
                    parts.append(f"{kind}: {r.status} ({r.error})")
            text = f"Session #{self.last_session_id}: " + ("; ".join(parts) or "no captures")
            if summary.stopped:
                text += f". Stopped; {summary.not_started} capture(s) not started."
            short = text
            if getattr(self.worker, "capture_message", ""):
                text += f". {self.worker.capture_message}"
                # owner 2026-12-15: every menu step filled the Games screen and hid the cards; on screen only the
                # numbers and the note's first words ("4 of 4 runs reached the benchmark"), the rest on hover
                short += ". " + self.worker.capture_message.split(";")[0].rstrip(".") + "."
        else:
            text = (f"Session #{self.last_session_id}: {summary}" if self.last_session_id is not None
                    else str(summary))
            short = text
        self.status_label.setText(short if len(short) <= 400 else short[:399].rstrip() + "…")
        self.status_label.setToolTip(text)
        self.on_session_changed()
        game = isinstance(self.worker, GameBenchmarkWorker)
        event = getattr(self.worker, "stop_event", None)
        stopped = event is not None and event.is_set()
        if game and not stopped:                # a Stop or Skip is the owner's own: no note
            if isinstance(summary, RunSummary) and summary.records:
                notify.one_over(self.worker.spec.game_name, summary.records, last=True,
                                session=(self.db, self.last_session_id))
            else:
                notify.failed(self.worker.spec.game_name, getattr(self.worker, "capture_message", "") or summary)
        if self.on_game_finished is not None and game:
            callback, self.on_game_finished = self.on_game_finished, None      # one game, one callback
            callback(self.last_session_id, summary)
            return
        if self.on_own_game is not None and game:
            self.on_own_game(self.last_session_id, summary)
        notify.run_over(stopped)
