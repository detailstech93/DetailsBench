"""Run statistics: mean, median, min/max, sample stdev, CV%.

Only completed, non-warmup, non-test runs with a finite score are counted;
every exclusion is counted by reason. Drafted by the local agent, reviewed.
"""

import math
import statistics
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import Optional


def _is_real_number(value: object) -> bool:
    """Return True for finite int/float values, excluding booleans."""
    if isinstance(value, bool):
        return False
    if not isinstance(value, (int, float)):
        return False
    return math.isfinite(value)


def compute_stats(values: Sequence[float]) -> dict[str, Optional[float]]:
    """Compute descriptive statistics for a sequence of numeric values."""
    count = len(values)

    if count == 0:
        return {
            "count": 0,
            "mean": None,
            "median": None,
            "min": None,
            "max": None,
            "stdev": None,
            "cv_percent": None,
        }

    mean = statistics.mean(values)
    median = statistics.median(values)
    min_value = min(values)
    max_value = max(values)

    if count < 2:
        stdev: Optional[float] = None
        cv_percent: Optional[float] = None
    else:
        stdev = statistics.stdev(values)
        if mean == 0 or stdev is None:
            cv_percent = None
        else:
            cv_percent = stdev / mean * 100

    return {
        "count": count,
        "mean": mean,
        "median": median,
        "min": min_value,
        "max": max_value,
        "stdev": stdev,
        "cv_percent": cv_percent,
    }


def summarize_runs(runs: Sequence[Mapping], include_test: bool = False) -> dict:
    """Summarize included run scores and count exclusion reasons."""
    included_scores: list[float] = []
    manual_included = 0
    real_included = 0

    excluded = {
        "test": 0,
        "warmup": 0,
        "not_completed": 0,
        "missing_score": 0,
    }

    for record in runs:
        if not isinstance(record, Mapping):
            excluded["missing_score"] += 1
            continue

        try:
            is_test = bool(record.get("is_test", False))
            is_warmup = bool(record.get("is_warmup", False))
            status = record.get("status")
            score = record.get("score")
            is_manual = bool(record.get("is_manual", False))

            if is_test and not include_test:
                reason = "test"
            elif is_warmup:
                reason = "warmup"
            elif status != "completed":
                reason = "not_completed"
            elif not _is_real_number(score):
                reason = "missing_score"
            else:
                reason = None
        except Exception:
            reason = "missing_score"

        if reason is not None:
            excluded[reason] += 1
        else:
            included_scores.append(score)
            if is_manual:
                manual_included += 1
            else:
                real_included += 1

    stats = compute_stats(included_scores)

    return {
        "stats": stats,
        "scores": included_scores,
        "included": len(included_scores),
        "excluded": excluded,
        "manual_included": manual_included,
        "real_included": real_included,
        "mixed_sources": manual_included > 0 and real_included > 0,
    }


# ---- Is a difference real? (vault "Plan - is a difference real (2026-12-23)", with its sources) -------------------
# The 95 % interval of the ratio of two averages (Welch, on logarithms) against the smallest gap that matters
# (Kalibera & Jones 2020, section 4.2). A plain test at 5 % called 37 % of this library's repeats of one setup
# different: runs of one session agree more than sessions do.
REAL, CLOSE, UNKNOWN = "real", "too close to call", "not known"
SMALLEST_PERCENT = 1.0      # shortcut: one limit for every test, until each has its own day-to-day spread (lab item 5)
MIN_RUNS = 3


def _t_tail(t: float, df: float) -> float:
    """The two-sided probability of Student's t (the regularized incomplete beta function, continued fraction)."""
    x, a, b = df / (df + t * t), df / 2, 0.5
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x))
    swap = x >= (a + 1) / (a + b + 2)
    if swap:
        a, b, x = b, a, 1 - x
    c, d = 1.0, 1 / (1 - (a + b) * x / (a + 1))
    h = d
    for m in range(1, 400):
        for aa in (m * (b - m) * x / ((a - 1 + 2 * m) * (a + 2 * m)),
                   -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 1 + 2 * m))):
            d = 1 / (1 + aa * d)
            c = 1 + aa / c
            h *= d * c
        if abs(d * c - 1) < 1e-12:
            break
    return 1 - front * h / a if swap else front * h / a


