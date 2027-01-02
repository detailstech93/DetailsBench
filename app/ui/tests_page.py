"""Tests: every test this PC can run, grouped, with an installed mark, how it runs and a download link
for the ones that are missing. Ticking tests and pressing Run hands them to `run_requested`."""

import re
import time
from dataclasses import dataclass, replace
from typing import Callable, Dict, List, Optional

from PySide6.QtCore import QSize, QTimer, QUrl, Qt, Signal
from PySide6.QtGui import QDesktopServices, QFont, QIcon, QPixmap
from PySide6.QtWidgets import (QCheckBox, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QProgressBar,
                               QPushButton, QScrollArea, QSizePolicy,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from app.database import current_sql
from app.ui import line_progress
from app.ui.look import tokens
from app.catalog import ASSISTED, AUTOMATIC, GROUPS, INSTALLED, MISSING, TYPED_GROUP, TestEntry, counts, minutes_text

SCANNING_TEXT = "Scanning this PC for tests and programs... Tests can start when the scan ends."
COLUMNS = ["Test", "Installed", "How it runs", "Verified", "Time", ""]
MODE_TEXT = {AUTOMATIC: "Automatic", ASSISTED: "Assisted (you start it)", "manual": "Manual (you type the score)"}
STATE_TEXT = {INSTALLED: "✔ installed", MISSING: "⬇ not installed", "unusable": "⚠ cannot run"}
NOT_SUPPORTED = "⚠ not supported here"
HUNG = "⚠ hung the graphics card"
HUNG_TIP = "Left out of runs of several tests until it finishes all its runs. Try again runs it alone."
TRY_AGAIN = "Not run any more. Try again after a new graphics driver."
STATE_COLOR = {INSTALLED: "#15803d", MISSING: "#757575", "unusable": "#B26A00"}
EMULATED_COLOR = "#8E24AA"      # the name of a test that runs emulated (owner, 2026-10-23)
EMULATED_TIP = "Runs emulated: there is no build of it for this computer's processor, Windows runs another one"


IN_LINE = "Skip (in line "         # an install waiting in line, as the button says it


TICK_MS = 300                   # the run line and the dots
STILL_MS = 5000                 # during the idle power test, its dot not blinking: the screen's own work is in the watts
IDLE_POWER = "idle_power"       # app/idle_power.py


@dataclass
class RunState:
    """What is running now, for the progress bar. total None = no run count (a game capture)."""
    running: bool = False
    done: int = 0
    total: Optional[int] = None
    text: str = ""
    fraction: float = 0.0           # of the run going on now (a stress test knows it from its minutes)
    share: Optional[float] = None   # a download: the part done (0..1), with no runs
    marks: Optional[Dict[str, str]] = None  # a plan: test id -> running / ok / failed / skipped (the dots)
    order: Optional[List[str]] = None       # a plan: the tests in the order they run (the number in each dot)
    counts: str = "run"             # what done / total count: "game" in a line of games; "" = not said, only the
                                    # percent (a plan: its text has the test's own runs, "run 1 of 3")


def with_install_dot(state: RunState, test_id: Optional[str], queued: List[str] = ()) -> RunState:
    """A blue blinking dot by the test whose app is downloading or installing now (owner, 2026-10-22), and an amber
    "in line" dot with its place by each download waiting behind it (owner 2026-12-14)."""
    if not (state.running and test_id):
        return replace(state, marks={})
    marks = {test_id: "installing", **{q: "queued" for q in queued if q != test_id}}
    return replace(state, marks=marks, order=[q for q in queued if q != test_id])   # place n = "in line n"


def progress_percent(state: RunState) -> Optional[int]:
    if state.share is not None and not state.total:
        return max(0, min(100, round(100 * state.share)))
    if not state.total:
        return None
    return max(0, min(100, round(100 * (state.done + state.fraction) / state.total)))


def forced_matches(note: str, wanted: Dict[str, object]) -> bool:
    """The run's note wrote every one of these settings ("Forced: resolution 2560x1440, preset Ultra, ...")."""
    items = _forced(note)
    return items is not None and all(f"{k} {v}" in items for k, v in wanted.items())


def _forced(note) -> Optional[set]:
    forced = next((part[len("Forced: "):] for part in str(note or "").split("; ") if part.startswith("Forced: ")), None)
    return None if forced is None else set(forced.split(", "))


def _day(when) -> str:
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(when)).strftime("%d %b").lstrip("0")
    except ValueError:
        return str(when)[:10]


def does_not_run(db, app_id, wanted: Optional[Dict[str, object]]) -> Optional[tuple]:
    """(why, "30 Dec") when the game's newest try here with exactly these forced settings ended because this PC cannot
    run them (owner 2026-12-30), else None. Other settings are never guessed from it."""
    from app.library.failures import GAME_CANNOT, game_reason
    if not app_id or not wanted:
        return None
    try:
        cur = db._get_connection().cursor()
        cur.execute("SELECT note, timestamp FROM results WHERE benchmark_name LIKE 'frames_%' AND note LIKE ? AND "
                    "COALESCE(is_test, 0) = 0 AND ((passed = 1 AND score IS NOT NULL) OR "
                    + " OR ".join(["note LIKE ?"] * len(GAME_CANNOT)) + ") ORDER BY id DESC",
                    [f"%game_{app_id}_%"] + [f"%{text}%" for text in GAME_CANNOT])
        wants = {f"{k} {v}" for k, v in wanted.items()}
        found = next((r for r in cur.fetchall() if _forced(r[0]) == wants), None)
    except Exception:                       # no database (or an older one)
        return None
    why = game_reason(found[0]) if found else None
    return (why, _day(found[1])) if why else None


def last_result(db, test_id: str, app_id: Optional[str] = None,
                wanted: Optional[Dict[str, object]] = None) -> Optional[tuple]:
    """This PC's last run of a test that has a score: (value text, unit, "3 Dec"), or None (the game cards).
    A game card (owner 2026-12-15): its game's runs (their run folder names its Steam id: the stored name follows
    the game's program), and with wanted only a run with exactly the settings shown on the card."""
    try:
        cur = db._get_connection().cursor()
        like = f"%game_{app_id}_%" if app_id else None
        cur.execute("SELECT session_id, benchmark_name, note FROM results WHERE (benchmark_name = ? OR "
                    "(? IS NOT NULL AND benchmark_name LIKE 'frames_%' AND note LIKE ?)) AND passed = 1 AND "
                    "score IS NOT NULL AND COALESCE(is_warmup, 0) = 0 AND COALESCE(is_test, 0) = 0 "
                    f"AND {current_sql()} ORDER BY id DESC", (test_id, like, like))
        row = next((r for r in cur.fetchall() if wanted is None or forced_matches(r[2], wanted)), None)
        if not row:
            return None
        cur.execute("SELECT AVG(score), MAX(unit), MAX(timestamp) FROM results WHERE session_id = ? AND "
                    "benchmark_name = ? AND passed = 1 AND score IS NOT NULL AND COALESCE(is_warmup, 0) = 0 "
                    f"AND {current_sql()}",
                    (row[0], row[1]))
        mean, unit, when = cur.fetchone()
    except Exception:                       # no database (or an older one): no result shown
        return None
    return f"{mean:,.1f}", unit or "", _day(when)


def progress_line(state: RunState) -> str:
    """The mock-up's line: "Running Blender... run 2 of 3 · test 3 of 8"."""
    bits = [state.text]
    # owner 2026-12-18: a game showed "run 1 of 1" (the games of its line); its own runs are in its text
    if state.total and state.counts and (state.counts != "game" or state.total > 1):
        bits.append(f"{state.counts} {min(state.done + 1, state.total)} of {state.total}")
    return " · ".join(b for b in bits + [test_place(state)] if b)


def test_place(state: RunState) -> str:
    """"test 3 of 8": the place of the test running now, or "" when it is the only one."""
    order, marks = state.order or [], state.marks or {}
    now = next((n for n, t in enumerate(order, 1) if marks.get(t) == "running"), None)
    return f"test {now} of {len(order)}" if now and len(order) > 1 else ""


