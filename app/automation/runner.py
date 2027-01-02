"""Run a plan of workloads in sequence and store every run in the database.

For each plan item: warmup runs first (stored with is_warmup, run_index 0..),
then the measured runs (run_index 1..n), with a cooldown between runs. The
emergency stop (stop_event) ends the current run as "cancelled" and starts no
further run; runs that never started are reported, not stored. A run that
does not complete gets a diagnostic snapshot in its run folder. With a journal
(app/automation/journal.py) the plan can be resumed after a crash: runs already
done are skipped and the interrupted one is stored as failed.

Reliability (ReBench's ideas, owner 2026-10-19), both only when the plan item asks for them (Tests screen plans):
- retries: a measured run that ends "failed" or "timed_out" is stored as it is (never hidden) and then run once
  more with the same run number, its note starting "Retry after a failed try". Not for warmups, "could not start"
  (the program is missing: a second try ends the same), "invalid", "skipped" or "cancelled".
- max_extra_runs: when an item's measured runs are done (at least 3) and the average of any of its scores is not known to
  +-AVERAGE_WITHIN % (app/stats.average_margin), one more measured run is added, again until it is or the extra runs are
  used up. Each one's note says why.

Screen (overnight run, 2026-10-20): the whole run holds keep_awake() (app/automation/awake.py) so the screen does
not go off and lock; a workload with needs_desktop (it draws on the screen or needs its window in front) is not
started while the screen is locked: it is stored as "skipped" with the reason instead of waiting for its timeout.

Long first run (owner, 2026-11-17: MLPerf Llama 3.1 8B on the GEEKOM's Vega 8 was still in its warm-up after 32
min): when a test's first run (its warm-up) takes over LONG_FACTOR times its usual time (data/test_catalog.py
expected_minutes, or this PC's own time when it has one) and its other runs would add over LONG_EXTRA_MINUTES, a line
of several tests keeps one counted run, skips the rest and says why; a single test asks whether to go on (ask_long;
no one to ask, or no answer in 2 min: it goes on) (owner 2026-12-13: nothing waits for a person).

Skip (owner, 2026-10-20): skip_test() ends only the test going on (or, during a pause, the one about to run) and
the plan goes on with the next test. Its run in progress is ended like a stopped one; one row "skipped" says how
far the test got ("Skipped by the user after 2 of 3 runs" / "... before any result"); its other runs are dropped.
"""

import json
import math
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

from app.automation import awake, gpu_alive
from app.automation.diagnostics import write_snapshot
from app.automation.journal import INTERRUPTED_ERROR
from app.frames import game_closed
from app.library.failures import TOO_LONG
from app.automation.workload import RunContext, Workload, WorkloadResult
from app.stats import AVERAGE_WITHIN
from app.trust import HUNG_BEFORE
from data.test_catalog import GROUP_PARTS


@dataclass
class PlanItem:
    workload: Workload
    repetitions: int = 3
    warmup_runs: int = 1
    timeout_seconds: Optional[float] = None    # None: the workload's own default
    settings: Optional[dict] = None            # chosen before the plan (llama-benchy), kept to resume it
    retries: int = 0                           # a failed measured run is run again this many times
    max_extra_runs: int = 0                    # extra measured runs when the scores vary a lot


LONG_FACTOR = 2.0               # a first run over twice the test's usual time is too long for a line of tests
LONG_EXTRA_MINUTES = 30         # ...and only when its other runs would add more than this (owner 2026-12-13)
CV_LIMIT_PERCENT = 3.0          # coefficient of variation above which the scores are called uneven (owner, 2026-11-04)
RETRY_STATUSES = ("failed", "timed_out")
# the memory does not grow by trying again, nor does a model get an MTP head (app/ai/llama_benchy.NO_MTP_HEAD_ERROR)
NO_RETRY_ERRORS = ("could not start", "not enough memory", "The model has no MTP head")
# the test's other runs would say the same, the warm-up's too (Olares One 2026-12-23: Cyberpunk 2077 was tried 7 times
# with a resolution it cannot have, and in a Remote Desktop session)
SAME_EVERY_RUN = ("not enough memory", "settings not set", "settings not written", "Remote Desktop session",
                  "the graphics driver refused", "PassMark 11 gives no 3D Graphics Mark",
                  "Geekbench stood still or is too slow", "PassMark PerformanceTest 12 is already open",
                  "PassMark PerformanceTest 12 found no NPU",
                  "Geekbench stopped with an internal error: failed to find suitable memory type",
                  "Geekbench stopped with an internal error: Optimizer: No local sizes available")


# errors that say the program crashed although it ended normally (LM Studio's engine dies, its server answers)
CRASH_ERRORS = ("LM Studio's engine crashed",)


def crashed(result: WorkloadResult) -> bool:
    """The program was killed by a signal (exit code -11: SIGSEGV). Radxa Dragon Q8B, 2026-10-21: vkmark crashed
    twice and the board went off 2 s into its third start; a crash is never run again."""
    return result.status == "failed" and ((isinstance(result.exit_code, int) and result.exit_code < 0)
                                          or str(result.error or "").startswith(CRASH_ERRORS))


HANG_MARKS = ("GPU Hang", "GPU hang", "ring gfx", "GPU reset", "GPU Recovery Failed", "context is lost",
              "hard recovery")
