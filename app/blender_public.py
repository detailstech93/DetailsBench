"""Where a Blender score stands among the public results of the same chip (lab step 3 item 8, owner 2026-12-24).

data/blender_public.json is made by scripts/make_blender_public.py from Blender Open Data (CC0) and comes with the
app; nothing is downloaded or sent. Same chip name, device type, system, CPU threads, Blender version and scenes only.
It is a place among other people's PCs, never a verdict: their power limits and cooling are not known."""

import json
import re
from functools import lru_cache
from html import escape
from pathlib import Path
from typing import Mapping, Optional

FILE = Path(__file__).resolve().parents[1] / "data" / "blender_public.json"
MIN_RESULTS = 20                    # fewer: no range
LOW, HIGH = 20.0, 80.0              # where the yellow part starts and ends on the bar, %


def has_model(chip: str) -> bool:
    """"AMD Radeon(TM) Graphics" is the name of many chips: not compared."""
    return bool(re.search(r"\d", chip))


@lru_cache(maxsize=1)
def table() -> dict:
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _look(chip: str, kind: str, system: str, threads: int, blender: str) -> Optional[dict]:
    """What today's table has for the chip: its count and, when it has one, its range. None: cannot be compared."""
    data = table()
    if not system or not data or blender != data["blender"] or not has_model(chip):
        return None
    system = "Windows" if "Windows" in system else "Linux"
    key = [chip, kind, system, int(threads)]
    row = next((g for g in data["groups"] if g[:4] == key), key + [0])
    return {"kind": "CPU" if kind == "CPU" else "GPU", "system": system, "date": data["date"], "count": row[4],
            **({"low": row[5], "high": row[6]} if len(row) == 7 else {})}


KEPT = re.compile(r"Public results: (\d+) for this (CPU|GPU) on (Windows|Linux), (\d{4}-\d\d-\d\d)"
                  r"(?:, middle 80 % ([\d.]+) to ([\d.]+))?(?:;|$)")


def kept(note) -> Optional[dict]:
    """What the run's note keeps from the table of its day."""
    m = KEPT.search(str(note or ""))
    if not m:
        return None
    return {"kind": m[2], "system": m[3], "date": m[4], "count": int(m[1]),
            **({"low": float(m[5]), "high": float(m[6])} if m[5] else {})}


def find(note: str, system: str) -> Optional[dict]:
    """The public results a run (app/pro/blender_benchmark.run_note) stands among: those of the day it ran, which its
    note keeps, so a report made again says the same; a run from before that: today's table, with its date."""
    from app.pro.blender_benchmark import SCENES
    if kept(note):
        return kept(note)
    said = dict(p.split(": ", 1) for p in str(note or "").split("; ") if ": " in p)
    device = re.fullmatch(r"(.+) \((\w+)\)", said.get("Device", ""))
    if not device or said.get("Scenes") != ", ".join(SCENES):
        return None
    threads = said.get("CPU threads", "") if device[2] == "CPU" else "0"
    return (_look(device[1], device[2], system, int(threads), said.get("Blender", "").split(" ")[0])
            if threads.isdigit() else None)


def with_kept(note: str, system: str) -> str:
    """The note of a run that just ended, with the public results of today's table."""
    f = find(note, system)
    if f is None:
        return note
    middle = f", middle 80 % {f['low']} to {f['high']}" if "low" in f else ""
    return f"{note}; Public results: {f['count']} for this {f['kind']} on {f['system']}, {f['date']}{middle}"


def of(pkg: Mapping) -> Optional[dict]:
    """The public results a library result stands among, with its `word` and place `at`; what it keeps from its own day
    first. An older one keeps no device type: OptiX is what the app takes on every RTX card, HIP and oneAPI are the
    only ones of AMD and Intel."""
    from app.pro.blender_benchmark import SCENES
    from app.report import BLENDER_TESTS
    test, result, attr = pkg.get("test") or {}, pkg.get("result") or {}, pkg.get("attribution") or {}
    score, metrics = result.get("mean"), result.get("metrics") or {}
    if (test.get("id") not in BLENDER_TESTS or not score or str(result.get("trust") or "").startswith("Run again")
            or any(f"samples_per_minute@{s}" not in metrics for s in SCENES)):
        return None
    f = result.get("public")
    if not f:
        chip, threads, kind = str(attr.get("part_name") or ""), "0", "CPU"
        if attr.get("part") == "cpu":
            chip = re.sub(r" with Radeon.*", "", chip)          # Blender leaves it out of the name
            threads = (re.search(r":\d+c(\d+)t$", str(attr.get("part_key") or "")) or ["", ""])[1]
        else:
            kind = next((k for word, k in (("RTX", "OPTIX"), ("AMD", "HIP"), ("Intel", "ONEAPI")) if word in chip), "")
        if not threads or not kind:
            return None
        f = _look(chip, kind, str(((pkg.get("pc") or {}).get("os") or {}).get("name") or ""), int(threads),
                  str(test.get("version") or ""))
    if not f or "low" not in f:
        return f
    word, at = place(score, f["low"], f["high"])
    return {**f, "word": word, "at": at}


