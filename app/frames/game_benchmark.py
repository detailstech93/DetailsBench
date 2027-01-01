"""Benchmark one Steam game end to end: start PresentMon, launch the game, capture, close it, store.

One UAC prompt per benchmark: PresentMon starts elevated ONCE, before the game, filtered to every exe
in the game's install folder (--process_name repeated; the game's exact exe is known only after it
starts) with --terminate_on_proc_exit. Then the game is launched through Steam (app/steam/launch.py
rules: the appid comes from a local manifest, a new process inside the install folder confirms it).

PresentMon keeps its CSV locked while it writes (checked on 2026-10-17: reading it gave "Permission
denied"), so nothing is read live. The app waits by the clock for the settle time plus every window
(plus 15 % and 20 s for loading), then closes the game (app/frames/game_close.py: only the processes
the launch started inside the install folder, politely first, by force after 30 s). PresentMon then ends
by itself and writes the whole CSV. The game's process is the started one with the most frames. Game
time is the sum of its frame times; the recording is cut into warmup and measured windows
(app/frames/segments.py), each stored as one run (score = average FPS). A window the recording does
not reach is "invalid" without a score. Telemetry samples are cut into the same windows, aligned on
the moment the game was asked to close (approximate, about one second).

A built-in benchmark reached through menu steps is measured whole instead (owner, 2026-10-23, after reading how
reviewers measure: the game's own result covers its whole scripted scene, and a part of it is a different scene):
the game is started once per run, each run measures the benchmark from its start for its length, the first run is
the warm-up (shaders and files loaded the first time) and is not counted. One PresentMon records every run.
"""

import logging
import os
import subprocess
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from app.automation.runner import NOT_RUN
from app.automation.workload import RunContext, Workload, WorkloadResult
from app.frames import game_closed
from app.frames.admin_helper import run_presentmon
from app.frames.presentmon import CSV_NAME, START_MARGIN_SECONDS, capture_game_args, workload_id_for
from app.frames.presentmon_csv import parse_presentmon_csv, summarize_processes
from app.frames.segments import (
    counted_seconds, first_frame_offset, game_seconds, load_end_before, loading_bounds, next_loading, pick_game_process, slice_samples, split_frames,
    window_bounds,
)
from app.frames.stats import compute_frame_stats, stats_to_metrics

logger = logging.getLogger(__name__)

UAC_WAIT_SECONDS = 120.0          # time to answer the UAC prompt
LAUNCH_TIMEOUT_SECONDS = 300.0    # Steam may show its own dialog or update check first; Rockstar Launcher took about 3 min (2026-11-04)
LOAD_FACTOR, LOAD_MARGIN_SECONDS = 1.15, 20.0   # wall time waited per second of needed game time, plus margin
MAX_EXE_NAMES = 200
LOG_NAME = "capture_log.txt"
FRONT_WAIT_SECONDS = 600.0         # longest wait for the game's window before keys and route count anyway
ROUTE_POLL_SECONDS = 0.05         # a route's held keys and mouse moves need finer timing than 1 s
REMOTE_TEXT = ("captured in a Remote Desktop session: the game drew to the remote screen (32 Hz on the owner's "
               "RDP on 2026-10-19, with a stall of about 8 s every 30 s), so its FPS is not this PC's")

REMOTE_STOP = ("Remote Desktop session: the game would draw to the remote screen, so its FPS would not be this PC's. "
               "The game was not started. Disconnect Remote Desktop, then run it at the PC itself")


MARK_SETTLE_SECONDS = 5           # after the benchmark's own start is seen, only its first seconds are skipped
MIN_WINDOW_SECONDS = 20
# after the measured time of a built-in benchmark: the game's own results screen is kept as a screenshot for the
# report (owner, 2026-10-23: the result the game showed, not its first frame); words that tell it is there
RESULT_WORDS = ("result", "average", "avg fps", "score")
RESULT_WAIT_SECONDS = 60.0
RESULT_LOOK_SECONDS = 2.0
RESULT_SETTLE_SECONDS = 3.0       # its words show before the results fade in (SOTTR, 2026-10-29): look again
RESULT_SHOT = "benchmark_result.png"
SCENE_SHOT = "scene.png"       # a game with no benchmark of its own: the screen late in the warm-up
CANCEL_WAIT_SECONDS = 120.0       # stopped while the game was starting: it is waited for this long, then closed
CLOSE_SECONDS = 60.0             # closing a game: politely, by force after 30 s (app/frames/game_close.py)
PASS_GAP_SECONDS = 10.0           # between two runs of a whole benchmark: Steam sees the game closed first
LEFTOVER_GRACE_SECONDS = 20.0     # a launcher the run started gets this long to close by itself after the game
MENUS_MISSED = "the app did not reach the game's benchmark"
# RDR2 at Ultra on Intel UHD (NucBox K10, 2026-11-13): "ERR_GFX_D3D_DEFERRED_MEM Out of memory" and the game closed;
# the next runs at the same settings would crash the same, so they are not run
OUT_OF_MEMORY = ("the game ran out of graphics memory at these settings and closed; try a lower preset or "
                 "resolution")
LATE_SECONDS = 1.0                # a recording that begins this long after the benchmark's start is not the whole of it
# a run measured over less than this share of its benchmark is not the whole of it: the owner's whole runs had
# 97.7-100% (BL3 107.4-110 of 110 s), the bad ones 68% (BL3, a long frame mid-benchmark taken for its end) and 93%
WHOLE_SHARE = 0.95
LONG_LOADING_SLACK_SECONDS = 2.0   # a stretch between loads this much longer than the windows had a loading screen
LOADING_END_MARGIN_SECONDS = 3.0  # as loading_bounds: the fade back to the menu before its load
LAST_SCENE_MATCH = 2.0       # % the app's last scene may differ from the game's own average (session 18: 0.0-0.1%)
# a span up to the load before the results may begin this much before the mark (SOTTR at 1080p on a NucBox K10,
# session 23, 2026-11-14: 'fps' was read 6-7 s into its benchmark)
END_EARLY_SECONDS = 15.0
# a load inside SOTTR's span is this long; a 222 ms hitch 64 s into its benchmark (Fedora 2026-11-20) was taken for
# one and only 58 s were measured. Its loads: 5-6 s into the benchmark, 0.7 s before the results
INSIDE_LOAD_MS = 400.0
# a frame this long after SOTTR's mark is a load; shorter is stutter (BC-250 2026-12-18: up to 1.2 s, loads 2.5-17 s)
STUTTER_MAX_MS = 2000.0
WHOLE_LOOKBACK_SECONDS = 40.0     # how far before its last 157 s the load into SOTTR's benchmark is looked for (21 s seen)


SOFTWARE_RENDERERS = ("llvmpipe", "lavapipe", "softpipe", "swiftshader")


def software_renderer(gpu: Optional[str]) -> bool:
    """A device that draws on the CPU (Fedora 2026-11-20: RDR2 drew on llvmpipe at 0.1 FPS, its adapterIndex
    pointing at Mesa's lavapipe in the Vulkan list, the night before at the Radeon)."""
    return bool(gpu) and any(name in gpu.lower() for name in SOFTWARE_RENDERERS)


def steps_bound_seconds(steps) -> int:
    """The longest the menu steps can take (every word waited for to its limit, every pause and hold): MangoHud
    must still be logging when the benchmark starts that late."""
    total = 0.0
    for s in steps or []:
        linux = s.get("linux") if isinstance(s.get("linux"), dict) else {}
        total += max(float(s.get("within", 0)), float(linux.get("within") or 0))     # Linux's may be longer + float(s.get("wait", 0)) + float(s.get("settle", 0))
        total += float(s.get("seconds", 1.0)) if "hold" in s else 0.0
        total += 0.5 * len([c for c in str(s.get("press", "")).split(",") if c.strip()])
    return int(total) + 60


