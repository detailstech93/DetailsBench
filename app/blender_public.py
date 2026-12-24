"""Where a Blender score stands among the public results of the same chip (lab step 3 item 8, owner 2026-12-24).

data/blender_public.json is made by scripts/make_blender_public.py from Blender Open Data (CC0) and comes with the
app; nothing is downloaded or sent. Same chip name, device type, system, CPU threads, Blender version and scenes only.
It is a place among other people's PCs, never a verdict: their power limits and cooling are not known."""

import json
import re
from functools import lru_cache
from html import escape
from pathlib import Path
from typing import Optional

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


def find(note: str, system: str) -> Optional[list]:
    """The chip's row for a run's note (app/pro/blender_benchmark.run_note); a count of 0 when the public file does
    not have it; None when the run cannot be compared."""
    from app.pro.blender_benchmark import SCENES
    said = dict(p.split(": ", 1) for p in str(note or "").split("; ") if ": " in p)
    device = re.fullmatch(r"(.+) \((\w+)\)", said.get("Device", ""))
    data = table()
    if (not device or not system or not data or said.get("Blender", "").split(" ")[0] != data["blender"]
            or said.get("Scenes") != ", ".join(SCENES) or not has_model(device[1])):
        return None
    threads = said.get("CPU threads", "") if device[2] == "CPU" else "0"
    if not threads.isdigit():
        return None
    key = [device[1], device[2], "Windows" if "Windows" in system else "Linux", int(threads)]
    return next((g for g in data["groups"] if g[:4] == key), key + [0])


def place(score: float, low: float, high: float) -> tuple:
    """(word, where on the bar in %). The bar is to scale; a result beyond its end stands at the end."""
    word = "low" if score < low else "high" if score > high else "typical"
    at = LOW + (score - low) / (high - low) * (HIGH - LOW)
    return word, min(98.0, max(2.0, at))


def section(score, note: str, system: str) -> str:
    row = find(note, system) if score is not None else None
    if row is None:
        return ""
    count, where = row[4], f"for this {'CPU' if row[1] == 'CPU' else 'graphics card'} on {row[2]}"
    if len(row) < 7:
        why = (f"{count or 'No'} public result{'' if count == 1 else 's'} {where}: {MIN_RESULTS} are needed"
               if count < MIN_RESULTS else f"more than half of the {count} public results {where} are from one setup")
        body = f'<p class="line sub">No range: {why}.</p>'
    else:
        low, high = row[5:]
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
            + f'<p class="line sub">Blender Open Data, {escape(table()["date"])}.</p></div>')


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