GPU_NOT_RUN = "not run: the graphics card stopped answering in"
GPU_FREE_TYPES = ("cpu", "storage")         # tests that do not draw or compute on the graphics card
GPU_BACK = "After it: the graphics card works again"
GPU_GONE = "After it: the graphics card did not come back, restart the PC"
GPU_UNKNOWN = "After it: whether the graphics card works could not be checked, restart the PC"


def needs_card(workload) -> bool:
    """A stress test of the processor, the memory or the drive never touches the card (owner 2027-01-02, GEEKOM)."""
    uses = getattr(workload, "uses_card", None)
    return workload.benchmark_type not in GPU_FREE_TYPES if uses is None else uses


def gpu_hung(result: WorkloadResult) -> bool:
    """The graphics card stopped answering (BC-250, 2026-12-15: ROCm's OpenCL in Geekbench gave "HW Exception by GPU
    node-1 ... reason :GPU Hang" and the kernel could not bring the card back until a restart). Whether it came back
    is asked after each hang (gpu_alive)."""
    texts = [str(result.error or "")]
    for path in (result.stderr_path, result.stdout_path):
        try:
            with open(path, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 16384))
                texts.append(f.read().decode("utf-8", errors="replace"))
        except (OSError, TypeError):
            continue
    return any(mark in t for t in texts for mark in HANG_MARKS)


def should_retry(result: WorkloadResult) -> bool:
    return (result.status in RETRY_STATUSES and not crashed(result)
            and not any(str(result.error or "").startswith(e) for e in NO_RETRY_ERRORS))


def number_metrics(metrics: Optional[dict]) -> Dict[str, tuple]:
    """{name: (value, unit)} of a run's finite numbers, given as {name: value} or {name: (value, unit)}."""
    out = {}
    for name, value in (metrics or {}).items():
        value, unit = value if isinstance(value, tuple) else (value, None)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            out[name] = (value, unit)
    return out


def least_sure(name: str, results: List[WorkloadResult]) -> Tuple[str, float]:
    """(label, margin %) of the least sure average among a test's results (app/stats.average_margin); 0 under 3 runs."""
    from app.report_set import scores
    from app.stats import average_margin, compute_stats
    runs = [{"status": "completed", "score": r.score, "unit": r.unit,
             "metrics": {k: {"value": v, "unit": u} for k, (v, u) in number_metrics(r.metrics).items()}}
            for r in results]
    found = [(s["label"], s["cv"], len(s["values"])) for s in scores(name, runs)] or \
        [("", compute_stats([r.score for r in results])["cv_percent"], len(results))]
    return max(((label, average_margin(cv, n) or 0.0) for label, cv, n in found), key=lambda x: x[1])


@dataclass
class RunRecord:
    workload_id: str
    run_index: int
    is_warmup: bool
    result: WorkloadResult
    result_id: Optional[int]
    run_dir: Path
    diagnostics: Optional[Path] = None


@dataclass
class RunSummary:
    records: List[RunRecord] = field(default_factory=list)
    not_started: int = 0
    stopped: bool = False


SKIPPED_BY_USER = "Skipped by the user"
NOT_RUN = "not run: an earlier run did not complete"        # it says nothing of why: the run before it does
DROPPED_BY_USER = "Skipped by the user before it started (taken out of the line)"


class _RunStop:
    """A run's stop: the emergency stop or a skip of its test (workloads only call is_set() and wait())."""

    def __init__(self, stop: threading.Event, skip: threading.Event):
        self.stop, self.skip = stop, skip

    def is_set(self) -> bool:
        return self.stop.is_set() or self.skip.is_set()

    def wait(self, timeout: Optional[float] = None) -> bool:
        end = None if timeout is None else time.monotonic() + max(0.0, timeout)
        while not self.is_set():
            left = 0.2 if end is None else min(0.2, end - time.monotonic())
            if left <= 0:
                return False
            self.stop.wait(left)
        return True

    def set(self):
        self.stop.set()


REST_SECONDS = 120      # measured 2027-01-02: after 30 and 60 s a GEEKOM A5 was still 3 and 1.2 % slower than after 120


def rests_before(wl) -> bool:
    """The tests filed under the processor, the browser's too; never the app's own check."""
    return GROUP_PARTS.get(wl.benchmark_type) == "cpu" and not wl.is_test