def fit_to_benchmark(spec: "GameBenchmarkSpec", length: int) -> Optional[str]:
    """A built-in benchmark runs `length` s after its start mark, then shows its results screen: every window
    must end before that, or the results screen's FPS would be measured. Shortens the settle time and, when
    needed, each window. Returns what was changed (None when it already fit); a run with too many windows to
    fit even at MIN_WINDOW_SECONDS keeps them, and the last ones come out invalid (past the benchmark)."""
    notes = []
    if spec.settle_seconds > MARK_SETTLE_SECONDS:
        spec.settle_seconds = MARK_SETTLE_SECONDS
    room = length - spec.settle_seconds
    if spec.seconds * spec.count > room:
        seconds = max(MIN_WINDOW_SECONDS, int(room // spec.count))
        notes.append(f"each window {seconds} s instead of {spec.seconds} s, so the {spec.count} windows fit in "
                     f"the game's benchmark (about {length} s)")
        spec.seconds = seconds
        if seconds * spec.count > room:
            notes.append(f"only {int(room // seconds)} of {spec.count} windows fit; fewer runs would all count")
    return "; ".join(notes) or None


def is_remote_session() -> bool:
    """True inside a Remote Desktop session (GetSystemMetrics SM_REMOTESESSION). Linux: False."""
    if os.name != "nt":
        return False
    try:
        import ctypes
        return bool(ctypes.windll.user32.GetSystemMetrics(0x1000))
    except Exception:
        return False


def game_exe_names(folder: str, walk: Callable = os.walk, limit: int = MAX_EXE_NAMES) -> List[str]:
    """Distinct .exe file names anywhere in the game's folder (case-insensitive), sorted."""
    names = {}
    for _, _, files in walk(folder):
        for name in files:
            if name.lower().endswith(".exe"):
                names.setdefault(name.lower(), name)
        if len(names) >= limit:
            break
    return sorted(names.values(), key=str.lower)[:limit]


def input_age_seconds() -> Optional[float]:
    """Seconds since the last keyboard or mouse input in this Windows session (GetLastInputInfo), or None."""
    if sys.platform != "win32":
        return None
    import ctypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return None
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000.0


@dataclass
class GameBenchmarkSpec:
    game_name: str
    app_id: str
    install_path: str
    discovered_appids: List[str]
    presentmon_path: str
    seconds: int = 60
    warmup_runs: int = 1
    repetitions: int = 3
    settle_seconds: int = 30
    min_frames: int = 100
    launch_args: List[str] = field(default_factory=list)   # from the game's adapter (app/games)
    start_keys: List[Tuple[float, str]] = field(default_factory=list)   # (s after launch, chord): data/game_start_keys
    route: Optional[dict] = None        # keys held and mouse moves during the capture: app/frames/route.py
    steps: Optional[list] = None        # checked menu steps to a built-in benchmark: app/frames/menu_steps.py
    benchmark_seconds: Optional[int] = None     # the built-in benchmark's length after its start mark
    quit_steps: Optional[list] = None   # menu steps after its window is asked to close (answer "quit?")
    version: Optional[str] = None       # the game's build: Steam's buildid from its appmanifest (app/steam/library)
    relaunches: bool = False            # its first process ends and its launcher starts it again (Far Cry 6)
    still: bool = False                 # still scene: nothing sent, a run touched by keyboard or mouse is invalid

    @property
    def count(self) -> int:
        return self.warmup_runs + self.repetitions

    def windows(self) -> List[Tuple[float, float]]:
        return window_bounds(self.settle_seconds, self.seconds, self.count)

    def wait_seconds(self) -> float:
        """Wall time to wait after the launch: settle plus every window, with room for loading."""
        return (self.settle_seconds + self.seconds * self.count) * LOAD_FACTOR + LOAD_MARGIN_SECONDS

    def max_record_seconds(self) -> int:
        """PresentMon's --timed upper limit; normally it ends earlier, when the game is closed."""
        if self.whole_benchmark:       # one launch more: the second try of a run whose menus missed
            return int(UAC_WAIT_SECONDS + self.pass_seconds() * (self.count + 1) + 120)
        front = FRONT_WAIT_SECONDS if self.route or self.start_keys or self.steps else 0
        return int(UAC_WAIT_SECONDS + LAUNCH_TIMEOUT_SECONDS + front + self.steps_seconds() + self.wait_seconds() + 120)

    @property
    def whole_benchmark(self) -> bool:
        """A built-in benchmark reached by menu steps with a known length: measured whole, once per launch."""
        return bool(self.steps and self.benchmark_seconds)

    def pass_seconds(self) -> float:
        """Longest one launch of a whole benchmark can take, from the launch to the game closed."""
        return (LAUNCH_TIMEOUT_SECONDS + FRONT_WAIT_SECONDS + self.steps_seconds()
                + (self.benchmark_seconds or 0) * LOAD_FACTOR + RESULT_WAIT_SECONDS + CLOSE_SECONDS
                + LEFTOVER_GRACE_SECONDS + PASS_GAP_SECONDS)

    def steps_seconds(self) -> float:
        """Longest time the menu steps can take before the benchmark starts."""
        total = 0.0
        for s in self.steps or []:
            total += float(s.get("within", 0)) + float(s.get("wait", 0)) + float(s.get("seconds", 0)) + 5
        return total


@dataclass
class WindowOutcome:
    is_warmup: bool
    run_index: int
    result: WorkloadResult
    samples: list = field(default_factory=list)
    frames: list = field(default_factory=list)    # frame times (ms) of the window: its FPS over time in the report


def steam_shaders_busy() -> bool:
    """Steam is processing a game's Vulkan shaders (fossilize_replay) before the game starts."""
    try:
        import psutil
        return any((pr.info.get("name") or "").startswith("fossilize")
                   for pr in psutil.process_iter(["name"]))
    except Exception:
        return False


@dataclass
class GameCapture:
    status: str                                   # "recorded" (windows below), "cancelled", "failed"
    message: str = ""
    process: Optional[Tuple[str, Optional[int]]] = None
    windows: List[WindowOutcome] = field(default_factory=list)
    command: Optional[list] = None
    telemetry_unavailable: dict = field(default_factory=dict)
    display_mode: Optional[str] = None            # the screen's mode at the end of the benchmark ("1920x1080 at 60 Hz")
    on_cpu: bool = False                          # the game drew on a CPU renderer (llvmpipe): another card may be tried
    ended: Optional[str] = None                   # why this run has no benchmark: closed, crashed, menus (Linux run)


def presentmon_text(out, ended_after: Optional[float]) -> str:
    """Why there may be no CSV: how PresentMon ended (it runs elevated, so its own messages cannot be read)."""
    parts = []
    if ended_after is not None:
        parts.append(f"PresentMon ended by itself {ended_after:.0f} s after the game was launched, before the "
                     "app closed the game")
    if out is not None:
        how = {"exited": "exit code {}".format(getattr(out, "exit_code", None)),
               "stopped": "stopped by the app", "timed_out": "stopped at its time limit"}.get(out.status, out.status)
        parts.append(f"PresentMon: {how} after {getattr(out, 'duration_seconds', 0) or 0:.0f} s"
                     + (f" ({out.error})" if getattr(out, "error", None) else ""))
    return " (" + "; ".join(parts) + ")" if parts else ""


def _current_screen_mode() -> Optional[str]:
    from app.games import screen_modes
    return screen_modes.current_mode()


def _match_text(app: float, game: float, cut: float = 1.0) -> str:
    """"X FPS, the game Y (+Z%: they match)" for the app's number next to the game's own. A whole number is the
    game's cut one (SOTTR's screen: 32 where its file says 32.7), so up to `cut` FPS over it still matches (Far
    Cry 6: 2, see far_cry6.OWN_CUT)."""
    off = 100.0 * (app - game) / game
    whole = game == int(game) and 0 <= app - game < cut
    return (f"{app:.2f} FPS, the game {game:g} ({off:+.1f}%: " + ("they match" if abs(off) <= LAST_SCENE_MATCH or whole else
            "THEY DO NOT MATCH, check this run's frames") + ")")


def _own_result(app_id, since: float) -> Optional[dict]:
    """The game's own numbers for the run started at since (time.time()), from the report it writes; None when it
    writes none the app can read (app/games/settings_file.py)."""
    from app.games.settings_file import game_own_result
    return game_own_result(app_id, since)


# session 24 (2026-11-14): OCR read RDR2's 26.1516 as "26.1 S 1 6" and 26.5055 as "26.SOSS": S is 5, O is 0. The first
# digit too (TUF A15, 2026-12-30): a run in the 50s read "SS.S I O" gave no number, "S4.9254" would have given 4.9254
OCR_DIGITS = str.maketrans("sSoOiIl", "5500111", " ")
OCR_NUMBER = r"[\dSOIl][\dSOIl ]*\.[\dSOIl ]*[\dSOIl]"


def screen_numbers(lines) -> Optional[dict]:
    """{"avg": ...} from a results screen's text, e.g. "Average FPS: 89.2 1 82" (OCR splits digits: 89.2182), or
    a whole "Average FPS: 32" (Shadow of the Tomb Raider)."""
    found = re.search(rf"average fps\W*({OCR_NUMBER}|\d+)", " ".join(lines or []), re.I)
    value = float(found.group(1).translate(OCR_DIGITS)) if found else None
    return {"avg": value} if value and 1 <= value <= 2000 else None


def results_average(lines, shot, read_region=None) -> Optional[dict]:
    """The number after the word "Average", read again from the kept screenshot enlarged 2x
    (app/frames/screen_text.read_region); screen_numbers of the whole screen when that gives none.
    Owner's laptop 2026-11-16, 8 RDR2 shots: the whole screen gave no number in 4 and 93.41 for 93.4152 in one; the
    part after "Average", 12 letter heights wide at 2x, gave all 8 (wider or 3x lost digits)."""
    for line in lines or []:
        words = getattr(line, "words", ())
        if shot and words and words[0][0].lower() == "average":
            _, x, y, w, h = words[0]
            if read_region is None:
                from app.frames.screen_text import read_region
            text = re.sub(r"\bfps", " ", " ".join(read_region(shot, x + w, max(0, y - h), 12 * h, 3 * h)), flags=re.I)
            found = re.search(OCR_NUMBER, text, re.I)       # the word's own S is no digit
            value = float(found.group(0).translate(OCR_DIGITS)) if found else None
            if value and 1 <= value <= 2000:
                return {"avg": value}
            break
    return screen_numbers(lines)


def after_mark_seconds(steps) -> float:
    """How long the steps after the benchmark's start may take, when they go back to a results page ("shot"
    step); 0 otherwise. BL3 was stopped on its Visuals page by a fixed 120 s (2026-10-30)."""
    steps = [s for s in steps or [] if isinstance(s, dict)]
    marks = [k for k, s in enumerate(steps) if s.get("mark")]
    after = steps[marks[0] + 1:] if marks else []
    if not any(s.get("shot") for s in after):
        return 0.0
    return sum(float(s.get(k) or 0) for s in after for k in ("within", "wait", "settle")) + 10 * len(after)


OWN_LABELS = (("avg", "Average"), ("min", "Minimum"), ("max", "Maximum"))


class GameBenchmark:
    def __init__(self, spec: GameBenchmarkSpec, run_dir: Path, stop_event: Optional[threading.Event] = None,
                 on_progress: Callable[[str], None] = lambda m: None,
                 sampler_factory: Optional[Callable[[], object]] = None,
                 elevated_runner: Callable = run_presentmon, launcher: Optional[Callable] = None,
                 snapshot: Optional[Callable] = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep, poll_seconds: float = 1.0,
                 folder_procs: Optional[Callable[[], dict]] = None, closer: Optional[Callable[[dict], str]] = None,
                 exe_lister: Callable[[str], List[str]] = game_exe_names, desktop=None,
                 step_player: Optional[Callable] = None, remote_session: Optional[Callable[[], bool]] = None,
                 linux: Optional[bool] = None, mangohud_hooks=None, screen_mode: Optional[Callable] = None,
                 screen_reader: Optional[Callable] = None, own_result: Optional[Callable] = None):
        self.spec = spec
        self.run_dir = Path(run_dir)
        self.stop_event = stop_event or threading.Event()
        self.on_progress = on_progress
        self.sampler_factory = sampler_factory
        self.elevated_runner = elevated_runner
        if launcher is None:
            from app.steam.launch import launch_and_confirm
            launcher = launch_and_confirm
        self.launcher = launcher
        if snapshot is None:
            from app.benchmark_manager import _get_process_snapshot
            snapshot = _get_process_snapshot
        self.snapshot = snapshot
        self.clock = clock
        self.sleep = sleep
        self.poll_seconds = poll_seconds
        self.csv_path = self.run_dir / CSV_NAME
        self.exe_lister = exe_lister
        from app.frames import game_close
        self.folder_procs = folder_procs or (lambda: game_close.processes_in_folder(spec.install_path))
        self.shaders_busy = steam_shaders_busy
        self.closer = closer or game_close.close_game
        self.close_named = None                 # tests: ends programs by name after a crash
        self.alive = game_close.is_alive        # tests pass a fake
        self._game_exe: Optional[str] = None    # the program that owned the game's window, once its menus were read
        self._gone_since: Optional[float] = None
        self._before: Optional[dict] = None
        self._started: dict = {}
        self._desktop = desktop                 # app/simulation/desktop.py; made on the first key
        self.input_age = input_age_seconds      # still scene: seconds since the last keyboard or mouse input
        self.inputs: List[float] = []           # still scene: input times, s after the launch
        self.touched_at: List[float] = []       # the same in game seconds (from the first frame)
        self.key_notes: List[str] = []
        self.step_player = step_player          # makes the menu step player (tests pass a fake)
        self.remote_session = remote_session or is_remote_session
        self.linux = sys.platform.startswith("linux") if linux is None else linux
        self.mangohud_hooks = mangohud_hooks     # app/frames/mangohud_run.py Hooks (tests pass a fake)
        self.screen_mode = screen_mode or _current_screen_mode
        self.screen_reader = screen_reader      # app/frames/screen_text.read_screen (tests pass a fake)
        self.display_mode: Optional[str] = None
        self.result_shot: Optional[str] = None
        self.scene_shot: Optional[str] = None      # "" once tried and failed
        self.shots_dir = self.run_dir               # a whole benchmark: one folder of screenshots per run
        self.own_result = own_result                # the game's own numbers (tests pass a fake)
        self.results_missing: Optional[str] = None  # what the screen showed when the results never came
        self.settings_guard = None      # app/games/settings_file.ForcedSettings: checked before and after each run
        self.settings_changed = 0       # runs in a row the game's settings were changed during

    def _keep_result_screen(self) -> None:
        """The game's own results screen, kept for the report: looked for up to RESULT_WAIT_SECONDS by its words;
        when they never show, the last screenshot is kept anyway (said in the notes)."""
        reader = self.screen_reader
        if reader is None:
            from app.frames.screen_text import read_screen as reader
        from app.frames.screen_text import find_word
        path = self.shots_dir / RESULT_SHOT
        deadline = self.clock() + RESULT_WAIT_SECONDS
        self.on_progress(f"{self.spec.game_name}: waiting for its results screen (up to {RESULT_WAIT_SECONDS:.0f} s) "
                         "to keep it for the report...")
        seen = None
        self.results_missing = None
        looked = []                     # what the game's own screen showed, each time it could be read
        while not self.stop_event.is_set():
            try:
                front = self._game_in_front()      # brought back first: a shot of this app is not its results
            except Exception:
                front = True
            try:
                lines, error = reader(self._desk(), path)
            except Exception as e:
                lines, error = [], str(e)
            if error and not path.is_file():       # no screenshot at all: nothing to wait for
                self.key_notes.append(f"results screen not kept ({error})")
                return
            seen = None if error or not front else find_word(lines, list(RESULT_WORDS))
            if front and not error:
                looked.append(", ".join(lines)[:200])
            if seen:
                self.sleep(RESULT_SETTLE_SECONDS)
                try:
                    lines = reader(self._desk(), path)[0] or lines      # the shot kept is this later one
                except Exception:
                    pass
                self.result_lines = lines
                break
            if self.clock() >= deadline:
                break
            self.sleep(RESULT_LOOK_SECONDS)
        if path.is_file():
            self.result_shot = str(path)
            self.key_notes.append(f"results screen kept ({seen!r} seen)" if seen else
                                  "results screen not recognized; the last screenshot was kept")
        # the game was read and never showed its results: its benchmark did not end as one (SOTTR, 2026-11-11: a
        # "Content is currently installing" box ended it after 55 s and its menu ran at 550 FPS for the rest)
        if not seen and looked and not self.stop_event.is_set():
            self.results_missing = looked[-1] or "(no words)"

    def _desk(self):
        if self._desktop is None:
            from app.simulation.desktop import default_desktop
            self._desktop = default_desktop()
        return self._desktop

    def _steps(self):
        if self.step_player is not None:
            return self.step_player(self.spec.steps)
        from app.frames.menu_steps import StepPlayer
        return StepPlayer(self.spec.steps, self._desk(), self._game_in_front, self.shots_dir)

    def _stop_mangohud_log(self, folder, since: float, wait: float = 15.0) -> str:
        """Menu steps (Linux): MangoHud still logs when the measured time is over; its toggle key ends the log so it
        is written before the game is closed (app/frames/mangohud_run.py STOP_LOG_KEYSYMS). "" when written."""
        from app.frames import mangohud_run as mh
        from app.simulation.desktop import parse_chord
        try:
            if not self._game_in_front():
                return "; MangoHud's log key not sent: the game was not in front"
            codes, desk = parse_chord(mh.STOP_LOG_CHORD), self._desk()
            desk.key_down(codes)
            try:
                self.sleep(0.3)             # MangoHud reads its keys while the game draws, not on the key event
            finally:
                desk.key_up(codes)
        except Exception as e:
            return f"; MangoHud's log key not sent: {e}"
        deadline = self.clock() + wait
        while not mh.logging_done(folder, since):
            if self.clock() >= deadline:
                return f"; MangoHud wrote no log within {wait:g} s of its key ({mh.STOP_LOG_KEYSYMS})"
            self.sleep(0.5)
        return ""

    def _after_whole_benchmark(self, steps, since: float) -> Optional[dict]:
        """After a whole benchmark (Linux, as _one_pass on Windows): the screen mode, its results page kept and the
        game's own numbers; the game is still open."""
        spec = self.spec
        try:
            self.display_mode = self.screen_mode()
        except Exception:
            pass
        from data.game_start_keys import screen_average, shows_results_for
        if getattr(steps, "result_shot", None):
            self.result_shot = steps.result_shot
        elif shows_results_for(spec.app_id):
            self._keep_result_screen()
        try:
            own = (self.own_result or _own_result)(spec.app_id, since)
            if not own and screen_average(spec.app_id):
                own = results_average(self.result_lines, self.result_shot)
            return own
        except Exception:
            logger.exception("Could not read the game's own result")
            return None

    def _game_in_front(self) -> bool:
        desk = self._desk()
        if desk.foreground_pid() in self._started:
            return True
        # the game opens behind this app (owner, 2026-10-29): ask Windows to bring its window up
        if self._started and hasattr(desk, "windows") and hasattr(desk, "focus"):
            for window in desk.windows(set(self._started))[:1]:
                desk.focus(window.hwnd)
                return desk.foreground_pid() in self._started
        return False

    def _press_due(self, pending: List[Tuple[float, str]], elapsed: float):
        """Press the start keys whose time has come, only into the game: a key is skipped (and noted) when the
        foreground window is not one of the processes the launch started."""
        from app.simulation.desktop import parse_chord
        while pending and pending[0][0] <= elapsed:
            at, chord = pending.pop(0)
            self._desk()
            codes = parse_chord(chord)
            if codes is None:
                self.key_notes.append(f"{chord!r} at {at:g} s: unknown key, not sent")
            elif self._desktop.foreground_pid() in self._started:
                self._desktop.press(codes)
                self.key_notes.append(f"pressed {chord} at {elapsed:.0f} s")
            else:
                self.key_notes.append(f"{chord} at {at:g} s not sent: the game was not in front")

    def _note_input(self, t0: float) -> None:
        """Still scene: remember when the keyboard or mouse was last used (s after the launch)."""
        try:
            age = self.input_age()
        except Exception:
            age = None
        if age is None:
            return
        t = (self.clock() - t0) - age
        if t >= 0 and (not self.inputs or t > self.inputs[-1] + 0.5):     # inputs before the launch don't count
            self.inputs.append(t)

    def _note_started(self):
        """Remember processes in the game's folder that were not running before the launch."""
        if self._before is None:
            return
        for pid, info in self.folder_procs().items():
            if pid not in self._before:
                self._started[pid] = info

    def _gone(self) -> bool:
        """The game's own process has ended (app/frames/game_closed.py)."""
        if not game_closed.game_ended(self._started, self.alive, self._game_exe):
            return False                        # the usual case: no scan of the PC's processes while frames are measured
        now = self.folder_procs()
        return game_closed.game_ended(self._started, lambda i: i in now.values(), self._game_exe)

    def _game_ended(self, steps) -> bool:
        """The game closed or crashed before its benchmark ended. Watched from its first menu word on: until then its
        launcher may still start it again (Far Cry 6's first process ends after about 5 s, 2026-10-23), and a game that
        ends that early is said when its menu steps give up. In 312 runs of four games on the owner's laptop
        (2026-11-12 to 2026-12-27) one process drew each run from its first frame to its close."""
        if steps.mark_time is None and not any(n.startswith("saw ") for n in getattr(steps, "notes", ())):
            return False
        if self._game_exe is None:
            try:
                info = self._started.get(self._desk().foreground_pid())
            except Exception:
                info = None
            if info is not None and not game_closed.is_helper(info):
                self._game_exe = game_closed.exe_name(info)
        if getattr(steps, "result_shot", None) or not self._gone():
            self._gone_since = None
            return False
        if self._gone_since is None:
            self._gone_since = self.clock()
        return self.clock() - self._gone_since >= game_closed.GRACE_SECONDS

    def _ended_text(self) -> str:
        """Why the game is gone, with what the screen shows kept: RDR2's own window says it ran out of memory."""
        try:
            reader = self.screen_reader
            if reader is None:
                from app.frames.screen_text import read_screen as reader
            lines, _ = reader(self._desk(), self.shots_dir / "after_the_game_closed.png")
            if "out of memory" in ", ".join(lines).lower():
                self.results_missing = ", ".join(lines)[:200]
                return OUT_OF_MEMORY
        except Exception:                       # only says more: the run is over either way
            logger.exception("Could not read the screen after the game closed")
        return game_closed.closed_text(self._started, self.alive)

    def _own_process(self) -> Optional[tuple]:
        """(the game's program, None) of a game that ended before a frame of its benchmark: its result is stored under
        the same name as one that ran."""
        exe = self._game_exe or next((game_closed.exe_name(i) for i in self._started.values()
                                      if not game_closed.is_helper(i)), None)
        return (exe, None) if exe else None

    def _close_game(self) -> str:
        if self._before is None:
            return ""
        self._note_started()
        if not self._started:
            return "; no game process to close"
        self.on_progress(f"Closing {self.spec.game_name}...")
        from app.frames import game_close
        try:
            if self.spec.quit_steps and self.closer is game_close.close_game:
                return "; " + self.closer(self._started, polite=self._close_and_answer)
            return "; " + self.closer(self._started)
        except Exception as e:
            logger.exception("Could not close the game")
            return f"; the game could not be closed ({e}); close it yourself"

    def _close_after_cancel(self) -> str:
        """Stopped while Steam was starting the game: Steam starts it anyway, and it ran on (Fedora 2026-11-20: an
        RDR2 whose card file was put back too early ran on the CPU through FC6's run). Wait for it, then close it."""
        if self._before is None:
            return ""
        self.on_progress(f"Stopped: waiting up to {CANCEL_WAIT_SECONDS:g} s for {self.spec.game_name} to appear, "
                         "to close it...")
        end = self.clock() + CANCEL_WAIT_SECONDS
        self._note_started()
        while not self._started and self.clock() < end:
            self.sleep(self.poll_seconds)
            self._note_started()
        return self._close_game()

    def _close_and_answer(self, pids) -> int:
        """Ask the game's windows to close, then answer its "quit?" question by its quit steps."""
        from app.frames import game_close
        count = game_close.post_close(pids)
        from app.frames.menu_steps import StepPlayer
        player = StepPlayer(self.spec.quit_steps, self._desk(), lambda: True, self.shots_dir)
        player.run()
        self.key_notes.append("quit: " + player.summary())
        return count

    def _read_csv(self) -> Optional[str]:
        try:
            return self.csv_path.read_text(encoding="utf-8", errors="replace")
        except OSError:           # not written, or still locked by PresentMon
            return None

    def run(self) -> GameCapture:
        capture = ((self._run_mangohud_passes() if self.spec.whole_benchmark else self._run_mangohud()) if self.linux else
                   self._run_passes() if self.spec.whole_benchmark else self._run())
        if self.linux and capture.windows:
            from app.games.proton import proton_note
            proton = proton_note(self.spec.app_id, "linux")
            for w in capture.windows if proton else []:
                w.result.note = "; ".join(x for x in [w.result.note, proton] if x)
        try:        # the message stays in the run folder even when the app is closed before it is read
            (self.run_dir / LOG_NAME).write_text(
                f"status: {capture.status}\nmessage: {capture.message}\n"
                f"command: {subprocess.list2cmdline(capture.command or [])}\n", encoding="utf-8")
        except OSError:
            pass
        return capture

    def _run(self) -> GameCapture:
        spec = self.spec
        self.run_dir.mkdir(parents=True, exist_ok=True)
        exes = self.exe_lister(spec.install_path)
        if not exes:
            return GameCapture("failed", f"no .exe file found in {spec.install_path}; the game was not started")
        args = capture_game_args(str(self.csv_path), exes, spec.max_record_seconds(), until_exit=not spec.relaunches)
        command = [spec.presentmon_path] + args
        halt = threading.Event()        # ends our elevated PresentMon by force (only if it does not end itself)
        running = threading.Event()     # set once the UAC prompt was accepted
        outcome = {}

        def record():
            outcome["out"] = self.elevated_runner(spec.presentmon_path, args, str(self.run_dir),
                                                  spec.max_record_seconds() + START_MARGIN_SECONDS, halt,
                                                  on_started=running.set)
        thread = threading.Thread(target=record, name="presentmon", daemon=True)
        self.on_progress("Starting PresentMon (accept the UAC prompt)...")
        thread.start()

        def end_presentmon() -> str:
            """Close the game; PresentMon then ends by itself (--terminate_on_proc_exit) and writes its CSV."""
            closed = self._close_game()
            if not self._started or spec.relaunches:
                halt.set()              # nothing would end PresentMon: no game process, or not told to end with it
            thread.join(30)
            if thread.is_alive():
                halt.set()
                thread.join(15)
                closed += "; PresentMon did not end by itself and was stopped (its last data may be missing)"
            return closed

        def finish(status, message, **kw) -> GameCapture:
            return GameCapture(status, message + end_presentmon(), command=command, **kw)

        deadline = self.clock() + UAC_WAIT_SECONDS
        while not running.is_set():
            if not thread.is_alive():
                out = outcome.get("out")
                if out is not None and out.status == "uac_declined":
                    return finish("cancelled", "UAC prompt declined; the game was not started")
                return finish("failed", "PresentMon did not start: "
                              + (getattr(out, "error", None) or f"exit code {getattr(out, 'exit_code', None)}"))
            if self.stop_event.is_set():
                return finish("cancelled", "stopped by user before the game was started")
            if self.clock() >= deadline:
                return finish("failed", f"the UAC prompt was not answered within {UAC_WAIT_SECONDS:g} s; "
                              "the game was not started")
            self.sleep(0.5)

        self.on_progress(f"PresentMon recording; launching {spec.game_name} through Steam...")
        self._before = self.folder_procs()
        extra = {"args": list(spec.launch_args)} if spec.launch_args else {}
        launched = self.launcher(spec.app_id, spec.install_path, spec.discovered_appids, snapshot=self.snapshot,
                                 timeout=LAUNCH_TIMEOUT_SECONDS, poll=1.0, sleep=self.sleep,
                                 clock=lambda: float("inf") if self.stop_event.is_set() else self.clock(), **extra)
        if self.stop_event.is_set():
            return finish("cancelled", "stopped by user while the game was starting" + self._close_after_cancel())
        if launched.get("status") != "launched":
            return finish("failed", f"the game did not start: {launched.get('message')}")

        sampler = None
        if self.sampler_factory is not None:
            try:
                sampler = self.sampler_factory().start()
            except Exception as e:
                self.on_progress(f"telemetry not started: {e}")
        t0 = self.clock()
        wait = spec.wait_seconds()
        stopped = False
        presentmon_ended = None          # s after the launch when PresentMon ended by itself (before the close)
        pending = sorted(spec.start_keys)
        player = None
        if spec.route:
            from app.frames.route import RoutePlayer
            player = RoutePlayer(spec.route, self._desk, self._game_in_front, wait, shots_dir=self.run_dir)
        shown = None
        # keys and a route are timed from the moment the game's window first comes to the front, not from the
        # launch: a game loading from a slow drive showed its window 3.7 min after the launch (The Witcher 3
        # from a network share, 2026-10-18). The measured windows already start at the first frame.
        t_front = t0 if not pending and player is None and not spec.steps else None
        steps = None                    # menu step player, started when the game is in front
        t_mark = None                   # clock() when the steps saw the benchmark start: measuring starts there
        try:
            while True:
                if self.stop_event.is_set():
                    stopped = True
                    break
                if not thread.is_alive():
                    presentmon_ended = self.clock() - t0
                    break                   # PresentMon ended: the game was closed, or its time limit
                self._note_started()
                if t_front is None:
                    now = self.clock()
                    try:
                        front = self._game_in_front()
                    except Exception:
                        front = True        # cannot tell: count from now
                    if front or now - t0 >= FRONT_WAIT_SECONDS:
                        t_front = now
                        if now - t0 >= 5 or not front:
                                self.key_notes.append(f"the game came to the front {now - t0:.0f} s after the launch"
                                                  if front else f"the game was not in front after {now - t0:.0f} s; "
                                                  "keys and route counted from then")
                    else:
                        if int(now - t0) != shown:
                            shown = int(now - t0)
                            self.on_progress(f"{spec.game_name}: waiting for its window ({shown} s; it may be "
                                             "loading). Keys and route start when it is in front.")
                        self.sleep(self.poll_seconds)
                        continue
                if spec.steps and steps is None:
                    steps = self._steps().start()
                if steps is not None and t_mark is None:
                    if steps.mark_time is not None:
                        t_mark = steps.mark_time
                    elif steps.done.is_set():
                        break           # the menus did not lead to the benchmark: failed below
                    else:
                        now = int(self.clock() - t_front)
                        if now != shown:
                            shown = now
                            self.on_progress(f"{spec.game_name}: going through its menus to the benchmark "
                                             f"({now} s); keep the game in front. {getattr(steps, 'waiting', '')}".strip())
                        self.sleep(self.poll_seconds)
                        continue
                elapsed = self.clock() - (t_mark if t_mark is not None else t_front)
                if steps is not None and t_mark is not None and steps.done.is_set() and getattr(steps, "result_shot", None):
                    self.result_shot = steps.result_shot     # its results page was kept after the benchmark: close now
                    break
                if elapsed >= wait:
                    break
                if pending:
                    try:
                        self._press_due(pending, elapsed)
                    except Exception as e:          # keys only help; the capture goes on without them
                        self.key_notes.append(f"keys stopped: {e}")
                        pending.clear()
                if player is not None:
                    player.tick(elapsed)
                if spec.still:
                    self._note_input(t0)
                # late in the warm-up: a save may still be loading just after the skipped seconds (God of War, owner
                # 2026-12-22: a loading screen), and a counted run is not disturbed
                if (self.scene_shot is None and self._is_scene()
                        and elapsed >= spec.settle_seconds + max(1, spec.warmup_runs * spec.seconds - 5)):
                    self._keep_scene_shot()
                if int(elapsed) != shown:
                    shown = int(elapsed)
                    try:
                        if not spec.still:          # a still scene sends nothing, not even the focus key
                            self._game_in_front()   # brings it back when it lost the front (its benchmark loading)
                    except Exception:
                        pass
                    self.on_progress(f"{spec.game_name}: {elapsed:.0f} of {wait:.0f} s. The first "
                                     f"{spec.settle_seconds} s are not measured; keep the game in front. It is "
                                     "closed at the end.")
                self.sleep(min(self.poll_seconds, ROUTE_POLL_SECONDS) if player is not None else self.poll_seconds)
        finally:
            if steps is not None:
                steps.stop.set()
                steps.join(5)
            if player is not None:
                try:
                    player.release_all()
                except Exception as e:
                    player.problem = player.problem or f"keys could not be released: {e}"
        if thread.is_alive() and not stopped:       # the game is still open: in its benchmark or its results
            try:
                self.display_mode = self.screen_mode()
            except Exception:
                self.display_mode = None
            from data.game_start_keys import shows_results_for
            if steps is not None and t_mark is not None and shows_results_for(spec.app_id):
                self._keep_result_screen()

        t_close = self.clock() - t0
        closed = end_presentmon()
        if self.key_notes:
            closed += "; start keys: " + ", ".join(self.key_notes)
        if player is not None:
            closed += "; " + player.summary()
        if steps is not None:
            closed += "; " + steps.summary()
            if t_mark is None and not stopped:
                if sampler is not None:
                    sampler.stop()
                return GameCapture("failed", "the app did not reach the game's benchmark" + closed, command=command)
        tel = sampler.stop() if sampler is not None else None
        text = self._read_csv()
        started_names = {os.path.basename(i.exe) for i in self._started.values()}
        prefix = "stopped by user; " if stopped else ""
        if text is None:
            return GameCapture("cancelled" if stopped else "failed",
                               prefix + "PresentMon wrote no capture file" + presentmon_text(outcome.get("out"),
                                                                                             presentmon_ended)
                               + closed, command=command)
        pick = pick_game_process(summarize_processes(text), started_names or set(exes))
        if pick is None:
            return GameCapture("cancelled" if stopped else "failed",
                               prefix + "PresentMon recorded no frames from the game (started: "
                               + (", ".join(sorted(started_names)) or "none")
                               + "; a Remote Desktop session records none)" + closed, command=command)
        parsed = parse_presentmon_csv(text, process_id=pick[1])
        windows = spec.windows()
        frametimes = parsed.frametimes_ms if not parsed.error else []
        recorded = game_seconds(frametimes)
        frame_windows = split_frames(frametimes, windows)
        # the game stops presenting when it is asked to close, so its first frame was `recorded` s earlier
        offset = first_frame_offset(t_close, recorded)
        self.touched_at = [t - offset for t in self.inputs]
        if t_mark is not None:          # windows count from the benchmark's start, not the game's first frame
            windows = self._marked_windows(frametimes, windows, max(0.0, (t_mark - t0) - offset))
            frame_windows = split_frames(frametimes, windows)
        sample_windows = slice_samples(tel.samples if tel else [], offset, windows)
        out = self._outcomes(frame_windows, windows, recorded, sample_windows, stopped, steps, command)
        return GameCapture("recorded", f"{recorded:.0f} s of {pick[0]} recorded" + closed, process=pick,
                           windows=out, command=command,
                           telemetry_unavailable=dict(tel.unavailable) if tel else {}, display_mode=self.display_mode)

    def _is_scene(self) -> bool:
        """A game measured in a scene of its own (no built-in benchmark the app walks to or starts with keys)."""
        return not self.spec.steps and not self.spec.start_keys

    def _keep_scene_shot(self) -> None:
        """One screenshot of the scene for the report's scene card (sends nothing to the game)."""
        path = self.run_dir / SCENE_SHOT
        try:
            self._desk().screenshot(path)
            self.scene_shot = str(path) if path.is_file() else ""
        except Exception:                   # only for the report: the run goes on without it
            self.scene_shot = ""

    def _scene_note(self) -> str:
        spec = self.spec
        each = f"{spec.seconds} s per run after the first {spec.settle_seconds} s"
        if spec.still:
            text = f"a still scene, keyboard and mouse not touched, {each}"
        elif spec.route:
            text = f"the app's route ({spec.route.get('note') or 'held keys and mouse moves'}), {each}"
        else:
            text = f"a scene of your own (the app did not watch whether the game was played or still), {each}"
        note = "Scene: " + text.replace("; ", ", ")
        return note + (f"; Scene shot: {self.scene_shot}" if self.scene_shot else "")

    def _marked_windows(self, frametimes, windows, mark_shift):
        """The windows moved to the benchmark's start; for a game marked at its Start click (BL3), its loading frames."""
        end = None
        from data.game_start_keys import starts_after_loading
        if starts_after_loading(self.spec.app_id):
            start, end = loading_bounds(frametimes, mark_shift,
                                        min_seconds=WHOLE_SHARE * min((b - a for a, b in windows), default=0.0))
            stop = end
            if start is not None:
                mark_shift = start
            else:           # marked after its load (at its keys): only the load at its end
                stop = next_loading(frametimes, mark_shift + 1.0)
                stop = None if stop is None else stop - LOADING_END_MARGIN_SECONDS
            last = max((b for a, b in windows), default=0.0)
            # Fedora 2026-11-20, BL3 on Proton: ~16 s of animated loading screen (~32 FPS, no long frame) after
            # the load, so the stretch was 136 s for 109 and read 4.4 % high; Windows' is ~112 s. A stretch
            # longer than the windows is measured back from its end
            if stop is not None and stop - mark_shift > last + LONG_LOADING_SLACK_SECONDS:
                mark_shift = stop - last
        from data.game_start_keys import ends_at_loading
        if ends_at_loading(self.spec.app_id):
            span = max((b - a for a, b in windows), default=0.0)
            # the load before the results, not the one into the benchmark: session 25 (2026-11-14) read 'fps'
            # before that one (59 s; loads at 63 and 241 s) and measured 3 s
            stop = next_loading(frametimes, mark_shift + span - END_EARLY_SECONDS)
            # SOTTR, 2026-11-12: its 33,686 frames are the 157 s before that load; 150 s from the mark missed
            # its slow last 15 s (+2 %). Only when the span starts near the mark and holds no load (not a benchmark
            # cut short)
            inside = None if stop is None else next_loading(frametimes, stop - span + 1.0, INSIDE_LOAD_MS)
            # BC-250 2026-12-18 (ray tracing, too little memory): 0.2-1.2 s stutter inside its benchmark, after the
            # mark, was taken for a load and every run measured 37 s. After the mark only a STUTTER_MAX_MS frame
            # is a load; the stutter is measured, and the load into it is looked for before the mark
            late = None if inside is None else next_loading(frametimes, mark_shift, STUTTER_MAX_MS)
            stutter = inside is not None and mark_shift <= inside < stop and (late is None or late >= stop)
            if stop is not None and (inside == stop or stutter) and \
                    all(stop - (b - a) >= mark_shift - END_EARLY_SECONDS for a, b in windows):
                # Windows and Linux 2026-11-20 (GEEKOM, 720p Medium): it draws 177.7 s between the load into it and
                # the one before its results, no load inside; the game's own log keeps 157.5 s of them (it leaves
                # out ~18 s, a 64 FPS scene change among them, only on Windows was it inside the last 157 s: +2.6 %
                # there, +0.8 % on Linux). The whole of it is measured, the same frames on every system
                return [(load_end_before(frametimes, min(stop - (b - a), mark_shift) if stutter else stop - (b - a),
                                         WHOLE_LOOKBACK_SECONDS, INSIDE_LOAD_MS) or stop - (b - a), stop)
                        for a, b in windows]
            end = next_loading(frametimes, mark_shift + 1.0)    # never past a load: session 23's 157 s from a
            # late mark took the 66 FPS results
        windows = [(a + mark_shift, b + mark_shift) for a, b in windows]
        return [(a, min(b, end)) if end is not None and end > a else (a, b) for a, b in windows]

    def _outcomes(self, frame_windows, windows, recorded, sample_windows, stopped, steps, command):
        """One WindowOutcome per window: a score only for a usable window of a local (not remote) session."""
        spec = self.spec
        remote = self.remote_session()
        out = []
        for k, frames in enumerate(frame_windows):
            is_warmup = k < spec.warmup_runs
            run_index = k if is_warmup else k - spec.warmup_runs + 1
            a, b = windows[k]
            result = self._window_result(frames, a, b, recorded, stopped, remote, command,
                                         self.result_shot or getattr(steps, "started_shot", None))
            if result.status == "completed" and self._is_scene():
                result.note = "; ".join(x for x in [result.note, self._scene_note()] if x)
            out.append(WindowOutcome(is_warmup, run_index, result, sample_windows[k],
                                     frames=list(frames) if frames else []))
        return out

    def _window_result(self, frames, a, b, recorded, stopped, remote, command, shot) -> WorkloadResult:
        """A score only for a usable window of a local (not remote) session."""
        common = {"command": command}
        if frames is None:
            if stopped:
                return WorkloadResult(status="cancelled", error="stopped by user", **common)
            return WorkloadResult(status="invalid", error=(
                f"the recording ended at {recorded:.0f} s of game time; this window needs {a:g}-{b:g} s"), **common)
        stats = compute_frame_stats(frames, self.spec.min_frames)
        if stats.error:
            return WorkloadResult(status="invalid", error=f"capture not usable: {stats.error}", **common)
        if remote:              # a number, but not this PC's: never stored as a score
            return WorkloadResult(status="invalid", error=f"{REMOTE_TEXT} (it showed {stats.avg_fps:.1f} "
                                  "FPS; not stored)", **common)
        touched = next((t for t in self.touched_at if a <= t <= b), None)
        if touched is not None:     # the scene was not still: not the same scene as the other runs
            return WorkloadResult(status="invalid", error=(
                f"still scene: the keyboard or mouse was used {touched:.0f} s into the game, inside this run "
                f"({a:g}-{b:g} s; it showed {stats.avg_fps:.1f} FPS; not stored)"), **common)
        metrics = stats_to_metrics(stats)
        metrics["window_start_s"] = (float(a), "s")
        result = WorkloadResult(status="completed", score=stats.avg_fps, unit="FPS",
                                metrics=metrics, duration_seconds=float(b - a), **common)
        if shot:
            result.note = f"Proof screenshot: {shot}"
        return result

    # ---- a built-in benchmark measured whole, once per launch (owner, 2026-10-23) -------------------------
    def _run_passes(self) -> GameCapture:
        spec = self.spec
        self.run_dir.mkdir(parents=True, exist_ok=True)
        exes = self.exe_lister(spec.install_path)
        if not exes:
            return GameCapture("failed", f"no .exe file found in {spec.install_path}; the game was not started")
        # PresentMon must outlive each run's game: it is stopped by the app after the last one
        # owner 2026-12-21: no name filter; PresentMon 2.6 missed whole runs by name (BL3 runs 1-2 with no frame,
        # twice, the game on a network drive); each run's game is picked by its own process id
        args = capture_game_args(str(self.csv_path), [], spec.max_record_seconds(), until_exit=False)
        command = [spec.presentmon_path] + args
        halt, running, outcome = threading.Event(), threading.Event(), {}

        def record():
            outcome["out"] = self.elevated_runner(spec.presentmon_path, args, str(self.run_dir),
                                                  spec.max_record_seconds() + START_MARGIN_SECONDS, halt,
                                                  on_started=running.set)
        thread = threading.Thread(target=record, name="presentmon", daemon=True)
        self.on_progress("Starting PresentMon (accept the UAC prompt)...")
        thread.start()

        def end_presentmon():
            halt.set()
            thread.join(30)

        deadline = self.clock() + UAC_WAIT_SECONDS
        while not running.is_set():
            problem = None
            if not thread.is_alive():
                out = outcome.get("out")
                if out is not None and out.status == "uac_declined":
                    return GameCapture("cancelled", "UAC prompt declined; the game was not started", command=command)
                problem = "PresentMon did not start: " + (getattr(out, "error", None)
                                                         or f"exit code {getattr(out, 'exit_code', None)}")
            elif self.stop_event.is_set():
                end_presentmon()
                return GameCapture("cancelled", "stopped by user before the game was started", command=command)
            elif self.clock() >= deadline:
                problem = f"the UAC prompt was not answered within {UAC_WAIT_SECONDS:g} s; the game was not started"
            if problem:
                end_presentmon()
                return GameCapture("failed", problem, command=command)
            self.sleep(0.5)

        sampler = None
        if self.sampler_factory is not None:
            try:
                sampler = self.sampler_factory().start()
            except Exception as e:
                self.on_progress(f"telemetry not started: {e}")
        t_start = self.clock()              # the telemetry's time 0
        passes = []
        tried_again = False
        for k in range(spec.count):
            if self.stop_event.is_set() or not thread.is_alive():
                break
            label = ("the warm-up run (not counted)" if k < spec.warmup_runs else
                     f"run {k - spec.warmup_runs + 1} of {spec.repetitions}")
            done = self._one_pass(k, label)
            if game_closed.is_closed(done["error"]) and not self.stop_event.is_set() and thread.is_alive():
                first = done                    # once more, whichever run it was; a second one in a row ends the game
                self.on_progress(f"{spec.game_name}, {label}: {first['error']}; it is started once more")
                self.sleep(PASS_GAP_SECONDS)
                done = self._one_pass(k, label + ", second try", folder=f"run_{k}_after_close")
                done["notes"] = f"first try: {first['error']}; {first['notes']}; second try: {done['notes']}"
                if game_closed.is_closed(done["error"]):
                    done["error"] += game_closed.TWICE
            # one missed click ended the whole game (RDR2's Graphics, 2026-11-11): the game is started once more,
            # once per game. Only for menus that missed: a game that did not start is not started again
            if (done["error"] == MENUS_MISSED and not tried_again and not self.stop_event.is_set()
                    and thread.is_alive()):
                tried_again = True
                first = done["notes"]
                self.sleep(PASS_GAP_SECONDS)
                done = self._one_pass(k, label + ", second try", folder=f"run_{k}_again")
                done["notes"] = f"first try: {first}; second try: {done['notes']}"
            passes.append(done)
            if done["stopped"] or done["error"]:
                break
            if k + 1 < spec.count:
                self.sleep(PASS_GAP_SECONDS)
        end_presentmon()
        tel = sampler.stop() if sampler is not None else None
        notes = [f"run {i}: {p['notes']}" for i, p in enumerate(passes) if p["notes"]]
        tail = ("; " + "; ".join(notes)) if notes else ""
        stopped = any(p["stopped"] for p in passes) or self.stop_event.is_set()
        # the settings are too much for this device: kept as what it cannot run, not dropped as a failed start
        no_memory = (not stopped and bool(passes) and passes[-1]["error"] == OUT_OF_MEMORY
                     and all(p["t_mark"] is None for p in passes))
        if not no_memory and not any(p["t_mark"] is not None for p in passes):
            why = next((p["error"] for p in passes if p["error"]), "stopped by user" if stopped else "no run")
            return GameCapture("cancelled" if stopped else "failed", why + tail, command=command)
        text = None if no_memory else self._read_csv()
        if text is None and not no_memory:
            return GameCapture("cancelled" if stopped else "failed", "PresentMon wrote no capture file"
                               + presentmon_text(outcome.get("out"), None) + tail, command=command)
        summary = summarize_processes(text) if text else []
        remote = self.remote_session()
        out, process = [], self._own_process() if no_memory else None
        for k in range(spec.count):
            is_warmup = k < spec.warmup_runs
            run_index = k if is_warmup else k - spec.warmup_runs + 1
            done = passes[k] if k < len(passes) else None
            frames, samples, recorded = None, [], 0.0
            a = b = 0.0
            if done is None or done["t_mark"] is None:
                why = ("stopped by user" if stopped else
                       (done or {}).get("error") or NOT_RUN)
                if no_memory and done is not None and done["error"] == OUT_OF_MEMORY and done["no_results"]:
                    why += f" (the screen showed: {done['no_results']})"
                result = WorkloadResult(status="cancelled" if stopped else "invalid", error=why, command=command)
            else:
                pick = pick_game_process([r for r in summary if r.get("process_id") in done["started"]],
                                         {os.path.basename(i.exe) for i in done["started"].values()} or set(exes))
                parsed = parse_presentmon_csv(text, process_id=pick[1]) if pick else None
                frametimes = parsed.frametimes_ms if parsed is not None and not parsed.error else []
                recorded = game_seconds(frametimes)
                process = process or pick
                # the game's first frame was `recorded` s before it was asked to close
                mark = (done["t_mark"] - done["t_close"]) + recorded
                result, frames, a, b = self._whole_window(frametimes, mark, recorded, done, remote, command,
                                                          bool(pick))
                start = done["t_mark"] - t_start + (a - mark)
                samples = slice_samples(tel.samples if tel else [], 0.0, [(start, start + b - a)])[0]
            out.append(WindowOutcome(is_warmup, run_index, result, samples, frames=list(frames) if frames else []))
        measured = f"{len([p for p in passes if p['t_mark'] is not None])} of {spec.count} runs reached the benchmark"
        return GameCapture("recorded", measured + tail, process=process, windows=out, command=command,
                           telemetry_unavailable=dict(tel.unavailable) if tel else {}, display_mode=self.display_mode)

    def _whole_window(self, frametimes, mark, recorded, done, remote, command, have_frames=True):
        """One run of a whole built-in benchmark (Windows and Linux): its window from the start mark, its scenes,
        and the checks that keep a run that was not the whole benchmark from being a score; (result, frames, a, b)."""
        spec = self.spec
        from data.game_start_keys import starts_after_loading
        settle = MARK_SETTLE_SECONDS if starts_after_loading(spec.app_id) else 0.0    # its load hitches
        (a, b), = self._marked_windows(frametimes, [(settle, settle + float(spec.benchmark_seconds))], mark)
        # Far Cry 6, 2026-12-23: its start word is read 0.4-3.6 s late, so 60 s from there ran into its results page
        # (a 0.2-0.4 s load): the average up to 3.5 % low, the 1 % low half
        own_seconds = (done["own"] or {}).get("seconds")
        counted = counted_seconds(frametimes, own_seconds, mark) if own_seconds else None
        a, b = counted or (a, b)
        frames = split_frames(frametimes, [(a, b)])[0] if have_frames else None
        from data.game_start_keys import scene_fades
        scenes_spec, scenes, scene_error = scene_fades(spec.app_id), None, None
        if frames and scenes_spec:
            from app.frames.segments import FIND_FADE_SECONDS, faded_scenes
            # session 22 (2026-11-14): 'stop' was read 30-55 s after the first fade in 3 of 4 runs; from
            # the mark's 30 s back those runs found 4 scenes, so 60 s back is tried next
            last = scenes_spec.get("last_scene_min_seconds", 5.0)
            found = next((one for capped in (False, True) for back in (1, 2) for one in [faded_scenes(
                frametimes, a - back * FIND_FADE_SECONDS, scenes_spec["scenes"], last_seconds=last, capped=capped)]
                if one), None)
            if found is None:
                scene_error = (f"the frames do not show the benchmark's {scenes_spec['scenes']} scenes whole "
                               "(each after a black fade), so it could not be measured")
            else:
                scenes, a2, b2 = found
                logger.info("%d scenes at %.1f-%.1f s, %.1f s of fades left out", len(scenes),
                            a2, b2, (b2 - a2) - sum(map(sum, scenes)) / 1000.0)
                a, b, frames = a2, b2, [ms for one in scenes for ms in one]
        result = (self._window_result(frames, a, b, recorded, False, remote, command, done["shot"])
                  if have_frames else WorkloadResult(status="invalid", error="PresentMon recorded no frames from "
                                              "the game in this run", command=command))
        if scene_error and result.status == "completed":
            result = WorkloadResult(status="invalid", command=command, error=scene_error)
        if game_closed.is_closed(done["error"]):
            result = WorkloadResult(status="invalid", command=command, error=(
                f"{done['error']} (the frames measured {result.score or 0:.1f} FPS until then; not stored)"))
        elif done["error"] == OUT_OF_MEMORY:
            result = WorkloadResult(status="invalid", command=command, error=(
                f"{OUT_OF_MEMORY} (the screen showed: {done['no_results']}; the frames measured "
                f"{result.score or 0:.1f} FPS until then; not stored)"))
        elif done["no_results"] and result.status == "completed":   # never a score: not the whole benchmark
            result = WorkloadResult(status="invalid", command=command, error=(
                f"the game did not show its results within {RESULT_WAIT_SECONDS:.0f} s after its benchmark, "
                f"so the benchmark did not run whole (the screen showed: {done['no_results']}; the frames "
                f"measured {result.score:.1f} FPS; not stored)"))
        if done["error"] == MENUS_MISSED and result.status == "completed":
            result = WorkloadResult(status="invalid", command=command, error=(
                "the app did not reach the game's results page after its benchmark, so the game's own result "
                f"was not kept (the frames measured {result.score:.1f} FPS; not stored)"))
        if result.status == "completed":
            from data.game_start_keys import ends_at_loading
            span = (f"{b - a:.0f} s, from the load into it to the load before its results"
                    if ends_at_loading(spec.app_id) else f"{b - a:.0f} s, the seconds in the game's own result"
                    if counted else f"{spec.benchmark_seconds} s from its start")
            measured_text = (f"Measured: the game's whole benchmark ({span}), the game started anew, "
                             f"{spec.warmup_runs} warm-up run(s) before were not counted")
            if scenes:
                measured_text = (f"Measured: the game's whole benchmark, its {len(scenes)} scenes "
                                 f"({b - a:.0f} s; the {b - a - sum(map(sum, scenes)) / 1000.0:.0f} s of "
                                 f"black fades between them left out), the game started anew, "
                                 f"{spec.warmup_runs} warm-up run(s) before were not counted")
                if scenes_spec.get("own_is_last_scene"):
                    check = self._last_scene_check(result, scenes[-1], done["own"])
                    measured_text += "; " + check
                    if "DO NOT MATCH" in check:     # the app's scenes are not the game's: never a score
                        seen = check.split("the app measured that scene at ", 1)[-1]
                        result = WorkloadResult(status="invalid", command=command, error=(
                            f"the app's last scene ({seen}) does not match the game's own average, so the scenes "
                            f"were not measured right (the frames measured {result.score:.1f} FPS; not stored)"))
            elif result.score and (done["own"] or {}).get("avg"):     # owner, 2026-11-14: as RDR2's
                measured_text += ("; the game's own average next to the app's: the app " +
                                  _match_text(float(result.score), float(done["own"]["avg"]),
                                              float(done["own"].get("cut") or 1.0)))
            if own_seconds and not counted:
                measured_text += ("; the seconds in the game's own result were not found in the frames, so the start "
                                  "and end may be a few seconds off")
            result.note = "; ".join(x for x in [result.note, measured_text] if x)
        if done.get("settings") and result.status == "completed":    # this run's own settings check
            result = WorkloadResult(status="invalid", command=command, error=(
                f"{done['settings']} (the frames measured {result.score or 0:.1f} FPS; not stored)"))
        # RDR2, 2026-11-11: PresentMon had one launch's frames only from 135 s on, after its benchmark had
        # started; the run was stored with 252 of its 270 s. Not the whole benchmark: never a score
        if have_frames and mark < -LATE_SECONDS and result.status == "completed":
            result = WorkloadResult(status="invalid", command=command, error=(
                f"PresentMon has this run's frames only from {-mark:.0f} s after its benchmark started "
                f"({recorded:.0f} s recorded), so the benchmark was not measured whole (the frames it has "
                f"measured {result.score:.1f} FPS; not stored)"))
        # BL3, 2026-11-11 15:41: a 7.5 s frame 83 s into its benchmark was taken for the fade to the menu
        # (loading_bounds) and the run was stored with 75 of its 110 s
        if result.status == "completed" and b - a < WHOLE_SHARE * float(spec.benchmark_seconds):
            result = WorkloadResult(status="invalid", command=command, error=(
                f"only {b - a:.0f} s of the benchmark's {spec.benchmark_seconds} s were measured, so it was "
                f"not measured whole (the frames measured {result.score:.1f} FPS; not stored)"))
        self._add_own(result, done["own"])
        return result, frames, a, b

    @staticmethod
    def _last_scene_check(result: WorkloadResult, last: List[float], own: Optional[dict]) -> str:
        """The game's own average covers its last scene only (RDR2): the app's frames of that scene next to it."""
        fps = 1000.0 * len(last) / sum(last)
        result.metrics["last_scene_fps"] = (round(fps, 2), "FPS")
        text = f"the game's own average covers only its last scene: the app measured that scene at {fps:.2f} FPS"
        game = (own or {}).get("avg")
        if game and not 0.5 <= float(game) / fps <= 2.0:
            # BC-250 2026-12-15: the screen read 42.2838 as 442.28; the same scene cannot differ that much. Not a
            # narrower band: 2026-12-16 the game's right 42.55 was left out as misread next to a wrong 61.03
            own.pop("avg")
            return text + f"; the game's own average was misread from its screen ({float(game):g}), left out"
        if game:
            text += ", " + _match_text(fps, float(game)).split(", ", 1)[1]
        return text

    @staticmethod
    def _add_own(result: WorkloadResult, own: Optional[dict]) -> None:
        """The game's own numbers next to the app's (owner, 2026-10-23): its minimum and maximum are per second."""
        if not own or result.status != "completed":
            return
        for key, label in OWN_LABELS:
            if own.get(key) is not None:
                result.metrics[f"game_{key}_fps"] = (float(own[key]), "FPS")
        shown = ", ".join(f"{label} {own[key]:g}" for key, label in OWN_LABELS if own.get(key) is not None)
        if shown:
            result.note = "; ".join(x for x in [result.note, f"Game's own result: {shown} FPS"] if x)

    def _one_pass(self, k: int, label: str, folder: Optional[str] = None) -> dict:
        """One launch: through the menus to the benchmark, its whole length, its results screen kept, closed."""
        spec = self.spec
        done = {"started": {}, "t_mark": None, "t_close": None, "stopped": False, "error": None, "shot": None,
                "own": None, "notes": "", "no_results": None}
        self.shots_dir = self.run_dir / (folder or f"run_{k}")
        self.shots_dir.mkdir(parents=True, exist_ok=True)
        self.result_shot, self.key_notes, self._started, self.result_lines = None, [], {}, []
        self.results_missing = self._game_exe = self._gone_since = None
        self._before = self.folder_procs()
        since = time.time()
        rewritten, problem = self.settings_guard.rewrite() if self.settings_guard is not None else ("", None)
        if problem:
            done["error"] = problem
            done["notes"] = rewritten
            return done
        self.on_progress(f"{spec.game_name}, {label}: launching it through Steam...")
        extra = {"args": list(spec.launch_args)} if spec.launch_args else {}
        launched = self.launcher(spec.app_id, spec.install_path, spec.discovered_appids, snapshot=self.snapshot,
                                 timeout=LAUNCH_TIMEOUT_SECONDS, poll=1.0, sleep=self.sleep,
                                 clock=lambda: float("inf") if self.stop_event.is_set() else self.clock(), **extra)
        if self.stop_event.is_set():
            done["stopped"] = True
        elif launched.get("status") != "launched":
            done["error"] = f"the game did not start: {launched.get('message')}"
        steps, shown = None, None
        t_launch = self.clock()
        try:
            while not done["stopped"] and not done["error"]:
                if self.stop_event.is_set():
                    done["stopped"] = True
                    break
                self._note_started()
                now = self.clock()
                if steps is None:
                    try:
                        front = self._game_in_front()
                    except Exception:
                        front = True
                    if front or now - t_launch >= FRONT_WAIT_SECONDS:
                        steps = self._steps().start()
                    else:
                        self.sleep(self.poll_seconds)
                        continue
                if getattr(steps, "out_of_memory", ""):
                    self.results_missing = steps.out_of_memory
                    done["error"] = OUT_OF_MEMORY
                    break
                if self._game_ended(steps):
                    done["t_mark"] = steps.mark_time
                    done["error"] = self._ended_text()
                    break
                if done["t_mark"] is None:
                    if steps.mark_time is not None:
                        done["t_mark"] = steps.mark_time
                    elif steps.done.is_set():
                        done["error"] = MENUS_MISSED
                        break
                    else:
                        if int(now - t_launch) != shown:
                            shown = int(now - t_launch)
                            self.on_progress(f"{spec.game_name}, {label}: going through its menus to the benchmark "
                                             f"({shown} s); keep the game in front. {getattr(steps, 'waiting', '')}".strip())
                        self.sleep(self.poll_seconds)
                        continue
                elapsed = now - done["t_mark"]
                if steps.done.is_set() and getattr(steps, "result_shot", None):
                    break               # its results page was kept after the benchmark (BL3): close now
                # BL3, 2026-11-11 15:32: after its benchmark, Options on its main menu was never read, so its results
                # page was never reached. Missed menus too: started once more, and never a score without that page
                from data.game_start_keys import shows_results_for
                if (steps.done.is_set() and getattr(steps, "problem", None)
                        and not shows_results_for(spec.app_id)):
                    done["error"] = MENUS_MISSED
                    break
                if elapsed >= spec.benchmark_seconds + after_mark_seconds(spec.steps):
                    break
                if int(elapsed) != shown:
                    shown = int(elapsed)
                    self.on_progress(f"{spec.game_name}, {label}: benchmark {elapsed:.0f} of "
                                     f"{spec.benchmark_seconds} s, measured whole. It is closed at the end.")
                self.sleep(self.poll_seconds)
        finally:
            if steps is not None:
                steps.stop.set()
                steps.join(5)
        if done["error"] == MENUS_MISSED and self._gone():
            done["error"] = self._ended_text()
        ended = game_closed.is_closed(done["error"]) or done["error"] == OUT_OF_MEMORY
        if ended:
            done["crashed"], done["no_results"] = True, self.results_missing
        elif done["t_mark"] is not None and not done["stopped"]:
            try:
                self.display_mode = self.screen_mode()
            except Exception:
                pass
            from data.game_start_keys import shows_results_for
            if getattr(steps, "result_shot", None):
                self.result_shot = steps.result_shot
            elif shows_results_for(spec.app_id):
                self._keep_result_screen()
                done["no_results"] = self.results_missing
                if "out of memory" in (self.results_missing or "").lower():
                    done["error"] = OUT_OF_MEMORY      # the game's own crash: the next runs would crash the same
                    done["crashed"] = True
            try:
                done["own"] = (self.own_result or _own_result)(spec.app_id, since)
                from data.game_start_keys import screen_average
                if not done["own"] and screen_average(spec.app_id):
                    done["own"] = results_average(self.result_lines, self.result_shot)
            except Exception:
                logger.exception("Could not read the game's own result")
        done["shot"] = self.result_shot or getattr(steps, "started_shot", None)
        done["t_close"] = self.clock()
        closed = self._close_game()
        if "by force" in closed:
            # it went on drawing until it was ended (SOTTR's warm-up on the owner's laptop, 2026-11-14: 'Yes' to its
            # quit question did not close it, it was ended 30 s later, and the start put 30 s late measured 135 s)
            done["t_close"] = self.clock()
        done["started"] = dict(self._started)
        from data.game_start_keys import after_crash_close
        from app.frames import game_close
        names = after_crash_close(spec.app_id)
        if names and done.get("crashed"):
            try:
                ended = (self.close_named or game_close.close_named)(names)
            except Exception as e:
                ended = []
                logger.warning("Could not close %s after the crash: %s", names, e)
            closed += f"; after the crash, closed {', '.join(ended) or 'nothing (not running)'}"
        elif names and self._started:
            # RDR2 on the owner's laptop, 2026-11-16 (session 151): Rockstar's launcher this run started stayed open
            # 10 min after the game closed, and Steam, waiting on it, did not start the next run
            try:
                ended = (self.close_named or game_close.close_named)(names, since=since,
                                                                     grace_seconds=LEFTOVER_GRACE_SECONDS)
            except Exception as e:
                ended = []
                logger.warning("Could not close %s left open: %s", names, e)
            if ended:
                closed += f"; {', '.join(ended)} stayed open after the game closed: closed it"
        notes = [rewritten] + list(self.key_notes) + ([steps.summary()] if steps is not None else [])
        done["notes"] = "; ".join(n for n in notes + [closed.lstrip("; ")] if n)
        if self.settings_guard is not None:
            done["settings"] = self.settings_guard.check()
            self.settings_changed = self.settings_changed + 1 if done["settings"] else 0
            if self.settings_changed >= 2 and not done["error"]:      # set back and changed again: not a run more
                done["error"] = done["settings"] = (
                    "something on this PC keeps changing the game's settings during its runs ("
                    + done["settings"] + "); its next runs were not run")
        return done

    # ---- Linux: MangoHud (app/frames/mangohud_run.py) ------------------------------------------------
    def _run_mangohud_passes(self) -> GameCapture:
        """A built-in benchmark measured whole, as on Windows (owner, 2026-11-19: everything the same as Windows): the
        game started anew for every run, its whole benchmark measured from its start mark, its results page kept and
        its own number read; then it is closed."""
        out, notes, last = [], [], None
        card = self._card_choice()
        try:
            if card is not None and card.remembered() not in (None, card.current()):
                card.set(card.remembered(), ran=False)  # the number that drew on the graphics card here before
                notes.append(f"graphics card number {card.remembered()} written (it drew on the graphics card on "
                             "this PC before)")
        except (OSError, ValueError) as e:
            notes.append(f"the graphics card number could not be written ({e})")
            card = None
        try:
            return self._passes(card, out, notes, last)
        finally:
            if card is not None:
                why = card.restore()
                if why:
                    self.on_progress(why.lstrip("; "))

    def _card_choice(self):
        """app/games/graphics_card.py CardChoice for a game that picks its card by a number (RDR2), or None."""
        try:
            from app.games.graphics_card import CardChoice
            from app.games.proton import game_env
            from app.paths import get_data_dir
            guard = self.settings_guard
            env = (guard.env if guard is not None else None) or game_env(self.spec.app_id)
            data_dir = guard.data_dir if guard is not None else get_data_dir()
            return CardChoice.for_game(self.spec.app_id, self.run_dir, data_dir, env)
        except (OSError, ValueError):
            return None

    def _passes(self, card, out, notes, last) -> GameCapture:
        from app.frames import mangohud_run as mh
        spec, guard = self.spec, self.settings_guard
        tried_again = False
        for k in range(spec.count):
            if self.stop_event.is_set():
                break
            rewritten, problem = self._fresh_run(f"run_{k}")
            if problem:
                notes.append(f"run {k}: {problem}")
                break
            last = self._run_mangohud(pass_index=k)
            if game_closed.is_closed(last.ended) and not self.stop_event.is_set():      # as on Windows: once more
                notes.append(f"run {k}, first try: " + "; ".join(x for x in [rewritten, last.message] if x))
                self.on_progress(f"{spec.game_name}: {last.ended}; it is started once more")
                self.sleep(PASS_GAP_SECONDS)
                rewritten, problem = self._fresh_run(f"run_{k}_after_close")
                if problem:
                    notes.append(f"run {k}: {problem}")
                    break
                last = self._run_mangohud(pass_index=k)
                if game_closed.is_closed(last.ended):
                    last.message = last.message.replace(last.ended, last.ended + game_closed.TWICE, 1)
                    last.ended += game_closed.TWICE
            # as on Windows: keys the menu dropped do not end the game (BC-250 2027-01-01: Borderlands 3 stayed on PLAY)
            if last.ended == MENUS_MISSED and not tried_again and not self.stop_event.is_set():
                tried_again = True
                notes.append(f"run {k}, first try: " + "; ".join(x for x in [rewritten, last.message] if x))
                self.on_progress(f"{spec.game_name}: {last.ended}; it is started once more")
                self.sleep(PASS_GAP_SECONDS)
                rewritten, problem = self._fresh_run(f"run_{k}_again")
                if problem:
                    notes.append(f"run {k}: {problem}")
                    break
                last = self._run_mangohud(pass_index=k)
            while last.on_cpu and card is not None and not self.stop_event.is_set():
                number = card.next_number()
                if number is None:
                    break
                try:
                    card.set(number)
                except (OSError, ValueError) as e:
                    last.message += f"; the graphics card number could not be changed ({e})"
                    break
                notes.append(f"run {k}: {last.message}; graphics card number {number} written, run again")
                self.sleep(PASS_GAP_SECONDS)
                last = self._run_mangohud(pass_index=k)
                # this PC's: the next runs start with it. Once MangoHud named the graphics card, even when the menus
                # failed after (Fedora 2026-11-20: the next RDR2 started on the CPU's number again)
                # MangoHud writes its log (and the card's name in it) when the game closes (Fedora 2026-11-20, 11:22):
                # read from this run's own logs when the menus failed before that
                try:
                    own = self.exe_lister(spec.install_path) or None
                except Exception:
                    own = None
                seen = getattr(self, "drawing_device", None) or mh.drawing_device(self.shots_dir / "mangohud_logs",
                                                                                  0, own)
                if not last.on_cpu and (last.status == "recorded" or (seen and not software_renderer(seen))):
                    card.remember(number)
            notes.append(f"run {k}: " + "; ".join(x for x in [rewritten, last.message] if x))
            settings = guard.check() if guard is not None else None
            for w in last.windows:
                if settings and w.result.status == "completed":     # this run's own settings check
                    w.result = WorkloadResult(status="invalid", command=last.command, error=(
                        f"{settings} (the frames measured {w.result.score or 0:.1f} FPS; not stored)"))
            out += last.windows
            if last.status != "recorded" or not last.windows:
                break
            if k + 1 < spec.count:
                self.sleep(PASS_GAP_SECONDS)
        tail = "; ".join(notes)
        stopped = self.stop_event.is_set()
        no_memory = not out and not stopped and last is not None and last.ended == OUT_OF_MEMORY
        if not out and not no_memory:
            return GameCapture("cancelled" if stopped else (last.status if last else "failed"),
                               tail or "no run", command=last.command if last else None)
        reached, ended = len(out), last.ended if last else None
        for k in range(len(out), spec.count):
            is_warmup = k < spec.warmup_runs
            out.append(WindowOutcome(is_warmup, k if is_warmup else k - spec.warmup_runs + 1, WorkloadResult(
                status="cancelled" if stopped else "invalid",
                error="stopped by user" if stopped else ended if ended and k == reached else
                NOT_RUN)))
        return GameCapture("recorded", f"{reached} of {spec.count} runs reached the benchmark; {tail}",
                           process=self._own_process() if no_memory else last.process, windows=out,
                           command=last.command, telemetry_unavailable=last.telemetry_unavailable,
                           display_mode=self.display_mode)

    def _fresh_run(self, folder: str) -> Tuple[str, Optional[str]]:
        """Nothing of the last start is left over; the game's settings are written again: (what was, the problem)."""
        self.shots_dir = self.run_dir / folder
        self.shots_dir.mkdir(parents=True, exist_ok=True)
        self.result_shot, self.key_notes, self._started, self.result_lines = None, [], {}, []
        self.results_missing = self._game_exe = self._gone_since = None
        return self.settings_guard.rewrite() if self.settings_guard is not None else ("", None)

    def _run_mangohud(self, pass_index: Optional[int] = None) -> GameCapture:
        """One launch. pass_index: one run of a whole built-in benchmark (_run_mangohud_passes)."""
        from app.frames import mangohud_run as mh
        spec = self.spec
        whole = pass_index is not None
        hooks = self.mangohud_hooks or mh.Hooks()
        self.run_dir.mkdir(parents=True, exist_ok=True)
        if spec.steps or spec.start_keys or spec.route:     # an X11 / XWayland desktop (app/simulation/x11_desktop.py)
            if self._desk() is None:
                from app.simulation.x11_desktop import X11Desktop
                return GameCapture("failed", "menu steps, keys and routes cannot run here: "
                                   + (X11Desktop.why or "no desktop") + "; nothing was started")
        if not hooks.mangohud_installed():
            return GameCapture("failed", "MangoHud is not installed (Frame capture screen: Install MangoHud); "
                               "nothing was started")
        command = hooks.command(spec.app_id, spec.launch_args)
        if command is None:
            return GameCapture("failed", "the steam command was not found (the Flatpak Steam is not supported "
                               "yet); nothing was started")
        shared = hooks.folder()                     # one place for every game: the app's Steam stays usable
        shared_logs = shared / mh.LOGS_FOLDER
        config = shared / mh.CONFIG_NAME
        try:
            shared_logs.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            return GameCapture("failed", f"the MangoHud folder could not be made ({e}); nothing was started")
        state = hooks.steam_state(config)
        if state == "other":                        # opened without the app's MangoHud setting
            self.on_progress("Steam is open without MangoHud: asking it to exit (steam -shutdown), then starting "
                             "it again with MangoHud...")
            why = hooks.shutdown()
            if why:
                return GameCapture("failed", f"Steam is open without MangoHud and did not exit ({why}); close it "
                                   "yourself (Steam menu > Exit) and run again; nothing was started", command=command)
        # with menu steps the benchmark starts later than the game's first frame: MangoHud logs long enough for the
        # menus too, and the app closes the game itself once the measured time after the start mark is over
        measured = ((float(spec.benchmark_seconds) * LOAD_FACTOR + after_mark_seconds(spec.steps)) if whole else
                    spec.wait_seconds())
        duration = int(measured) + (steps_bound_seconds(spec.steps) if spec.steps else 0)
        config.write_text(mh.config_text(shared_logs, duration), encoding="utf-8")    # read when the game starts
        (self.run_dir / mh.CONFIG_NAME).write_text(mh.config_text(shared_logs, duration), encoding="utf-8")
        logs = self.shots_dir / mh.LOGS_FOLDER       # the run folder; a whole benchmark: this run's own
        since = time.time()
        self._before = self.folder_procs()
        self.on_progress(f"Asking the Steam with MangoHud to launch {spec.game_name}..." if state == "ours" else
                         f"Starting Steam with MangoHud and {spec.game_name}...")
        try:
            hooks.start(command, mh.environment(config))
        except Exception as e:
            return GameCapture("failed", f"Steam could not be started: {e}", command=command)
        deadline = self.clock() + mh.LAUNCH_TIMEOUT_SECONDS
        while not self._started:
            if self.stop_event.is_set():
                return GameCapture("cancelled", "stopped by user while the game was starting"
                                   + self._close_after_cancel(), command=command)
            if self.clock() >= deadline - mh.LAUNCH_TIMEOUT_SECONDS / 2 and self.shaders_busy():
                # Steam processing the game's Vulkan shaders first (owner 2026-12-15, BC-250: SOTTR's first start)
                # can take longer than the wait: the wait goes on while it works
                deadline = self.clock() + mh.LAUNCH_TIMEOUT_SECONDS / 2
                self.on_progress(f"Steam is processing {spec.game_name}'s shaders first (only the first time); "
                                 "the game starts after it...")
            if self.clock() >= deadline:
                return GameCapture("failed", f"no game process appeared within {mh.LAUNCH_TIMEOUT_SECONDS:g} s "
                                   "(Steam may be updating, signing in or showing a dialog)", command=command)
            self.sleep(self.poll_seconds)
            self._note_started()
        sampler = None
        if self.sampler_factory is not None:
            try:
                sampler = self.sampler_factory().start()
            except Exception as e:
                self.on_progress(f"telemetry not started: {e}")
        t0, t0_wall = self.clock(), time.time()
        limit = duration + mh.LAUNCH_TIMEOUT_SECONDS     # MangoHud starts logging only when the game draws
        stopped, shown = False, None
        pending = sorted(spec.start_keys)
        player = None
        if spec.route:                  # timed from the game's first time in front, like keys (as on Windows)
            from app.frames.route import RoutePlayer
            player = RoutePlayer(spec.route, self._desk, self._game_in_front, spec.wait_seconds())
        t_front = t0 if not pending and not spec.steps and player is None else None
        steps = None                    # menu step player, started when the game is in front (as on Windows)
        t_mark = None                   # clock() when the steps saw the benchmark start
        menus_missed = False
        ended = None                    # a whole benchmark: the game closed or crashed before its end
        device = self.drawing_device = None     # what the game draws on, from MangoHud's first line
        try:
            own_exes = self.exe_lister(spec.install_path) or None      # its logs only, not another game's
        except Exception:
            own_exes = None
        try:
            while True:
                if self.stop_event.is_set():
                    stopped = True
                    break
                if device is None:
                    device = self.drawing_device = mh.drawing_device(shared_logs, since - 2, own_exes)
                    if software_renderer(device):
                        break           # Fedora 2026-11-20: RDR2 on llvmpipe filled RAM and swap for 20 min
                if mh.logging_done(shared_logs, since - 2, settle=5):
                    # log_duration reached, or the game ended: MangoHud wrote its summary
                    if whole and not getattr(steps, "result_shot", None) and self._gone():
                        ended = self._ended_text()
                    break
                elapsed = self.clock() - t0
                if elapsed >= limit:
                    break
                self._note_started()
                if t_front is None:
                    try:
                        front = self._game_in_front()
                    except Exception:
                        front = True    # cannot tell: count from now
                    if front or elapsed >= FRONT_WAIT_SECONDS:
                        t_front = self.clock()
                        if not front:
                            self.key_notes.append(f"the game was not in front after {elapsed:.0f} s; keys counted "
                                                  "from then")
                    else:
                        self.sleep(self.poll_seconds)
                        continue
                if spec.steps and steps is None:
                    steps = self._steps().start()
                if steps is not None and getattr(steps, "out_of_memory", ""):
                    ended = OUT_OF_MEMORY
                    break
                if whole and steps is not None and self._game_ended(steps):
                    ended = self._ended_text()
                    break
                if steps is not None:
                    if t_mark is None and steps.mark_time is not None:
                        t_mark = steps.mark_time
                    if t_mark is None:
                        if steps.done.is_set():
                            break       # the menus did not lead to the benchmark: failed below
                        if int(elapsed) != shown:
                            shown = int(elapsed)
                            self.on_progress(f"{spec.game_name}: going through its menus to the benchmark "
                                             f"({elapsed:.0f} s); keep the game in front. {getattr(steps, 'waiting', '')}".strip())
                        self.sleep(self.poll_seconds)
                        continue
                    if whole:
                        if steps.done.is_set() and getattr(steps, "result_shot", None):
                            break       # its results page was kept after the benchmark (BL3): close now
                        from data.game_start_keys import shows_results_for
                        if (steps.done.is_set() and getattr(steps, "problem", None)
                                and not shows_results_for(spec.app_id)):
                            menus_missed = True
                            break
                        if self.clock() - t_mark >= spec.benchmark_seconds + after_mark_seconds(spec.steps):
                            break
                        if int(elapsed) != shown:
                            shown = int(elapsed)
                            self.on_progress(f"{spec.game_name}, run {pass_index + 1} of {spec.count}: benchmark "
                                             f"{self.clock() - t_mark:.0f} of {spec.benchmark_seconds} s, measured "
                                             "whole. It is closed at the end.")
                        self.sleep(self.poll_seconds)
                        continue
                    if self.clock() - t_mark >= spec.wait_seconds():
                        break           # the measured time after the start mark is over: the app closes the game
                if pending:
                    try:
                        self._press_due(pending, self.clock() - t_front)
                    except Exception as e:          # keys only help; the capture goes on without them
                        self.key_notes.append(f"keys stopped: {e}")
                        pending.clear()
                if player is not None:
                    player.tick(self.clock() - t_front)
                if int(elapsed) != shown:
                    shown = int(elapsed)
                    self.on_progress(f"{spec.game_name}: {elapsed:.0f} s (MangoHud logs {duration} s from the "
                                     f"game's first frames). The first {spec.settle_seconds} s are not measured. It "
                                     "is closed at the end.")
                self.sleep(min(self.poll_seconds, ROUTE_POLL_SECONDS) if player is not None else self.poll_seconds)
        finally:
            if steps is not None:
                steps.stop.set()
                steps.join(5)
            if player is not None:
                try:
                    player.release_all()
                except Exception as e:
                    player.problem = player.problem or f"keys could not be released: {e}"
        own = None
        if whole and not ended and not stopped and (menus_missed or t_mark is None) and self._gone():
            ended = self._ended_text()
        if whole and not ended and t_mark is not None and not stopped and not software_renderer(device):
            own = self._after_whole_benchmark(steps, since)
        stop_note = ""
        if t_mark is not None and not stopped and not ended and not mh.logging_done(shared_logs, since - 2):
            stop_note = self._stop_mangohud_log(shared_logs, since - 2)
        closed = self._close_game() + stop_note
        if self.key_notes:
            closed += "; start keys: " + ", ".join(self.key_notes)
        if player is not None:
            closed += "; " + player.summary()
        if steps is not None:
            closed += "; " + steps.summary()
        tel = sampler.stop() if sampler is not None else None
        prefix = "stopped by user; " if stopped else ""
        mh.move_new_logs(shared_logs, logs, since - 2)    # this run's logs belong to its run folder
        if software_renderer(device) and not stopped:
            return GameCapture("failed", f"the game drew on the CPU ({device}), not on the graphics card: stopped "
                               "as soon as MangoHud named it; nothing kept" + closed, command=command, on_cpu=True)
        if ended and not stopped:
            return GameCapture("failed", ended + closed, command=command, ended=ended)
        if steps is not None and t_mark is None and not stopped:
            return GameCapture("failed", MENUS_MISSED + closed, command=command, ended=MENUS_MISSED)
        best = mh.best_log(logs, since - 2)
        if best is None:
            return GameCapture("cancelled" if stopped else "failed",
                               prefix + "MangoHud wrote no frame log (it works with Vulkan games: Proton games and "
                               "native Vulkan ones; a native OpenGL game writes none)" + closed, command=command)
        path, parsed = best
        if software_renderer(parsed.gpu):
            return GameCapture("failed", f"the game drew on the CPU ({parsed.gpu}), not on the graphics card: not a "
                               "result of this PC's graphics; nothing kept" + closed, command=command, on_cpu=True)
        frametimes = parsed.frametimes_ms
        recorded = game_seconds(frametimes)
        windows = spec.windows()
        frame_windows = split_frames(frametimes, windows)
        try:                            # the log's last frame was written when the file last changed
            offset = first_frame_offset(path.stat().st_mtime - t0_wall, recorded)
        except OSError:
            offset = 0.0
        if t_mark is not None:          # windows count from the benchmark's start, not the game's first frame
            windows = self._marked_windows(frametimes, windows, max(0.0, (t_mark - t0) - offset))
            frame_windows = split_frames(frametimes, windows)
        if whole:
            done = {"own": own, "shot": self.result_shot or getattr(steps, "started_shot", None),
                    "no_results": self.results_missing, "error": MENUS_MISSED if menus_missed else None}
            if stopped:
                result, frames, a, b = WorkloadResult(status="cancelled", error="stopped by user",
                                                      command=command), None, 0.0, 0.0
            else:
                mark = max(0.0, (t_mark - t0) - offset)
                result, frames, a, b = self._whole_window(frametimes, mark, recorded, done, self.remote_session(),
                                                          command)
            is_warmup = pass_index < spec.warmup_runs
            out = [WindowOutcome(is_warmup, pass_index if is_warmup else pass_index - spec.warmup_runs + 1, result,
                                 slice_samples(tel.samples if tel else [], offset, [(a, b)])[0],
                                 frames=list(frames) if frames else [])]
        else:
            sample_windows = slice_samples(tel.samples if tel else [], offset, windows)
            out = self._outcomes(frame_windows, windows, recorded, sample_windows, stopped, steps, command)
        name = mh.program_name(path)
        return GameCapture("recorded", f"{recorded:.0f} s of {name} recorded by MangoHud ({path.name})" + closed,
                           process=(name, None), windows=out, command=command,
                           telemetry_unavailable=dict(tel.unavailable) if tel else {})


class RecordedWindow(Workload):
    """Hands one already recorded window to AutomationRunner, so it is stored like any other run."""

    benchmark_type = "game"

    def __init__(self, workload_id: str, display_name: str, outcomes: List[WindowOutcome],
                 version: Optional[str] = None, unavailable: Optional[dict] = None):
        self.id = workload_id
        self.display_name = display_name
        self._outcomes = list(outcomes)
        self._version = version
        self._unavailable = unavailable or {}

    def version(self) -> Optional[str]:
        return self._version

    def run(self, ctx: RunContext) -> WorkloadResult:
        outcome = self._outcomes.pop(0)
        result = outcome.result
        series = {}
        if outcome.samples:
            from app.telemetry.sampler import TelemetryResult, chart_series, summarize, write_csv
            tel = TelemetryResult(samples=outcome.samples, unavailable=dict(self._unavailable))
            write_csv(tel, Path(ctx.output_dir) / "telemetry.csv")
            if result.status == "completed":
                result.metrics = {**summarize(tel), **result.metrics}
                series.update(chart_series(tel))
        if result.status == "completed" and outcome.frames:
            series["fps"] = ("FPS", fps_over_time(outcome.frames))
        if series:
            result.series = {**series, **(result.series or {})}
        return result


def fps_over_time(frametimes_ms: List[float], step: float = 1.0) -> List[Tuple[float, float]]:
    """(end of each second, frames shown in it per second) from a window's frame times; a last part second is
    left out."""
    out, t, start, count = [], 0.0, 0.0, 0
    for ms in frametimes_ms:
        t += ms / 1000.0
        count += 1
        if t - start >= step - 1e-9:
            out.append((round(t, 3), round(count / (t - start), 2)))
            start, count = t, 0
    return out


def plan_for(capture: GameCapture, spec: GameBenchmarkSpec, version: Optional[str] = None):
    """AutomationRunner plan that stores every recorded window (warmups first, as the runner orders them)."""
    from app.automation.runner import PlanItem
    name = capture.process[0] if capture.process else spec.game_name
    workload = RecordedWindow(workload_id_for(name), f"Game benchmark: {spec.game_name}",
                              capture.windows, version or spec.version, capture.telemetry_unavailable)
    return [PlanItem(workload, repetitions=spec.repetitions, warmup_runs=spec.warmup_runs)]
