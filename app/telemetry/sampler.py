"""Sample telemetry sources in a background thread while one run executes.

A source has `name`, `available() -> (bool, reason)` and `read() -> {key: (value, unit)}`.
A source that is not available is reported with its reason and never read; a read that
raises is counted as an error for that source and sampling continues. Readings that are
missing are simply absent (never stored as 0). After the run, `summarize` turns the samples
into avg/max metrics per key and `write_csv` keeps every sample in the run folder.
"""

import csv
import math
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

Reading = Dict[str, Tuple[float, str]]
METRIC_PREFIX = "tel_"


@dataclass
class TelemetryResult:
    samples: List[Tuple[float, Reading]] = field(default_factory=list)   # (seconds since start, readings)
    unavailable: Dict[str, str] = field(default_factory=dict)            # source name -> reason
    errors: Dict[str, int] = field(default_factory=dict)                 # source name -> failed reads
    last_error: Dict[str, str] = field(default_factory=dict)
    available: Dict[str, str] = field(default_factory=dict)              # source name -> what it reads
    left_out: Dict[str, str] = field(default_factory=dict)               # key -> why it has no value now


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


class TelemetrySampler:
    def __init__(self, sources: list, interval_seconds: float = 1.0, clock: Callable[[], float] = time.monotonic):
        self.sources = list(sources)
        self.interval = max(0.1, float(interval_seconds))
        self.clock = clock
        self.result = TelemetryResult()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._active = []
        self._started = 0.0

    def start(self):
        for src in self.sources:
            if self._stop.is_set():             # stopped while it was starting
                break
            try:
                ok, reason = src.available()
            except Exception as e:
                ok, reason = False, f"availability check failed: {e}"
            if ok:
                self._active.append(src)
                self.result.available[src.name] = reason
            else:
                self.result.unavailable[src.name] = reason
        self._started = self.clock()
        if self._active:
            thread = threading.Thread(target=self._loop, name="telemetry", daemon=True)
            thread.start()
            self._thread = thread               # once it runs: stop() may come from another thread
        return self

    def sample_once(self):
        reading: Reading = {}
        for src in self._active:
            try:
                for key, (value, unit) in (src.read() or {}).items():
                    if value is None:               # said not to be known (a sleeping card): another's is not its
                        reading.pop(key, None)
                        self.result.left_out[key] = unit
                    elif _finite(value):
                        reading[key] = (float(value), unit)
                        self.result.left_out.pop(key, None)
            except Exception as e:
                self.result.errors[src.name] = self.result.errors.get(src.name, 0) + 1
                self.result.last_error[src.name] = str(e)
        if reading:
            self.result.samples.append((round(self.clock() - self._started, 3), reading))

    def _loop(self):
        while not self._stop.is_set():
            began = self.clock()
            self.sample_once()
            self._stop.wait(max(0.0, self.interval - (self.clock() - began)))

    def stop(self, timeout: float = 15.0) -> TelemetryResult:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout)
        return self.result


def summarize(result: TelemetryResult, window: Optional[Tuple[float, float]] = None) -> Dict[str, Tuple[float, str]]:
    """{tel_<key>_avg / tel_<key>_max: (value, unit)} for every key read at least once (only samples taken
    within window (from, to) seconds, when given)."""
    values: Dict[str, List[float]] = {}
    units: Dict[str, str] = {}
    for t, reading in result.samples:
        if window is not None and not window[0] <= t <= window[1]:
            continue
        for key, (value, unit) in reading.items():
            values.setdefault(key, []).append(value)
            units[key] = unit
    out = {}
    for key, vals in values.items():
        out[f"{METRIC_PREFIX}{key}_avg"] = (sum(vals) / len(vals), units[key])
        out[f"{METRIC_PREFIX}{key}_max"] = (max(vals), units[key])
        settled = vals[LOWEST_SKIP:] if len(vals) >= 6 * LOWEST_SKIP else vals
        out[f"{METRIC_PREFIX}{key}_min"] = (min(settled), units[key])
    steady = _steady_power_share(result, window)
    if steady is not None:
        out[f"{METRIC_PREFIX}cpu_power_steady_share"] = (steady, "%")
    return out


LOWEST_SKIP = 10        # samples: the lowest leaves out the start-up (the load rises over the first seconds)
STEADY_BAND = 0.97      # power within 3 % of its highest


def _steady_power_share(result: TelemetryResult, window) -> Optional[float]:
    """Share (%) of the fully loaded samples (CPU 90 % or more) whose CPU power stayed within 3 % of its highest:
    near 100 % means it sat at a ceiling. Only where the limit itself is not read (Windows); a guess, so the
    report says so (owner 2026-12-02)."""
    busy = [r for t, r in result.samples if (window is None or window[0] <= t <= window[1])
            and "cpu_power_limit" not in r and "cpu_package_power" in r and (r.get("cpu_load") or (0,))[0] >= 90]
    busy = busy[LOWEST_SKIP:] if len(busy) >= 6 * LOWEST_SKIP else busy
    if len(busy) < 30:
        return None
    top = max(r["cpu_package_power"][0] for r in busy)
    return 100.0 * sum(r["cpu_package_power"][0] >= STEADY_BAND * top for r in busy) / len(busy) if top > 0 else None


CHART_KEYS = ("cpu_load", "cpu_temperature_hottest", "cpu_package_power", "cpu_core_clock_avg", "cpu_clock_avg",
              "gpu0_load", "gpu0_temperature", "gpu0_power", "plug_power", "gpu0_sm_clock", "gpu0_vram_used", "ram_used_gib",
              "gpumem0_dedicated", "gpumem0_shared", "gpumem1_dedicated", "gpumem1_shared",
              # the totals: memory charts show the use out of all of it (owner, 2026-10-20)
              "gpu0_vram_total", "ram_total_gib", "gpumem0_dedicated_total", "gpumem1_dedicated_total",
              # what held a part back, second by second (owner 2026-12-02): read over the busy seconds only
              "cpu_at_heat_limit", "cpu_at_power_limit", "cpu_power_limit", "gpu0_limit_power", "gpu0_limit_heat",
              "gpu0_power_limit", "drive_activity", "drive_temperature", "drive_warning_temperature",
              "drive_at_heat_limit", "npu_load")


def chart_series(result: TelemetryResult, keys=CHART_KEYS, max_points: int = 300) -> Dict[str, tuple]:
    """{tel_<key>: (unit, [(t, value)])} for the readings drawn in reports; long runs are thinned to max_points
    (the average of each group of samples, so a short spike is softened, never invented)."""
    out = {}
    for key in keys:
        points, unit = [], None
        for t, reading in result.samples:
            if key in reading and _finite(reading[key][0]):
                points.append((t, float(reading[key][0])))
                unit = reading[key][1]
        if not points:
            continue
        step = max(1, math.ceil(len(points) / max_points))
        if step > 1:
            points = [(sum(p[0] for p in g) / len(g), sum(p[1] for p in g) / len(g))
                      for g in (points[i:i + step] for i in range(0, len(points), step))]
        out[f"tel_{key}"] = (unit, points)
    return out


def write_csv(result: TelemetryResult, path: Path) -> Optional[Path]:
    """One row per sample, one column per key (empty when not read in that sample)."""
    if not result.samples:
        return None
    keys = sorted({k for _, r in result.samples for k in r})
    units = {k: u for _, r in result.samples for k, (_, u) in r.items()}
    path = Path(path)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["seconds"] + [f"{k} [{units[k]}]" if units[k] else k for k in keys])
        for t, r in result.samples:
            w.writerow([t] + [r[k][0] if k in r else "" for k in keys])
    return path
