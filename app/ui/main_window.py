"""Main window and background scanning worker for DetailsBench."""

import os
import platform
import subprocess
import threading
import webbrowser
import logging
from typing import Optional, List, Dict, Any

from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QTextEdit,
    QMessageBox, QTableWidget, QTableWidgetItem,
    QHeaderView, QGroupBox, QCheckBox, QLineEdit,
    QDialog, QDialogButtonBox, QFormLayout, QComboBox, QTabWidget,
    QFrame, QFileDialog, QStackedWidget
)
from PySide6.QtCore import Qt, Signal, Slot, QThread, QTimer
from PySide6.QtGui import QColor

from app.benchmark_manager import (
    BenchmarkManager, BenchmarkInfo,
    BenchmarkStatus, BenchmarkType, launch_assisted_benchmark
)
from app.discovery.result import DiscoveryResult
from app.steam.launch import launch_and_confirm
from app.discovery.runner import discover_installed
from app.environment.adapters import select_adapter
from app.environment.profile import DETECTED, UNVERIFIED, EnvironmentProfile
from data.benchmark_definitions import (
    DEFINITIONS_BY_ID,
)

logger = logging.getLogger(__name__)


SHOW_SESSION_COMPARE = False   # the old two-session Compare Results tab (owner, 2026-10-25)


class BenchmarkWorker(QThread):
    """Background worker thread for running BenchmarkManager.scan().

    Moved out of methods into its own class as required.
    Emits Qt signals for thread-safe UI updates.
    """
    scan_started = Signal()
    scan_finished = Signal(list)
    scan_error = Signal(str)
    progress = Signal(str)
    profile_ready = Signal(object)   # EnvironmentProfile
    hardware_ready = Signal(object)  # the same profile once its parts are read (This PC shows them)
    discovery_ready = Signal(object) # DiscoveryResult

    def __init__(self, benchmark_manager: BenchmarkManager):
        super().__init__()
        self.benchmark_manager = benchmark_manager
        self._is_running = False

    def run(self):
        """Execute the benchmark scan in the background thread."""
        self._is_running = True
        self.scan_started.emit()
        try:
            self.progress.emit("Building environment profile...")
            profile = None
            try:
                profile = select_adapter().build_profile()
                self.profile_ready.emit(profile)
            except Exception:
                logger.exception("Environment profile failed; scanning without it")
            if self.isInterruptionRequested():      # the app closes: no further step
                return
            self.progress.emit("Looking for known tools and games...")
            try:
                self.discovery_ready.emit(discover_installed())
            except Exception:
                logger.exception("Installed-software discovery failed")
            if self.isInterruptionRequested():
                return
            if profile is not None:             # the parts, saved with each session (hardware library, phase 1)
                self.progress.emit("Reading the PC's parts...")
                from app.environment import hardware
                profile.hardware = hardware.capture()
                self.hardware_ready.emit(profile)
            if self.isInterruptionRequested():
                return
            self.progress.emit("Scanning system capabilities and benchmarks...")
            benchmarks = self.benchmark_manager.scan(profile)
            self.scan_finished.emit(benchmarks)
        except Exception as e:
            logger.exception("Background benchmark scan failed")
            self.scan_error.emit(str(e))
        finally:
            self._is_running = False

    def is_running(self) -> bool:
        """Check if worker is actively running."""
        return self._is_running


class LaunchWorker(QThread):
    """Background worker thread for launching benchmarks.

    Runs the entire launch pipeline (subprocess.Popen / os.startfile,
    UAC wait, and process polling) off the GUI thread.  Emits a single
    ``finished`` signal with the result dict.

    Attributes
    ----------
    finished : Signal(dict)
        Emitted with {status, message, elevation_used} when the launch
        attempt completes (success, failure, cancellation, or timeout).
    progress : Signal(str)
        Emitted with human-readable progress messages.
    """
    finished = Signal(dict)
    progress = Signal(str)

    def __init__(self, benchmark_info: BenchmarkInfo, timeout: int = 5):
        super().__init__()
        self.benchmark_info = benchmark_info
        self.timeout = timeout

    def run(self):
        """Execute the launch in the background thread."""
        try:
            self.progress.emit(f"Launching {self.benchmark_info.display_name}...")
            result = launch_assisted_benchmark(
                self.benchmark_info, confirm=True, timeout=self.timeout
            )
        except Exception as e:
            logger.exception("Launch worker failed for %s", self.benchmark_info.display_name)
            result = {
                'status': 'error',
                'message': f"Failed to launch {self.benchmark_info.display_name}: {e}",
                'elevation_used': False,
            }
        self.finished.emit(result)


class _WebLaunchWorker(QThread):
    """Lightweight worker for spawning a browser to a web benchmark URL.

    Runs subprocess.Popen / webbrowser.open off the GUI thread.

    Results are defined as:
     - launch call returned without exception  -> status "launched",
       message "Launch command accepted; page load not verified"
     - launch call raised an exception         -> status "error" with exception text
     - user cancelled before launch            -> status "cancelled"

    A process snapshot is taken only as a diagnostic note in the log;
    it is never used as proof of a successful launch because browsers
    spawn child processes (renderers) and a process-count increase does
    not prove our launch worked.
    """
    finished = Signal(dict)
    progress = Signal(str)

    def __init__(
        self, bm: BenchmarkInfo, url: str, version_str: str,
        browser_path: Optional[str] = None, browser_name: Optional[str] = None,
    ):
        super().__init__()
        self.bm = bm
        self.url = url
        self.version_str = version_str
        self.browser_path = browser_path
        self.browser_name = browser_name
        self._cancelled = False

    def cancel(self):
        """Signal that the user cancelled before the launch call."""
        self._cancelled = True

    def run(self):
        if self._cancelled:
            self.finished.emit({
                'status': 'cancelled',
                'message': f"Launch of {self.bm.display_name} was cancelled by user.",
                'elevation_used': False,
            })
            return

        try:
            self.progress.emit(f"Launching {self.bm.display_name}...")

            # Diagnostic-only process snapshot (never used as proof, and a
            # failure here must never change the launch result).
            from app.benchmark_manager import _get_process_snapshot, _has_new_process
            before = None
            try:
                before = _get_process_snapshot()
            except Exception as exc:
                logger.debug("[diagnostic] pre-launch snapshot failed: %s", exc)

            if self.browser_path:
                subprocess.Popen([self.browser_path, self.url])
            elif not webbrowser.open(self.url):
                self.finished.emit({
                    'status': 'error',
                    'message': (
                        f"Could not launch {self.bm.display_name}: "
                        f"no browser could be opened for {self.url}"
                    ),
                    'elevation_used': False,
                })
                return

            try:
                browser_exe = os.path.basename(self.browser_path) if self.browser_path else None
                if before is not None and browser_exe:
                    after = _get_process_snapshot()
                    if _has_new_process(before, after, browser_exe):
                        logger.debug(
                            "[diagnostic] new %s process seen after launch of %s",
                            browser_exe, self.bm.display_name,
                        )
                    else:
                        logger.debug(
                            "[diagnostic] no new %s process seen after launch of %s "
                            "(browser may have reused an existing process)",
                            browser_exe, self.bm.display_name,
                        )
            except Exception as exc:
                logger.debug("[diagnostic] post-launch snapshot check failed: %s", exc)

            self.finished.emit({
                'status': 'launched',
                'message': (
                    f"{self.bm.display_name} v{self.version_str} "
                    f"Launch command accepted; page load not verified: {self.url}"
                ),
                'elevation_used': False,
            })
        except Exception as e:
            self.finished.emit({
                'status': 'error',
                'message': f"Could not launch {self.bm.display_name}: {e}",
                'elevation_used': False,
            })


def _status_label(bm: BenchmarkInfo) -> str:
    """Text shown for a benchmark's status in the Library table."""
    if bm.status == BenchmarkStatus.SCAN_ERROR:
        return f"could not check: {bm.reason or 'unknown error'}"
    if bm.status == BenchmarkStatus.READY_MANUAL:
        return "assisted/manual"
    if bm.status == BenchmarkStatus.UNSUPPORTED:
        return "Unsupported on this system"
    return bm.status.value


class SteamLaunchWorker(QThread):
    """Launch one discovered Steam game off the GUI thread and confirm it.

    Emits finished({status, message, url}). stop() ends the confirmation
    wait early (reported as "unconfirmed"); processes are never killed.
    """
    finished = Signal(dict)

    def __init__(self, game: dict, discovered_appids: List[str], timeout: float = 60.0):
        super().__init__()
        self.game = game
        self.discovered_appids = discovered_appids
        self.timeout = timeout
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        import time
        from app.benchmark_manager import _get_process_snapshot
        try:
            result = launch_and_confirm(
                self.game["app_id"], self.game["install_path"], self.discovered_appids,
                snapshot=_get_process_snapshot, timeout=self.timeout, poll=1.0,
                clock=lambda: float("inf") if self._stop else time.monotonic(),
            )
        except Exception as exc:
            logger.exception("Steam launch worker failed")
            result = {"status": "error", "message": str(exc), "url": None}
        self.finished.emit(result)


ENV_FIELD_LABELS = [
    ("os_name", "OS"), ("os_version", "OS version"), ("os_build", "OS build"),
    ("native_arch", "Native architecture"), ("process_arch", "App architecture"),
    ("x64_emulated", "x64 runs emulated"), ("app_is_elevated", "App runs as administrator"),
    ("is_wsl", "Inside WSL"), ("is_virtual_machine", "Virtual machine"),
    ("cpu", "CPU"), ("ram_gb", "Memory (GB)"), ("gpu", "GPUs"),
    ("directx", "DirectX"), ("vulkan", "Vulkan"), ("opengl", "OpenGL"),
    ("display_server", "Display server"),
]


def _fmt(value: Optional[float], digits: int = 2) -> str:
    """Statistics cell text; "-" when not computable (e.g. stdev of one run)."""
    return "-" if value is None else f"{value:,.{digits}f}"


def _format_env_value(value: Any) -> str:
    if value is None:
        return "not available"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    return str(value)


def _game_is_open(app_id) -> bool:
    """A process named like the game's exe (data/steam_benchmarks.py "exe") runs; True when unsure."""
    from data.steam_benchmarks import STEAM_BENCHMARK_APPS
    exe = next((g.get("exe") for g in STEAM_BENCHMARK_APPS if str(g.get("appid")) == str(app_id)), None)
    if not exe:
        return False
    try:
        import psutil
        name = os.path.basename(str(exe)).lower()
        return any((p.info.get("name") or "").lower() == name for p in psutil.process_iter(["name"]))
    except Exception:
        return True


def end_downloads(window, wait: float = 5.0) -> None:
    """Closing the app ends a download going on (owner 2026-12-14, BC-250: Blender's launcher kept downloading after
    the app closed, then a second one ran beside it): Stop, then our own children still running are ended. An installer
    is never cut off while the app is open; when the app closes, what is left of it would have nobody to watch it."""
    import time
    import psutil
    from app.automation.process import terminate_tree
    stopped = False
    for name in ("install_flow", "run_all_flow"):
        flow = getattr(window, name, None)
        if flow is not None and getattr(flow, "busy", lambda: False)():
            stopped = True
            try:
                flow._stop()
            except Exception:
                logger.exception("Stopping %s at close", name)
    # owner 2026-12-21: with no download stopped nothing ends by itself (LibreHardwareMonitor held closing 5 s)
    deadline = time.monotonic() + (wait if stopped else 0)
    try:
        me = psutil.Process()
        again = getattr(window, "started_again", ())        # the app itself, started again (administrator, update)
        ours = lambda: [c for c in me.children() if c.pid not in again and not kept_at_close(c)]
        while ours() and time.monotonic() < deadline:
            time.sleep(0.2)                 # the download's own Stop ends it first
        for child in ours():
            logger.info("Closing: still running after %.0f s, ended: %s (%s)", wait if stopped else 0, child.name(), child.pid)    # owner 2026-12-21: closing waited 5 s, for what
            terminate_tree(child.pid)
    except psutil.Error:
        pass


def kept_at_close(proc, own_session=None) -> bool:
    """A child the app started to outlive it: Steam with MangoHud, in its own session (owner 2026-12-15, BC-250:
    closing the app waited 5 s for it and then ended Steam, and the next game run started Steam again)."""
    import os
    try:
        if "steam" in proc.name().lower():
            return True
        if hasattr(os, "getsid"):
            mine = own_session if own_session is not None else os.getsid(0)
            return os.getsid(proc.pid) != mine
    except Exception:
        return False
    return False