def elapsed_text(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}" if seconds >= 3600 \
        else f"{seconds // 60}:{seconds % 60:02d}"


def install_plan(entry: TestEntry, host=None) -> Optional[dict]:
    """How a missing test can be installed with one click on this OS and architecture (app/install/plans.py),
    or None: only its official download page."""
    from app.install.plans import plan_for
    ref = entry.ref if isinstance(entry.ref, dict) else {}
    return plan_for(entry.id, entry.source, ref.get("app_id", ref.get("appid")), host)


def text_share(text: str) -> Optional[float]:
    """The part done that a step's text ends with ("Downloading Blender 5.2.0... 70 %"), or None."""
    found = re.search(r"(\d{1,3}(?:\.\d+)?)\s*%\s*$", text or "")
    return min(1.0, float(found.group(1)) / 100) if found else None


def program_key(plan: dict, test_id: str) -> tuple:
    """What an install puts on the computer: tests that share a program (PassMark's marks, Cinebench's two runs,
    HandBrake's two encoders, Blender CPU and GPU) have the same key."""
    return (plan["kind"], plan.get("winget") or plan.get("folder") or plan.get("package") or plan.get("test_id")
            or test_id)


LMSTUDIO_URL = "https://lmstudio.ai/download"


def needs_lmstudio(entry: TestEntry, host=None, lms=None) -> bool:
    """A fixed AI model downloads through LM Studio's lms tool: without LM Studio there is nothing to install it
    with (owner, 2026-10-20: "Install selected" said so for three models). LM Studio itself is installed by hand."""
    plan = install_plan(entry, host)
    if not plan or plan["kind"] != "lmstudio":
        return False
    if lms is None:
        from app.ai.lmstudio import lms_path as lms
    return lms() is None


def lmstudio_one_click(host=None) -> bool:
    """Linux and Windows, x64/arm64: LM Studio's official install.sh / install.ps1 (app/ai/lmstudio_linux.py)."""
    from app.install.plans import this_host
    host = host or this_host()
    return host.os in ("linux", "windows") and host.arch in ("x64", "arm64")


def installable(entry: TestEntry, host=None, lms=None) -> bool:
    return install_plan(entry, host) is not None and not needs_lmstudio(entry, host, lms)


def state_text(entry: TestEntry) -> str:
    if not entry.compatible:
        return "✖ " + (entry.compatibility_reason or "not for this PC")
    if entry.refused:
        return HUNG if entry.hung else NOT_SUPPORTED
    lacks = getattr(entry.ref, "lacks", None) if entry.state == "unusable" else None
    return f"⚠ {lacks}" if lacks else STATE_TEXT.get(entry.state, entry.state)


def mode_text(entry: TestEntry) -> str:
    """Owner 2026-12-28: a test whose score is typed said "Automatic", as its run is started by the app."""
    if entry.mode == AUTOMATIC and entry.waits_for_typed_score():
        return "You type the score"
    return MODE_TEXT.get(entry.mode, entry.mode)


SKIP_TIPS = {"test": "Ends only the test going on (the report says how far it got); the other tests go on.",
             "download": "Ends only the download going on; the next one in line starts.",
             "game": "Ends only the game going on (its settings and saves are put back, its report says how far "
                     "it got); the next one in line starts."}


def name_text(e: TestEntry) -> str:
    """A game's name with its upscalers and ray tracing (owner, 2026-11-04), else the name."""
    from app.games.presets import features_text
    from app.ui.run_tests import game_of
    game = game_of(e)
    features = features_text(game[0]) if game else ""
    return f"{e.name}   ({features})" if features else e.name


POWER_TIPS = {
    "source": "Battery or charger. Click: the power settings.",
    "plan": "Windows' power plan (Control Panel). High performance locks the power mode to Best performance. "
            "Click: Power Options.",
    "mode": "The power mode (Windows: Settings > System > Power, only with the Balanced plan; Linux: the power "
            "profile). Click: where it is set.",
}


def power_kind(part: str) -> str:
    return "source" if part.startswith("On ") else "plan" if part.endswith(" plan") else "mode"


def power_bar_html(parts: list) -> str:
    """The power line, each part a colored link to where it is set (owner 2026-12-14: always on Tests and Games)."""
    import html
    out = []
    for text, color in parts:
        style = f"color:{color}; text-decoration:none" if color else "text-decoration:none"
        out.append(f'<a href="power:{power_kind(text)}" style="{style}"><b>{html.escape(text)}</b></a>')
    return " · ".join(out)


def open_power_setting(kind: str, platform: str = None, desktop: str = None, popen=None, open_url=None) -> bool:
    """Opens where the power source / plan / mode is set; False where this system has no known place."""
    import os
    import subprocess
    import sys
    platform = platform or sys.platform
    popen = popen or subprocess.Popen
    open_url = open_url or (lambda url: QDesktopServices.openUrl(QUrl(url)))
    try:
        if platform == "win32":
            if kind == "plan":
                popen(["control.exe", "powercfg.cpl"])
            else:
                open_url("ms-settings:powersleep")      # System > Power (& battery): the power mode, battery
            return True
        if platform.startswith("linux"):
            desktop = (desktop if desktop is not None else os.environ.get("XDG_CURRENT_DESKTOP", "")).upper()
            if "KDE" in desktop:
                popen(["systemsettings", "kcm_powerdevilprofilesconfig"])
            elif "GNOME" in desktop:
                popen(["gnome-control-center", "power"])
            else:
                return False
            return True
    except OSError:
        return False
    return False


# Linux power profiles, set through the system's profile service (power-profiles-daemon or tuned-ppd), as the desktop's
# own switch does; owner 2026-12-14: on the BC-250 (KDE, no battery) the settings page opened had no profile switch
PROFILES = (("power-saver", "Power saving"), ("balanced", "Balanced"), ("performance", "Best performance"))


def set_power_profile(name: str, run=None) -> bool:
    import subprocess
    try:
        out = (run or subprocess.run)(["busctl", "set-property", "net.hadess.PowerProfiles", "/net/hadess/PowerProfiles",
                                       "net.hadess.PowerProfiles", "ActiveProfile", "s", name],
                                      capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False
    return out.returncode == 0


def power_link(parent, link: str, platform: str = None, choose=None, set_profile=set_power_profile, fallback=None) -> None:
    """A click on the power bar: on Linux the mode is picked from a small menu (the owner's own click), the rest open
    where they are set."""
    import sys
    kind = link.split(":", 1)[-1]
    if (platform or sys.platform).startswith("linux") and kind == "mode":
        if choose is None:
            def choose():
                from PySide6.QtGui import QCursor
                from PySide6.QtWidgets import QMenu
                menu = QMenu(parent)
                for name, label in PROFILES:
                    menu.addAction(label).setData(name)
                picked = menu.exec(QCursor.pos())
                return picked.data() if picked else None
        name = choose()
        if name:
            set_profile(name)
        return
    (fallback or open_power_setting)(kind)


class TestsPage(QWidget):
    __test__ = False        # not a pytest class
    run_requested = Signal(list)      # [TestEntry], all can_run()
    run_all_requested = Signal(list)  # every entry shown (app/ui/run_all.py offers the installs first)
    run_plan_requested = Signal()     # "Run a saved plan..." (app/experiment.py)
    battery_requested = Signal()      # "Battery test..." (app/battery_test.py, plan 3.3)
    ai_models_requested = Signal()    # "AI models..." (app/ui/ai_models_dialog.py)
    remote_requested = Signal()       # "Remote: ON/OFF..." (app/ui/remote_control.py)
    admin_requested = Signal()        # "Restart as administrator" (app/ui/admin_restart.py)
    rescan_requested = Signal()
    install_requested = Signal(object)      # TestEntry: missing, with a one-click install (app/install)
    lmstudio_install_requested = Signal()   # Linux: LM Studio itself, for the AI models
    queue_requested = Signal(object)        # TestEntry: Install pressed during an install (it waits in line)
    dequeue_install_requested = Signal(object)  # TestEntry: "Skip (in line n)" clicked (it leaves the line)
    queue_run_requested = Signal(list)      # [TestEntry]: "Queue next" while tests run (added to that run)
    unqueue_one = Signal(object, str)       # TestEntry, settings: "Skip" on one of a game's runs in line
    unqueue_requested = Signal(object)      # TestEntry: "Skip" on a test in line (taken out before it starts)
    install_many_requested = Signal(list)   # the ticked missing tests: installed one after the other (app/ui/run_all)

    def __init__(self, open_url: Optional[Callable[[str], object]] = None, parent=None):
        super().__init__(parent)
        self.entries: List[TestEntry] = []
        self.items: Dict[str, QTreeWidgetItem] = {}
        self.siblings: Dict[str, List[str]] = {}       # the tests that share a program not installed yet
        self.marks: Dict[str, str] = {}      # the dots of the last plan (show_marks)
        self.scrolled_to: Optional[str] = None   # the running test the list last scrolled to
        from app.ui.links import open_link
        self.open_url = open_url or open_link
        self.host = None            # app/install/plans.Host; None: this computer (tests set one)
        # owner, 2026-10-20: games have their own section (Games) and never run together with the tests
        self.section = "tests"

        from app.ui import look
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        # the approved mock-up (owner, plan 4.3): the title with its summary, the buttons, the run going on, the dots'
        # legend, the list (or the game cards and their settings), the Run row
        title_row = QHBoxLayout()
        self.head = look.mark(QLabel("Tests"), "h1")
        self.summary = look.mark(QLabel("Looking for installed tests..."), "sub")
        title_row.addWidget(self.head)
        title_row.addSpacing(10)
        title_row.addWidget(self.summary, 1)
        layout.addLayout(title_row)

        self.buttons_box = QWidget()        # the Tests buttons (the Games screen has none: owner, games come from Steam)
        bl = QVBoxLayout(self.buttons_box)
        bl.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        self.all_btn = QPushButton("Select all installed")
        self.all_btn.clicked.connect(self.select_all_installed)
        self.missing_btn = QPushButton("Select all not installed")
        self.missing_btn.setToolTip("Ticks every test that is not installed and that the app can install.")
        self.missing_btn.clicked.connect(self.select_all_missing)
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.clicked.connect(lambda: self.set_all(False))
        # owner, 2026-10-20: tick several tests that are not installed and install them all with one button
        self.install_btn = QPushButton("Install selected...")
        self.install_btn.setToolTip("Installs the ticked tests that are not installed, one after the other, each "
                                    "from its official source (you are asked first). Windows: the app can start "
                                    "again as administrator first, so Windows asks only once.")
        self.install_btn.clicked.connect(self.install_selected)
        self.rescan_btn = QPushButton("Refresh")      # owner 2026-12-31: under its old long name it was not found
        self.rescan_btn.setToolTip("You installed a program yourself: look for the installed tests again.")
        self.rescan_btn.clicked.connect(self.rescan_requested.emit)
        self.show_all = QCheckBox("Show tests this PC cannot run")
        self.show_all.toggled.connect(lambda _: self.fill())
        # owner, 2026-10-24: ticked or not at any time, also in the middle of a run; read when the run ends
        from app.ui import shutdown_after
        self.shutdown_box = QCheckBox("Shut down the computer when the run ends")
        self.shutdown_box.setToolTip("When the run going on and every test in line after it are over: only once "
                                     "every result and report is saved, with 60 s to cancel.")
        not_offered = shutdown_after.why_not_offered()
        if not_offered:
            self.shutdown_box.setEnabled(False)
            self.shutdown_box.setToolTip(not_offered.capitalize() + ".")
        for b in (self.all_btn, self.missing_btn, self.clear_btn, self.install_btn, self.rescan_btn):
            bar.addWidget(b)
        bar.addStretch(1)
        bar.addWidget(self.shutdown_box)    # owner 2026-12-08: the two ticks at the end of the buttons' line,
        bar.addSpacing(16)                  # one line less above the tests
        bar.addWidget(self.show_all)
        bl.addLayout(bar)
        layout.addWidget(self.buttons_box)

        # owner, 2026-10-20: while the app scans the PC for tests nothing starts, and the screen says so
        self.scan_banner = QLabel(SCANNING_TEXT)
        self.scan_banner.setWordWrap(True)
        self.scan_banner.setStyleSheet("QLabel { background: #fef3c7; color: #92400e; border: 1px solid #f59e0b; "
                                       "border-radius: 4px; padding: 8px; font-weight: bold; }")
        self.scan_banner.setVisible(False)
        layout.addWidget(self.scan_banner)

        # the run going on, above the list: what runs, the bar, its percent, time, skip and stop
        self.progress_box = look.mark(QFrame(), "card")
        lines = QVBoxLayout(self.progress_box)         # the text above the bar: beside it, it made the bar short
        lines.setContentsMargins(16, 8, 12, 8)
        lines.setSpacing(4)
        box = QHBoxLayout()
        self.progress_label = QLabel("")
        self.progress_label.setStyleSheet("font-weight: bold;")
        self.progress_label.setWordWrap(True)          # owner 2026-12-08: the end text on its own short lines
        self.progress_bar = QProgressBar()
        self.progress_bar.setFormat("%p%")
        self.progress_bar.setTextVisible(False)
        self.percent_label = QLabel("")
        self.percent_label.setStyleSheet("font-weight: bold;")
        self.elapsed_label = look.mark(QLabel(""), "sub")
        self.record_btn = QPushButton("Enter the score...")
        self.record_btn.setVisible(False)
        self.record_btn.clicked.connect(self._record)
        self.report_btn = QPushButton("Open report")
        self.report_btn.setVisible(False)
        self.report_btn.clicked.connect(lambda: self.report_fn and self.report_fn())
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self._stop)
        self.skip_btn = QPushButton("Skip this test")
        self.skip_what = "test"             # "download" during installs (owner, 2026-10-22)
        self.skip_btn.setToolTip(SKIP_TIPS["test"])
        self.skip_btn.setVisible(False)
        self.skip_btn.clicked.connect(self.skip)
        # a line of several tests: the test's place in it, and the line's time (owner 2026-12-26)
        self.line_label = look.mark(QLabel(""), "sub")
        self.line_label.setWordWrap(True)
        self.line_time = look.mark(QLabel(""), "sub")
        under = QHBoxLayout()
        under.addWidget(self.line_label, 1)
        under.addWidget(self.line_time)
        lines.addWidget(self.progress_label)
        lines.addLayout(box)
        lines.addLayout(under)
        self.line_label.hide()
        self.line_time.hide()
        box.addWidget(self.progress_bar, 1)
        box.addWidget(self.percent_label)
        box.addWidget(self.elapsed_label)
        for b in (self.record_btn, self.report_btn, self.skip_btn, self.stop_btn):
            box.addWidget(b)
        self.progress_box.setVisible(False)
        layout.addWidget(self.progress_box)

        dots = " ".join(f'<span style="color:{MARK_COLOR[k]}">●</span> {w}&nbsp;&nbsp;' for k, w in LEGEND)
        self.legend = look.mark(QLabel("The number is the test's place in the run; the dot says where it is: "
                                       + dots), "sub")
        self.legend.setStyleSheet("font-size: 12px;")
        layout.addWidget(self.legend)

        self.tree = QTreeWidget()
        self.tree.setIconSize(QSize(38, 16))      # the run place beside its dot (_dot)
        self.tree.setColumnCount(len(COLUMNS))
        self.tree.setHeaderLabels(COLUMNS)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in range(1, len(COLUMNS)):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        self.tree.itemChanged.connect(lambda *_: self.update_run_button())
        self.tree.itemDoubleClicked.connect(self._on_double_click)
        layout.addWidget(self.tree, 1)

        # Games (owner, plan 4.3): a card per game, then the game settings on the screen itself
        self.games_area = QScrollArea()
        self.games_area.setWidgetResizable(True)
        self.games_area.setFrameShape(QFrame.NoFrame)
        self.games_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)    # owner 2026-12-15: no side slider
        games_body = QWidget()
        games_col = QVBoxLayout(games_body)
        games_col.setContentsMargins(0, 0, 0, 0)
        games_col.setSpacing(12)
        self.cards_box = QWidget()
        self.cards_grid = QGridLayout(self.cards_box)
        self.cards_grid.setContentsMargins(0, 0, 0, 0)
        self.cards_grid.setSpacing(10)
        games_col.addWidget(self.cards_box)
        self.game_box = None                # PresetBox (app/ui/run_tests.py), set by the window: set_game_box
        self.game_box_holder = QVBoxLayout()
        games_col.addLayout(self.game_box_holder)
        games_col.addStretch(1)
        self.games_area.setWidget(games_body)
        self.games_area.setVisible(False)
        layout.addWidget(self.games_area, 1)

        self.bottom = look.mark(QFrame(), "bar")     # the bar of every screen, as on Games (owner 2026-12-08)
        row = QHBoxLayout(self.bottom)
        row.setContentsMargins(14, 10, 14, 10)
        self.games_info = QLabel("")
        self.games_info.setVisible(False)
        self.hint = look.mark(QLabel("Nothing ticked: the button runs all the tests"), "sub")
        self.run_btn = look.mark(QPushButton("Run selected..."), "amber")
        self.run_btn.clicked.connect(self.run_selected)
        self.run_plan_btn = QPushButton("Run a saved plan...")
        self.run_plan_btn.setToolTip("Every run from this screen is saved as a plan (tests, runs, warm-ups, pause, "
                                     "game settings). Pick one to run the same again.")
        self.run_plan_btn.clicked.connect(lambda: self.blocked() or self.run_plan_requested.emit())
        self.battery_btn = QPushButton("Battery test...")
        self.battery_btn.setToolTip("How long a laptop lasts on its battery: quick (95 % to 75 %, 3 runs to trust "
                                    "it) or full (until it shuts down).")
        self.battery_btn.clicked.connect(lambda: self.blocked() or self.battery_requested.emit())
        self.ai_models_btn = QPushButton("AI models...")
        self.ai_models_btn.setToolTip("The LM Studio models measured with fixed settings (llama-benchy): add your "
                                      "own model or remove it again.")
        self.ai_models_btn.clicked.connect(lambda: self.busy or self.ai_models_requested.emit())
        self.remote_btn = QPushButton("Remote: OFF...")
        self.remote_btn.setToolTip("Start tests from a phone or another computer on the local network (off until "
                                   "you switch it on).")
        self.remote_btn.clicked.connect(self.remote_requested.emit)
        self.admin_btn = QPushButton("Restart as administrator")
        self.admin_btn.setToolTip("Windows asks once, here at the PC; then PassMark and game benchmarks start "
                                  "without a prompt, also from the phone (until the app closes).")
        self.admin_btn.clicked.connect(self.admin_requested.emit)
        self.admin_btn.setVisible(False)
        self.tools_box = QWidget()          # the Tests row's own buttons (not on the Games bar)
        tl = QHBoxLayout(self.tools_box)
        tl.setContentsMargins(0, 0, 0, 0)
        for b in (self.admin_btn, self.remote_btn, self.run_plan_btn, self.battery_btn):
            tl.addWidget(b)
        self.ai_models_btn.setParent(self.tools_box)
        self.ai_models_btn.setVisible(False)    # owner 2026-12-08: the AI models are set under Advanced now
        row.addWidget(self.tools_box)
        self.power_bar = QLabel("")          # battery or charger, plan, mode: always shown, each opens its place
        self.power_bar.setTextFormat(Qt.RichText)
        self.power_bar.setToolTip("\n".join(POWER_TIPS.values()))
        self.power_bar.linkActivated.connect(lambda link: power_link(self, link))
        row.addWidget(self.power_bar)
        row.addWidget(self.games_info)
        row.addStretch(1)
        row.addWidget(self.hint)
        row.addWidget(self.run_btn)
        layout.addWidget(self.bottom)

        self.get_state: Callable[[], RunState] = RunState
        self.stop_fn: Callable[[], object] = lambda: None
        self.skip_fn: Optional[Callable[[], object]] = None     # a plan of several tests: skip the one going on
        self.record_fn: Optional[Callable[[], object]] = None
        self.report_fn: Optional[Callable[[], object]] = None
        self.busy = False
        # during an install, Install still works for downloads that can wait in line (owner, 2026-10-22); the window
        # sets this: can_queue(None) = an install is going on that takes more, can_queue(entry) = this one can wait
        self.can_queue: Callable[..., bool] = lambda entry=None: False
        self.last_result: Callable[..., Optional[tuple]] = lambda test_id, *a: None   # the window: last_result()
        self.does_not_run: Callable[..., Optional[tuple]] = lambda app_id, wanted: None      # and does_not_run()
        self.hung_here: Callable[[], Dict[str, dict]] = dict       # the window: library/failures.py hung_here()
        self.driver_now: Callable[[], str] = str                   # the window: today's graphics driver
        self.not_supported: Callable[[], Dict[str, str]] = dict     # the window: library/failures.py not_supported()
        self.can_add: Callable[[], bool] = lambda: False        # the window: a run that takes queued tests
        self.waiting: Callable[[], Dict[str, str]] = dict        # the window: tests in line after it (their dots)
        self.line: Callable[[], Optional[dict]] = lambda: None   # the window: line_progress.info
        self.game_seconds: Callable[[], Dict[str, float]] = dict    # the window: line_progress.game_seconds
        self.line_on = False    # what runs (or ran last) is a run of tests, not an install
        self.adding = False     # each test's own Run button says "Queue next" (owner, 2026-10-24; not Run selected)
        self.taking = False
        self.scanning = False
        self.started_at: Optional[float] = None
        self.power_timer = QTimer(self)          # the power bar, read every 10 s (power_now waits as long)
        self.power_timer.setInterval(10_000)
        self.power_timer.timeout.connect(self.refresh_power)
        self.power_timer.start()
        QTimer.singleShot(0, self.refresh_power)
        self.timer = QTimer(self)
        self.timer.setInterval(TICK_MS)
        self.timer.timeout.connect(self.refresh_progress)
        self.update_run_button()

    # ---- list ----------------------------------------------------------------
    def set_entries(self, entries: List[TestEntry]):
        keep = set(self.selected_ids())
        self.entries = list(entries)
        self.mark_refused()
        groups: Dict[tuple, List[str]] = {}
        for e in self.entries:              # tests of one program show its line and its dot together (Fedora,
            plan = install_plan(e, self.host) if e.state == MISSING and e.source != "steam" else None
            if plan:                        # 2026-10-22: only Blender CPU said "In line", Blender GPU still "Install")
                groups.setdefault(program_key(plan, e.id), []).append(e.id)
        self.siblings = {tid: ids for ids in groups.values() for tid in ids}
        self.fill(keep)
        self._summary()

    def _summary(self):
        c = counts(self.section_entries())
        what = "games" if self.section == "games" else "tests"
        if what == "games":
            self.summary.setText("Each game's own built-in benchmark, the app runs it and reads the result")
            return
        self.summary.setText(f"{c['compatible']} {what} can run on this PC; {c['installed']} of them are installed."
                             + (f" {c['incompatible']} more are for other systems." if c["incompatible"] else ""))

    def set_section(self, section: str):
        """Tests (everything but games) or Games: what the list shows; a selection never mixes the two."""
        section = "games" if section == "games" else "tests"
        if section == self.section:
            return
        self.set_all(False)
        self.section = section
        games = section == "games"
        self.head.setText("Games" if games else "Tests")
        self.buttons_box.setVisible(not games)      # owner: games come from Steam, nothing to install here
        self.tools_box.setVisible(not games)
        self.legend.setVisible(not games)
        self.games_info.setVisible(games)
        self.show_all.setText("Show games this PC cannot run" if games else "Show tests this PC cannot run")
        self.fill(set())
        self._summary()

    def section_entries(self) -> List[TestEntry]:
        games = self.section == "games"
        return [e for e in self.entries if (e.group == "game") == games]

    def visible_entries(self) -> List[TestEntry]:
        return [e for e in self.section_entries() if e.compatible or self.show_all.isChecked()]

    def fill(self, keep=None):
        keep = set(self.selected_ids()) if keep is None else keep
        games = self.section == "games"
        self.tree.setVisible(not games)
        self.games_area.setVisible(games)
        if games:
            self.tree.clear()
            self._fill_cards(keep)
            return
        self._clear_cards()
        self.tree.blockSignals(True)
        self.tree.clear()
        self.items.clear()
        names = dict(GROUPS)
        visible = self.visible_entries()
        # by name: a program's tests stand together, not its CPU test apart from its graphics ones (owner 2026-12-28)
        typed = sorted((e for e in visible if e.waits_for_typed_score()), key=lambda e: name_text(e).lower())
        groups = [(names[g], [e for e in visible if e.group == g and not e.waits_for_typed_score()])
                  for g, _ in GROUPS]
        # owner, 2026-10-20: tests whose score is typed are kept apart and never ticked into a run of several
        for title, members in groups + [(TYPED_GROUP, typed)]:
            if not members:
                continue
            top = QTreeWidgetItem([f"{title} ({len(members)})"])
            top.setFlags(Qt.ItemIsEnabled)
            f = top.font(0)
            f.setBold(True)
            top.setFont(0, f)
            rows = []
            for e in members:
                item = QTreeWidgetItem([name_text(e), state_text(e), mode_text(e),
                                        "yes" if e.verified else "not yet",
                                        minutes_text(e.expected_minutes, e.time_source), ""])
                item.setData(0, Qt.UserRole, e.id)
                item.setToolTip(0, e.state_reason or "")
                if e.emulated:
                    item.setForeground(0, _brush(EMULATED_COLOR))
                    item.setToolTip(0, EMULATED_TIP + (f"\n{e.state_reason}" if e.state_reason else ""))
                item.setToolTip(1, f"{e.refused}\n{HUNG_TIP if e.hung else TRY_AGAIN}" if e.refused else
                                e.compatibility_reason or e.state_reason or "")
                item.setForeground(1, self.palette().text() if not e.compatible else
                                   _brush(STATE_COLOR.get("unusable" if e.refused else e.state, "#757575")))
                # a typed-score test only runs alone, but can be ticked to install it with others (owner 2026-12-25)
                if (e.can_run() and not e.waits_for_typed_score()) or self.can_install(e):
                    item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable | Qt.ItemIsSelectable)
                    item.setCheckState(0, Qt.Checked if e.id in keep else Qt.Unchecked)
                else:
                    item.setFlags(Qt.ItemIsEnabled)
                    place = QPixmap(14, 16)
                    place.fill(Qt.transparent)
                    item.plain = QIcon(place)       # no box to tick: the name still stands under the others'
                    item.setIcon(0, item.plain)
                rows.append((item, self._action_button(e)))
                self.items[e.id] = item
            top.addChildren([item for item, _ in rows])
            self.tree.addTopLevelItem(top)      # with all its rows: one by one, each measured the columns again
            for item, button in rows:
                if button is not None:
                    self.tree.setItemWidget(item, 5, button)
            top.setExpanded(True)
        self.tree.blockSignals(False)
        self.show_marks(self.marks)
        self._sync_run_buttons()            # new rows (the other section) say Queue next too while a run goes on

    def mark_refused(self) -> bool:
        """A test this PC tried and its graphics cannot run stays listed, says so and is not run any more (owner
        2026-12-26). True when that changed for one."""
        why, hung, changed = self.not_supported(), self.hung_here(), False
        for e in self.entries:
            found = why.get(e.id, "") if e.state == INSTALLED else ""
            e.hung = hung.get(e.id, {}) if e.source == "workload" and e.group != "game" else {}
            if e.hung or getattr(e.ref, "hung_before", False):
                e.ref.hung_before = bool(e.hung)        # tried again, it runs alone (automation_panel typed_runs)
            if e.hung and e.state == INSTALLED:
                found = (f"It hung the graphics card here on {e.hung['on']}"
                         + (f" ({e.hung['driver']})" if e.hung.get("driver") else ""))
            changed, e.refused = changed or found != e.refused, found
        return changed

    def try_again(self, e: TestEntry) -> None:
        """Only the user starts it again: a new graphics driver can change it, and Linux does not say it did."""
        if self.blocked() or e.hung and not self.hang_accepted(e):
            return
        e.refused = ""                          # until the run is over: its result says it again, or not
        self.request_run([e])
        if not self.busy and self.mark_refused():       # cancelled in the run's dialog: as it was
            self.fill()

    def hang_accepted(self, e: TestEntry) -> bool:
        """Owner 2027-01-02: whoever tries such a test again knows what can happen, and whether the driver is new."""
        from app.ui.long_question import ask_buttons
        then, now = e.hung.get("driver"), self.driver_now()
        driver = ("" if not then or not now else
                  "The graphics driver is the same as then." if then == now else f"The graphics driver is another one now: {now}.")
        return ask_buttons(self, "Try again", "\n\n".join(x for x in (
            f"WARNING: {e.name}", f"{e.refused}.", driver,
            "It may hang again: the screen can go black and the PC may need a restart. Save your work first."
            "\nIt runs alone: no other test can wait behind it.") if x), [("Try again", True), ("Cancel", None)], default=1) is True

    def _clear_cards(self):
        while self.cards_grid.count():
            w = self.cards_grid.takeAt(0).widget()
            if isinstance(w, GameCard):
                w.take_settings()           # the settings outlive the card: the next one gets them
            if w is not None:
                w.hide()
                w.deleteLater()

    def _fill_cards(self, keep):
        self._clear_cards()
        self.items.clear()
        for n, e in enumerate(self.visible_entries()):
            card = GameCard(e, self._action_button(e) if e.can_run() else None,
                            lambda: (self.update_run_button(), self.ticks_changed()),
                            self.request_run)
            card.set_last(self.last_result(e.id))
            if e.can_run() and not e.waits_for_typed_score():
                card.setCheckState(0, Qt.Checked if e.id in keep else Qt.Unchecked)
            else:
                card.box.setEnabled(False)
            card.set_preset(self.preset_text(e))
            self.items[e.id] = card
            self.cards_grid.addWidget(card, n // CARD_COLUMNS, n % CARD_COLUMNS)
        for col in range(CARD_COLUMNS):
            self.cards_grid.setColumnStretch(col, 1)
        self._place_settings()
        if self.game_box is not None:
            self.refresh_presets()
        self.show_marks(self.marks)
        self.show_line()
        self._sync_run_buttons()

    def line_view(self, state: Optional[RunState] = None) -> Optional[dict]:
        """The line of tests going on (or the last one) for this screen and the phone, or None."""
        found = self.line() if self.line_on else None
        return line_progress.view(found, state) if found else None

    def show_line(self, seen: Optional[dict] = None) -> None:
        """Each game's card: its runs of the line, what they gave and where the line is (owner 2026-12-26)."""
        seen = seen or self.line_view()
        for test_id, item in self.items.items():
            if isinstance(item, GameCard):
                item.show_runs([r for r in seen["rows"] if r["id"] == test_id] if seen else [],
                               lambda settings, i=test_id: self.unqueue_one.emit(self.entry(i), settings))

    def _place_settings(self) -> None:
        """Each game card gets its game's own settings (owner 2026-12-15)."""
        from app.ui.run_tests import game_of
        for test_id, item in self.items.items():
            e = self.entry(test_id)
            if isinstance(item, GameCard) and e is not None:
                g = game_of(e)
                box = self.game_box.box(g[0]) if self.game_box is not None and g else None
                item.set_settings(box)
        self._show_last()

    def _show_last(self) -> None:
        """Each card's last result is a run with the settings it shows now (owner 2026-12-15)."""
        from app.games import presets
        from app.ui.run_tests import game_of
        for test_id, item in self.items.items():
            e = self.entry(test_id)
            if not (isinstance(item, GameCard) and e is not None):
                continue
            g = game_of(e)
            box = self.game_box.box(g[0]) if self.game_box is not None and g else None
            wanted = None
            if box is not None:
                try:
                    wanted = presets.plan_preset(g[0], box.preset(), (box.offered.get(g[0]) or (None, None))[0])[0]
                except Exception:
                    wanted = None
            last = self.last_result(test_id, g[0] if g else None, wanted)
            item.set_last(last, other=last is None and wanted is not None
                          and self.last_result(test_id, g[0] if g else None, None) is not None,
                          cannot=self.does_not_run(g[0] if g else None, wanted))

    def set_game_box(self, box) -> None:
        """The game settings shown under the cards (a PresetBox for the installed games); a run of games takes
        them, so the run dialog does not ask again."""
        for item in self.items.values():
            if isinstance(item, GameCard):
                item.take_settings()
        if self.game_box is not None:
            for old in self.game_box.boxes.values():
                old.deleteLater()
        self.game_box = box
        if box is not None:
            for app_id, one in box.boxes.items():
                if hasattr(one, "add_set"):         # as on the phone: added settings are meant to run
                    one.add_set.clicked.connect(lambda checked=False, a=app_id: self._tick_game(a))
                for combo in one.combos.values():
                    combo.currentIndexChanged.connect(lambda *_: self.refresh_presets())
                one.on_sets = self.refresh_presets
        self._place_settings()
        self.refresh_presets()

    def _tick_game(self, app_id: str) -> None:
        from app.ui.run_tests import game_of
        for test_id in self.items:
            e = self.entry(test_id)
            if e is not None and (game_of(e) or ("",))[0] == app_id:
                self.set_checked(test_id)

    def preset_text(self, e: TestEntry) -> str:
        return ""                           # owner 2026-12-15: the card shows its settings themselves

    def ticks_changed(self):
        """A game card ticked or unticked: the settings below follow the ticked games."""
        if not getattr(self, "_refreshing", False) and self.game_box is not None:
            self.refresh_presets()

    def refresh_presets(self):
        self._refreshing = True
        try:
            self._mark_missing()
            self._show_last()
        finally:
            self._refreshing = False
        self.update_run_button()

    def _mark_missing(self):
        from app.ui.run_tests import game_of
        unticked = self.__dict__.setdefault("_unticked_for_preset", set())
        for test_id, item in self.items.items():
            e = self.entry(test_id)
            if not (isinstance(item, GameCard) and e is not None):
                continue
            g = game_of(e) if self.game_box is not None else None
            lacks = self.game_box.missing(g[0]) if g and hasattr(self.game_box, "missing") else []
            runnable = e.can_run() and not e.waits_for_typed_score()
            kept = g and getattr(self.game_box.box(g[0]), "sets", None)     # these run, not what the lists show
            if lacks and runnable and not kept:
                # owner 2026-12-15: a game without the chosen setting is unticked at once, so it is plain it will
                # not run; ticked again when the setting is changed back
                if item.checkState(0) == Qt.Checked:
                    unticked.add(test_id)
                item.setCheckState(0, Qt.Unchecked)
                item.set_preset("Not in this game: " + ", ".join(lacks))   # still tickable: ticking it fits the level
                continue
            if runnable and not item.box.isEnabled():
                item.box.setEnabled(True)
            if runnable and test_id in unticked:        # the setting changed back: ticked again
                item.setCheckState(0, Qt.Checked)
            unticked.discard(test_id)
            item.set_preset(self.preset_text(e))

    def button_of(self, item):
        """The row's action button (Run / Install / Queue next / Skip...), of a list row or a game card."""
        return item.button if isinstance(item, GameCard) else self.tree.itemWidget(item, 5)

    def _action_button(self, e: TestEntry) -> Optional[QPushButton]:
        if e.refused:
            b = QPushButton("Try again...")
            b.setProperty("look", "small")
            b.setProperty("run_text", b.text())
            b.clicked.connect(lambda checked=False, x=e: self.try_again(x))
            b.setEnabled(not self.blocked())
            return b
        if e.can_run():
            b = QPushButton("Run alone..." if e.waits_for_typed_score() else "Run...")
            b.setProperty("look", "small")
            b.setProperty("run_text", b.text())
            b.clicked.connect(lambda checked=False, x=e, btn=b: self.unqueue_requested.emit(x)
                              if btn.text() == "Skip" else self.request_run([x]))
            b.setEnabled(not self.blocked())
            return b
        if e.compatible and e.state == MISSING and installable(e, self.host):
            b = QPushButton("Install")
            b.setProperty("look", "small")
            b.setToolTip("Download from the official source and install it (you are asked first)"
                         + (f"\nOfficial page: {e.official_url}" if e.official_url else ""))
            b.clicked.connect(lambda checked=False, x=e: self.request_install(x))
            b.setEnabled(not self.busy or self.can_queue(e))
            return b
        if e.compatible and e.state == MISSING and needs_lmstudio(e, self.host) and lmstudio_one_click(self.host):
            b = QPushButton("Install LM Studio")
            b.setToolTip("This model downloads through LM Studio, which is not installed here. Installs LM Studio's "
                         "server (llmster) with its official install script (you are asked first).")
            b.clicked.connect(lambda checked=False: self.lmstudio_install_requested.emit())
            b.setEnabled(not self.busy)
            return b
        if e.compatible and e.state == MISSING and needs_lmstudio(e, self.host):
            b = QPushButton("Get LM Studio first")
            b.setToolTip("This model downloads through LM Studio, which is not installed here. Install LM Studio "
                         f"from its official page ({LMSTUDIO_URL}), open it once, then press Refresh.")
            b.clicked.connect(lambda checked=False: self.open_url(LMSTUDIO_URL))
            return b
        if e.compatible and e.state == MISSING and e.official_url:
            b = QPushButton("Official download page")
            b.setToolTip(e.official_url)
            b.clicked.connect(lambda checked=False, url=e.official_url: self.open_url(url))
            return b
        return None

    # ---- selection -------------------------------------------------------------
    def entry(self, test_id: str) -> Optional[TestEntry]:
        return next((e for e in self.entries if e.id == test_id), None)

    def selected_ids(self) -> List[str]:
        return [tid for tid, item in self.items.items()
                if item.flags() & Qt.ItemIsUserCheckable and item.checkState(0) == Qt.Checked]

    def selected(self) -> List[TestEntry]:
        return [e for e in (self.entry(t) for t in self.selected_ids()) if e is not None and e.can_run()]

    def can_install(self, e: TestEntry) -> bool:
        """Missing and installable with one click here; Steam games are not (Steam's own dialog, often tens of GB)."""
        return (e.compatible and e.state == MISSING and e.source != "steam"
                and (installable(e, self.host) or (needs_lmstudio(e, self.host) and lmstudio_one_click(self.host))))

    def selected_to_install(self) -> List[TestEntry]:
        return [e for e in (self.entry(t) for t in self.selected_ids()) if e is not None and self.can_install(e)]

    def select_all_missing(self):
        for e in self.section_entries():
            if self.can_install(e):
                self.set_checked(e.id, True)

    def install_selected(self):
        chosen = self.selected_to_install()
        if chosen and not self.blocked():
            self.install_many_requested.emit(chosen)

    def set_checked(self, test_id: str, checked: bool = True):
        item = self.items.get(test_id)
        if item is not None and item.flags() & Qt.ItemIsUserCheckable:
            item.setCheckState(0, Qt.Checked if checked else Qt.Unchecked)

    def set_all(self, checked: bool):
        for tid in self.items:
            self.set_checked(tid, checked)

    def select_all_installed(self):
        for e in self.section_entries():
            if e.can_run() and not e.waits_for_typed_score():     # those only run alone
                self.set_checked(e.id, True)

    def update_run_button(self):
        from app.ui.run_tests import game_of
        n = len(self.selected())
        k = len(self.selected_to_install())
        self.install_btn.setEnabled(k > 0 and not self.blocked())
        self.install_btn.setText(f"Install selected ({k})..." if k else "Install selected...")
        self.adding = self.busy and self.can_add()
        # one button (owner 2026-12-08): the ticked tests, or with none ticked every test of this section
        self.run_btn.setEnabled((n > 0 or bool(self.section_entries())) and not self.blocked())
        self.run_plan_btn.setEnabled(bool(self.entries) and not self.blocked())
        # owner 2026-12-16: with nothing ticked the name says how many it runs (Run all 5 games...)
        every = len([e for e in self.section_entries()
                     if not e.waits_for_typed_score() and (e.can_run() or self.can_install(e))])
        kind = ("game" if self.section == "games" else "test") + ("" if every == 1 else "s")
        lists = self.game_box.sets() if self.section == "games" and hasattr(self.game_box, "sets") else {}
        plays = {e.id: max(1, len(lists.get((game_of(e) or ("",))[0], ()))) for e in self.selected()}
        count = f"{n} game{'' if n == 1 else 's'} · {sum(plays.values())} settings" if sum(plays.values()) > n else str(n)
        self.run_btn.setText(f"Run selected ({count})..." if n else f"Run all {every} {kind}...")
        self.hint.setVisible(not n and self.section != "games")
        if self.section == "games":
            chosen = self.selected() or [e for e in self.section_entries() if e.can_run()]
            took = self.game_seconds()
            seconds = sum(took.get(e.id, 0) * plays.get(e.id, 1) for e in chosen)
            unknown = sum(e.id not in took for e in chosen)
            more = f" + {unknown} game{'' if unknown == 1 else 's'} not timed yet" if unknown else ""
            self.games_info.setText(f"<b>{len(chosen)} games</b>&nbsp;&nbsp;"
                                    + (f"<b>about {line_progress.about(seconds)}{more}</b>&nbsp;&nbsp;" if seconds else "")
                                    + '<span style="color:#9BA1A9">rest check before · one summary at the end'
                                    + ("" if n else " · nothing ticked: all of them run") + "</span>")
        self.run_btn.setToolTip("" if n else "Every test for this PC. Tests that are not installed are listed "
                                             "first: install them, then everything runs, or run only what is "
                                             "installed.")

    def queueable(self, e: TestEntry) -> bool:
        """Queue next takes any test not running, done or in line: an automatic one joins the run (its settings
        menu, e.g. the AI test's, opens now), a game gets its dialog and waits in line. A test whose score you
        type stays greyed (owner, 2026-10-24)."""
        return (e.can_run() and not e.waits_for_typed_score()
                and self.marks.get(e.id, "skipped") == "skipped")     # skipped: Queue next brings it back

    def run_selected(self):
        chosen = self.selected()
        if chosen:
            self.request_run(chosen)
        elif not self.blocked():
            self.run_all_requested.emit(self.section_entries())

    def request_install(self, entry: TestEntry):
        if self.busy and entry.id in getattr(self, "in_line", ()):
            self.dequeue_install_requested.emit(entry)
        elif not self.busy:
            self.install_requested.emit(entry)
        elif self.can_queue(entry):
            self.queue_requested.emit(entry)

    def places(self, ids: List[str]) -> Dict[str, int]:
        """{test: its place in line}: every test of one program has its program's place."""
        place = {}
        for n, test_id in enumerate(ids, 1):
            for other in {test_id: 1, **dict.fromkeys(self.siblings.get(test_id, []))}:
                place.setdefault(other, n)
        return place

    def show_queue(self, ids: List[str], installed: List[str] = ()):
        """The downloads waiting in line: their Install button says "Skip (in line n)" (with every other test of the
        same program); a click takes it out of the line. `installed`: done in this line, until the list is read again."""
        place = self.in_line = self.places(ids)
        for test_id, item in self.items.items():
            button = self.button_of(item)
            if not isinstance(button, QPushButton) or not (button.text() in ("Install", "Installing...")
                                                           or button.text().startswith(IN_LINE)):
                continue
            if test_id in installed:
                button.setText("Installed")
                button.setToolTip("")
                button.setEnabled(False)
            elif button.text() == "Installing...":      # show_marks writes this one
                continue
            elif test_id in place:            # a click takes it out of the line (owner, 2026-11-19)
                button.setText(f"{IN_LINE}{place[test_id]})")    # like a test in line: Skip (owner, 2026-11-19)
                button.setToolTip("Waiting in line: click to take it out before it downloads.")
                button.setEnabled(True)
            else:
                button.setText("Install")
                entry = self.entry(test_id)
                button.setEnabled(not self.busy or (entry is not None and self.can_queue(entry)))

    def request_run(self, entries: List[TestEntry]):
        if self.busy and self.can_add():        # tests are running: Run queues these into that run
            entries = [e for e in entries if self.queueable(e)]     # a double-click on the test running: nothing
            if entries:
                self.queue_run_requested.emit(entries)
        elif not self.blocked():    # one test (or plan) at a time, never while the scan goes on
            self.run_requested.emit(entries)

    def blocked(self) -> bool:
        """A run is going on, or the app is scanning the PC for tests (nothing starts then)."""
        return self.busy or self.scanning

    def set_scanning(self, scanning: bool):
        self.scanning = scanning
        self.scan_banner.setVisible(scanning)
        self.rescan_btn.setEnabled(not scanning and not self.busy)
        self._sync_run_buttons()

    # ---- progress ------------------------------------------------------------------
    def watch(self, get_state: Callable[[], RunState], stop: Callable[[], object],
              skip: Optional[Callable[[], object]] = None, skip_what: str = "test", line: bool = False):
        """Follow a run started from this screen until it ends (skip: the Skip button of a plan of several tests,
        or of downloads in line: skip_what "download" names it so; line: a run of tests, others may be in line)."""
        self.line_on = line
        self.get_state, self.stop_fn, self.skip_fn = get_state, stop, skip
        self.rest_stop = False              # a Stop of the run before is not this one's
        self.skip_what = skip_what
        self.skip_btn.setText(f"Skip this {skip_what}")
        self.skip_btn.setToolTip(SKIP_TIPS[skip_what])
        self.skip_btn.setVisible(skip is not None)
        self.skip_btn.setEnabled(True)
        self.report_fn = None
        self.report_btn.setVisible(False)
        self.started_at = time.monotonic()
        self.marks = {}
        self.scrolled_to = None
        self.show_marks({})
        self.stop_btn.setEnabled(True)
        self.stop_btn.setText("Stop")
        self.progress_box.setVisible(True)
        self.set_busy(True)
        self.refresh_progress()
        self.timer.start()

    def show_admin(self, platform: str, elevated: bool):
        """Windows only: the restart button, or a plain "Administrator" when the app already runs so."""
        self.admin_btn.setVisible(platform == "win32")
        self.admin_btn.setEnabled(not elevated)
        self.admin_btn.setText("Administrator" if elevated else "Restart as administrator")
        if elevated:
            self.admin_btn.setToolTip("The app runs as administrator: PassMark and game benchmarks start without "
                                      "a prompt (until the app closes).")

    def show_remote(self, on: bool):
        """The Remote button says whether remote mode is on (green) or off."""
        self.remote_btn.setText("Remote: ON..." if on else "Remote: OFF...")
        self.remote_btn.setStyleSheet("QPushButton { background: #2e7d32; color: white; font-weight: bold; }"
                                      if on else "")

    def offer_record(self, text: str, record: Callable[[], object],
                     after: Optional[Callable[[bool], object]] = None):
        """A manual test was started: the bar waits, the score is typed in when it ends (record() gives False when it
        was not: the bar keeps waiting). after(stopped): once the scores are typed or Stop is pressed. No
        Skip: such a test runs alone, nothing waits after it (owner 2026-12-25)."""
        self.record_fn, self.after_manual = record, after
        self.record_btn.setVisible(True)
        self.watch(lambda: RunState(True, 0, None, text), lambda: self._end_manual(stopped=True))

    def offer_report(self, open_report: Callable[[], object]):
        """The run's report is written: a button opens it again (the browser may have opened behind)."""
        self.report_fn = open_report
        self.report_btn.setVisible(True)

    def _end_manual(self, stopped: bool = False):
        after, self.after_manual = getattr(self, "after_manual", None), None
        self.record_fn = None
        self.record_btn.setVisible(False)
        self.get_state = RunState
        if after is not None:
            after(stopped)

    def _record(self):
        if self.record_fn is not None:
            if self.record_fn() is False:       # Cancel: the scores can still be entered (owner 2026-12-25)
                return
            self._end_manual()
            self.refresh_progress()

    def _stop(self):
        self.stop_btn.setEnabled(False)
        self.skip_btn.setEnabled(False)
        self.stop_btn.setText("Stopping...")
        # the rest check's next second ends it (tests_page.resting). Always said: with the sensors started first the
        # screen already follows the run, and Stop did nothing (owner 2026-12-22)
        self.rest_stop = True
        if getattr(self, "rest_locked", False):
            return
        self.stop_fn()

    def allow_skip(self, skip: Callable[[], object]):
        """A test was queued into a run of one test: it now has a test to skip to."""
        if self.busy and self.skip_fn is None:
            self.skip_fn = skip
            self.skip_btn.setVisible(True)
            self.skip_btn.setEnabled(self.stop_btn.isEnabled())

    def can_skip(self) -> bool:
        return self.busy and self.skip_fn is not None and self.skip_btn.isEnabled()

    def skip(self) -> bool:
        """Skip the test going on (the Skip button or the remote page). False: nothing to skip."""
        if not self.can_skip():
            return False
        self.skip_fn()
        return True

    def set_busy(self, busy: bool):
        self.busy = busy
        if not busy:
            self.rest_stop = False
        for widget in (self.all_btn, self.missing_btn, self.clear_btn, self.rescan_btn):
            widget.setEnabled(not busy)
        self.rescan_btn.setEnabled(not busy and not self.scanning)
        line = busy and self.can_queue()            # an install that takes more downloads in line
        for test_id, item in self.items.items():
            button = self.button_of(item)
            if isinstance(button, QPushButton) and not busy and (button.text().startswith(IN_LINE)
                                                                 or button.text() == "Installing..."):
                button.setText("Install")
            if isinstance(button, QPushButton) and button.text() == "Install":
                entry = self.entry(test_id)
                button.setEnabled(not busy or (line and entry is not None and self.can_queue(entry)))
        self.taking = busy and self.can_add()       # what the list was set up for (refresh_progress follows it)
        self.tree.setEnabled(not busy or line or self.taking)      # its Queue next buttons must be clickable
        self.cards_box.setEnabled(not busy or line or self.taking)
        self._sync_run_buttons()
        if not busy and self.mark_refused():        # the run showed that a test cannot run here, or can now
            self.fill()

    def _sync_run_buttons(self):
        self.update_run_button()
        for test_id, item in self.items.items():
            button = self.button_of(item)
            if not isinstance(button, QPushButton) or not button.property("run_text"):
                continue
            entry = self.entry(test_id)
            queue = self.adding and entry is not None and self.queueable(entry)
            skip = self.busy and entry is not None and self.marks.get(test_id) == "queued"   # owner, 2026-10-24
            button.setText("Skip" if skip else "Queue next" if queue else button.property("run_text"))
            if isinstance(item, GameCard):          # a card has no Run button, only Queue next / Skip in a run
                button.setVisible(skip or queue)
            button.setEnabled(skip or queue or not self.blocked())
            button.setToolTip("Takes this test out of the line before it starts (stored as skipped)." if skip else
                              "Adds this test to the run going on: it runs after its tests, with its numbers of "
                              "runs, in the same report." if queue else "")

    def show_marks(self, marks: Optional[Dict[str, str]], order: Optional[List[str]] = None):
        """A dot by each test of a plan (owner, 2026-10-22): green blinking while it runs, green when it has a score,
        red when it failed, grey when skipped; the others have none. Kept after the run until the next one."""
        if marks is None:
            return
        self.marks = dict(marks)
        if order is not None:
            self.order = list(order)        # kept after the run, like the dots
        places = self.places(getattr(self, "order", []))
        for test_id, mark in list(marks.items()):
            if mark in ("installing", "queued"):
                for other in self.siblings.get(test_id, []):
                    self.marks.setdefault(other, mark)
        still = self.marks.get(IDLE_POWER) == "running"
        self.timer.setInterval(STILL_MS if still else TICK_MS)
        lit = still or int(time.monotonic() * 2) % 2 == 0
        # only the first blinking test is followed: Blender CPU and GPU both blink while it downloads, and following
        # each in turn scrolled the list back on every tick (owner 2026-12-14, BC-250: the wheel could not scroll)
        first_blink = None
        for test_id, item in self.items.items():
            mark = self.marks.get(test_id)
            blinks = mark in ("running", "installing")
            button = self.button_of(item)
            if isinstance(button, QPushButton) and self.busy:      # its program is downloading: no second Install
                if mark == "installing" and button.text() == "Install":
                    button.setText("Installing...")
                    button.setEnabled(False)
                elif mark != "installing" and button.text() == "Installing...":
                    button.setText("Install")
                    entry = self.entry(test_id)
                    button.setEnabled(entry is not None and self.can_queue(entry))
            color = MARK_COLOR.get(mark) if not blinks or lit else None
            place = places.get(test_id) if mark else None
            # only what changed is drawn: every dot again on each tick took 10% of a core all through every test, and the
            # idle power test measured it (G2 Plus, 2026-12-25: 12.5 W, 10.1 W in the rest check before it)
            if getattr(item, "drawn", None) != (mark, color, place):
                item.drawn = (mark, color, place)
                self.tree.blockSignals(True)        # a dot is no tick: the Run button was worked out again for each
                item.setIcon(0, _dot(color, place) if color else _dot(None, place) if blinks else
                             getattr(item, "plain", QIcon()))
                if isinstance(item, GameCard):
                    item.set_state(mark)
                if mark:
                    item.setToolTip(0, (f"{place} in the run. " if place else "") + MARK_TEXT[mark])
                self.tree.blockSignals(False)
            if blinks and first_blink is None:
                first_blink = test_id
                if test_id != self.scrolled_to:
                    if isinstance(item, QTreeWidgetItem):
                        self.tree.scrollToItem(item)   # follow the run once per test; the owner can still scroll away
                    self.scrolled_to = test_id

    def refresh_power(self):
        from app.telemetry.sources import power_now, power_parts
        try:
            self.power_bar.setText(power_bar_html(power_parts(power_now())))
        except Exception:                   # never break the screen over it
            self.power_bar.setText("")

    def refresh_progress(self):
        state = self.get_state()
        line = self.waiting() if state.running or self.line_on else {}
        seen = self.line_view(state)
        self.show_line(seen)
        for label, text in ((self.line_label, "under"), (self.line_time, "time")):
            label.setText(seen[text] if seen else "")
            label.setVisible(bool(seen))
        self.elapsed_label.setVisible(not seen)
        self.show_marks({**line, **(state.marks or {})} if line else state.marks, state.order)
        if self.started_at is not None:
            self.elapsed_label.setText(elapsed_text(time.monotonic() - self.started_at))
        if state.running:
            percent = seen["percent"] if seen else progress_percent(state)
            if percent is None:
                self.progress_bar.setRange(0, 0)          # moving bar: no run count to show
            else:
                self.progress_bar.setRange(0, 100)
                self.progress_bar.setValue(percent)
            self.percent_label.setText("" if percent is None else f"{percent} %")
            self.progress_label.setText(seen["head"] if seen else progress_line(state))
            if self.can_add() != self.taking:
                self.set_busy(True)             # the plan has started (or ended): ticking and Queue next follow
            else:
                self._sync_run_buttons()        # a test reached by the run is not queued again; one in line: Skip
            return
        self.timer.stop()
        self.progress_bar.setRange(0, 100)
        # owner 2026-12-08: a run that ended by itself is 100 % (extra runs for uneven scores came after the count)
        ended = (state.total and state.done >= state.total) or (state.text and "stopped" not in state.text.lower())
        self.progress_bar.setValue(100 if ended else self.progress_bar.value())
        self.percent_label.setText(f"{self.progress_bar.value()} %")
        self.progress_label.setText(state.text or "Finished.")
        self.stop_btn.setEnabled(False)
        self.stop_btn.setText("Stop")
        self.skip_btn.setVisible(False)
        self.skip_fn = None
        self.set_busy(False)

    def _on_double_click(self, item: QTreeWidgetItem, column: int):
        e = self.entry(item.data(0, Qt.UserRole) or "")
        if e is None:
            return
        if e.can_run():
            self.request_run([e])
        elif e.compatible and e.state == MISSING and e.official_url:
            self.open_url(e.official_url)


CARD_COLUMNS = 3          # owner 2026-12-15: rows of three cards of one width (five games: two rows)


class GameCard(QFrame):
    """One game on the Games screen (the approved mock-up): its place and dot, a tick, its state, its name, the
    settings it gets and its last result here; a click shows its settings below. Answers like a list row (flags,
    checkState, setIcon...), so the run line, the dots and Queue next work on it unchanged."""

    def __init__(self, e: TestEntry, button: Optional[QPushButton], changed: Callable[[], None],
                 run: Callable[[list], None]):
        super().__init__()
        from app.ui import look
        look.mark(self, "card")
        # owner 2026-12-15: every card one width and one text size (the name bold, not bigger)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(230)
        self.setStyleSheet("QLabel, QComboBox, QCheckBox { font-size: 14px; }")
        self.entry_id, self.button, self._run, self._e = e.id, button, run, e
        box = QVBoxLayout(self)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(6)
        top = QHBoxLayout()
        self.dot = QLabel()
        self.dot.setFixedSize(38, 16)
        self.dot.setVisible(False)          # only in a run (place and dot); else the tick starts the row
        self.box = QCheckBox()               # owner 2026-12-15: the tick picks the game (no amber edge)
        self.box.toggled.connect(lambda *_: changed())
        self.state = look.mark(QLabel(""), "sub")        # where it is in a run (show_marks), as in the mock-up
        top.addWidget(self.dot)
        top.addWidget(self.box)
        top.addWidget(self.state, 1)
        if button is not None:              # owner 2026-12-15: Skip / Queue next by the tick, not under the card
            button.setProperty("look", "small")
            button.setVisible(False)
            top.addWidget(button)
        box.addLayout(top)
        name = QLabel(e.name)
        name.setStyleSheet("font-weight: bold;")
        name.setWordWrap(True)
        name.setToolTip(e.state_reason or "")
        box.addWidget(name)
        self.runs = QWidget()               # its runs of the line, one row per settings (show_runs)
        self.runs_rows = QVBoxLayout(self.runs)
        self.runs_rows.setContentsMargins(0, 0, 0, 0)
        self.runs_rows.setSpacing(2)
        self.runs.hide()
        box.addWidget(self.runs)
        self.shown_runs: list = []
        self.mark: Optional[str] = None
        self.preset = look.mark(QLabel(""), "chip")
        box.addWidget(self.preset, 0, Qt.AlignLeft)
        self.last = QLabel("")
        self.last.setTextFormat(Qt.RichText)
        self.last.setWordWrap(True)
        box.addWidget(self.last)
        self.settings_at = box.count()      # the game's own settings go here (set_settings)
        self.settings = None
        box.addStretch(1)

    def set_state(self, mark: Optional[str]) -> None:
        """"Running now · 2 of 7 done": where the game is in the run."""
        self.mark = mark
        over = sum(r["state"] in line_progress.OVER for r in self.shown_runs)
        count = f" · {over} of {len(self.shown_runs)} done" if len(self.shown_runs) > 1 else ""
        self.state.setText((("In line" if mark == "queued" else MARK_TEXT[mark] if not count or mark == "running" else
                             "The line is over") + count) if mark else "")

    def show_runs(self, rows: List[dict], skip: Callable[[str], object]) -> None:
        """One row per run in the line: done with its result, the one going on, the ones waiting with their Skip."""
        if rows == self.shown_runs:         # only what changed is drawn (the screen's own work is in the measurement)
            return
        self.shown_runs = [dict(r) for r in rows]
        while self.runs_rows.count():
            old = self.runs_rows.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        for r in rows:
            row = QWidget()
            now = r["state"] == "running"
            row.setObjectName("now" if now else "row")
            row.setStyleSheet(f"QWidget#now {{ background: {tokens()['l']}; border-radius: 4px; }}")
            cells = QHBoxLayout(row)
            cells.setContentsMargins(6, 3, 6, 3)
            what, gave = QLabel(r["settings"] or r["name"]), QLabel("In line" if r["state"] == "queued" else r["text"])
            what.setWordWrap(True)
            dot = QLabel("●")
            dot.setStyleSheet(f"color: {ROW_COLOR[r['state']]};")
            for label in (what, gave) if now else ():
                label.setStyleSheet("font-weight: bold;")
            cells.addWidget(dot)
            cells.addWidget(what, 1)
            if r["state"] == "queued" and len(rows) > 1:        # a game's only run: the card's own Skip
                drop = QPushButton("Skip")
                drop.setProperty("look", "link")
                drop.setToolTip("Takes only these settings out of the line before they start.")
                drop.clicked.connect(lambda checked=False, s=r["settings"]: skip(s))
                cells.addWidget(drop)
            else:
                cells.addWidget(gave)
            self.runs_rows.addWidget(row)
        self.runs.setVisible(bool(rows))
        self._settings_shown()
        self.set_state(self.mark)

    def _settings_shown(self) -> None:
        """Its settings lists wait while it is in the line: its rows say what runs."""
        live = any(r["state"] in ("running", "queued") for r in self.shown_runs)
        if self.settings is not None:
            self.settings.setVisible(not live)
        self.last.setVisible(not live)

    def set_last(self, last: Optional[tuple], other: bool = False, cannot: Optional[tuple] = None) -> None:
        """(value text, unit, date text) of this PC's last run of the game with the settings shown, or None
        (other: it ran here, with other settings). cannot: (why, date text), it does not run here with them."""
        if cannot:
            day = cannot[1].replace(" ", "\u00a0")      # "30 Dec" stays on one line
            self.last.setText(f'<b>Does not run: {cannot[0]}</b><span style="color:#9BA1A9"> · {day}</span>')
            return
        if not last:
            self.last.setText('<span style="color:#9BA1A9">' + ("Not run with these settings yet" if other else
                                                               "Not run on this PC yet") + '</span>')
            return
        value, unit, when = last
        self.last.setText(f'<b>{value} {unit}</b><span style="color:#9BA1A9"> · {when}</span>')

    def set_settings(self, widget) -> None:
        """The game's own settings inside its card (owner 2026-12-15); the card is not their owner: take_settings
        gives them back before the card goes."""
        self.take_settings()
        if widget is not None:
            self.layout().insertWidget(self.settings_at, widget)
        self.settings = widget
        self._settings_shown()

    def take_settings(self) -> None:
        if self.settings is not None:
            self.layout().removeWidget(self.settings)
            self.settings.hide()
            self.settings.setParent(None)
            self.settings = None

    # ---- the list-row answers the screen uses ----------------------------------------------------------------
    def flags(self):
        return Qt.ItemIsEnabled | (Qt.ItemIsUserCheckable if self.box.isEnabled() else Qt.NoItemFlags)

    def checkState(self, _col=0):
        return Qt.Checked if self.box.isChecked() else Qt.Unchecked

    def setCheckState(self, _col, state):
        self.box.setChecked(state == Qt.Checked)

    def setIcon(self, _col, icon: QIcon):
        self.dot.setPixmap(icon.pixmap(38, 16) if not icon.isNull() else QPixmap())
        self.dot.setVisible(not icon.isNull())

    def setToolTip(self, _col, text: str):
        self.dot.setToolTip(text)

    def data(self, _col, _role):
        return self.entry_id

    def set_preset(self, text: str):
        self.preset.setText(text)
        self.preset.setVisible(bool(text))

    def mouseDoubleClickEvent(self, event):
        if self._e.can_run():
            self._run([self._e])


MARK_COLOR = {"running": "#2e7d32", "installing": "#1e88e5", "ok": "#2e7d32", "failed": "#c62828", "skipped": "#9e9e9e",
              "queued": "#f9a825"}
# a run of the line on a game's card (picture approved 2026-12-26)
ROW_COLOR = {"ok": MARK_COLOR["ok"], "again": MARK_COLOR["failed"], "failed": MARK_COLOR["failed"], "running": MARK_COLOR["running"],
             "queued": MARK_COLOR["queued"], "skipped": MARK_COLOR["skipped"], "stopped": MARK_COLOR["skipped"]}
LEGEND = (("ok", "Done"), ("running", "Running now"), ("queued", "In line"),
          ("installing", "Downloading or installing now"), ("failed", "Failed"), ("skipped", "Skipped"))
MARK_TEXT = {"running": "Running now", "installing": "Downloading or installing now", "ok": "Done: it has a score", "failed": "Failed: no score (see the report)",
             "skipped": "Skipped", "queued": "In line: waits for the ones before it"}
class RestStopped(Exception):
    """Stop was pressed while the PC was measured at rest: nothing is started (owner 2026-12-15)."""


def resting(window, ids, panel=None) -> Callable[[int], None]:
    """While the PC is measured at rest before a run (30 s): the seconds left in the window's status line and the
    tests' dots blinking, as if the run had started (owner 2026-12-02: it looked as if nothing happened)."""
    def tick(left: int) -> None:
        text = f"Measuring the PC at rest before the run: {left} s left..."
        if panel is not None:
            panel.rest_left = left          # the Tests screen's progress line (run_tests._plan_state)
        label = getattr(window, "status_label", None)
        if label is not None:
            label.setText(text)
        live = getattr(window, "this_pc_page", None)
        if live is not None:
            live.stop_live()                # This PC's live readings must not load the PC it measures at rest
        page = getattr(window, "tests_page", None)
        if page is not None and getattr(page, "rest_stop", False):
            # checked each second: the wait ends within a second; the flag stays for rest_done (the reading's own
            # error handling may swallow this)
            raise RestStopped()
        if page is not None:
            if not page.busy:               # owner 2026-12-02: nothing else starts while it measures
                page.set_busy(True)
                page.rest_locked = True
            if getattr(page, "rest_locked", False):     # its progress box with the countdown, as for a run
                page.progress_label.setText(text)
                # owner 2026-12-15 (BC-250): the last run's full bar stayed during the check; it fills over the check
                from app.environment.conditions import IDLE_READS
                page.progress_bar.setRange(0, 100)
                percent = round((IDLE_READS - left) * 100 / IDLE_READS)
                page.progress_bar.setValue(percent)
                page.percent_label.setText(f"{percent} %")      # owner 2026-12-29: the last run's "100 %" stayed
                page.elapsed_label.setText("")                  # and its time
                if page.stop_btn.text() != "Stopping...":
                    page.stop_btn.setEnabled(True)      # owner 2026-12-15: Stop works during the rest check too
                page.skip_btn.setEnabled(False)
                page.progress_box.setVisible(True)
            # owner 2026-12-21: the tests in line keep their marks (they came and went each second with the watch's)
            page.show_marks({**getattr(page, "waiting", dict)(), **{i: "running" for i in ids}})
            if hasattr(page, "show_line"):
                page.show_line()
    return tick


def rest_done(window) -> bool:
    """Measured: the screen is unlocked again (the start question that follows holds the window itself). True when
    Stop was pressed in its last second (after the last tick): nothing must start then either."""
    asked = False
    label = getattr(window, "status_label", None)
    if label is not None and label.text().startswith("Measuring the PC at rest"):
        label.setText("")                   # owner 2026-12-13: it still read "1 s left" during the second run
    page = getattr(window, "tests_page", None)
    if page is not None:
        asked, page.rest_stop = bool(getattr(page, "rest_stop", False)), False
    if page is not None and getattr(page, "rest_locked", False):
        page.rest_locked = False
        page.stop_btn.setText("Stop")
        page.progress_box.setVisible(False)
        page.set_busy(False)
    return asked


def rested(window, started: bool) -> None:
    """The rest check's dots end: the run's own take over, or none when it was not started."""
    page = getattr(window, "tests_page", None)
    if page is not None and not started:
        page.show_marks({})


_DOTS: Dict[tuple, QIcon] = {}


def _dot(color: Optional[str], place: Optional[int] = None) -> QIcon:
    """A round dot (None: an empty one of the same size, so the name does not jump while it blinks), and the test's
    place in the run as a number beside it, in the text colour (owner 2026-12-08: inside the dot it was too small)."""
    if (color, place) not in _DOTS:
        from PySide6.QtGui import QColor, QFont, QPainter, QPixmap
        from PySide6.QtWidgets import QApplication
        dot, digits = 12, 22 if place else 0
        pix = QPixmap(digits + dot + (4 if place else 0), 16)
        pix.fill(Qt.transparent)
        painter = QPainter(pix)
        painter.setRenderHint(QPainter.Antialiasing)
        if place:
            font = QFont()
            font.setPixelSize(13)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QApplication.palette().windowText().color())
            painter.drawText(0, 0, digits, 16, Qt.AlignRight | Qt.AlignVCenter, str(place))
        if color:
            painter.setBrush(QColor(color))
            painter.setPen(Qt.NoPen)
            painter.drawEllipse(pix.width() - dot, 2, dot, dot)
        painter.end()
        icon = QIcon(pix)
        icon.addPixmap(pix, QIcon.Disabled)     # the rows are locked during a run; keep the colour, not grey
        _DOTS[(color, place)] = icon
    return _DOTS[(color, place)]


def _brush(color: str):
    from PySide6.QtGui import QBrush, QColor
    return QBrush(QColor(color))
