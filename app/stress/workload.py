"""Stress test workloads (Tests screen, group "Stress tests"): CPU, GPU, or both together, for a set number of
minutes (settings.json "stress_minutes", chosen in the run dialog).

Every second the work done is recorded (CPU answers, GPU passes). The score is the stability: the slowest
30-second stretch as a percentage of the fastest one before it (like 3DMark's stress tests, but a slow start that
rises later is not counted). Two findings, kept apart (2026-12-23): a wrong answer from the self-check is an error,
NOT stable (as OCCT and MemTest86: a fault); a stretch under 97 % with every answer right is "speed not steady" (UL's
limit, which it reads as performance not kept up, not as a fault). The run completes either way. Power, temperatures and clocks come from the run's telemetry like every other test.
"""

import re
import time
from typing import Callable, Dict, List, Optional, Tuple

from app.automation.workload import RunContext, Workload, WorkloadResult

MINUTES_KEY = "stress_minutes"
DEFAULT_MINUTES = 10
MINUTE_CHOICES = (1, 5, 10, 20, 30, 60)
WINDOW_SECONDS = 30                                 # like 3DMark's loops: short power swings even out
STABLE_PERCENT = 97.0
STABLE, NOT_STEADY, NOT_STABLE, TOO_SHORT = "stable", "speed not steady", "NOT stable", "too short to judge"
JUDGE_MINUTES = 3                                   # shorter runs are mostly warm-up: no stable / NOT stable
MODES = {
    "cpu": ("stress_cpu", "Stress test: CPU"),
    "gpu": ("stress_gpu", "Stress test: GPU"),
    "both": ("stress_cpu_gpu", "Stress test: CPU + GPU together"),
    "memory": ("stress_memory", "Stress test: memory (RAM)"),
    "drive": ("stress_drive", "Stress test: drive (write, read, check)"),
    "system": ("stress_system", "Stress test: whole system (CPU + RAM + GPU)"),
}


def stress_minutes(data_dir=None) -> int:
    from app.paths import get_data_dir, load_settings
    try:
        value = load_settings(data_dir or get_data_dir())[0].get(MINUTES_KEY, DEFAULT_MINUTES)
    except (OSError, ValueError):
        return DEFAULT_MINUTES
    return value if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= 240 else DEFAULT_MINUTES


def warm_up_seconds(total: int) -> int:
    """Seconds left out of the stability at the start: the parts speed up and (on a laptop) share out the power
    over the first half minute, so a run of 3 minutes or more skips its first minute, a shorter one 10 s."""
    return 60 if total >= 180 else 10


def state(score: Optional[float], errors, judged: bool = True) -> str:
    """The one word for a part, wherever it is shown. A Raspberry Pi 5 read NOT stable at 94 % with no wrong answer,
    its clock at 2400 MHz all along and each part alone at 99 % (owner's, 2026-12-23)."""
    if errors:
        return NOT_STABLE
    if not judged:
        return TOO_SHORT
    return NOT_STEADY if score is not None and round(score) < STABLE_PERCENT else STABLE    # as shown


def run_state(metrics, note: str) -> str:
    """The word for a whole stored run, runs from before 2026-12-23 too (their note says NOT stable for both)."""
    if any(metrics.get(f"{part}_errors") for part in ("cpu", "gpu", "memory", "drive")) \
            or re.search(r"[1-9]\d* (wrong|blocks read back wrong)|\bFAIL\b", note):
        return NOT_STABLE
    if "too short" in note:
        return TOO_SHORT
    return NOT_STEADY if NOT_STABLE in note or NOT_STEADY in note else STABLE


def said(note) -> str:
    """A stored note in today's words."""
    return re.sub(r"NOT stable(: stability \d+ %, 0 wrong)", NOT_STEADY + r"\1", str(note or ""))