def said(f: Mapping) -> str:
    """"typical among 75 public results (387 to 601)", or why there is no range."""
    if "low" in f:
        return f"{f['word']} among {f['count']} public results ({f['low']:,.0f} to {f['high']:,.0f})"
    return f"no public range: {no_range(f)}"


def no_range(f: Mapping) -> str:
    where = f"for this {'CPU' if f['kind'] == 'CPU' else 'graphics card'} on {f['system']}"
    return (f"{f['count'] or 'no'} public result{'' if f['count'] == 1 else 's'} {where}, {MIN_RESULTS} are needed"
            if f["count"] < MIN_RESULTS else
            f"more than half of the {f['count']} public results {where} are from one setup")


def place(score: float, low: float, high: float) -> tuple:
    """(word, where on the bar in %). The bar is to scale; a result beyond its end stands at the end."""
    word = "low" if score < low else "high" if score > high else "typical"
    at = LOW + (score - low) / (high - low) * (HIGH - LOW)
    return word, min(98.0, max(2.0, at))


def section(score, note: str, system: str) -> str:
    f = find(note, system) if score is not None else None
    if f is None:
        return ""
    count, where = f["count"], f"for this {'CPU' if f['kind'] == 'CPU' else 'graphics card'} on {f['system']}"
    if "low" not in f:
        body = f'<p class="line sub">No range: {no_range(f)}.</p>'
    else:
        low, high = f["low"], f["high"]
        word, at = place(score, low, high)
        body = (f'<div class="pub" role="img" aria-label="{score:,.0f} is {word}: the middle 80 % of public results is '
                f'{low:,.0f} to {high:,.0f}"><div class="pubtop"><span class="pubsay" style="left:{at:.1f}%;'
                f'transform:translateX(-{at:.1f}%)">{score:,.0f} is {word}</span></div>'
                f'<div class="pubbar"><i class="lo"></i><i class="mid"></i><i class="hi"></i>'
                f'<b style="left:{at:.1f}%"></b></div>'
                f'<div class="pubends"><span style="left:{LOW:.0f}%">{low:,.0f}</span>'
                f'<span style="left:{HIGH:.0f}%">{high:,.0f}</span></div></div>'
                f'<p class="line sub">Yellow: the middle 80 % of {count} public results {where}.</p>'
                '<p class="line sub">One setup counts once a day. Their power limits and cooling are not known.</p>')
    return ('<h2>Among public results</h2><div class="card">' + body
            + f'<p class="line sub">Blender Open Data, {escape(f["date"])}.</p></div>')


STYLE = """
.pub{padding:4px 0 2px}.pubtop,.pubbar,.pubends{position:relative}.pubtop{height:34px}
.pubsay{position:absolute;top:0;background:var(--s);color:var(--g);border-radius:999px;padding:3px 12px;font-size:14px;
font-weight:600;white-space:nowrap}
.pubbar{display:flex;gap:2px;height:4px}.pubbar i{border-radius:2px}.pubbar .lo,.pubbar .hi{width:20%}
.pubbar .mid{width:60%;background:#FDD663}.pubbar .lo{background:var(--r)}.pubbar .hi{background:#81C995}
.pubbar b{position:absolute;top:50%;width:14px;height:14px;margin:-7px 0 0 -7px;border-radius:50%;background:var(--c);
border:3px solid var(--s)}
.pubends{height:20px;margin-top:8px;font:13px "IBM Plex Mono",Consolas,monospace;color:var(--m)}
.pubends span{position:absolute;transform:translateX(-50%)}
"""
