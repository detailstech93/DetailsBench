"""A stress test's own report (plan 4.4, the owner's design 2026-12-07): the verdict first, what held it back,
then every chart on its own line across the page (hover values, click to enlarge, CSS only: no scripts)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import List, Optional

from app.report import esc
from app.trust import short
from app.stress.workload import (JUDGE_MINUTES, NOT_STABLE, NOT_STEADY, STABLE, STABLE_PERCENT, WINDOW_SECONDS, state,
                                 warm_up_seconds)
from app.test_report import _Test, _all_readings, _before, _day, _earlier_means, _experts, _num, _pc

AMBER, STEEL, PAPER, RED = "#FFA51F", "#7FA7C9", "#F2F0EB", "#E5484D"
HOVER_SLOTS = 120
# the parts each stress test loads: their lines in the power, temperature, clock and load charts
PARTS_OF = {"stress_cpu": ("cpu",), "stress_gpu": ("gpu",), "stress_cpu_gpu": ("cpu", "gpu"),
            "stress_system": ("cpu", "gpu"), "stress_memory": ("cpu",), "stress_drive": ("drive",)}
PART_WORD = {"cpu": "CPU", "gpu": "Graphics card"}
DECIMALS = {"GHz": 2, "GB/s": 1}
# (title, unit, [(label, colour, part or "", series key, scale)])
READING_CHARTS = (
    ("Power", "W", [("CPU", AMBER, "cpu", "tel_cpu_package_power", 1), ("GPU", STEEL, "gpu", "tel_gpu0_power", 1),
                    ("Whole PC (plug)", PAPER, "", "tel_plug_power", 1)]),
    ("Temperature", "°C", [("CPU hottest core", AMBER, "cpu", "tel_cpu_temperature_hottest", 1),
                           ("GPU", STEEL, "gpu", "tel_gpu0_temperature", 1),
                           ("Drive", AMBER, "drive", "tel_drive_temperature", 1)]),
    ("Clock", "GHz", [("CPU", AMBER, "cpu", "tel_cpu_core_clock_avg", .001), ("GPU", STEEL, "gpu", "tel_gpu0_sm_clock", .001)]),
    ("Load", "%", [("CPU", AMBER, "cpu", "tel_cpu_load", 1), ("GPU", STEEL, "gpu", "tel_gpu0_load", 1),
                   ("Drive busy", AMBER, "drive", "tel_drive_activity", 1)]),
)


def steadiness(per_second: List[float], window: int = WINDOW_SECONDS) -> tuple:
    """As app/stress/workload.stability judges it: each window after the warm-up against the fastest window before
    it. Returns ([(index of the window's last second, %)], (first, last index, lowest %)) or ([], None)."""
    skip = warm_up_seconds(len(per_second))
    start = skip if len(per_second) >= skip + 2 * window else 0
    line, best, worst = [], 0.0, None
    for i in range(start, len(per_second) - window + 1):
        total = sum(per_second[i:i + window])
        best = max(best, total)
        if best <= 0:
            continue
        pc = min(100.0, 100.0 * total / best)
        line.append((i + window - 1, pc))
        if worst is None or pc < worst[2]:
            worst = (i, i + window - 1, pc)
    return line, worst


def windows(per_second: List[float], window: int = WINDOW_SECONDS) -> list:
    """[(index, average of the window ending there)]."""
    return [(i + window - 1, sum(per_second[i:i + window]) / window) for i in range(len(per_second) - window + 1)]


def _nice(lo: float, hi: float) -> tuple:
    span = hi - lo or 1
    step = next((s for s in (0.5, 1, 2, 5, 10, 20, 25, 50, 100, 200, 500, 1000, 2000, 5000) if span / s <= 5), 10000)
    return (lo // step) * step, -(-hi // step) * step, step


def chart(title: str, unit: str, lines: list, end: float, warm: Optional[float] = None, threshold=None, band=None,
          note: str = "", zero: bool = True) -> str:
    """One chart across the page: lines [(label, colour, [(seconds, value)])]; labels are HTML (readable at any
    width); a hover band per slot with every line's value; a click enlarges it."""
    lines = [(label, col, p) for label, col, p in lines if len(p) >= 2]
    if not lines or end <= 0:
        return ""
    values = [round(v, 6) for _, _, p in lines for _, v in p]
    lo, hi, step = _nice(0 if zero else min(values), max(values + ([threshold] if threshold else [])))
    if hi <= lo:
        hi = lo + step

    def x(t):
        return 1000 * t / end

    def y(v):
        return 300 * (1 - (v - lo) / (hi - lo))

    svg, labels, flag = [], [], ""
    v = lo
    while v <= hi + 1e-9:
        svg.append(f'<line x1="0" x2="1000" y1="{y(v):.1f}" y2="{y(v):.1f}" class="g"/>')
        labels.append(f'<span style="top:{y(v) / 3:.2f}%">{v:g}</span>')
        v += step
    if warm and warm < end:
        svg.append(f'<rect x="0" y="0" width="{x(warm):.1f}" height="300" class="warm"/>')
    if band:
        svg.append(f'<rect x="{x(band[0]):.1f}" y="0" width="{max(x(band[1]) - x(band[0]), 2):.1f}" height="300" class="band"/>')
        flag = f'<span class="low" style="left:{x(band[1]) / 10:.2f}%">lowest {band[2]:.0f} %</span>'
    if threshold:
        svg.append(f'<line x1="0" x2="1000" y1="{y(threshold):.1f}" y2="{y(threshold):.1f}" class="th"/>')
    for _, col, p in lines:
        svg.append(f'<polyline points="{" ".join(f"{x(t):.1f},{y(v):.1f}" for t, v in p)}" style="stroke:{col}"/>')
    dec = DECIMALS.get(unit, 0)
    word = unit if len(unit) <= 4 else "%"
    base = max((p for _, _, p in lines), key=len)
    slots = [t for t, _ in base[::max(1, -(-len(base) // HOVER_SLOTS))]]
    width = 100 / max(len(slots), 1)
    hover = []
    for t in slots:
        vals = "".join(f'<br><em style="color:{col}">{esc(label)}</em> {min(p, key=lambda q: abs(q[0] - t))[1]:.{dec}f} {esc(word)}'
                       for label, col, p in lines)
        hover.append(f'<i style="left:{x(t) / 10 - width / 2:.2f}%;width:{width:.2f}%"><b class="{"l" if x(t) > 600 else "r"}">'
                     f"minute {t / 60:.1f}{vals}</b></i>")
    keys = "".join(f'<span class="key"><i style="background:{col}"></i>{esc(label)} <b>{min(v for _, v in p):.{dec}f} / '
                   f'{sum(v for _, v in p) / len(p):.{dec}f} / {max(v for _, v in p):.{dec}f}</b></span>'
                   for label, col, p in lines)
    minutes = int(end // 60)
    every = 1 if minutes <= 12 else 5 if minutes <= 60 else 15
    ticks = "".join(f'<span style="left:{x(m * 60) / 10:.2f}%">{m}</span>' for m in range(0, minutes + 1, every))
    return (f'<div class="sc" tabindex="0" title="Click to enlarge"><div class="sch"><span class="st">{esc(title)}</span>'
            f'<span class="su">{esc(unit)} · lowest / average / highest</span></div><div class="keys">{keys}</div>'
            f'<div class="plot"><div class="yl">{"".join(labels)}</div>'
            f'<svg viewBox="0 0 1000 300" preserveAspectRatio="none">{"".join(svg)}</svg>'
            f'<div class="xl">{ticks}</div><div class="hb">{"".join(hover)}</div>{flag}</div>'
            + (f'<p class="cn">{esc(note)}</p>' if note else "") + "</div>")


def _points(run: Mapping, key: str, scale: float = 1) -> list:
    pts = ((run.get("series") or {}).get(key) or {}).get("points") or []
    return [(p[0], p[1] * scale) for p in pts if isinstance(p, (list, tuple)) and len(p) == 2
            and _num(p[0]) and _num(p[1])]


def _metric(run: Mapping, key: str):
    v = ((run.get("metrics") or {}).get(key) or {}).get("value")
    return v if _num(v) else None


def _tile(label: str, value: str, note: str, cls: str = "") -> str:
    return (f'<div class="tile {cls}"><div class="k">{esc(label)}</div><div class="v">{esc(value)}</div>'
            f'<div class="k">{esc(note)}</div></div>')


def _header(t: _Test, run: Mapping) -> str:
    minutes = _metric(run, "stress_minutes")
    judged = minutes is None or minutes >= JUDGE_MINUTES
    tiles, why, sub = [], "", ""
    if t.name == "stress_memory":
        errors = int(_metric(run, "memory_errors") or 0)
        verdict, bad = ("FAIL", True) if errors else ("PASS", False)
        why = (f"{errors} wrong words: the RAM gave back something else than was written." if errors else
               f"0 wrong words in {_metric(run, 'memory_passes') or 0:.0f} full passes of "
               f"{_metric(run, 'memory_gb') or 0:.1f} GB.")
        share = _metric(run, "memory_share")
        tiles = [_tile("Result", verdict, f"{errors} wrong words", "badb" if errors else "okb"),
                 _tile("RAM checked", f"{_metric(run, 'memory_gb') or 0:.1f}", f"GB · {share:.0f} % of the RAM" if share else "GB"),
                 _tile("Full passes", f"{_metric(run, 'memory_passes') or 0:.0f}", "each word checked"),
                 _tile("Speed", f"{_metric(run, 'memory_gbps') or 0:.1f}", "GB/s on average")]
    elif t.name == "stress_drive":
        errors = int(_metric(run, "drive_errors") or 0)
        verdict, bad = ("FAIL", True) if errors else ("PASS", False)
        why = (f"{errors} blocks read back wrong." if errors else
               f"0 blocks read back wrong, {_metric(run, 'drive_written_gb') or 0:.0f} GB written and checked.")
        tiles = [_tile("Result", verdict, f"{errors} wrong blocks", "badb" if errors else "okb"),
                 _tile("Speed", f"{_metric(run, 'drive_mbps') or 0:,.0f}", "MB/s on average"),
                 _tile("Test file", f"{_metric(run, 'drive_test_gb') or 0:.0f}", "GB"),
                 _tile("Written", f"{_metric(run, 'drive_written_gb') or 0:.0f}", "GB")]
    else:
        parts, falls, wrong = [], [], 0
        for part in ("cpu", "gpu"):
            score, errors = _metric(run, f"{part}_stability"), _metric(run, f"{part}_errors")
            if score is None and errors is None:
                continue
            wrong += int(errors or 0)
            word = state(score, errors, judged)
            if word == NOT_STEADY:
                falls.append((score, part))
            parts.append(PART_WORD[part])
            tiles.append(_tile(PART_WORD[part], f"{score:.0f}" if score is not None else "-", short(word).lower(),
                               {NOT_STABLE: "badb", NOT_STEADY: "careb", STABLE: "okb"}.get(word, "")))
        ram_errors = _metric(run, "memory_errors")
        if ram_errors is not None:          # the whole system test checks the RAM too
            tiles.append(_tile("RAM", "FAIL" if ram_errors else "PASS", f"{ram_errors:.0f} wrong words",
                               "badb" if ram_errors else "okb"))
        tiles.append(_tile("Wrong answers", f"{wrong}", " and ".join(parts), "badb" if wrong else "okb"))
        bad = bool(wrong or ram_errors)
        verdict = "Not stable" if bad else "Too short" if not judged else "Speed dropped" if falls else "Stable"
        if wrong or ram_errors:
            why = "A wrong answer: the parts gave back something else than they should."
        elif falls:
            score, part = min(falls)
            why = (f"The {PART_WORD[part] if part == 'cpu' else 'graphics card'} fell to {score:.0f} % of its best "
                   f"for 30 seconds; steady needs {STABLE_PERCENT:.0f} %. No wrong answer: this is not a fault.")
        elif judged:
            why = f"Every 30 seconds stayed at {STABLE_PERCENT:.0f} % or more of its best, no wrong answer."
        else:
            why = f"Under {JUDGE_MINUTES} minutes: mostly the warm-up, so not judged."
        sub = f"{' and '.join(parts)}: % of their best, slowest 30 seconds." if parts else ""
    dec = DECIMALS.get(t.unit, 0)
    earlier = " · ".join(f"{e['mean']:,.{dec}f}" for e in _earlier_means(t)[:5])
    before = f'<p class="line sub">Earlier on this PC: {esc(earlier)} {esc(t.unit)}</p>' if earlier else ""
    session = t.export.get("session") or {}
    from app.trust import power, power_html
    plan = next((str(i.get("value")) for i in t.items if i.get("name") == "Power plan"), "")   # as other reports
    when = " · ".join(x for x in (esc(_day(session.get("created_at"))), f"{minutes:.0f} minutes" if minutes else "",
                                  esc(plan), power_html(power(t.export, t.name)["text"])) if x)
    return (f'<div class="card"><p class="title">{esc(t.title)}'
            + (f' <span class="dn">{esc(t.detail)}</span>' if t.detail else "") + "</p>"
            f'<p class="sub">{when} · Session #{esc(session.get("id"))}</p>'
            f'<p class="verdict {"bad" if bad else "care" if verdict == "Speed dropped" else "ok"}">{esc(verdict)}</p><p class="line">{esc(why)}</p>'
            f'<div class="tiles runs">{"".join(tiles)}</div>'
            + (f'<p class="line sub">{esc(sub)}</p>' if sub else "") + before + "</div>")


CLOCKS = {"cpu": ("tel_cpu_core_clock_avg", "tel_cpu_clock_avg"), "gpu": ("tel_gpu0_sm_clock",)}


def _clock_in_the_fall(run: Mapping) -> str:
    """For a part whose speed was not steady: its clock in the slowest 30 seconds beside the fastest before them."""
    out = []
    for part, keys in CLOCKS.items():
        work = _points(run, f"{part}_work")
        _, worst = steadiness([v for _, v in work])
        if state(_metric(run, f"{part}_stability"), 0, (_metric(run, "stress_minutes") or JUDGE_MINUTES)
                 >= JUDGE_MINUTES) != NOT_STEADY or not worst:
            continue
        skip = warm_up_seconds(len(work))
        first = skip if len(work) >= skip + 2 * WINDOW_SECONDS else 0
        best = max((i for i, _ in windows([v for _, v in work]) if first + WINDOW_SECONDS - 1 <= i <= worst[1]),
                   key=lambda i: sum(v for _, v in work[i - WINDOW_SECONDS + 1:i + 1]))
        clock = next((p for p in (_points(run, k, .001) for k in keys) if p), [])

        def mean(last):
            seen = [v for s, v in clock if work[last - WINDOW_SECONDS + 1][0] <= s <= work[last][0]]
            return sum(seen) / len(seen) if seen else None
        slow, fast = mean(worst[1]), mean(best)
        if not slow or not fast:
            text = "its clock is not readable here, so why it slowed is not known."
        elif slow < 0.99 * fast:
            text = f"its clock fell with it, {fast:.2f} to {slow:.2f} GHz."
        else:
            text = f"its clock did not fall ({fast:.2f} and {slow:.2f} GHz), so heat or a power limit is unlikely."
        out.append(f'<p class="held warn"><b>{PART_WORD[part]} in its slowest 30 seconds:</b> {text}</p>')
    return "".join(out)


def _held(t: _Test, run: Mapping) -> str:
    from app.report import _held_back
    parts = {"stress_memory": ["cpu"], "stress_drive": ["drive"]}.get(t.name) or [
        p for p in ("cpu", "gpu") if _metric(run, f"{p}_stability") is not None or _metric(run, f"{p}_errors") is not None]
    held = _held_back((t.export.get("metric_summaries") or {}).get(t.name) or {}, parts)
    held = held.replace("<h4>What held it back</h4>", "")
    held += _clock_in_the_fall(run)
    shared = ('<p class="line sub">Together the parts share the processor and the RAM, and on a laptop one power '
              "limit: one can slow the other.</p>") if t.name in ("stress_cpu_gpu", "stress_system") else ""
    return f'<h2>What held it back</h2><div class="card">{held}{shared}</div>' if held else ""


def _charts(t: _Test, run: Mapping) -> str:
    parts = PARTS_OF.get(t.name, ("cpu", "gpu"))
    out = []
    end = 0.0
    for key in ("tel_cpu_load", "tel_gpu0_load", "cpu_work", "gpu_work", "memory_work", "drive_work"):
        p = _points(run, key)
        end = max(end, p[-1][0] if p else 0)
    for part, colour in (("cpu", AMBER), ("gpu", STEEL)):
        work = _points(run, f"{part}_work")
        if len(work) < 2 * WINDOW_SECONDS:
            continue
        per_second = [v for _, v in work]
        at = [s for s, _ in work]
        warm = at[min(warm_up_seconds(len(per_second)), len(at) - 1)]
        line, worst = steadiness(per_second)
        name = PART_WORD[part]
        band = (at[worst[0]], at[worst[1]], worst[2]) if worst else None
        if line:
            out.append(chart(f"{name} steadiness", "%", [(name, colour, [(at[i], v) for i, v in line])], end, warm,
                             STABLE_PERCENT, band,
                             f"Each 30 seconds against the fastest 30 seconds before them. Above the dashed "
                             f"{STABLE_PERCENT:.0f} % line = steady. Red: its lowest"
                             + (f", minute {band[0] / 60:.1f} to {band[1] / 60:.1f}" if band else "")
                             + ". Grey: the warm-up, not counted."))
        avg = windows(per_second)
        top = max((v for _, v in avg), default=0)
        if top > 0:
            out.append(chart(f"{name} work", "% of its fastest 30 seconds",
                             [(name, colour, [(at[i], 100 * v / top) for i, v in avg])], end, warm,
                             note="100 % = its fastest 30 seconds. Each point: the 30 seconds before it. "
                                  "Grey: the warm-up (its boost at the start), not counted."))
    for key, title in (("memory_work", "RAM speed"), ("drive_work", "Drive speed")):
        work = _points(run, key)
        if len(work) >= 2:
            unit = ((run.get("series") or {}).get(key) or {}).get("unit") or ""
            out.append(chart(title, unit, [(title.split()[0], AMBER, work)], end))
    for title, unit, lines in READING_CHARTS:
        # a processor without per-core clocks (Raspberry Pi) has the one clock
        chosen = [(label, colour, _points(run, key, scale) or (_points(run, "tel_cpu_clock_avg", scale)
                                                               if key == "tel_cpu_core_clock_avg" else [])) for label, colour, part, key, scale in lines
                  if not part or part in parts]
        has_plug = any(label.startswith("Whole PC") and p for label, _, p in chosen)
        out.append(chart(title, unit, chosen, end,
                         note="" if title != "Power" or has_plug else
                         "The whole PC from the plug: not measured in this run (no smart plug set)."))
    out = [c for c in out if c]
    return "<h2>Over time</h2>" + "".join(out) if out else ""


def render_body(t: _Test) -> Optional[str]:
    """The page's body for a stress test with a finished run; None: the general layout (no finished run)."""
    if not t.done:
        return None
    from app.method import section, rows_of
    run = t.done[-1]
    pc = _pc(t).replace("<details open>", "<details>", 1)
    return (_header(t, run) + _held(t, run) + _charts(t, run) + _all_readings(t) + pc + _before(t) + _experts(t)
            + section(rows_of(t))
            + f'<p class="foot">DetailsBench · {esc(t.title)}</p>')


CSS = """
.verdict{font-size:30px;font-weight:600;margin:14px 0 4px}.verdict.bad{color:var(--r)}.verdict.ok{color:var(--s)}.verdict.care{color:var(--a)}
.dn{color:var(--m);font-weight:400}.badb .k:last-child{color:var(--r)}.okb .k:last-child{color:var(--s)}.careb .k:last-child{color:var(--a)}
.held{border-left:3px solid var(--l);padding:2px 10px;margin:8px 0;line-height:1.55}
.held.good{border-color:var(--s)}.held.warn{border-color:var(--a)}.held.bad{border-color:var(--r)}
.sc{background:var(--c);border:1px solid var(--l);border-radius:10px;padding:14px 16px 10px;margin-bottom:12px;cursor:zoom-in}
.sch{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap}.st{font-weight:600}.su{color:var(--m)}
.keys{display:flex;gap:18px;flex-wrap:wrap;margin:6px 0 10px}
.key i{display:inline-block;width:12px;height:3px;border-radius:2px;margin-right:6px;vertical-align:middle}
.key b{font-family:'IBM Plex Mono',monospace;font-weight:500;margin-left:4px}
.plot{position:relative;height:230px;padding:0 0 22px 40px}
.plot svg{width:100%;height:100%;display:block;overflow:visible}
.plot polyline{fill:none;stroke-width:2.2;stroke-linejoin:round;vector-effect:non-scaling-stroke}
.plot .g{stroke:var(--l);vector-effect:non-scaling-stroke}.plot .warm{fill:#fff;opacity:.04}
.plot .band{fill:var(--r);opacity:.16}.plot .th{stroke:var(--p);stroke-dasharray:6 5;opacity:.7;vector-effect:non-scaling-stroke}
.yl{position:absolute;left:0;top:0;bottom:22px;width:34px}
.yl span{position:absolute;right:0;transform:translateY(-50%);color:var(--m);font-family:'IBM Plex Mono',monospace;font-size:12px}
.xl{position:absolute;left:40px;right:0;bottom:0;height:18px}
.xl span{position:absolute;transform:translateX(-50%);color:var(--m);font-family:'IBM Plex Mono',monospace;font-size:12px}
.low{position:absolute;bottom:30px;margin-left:46px;padding:1px 5px;background:var(--c);border-radius:4px;color:var(--r);
font:500 12px 'IBM Plex Mono',monospace;white-space:nowrap;pointer-events:none}
.hb{position:absolute;left:40px;right:0;top:0;bottom:22px}.hb i{position:absolute;top:0;bottom:0;font-style:normal}
.hb i:hover::after{content:"";position:absolute;left:50%;top:0;bottom:0;border-left:1px solid var(--p);opacity:.6}
.hb b{display:none;position:absolute;top:4px;z-index:3;white-space:nowrap;background:var(--g);border:1px solid var(--l);
border-radius:6px;padding:6px 9px;font:500 13px/1.5 'IBM Plex Mono',monospace;color:var(--p)}
.hb b.r{left:100%;margin-left:6px}.hb b.l{right:100%;margin-right:6px}.hb em{font-style:normal}.hb i:hover b{display:block}
.cn{color:var(--m);margin:8px 0 2px;line-height:1.5}
.sc:focus{position:fixed;inset:3vh 3vw;z-index:20;margin:0;cursor:default;outline:none;overflow:auto;
box-shadow:0 0 0 100vmax rgba(0,0,0,.78)}.sc:focus .plot{height:calc(94vh - 190px)}
main:has(.sc:focus) :is(a,summary,.sc):not(:focus){pointer-events:none}
@media(max-width:560px){.plot{height:190px}}
"""
