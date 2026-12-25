"""Score per watt (plan 3.2, owner 2026-12-08): how much work a part does for the power it draws.

How it is measured (researched 2026-12-08, vault Log):
- Each measured run on its own: its score and the average power of the tested part over that same run (the
  telemetry already kept per run, over the measured seconds when the test says which); then the middle of the runs,
  as the score itself. Warm-ups are left out.
- A score (points, FPS, tokens/s): score / watts ("pts/W"). A time (less is faster, y-cruncher): the energy the run
  took, watts x seconds, in Wh, less is better (energy-to-solution: a fixed piece of work, the honest measure for a
  time; HPC papers report it next to time-to-solution).
- The whole power is used, the power at rest is not taken off (as SPECpower: its ssj_ops/watt counts idle power);
  the power at rest is shown beside it (plan 3.1).
- The tested part's own sensor: CPU package (RAPL / LibreHardwareMonitor) for CPU tests, the graphics card
  (nvidia-smi / amdgpu) for graphics, game and AI tests (the CPU when the graphics card was idle: an AI model run on
  the CPU). Software sensors: about +-5 % (nvidia-smi was found +-5 %, RAPL follows the wall closely but varies
  with the machine), so 3 significant digits at most. The whole PC from a smart plug when there is one.
- No number when it cannot be trusted: no power reading, under 1 W, a run shorter than 10 s (the sensors average
  about 1 s, a plug updates every few seconds) or readings for less than half of the measured runs.
"""
import math
import statistics
from typing import Callable, List, Mapping, Optional

CPU, GPU, PLUG = "tel_cpu_package_power_avg", "tel_gpu0_power_avg", "tel_plug_power_avg"
SKIP = {"stress", "info", "idle", "failed"}         # a load check, text, watts at rest: no work to divide
PART = {"cpu": (CPU, "CPU"), "web": (CPU, "CPU"), "synthetic": (CPU, "CPU"),
        "gpu": (GPU, "graphics card"), "game": (GPU, "graphics card"), "ai": (GPU, "graphics card")}
SECONDS = {"s": 1.0, "sec": 1.0, "seconds": 1.0, "ms": 0.001, "min": 60.0, "minutes": 60.0}
MIN_WATTS = 1.0
MIN_SECONDS = 10.0


def run_value(score, unit: str, watts, seconds=None) -> Optional[float]:
    """One run's efficiency: score per watt, or for a time the energy in Wh; None when it cannot be trusted."""
    if not isinstance(score, (int, float)) or not isinstance(watts, (int, float)) or score <= 0 or watts < MIN_WATTS:
        return None
    u = (unit or "").strip().lower()
    if u in SECONDS:
        took = score * SECONDS[u]
        return None if took < MIN_SECONDS else watts * took / 3600.0
    if isinstance(seconds, (int, float)) and seconds < MIN_SECONDS:
        return None
    return score / watts


def unit_of(unit: str) -> str:
    return "Wh" if (unit or "").strip().lower() in SECONDS else f"{unit}/W" if unit else "per W"


def parts(kind: str, gpu_idle: bool = False) -> List[tuple]:
    """(power key, label) of the tested part, then the whole PC."""
    part = PART.get(kind)
    # a "gpu" test too: Geekbench AI on the built-in graphics leaves the card idle, and the package holds its power
    if part and part[0] == GPU and gpu_idle and kind in ("ai", "gpu"):
        part = (CPU, "CPU")
    return ([part] if part else []) + [(PLUG, "whole PC")]


def efficiency(kind: str, unit: str, runs: List[Mapping], value: Callable[[Mapping, str], Optional[float]],
               gpu_idle: bool = False) -> List[dict]:
    """[{part, value, unit, lower, watts, runs}] for the measured runs that completed with a score."""
    out = []
    if kind in SKIP:
        return out
    for key, label in parts(kind, gpu_idle):
        pairs = [(run_value(r.get("score"), unit, value(r, key), r.get("duration_seconds")), value(r, key))
                 for r in runs]
        good = [(v, w) for v, w in pairs if v is not None]
        if not good or len(good) < math.ceil(len(runs) / 2):
            continue
        out.append({"part": label, "value": statistics.median(v for v, _ in good), "unit": unit_of(unit),
                    "lower": unit_of(unit) == "Wh", "watts": statistics.median(w for _, w in good),
                    "runs": len(good)})
    return out


def text(e: Mapping) -> str:
    """'1,230 pts/W' or '0.105 Wh': at most 3 significant digits (the sensors are about +-5 %)."""
    v = e["value"]
    shown = f"{float(f'{v:.3g}'):,.0f}" if v >= 100 else f"{v:.3g}"
    return f"{shown} {e['unit']}"