@lru_cache(maxsize=None)
def t_critical(df: float) -> float:
    """The t value a 95 % interval reaches to."""
    lo, hi = 1.9, 13.0          # endless and one degree of freedom
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if _t_tail(mid, df) > 0.05 else (lo, mid)
    return hi


# ---- Is the average sure enough? (vault "Plan - extra runs and the trust rule (2026-12-25)", with its sources) ----
# The 95 % interval of the average, as Georges et al. 2007 and Hoefler & Belli 2015 stop their runs by. The 5 % is this
# app's own choice, not theirs.
AVERAGE_WITHIN = 5.0


def average_margin(cv: Optional[float], runs: int) -> Optional[float]:
    """How far, in % either way, the true average can be from this one (95 %), from the runs' spread; None under 3 runs."""
    return t_critical(runs - 1) * abs(cv) / math.sqrt(runs) if cv is not None and runs >= MIN_RUNS else None


def _logs(values: Optional[Sequence[float]]) -> Optional[list]:
    values = list(values or [])
    return [math.log(v) for v in values] if all(_is_real_number(v) and v > 0 for v in values) else None


def _judged(gap: float, half: float) -> dict:
    low, high, limit = gap - half, gap + half, math.log(1 + SMALLEST_PERCENT / 100)
    return {"word": REAL if low > limit or high < -limit else CLOSE,
            **{k: (math.exp(v) - 1) * 100 for k, v in (("percent", gap), ("low", low), ("high", high))}}


def difference(a: Optional[Sequence[float]], b: Optional[Sequence[float]]) -> dict:
    """b's runs against a's: {word, percent, low, high} (the 95 % interval, in %), or {word: "not known", runs}
    when a side has fewer than 3 runs."""
    la, lb = _logs(a), _logs(b)
    if la is None or lb is None or min(len(la), len(lb)) < MIN_RUNS:
        return {"word": UNKNOWN, "runs": min(len(a or ()), len(b or ()))}
    va, vb = statistics.variance(la) / len(la), statistics.variance(lb) / len(lb)
    df = (va + vb) ** 2 / (va ** 2 / (len(la) - 1) + vb ** 2 / (len(lb) - 1)) if va + vb > 1e-20 else 1.0
    return _judged(statistics.mean(lb) - statistics.mean(la), t_critical(round(df, 2)) * math.sqrt(va + vb))


def against_sessions(now: Optional[Sequence[float]], means: Sequence[float]) -> Optional[dict]:
    """This session's runs against 3 or more earlier sessions' averages, where a session is the repeat; None with
    fewer. Sessions cannot be steadier than this one's own runs allow (three equal ones by luck)."""
    runs, before = _logs(now), _logs(means)
    if not runs or not before or len(before) < MIN_RUNS:
        return None
    k = len(before)
    spread = max(statistics.variance(before), statistics.variance(runs) / len(runs) if len(runs) > 1 else 0.0)
    return _judged(statistics.mean(runs) - statistics.mean(before),
                   t_critical(k - 1) * math.sqrt(spread * (1 + 1 / k)))


def difference_text(d: Optional[Mapping]) -> str:
    """"real", "too close to call" or "not known (1 run)"."""
    d = d or {"word": UNKNOWN}
    runs = d.get("runs")
    return d["word"] + (f" ({runs} run{'s' if runs > 1 else ''})" if runs else "")


def interval_text(d: Optional[Mapping]) -> str:
    return f"{d['low']:+.1f}% to {d['high']:+.1f}%" if d and "low" in d else ""