class AutomationRunner:
    def __init__(self, db, session_id: int, plan: List[PlanItem], output_root: Path,
                 cooldown_seconds: float = 0.0, stop_event: Optional[threading.Event] = None,
                 on_progress: Optional[Callable[[str], None]] = None,
                 screenshot: Optional[Callable[[Path], bool]] = None,
                 telemetry: Optional[Callable[[], object]] = None,
                 journal=None, done: Iterable[Tuple[str, int, bool]] = (),
                 interrupted: Optional[Tuple[str, int, bool]] = None, stamp: Optional[str] = None,
                 on_step: Optional[Callable[[int, int, str], None]] = None,
                 screen_locked: Optional[Callable[[], Optional[bool]]] = None,
                 keep_awake: Optional[Callable] = None, cool: Optional[Callable] = None,
                 ask_long: Optional[Callable[[str], bool]] = None, on_test_over: Optional[Callable] = None,
                 card_works: Optional[Callable] = None, rest_seconds: float = 0.0):
        self.db = db
        self.rest_seconds = rest_seconds    # between the last test's end and a processor test's first run
        self._load_ended: Optional[float] = None    # time.monotonic() when the last run ended
        self.on_test_over = on_test_over    # (name, its records, last=, session=): between two tests
        self._told: set = set()
        self.ask_long = ask_long            # a single test whose first run was long: go on? (text) -> bool
        self.cool = cool                    # conditions.cool_down: before each test's first run (trust fix 3b)
        self.screen_locked = screen_locked or awake.screen_locked
        self.keep_awake = keep_awake or awake.keep_awake
        self.on_step = on_step or (lambda done, total, text: None)   # runs finished, runs planned, now doing
        self.session_id = session_id
        self.plan = plan
        self.output_root = Path(output_root)
        self.cooldown_seconds = cooldown_seconds
        self.stop_event = stop_event or threading.Event()
        self.on_progress = on_progress or (lambda message: None)
        self.screenshot = screenshot
        self.telemetry = telemetry          # factory: a new, not started TelemetrySampler per run
        self.journal = journal              # PlanJournal, or None
        self.done = set(done)               # resumed plan: runs stored before the crash
        self.interrupted = interrupted      # resumed plan: the run the crash ended
        self.stamp = stamp                  # resumed plan: the same run folder
        self.skip_event = threading.Event()
        self.dropped: set = set()           # tests taken out of the line before they started (drop)
        self.card_works = card_works or gpu_alive.card_works
        self.gpu_broken: Optional[str] = None   # the test in which the graphics card hung and did not come back
        self.gpu_hung_in: Optional[str] = None  # the test in which it hung, and works again
        self.current_id: Optional[str] = None       # the test going on (or next, during a pause)
        self.skip_target: Optional[str] = None
        self.running_id: Optional[str] = None       # set while the plan runs (current_id stays after it)
        self._live: Tuple[list, int, Optional["RunSummary"]] = ([], -1, None)
        self._queue_lock = threading.Lock()
        self._queued: List[PlanItem] = []           # Queue next: added while the plan runs, taken before each run
        self.queued_ids: List[str] = []             # every test queued so (for its "In line" dot)
        self._closed = False                        # the plan has ended: nothing more can be queued

    def order(self) -> List[str]:
        """The tests' places in the run (owner 2026-12-02: a number in each dot): the plan, then the line."""
        with self._queue_lock:
            waiting = [p.workload.id for p in self._queued]
        ids = [p.workload.id for p in self.plan]
        return ids + [w for w in waiting if w not in ids]

    def marks(self) -> Dict[str, str]:
        """Each test the plan has reached, for the dot on the Tests screen (owner, 2026-10-22): "running" (the test
        going on, or next during a pause), then "ok" (it has a score), "failed" (no score) or "skipped". Tests not
        reached yet, or still to come, are left out."""
        schedule, position, summary = self._live
        if summary is None:
            return {}
        records, later = list(summary.records), list(schedule[position + 1:])
        out = {}
        with self._queue_lock:
            waiting = [p.workload.id for p in self._queued]
        for wid in waiting:
            out[wid] = "queued"
        for item in self.plan:
            wid = item.workload.id
            if wid in self.dropped and not any(r.workload_id == wid for r in records):
                out[wid] = "skipped"                # taken out of the line: it will not run
                continue
            if wid == self.running_id:
                out[wid] = "running"
                continue
            if wid in self.queued_ids and self.running_id is not None and not any(
                    r.workload_id == wid for r in records):
                out[wid] = "queued"                 # queued and taken into the plan, not started yet
                continue
            if any(s[0].workload.id == wid for s in later) and self.running_id is not None:
                if not any(r.workload_id == wid for r in records):
                    out[wid] = "queued"             # still to come: in line, it can be skipped (2026-10-24)
                continue
            rows = [r for r in records if r.workload_id == wid]
            if not rows:
                continue
            if any(r.result.status == "completed" and r.result.score is not None for r in rows if not r.is_warmup):
                out[wid] = "ok"
            elif all(r.result.status == "skipped" for r in rows):
                out[wid] = "skipped"
            else:
                out[wid] = "failed"
        return out

    def stop(self):
        self.stop_event.set()

    def queue(self, items: List[PlanItem]) -> Tuple[List[PlanItem], Dict[str, str]]:
        """Queue next (owner, 2026-10-23): tests added while the plan runs, run after the ones planned, in the same
        session. (queued items, {workload id: why not queued}): a test already in this run is not added twice; once
        the plan has ended or is stopping nothing is."""
        refused: Dict[str, str] = {}
        taken: List[PlanItem] = []
        with self._queue_lock:
            if self._closed or self.stop_event.is_set():
                return [], {p.workload.id: "the run has ended" for p in items}
            have = {p.workload.id for p in self.plan} | {p.workload.id for p in self._queued}
            for item in items:
                if item.workload.id in have:
                    refused[item.workload.id] = "already in this run"
                    continue
                have.add(item.workload.id)
                taken.append(item)
            self._queued += taken
            self.queued_ids += [p.workload.id for p in taken]
        return taken, refused

    def undrop(self, wid: str) -> bool:
        """Queue next on a test taken out of the line that the run has not reached yet: it is back in its place
        (owner, 2026-10-24: skipped by mistake, it could not be run again). False when it was not."""
        with self._queue_lock:
            if self._closed or self.stop_event.is_set() or wid not in self.dropped:
                return False
            _, _, summary = self._live
            if summary is not None and any(r.workload_id == wid for r in summary.records):
                return False                    # already passed (stored as skipped)
            self.dropped.discard(wid)
        return True

    def drop(self, wid: str) -> Optional[str]:
        """Skip on a test in line (owner, 2026-10-24): it is taken out before it starts and stored as skipped.
        None when it is out, else why not (the test going on has Skip this test)."""
        with self._queue_lock:
            if self._closed or self.stop_event.is_set():
                return "the run has ended"
            waiting = [p for p in self._queued if p.workload.id == wid]
            if waiting:
                self._queued = [p for p in self._queued if p.workload.id != wid]
                self.queued_ids = [q for q in self.queued_ids if q != wid]
                return None                     # never reached the plan: nothing to store
            if wid == self.running_id:
                return "it is running: use Skip this test"
            if not any(p.workload.id == wid for p in self.plan):
                return "not in this run"
            schedule, _, summary = self._live
            if summary is not None and any(r.workload_id == wid for r in summary.records):
                return "it has started: use Skip this test"
            self.dropped.add(wid)
        return None

    def not_run_yet(self, wid: str) -> Tuple[int, int]:
        """(runs, warmups) of this test still to come, in line (queued) or later in the schedule: what the
        progress count loses when it is taken out (owner 2026-12-15: "1 of 5" stayed after the test was skipped)."""
        with self._queue_lock:
            items = [p for p in self._queued if p.workload.id == wid]
            if items:
                return sum(p.repetitions + p.warmup_runs for p in items), sum(p.warmup_runs for p in items)
            live = getattr(self, "_live", None)
            if not live or live[0] is None:
                return 0, 0
            schedule, position, _ = live
            rest = [s for s in schedule[position + 1:] if s[0].workload.id == wid]
        return len(rest), sum(1 for s in rest if s[2])

    def dropped_runs(self) -> int:
        """Runs of tests taken out of the line that the schedule still holds (stored as skipped when reached)."""
        return sum(self.not_run_yet(wid)[0] for wid in list(self.dropped))

    def _take_queued(self, schedule: list) -> None:
        """Move the queued tests into the plan and to the end of the schedule (the run still going on is not
        touched)."""
        with self._queue_lock:
            items, self._queued = self._queued, []
        if not items:
            return
        self.plan += items
        for item in items:
            schedule += [(item, i, True, "") for i in range(item.warmup_runs)]
            schedule += [(item, i, False, "") for i in range(1, item.repetitions + 1)]
            self.on_progress(f"{item.workload.display_name}: added to this run (queued)")
        if self.journal is not None:
            self.journal.add_items(items)

    def skip_test(self) -> Optional[str]:
        """Skip the test going on; the plan goes on with the next one. Its id, or None (nothing going on)."""
        target = self.current_id
        if target is not None and not self.stop_event.is_set():
            self.skip_target = target
            self.skip_event.set()
        return target

    def _skip_note(self, summary: "RunSummary", item: "PlanItem") -> str:
        done = len(self._counted(summary, item.workload.id))
        return (f"{SKIPPED_BY_USER} after {done} of {item.repetitions} runs" if done
                else f"{SKIPPED_BY_USER} before any result")

    def _drop_rest(self, schedule: list, position: int, item, skip: bool = True) -> int:
        """The skipped (or crashed) test's runs still to come are not run (and not run again by a resumed plan);
        returns how many were dropped."""
        rest = [s for s in schedule[position + 1:] if s[0] is item]
        schedule[position + 1:] = [s for s in schedule[position + 1:] if s[0] is not item]
        if self.journal is not None:
            for s in rest:
                self.journal.run_done((item.workload.id, s[1], s[2]))
        if skip:
            self.skip_target = None
            self.skip_event.clear()
        return len(rest)

    def _after_hang(self, wl, result: WorkloadResult, position: int, total: int) -> None:
        """The line goes on when the card came back; the hung test itself is not run again in it."""
        self.on_step(position, total, f"{wl.display_name}: the graphics card hung. Checking if it works again")
        ok, seen = self.card_works(self.stop_event)
        said = GPU_BACK if ok else GPU_GONE if ok is False else GPU_UNKNOWN
        if ok:
            self.gpu_hung_in = wl.display_name
        else:
            self.gpu_broken = wl.display_name
        if result.error:
            result.error += f"; {said}"
        else:
            result.note = "; ".join(p for p in (result.note, said) if p)
        self.on_progress(f"{wl.display_name}: the graphics card stopped answering (GPU hang). {said} ({seen})")

    def _store_skip(self, summary: "RunSummary", item, run_index: int, note: Optional[str] = None) -> str:
        result = WorkloadResult(status="skipped", error=note or self._skip_note(summary, item))
        record = RunRecord(item.workload.id, run_index, False, result, None, None)
        record.result_id = self.db.create_result(
            self.session_id, item.workload.id, item.workload.benchmark_type, None, unit="points",
            benchmark_version=item.workload.version(), is_test=item.workload.is_test, is_manual=False,
            status="skipped", is_warmup=False, run_index=run_index, note=result.error)
        summary.records.append(record)
        self.on_progress(f"{item.workload.display_name}: {result.error}")
        return result.error

    def _too_long(self, summary: "RunSummary", schedule: list, position: int, item, result) -> bool:
        """After a test's first run: True when its other runs are skipped because that run took too long."""
        from data.test_catalog import expected_minutes
        wl = item.workload
        rest = sum(1 for s in schedule[position + 1:] if s[0] is item)
        if (not rest or result.status != "completed" or not result.duration_seconds
                or sum(r.workload_id == wl.id for r in summary.records) != 1):
            return False
        # owner 2026-12-13: this PC's own time when it has one (the catalog's is a fast PC: y-cruncher 1B took 6 min
        # on the StarLite's Intel N, "usual 3"); and only when the other runs would cost over LONG_EXTRA_MINUTES
        try:
            own = self.db.typical_run_seconds().get(wl.id)
        except Exception:
            own = None
        usual = round(own / 60, 1) if own else expected_minutes(wl.id)
        took = result.duration_seconds / 60
        if not usual or took <= LONG_FACTOR * usual or took * rest <= LONG_EXTRA_MINUTES:
            return False
        text = (f"{wl.display_name}: one run took {took:.0f} min, over {LONG_FACTOR:g} times its usual {usual:g} "
                f"min; its other {rest} run(s) would take about {took * rest:.0f} min more")
        if len({i.workload.id for i in self.plan}) == 1:
            go_on = True if self.ask_long is None else self.ask_long(text)
            self.on_progress(text + ("; going on" if go_on else "; skipped"))
            if go_on or self.stop_event.is_set():
                return False
        # owner 2026-12-13: a line keeps one counted run, so the test still has a result; only the runs after it go
        keep = None
        if all(r.is_warmup for r in summary.records if r.workload_id == wl.id):
            keep = next((s for s in schedule[position + 1:] if s[0] is item and not s[2]), None)
        nxt = max([r.run_index for r in summary.records if r.workload_id == wl.id and not r.is_warmup]
                  + ([keep[1]] if keep else []) + [0]) + 1
        if keep is not None:
            schedule.remove(keep)
        self._drop_rest(schedule, position, item, skip=False)
        if keep is not None:
            schedule.insert(position + 1, keep)
            self._store_skip(summary, item, nxt, f"{TOO_LONG[0]}{text[len(wl.display_name) + 2:]}")
            self.on_step(position + 1, len(schedule), f"{wl.display_name}: one counted run, the rest skipped")
            return False
        self._store_skip(summary, item, nxt, f"{TOO_LONG[1]}{text[len(wl.display_name) + 2:]}")
        self.on_step(position + 1, len(schedule), f"{wl.display_name}: skipped, its run was too long")
        return True

    def _store_metrics(self, result_id: int, metrics: dict):
        """Numbers become rows; text metrics are skipped. A metrics problem never changes the stored run."""
        rows = number_metrics(metrics)
        if rows:
            try:
                self.db.save_result_metrics(result_id, rows)
            except Exception as e:
                self.on_progress(f"metrics not stored: {e}")

    def _start_telemetry(self, wl=None):
        factory = self.telemetry
        if factory is None and getattr(wl, "benchmark_type", None) == "ai":
            from app.telemetry import sources       # RAM and GPU memory always, for an AI test
            factory = sources.new_memory_sampler
        own = getattr(wl, "new_sampler", None)      # idle power: only readings that leave the graphics card asleep
        if factory is None and own is None:
            return None
        try:
            sampler = own() if own else factory()
            if getattr(wl, "benchmark_type", None) == "ai" and hasattr(sampler, "sources"):
                from app.telemetry.gpu_programs import ModelMemorySource
                sampler.sources.append(ModelMemorySource())     # the model program's own memory (plan step 3)
            return sampler.start()
        except Exception as e:              # telemetry never blocks a run
            self.on_progress(f"telemetry not started: {e}")
            return None

    def _finish_telemetry(self, sampler, run_dir: Path, window=None) -> dict:
        """Stop sampling; keep telemetry.csv and telemetry.json in the run folder; return summary metrics
        (over the measured window only, when the workload says which seconds were measured)."""
        self._telemetry_series, self._sensor_note = {}, ""
        if sampler is None:
            return {}
        from app.telemetry.sampler import chart_series, summarize, write_csv
        try:
            result = sampler.stop()
            self._sensor_note = "; ".join(filter(None, (getattr(s, "lost", "") for s in
                                                        getattr(sampler, "sources", ()))))
            try:
                self._telemetry_series = chart_series(result)
            except Exception:
                self._telemetry_series = {}
            missing = f"; not available: {', '.join(sorted(result.unavailable))}" if result.unavailable else ""
            self.on_progress(f"telemetry: {len(result.samples)} samples{missing}")
            write_csv(result, run_dir / "telemetry.csv")
            (run_dir / "telemetry.json").write_text(json.dumps(
                {"samples": len(result.samples), "read": getattr(result, "available", {}),
                 "unavailable": result.unavailable,
                 "read_errors": result.errors, "last_error": result.last_error,
                 "summary_window_seconds": list(window) if window else None}, indent=2), encoding="utf-8")
            summary = summarize(result, window) if window else {}
            return summary or summarize(result)
        except Exception as e:
            self.on_progress(f"telemetry not stored: {e}")
            return {}

    def _schedule(self):
        for item in self.plan:
            for i in range(item.warmup_runs):
                yield item, i, True
            for i in range(1, item.repetitions + 1):
                yield item, i, False

    def _store_interrupted(self, summary: RunSummary, stamp: str):
        wid, run_index, is_warmup = self.interrupted
        item = next((p for p in self.plan if p.workload.id == wid), None)
        if item is None:
            return
        result = WorkloadResult(status="failed", error=INTERRUPTED_ERROR)
        run_dir = self.output_root / f"session_{self.session_id}_{stamp}" / f"{wid}_{'w' if is_warmup else 'r'}{run_index}"
        result_id = self.db.create_result(
            self.session_id, wid, item.workload.benchmark_type, None, unit="points",
            benchmark_version=item.workload.version(), is_test=item.workload.is_test, is_manual=False,
            status="failed", is_warmup=is_warmup, run_index=run_index, note=INTERRUPTED_ERROR)
        summary.records.append(RunRecord(wid, run_index, is_warmup, result, result_id, run_dir))
        self.done.add(self.interrupted)
        if self.journal is not None:
            self.journal.run_done(self.interrupted)
        self.on_progress(f"{item.workload.display_name}: {'warmup' if is_warmup else 'run'} {run_index} "
                         f"was interrupted by a crash; stored as failed")

    def run(self) -> RunSummary:
        summary = RunSummary()
        stamp = self.stamp or datetime.now().strftime("%Y%m%d_%H%M%S")
        if self.journal is not None:
            self.journal.begin(self.session_id, stamp, self.plan, self.cooldown_seconds, sorted(self.done))
        if self.interrupted is not None and self.interrupted not in self.done:
            self._store_interrupted(summary, stamp)
        schedule = [s for s in self._schedule() if (s[0].workload.id, s[1], s[2]) not in self.done]
        with self.keep_awake():
            summary = self._run_schedule(summary, schedule, stamp)
        if self.journal is not None:
            self.journal.finish()           # ended normally or stopped by the user: nothing to resume
        return summary

    def _counted(self, summary: RunSummary, wid: str) -> List[WorkloadResult]:
        return [r.result for r in summary.records if r.workload_id == wid and not r.is_warmup
                and r.result.status == "completed" and r.result.score is not None]

    def _run_schedule(self, summary: RunSummary, schedule: list, stamp: str) -> RunSummary:
        schedule = [(item, run_index, is_warmup, "") for item, run_index, is_warmup in schedule]
        retried: Dict[Tuple[str, int], int] = {}
        extra: Dict[str, int] = {}
        position = -1
        try:
            return self._run_loop(summary, schedule, stamp, retried, extra, position)
        finally:
            self.running_id = None              # every dot is solid now
            with self._queue_lock:
                self._closed = True             # stopped or ended: a test queued now is refused, not lost
                self._queued = []

    def _tell_over(self, summary: RunSummary, rest: list) -> None:
        """The tests with no run left are over: told once each, before the next one starts."""
        if self.on_test_over is None or self.stop_event.is_set():
            return
        waiting = {s[0].workload.id for s in rest}
        for wid in dict.fromkeys(r.workload_id for r in summary.records):
            if wid in waiting or wid in self._told:
                continue
            self._told.add(wid)
            name = next((i.workload.display_name for i in self.plan if i.workload.id == wid), wid)
            self.on_test_over(name, [r for r in summary.records if r.workload_id == wid], last=not rest,
                              session=(self.db, self.session_id))

    def _rest(self, stop, wl, earlier, position: int, total: int) -> str:
        """Before a processor test's first run, when another test ran just before it: wait until rest_seconds have
        passed since that one ended. A processor that may draw more power for a short time has used that up after a
        heavy test, and scored 4 % less (measured 2027-01-02, GEEKOM A5; a processor without it scored the same)."""
        if (self._load_ended is None or not rests_before(wl) or self.skip_target == wl.id or wl.id in self.dropped
                or any(s[0].workload.id == wl.id for s in earlier)):
            return ""
        left = self.rest_seconds - (time.monotonic() - self._load_ended)
        if left <= 0:
            return ""
        text = f"Rest of {left:.0f} s, so {wl.display_name} starts like the first test of a line"
        self.on_progress(text)
        self.on_step(position, total, text)
        return "" if stop.wait(left) else f"rested, {self.rest_seconds:g} s after the last test"

    def _run_loop(self, summary, schedule, stamp, retried, extra, position) -> RunSummary:
        while True:
            self._take_queued(schedule)
            self._tell_over(summary, schedule[position + 1:])
            if position + 1 >= len(schedule):
                with self._queue_lock:
                    if not self._queued:
                        self._closed = True         # checked under the lock: a test queued now is not lost
                        break
                continue
            position += 1
            total = len(schedule)
            item, run_index, is_warmup, why = schedule[position]
            if self.stop_event.is_set():
                summary.stopped = True
                summary.not_started = len(schedule) - position
                break
            self.current_id = self.running_id = item.workload.id
            self._live = (schedule, position, summary)
            either = _RunStop(self.stop_event, self.skip_event)
            if self.gpu_broken and needs_card(item.workload):
                # every later test on the card would hang or fail too (BC-250: 4 more tests, 15 min each)
                note = self._store_skip(summary, item, run_index,
                                        f"{GPU_NOT_RUN} {self.gpu_broken} "
                                        "(GPU hang); restart the PC, then run it again")
                self._drop_rest(schedule, position, item, skip=False)
                self.on_step(position + 1, len(schedule), f"{item.workload.display_name}: {note}")
                continue
            if position and self.cooldown_seconds > 0 and self.skip_target != item.workload.id:
                self.on_progress(f"Cooling down {self.cooldown_seconds:g} s")
                self.on_step(position, total, f"Pause {self.cooldown_seconds:g} s before the next run")
                if either.wait(self.cooldown_seconds) and self.stop_event.is_set():
                    summary.stopped = True
                    summary.not_started = len(schedule) - position
                    break
            cooled = ""
            if self.cool is not None and not any(s[0].workload.id == item.workload.id for s in schedule[:position]):
                try:
                    cooled = self.cool(either, lambda text: (self.on_progress(text),
                                                             self.on_step(position, total, text)))
                except Exception as e:      # a wait that fails must never stop a test
                    self.on_progress(f"cooling wait not possible: {e}")
                if self.stop_event.is_set():
                    summary.stopped = True
                    summary.not_started = len(schedule) - position
                    break
            rested = self._rest(either, item.workload, schedule[:position], position, total)
            if self.stop_event.is_set():
                summary.stopped = True
                summary.not_started = len(schedule) - position
                break
            cooled = ", ".join(p for p in (cooled, rested) if p)
            if self.skip_target is not None and not any(s[0].workload.id == self.skip_target
                                                        for s in schedule[position:]):
                self.skip_target = None             # that test was over already: nothing to skip
                self.skip_event.clear()
            if item.workload.id in self.dropped:
                note = self._store_skip(summary, item, run_index, DROPPED_BY_USER)
                self._drop_rest(schedule, position, item, skip=False)
                self.on_step(position + 1, len(schedule), f"{item.workload.display_name}: {note}")
                continue
            if self.skip_target == item.workload.id:
                note = self._store_skip(summary, item, run_index)
                self._drop_rest(schedule, position, item)       # the count shrinks: the bar must not stop short
                self.on_step(position + 1, len(schedule),
                             f"{item.workload.display_name}: run {run_index} skipped ({note})")
                continue
            wl = item.workload
            label = f"{'warmup' if is_warmup else 'run'} {run_index}" + (" (retry)" if why.startswith("Retry") else
                                                                       " (extra)" if why else "")
            # on the screen: this test's own runs (owner 2026-12-23: "run 1 · run 2 of 8" beside the line's count)
            shown_label = label if is_warmup or why and not why.startswith("Retry") else \
                label.replace(f"run {run_index}", f"run {run_index} of {item.repetitions}")
            tries = retried.get((wl.id, run_index), 0)
            run_dir = (self.output_root / f"session_{self.session_id}_{stamp}"
                       / (f"{wl.id}_{'w' if is_warmup else 'r'}{run_index}" + (f"_retry{tries}" if tries else "")))
            run_dir.mkdir(parents=True, exist_ok=True)
            self.on_progress(f"{wl.display_name}: {label} started")
            self.on_step(position, total, f"{wl.display_name}: {shown_label}")
            ctx = RunContext(output_dir=run_dir, timeout_seconds=item.timeout_seconds,
                             stop_event=either, run_index=run_index, is_warmup=is_warmup)
            key = (wl.id, run_index, is_warmup)
            if self.journal is not None:
                self.journal.run_started(key)
            sampler = self._start_telemetry(wl)
            try:
                if getattr(wl, "needs_desktop", False) and self.screen_locked():
                    result = WorkloadResult(status="skipped", error=awake.LOCKED_ERROR)
                else:
                    result = wl.run(ctx)
            except Exception as e:      # a broken workload must not end the whole plan
                result = WorkloadResult(status="failed", error=f"workload raised: {e}")
            if result.status != "skipped":
                self._load_ended = time.monotonic()
            telemetry_metrics = self._finish_telemetry(sampler, run_dir, result.measured_window)
            skipping = self.skip_target == wl.id and not self.stop_event.is_set()
            if skipping and result.status != "completed":     # ended by the skip: one "skipped" row says so
                result = WorkloadResult(status="skipped", error=self._skip_note(summary, item),
                                        duration_seconds=result.duration_seconds, command=result.command,
                                        exit_code=result.exit_code, stdout_path=result.stdout_path,
                                        stderr_path=result.stderr_path)
            closed = result.status == "failed" and game_closed.is_closed(result.error)
            before = next((r.result for r in reversed(summary.records) if r.workload_id == wl.id), None)
            twice = closed and before is not None and game_closed.is_closed(before.error)
            if twice:
                result.error += game_closed.TWICE
            hung = not skipping and gpu_hung(result)
            hung_before = self.gpu_hung_in if needs_card(wl) else None
            if hung:
                self._after_hang(wl, result, position, total)
            record = RunRecord(wl.id, run_index, is_warmup, result, None, run_dir)
            if result.status != "completed" and not skipping:
                record.diagnostics = write_snapshot(
                    run_dir, wl.id, result,
                    {"run_index": run_index, "is_warmup": is_warmup, "timeout": item.timeout_seconds},
                    self.screenshot)
            record.result_id = self.db.create_result(
                self.session_id, wl.id, wl.benchmark_type, result.score, unit=result.unit or "points",
                benchmark_version=wl.version(), is_test=wl.is_test, is_manual=False,
                status=result.status, is_warmup=is_warmup, run_index=run_index,
                note="; ".join(p for p in (why, result.error or result.note, result.error and result.ran_with,
                                            hung_before and f"{HUNG_BEFORE}{hung_before}, and works again",
                                            cooled and f"Before it: {cooled}", self._sensor_note) if p) or None,
                duration_seconds=result.duration_seconds)
            if result.status == "completed" and (result.metrics or telemetry_metrics):
                self._store_metrics(record.result_id, {**telemetry_metrics, **(result.metrics or {})})
            if result.status == "completed" and (result.series or getattr(self, "_telemetry_series", None)):
                try:
                    self.db.save_result_series(record.result_id,
                                               {**getattr(self, "_telemetry_series", {}), **(result.series or {})})
                except Exception as e:
                    self.on_progress(f"charts not stored: {e}")
            if self.journal is not None:
                self.journal.run_done(key)
            summary.records.append(record)
            shown = f"{result.score:g} {result.unit or ''}".strip() if result.score is not None else result.error
            self.on_progress(f"{wl.display_name}: {label} {result.status} ({shown})")
            self.on_step(position + 1, total, f"{wl.display_name}: {shown_label} {result.status} ({shown})")
            if skipping:
                if result.status == "completed" and any(s[0] is item for s in schedule[position + 1:]):
                    nxt = max([r.run_index for r in summary.records if r.workload_id == wl.id
                               and not r.is_warmup] + [0]) + 1
                    self._store_skip(summary, item, nxt)        # it finished just before: the rest is skipped
                self._drop_rest(schedule, position, item)
                self.on_step(position + 1, len(schedule), f"{wl.display_name}: skipped")    # the count shrank
                continue
            if hung:
                self._drop_rest(schedule, position, item, skip=False)
                continue
            if result.status == "skipped" and not skipping and result.error != awake.LOCKED_ERROR:
                # it said why it cannot run here (Blender found no GPU): its other runs would say the same
                self._drop_rest(schedule, position, item, skip=False)
                continue
            if crashed(result) or str(result.error or "").startswith(SAME_EVERY_RUN):
                # the warm-up too: a program that crashes, or a model that does not fit (GEEKOM, 2026-11-17: Phi-4
                # mini ran out of graphics memory in its warm-up, then its runs went on 30 min each), is not started again
                if self._drop_rest(schedule, position, item, skip=False):
                    self.on_progress(f"{wl.display_name}: {'it crashed' if crashed(result) else 'it stopped'} "
                                     f"({result.error}); its other runs are not started")
                    self.on_step(position + 1, len(schedule), f"{wl.display_name}: stopped, not run again")
                continue
            if twice:                           # one crash may be chance, two in a row are not (owner 2026-12-27)
                if self._drop_rest(schedule, position, item, skip=False):
                    self.on_progress(f"{wl.display_name}: {result.error}; its other runs are not started")
                    self.on_step(position + 1, len(schedule), f"{wl.display_name}: stopped, not run again")
                continue
            if is_warmup and result.status == "timed_out" and wl.benchmark_type == "ai":
                # its other runs do the same work, so each would reach the limit too (a game's may not: its first
                # start builds the shaders)
                if self._drop_rest(schedule, position, item, skip=False):
                    self.on_progress(f"{wl.display_name}: too slow on this PC ({result.error}); its other runs are "
                                     "not started")
                    self.on_step(position + 1, len(schedule), f"{wl.display_name}: stopped, too slow on this PC")
                continue
            if self._too_long(summary, schedule, position, item, result):
                continue
            if result.status == "cancelled":
                summary.stopped = True
                summary.not_started = len(schedule) - position - 1
                break
            if (is_warmup and not closed) or self.stop_event.is_set():
                continue
            if should_retry(result) and tries < item.retries:
                retried[(wl.id, run_index)] = tries + 1
                schedule.insert(position + 1, (item, run_index, is_warmup,
                                               f"Retry after a failed try ({result.status}: {result.error or '-'})"))
                self.on_progress(f"{wl.display_name}: {label} {result.status}; it is run once more")
                continue
            if is_warmup:
                continue
            later = any(s[0] is item for s in schedule[position + 1:])
            if not later and extra.get(wl.id, 0) < item.max_extra_runs:
                label, margin = least_sure(wl.id, self._counted(summary, wl.id))
                if margin > AVERAGE_WITHIN:
                    known = f"{label + ': ' if label else ''}average known only to ±{margin:.1f}%"
                    extra[wl.id] = extra.get(wl.id, 0) + 1
                    nxt = max(r.run_index for r in summary.records if r.workload_id == wl.id and not r.is_warmup) + 1
                    schedule.insert(position + 1, (item, nxt, False,
                                                   f"Extra run: {known} (limit ±{AVERAGE_WITHIN:g}%), extra run "
                                                   f"{extra[wl.id]} of {item.max_extra_runs}"))
                    self.on_progress(f"{wl.display_name}: {known}; one more run")
        return summary


def plan_averages(rows: List[dict]) -> Dict[str, dict]:
    """Per benchmark: statistics of the completed measured runs of a session (Database.get_runs rows;
    warm-ups and failures left out). Rows, not the runner's records, so a resumed plan counts the runs
    stored before the crash too."""
    from app.stats import compute_stats
    scores: Dict[str, list] = {}
    units: Dict[str, Optional[str]] = {}
    for row in rows:
        if row["is_warmup"] or row["status"] != "completed" or row["score"] is None:
            continue
        scores.setdefault(row["benchmark_name"], []).append(row["score"])
        units.setdefault(row["benchmark_name"], row["unit"])
    return {wid: {**compute_stats(values), "unit": units[wid]} for wid, values in scores.items()}


def averages_text(averages: Dict[str, dict]) -> str:
    lines = []
    for wid, s in averages.items():
        spread = f", CV {s['cv_percent']:.1f}%" if s.get("cv_percent") is not None else ""
        lines.append(f"{wid}: mean {s['mean']:.6g} {s['unit'] or ''} over {s['count']} run(s){spread}".replace("  ", " "))
    return "\n".join(lines)