class MainWindow(QMainWindow):
    """Main application window for DetailsBench."""
    error_seen = Signal(str)        # an error the app did not catch, from any thread (app/app_log.py)
    winget_answered = Signal(object, object)    # (entry, install_flow.question_text's answer), from its thread
    
    def __init__(self, db: Any, system_info: dict):
        super().__init__()
        
        self.db = db
        self.system_info = system_info or {}
        self.current_session_id: Optional[int] = None
        self.environment_profile: Optional[EnvironmentProfile] = None
        self.environment_snapshot_id: Optional[int] = None
        self.discovery: Optional[DiscoveryResult] = None
        self._steam_worker: Optional[SteamLaunchWorker] = None
        
        # One shared BenchmarkManager instance attribute
        self.benchmark_manager = BenchmarkManager()
        
        # Keep background scan worker referenced as an attribute
        self._scan_worker: Optional[BenchmarkWorker] = None

        # Keep launch worker referenced; prevents concurrent launches
        self._launch_worker: Optional[QThread] = None
        
        # Window properties
        self.setWindowTitle("DetailsBench")
        self.setMinimumSize(1080, 720)
        # owner 2026-12-08: open big enough that This PC's parts show without scrolling (as before 4.3)
        screen = QApplication.primaryScreen()
        if screen is not None:
            room = screen.availableGeometry()
            self.resize(min(1500, int(room.width() * 0.92)), min(860, int(room.height() * 0.9)))
        
        # Build UI layout
        self._init_ui()
        self._recover_game_settings()

        # Automatically trigger initial background scan on startup
        self.start_scan()
    
    def _recover_game_settings(self):
        """A game run cut off last time (app closed or crashed) left the game's settings forced: put them back,
        unless that game is open now (the next run of it puts them back then)."""
        try:
            from app.games.settings_file import recover_pending
            from app.paths import get_data_dir
            lines = recover_pending(get_data_dir(), running=_game_is_open)
            from app.games.save_guard import recover_saves
            lines += recover_saves(get_data_dir(), running=_game_is_open)
        except Exception as e:                      # never block the start of the app
            lines = [f"game settings left by an interrupted run could not be checked: {e}"]
        if lines:
            self.status_label.setText(" ".join(lines)[:300])

    def _init_ui(self):
        """Initialize UI layout and components."""
        central_widget = QWidget()
        central_widget.setObjectName("central")
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(12, 12, 12, 12)
        main_layout.setSpacing(10)
        
        # --- Top Header Bar ---
        # the approved top bar (plan 4.3): the name, the pages, what the app is doing, About at the right
        from app.ui import look
        header_frame = look.mark(QFrame(), "card")
        header_layout = QHBoxLayout(header_frame)
        header_layout.setContentsMargins(14, 8, 14, 8)
        header_layout.setSpacing(4)

        title_label = QLabel("DetailsBench")
        title_label.setStyleSheet("font-size: 18px; font-weight: bold; margin-right: 16px;")

        self.status_label = look.mark(QLabel("Initializing..."), "sub")
        self.status_label.setStyleSheet("font-size: 12px;")
        
        self.rescan_btn = QPushButton("Rescan Benchmarks")
        self.rescan_btn.setFixedWidth(160)
        self.rescan_btn.clicked.connect(self.start_scan)
        
        header_layout.addWidget(title_label)
        header_layout.addSpacing(20)
        # Navigation: This PC (start) -> Tests -> Advanced (every earlier tab)
        self.nav_buttons: Dict[str, QPushButton] = {}
        for key, text in (("this_pc", "This PC"), ("tests", "Tests"), ("games", "Games"), ("results", "Results"),
                          ("advanced", "Advanced")):
            b = look.mark(QPushButton(text), "nav")
            b.setCheckable(True)
            b.clicked.connect(lambda checked=False, k=key: self.show_page(k))
            self.nav_buttons[key] = b
            header_layout.addWidget(b)
        header_layout.addSpacing(16)
        header_layout.addWidget(self.status_label, 1)
        # Light / Dark / System (app/ui/theme.py), kept in settings.json
        from app.ui import theme
        self.theme_box = QComboBox()
        for key, text in theme.CHOICES:
            self.theme_box.addItem(text, key)
        self.theme_box.setToolTip("Look of the app: the system's setting, light or dark")
        self.theme_box.setCurrentIndex(max(0, self.theme_box.findData(theme.saved())))
        self.theme_box.currentIndexChanged.connect(lambda _i: self.set_theme(self.theme_box.currentData()))
        # Rescan is the Tests screen's Refresh, Report a problem is on About
        self.problem_btn = QPushButton("Report a problem")      # owner, 2026-10-23 (app/problem_report.py)
        self.problem_btn.setToolTip("Make a problem report (a zip) and open a GitHub issue to send it to us")
        self.problem_btn.clicked.connect(lambda: self.report_problem())
        about = look.mark(QPushButton("About"), "nav")             # plan 4.3: the channel and how we test, at the right
        about.setCheckable(True)
        about.clicked.connect(lambda checked=False: self.show_page("about"))
        self.nav_buttons["about"] = about
        # owner 2026-12-08: Light / Dark / System in the top bar, as three small pills (no old-style arrow)
        self.theme_box.hide()                           # kept: it holds the choice and saves it
        self.theme_pills = {}
        for i in range(self.theme_box.count()):
            pill = look.mark(QPushButton(self.theme_box.itemText(i)), "seg")
            pill.setCheckable(True)
            pill.setChecked(i == self.theme_box.currentIndex())
            pill.clicked.connect(lambda checked=False, n=i: self.theme_box.setCurrentIndex(n))
            self.theme_pills[i] = pill
            header_layout.addWidget(pill)
        self.theme_box.currentIndexChanged.connect(
            lambda n: [p.setChecked(i == n) for i, p in self.theme_pills.items()])
        header_layout.addSpacing(10)
        header_layout.addWidget(about)
        
        main_layout.addWidget(header_frame)
        from app.ui.update_ui import UpdateBar
        self.update_bar = UpdateBar()          # shown when a newer version is out (app/ui/update_ui.py)
        main_layout.addWidget(self.update_bar)
        from app.ui.folder_bar import FolderBar
        self.folder_bar = FolderBar(self)      # shown while a picked folder is not connected
        main_layout.addWidget(self.folder_bar)
        from app.ui.resume_bar import ResumeBar
        self.resume_bar = ResumeBar(self)      # shown while a line of tests was cut short
        main_layout.addWidget(self.resume_bar)
        from app.ui.problem_report_ui import ProblemBar
        self.problem_bar = ProblemBar(lambda: self.report_problem(self.problem_session))
        self.problem_session: Optional[int] = None
        main_layout.addWidget(self.problem_bar)
        self.error_seen.connect(lambda _text: self.offer_problem_report("The app hit an error."))

        # --- Main Tabbed Views ---
        self.tabs = QTabWidget()
        
        # Dashboard, Benchmark Library and Steam are built but not shown: This PC, Tests and Games show the same
        # (owner, 2026-11-11). Their tables still fill, and the Tests and Games screens run through run_tab's panels.
        self.dashboard_tab = self._create_dashboard_tab()
        self.library_tab = self._create_library_tab()
        self.run_tab = self._create_run_tab()
        
        # 4. Session History View
        self.history_tab = self._create_history_tab()
        self.tabs.addTab(self.history_tab, "Session History")

        # 5. Compare Results View: kept but not shown, the Results library compares now (owner, 2026-10-25)
        self.compare_tab = self._create_compare_tab()
        if SHOW_SESSION_COMPARE:
            self.tabs.addTab(self.compare_tab, "Compare Results")

        # 6. Steam View
        self.steam_tab = self._create_steam_tab()

        # 7. Updates of the app itself
        from app.ui.update_ui import UpdatesTab
        self.updates_tab = UpdatesTab()

        # 8. Results library (hardware library, phase 3): its folder and what waits to be sent
        from app.ui.library_tab import LibraryTab
        self.results_library_tab = LibraryTab(lambda: self.frame_panel.data_dir, window=self)
        # Results (owner, plan 4.3): My runs and the library's devices, compare and rank; its settings under Advanced
        from app.ui.results_page import ResultsPage
        self.results_page = ResultsPage(self.results_library_tab, lambda: self.db)
        self.results_page.report_requested.connect(self.open_run_report)
        self.results_page.scores_requested.connect(self.enter_run_scores)
        self.results_page.typed_ids = lambda: {e.id for e in self.tests_page.entries if e.waits_for_typed_score()}
        self.results_page.folder_requested.connect(self.open_reports_folder)
        self.tabs.addTab(self.run_tab, "Measure any game (FPS)")  # PresentMon frame rate of any game or program
        self.tabs.addTab(self.updates_tab, "Updates")                     # the last tab (owner, 2026-10-25)
        # Advanced (owner, plan 4.3): the library settings as rows, then these tabs as cards that open
        from app.ui.advanced_page import AdvancedPage
        self.results_library_tab.settings_box.hide()        # its rows are on Advanced now
        self.advanced_page = AdvancedPage(self, self.tabs, self.results_library_tab)
        
        from app.ui.this_pc_page import ThisPcPage
        from app.ui.tests_page import TestsPage
        self.this_pc_page = ThisPcPage(self.system_info, busy=self._tests_running)
        self.this_pc_page.choose_tests.connect(lambda: self.show_page("tests"))
        self.this_pc_page.report_requested.connect(lambda: self.open_reports_folder())
        self.this_pc_page.runs_requested.connect(self.show_my_runs)
        self.tests_page = TestsPage()
        self.tests_page.rescan_requested.connect(self.start_scan)
        self.tests_page.run_requested.connect(self.run_tests)
        self.tests_page.queue_run_requested.connect(self.queue_tests)
        self.tests_page.unqueue_requested.connect(
            lambda entry: __import__("app.ui.run_tests", fromlist=["x"]).unqueue(self, entry))
        self.tests_page.unqueue_one.connect(
            lambda entry, settings: __import__("app.ui.run_tests", fromlist=["x"]).unqueue(self, entry, settings))
        self.tests_page.run_plan_requested.connect(self.run_saved_plan)
        self.tests_page.battery_requested.connect(self.battery_test)
        self.tests_page.ai_models_requested.connect(self.edit_ai_models)
        from app.ui.remote_control import RemoteControl
        self.last_report_path = None           # the last report written from the Tests screen (remote page)
        self.remote = RemoteControl(self)
        self.tests_page.remote_requested.connect(self.edit_remote_start)
        from app import elevation
        import sys
        self.tests_page.show_admin(sys.platform, elevation.is_elevated())
        self.tests_page.admin_requested.connect(self.restart_as_admin)
        if elevation.remote_on_requested():
            from PySide6.QtCore import QTimer
            from app.ui import admin_restart
            QTimer.singleShot(1500, lambda: admin_restart.remote_on_after_restart(self))
        elif elevation.remote_open_requested():
            from PySide6.QtCore import QTimer
            from app.ui import admin_restart
            QTimer.singleShot(1500, lambda: admin_restart.remote_window_after_restart(self))
        from PySide6.QtCore import QTimer as _QTimer
        from app.ui import folder_check
        # owner 2026-12-12: each start, the library and reports folders picked are checked (a NAS share not mounted)
        _QTimer.singleShot(2000, lambda: folder_check.look(self, now=True))
        from app.ui import new_pcs
        _QTimer.singleShot(3000, lambda: new_pcs.check_later(self, self.frame_panel.data_dir))
        from app.ui.install_flow import InstallFlow
        self.install_flow = InstallFlow(self)
        self.tests_page.install_requested.connect(self.install_flow.start)
        self.tests_page.lmstudio_install_requested.connect(self.install_flow.start_lmstudio)
        self.after_scan = []
        from app.ui.run_all import RunAllFlow
        self.run_all_flow = RunAllFlow(self)
        self.tests_page.run_all_requested.connect(self.run_all_flow.start)
        self.tests_page.can_queue = self.install_queue_open
        self.tests_page.can_add = self.takes_queued
        self.tests_page.waiting = lambda: __import__("app.ui.run_tests", fromlist=["x"]).line_marks(self)
        from app.ui import line_progress
        self.tests_page.line = lambda: line_progress.info(self)
        self.tests_page.game_seconds = lambda: line_progress.game_seconds(self)
        self.tests_page.queue_requested.connect(lambda entry: self.queue_install(entry))
        self.asking_winget = set()
        self.winget_answered.connect(self._on_winget_answered)
        self.tests_page.dequeue_install_requested.connect(self.dequeue_install)
        from app.ui import admin_restart as _admin
        self.tests_page.install_many_requested.connect(lambda entries: _admin.install_selected(self, entries))
        install_ids = elevation.install_requested()
        if install_ids:                     # started again as administrator for Install selected
            self.after_scan.append(lambda: _admin.install_after_restart(self, install_ids))
        from app.ui.update_ui import UpdateFlow
        self.update_flow = UpdateFlow(self, self.update_bar, self.updates_tab)   # the check at start: scripts/main.py
        from app.ui.about_page import AboutPage
        self.about_page = AboutPage()
        self.about_page.problem_requested.connect(lambda: self.report_problem())
        self.pages = QStackedWidget()
        # Tests and Games are one screen showing one section each (shared progress bar, Stop and Skip)
        self.page_widgets = {"this_pc": self.this_pc_page, "tests": self.tests_page, "games": self.tests_page,
                             "results": self.results_page, "advanced": self.advanced_page, "about": self.about_page}
        for widget in (self.this_pc_page, self.tests_page, self.results_page, self.advanced_page, self.about_page):
            self.pages.addWidget(widget)
        main_layout.addWidget(self.pages, 1)
        from app.ui import look
        self.setStyleSheet(look.sheet())            # the approved look (plan 4.3, app/ui/look.py)
        self.show_page("this_pc")

    # ---- installs waiting in line (owner, 2026-10-22; app/ui/install_flow.py) ------------------------------------
    def _queueing_flow(self):
        """The install going on that takes more downloads in line, or None (never during a test run)."""
        if self.automation_panel.is_running():
            return None
        # an install of several tests takes more in line too (owner, 2026-11-19, Fedora GEEKOM); the ones already in
        # its line stay greyed as "In line (n)" / "Installing..." (5d54271)
        for flow in (getattr(self, "install_flow", None), getattr(self, "run_all_flow", None)):
            if flow is not None and flow.queue_open():
                return flow
        return None

    def install_queue_open(self, entry=None) -> bool:
        from app.ui.install_flow import queueable
        if self._queueing_flow() is None:
            return False
        return entry is None or queueable(entry, self.tests_page.host)

    def queue_install(self, entry, remote: bool = False, question=None):
        """Install pressed during an install: asked now (at the PC; on the phone it was asked there), then in line.
        `question`: question_text's answer when it was read in a thread (winget takes seconds)."""
        from app.short_text import add_note
        from app.ui.install_flow import ask_yes, install_plan, question_text
        if not self.install_queue_open(entry):
            if question is not None:
                self.status_label.setText("The install going on has ended: press Install again.")
            return False, f"{entry.name} cannot wait in line: wait for the install going on."
        host = self.tests_page.host
        if not remote and question is None and install_plan(entry, host).get("kind") == "winget":
            if entry.id not in self.asking_winget:
                self.asking_winget.add(entry.id)
                self.status_label.setText(f"Asking Windows Package Manager about {entry.name}...")

                def ask():
                    try:
                        answer = question_text(entry, host)
                    except Exception as e:
                        answer = None, str(e)
                    self.winget_answered.emit(entry, answer)
                threading.Thread(target=ask, daemon=True, name="winget-question").start()
            return False, f"Asking Windows Package Manager about {entry.name}..."
        if not remote:
            text, why = question or question_text(entry, host)
            if text is None:
                QMessageBox.warning(self, "Install", f"{entry.name} cannot be installed by the app: {why}.")
                return False, why
            if not ask_yes(self, "Install", add_note(text, "\n\nSomething is installing now: this download waits "
                                                             "in line and starts after it.")):
                return False, "Not put in line."
        flow = self._queueing_flow()
        if flow is None:                    # it ended while the question was open
            return False, "The install going on has ended: press Install again."
        ok, text = flow.enqueue(entry, remote)
        if not ok and not remote:
            QMessageBox.information(self, "Install", text)
        return ok, text

    def _on_winget_answered(self, entry, answer):
        self.asking_winget.discard(entry.id)
        self.queue_install(entry, question=answer)

    def dequeue_install(self, entry):
        """"In line (n)" clicked: that download leaves the line before it starts (owner, 2026-11-19)."""
        flow = self._queueing_flow()
        ok, text = flow.dequeue(entry.id) if flow is not None else (False, "Nothing is installing now.")
        self.status_label.setText(text)
        return ok, text

    def queued_installs(self) -> dict:
        """{test: its place in line}, every test of a program with its program's place, as on the Tests screen."""
        flow = self._queueing_flow()
        return self.tests_page.places(flow.queued_ids()) if flow is not None else {}

    def offer_problem_report(self, text: str, session_id: Optional[int] = None):
        """The bar under the header: a test did not complete or the app hit an error. Never a window that waits:
        an unattended run (shut down after finishing) must go on."""
        self.problem_session = session_id
        self.problem_bar.offer(text)

    def report_problem(self, session_id: Optional[int] = None):
        from app.ui.problem_report_ui import ProblemDialog
        if session_id is None:
            session_id = getattr(self.automation_panel, "last_session_id", None) if hasattr(
                self, "automation_panel") else None
        if session_id is None:
            try:
                sessions = self.db.get_sessions(include_test=True)
                session_id = max((s.get("id") for s in sessions if isinstance(s.get("id"), int)), default=None)
            except Exception:
                session_id = None
        try:
            runs = self.db.get_runs(session_id, include_test=True) if session_id is not None else []
        except Exception:
            logger.exception("Could not read the session's runs for the problem report")
            runs = []
        self.problem_bar.hide()
        ProblemDialog(self, session_id, runs, self.system_info).exec()

    def set_theme(self, mode: str):
        """Show the app in the chosen look now and keep the choice."""
        from app.ui import theme
        theme.apply(mode)
        from app.ui import look
        self.setStyleSheet(look.sheet())            # the approved look in the new light or dark
        try:
            theme.save(mode)
        except (OSError, ValueError) as e:
            self.status_label.setText(f"Theme not saved: {e}")

    def _tests_running(self) -> bool:
        from app.ui import run_tests
        if getattr(getattr(self, "tests_page", None), "busy", False):
            return True                     # a run, an install or the rest check before a run
        return hasattr(self, "automation_panel") and hasattr(self, "frame_panel") and run_tests.running(self)

    def show_page(self, key: str):
        if key == "this_pc" and self.db is not None:
            from app.ui.this_pc_page import last_run
            self.this_pc_page.set_last_run(last_run(self.db))
        if key in ("tests", "games"):
            self.tests_page.set_section(key)
        self.pages.setCurrentWidget(self.page_widgets[key])
        for k, b in self.nav_buttons.items():
            b.setChecked(k == key)

    def show_my_runs(self):
        """This PC's "All my runs": always Results > My runs, whatever view was open there (owner 2026-12-08)."""
        self.results_page.show_view(0, fill=False)
        self.show_page("results")

    def show_tab(self, tab: QWidget):
        """Open one of the earlier tabs (under Advanced)."""
        self.advanced_page.show_tab(tab)
        self.show_page("advanced")

    def refresh_tests_page(self):
        """Rebuild the Tests screen from every source the app has loaded so far."""
        from app.catalog import build_catalog
        env = self.environment_profile.to_dict() if self.environment_profile else None
        workloads = getattr(self.automation_panel, "workloads", []) if hasattr(self, "automation_panel") else []
        try:
            try:
                typical = self.db.typical_run_seconds() if self.db else None
            except Exception:                 # no past times: the catalog's own
                logger.exception("Could not read this PC's run times")
                typical = None
            entries = build_catalog(workloads, self.benchmark_manager.benchmarks, self.steam_games(), env,
                                    typical=typical)
        except Exception:
            logger.exception("Could not build the test list")
            entries = []
        from app.library.failures import hung_here, not_supported
        self.tests_page.hung_here = lambda: hung_here(self.db)
        self.tests_page.driver_now = self.graphics_driver_now
        self.tests_page.not_supported = lambda: not_supported(self.db)
        self.tests_page.set_entries(entries)
        self.refresh_game_box(entries)

    def graphics_driver_now(self) -> str:
        """As a session's manifest would record it now (failures.hung_here compares them)."""
        from app.environment.conditions import mesa_version
        from app.test_report import drivers_of
        env = self.environment_profile.to_dict() if self.environment_profile else {}
        return drivers_of({"environment": env, "conditions": {"mesa": mesa_version()}})

    def refresh_game_box(self, entries: list):
        """The game settings on the Games screen (owner, plan 4.3), for the installed games; built again only when
        that list changes, so what was chosen stays."""
        from app.games import presets
        from app.ui.run_tests import GameSettings, game_of, game_presets, read_offered
        games = [g for g in (game_of(e) for e in entries if e.group == "game" and e.can_run()) if g]
        if games == getattr(self, "_game_box_games", None):
            return
        self._game_box_games = games
        box = None
        if games:
            try:
                data_dir = self.frame_panel.data_dir
                gpu = presets.main_gpu(str((self.system_info or {}).get("gpu_name") or "").split(", "))
                box = GameSettings(games, read_offered(games, data_dir), game_presets(data_dir, games), gpu)
            except Exception:
                logger.exception("Could not read the games' settings")
        from app.ui.tests_page import does_not_run, last_result
        self.tests_page.does_not_run = lambda app_id, wanted: does_not_run(self.db, app_id, wanted)
        self.tests_page.last_result = lambda test_id, app_id=None, wanted=None: last_result(self.db, test_id, app_id,
                                                                                            wanted)
        self.tests_page.set_game_box(box)

    def run_tests(self, entries: list):
        """Run one or more tests from the Tests screen (repetitions dialog, then the plan)."""
        from app.ui.run_tests import start_tests
        start_tests(self, entries)

    def takes_queued(self) -> bool:
        """Queue next is offered: a run goes on, and not one whose score is typed (that one runs alone)."""
        from app.ui.run_tests import running
        return (hasattr(self, "automation_panel") and hasattr(self, "frame_panel")
                and not self.automation_panel.typed_runs() and running(self))

    def queue_tests(self, entries: list):
        """Queue next: the ticked tests join the run going on (app/ui/run_tests.py queue_tests)."""
        from app.ui.run_tests import queue_tests
        queue_tests(self, entries)

    def edit_ai_models(self):
        """Add or remove the owner's own fixed AI models; the Tests screen is read again after a change."""
        from app.ui.ai_models_dialog import AiModelsDialog
        dialog = AiModelsDialog(self, self.frame_panel.data_dir)
        dialog.exec()
        if dialog.changed:
            self.start_scan()

    def choose_reports_folder(self):
        """Pick the folder every report goes to (app/ui/reports_folder.py)."""
        from app.ui import reports_folder
        reports_folder.choose(self, always=True)

    def edit_device_name(self):
        """Advanced > Name on reports (owner 2026-12-24)."""
        from app.ui import device_name_dialog
        device_name_dialog.ask(self)

    def edit_notifications(self):
        """Advanced > Phone notifications (owner 2026-12-15)."""
        from app.ui.notify_dialog import NotifyDialog
        NotifyDialog(self.frame_panel.data_dir, self).exec()

    def open_run_report(self, session_id: int):
        """A run from Results > My runs: its report written again (the same files) and opened."""
        from app.ui import reports_folder
        from app.ui.run_tests import open_report, write_report
        folder = reports_folder.folder(self) or reports_folder.choose(self)
        if folder is None:
            return
        try:
            open_report(write_report(self.db, session_id, folder))
        except Exception as e:
            logger.exception("Could not open the run's report")
            QMessageBox.warning(self, "Open report", f"The report could not be written: {e}")

    def enter_run_scores(self, session_id: int, test_id: str, title: str):
        """Results > My runs: a run's typed scores entered, or corrected (owner 2026-12-25)."""
        from pathlib import Path
        from app.library import sync
        from app.ui.long_question import ask_buttons
        from app.ui.run_tests import enter_scores
        if self._tests_running():               # typing would disturb it, or the scores are asked on that screen now
            QMessageBox.information(self, title, "A test is running or waits for its scores. Finish it first, on the "
                                                 "Tests screen.")
            return
        try:
            if enter_scores(self, session_id, test_id, name=title) is None:
                return
        except Exception as e:
            logger.exception("Could not store the typed scores")
            QMessageBox.warning(self, title, f"The scores were not saved: {e}")
            return
        self.results_page.refresh()
        try:
            data, runs = Path(self.frame_panel.data_dir), getattr(self.automation_panel, "output_root", None)
            # every write to the library is the owner's choice when automatic adding is off
            stale = sync.behind(self.db, session_id, test_id, data)
            if stale and ask_buttons(
                    self, "Results library", f"{title}\n\nThe results library still has the old scores.",
                    [("Correct them there", True), ("Not now", False)]):
                import threading
                threading.Thread(target=lambda: logger.info("Results library: %s", sync.add_session(
                    self.db, session_id, data, runs, only=stale)), name="results-library", daemon=True).start()
        except Exception:
            logger.exception("Results library: the corrected scores were not added")

    def open_reports_folder(self):
        """Open the folder the reports are saved in (app/ui/reports_folder.py)."""
        from app.ui import reports_folder
        reports_folder.open_folder(self)

    def restart_as_admin(self) -> bool:
        """Start the app again through Windows' administrator prompt (app/ui/admin_restart.py)."""
        from app.ui import admin_restart
        return admin_restart.restart(self)

    def edit_remote_start(self):
        """Switch remote start on or off (app/ui/remote_control.py)."""
        from app.ui.remote_control import RemoteDialog, admin_first
        if not self.remote.running() and admin_first(self):
            return                              # restarting as administrator: this window closes
        RemoteDialog(self.remote, self).exec()
        self.tests_page.show_remote(self.remote.running())

    def battery_test(self):
        """The battery test window (plan 3.3, app/battery_test.py)."""
        from app.ui.battery_dialog import BatteryDialog
        self.battery_dialog = BatteryDialog(self, self.frame_panel.data_dir)     # the phone reads it (plan 3.4)
        try:
            self.battery_dialog.exec()
        finally:
            self.battery_dialog = None

    def run_saved_plan(self, path=None):
        """Run the same tests with the same numbers as a saved plan (app/experiment.py)."""
        from app import experiment
        from app.ui.run_tests import start_tests
        if path is None:
            from app.ui.plans_dialog import PlansDialog
            box = PlansDialog(self, self.frame_panel.data_dir, {e.id: e.name for e in self.tests_page.entries})
            if not box.exec() or box.path is None:
                return False
            path = box.path
        plan, why = experiment.load(path)
        if plan is None:
            QMessageBox.warning(self, "Run a saved plan", f"This plan cannot be run: {why}")
            return False
        found, missing = experiment.resolve(plan, self.tests_page.entries)
        if not found:
            QMessageBox.information(self, "Run a saved plan", "None of the plan's tests can run on this PC now:\n"
                                    + "\n".join(f"  • {m}" for m in missing))
            return False
        if missing:
            self.status_label.setText("Not run (not on this PC now, or not ready): " + ", ".join(missing))
        return start_tests(self, found, saved=plan)
    
    def _create_dashboard_tab(self) -> QWidget:
        """Create Dashboard tab with system specs."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        
        group = QGroupBox("System Specifications")
        group_layout = QFormLayout(group)
        group_layout.setLabelAlignment(Qt.AlignRight)
        
        cpu_val = str(self.system_info.get('cpu_brand', 'Unknown'))
        cores_val = f"{self.system_info.get('core_count', 'N/A')} cores"
        ram_val = f"{self.system_info.get('ram_size_gb', 'N/A')} GB"
        gpu_val = str(self.system_info.get('gpu_name', 'Unknown'))
        os_val = str(self.system_info.get('operating_system', platform.platform()))
        
        group_layout.addRow("CPU:", QLabel(cpu_val))
        group_layout.addRow("Cores:", QLabel(cores_val))
        group_layout.addRow("Memory (RAM):", QLabel(ram_val))
        group_layout.addRow("GPU:", QLabel(gpu_val))
        group_layout.addRow("Operating System:", QLabel(os_val))
        
        layout.addWidget(group)

        env_group = QGroupBox("Environment Profile")
        env_group.setToolTip("Each value is marked detected, unverified or unavailable. "
                             "Hover a value to see where it came from.")
        self.env_form = QFormLayout(env_group)
        self.env_form.setLabelAlignment(Qt.AlignRight)
        self.env_value_labels: Dict[str, QLabel] = {}
        for name, title in ENV_FIELD_LABELS:
            label = QLabel("Scanning...")
            label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.env_value_labels[name] = label
            self.env_form.addRow(f"{title}:", label)
        layout.addWidget(env_group)
        layout.addStretch(1)
        return tab

    def refresh_environment_view(self):
        """Show the current EnvironmentProfile on the Dashboard."""
        profile = self.environment_profile
        if profile is None:
            return
        for name, label in self.env_value_labels.items():
            f = getattr(profile, name)
            label.setText(f"{_format_env_value(f.value)}   [{f.status}]")
            label.setToolTip(f"source: {f.source or 'n/a'}")
            color = {DETECTED: "", UNVERIFIED: "color: #B26A00;"}.get(f.status, "color: #757575;")
            label.setStyleSheet(color)
    
    def _create_library_tab(self) -> QWidget:
        """Create Benchmark Library tab showing all detected benchmarks."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        
        info_label = QLabel("All supported benchmarks and their detection status on this machine:")
        layout.addWidget(info_label)
        
        self.library_table = QTableWidget()
        self.library_table.setColumnCount(7)
        self.library_table.setHorizontalHeaderLabels([
            "Benchmark", "Type", "Status", "Version", "Arch", "Detection Method", "Executable / Target"
        ])
        header = self.library_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(5, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(6, QHeaderView.Stretch)
        
        layout.addWidget(self.library_table, 1)

        tools_group = QGroupBox("Detected tools and games")
        tools_group.setToolTip("Only known benchmark tools, browsers, launchers and games are listed; "
                               "other installed software is never stored or shown.")
        tools_layout = QVBoxLayout(tools_group)
        self.stores_label = QLabel("Scanning...")
        tools_layout.addWidget(self.stores_label)
        self.tools_table = QTableWidget()
        self.tools_table.setColumnCount(5)
        self.tools_table.setHorizontalHeaderLabels(["Kind", "Name", "Version", "Location", "Source"])
        theader = self.tools_table.horizontalHeader()
        for col in range(4):
            theader.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        theader.setSectionResizeMode(4, QHeaderView.Stretch)
        tools_layout.addWidget(self.tools_table)
        self.tools_group = tools_group      # shown on the Tools tab (_create_run_tab)
        return tab

    def refresh_tools_view(self):
        """Show matched software, games and store status in the Library tab."""
        result = self.discovery
        if result is None:
            return
        stores = ", ".join(f"{name}: {info.get('status')}" for name, info in sorted(result.stores.items()))
        diag = f"  |  problems: {'; '.join(result.diagnostics)}" if result.diagnostics else ""
        self.stores_label.setText(f"Stores / clients: {stores or 'none checked'}{diag}")
        rows = [(s["kind"], s["name"], s.get("version"), s.get("path"), s.get("source"))
                for s in result.software]
        rows += [(f"game ({g['store']})", g["name"], g.get("version"), g.get("install_path"), g["store"])
                 for g in result.games]
        self.tools_table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                self.tools_table.setItem(r, c, QTableWidgetItem(value if value else "-"))
    
    def _create_compare_tab(self) -> QWidget:
        """Pick two sessions and compare every benchmark, with reasons when not comparable."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        row = QHBoxLayout()
        self.compare_a = QComboBox()
        self.compare_b = QComboBox()
        self.compare_reload_btn = QPushButton("Reload sessions")
        self.compare_reload_btn.clicked.connect(self.reload_compare_sessions)
        self.compare_btn = QPushButton("Compare")
        self.compare_btn.clicked.connect(self.run_comparison)
        for label, widget in (("A (baseline):", self.compare_a), ("B:", self.compare_b)):
            row.addWidget(QLabel(label))
            row.addWidget(widget, 1)
        row.addWidget(self.compare_reload_btn)
        row.addWidget(self.compare_btn)
        layout.addLayout(row)
        self.compare_table = QTableWidget()
        self.compare_table.setColumnCount(7)
        self.compare_table.setHorizontalHeaderLabels(
            ["Benchmark", "Mean A", "Mean B", "Delta", "Delta %", "Status", "Why"])
        cheader = self.compare_table.horizontalHeader()
        for col in range(6):
            cheader.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        cheader.setSectionResizeMode(6, QHeaderView.Stretch)
        layout.addWidget(self.compare_table, 1)
        layout.addWidget(QLabel("Extra metrics (frame capture and telemetry, tel_*), same runs as the means above:"))
        self.compare_metrics_table = QTableWidget()
        self.compare_metrics_table.setColumnCount(8)
        self.compare_metrics_table.setHorizontalHeaderLabels(
            ["Benchmark", "Metric", "Unit", "Mean A", "Mean B", "Delta", "Delta %", "Note"])
        mheader = self.compare_metrics_table.horizontalHeader()
        for col in range(7):
            mheader.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        mheader.setSectionResizeMode(7, QHeaderView.Stretch)
        layout.addWidget(self.compare_metrics_table, 1)
        self.compare_note = QLabel("Delta % is relative to A. Rows marked not comparable keep their numbers "
                                   "for reference only.")
        self.compare_note.setWordWrap(True)
        layout.addWidget(self.compare_note)
        return tab

    def reload_compare_sessions(self):
        if not self.db:
            return
        try:
            include_test = self.show_test_data_cb.isChecked()
            sessions = self.db.search_sessions(include_test=include_test)
        except Exception as e:
            logger.debug(f"Could not load sessions for comparison: {e}")
            return
        for combo in (self.compare_a, self.compare_b):
            current = combo.currentData()
            combo.clear()
            for s in sessions:
                flag = " [TEST]" if s["is_test"] else ""
                combo.addItem(f"#{s['id']} {s['name']} ({s['created_at'][:10]}){flag}", s)
            index = next((i for i, s in enumerate(sessions) if current and s["id"] == current["id"]), -1)
            if index >= 0:
                combo.setCurrentIndex(index)
        if len(sessions) >= 2 and self.compare_a.currentIndex() == self.compare_b.currentIndex():
            self.compare_a.setCurrentIndex(1)   # default: older session as baseline A, newest as B

    def run_comparison(self):
        from app.compare import compare_sessions
        from app.stats import difference_text
        a, b = self.compare_a.currentData(), self.compare_b.currentData()
        if not self.db or not a or not b:
            self.compare_note.setText("Pick two sessions first.")
            return
        rows = compare_sessions(
            self.db.get_runs(a["id"], include_test=True), self.db.get_runs(b["id"], include_test=True),
            self.db.get_session_manifest(a["id"]), self.db.get_session_manifest(b["id"]),
            a["is_test"], b["is_test"])
        colors = {"ok": "#2E7D32", "warning": "#B26A00", "not_comparable": "#C62828"}
        self.compare_table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            why = "; ".join(f"{i['level']}: {i['message']}" for i in row["issues"]) or "-"
            delta_pct = "-" if row["delta_percent"] is None else f"{row['delta_percent']:+.2f} %"
            delta = "-" if row["delta"] is None else f"{row['delta']:+,.2f}"
            if row["delta_percent"] is not None and row["status"] != "not_comparable":
                delta_pct += " · " + difference_text(row["difference"])
            cells = [row["benchmark"], _fmt(row["mean_a"]), _fmt(row["mean_b"]), delta, delta_pct,
                     row["status"].replace("_", " "), why]
            for c, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if c == 5:
                    item.setForeground(QColor(colors[row["status"]]))
                elif row["status"] == "not_comparable" and c in (3, 4):
                    item.setForeground(QColor("#757575"))
                self.compare_table.setItem(r, c, item)
        self._fill_metric_comparison(a, b)
        same = " (the same session on both sides)" if a["id"] == b["id"] else ""
        self.compare_note.setText(f"Compared #{a['id']} (A) with #{b['id']} (B){same}. "
                                  "Delta % is relative to A.")

    def _fill_metric_comparison(self, a: dict, b: dict):
        """Extra metrics of both sessions over the same runs the means use (test runs included, as there)."""
        from app.metrics_summary import compare_metrics, metrics_for_db, summarize_metrics
        metrics_of = metrics_for_db(self.db)
        rows = compare_metrics(
            summarize_metrics(self.db.get_runs(a["id"], include_test=True), metrics_of, include_test=True),
            summarize_metrics(self.db.get_runs(b["id"], include_test=True), metrics_of, include_test=True))
        self.compare_metrics_table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            delta = "-" if row["delta"] is None else f"{row['delta']:+,.2f}"
            delta_pct = "-" if row["delta_percent"] is None else f"{row['delta_percent']:+.2f} %"
            cells = [row["benchmark"], row["metric"], row["unit"] or "-", _fmt(row["mean_a"]), _fmt(row["mean_b"]),
                     delta, delta_pct, row["note"] or "-"]
            for c, text in enumerate(cells):
                self.compare_metrics_table.setItem(r, c, QTableWidgetItem(text))

    def _create_steam_tab(self) -> QWidget:
        """Steam client, libraries and installed games with a guarded Launch button."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        self.steam_status_label = QLabel("Scanning...")
        self.steam_status_label.setWordWrap(True)
        layout.addWidget(self.steam_status_label)
        self.steam_table = QTableWidget()
        self.steam_table.setColumnCount(7)
        self.steam_table.setHorizontalHeaderLabels(
            ["AppID", "Name", "Installed", "Built-in benchmark", "Runtime", "Library", "Action"])
        sheader = self.steam_table.horizontalHeader()
        for col in (0, 2, 3, 4, 5, 6):
            sheader.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        sheader.setSectionResizeMode(1, QHeaderView.Stretch)
        layout.addWidget(self.steam_table, 1)
        self.steam_log = QLabel("")
        self.steam_log.setWordWrap(True)
        self.steam_log.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.steam_log)
        return tab

    def steam_games(self) -> List[dict]:
        if self.discovery is None:
            return []
        return [g for g in self.discovery.games if g.get("store") == "steam"]

    def refresh_steam_view(self):
        """Show the Steam client, libraries and games from the latest discovery."""
        if self.discovery is None:
            return
        client = self.discovery.stores.get("steam") or {}
        if client.get("status") != "detected":
            self.steam_status_label.setText(f"Steam client: {client.get('status', 'not checked')}")
        else:
            libs = ", ".join(client.get("libraries") or []) or "none reachable"
            notes = "; ".join(client.get("notes") or [])
            text = f"Steam client: {client.get('path')}  |  Libraries: {libs}"
            if notes:
                text += f"  |  Notes: {notes}"
            self.steam_status_label.setText(text)
        games = sorted(self.steam_games(), key=lambda g: g["name"].lower())
        self.steam_table.setRowCount(len(games))
        busy = self._steam_worker is not None and self._steam_worker.isRunning()
        for row, game in enumerate(games):
            installed = {True: "yes", False: "no (partial/updating)", None: "unknown"}[game.get("installed")]
            values = [game["app_id"], game["name"], installed, game.get("builtin_benchmark") or "-",
                      game.get("runtime") or "-", game.get("library") or "-"]
            for col, value in enumerate(values):
                self.steam_table.setItem(row, col, QTableWidgetItem(str(value)))
            is_tool = game.get("kind") == "tool"
            can_start = not busy and not is_tool and game.get("installed") is True
            cell = QWidget()
            cell_layout = QHBoxLayout(cell)
            cell_layout.setContentsMargins(0, 0, 0, 0)
            button = QPushButton("Steam tool" if is_tool else "Launch...")
            button.setEnabled(can_start)
            button.clicked.connect(lambda checked=False, g=game: self._on_steam_launch_clicked(g))
            cell_layout.addWidget(button)
            if not is_tool:
                bench = QPushButton("Benchmark...")
                bench.setToolTip("Launch the game and capture its frames automatically (Run Benchmarks tab)")
                bench.setEnabled(can_start)
                bench.clicked.connect(lambda checked=False, g=game: self._on_steam_benchmark_clicked(g))
                cell_layout.addWidget(bench)
            self.steam_table.setCellWidget(row, 6, cell)
        if getattr(self, "frame_panel", None) is not None:
            self.frame_panel.refresh_games()

    def _confirm_steam_launch(self, game: dict) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle("Confirm Steam Launch")
        box.setIcon(QMessageBox.Question)
        box.setText(f"Launch {game['name']} through Steam?")
        box.setInformativeText(
            f"steam://rungameid/{game['app_id']} will be opened. Steam may update the game or show "
            "its own dialogs first. Nothing is changed in Steam settings, and no process is closed.")
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Cancel)
        return box.exec() == QMessageBox.Yes

    def _on_steam_launch_clicked(self, game: dict):
        if self._steam_worker is not None and self._steam_worker.isRunning():
            self.steam_log.setText("A Steam launch is already in progress.")
            return
        if not self._confirm_steam_launch(game):
            self.steam_log.setText(f"Launch of {game['name']} was cancelled by user.")
            return
        appids = [g["app_id"] for g in self.steam_games()]
        self._steam_worker = SteamLaunchWorker(game, appids)
        self._steam_worker.finished.connect(self._on_steam_launch_finished)
        self.steam_log.setText(f"Launching {game['name']} through Steam, waiting for its process...")
        self._steam_worker.start()
        self.refresh_steam_view()

    def _on_steam_benchmark_clicked(self, game: dict):
        """The whole benchmark runs in the Frame capture section, which shows its progress and stop button."""
        self.frame_panel.refresh_games()
        if not self.frame_panel.select_game(game["app_id"]):
            self.steam_log.setText(f"{game['name']} cannot be benchmarked (not fully installed).")
            return
        self.show_tab(self.run_tab)
        self.frame_panel.benchmark_game()

    @Slot(dict)
    def _on_steam_launch_finished(self, result: dict):
        self.steam_log.setText(f"{result.get('status')}: {result.get('message')}")
        self.refresh_steam_view()

    # ── Sessions, manual results and manifests (Phase 4A) ───────────────────

    def reload_profiles(self, select: Optional[str] = None):
        """Fill the profile picker: built-ins, then saved profiles."""
        from app.profiles import BUILTIN_PROFILES
        try:
            profiles = self.db.list_run_profiles() if self.db is not None else list(BUILTIN_PROFILES)
            profiles = list(profiles)
        except Exception:
            logger.exception("Could not load run profiles")
            profiles = list(BUILTIN_PROFILES)
        current = select or self.profile_combo.currentText()
        self.profile_combo.clear()
        for profile in profiles:
            label = profile.name + ("" if profile.builtin else " (saved)")
            self.profile_combo.addItem(label, profile)
        index = max(0, next((i for i, prof in enumerate(profiles)
                             if prof.name == current or current.startswith(prof.name + " ")), 0))
        self.profile_combo.setCurrentIndex(index)

    def selected_profile(self):
        from app.profiles import BUILTIN_PROFILES
        return self.profile_combo.currentData() or BUILTIN_PROFILES[0]

    def _ask_profile(self):
        from app.ui.profile_dialog import ProfileDialog
        dialog = ProfileDialog(self.selected_profile(), self)
        return dialog.profile if dialog.exec() == QDialog.Accepted else None

    def _on_save_profile_clicked(self):
        profile = self._ask_profile()
        if profile is None or self.db is None:
            return
        try:
            self.db.save_run_profile(profile)
        except ValueError as exc:
            self.run_log.append(f"Profile NOT saved: {exc}")
            return
        self.reload_profiles(select=profile.name)
        self.run_log.append(f"Saved run profile {profile.name!r}.")

    def _start_new_session(self):
        """The next recorded result starts a new session."""
        self.current_session_id = None
        self.session_label.setText("Session: none yet (created with the first recorded result)")

    def _ensure_session(self) -> Optional[int]:
        """Create the session and its manifest on first use; None if no database."""
        if self.current_session_id is not None or self.db is None:
            return self.current_session_id
        from dataclasses import asdict
        from datetime import datetime
        from app.manifest import build_manifest, git_commit
        name = f"Session {datetime.now().strftime('%Y-%m-%d %H:%M')}"
        sid = self.db.create_session(name, "Manual results entered in the app", is_manual=True)
        manifest = build_manifest(
            {"id": sid, "name": name, "is_test": False, "is_manual": True},
            run_settings=self.selected_profile().settings(),
            environment=self.environment_profile.to_dict() if self.environment_profile else None,
            # Benchmarks ready when the session started (versions, paths, compatibility)
            benchmarks_used=[asdict(b) for b in self.benchmark_manager.benchmarks if b.is_runnable()],
            commit=git_commit(),
        )
        try:
            self.db.save_session_manifest(sid, manifest)
        except Exception:
            logger.exception("Could not save session manifest")
        self.current_session_id = sid
        self.session_label.setText(f"Session: #{sid} {name}  (manifest saved)")
        return sid

    def _ask_result(self, bm: BenchmarkInfo, session_label: str) -> Optional[dict]:
        from app.ui.record_dialog import PugetResultDialog, RecordResultDialog
        from app.pro import pugetbench
        if bm.name == pugetbench.LIBRARY_ID:
            dialog = PugetResultDialog(session_label, bm.version, self)
            return dialog.values if dialog.exec() == QDialog.Accepted else None
        from app.pro import threedmark
        test = None
        if bm.name == threedmark.LIBRARY_ID:        # each of 3DMark's tests is a test of its own
            from PySide6.QtWidgets import QInputDialog
            ids = {name: test_id for test_id, name in threedmark.TESTS}
            name, ok = QInputDialog.getItem(self, bm.display_name, "Which test ran?", list(ids), 0, False)
            if not ok:
                return None
            test = ids[name]
        unit = "score" if bm.type == BenchmarkType.WEB else "points"
        dialog = RecordResultDialog(bm.display_name, session_label, unit, self)
        if dialog.exec() != QDialog.Accepted:
            return None
        return {**dialog.values, "benchmark_name": test} if test else dialog.values

    def _on_record_clicked(self, bm: BenchmarkInfo) -> Optional[int]:
        """Ask for one manual result and store it; the session id, or None when nothing was stored."""
        label = f"#{self.current_session_id}" if self.current_session_id else "new session"
        values = self._ask_result(bm, label)
        if values is None:
            return None
        sid = self._ensure_session()
        if sid is None:
            self.run_log.append("No database available; result not saved.")
            return None
        name = values.get("benchmark_name") or bm.name           # PugetBench: one test per application
        try:
            # none: stored before runs had numbers
            used = [r["run_index"] or 0 for r in self.db.get_runs(sid, name, include_test=True)]
            run_index = max(used, default=-1) + 1
            self.db.create_result(
                sid, name, bm.type.value, values["score"], values["unit"],
                benchmark_version=values.get("benchmark_version") or bm.version, is_manual=True, status=values["status"],
                is_warmup=values["is_warmup"], run_index=run_index, note=values["note"])
            from app.pro import pugetbench, threedmark
            threedmark.name_test(self.db, sid, name)
            pugetbench.name_test(self.db, sid, name, values.get("benchmark_version"))
        except Exception as exc:
            logger.exception("Could not save result")
            self.run_log.append(f"Result NOT saved: {exc}")
            return None
        kind = "warmup" if values["is_warmup"] else "measured"
        score = values["score"] if values["score"] is not None else "no score"
        self.run_log.append(f"Saved {kind} run #{run_index} of {values.get('display_name') or bm.display_name} in "
                            f"session #{sid}: {values['status']}, {score} [MANUAL]")
        self.refresh_history_screen()
        from app.library.sync import after_run
        after_run(self, sid)                # a typed result goes to the library too (2026-11-18)
        return sid

    def _create_run_tab(self) -> QWidget:
        """Create Run Benchmarks tab for launching and assisted execution."""
        tab = QWidget()
        layout = QVBoxLayout(tab)
        

        
        session_row = QHBoxLayout()
        self.session_label = QLabel("Session: none yet (created with the first recorded result)")
        self.new_session_btn = QPushButton("Start new session")
        self.new_session_btn.clicked.connect(self._start_new_session)
        session_row.addWidget(self.session_label, 1)
        session_row.addWidget(QLabel("Profile:"))
        self.profile_combo = QComboBox()
        self.profile_combo.setToolTip("Run settings recorded in the manifest of the next new session")
        session_row.addWidget(self.profile_combo)
        self.save_profile_btn = QPushButton("Save profile...")
        self.save_profile_btn.clicked.connect(self._on_save_profile_clicked)
        session_row.addWidget(self.save_profile_btn)
        session_row.addWidget(self.new_session_btn)
        layout.addLayout(session_row)
        self.reload_profiles()

        self.run_table = QTableWidget()
        self.run_table.setColumnCount(6)
        self.run_table.setHorizontalHeaderLabels([
            "Benchmark", "Version", "Status", "Execution Type", "Action", "Results"
        ])
        header = self.run_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(4, QHeaderView.Stretch)
        header.setSectionResizeMode(5, QHeaderView.ResizeToContents)

        self.run_table.setVisible(False)    # the old launch table: the Tests screen runs these now (2026-11-11)
        layout.addWidget(self.run_table)

        from app.ui.automation_panel import AutomationPanel
        self.automation_panel = AutomationPanel(
            self.db, self.selected_profile,
            lambda: self.environment_profile.to_dict() if self.environment_profile else None,
            on_session_changed=self.refresh_history_screen, parent=tab)
        self.automation_panel.on_failures = self.offer_problem_report
        self.automation_panel.on_unfinished = self.resume_bar.offer
        layout.addWidget(self.automation_panel)
        from app.ui.frame_capture_panel import FrameCapturePanel
        self.frame_panel = FrameCapturePanel(
            self.db, self.selected_profile,
            lambda: self.environment_profile.to_dict() if self.environment_profile else None,
            on_session_changed=self.refresh_history_screen, parent=tab, games=self.steam_games)
        from app.ui.run_tests import game_report    # "Measure any game" gets its report too (owner's God of War, 2026-12-22)
        self.frame_panel.on_own_game = lambda sid, summary: game_report(self, sid, summary)
        layout.addWidget(self.frame_panel)

        # One emergency-stop shortcut for every automated section (two equal shortcuts would both be ambiguous)
        from PySide6.QtGui import QKeySequence, QShortcut
        from app.ui.automation_panel import STOP_SHORTCUT
        self.stop_shortcut = QShortcut(QKeySequence(STOP_SHORTCUT), self)
        self.stop_shortcut.setContext(Qt.WindowShortcut)
        self.stop_shortcut.activated.connect(self.emergency_stop_all)
        # the same keys while a game is in front (a full-screen game keeps the window's shortcut from it)
        from PySide6.QtWidgets import QApplication
        from app.ui.global_stop import GlobalStop
        self.global_stop = GlobalStop(self, lambda: self.automation_panel.is_running() or self.frame_panel.is_running(),
                                      self.emergency_stop_all, on_problem=lambda text: self.problem_bar.note(text))
        QApplication.instance().installNativeEventFilter(self.global_stop)
        
        # Status / Feedback area
        self.run_log = QTextEdit()
        self.run_log.setReadOnly(True)
        self.run_log.setMaximumHeight(140)
        self.run_log.setPlaceholderText("Execution notes and launch confirmations will appear here...")
        self.run_log.setVisible(False)      # notes of the hidden launch table
        layout.addWidget(self.run_log)
        layout.addWidget(self.tools_group, 1)
        # owner 2026-12-08: only what no other screen has shows here: the frame rate of any game or program.
        # The automated runs, the tools list and the session row repeat the Tests screen; they keep working hidden
        # (the Tests and Games screens run through these panels).
        for i in range(session_row.count()):
            w = session_row.itemAt(i).widget()
            if w is not None:
                w.setVisible(False)
        self.automation_panel.setVisible(False)
        self.tools_group.setVisible(False)
        intro = QLabel("The frame rate of any game or program with PresentMon: a game without a built-in benchmark, "
                       "or a capture while you play. The five games with a built-in benchmark are on the Games "
                       "screen.")
        intro.setWordWrap(True)
        intro.setProperty("look", "sub")
        layout.insertWidget(0, intro)
        layout.addStretch(1)
        return tab
    
    def emergency_stop_all(self):
        from app.ui import shutdown_after
        shutdown_after.cancel_pending()        # an emergency stop always keeps the computer on
        if self.tests_page.busy and not (self.automation_panel.is_running() or self.frame_panel.is_running()):
            self.tests_page.rest_stop = True   # the rest check before a run ends too (owner 2026-12-22)
        self.automation_panel.emergency_stop()
        self.frame_panel.emergency_stop()

    def _create_history_tab(self) -> QWidget:
        """Create Session History tab."""
        tab = QWidget()
        layout = QVBoxLayout(tab)

        search_row = QHBoxLayout()
        self.search_text = QLineEdit()
        self.search_text.setPlaceholderText("Search session name or description")
        self.search_benchmark = QComboBox()
        self.search_benchmark.addItem("All benchmarks", None)
        for definition in DEFINITIONS_BY_ID.values():
            self.search_benchmark.addItem(definition.display_name, definition.id)
        self.search_from = QLineEdit()
        self.search_from.setPlaceholderText("From YYYY-MM-DD")
        self.search_to = QLineEdit()
        self.search_to.setPlaceholderText("To YYYY-MM-DD")
        self.search_btn = QPushButton("Search")
        self.search_btn.clicked.connect(self.refresh_history_screen)
        self.search_text.returnPressed.connect(self.refresh_history_screen)
        for widget, stretch in ((self.search_text, 2), (self.search_benchmark, 1),
                                (self.search_from, 1), (self.search_to, 1), (self.search_btn, 0)):
            search_row.addWidget(widget, stretch)
        layout.addLayout(search_row)
        self.search_error = QLabel("")
        self.search_error.setStyleSheet("color: #C62828;")
        layout.addWidget(self.search_error)

        self.sessions_table = QTableWidget()
        self.sessions_table.setColumnCount(7)
        self.sessions_table.setHorizontalHeaderLabels(
            ["Session", "Name", "Created", "Benchmarks", "Runs", "Manifest", "Flags"])
        self.sessions_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.sessions_table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.sessions_table, 1)

        self.history_table = QTableWidget()
        self.history_table.setColumnCount(7)
        self.history_table.setHorizontalHeaderLabels([
            "Session ID", "Session Name", "Benchmark", "Version", "Score", "Timestamp", "Flags"
        ])
        header = self.history_table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.history_table, 1)

        layout.addWidget(QLabel("Statistics per session and benchmark "
                                "(warmup, not-completed and test runs are excluded):"))
        self.stats_table = QTableWidget()
        self.stats_table.setColumnCount(11)
        self.stats_table.setHorizontalHeaderLabels([
            "Session", "Benchmark", "Runs", "Mean", "Median", "Min", "Max", "Std dev", "CV %",
            "Excluded", "Source"])
        self.stats_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        layout.addWidget(self.stats_table, 1)

        # Controls row: refresh button + show test data checkbox
        ctrl_layout = QHBoxLayout()
        self.refresh_history_btn = QPushButton("Refresh History")
        self.refresh_history_btn.clicked.connect(self.refresh_history_screen)
        ctrl_layout.addWidget(self.refresh_history_btn)

        self.show_test_data_cb = QCheckBox("Show test data")
        self.show_test_data_cb.setToolTip(
            "When unchecked (default), rows marked as test data are hidden. "
            "Test data entries are labeled [TEST] and/or [MANUAL]."
        )
        ctrl_layout.addWidget(self.show_test_data_cb)
        ctrl_layout.addStretch()
        self.export_buttons = {}
        for fmt, label in (("html", "HTML report..."), ("json", "Export JSON..."), ("csv", "Export CSV...")):
            btn = QPushButton(label)
            btn.setToolTip("Export the session selected in the sessions table")
            btn.clicked.connect(lambda _checked=False, f=fmt: self.export_selected_session(f))
            ctrl_layout.addWidget(btn)
            self.export_buttons[fmt] = btn
        self.backup_btn = QPushButton("Back up database")
        self.backup_btn.setToolTip("Copy the database into the backups folder next to it "
                                   "(existing backups are never overwritten)")
        self.backup_btn.clicked.connect(self.backup_now)
        ctrl_layout.addWidget(self.backup_btn)
        layout.addLayout(ctrl_layout)
        self.export_note = QLabel("")
        self.export_note.setWordWrap(True)
        self.export_note.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.export_note)
        # owner 2026-12-08: only exports and the backup here (Results shows the runs); the tables stay filled, hidden
        stats_label = layout.itemAt(layout.indexOf(self.stats_table) - 1).widget()
        for w in (self.search_text, self.search_benchmark, self.search_from, self.search_to, self.search_btn,
                  self.search_error, self.history_table, stats_label, self.stats_table, self.show_test_data_cb):
            w.setVisible(False)
        pick = QLabel("Choose a session, then export it or back up the whole database.")
        pick.setProperty("look", "sub")
        layout.insertWidget(0, pick)

        return tab

    def selected_session_id(self) -> Optional[int]:
        row = self.sessions_table.currentRow()
        item = self.sessions_table.item(row, 0) if row >= 0 else None
        return item.data(Qt.UserRole) if item else None

    def export_selected_session(self, fmt: str):
        """Ask for a file name and write the selected session as html / json / csv."""
        from app.export import build_session_export, default_filename, write_export
        session_id = self.selected_session_id()
        if not self.db or session_id is None:
            self.export_note.setText("Select a session in the sessions table first.")
            return
        try:
            export = build_session_export(self.db, session_id)
        except Exception as e:
            self.export_note.setText(f"Export failed: {e}")
            return
        filters = {"html": "HTML report (*.html)", "json": "JSON (*.json)", "csv": "CSV (*.csv)"}
        start = os.path.join(os.path.expanduser("~"), "Documents", default_filename(export, fmt))
        path, _ = QFileDialog.getSaveFileName(self, "Export session", start, filters[fmt])
        if not path:
            return
        try:
            written = write_export(export, path, fmt)
        except Exception as e:
            self.export_note.setText(f"Export failed: {e}")
            return
        self.export_note.setText(f"Session #{session_id} exported to {written}")
        if fmt == "html" and self._confirm("Open report",
                                           f"Report saved to:\n{written}\n\nOpen it in the browser now?"):
            if not webbrowser.open(written.resolve().as_uri()):
                self.export_note.setText(f"Report saved to {written} (could not open a browser)")

    def _confirm(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) == QMessageBox.Yes

    def backup_now(self):
        from app.backup import backup_database
        if not self.db:
            return
        from app.backup import default_backup_dir
        # owner 2026-12-08: ask where the backup goes (it starts in the usual backups folder)
        from pathlib import Path
        start = default_backup_dir(Path(self.db.db_path))
        chosen = QFileDialog.getExistingDirectory(self, "Back up the database to", str(start))
        if not chosen:
            return
        try:
            info = backup_database(self.db.db_path, Path(chosen))
        except Exception as e:
            self.export_note.setText(f"Backup failed: {e}")
            return
        counts = ", ".join(f"{k} {v}" for k, v in info["counts"].items())
        self.export_note.setText(f"Backup saved: {info['path']} (integrity {info['integrity']}, {counts}, "
                                 f"sha256 {info['sha256'][:16]}...)")
    
    def start_scan(self):
        """Trigger benchmark scan using background worker thread."""
        if self._scan_worker is not None and self._scan_worker.isRunning():
            logger.info("Scan already in progress.")
            return
        
        # Update "Scanning..." UI state
        self.rescan_btn.setEnabled(False)
        self.rescan_btn.setText("Scanning...")
        self.tests_page.set_scanning(True)          # no test starts until the scan ends (owner, 2026-10-20)
        try:                                        # a drive test cut short by a closed app left its file
            from app.stress.drive import remove_leftover
            remove_leftover()
        except Exception:
            logger.exception("Could not look for a drive test file left behind")
        self.status_label.setText("Scanning benchmarks and system capabilities...")
        
        # Instantiate worker and keep referenced on self._scan_worker
        self._scan_worker = BenchmarkWorker(self.benchmark_manager)
        self._scan_worker.progress.connect(self._on_scan_progress)
        self._scan_worker.scan_finished.connect(self._on_scan_finished)
        self._scan_worker.scan_error.connect(self._on_scan_error)
        self._scan_worker.profile_ready.connect(self._on_profile_ready)
        self._scan_worker.hardware_ready.connect(self._on_hardware_ready)   # a slot: queued to the GUI thread
        self._scan_worker.discovery_ready.connect(self._on_discovery_ready)
        
        self._scan_worker.start()

    CLOSE_WAIT_SECONDS = 240        # a stopped game is waited for, closed, and the user's files put back: at most ~200 s

    def _waits_for_run(self) -> bool:
        """Closed while a test runs: stop it and close by itself once it ended (owner 2026-12-22: the window hung 15 s
        and Python crashed, the run still closing the game; its settings and saves go back only after that)."""
        import time
        running = self.automation_panel.is_running() or self.frame_panel.is_running()
        began = getattr(self, "_closing_since", None)
        if not running or (began is not None and time.monotonic() - began > self.CLOSE_WAIT_SECONDS):
            if getattr(self, "_closing_box", None) is not None:
                self._closing_box.close()
            return False
        if began is None:
            self._closing_since = time.monotonic()
            logger.info("Closing: a test is running; stopping it first")
            # the line ends here: no next game, no report opened, no shutdown of the computer
            self.run_line = []
            self.frame_panel.on_game_finished = self.frame_panel.on_own_game = None
            self.automation_panel.on_plan_finished = None
            self.automation_panel.on_failures = None
            from PySide6.QtWidgets import QProgressDialog
            self._closing_box = box = QProgressDialog(
                "Stopping the test, closing the game and putting your settings and saves back.\n"
                "This window closes by itself when it is done.", "", 0, 0, self)
            box.setWindowTitle("Closing")
            box.setCancelButton(None)
            box.setWindowModality(Qt.WindowModal)
            box.setMinimumDuration(0)
            self.emergency_stop_all()
        self._closing_box.show()
        QTimer.singleShot(300, self.close)
        return True

    def closeEvent(self, event):
        """The window goes at once, the rest ends behind it (owner 2026-12-26: closing during the scan held it 5 s).
        A running test is stopped first, with its own window."""
        flow = getattr(self, "update_flow", None)
        if (flow is not None and not flow.may_close()) or self._waits_for_run():
            event.ignore()
            return
        self.hide()
        try:
            self._end_work()
        finally:                            # whatever fails: never left running with no window
            event.accept()
            # another window left open kept Python running (42 s after the window, owner's PC 2026-12-22)
            others = [w.windowTitle() or type(w).__name__ for w in QApplication.topLevelWidgets()
                      if w.isVisible() and w is not self]
            if others:
                logger.info("Closing: other windows still open: %s", ", ".join(others))
            QApplication.exit(0)

    def _end_work(self):
        """Wait for or cancel workers before the app ends. Each step's time is logged (owner 2026-12-15: the app
        hung a while on close; the log says which step)."""
        import time
        if self._scan_worker is not None:
            self._scan_worker.requestInterruption()     # it ends after the step it is in
        started = last = time.monotonic()

        def took(step: str) -> None:
            nonlocal last
            now = time.monotonic()
            if now - last >= 0.3:
                logger.info("Closing: %s took %.1f s", step, now - last)
            last = now
        if hasattr(self, "remote"):
            self.remote.stop()                 # remote start is never left open
        took("remote page")
        if hasattr(self, "global_stop"):
            self.global_stop.close()           # the stop hotkey goes back to Windows
        took("stop hotkey")
        self.automation_panel.shutdown()   # emergency stop; only our own child processes end
        took("tests and helpers")
        end_downloads(self)
        took("downloads")
        self.frame_panel.shutdown()        # same for a running PresentMon capture
        took("game panel")
        if self._scan_worker is not None and self._scan_worker.isRunning():
            logger.info("Waiting for scan worker to finish before shutdown...")
            self._scan_worker.wait(5000)
            if self._scan_worker.isRunning():
                logger.warning("Scan worker did not finish in time; aborting.")
                self._scan_worker.terminate()
                self._scan_worker.wait(1000)
        if self._launch_worker is not None and self._launch_worker.isRunning():
            logger.info("Waiting for launch worker to finish before shutdown...")
            self._launch_worker.wait(5000)
            if self._launch_worker.isRunning():
                logger.warning("Launch worker did not finish in time; aborting.")
                self._launch_worker.terminate()
                self._launch_worker.wait(1000)
        if self._steam_worker is not None and self._steam_worker.isRunning():
            self._steam_worker.stop()   # ends the confirmation wait; the game keeps running
            self._steam_worker.wait(5000)
        took("scan / launch / Steam workers")
        logger.info("Closing: work ended %.1f s after the window went", time.monotonic() - started)
    
    @Slot(object)
    def _on_hardware_ready(self, profile: EnvironmentProfile):
        from app.ui import device_name_dialog
        device_name_dialog.at_start(self, profile)
        self.this_pc_page.set_profile(profile.to_dict())

    @Slot(object)
    def _on_profile_ready(self, profile: EnvironmentProfile):
        """Store and show the profile, and save it as an environment snapshot."""
        self.environment_profile = profile
        self.refresh_environment_view()
        self.this_pc_page.set_profile(profile.to_dict())
        self.refresh_tests_page()
        from app.ui import same_device_box
        same_device_box.check_later(self, start_only=True)
        if self.db is not None:
            try:
                self.environment_snapshot_id = self.db.save_environment_snapshot(profile.to_dict())
            except Exception:
                logger.exception("Could not save environment snapshot")

    @Slot(object)
    def _on_discovery_ready(self, result: DiscoveryResult):
        """Store and show discovery, saved with a link to the environment snapshot."""
        self.discovery = result
        self.refresh_tools_view()
        self.refresh_steam_view()
        self.refresh_tests_page()
        if self.db is not None:
            try:
                self.db.save_discovery_snapshot(result.to_dict(), self.environment_snapshot_id)
            except Exception:
                logger.exception("Could not save discovery snapshot")

    @Slot(str)
    def _on_scan_progress(self, msg: str):
        """Handle worker progress signal."""
        self.status_label.setText(msg)
    
    @Slot(list)
    def _on_scan_finished(self, benchmarks: List[BenchmarkInfo]):
        """Handle completed benchmark scan."""
        # Restore UI controls
        self.rescan_btn.setEnabled(True)
        self.rescan_btn.setText("Rescan Benchmarks")
        self.tests_page.set_scanning(False)
        self.status_label.setText(f"Scan complete: {len(benchmarks)} benchmarks evaluated")
        
        # Refresh Library and Run screens
        self.refresh_library_screen()
        self.refresh_run_screen()
        self.refresh_history_screen()
        if hasattr(self, "automation_panel"):
            self.automation_panel.reload()        # "check again" also finds newly installed command-line tools
        self.refresh_tests_page()
        if not getattr(self, "_library_sent", False):   # once per app start: results a cut-short run left waiting
            self._library_sent = True
            from app.ui.run_tests import running
            if not running(self):
                from app.library.sync import send_at_start
                send_at_start(self)
        self._run_after_scan()

    def _run_after_scan(self):
        """One-shot callbacks waiting for this scan (Run all: start the tests once the installs are seen)."""
        waiting, self.after_scan = list(getattr(self, "after_scan", [])), []
        for fn in waiting:
            try:
                fn()
            except Exception:
                logger.exception("After-scan step failed")
    
    @Slot(str)
    def _on_scan_error(self, err_msg: str):
        """Handle worker scan error."""
        self.rescan_btn.setEnabled(True)
        self.rescan_btn.setText("Rescan Benchmarks")
        self.tests_page.set_scanning(False)
        self.status_label.setText(f"Scan error: {err_msg}")
        QMessageBox.warning(self, "Scan Error", f"An error occurred during benchmark scan:\n{err_msg}")
        self._run_after_scan()
    
    def refresh_library_screen(self):
        """Refresh the Benchmark Library table with current benchmarks.
        
        Consolidates all detected Geekbench majors into one 'Geekbench' card/row showing
        every detected major version, each with its own status, version, and path.
        """
        benchmarks = self.benchmark_manager.benchmarks
        
        # Partition into Geekbench and other benchmarks
        geekbenches = [bm for bm in benchmarks if bm.name.startswith('geekbench')]
        others = [bm for bm in benchmarks if not bm.name.startswith('geekbench')]
        
        display_rows = []
        
        if geekbenches:
            # Combine all detected Geekbench majors into one card/row
            status_lines = []
            ver_lines = []
            arch_lines = []
            method_lines = []
            path_lines = []
            
            any_ready = False
            any_error = False
            for gb in geekbenches:
                st = _status_label(gb)
                if gb.status == BenchmarkStatus.SCAN_ERROR:
                    any_error = True
                if gb.status in (BenchmarkStatus.READY_MANUAL, BenchmarkStatus.READY_AUTO):
                    any_ready = True
                status_lines.append(f"{gb.display_name}: {st}")
                ver_lines.append(f"{gb.display_name}: {gb.version or 'None'}")
                arch_lines.append(f"{gb.display_name}: {gb.architecture or 'None'}")
                method_lines.append(f"{gb.display_name}: {gb.detection_method or 'not_found'}")
                
                path_desc = gb.executable_path or "None"
                if gb.additional_installs:
                    extra_paths = ", ".join(ai['path'] for ai in gb.additional_installs)
                    path_desc += f" (also: {extra_paths})"
                path_lines.append(f"{gb.display_name}: {path_desc}")
            
            display_rows.append({
                'name': "Geekbench",
                'type': "CPU",
                'status': "\n".join(status_lines),
                'status_ready': any_ready,
                'status_is_error': any_error,
                'version': "\n".join(ver_lines),
                'arch': "\n".join(arch_lines),
                'method': "\n".join(method_lines),
                'path': "\n".join(path_lines)
            })
            
        for bm in others:
            st = _status_label(bm)
            status_is_error = bm.status == BenchmarkStatus.SCAN_ERROR
            ver_text = bm.version or "None"
            arch_text = bm.architecture or "None"
            method_text = bm.detection_method or "not_found"
            path_text = bm.executable_path or (bm.appx_package.get('app_id', 'Store App') if bm.appx_package else "None")
            display_rows.append({
                'name': bm.display_name,
                'type': bm.type.value.upper(),
                'status': st,
                'status_ready': bm.status in (BenchmarkStatus.READY_MANUAL, BenchmarkStatus.READY_AUTO),
                'status_is_error': status_is_error,
                'version': ver_text,
                'arch': arch_text,
                'method': method_text,
                'path': path_text
            })
            
        self.library_table.setRowCount(len(display_rows))
        for row, item in enumerate(display_rows):
            self.library_table.setItem(row, 0, QTableWidgetItem(item['name']))
            self.library_table.setItem(row, 1, QTableWidgetItem(item['type']))
            
            status_item = QTableWidgetItem(item['status'])
            if item.get('status_is_error'):
                status_item.setForeground(QColor("#C62828"))
            elif item['status_ready']:
                status_item.setForeground(QColor("#2E7D32"))
            else:
                status_item.setForeground(QColor("#757575"))
            self.library_table.setItem(row, 2, status_item)
            
            self.library_table.setItem(row, 3, QTableWidgetItem(item['version']))
            self.library_table.setItem(row, 4, QTableWidgetItem(item['arch']))
            self.library_table.setItem(row, 5, QTableWidgetItem(item['method']))
            self.library_table.setItem(row, 6, QTableWidgetItem(item['path']))
            
        self.library_table.resizeRowsToContents()
    
    def refresh_run_screen(self):
        """Refresh the Run Benchmarks table with runnable benchmarks."""
        runnable = [bm for bm in self.benchmark_manager.benchmarks if bm.is_runnable()]
        self.run_table.setRowCount(len(runnable))
        
        for row, bm in enumerate(runnable):
            self.run_table.setItem(row, 0, QTableWidgetItem(bm.display_name))
            self.run_table.setItem(row, 1, QTableWidgetItem(bm.version or "N/A"))
            self.run_table.setItem(row, 2, QTableWidgetItem("assisted/manual"))
            
            exec_type = "Browser" if bm.type == BenchmarkType.WEB else ("Store App" if bm.appx_package else "Desktop GUI")
            self.run_table.setItem(row, 3, QTableWidgetItem(exec_type))
            
            # Action button
            action_btn = QPushButton(f"Launch {bm.display_name}")
            # Bind current benchmark to click handler
            action_btn.clicked.connect(lambda checked, b=bm: self._on_launch_clicked(b))
            self.run_table.setCellWidget(row, 4, action_btn)
            record_btn = QPushButton("Record result...")
            record_btn.clicked.connect(lambda checked=False, b=bm: self._on_record_clicked(b))
            self.run_table.setCellWidget(row, 5, record_btn)
    
    def _on_launch_clicked(self, bm: BenchmarkInfo):
        """Handle user clicking launch on a benchmark with explicit confirmation dialog.

        The confirmation dialog is modal (runs on GUI thread).  After the user
        confirms, the actual launch (subprocess.Popen, UAC wait, process polling)
        runs in a LaunchWorker (QThread) so the GUI thread is never blocked.
        """
        # Guard: prevent concurrent launches
        if self._launch_worker is not None and self._launch_worker.isRunning():
            self.run_log.append("[INFO] A launch is already in progress. Please wait.")
            return

        # ── Web benchmarks: version + browser selection ──────────────────────
        if bm.type == BenchmarkType.WEB:
            definition = DEFINITIONS_BY_ID.get(bm.name)
            if definition and definition.benchmark_page_versions:
                self._launch_web_benchmark(bm, definition)
            elif bm.official_url:
                self._launch_web_with_url(bm, bm.official_url)
            return

        # ── Non-web benchmarks: show confirmation, then launch via worker ──
        confirm_box = QMessageBox(self)
        confirm_box.setIcon(QMessageBox.Question)
        confirm_box.setWindowTitle("Confirm Benchmark Launch")

        if bm.name == 'cinebench':
            confirm_box.setText(f"Launch {bm.display_name} via Windows Store AppID?")
            confirm_box.setInformativeText("This will launch the Cinebench application from the Start menu.")
        elif bm.name.startswith('geekbench'):
            confirm_box.setText(f"Launch {bm.display_name} GUI executable?")
            confirm_box.setInformativeText(
                f"Path: {bm.executable_path}\n\n"
                "IMPORTANT: The GUI will be launched with NO arguments.\n"
                "Automation requires a Pro license (not verified for this version).\n\n"
                "Note: This benchmark executable requests administrator rights.\n"
                "Windows will show a UAC prompt — click 'Yes' to proceed.\n"
                "The app itself remains non-elevated."
            )
        else:
            confirm_box.setText(f"Launch {bm.display_name}?")
            if bm.executable_path:
                confirm_box.setInformativeText(
                    f"Path: {bm.executable_path}\n\n"
                    "Note: If this benchmark requires administrator rights,\n"
                    "Windows will show a UAC prompt. The app itself remains non-elevated."
                )

        confirm_box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        confirm_box.setDefaultButton(QMessageBox.No)

        if confirm_box.exec() != QMessageBox.Yes:
            self.run_log.append(f"Launch of {bm.display_name} was cancelled by user.")
            return

        # ── Launch via background worker (GUI thread never blocks) ──────────
        self._launch_worker = LaunchWorker(bm, timeout=5)
        self._launch_worker.progress.connect(self._on_launch_progress)
        self._launch_worker.finished.connect(self._on_launch_finished)
        self._launch_worker.start()

    @Slot(str)
    def _on_launch_progress(self, msg: str):
        """Handle launch worker progress signal."""
        self.run_log.append(msg)

    @Slot(dict)
    def _on_launch_finished(self, result: dict):
        """Handle launch worker finished signal."""
        status_line = f"[{result.get('status', 'info').upper()}] {result.get('message', '')}"
        if result.get('elevation_used'):
            status_line += " (elevation was required)"
        self.run_log.append(status_line)
        self._launch_worker = None

    def _launch_web_benchmark(self, bm: BenchmarkInfo, definition):
        """Launch a web benchmark with version and browser selection.

        Shows version choice (defaulting to current), superseded warnings,
        browser choice from detected browsers, and explicit confirmation.
        """
        versions = definition.benchmark_page_versions

        # Build version labels
        version_labels = []
        default_idx = 0
        for i, v in enumerate(versions):
            label = f"{v['version']}"
            if v.get('status') == 'superseded':
                label += " (superseded)"
            elif v.get('status') == 'current':
                default_idx = i
                label += " (current, default)"
            version_labels.append(label)

        # Get detected browsers
        browser_info = self.benchmark_manager.browser_info

        # Build confirmation dialog
        confirm_dialog = QDialog(self)
        confirm_dialog.setWindowTitle(f"Launch {bm.display_name}")
        confirm_dialog.setMinimumWidth(500)
        layout = QVBoxLayout(confirm_dialog)

        # Version selection
        version_group = QGroupBox("Benchmark Version")
        v_layout = QVBoxLayout(version_group)
        version_combo = QComboBox()
        for vl in version_labels:
            version_combo.addItem(vl)
        version_combo.setCurrentIndex(default_idx)
        v_layout.addWidget(version_combo)

        # Superseded warning label
        warning_label = QLabel("")
        warning_label.setStyleSheet("color: #C62828; font-weight: bold;")
        warning_label.setWordWrap(True)
        v_layout.addWidget(warning_label)

        def on_version_changed(idx):
            v = versions[idx]
            if v.get('status') == 'superseded':
                warning_label.setText(
                    f"WARNING: Version {v['version']} is superseded. "
                    "Scores are not comparable with the current version. "
                    "Each version is treated as a separate series."
                )
                warning_label.show()
            else:
                warning_label.hide()

        version_combo.currentIndexChanged.connect(on_version_changed)
        on_version_changed(default_idx)  # initial check
        layout.addWidget(version_group)

        # Browser selection
        if browser_info:
            browser_group = QGroupBox("Browser")
            b_layout = QVBoxLayout(browser_group)
            browser_combo = QComboBox()
            for bname, bdata in browser_info.items():
                ver = bdata.get('version', 'unknown')
                label = f"{bname} {ver}"
                if bdata.get('found_by_fallback'):
                    label += " (found by fallback path, unverified)"
                browser_combo.addItem(label)
            b_layout.addWidget(browser_combo)
            layout.addWidget(browser_group)
        else:
            no_browser_label = QLabel(
                "No compatible browsers detected. The system default browser will be used."
            )
            no_browser_label.setStyleSheet("color: #E65100;")
            layout.addWidget(no_browser_label)
            browser_combo = None

        # URL preview
        url_label = QLabel(f"URL: {versions[default_idx]['url']}")
        url_label.setWordWrap(True)
        url_label.setStyleSheet("font-style: italic; color: palette(placeholder-text);")
        layout.addWidget(url_label)

        def on_url_version_changed(idx):
            url_label.setText(f"URL: {versions[idx]['url']}")

        version_combo.currentIndexChanged.connect(on_url_version_changed)

        # Buttons
        btn_box = QDialogButtonBox(
            QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
            Qt.Horizontal, confirm_dialog
        )
        btn_box.accepted.connect(confirm_dialog.accept)
        btn_box.rejected.connect(confirm_dialog.reject)
        btn_box.button(QDialogButtonBox.Ok).setText("Launch")
        layout.addWidget(btn_box)

        if confirm_dialog.exec() != QDialog.Accepted:
            self.run_log.append(f"Launch of {bm.display_name} was cancelled by user.")
            return

        # User confirmed — spawn browser via worker (off GUI thread)
        chosen_idx = version_combo.currentIndex()
        chosen_version = versions[chosen_idx]
        url = chosen_version['url']

        browser_path = None
        browser_name = None
        if browser_combo is not None:
            chosen_browser_name = list(browser_info.keys())[browser_combo.currentIndex()]
            browser_path = browser_info[chosen_browser_name]['path']
            browser_name = chosen_browser_name

        self._launch_web_worker(
            bm, url, chosen_version['version'],
            browser_path=browser_path, browser_name=browser_name,
        )

    def _launch_web_worker(
        self, bm: BenchmarkInfo, url: str, version_str: str,
        browser_path: Optional[str] = None, browser_name: Optional[str] = None,
    ):
        """Spawn a worker to open the browser for a web benchmark."""
        if self._launch_worker is not None and self._launch_worker.isRunning():
            self.run_log.append("[INFO] A launch is already in progress. Please wait.")
            return

        worker = _WebLaunchWorker(bm, url, version_str, browser_path, browser_name)
        worker.finished.connect(self._on_launch_finished)
        worker.progress.connect(self._on_launch_progress)
        self._launch_worker = worker  # type: ignore[assignment]
        self._launch_worker.start()

    def _launch_web_with_url(self, bm: BenchmarkInfo, url: str):
        """Fallback for web benchmarks without page version config.

        Shows a confirmation dialog, then spawns the browser via a worker
        (off the GUI thread).
        """
        if self._launch_worker is not None and self._launch_worker.isRunning():
            self.run_log.append("[INFO] A launch is already in progress. Please wait.")
            return

        confirm_box = QMessageBox(self)
        confirm_box.setIcon(QMessageBox.Question)
        confirm_box.setWindowTitle("Confirm Benchmark Launch")
        confirm_box.setText(f"Open {bm.display_name} in your default web browser?")
        confirm_box.setInformativeText(f"URL: {url}")
        confirm_box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        confirm_box.setDefaultButton(QMessageBox.No)

        if confirm_box.exec() != QMessageBox.Yes:
            self.run_log.append(f"Launch of {bm.display_name} was cancelled by user.")
            return

        worker = _WebLaunchWorker(bm, url, bm.version or 'unknown')
        worker.finished.connect(self._on_launch_finished)
        worker.progress.connect(self._on_launch_progress)
        self._launch_worker = worker
        self._launch_worker.start()
    
    def refresh_history_screen(self):
        """Refresh historical results table from database.

        Excludes test data by default. When "Show test data" is checked, test rows
        are shown with [TEST] and/or [MANUAL] flags in the Flags column.
        """
        if not self.db:
            return
        try:
            include_test = self.show_test_data_cb.isChecked()
            results = self.db.get_all_results(include_test=include_test)
            self.history_table.setRowCount(len(results))
            for row, r in enumerate(results):
                self.history_table.setItem(row, 0, QTableWidgetItem(str(r.get('id', ''))))
                self.history_table.setItem(row, 1, QTableWidgetItem(str(r.get('name', ''))))
                self.history_table.setItem(row, 2, QTableWidgetItem(str(r.get('benchmark_name', ''))))
                self.history_table.setItem(row, 3, QTableWidgetItem(str(r.get('benchmark_version') or 'N/A')))
                score_str = f"{r.get('score', 'N/A')} {r.get('unit', '')}"
                self.history_table.setItem(row, 4, QTableWidgetItem(score_str))
                self.history_table.setItem(row, 5, QTableWidgetItem(str(r.get('created_at', ''))))

                # Flags column
                flags = []
                if r.get('is_test') or r.get('r_is_test'):
                    flags.append("[TEST]")
                if r.get('is_manual') or r.get('r_is_manual'):
                    flags.append("[MANUAL]")
                flag_text = " ".join(flags) if flags else ""
                flag_item = QTableWidgetItem(flag_text)
                if flags:
                    flag_item.setForeground(QColor("#C62828"))
                self.history_table.setItem(row, 6, flag_item)
        except Exception as e:
            logger.debug(f"Could not refresh history table: {e}")
        self.refresh_stats_table()
        self.reload_compare_sessions()

    def search_filters(self) -> Optional[dict]:
        """Current search filters, or None (with a message) if a date is invalid."""
        from datetime import date
        filters = {"text": self.search_text.text().strip() or None,
                   "benchmark_name": self.search_benchmark.currentData(),
                   "date_from": self.search_from.text().strip() or None,
                   "date_to": self.search_to.text().strip() or None}
        for key in ("date_from", "date_to"):
            if filters[key]:
                try:
                    date.fromisoformat(filters[key])
                except ValueError:
                    self.search_error.setText(f"Invalid date {filters[key]!r}: use YYYY-MM-DD")
                    return None
        self.search_error.setText("")
        return filters

    def refresh_sessions_table(self) -> Optional[set]:
        """Fill the sessions table from the search; returns the matching session ids."""
        if not self.db:
            return None
        filters = self.search_filters()
        if filters is None:
            return None
        try:
            sessions = self.db.search_sessions(include_test=self.show_test_data_cb.isChecked(), **filters)
        except Exception as e:
            logger.debug(f"Could not search sessions: {e}")
            return None
        self.sessions_table.setRowCount(len(sessions))
        for row, s in enumerate(sessions):
            flags = " ".join(f for f, on in (("[TEST]", s["is_test"]), ("[MANUAL]", s["is_manual"])) if on)
            cells = [f"#{s['id']}", s["name"], s["created_at"][:16].replace("T", " "),
                     ", ".join(s["benchmarks"]) or "-", str(s["run_count"]),
                     "yes" if s["has_manifest"] else "no", flags]
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col == 0:
                    item.setData(Qt.UserRole, s["id"])
                self.sessions_table.setItem(row, col, item)
        return {s["id"] for s in sessions}

    def refresh_stats_table(self):
        """One row per (session, benchmark) with summarize_runs statistics,
        limited to the sessions matching the current search."""
        if not self.db:
            return
        from app.stats import summarize_runs
        matching = self.refresh_sessions_table()
        try:
            include_test = self.show_test_data_cb.isChecked()
            groups: Dict[tuple, list] = {}
            for run in self.db.get_runs(include_test=include_test):
                if matching is not None and run["session_id"] not in matching:
                    continue
                groups.setdefault((run["session_id"], run["benchmark_name"]), []).append(run)
        except Exception as e:
            logger.debug(f"Could not load runs for statistics: {e}")
            return
        self.stats_table.setRowCount(len(groups))
        for row, ((sid, name), runs) in enumerate(sorted(groups.items(), key=lambda kv: (-kv[0][0], kv[0][1]))):
            summary = summarize_runs(runs, include_test=include_test)
            s = summary["stats"]
            excluded = ", ".join(f"{k} {v}" for k, v in summary["excluded"].items() if v) or "-"
            source = "mixed manual + real" if summary["mixed_sources"] else (
                "MANUAL" if summary["manual_included"] else ("real" if summary["real_included"] else "-"))
            cells = [f"#{sid}", name, str(summary["included"]), _fmt(s["mean"]), _fmt(s["median"]),
                     _fmt(s["min"]), _fmt(s["max"]), _fmt(s["stdev"]), _fmt(s["cv_percent"], 1), excluded, source]
            for col, text in enumerate(cells):
                self.stats_table.setItem(row, col, QTableWidgetItem(text))