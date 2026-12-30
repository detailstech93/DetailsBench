"""Each score of a test that gives several is a line of its own in the library's results, with its own verdict (owner
2026-12-25): "Use with care" for runs that differ stays on the score whose runs differ, not on the whole test. Made
when the library is shown; nothing is written to it."""

import re
import statistics
from typing import Dict, List, Mapping, Optional, Tuple

DIFFER = re.compile(r"(?:.+: )?(?:runs differ|average known only to) ±?[\d.]+%")    # app/trust.py's reason for a spread
TOO_BIG = re.compile(r"(\w+) needs [\d.]+ GB, the card has [\d.]+ GB")       # app/trust.py too_big(): one scene
FEW = re.compile(r"(.+): \d+ of \d+ runs gave it")        # app/trust.py: one score that runs did not give
FIRST = ("other programs were using", "a frame limit held")     # said before the spread, as app/trust.py does
STEPS = ("Lowest", "Middle", "Highest")


def split(results: List[Mapping]) -> List[Mapping]:
    """The results, each one of a test with several scores followed by one result per other score."""
    others = [_others(p) for p in results]
    several = {p["test"]["id"] for p, found in zip(results, others) if found}
    out = []
    for p, found in zip(results, others):
        if p["test"]["id"] not in several:
            out.append(p)
            continue
        r, name = p["result"], p["test"].get("name") or p["test"]["id"]
        cv = r.get("cv_percent")
        out.append(dict(p, test=dict(p["test"], name=f"{name}: {_wanted(p)[0][1]}"),
                        result=dict(r, trust=_trust(r, r.get("runs") or 0, cv, cv))))
        out += [_one(p, name, label, unit, numbers) for label, unit, numbers in found]
    return out


def _wanted(p: Mapping) -> list:
    from app.report_set import SCORES
    return next((w for test, w in SCORES if re.fullmatch(test, p["test"]["id"])), [])


def _others(p: Mapping) -> List[Tuple[str, str, dict]]:
    """[(label, unit, its numbers)] of a result's scores besides the main one."""
    r, out = p["result"], []
    metrics = r.get("metrics") or {}
    if not isinstance(r.get("mean"), (int, float)):
        return out
    for pattern, label, *how in _wanted(p)[1:]:
        how = how[0] if how else {}
        for metric in sorted(metrics):
            found, m = re.fullmatch(pattern, metric), metrics[metric]
            if not found or m.get("mixed_units") or not isinstance(m.get("mean"), (int, float)):
                continue
            named = label.format(*(g.capitalize() for g in found.groups()))
            values = (r.get("each") or {}).get(named)
            out.append((named, how.get("unit") or m.get("unit") or "",
                        _known(values) if values else _rebuilt(m, how.get("scale", 1))))
    return out


def _spread(values: List[float]) -> Optional[float]:
    return 100 * statistics.stdev(values) / statistics.mean(values) if len(values) > 1 and sum(values) else None


def _known(values: List[float]) -> dict:
    cv = _spread(values)
    return {"scores": list(values), "runs": len(values), "mean": statistics.mean(values), "min": min(values),
            "max": max(values), "low": cv, "high": cv}


def _rebuilt(m: Mapping, scale: float) -> dict:
    """An older result kept only how many runs, their average, the lowest and the highest. Three runs follow from
    these exactly (not their order); of more only the least and the most they can differ."""
    n, mean, low, high = m.get("count") or 1, m["mean"] * scale, m["min"] * scale, m["max"] * scale
    out = {"runs": n, "mean": mean, "min": low, "max": high}
    if n <= 3:
        values = [mean] if n == 1 else [low, high] if n == 2 else [low, min(max(3 * mean - low - high, low), high), high]
        cv = _spread(values)
        return dict(out, scores=values, low=cv, high=cv, tiles=list(zip(STEPS, values)) if n == 3 else None)
    rest, left = n - 2, n * mean - low - high           # the runs between, and their sum
    near = [low, high] + [left / rest] * rest
    top = min(rest, int((left - rest * low) / (high - low))) if high > low else 0
    far = [low, high] + [high] * top
    if top < rest:
        far += [left - top * high - (rest - top - 1) * low] + [low] * (rest - top - 1)
    return dict(out, scores=[], low=_spread(near), high=_spread(far), tiles=[("Lowest", low), ("Highest", high)])


def _trust(r: Mapping, runs: int, low: Optional[float], high: Optional[float], label: Optional[str] = None) -> str:
    """The whole test's verdict without the other scores' spreads, with this one's own (between low and high %). A scene
    that does not fit on the card counts for the total (no label) and for itself."""
    from app.automation.runner import CV_LIMIT_PERCENT
    from app.trust import uneven
    head, _, said = (r.get("trust") or "").partition(": ")
    reasons = [x for x in r.get("trust_reasons") or said.split("; ") if x and not DIFFER.fullmatch(x)]
    reasons = [x for x in reasons if not label or not TOO_BIG.fullmatch(x) or TOO_BIG.fullmatch(x).group(1) == label]
    reasons = [x for x in reasons if not label or not FEW.fullmatch(x) or FEW.fullmatch(x).group(1) == label]
    own = None
    if r.get("trust_rule"):                 # such a result kept every run of every score
        own = uneven(low, runs, True)
    elif (low or 0) > CV_LIMIT_PERCENT:
        own = f"runs differ {low:.1f}%" + ("" if low == high else " or more")
    elif (high or 0) > CV_LIMIT_PERCENT:
        own = f"runs may differ up to {high:.1f}%"
    if own:
        reasons.insert(sum(x.startswith(FIRST) or bool(TOO_BIG.fullmatch(x)) for x in reasons), own)
    if head != "Run again":
        head = "Use with care" if reasons else head and "Trusted"       # no verdict kept: none made up
    return f"{head}: {'; '.join(reasons)}" if reasons else head


def _one(p: Mapping, name: str, label: str, unit: str, numbers: Dict) -> dict:
    from app.library.package import accuracy
    from app.trust import uneven
    r, test_id, cv = p["result"], f"{p['test']['id']}/{label}", numbers["low"]
    exact = cv == numbers["high"]
    return dict(p, package_id=f"{p['package_id']}/{label}",
                test=dict(p["test"], id=test_id, name=f"{name}: {label}", unit=unit),
                attribution=dict(p["attribution"], test_id=test_id),
                result=dict({k: v for k, v in r.items() if k not in ("efficiency", "public", "work_per_second")},
                            mean=numbers["mean"], min=numbers["min"], max=numbers["max"],
                            median=statistics.median(numbers["scores"]) if numbers["scores"] else None,
                            stdev=statistics.stdev(numbers["scores"]) if len(numbers["scores"]) > 1 else None,
                            cv_percent=cv if exact else None, runs=numbers["runs"], scores=numbers["scores"],
                            tiles=numbers.get("tiles"), noisy=bool(uneven(cv, numbers["runs"], bool(r.get("trust_rule")))),
                            accuracy=accuracy(numbers["runs"], cv if exact else None),
                            trust=_trust(r, numbers["runs"], cv, numbers["high"], label)))