def stability(per_second: List[float], window: int = WINDOW_SECONDS, skip: Optional[int] = None) -> Optional[float]:
    """The deepest fall of the per-second work: each window against the fastest window before it, x 100 (the first
    skip seconds are the ramp up). Heat and power limits make the work fall; a slow start that rises later is not a
    fall (owner's laptop 2026-12-03: Windows ran the new worker processes ~40 % slower for their first 5 minutes,
    the same workers started after 5 minutes idle were fast at once; every 10-minute CPU stress read NOT stable)."""
    skip = warm_up_seconds(len(per_second)) if skip is None else skip
    values = per_second[skip:] if len(per_second) >= skip + 2 * window else per_second
    if len(values) < window:
        return None
    sums = [sum(values[i:i + window]) for i in range(0, len(values) - window + 1)]
    best, worst = 0.0, None
    for value in sums:
        best = max(best, value)
        if best > 0:
            worst = min(100.0, 100.0 * value / best) if worst is None else min(worst, 100.0 * value / best)
    return worst


class StressWorkload(Workload):
    benchmark_type = "stress"

    def __init__(self, mode: str, minutes: Optional[Callable[[], int]] = None, cpu_factory=None, gpu_factory=None,
                 clock: Callable[[], float] = time.monotonic, tick: float = 1.0, memory_factory=None,
                 drive_factory=None):
        self.mode = mode
        self.id, self.display_name = MODES[mode]
        self.uses_card = mode in ("gpu", "both", "system")
        self.minutes = minutes or stress_minutes
        self.cpu_factory = cpu_factory
        self.gpu_factory = gpu_factory
        self.memory_factory = memory_factory
        self.drive_factory = drive_factory
        self.clock = clock
        self.tick = tick

    @property
    def timeout_seconds(self) -> float:
        return self.minutes() * 60 + 180            # start-up and stopping on top of the stress time

    verified = True
    progress = None                                 # (fraction, seconds left) while running, for the progress bar
    fixed_counts = (0, 1)                           # no warm-up, one run: the minutes are the test

    def availability(self) -> Tuple[bool, str]:
        from app.stress import cpu, drive, gpu, memory
        checks = {"cpu": [cpu], "gpu": [gpu], "both": [cpu, gpu], "memory": [memory], "drive": [drive],
                  "system": [cpu, memory, gpu]}[self.mode]
        parts = []
        for module in checks:
            ok, why = module.available()
            if not ok:
                return False, why
            parts.append(why)
        return True, f"{self.minutes()} min; " + ", ".join(parts)

    def describe_command(self) -> Optional[str]:
        return f"{self.display_name}, {self.minutes()} minutes (built in: no program is started)"

    def _components(self):
        import os
        from app.stress.cpu import CpuStress
        from app.stress.gpu import GpuStress
        from app.stress.memory import MemoryStress, buffer_bytes
        out = {}
        # whole system (owner 2026-12-02, like AIDA64's): one CPU feeds the GPU, half the rest check the RAM,
        # the other half run the CPU stress
        spare = max(2, (os.cpu_count() or 3) - 1)
        if self.mode == "drive":
            from app.stress.drive import DriveStress
            out["drive"] = (self.drive_factory or DriveStress)()
        if self.mode in ("gpu", "both", "system"):
            # the GPU first: it sizes its passes on a quiet machine, before the CPU stress starts
            out["gpu"] = (self.gpu_factory or GpuStress)()
        if self.mode in ("memory", "system"):
            workers = spare // 2 if self.mode == "system" else None
            # with the CPU and GPU stress beside it, less of the free RAM, so nothing is moved to the disk
            size = int(buffer_bytes() * 0.8) if self.mode == "system" else None
            out["memory"] = (self.memory_factory or (lambda: MemoryStress(workers, size)))()
        if self.mode in ("cpu", "both", "system"):
            workers = {"both": spare, "system": spare - spare // 2}.get(self.mode)
            low = self.mode != "cpu"
            out["cpu"] = (self.cpu_factory or (lambda: CpuStress(workers, low_priority=low)))()
        return out

    def run(self, ctx: RunContext) -> WorkloadResult:
        seconds = self.minutes() * 60
        started = self.clock()
        self.progress = None
        parts = self._components()
        running = {}
        try:
            for name, part in parts.items():
                try:
                    running[name] = part.start()
                except Exception as e:
                    return WorkloadResult("failed", error=f"the {name.upper()} stress could not start: {e}",
                                          duration_seconds=self.clock() - started)
            t0 = self.clock()
            last = {n: p.read() for n, p in running.items()}
            per_second: Dict[str, List[float]] = {n: [] for n in running}
            times: List[float] = []
            status, error = "completed", None
            while self.clock() - t0 < seconds:
                if ctx.stop_event.wait(self.tick):
                    status, error = "cancelled", "stopped by the user"
                    break
                now = self.clock()
                self.progress = (min(1.0, (now - t0) / seconds), max(0.0, seconds - (now - t0)))
                times.append(round(now - started, 1))
                for name, part in running.items():
                    done, errs = part.read()
                    per_second[name].append(float(done - last[name][0]))
                    last[name] = (done, errs)
                dead = [n for n, p in running.items() if not _alive(p)]
                if dead:
                    status = "failed"
                    error = f"the {', '.join(n.upper() for n in dead)} stress stopped by itself after " \
                            f"{now - t0:.0f} s" + _why(running, dead)
                    break
            measured = (t0 - started, self.clock() - started)
        finally:
            self.progress = None
            for part in running.values():
                part.stop()
        duration = self.clock() - started
        if status != "completed":
            return WorkloadResult(status, error=error, duration_seconds=duration)
        metrics, notes, scores = {"stress_minutes": (float(self.minutes()), "min")}, [], []
        if set(running) == {"memory"}:
            return self._memory_result(running["memory"], per_second["memory"], last["memory"], times, metrics,
                                       duration, measured)
        if set(running) == {"drive"}:
            return self._drive_result(running["drive"], per_second["drive"], last["drive"], times, metrics,
                                      duration, measured)
        judged = self.minutes() >= JUDGE_MINUTES
        series = {}
        for name in running:
            if name == "memory":            # in the whole-system test: PASS / FAIL by wrong words, as alone
                found = self._memory_facts(running[name], per_second[name], last[name], times)
                if found is None:
                    continue
                part_metrics, note, part_series, _ = found
                metrics.update(part_metrics)
                series.update(part_series)
                notes.append(note)
                continue
            work = per_second[name]
            errors = last[name][1]
            score = stability(work)
            metrics[f"{name}_errors"] = (float(errors), "count")
            if score is not None:
                metrics[f"{name}_stability"] = (score, "%")
                scores.append(score)
            best = max(work) if work else 0
            series[f"{name}_work"] = ("% of best second", [(t, 100.0 * w / best if best else 0.0)
                                                         for t, w in zip(times, work)])
            verdict = state(score, errors, judged)
            if verdict == TOO_SHORT:
                verdict += f" (run {JUDGE_MINUTES} min or more)"
            notes.append(f"{name.upper()} {verdict}: stability {score:.0f} %, {errors} wrong answers"
                         if score is not None else f"{name.upper()}: too short to judge, {errors} wrong answers")
        if not scores:
            return WorkloadResult("invalid", error="the stress ran too briefly to measure its stability",
                                  duration_seconds=duration)
        return WorkloadResult("completed", score=min(scores), unit="%", metrics=metrics, duration_seconds=duration,
                              note=f"Stress: {self.minutes()} min; " + "; ".join(notes), measured_window=measured,
                              series=series)

    def _memory_result(self, part, work, last, times, metrics, duration, measured) -> WorkloadResult:
        """Like MemTest86 (owner 2026-12-02): PASS with no wrong word, FAIL with any; the score is the speed (GB/s,
        read + write); how steady the speed stayed is information only (other programs and heat change it, not
        the RAM's correctness)."""
        found = self._memory_facts(part, work, last, times)
        if found is None:
            return WorkloadResult("invalid", error="the memory stress ran too briefly to measure",
                                  duration_seconds=duration)
        part_metrics, note, series, speed = found
        metrics.update(part_metrics)
        return WorkloadResult("completed", score=round(speed, 1), unit="GB/s", metrics=metrics,
                              duration_seconds=duration, note=f"Stress: {self.minutes()} min; {note}",
                              measured_window=measured, series=series)

    def _drive_result(self, part, work, last, times, metrics, duration, measured) -> WorkloadResult:
        """Like H2testw / f3 (owner 2026-12-02): PASS with no block read back wrong, FAIL with any; the score is
        the average speed (MB/s, writes and reads); what was written is said, as it wears the drive."""
        errors = last[1]
        measured_work = work[warm_up_seconds(len(work)):] if len(work) > 2 * WINDOW_SECONDS else work
        if not measured_work:
            return WorkloadResult("invalid", error="the drive stress ran too briefly to measure",
                                  duration_seconds=duration)
        speed = sum(measured_work) / len(measured_work)
        size, written = getattr(part, "gigabytes", 0.0), getattr(part, "written", 0) / 1024 ** 3
        metrics.update({"drive_errors": (float(errors), "count"), "drive_mbps": (round(speed), "MB/s"),
                        "drive_test_gb": (round(size, 1), "GB"), "drive_written_gb": (round(written, 1), "GB")})
        note = (f"Stress: {self.minutes()} min; a {size:.0f} GB test file on the app's data drive, {written:.0f} GB "
                f"written; DRIVE {'FAIL' if errors else 'PASS'}: {errors} blocks read back wrong, {speed:.0f} MB/s")
        series = {"drive_work": ("MB/s", [(t, float(w)) for t, w in zip(times, work)])}
        return WorkloadResult("completed", score=round(speed), unit="MB/s", metrics=metrics,
                              duration_seconds=duration, note=note, measured_window=measured, series=series)

    def _memory_facts(self, part, work, last, times):
        """(metrics, note, series, GB/s) of a memory stress part; None when it ran too briefly."""
        per_unit = getattr(part, "gb_per_unit", None) or 0.0
        errors = last[1]
        measured_work = work[warm_up_seconds(len(work)):] if len(work) > 2 * WINDOW_SECONDS else work
        if not measured_work or not per_unit:
            return None
        speed = per_unit * sum(measured_work) / len(measured_work)
        steady = stability(work)
        gigabytes, total = getattr(part, "gigabytes", None), getattr(part, "total_gb", None)
        metrics = {"memory_errors": (float(errors), "count"), "memory_gbps": (round(speed, 1), "GB/s")}
        if gigabytes:
            metrics["memory_gb"] = (round(gigabytes, 1), "GB")
            if total:
                metrics["memory_share"] = (round(100 * gigabytes / total, 1), "%")
        passes = getattr(part, "passes", None)
        if passes is not None:
            metrics["memory_passes"] = (float(passes), "count")
        if steady is not None:
            metrics["memory_steadiness"] = (steady, "%")
        share = f" ({100 * gigabytes / total:.0f} % of {total:.0f} GB)" if gigabytes and total else ""
        note = (f"{gigabytes or 0:.1f} GB of RAM checked{share}; "
                f"MEMORY {'FAIL' if errors else 'PASS'}: {errors} wrong words, {speed:.1f} GB/s"
                + (f", {passes} full passes" if passes is not None else "")
                + (f", speed steadiness {steady:.0f} %" if steady is not None else ""))
        series = {"memory_work": ("GB/s", [(t, w * per_unit) for t, w in zip(times, work)])}
        return metrics, note, series, speed


def _alive(part) -> bool:
    """Every CPU worker process (alive() counts them) or the GPU thread is still running."""
    alive = part.alive()
    if isinstance(alive, int) and not isinstance(alive, bool):
        return alive >= getattr(part, "workers", 1)
    return bool(alive)


def _why(running, dead) -> str:
    reasons = [getattr(running[n], "failure", None) for n in dead]
    reasons = [r for r in reasons if r]
    return f" ({'; '.join(reasons)})" if reasons else " (a crash of the stress is itself a sign of instability)"


def stress_workloads() -> list:
    return [StressWorkload(mode) for mode in MODES]
