"""The run's report (Summary.html) when several tests ran in one session (plan 4.4, owner's mock-ups 2026-12-03/04).

Top to bottom: one card (how many tests, when, how long, Trusted / Use with care / Run again / No result, how many
are faster or slower than ever on this PC), "To check" folded (the tests not trusted, grouped by reason), "PC and
conditions" folded, then one folded line per part (CPU, Graphics card...) with its tests inside: each test's name
(its trust colour, the link to its own report), ★ / ▼ when it is outside every earlier session here, its run tiles
(the same tiles as its own report) and one line against this PC. Charts, why and details for experts stay in each
test's own report. Nothing loads or runs (no scripts, no links out), as app/report.py's reports.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Dict, Optional

from app.problem_report import main_reason
from app.report import esc
from app.stats import MIN_RUNS, REAL, difference, difference_text
from app.test_report import (NO_GPU_KINDS, STYLE, _earlier_means, _fonts, _pc, _Test, faster_percent, outside_percent, run_tiles,
                             settings_parts, settings_used, typed_pill)

PARTS = [("cpu", "CPU"), ("gpu", "Graphics card"), ("ai", "AI"), ("storage", "Drive"), ("web", "Web browser"),
         ("game", "Games"), ("stress", "Stress tests"), ("idle", "Power")]
LEVEL = {"trusted": ("ok", "✓ Trusted"), "care": ("care", "Use with care"), "again": ("bad", "Run again"),
         "none": ("bad", "No result")}
CHECK_ORDER = {"stopped": 0, "again": 1, "none": 2, "care": 3}
UP, DOWN = "★", "▼"


def dur(seconds) -> str:
    """Minutes only from 10 min on: the seconds of a long time say nothing."""
    from app.report_set import duration_text
    if not isinstance(seconds, (int, float)) or seconds < 600:
        return duration_text(seconds)
    h, m = divmod(round(seconds / 60), 60)
    return f"{h} h {m} min" if h and m else f"{h} h" if h else f"{m} min"


def against_this_pc(t: _Test) -> tuple:
    """(short text, mark): this result against this PC's earlier sessions. A mark (★ faster / ▼ slower than ever)
    only with 3 or more of them, outside every one, and by more than their own spread explains."""
    level = t.verdict["level"]
    if level == "none" or t.mean is None:
        return "", ""
    if level == "again":
        return "not compared", ""
    if ((t.earlier or {}).get("compare") or {}).get("status") == "not_comparable":
        return "not compared (other conditions)", ""
    means = [e["mean"] for e in _earlier_means(t)]
    if not means:
        return ("no good earlier result" if (t.earlier or {}).get("left_out") else "first time"), ""
    up, down = ("higher", "lower") if t.kind == "stress" else t.words
    if len(means) >= MIN_RUNS:
        pct = outside_percent(t, means)
        if not pct:
            return "normal", ""
        return f"{abs(pct):.1f}% {up if pct > 0 else down} than ever", (UP if pct > 0 else DOWN)
    pct = faster_percent(t.mean, means[0], t.lower)
    if abs(pct) < 1:
        return "same as last", ""
    word = difference_text(((t.earlier or {}).get("compare") or {}).get("difference"))
    return f"{abs(pct):.1f}% {up if pct > 0 else down} than last" + ("" if word == REAL else f" · {word}"), ""


def _name(t: _Test, file: Optional[str], cls: str) -> str:
    text = esc(t.title) + (f' <span class="dn">{esc(t.detail)}</span>' if t.detail else "")
    return f'<a class="tname {cls}" href="{esc(file)}">{text}</a>' if file else f'<span class="tname {cls}">{text}</span>'


def _stopped(t: _Test) -> bool:
    """Its last run was ended by Stop (the runner stores it "cancelled")."""
    return bool(t.measured) and t.measured[-1].get("status") == "cancelled"


def _word(t: _Test) -> tuple:
    """(class, word) of its trust level; a test ended by Stop says so (owner 2026-12-04: as the old report did)."""
    return ("care", "Stopped") if _stopped(t) else LEVEL[t.verdict["level"]]


def _reason(t: _Test) -> str:
    from app.trust import short_reasons
    if _stopped(t):
        return "stopped by you" + (f" after {len(t.done)} run{'s' if len(t.done) > 1 else ''}" if t.done else "")
    if t.outcome.get("skipped"):                # the Skip button: how far it got (owner, 2026-10-20)
        return str(t.outcome["skipped"])
    if t.verdict["level"] == "none":
        return str(t.outcome.get("result") or "").replace("FAILED. Why: ", "").split(": ")[0].split("; ")[0]
    return (short_reasons(t.verdict.get("reasons") or []) or [""])[0]


def _card(t: _Test, file: Optional[str]) -> str:
    level = t.verdict["level"]
    cls = _word(t)[0] + "t"
    text, mark = against_this_pc(t)
    if t.kind == "stress":
        from app.trust import shown
        ok = level == "trusted"
        why = (f'<p class="line {"okt" if ok else "caret"}">{esc(shown(t.verdict["text"]))}'
               + (f" · steadiness {t.mean:.0f}%" if t.unit == "%" and t.mean is not None else "") + "</p>")
    else:
        why = "" if level == "trusted" and not t.outcome.get("skipped") else             f'<p class="line {cls}">{_word(t)[1]}: {esc(_reason(t))}</p>'
    why = (f'<p class="line sub">{esc(t.settings)}</p>' if t.settings else "") + why
    if t.playable:
        word, colour, said = t.playable
        why += f'<p class="line {colour}t"><b>{word}</b>: {esc(said)}</p>'
    result = str(t.outcome.get("result") or "")
    tiles = run_tiles(t) or ("" if _reason(t) in result else f'<p class="line sub">{esc(result)}</p>')
    took = f'took {t.outcome.get("time")}' if t.outcome.get("seconds") else ""
    main = f"{t.scores[0]['label']}: " if t.scores else ""
    end = " · ".join(x for x in (f"{main}{text if main else text[0].upper() + text[1:]} for this PC" if text else "", took) if x)
    end = esc(end[0].upper() + end[1:]) if end else ""
    # PassMark allows publishing one's own results with its name and the version used (its answer, 2026-12-28)
    version = f' <span class="sub">v{esc(t.version)}</span>' if t.version and t.name.startswith(("passmark_", "passmark12_")) else ""
    return (f'<div class="card"><div class="row"><span>{_name(t, file, cls)}{version} {typed_pill(t)}'
            + (f' <span class="mark" title="{esc(text)} on this PC">{mark}</span>' if mark else "") + "</span>"
            f'<span class="line sub">{"" if t.scores else esc(t.unit)}{" · " + t.better if t.lower and t.unit else ""}</span></div>'
            f'{why}{tiles}' + (f'<p class="line sub">{end}</p>' if end else "") + "</div>")


AXES = ("resolution", "preset", "upscaler", "ray_tracing", "frame_gen")
SHORT_SIZE = {"1920×1080": "1080p", "2560×1440": "1440p", "3840×2160": "4K"}


def _said(axis: str, value: str) -> str:
    """A setting's value as it is written in the comparison ("" when off)."""
    if not value:
        return ""
    if axis == "resolution":
        return SHORT_SIZE.get(value, value)
    if axis == "ray_tracing":
        return f"RT {'on' if value == 'On' else value}"
    if axis == "frame_gen":                 # "DLSS x4", as the games write it
        return "Frame generation " + re.sub(r"\bx(\d)\b", r"\1x", value.replace("DLSS ", ""))
    return value


def _setting_changes(ts, shared: set, same_base: bool) -> str:
    """What one setting changed, everything else the same: each value against the setting off, else against the first
    one tested, with the word of the difference (app/stats). Results to run again are left out."""
    from app.test_report import number
    good = [t for t in ts if t.mean is not None and t.verdict["level"] != "again"]
    out = ""
    for axis in ("resolution", "preset", "ray_tracing", "upscaler", "frame_gen"):
        others = [x for x in AXES if x != axis]
        groups: Dict[tuple, dict] = {}
        for t in good:
            groups.setdefault(tuple(t.parts[x] for x in others), {}).setdefault(t.parts[axis], t)
        for by_value in groups.values():
            base = by_value.get("") or next(iter(by_value.values()))
            for value, t in by_value.items():
                if t is base:
                    continue
                name = {"ray_tracing": "Ray tracing " + ("on" if value == "On" else value)}.get(axis, _said(axis, value))
                if base.parts[axis]:
                    name = (name if value else {"ray_tracing": "Ray tracing off"}.get(axis, "Off")) + \
                        f" instead of {_said(axis, base.parts[axis])}"
                found = difference([r["score"] for r in base.done], [r["score"] for r in t.done])
                pct = (t.mean / base.mean - 1) * 100 if base.mean else 0
                cls, word = "gsm", difference_text(found).capitalize()
                if found["word"] == REAL:
                    cls, word = "okt" if pct > 0 else "caret", f"{pct:+.{0 if abs(pct) >= 10 else 1}f}%"
                # the settings around it, when this game's results do not all share them
                around = [] if axis == "frame_gen" and same_base else \
                    [_said(x, t.parts[x]) for x in others if x not in shared and t.parts[x]]
                out += (f'<div class="gsf"><span>{esc(name)}</span><span class="gsm">{esc(number(base.mean))} to '
                        f'{esc(number(t.mean))} FPS{esc(", with " + " and ".join(around)) if around else ""}</span>'
                        f'<b class="{cls}">{word}</b></div>')
    return f'<p class="grp">What each setting changed</p>{out}' if out else ""


def several_settings(ts) -> str:
    """One card for a game that ran with several settings in the line (owner 2026-12-16, this look 2026-12-26): each
    setting's result beside the others, then what each setting changed. It stands instead of a card per setting: runs,
    charts and why stay in each setting's own report."""
    from app.report_set import busy_runs
    from app.test_report import _metric_avg, number
    for t in ts:
        t.parts = settings_parts(t)
    shared = {x for x in AXES if len({t.parts[x] for t in ts}) == 1}
    # frame generation apart: most of its frames are not the game's own
    plain, made = [t for t in ts if not t.parts["frame_gen"]], [t for t in ts if t.parts["frame_gen"]]
    label = lambda t, axes=AXES[:4]: " · ".join(
        x for x in (_said(a, t.parts[a]) for a in axes if a != "resolution" or a not in shared) if x) or "Not recorded"
    same_base = len({label(t) for t in made}) == 1
    name = {id(t): label(t) if not t.parts["frame_gen"] else label(t, ("frame_gen",)) if same_base else label(t, AXES)
            for t in ts}
    top = max((t.mean for t in ts if t.mean), default=0)
    plays = {t.playable[0] for t in ts if t.playable}
    one_word = len(plays) == 1 and all(t.playable for t in ts)

    def row(t) -> str:
        cls, word = _word(t)
        low = _metric_avg(t, "low_1pct_fps")
        bar = "gsno" if t.verdict["level"] in ("again", "none") else "gsmade" if t.parts["frame_gen"] else ""
        text, mark = against_this_pc(t)
        said = f'<span class="gsm {t.playable[1]}t">{t.playable[0]}</span>' if t.playable and not one_word else ""
        return (f'<div class="gsr"><span>{esc(name[id(t)])}'
                + (f' <span class="mark" title="{esc(text)} on this PC">{mark}</span>' if mark else "") + said + "</span>"
                + (f'<span class="gsw"><span class="gsb {bar}" style="width:{100 * t.mean / top:.0f}%"></span></span>'
                   if t.mean and top else '<span class="gsw"></span>')
                + f'<b data-k="FPS">{"-" if t.mean is None else esc(number(t.mean))}</b>'
                f'<span class="gsn" data-k="1% low">{"-" if low is None else esc(number(low))}</span>'
                f'<span class="{cls}t">{word.replace("✓ ", "")}</span>'
                + (f'<a class="okt" href="{esc(t.file)}">Report</a>' if t.file else "<span></span>") + "</div>")

    head = ('<div class="gsr gsh"><span>Settings</span><span></span><span class="gsk">FPS</span>'
            '<span class="gsk">1% low</span><span>Result</span><span></span></div>')
    rows = "".join((f'<p class="grp">{title}</p>' if made else "") + head + "".join(map(row, some)) for some, title in (
        (plain, "Without frame generation"),
        (made, "With generated frames" + (f", on {esc(label(made[0]))}" if made and same_base else ""))) if some)
    notes = ""
    for t in ts:
        level, (cls, word) = t.verdict["level"], _word(t)
        if level == "trusted" and not _stopped(t):
            continue
        full = esc(label(t, AXES))
        busy = busy_runs(t.export, t.name)[:1] if level == "again" else []       # which program, in which run
        why = esc("; ".join([_reason(t).rstrip(".")] + busy))
        notes += (f'<p class="gsm gsnote"><b class="{cls}t">{full}</b> '
                  + (f"is not compared: {why}. Run it again." if level == "again" and not _stopped(t) else
                     f"{word[0].lower() + word[1:]}: {why}.") + "</p>")
    good = sum(1 for t in ts if t.verdict["level"] == "trusted")
    kinds = len({settings_used(t) for t in ts})
    about = " · ".join(x for x in (_said("resolution", ts[0].parts["resolution"]) if "resolution" in shared else "",
                                   f"{kinds} settings", f"{good} of {len(ts)} trusted",
                                   f"all {next(iter(plays)).lower()}" if one_word else "") if x)
    return (f'<div class="card gs"><p class="title">{esc(ts[0].title)}</p><p class="gsm">{esc(about)}</p>{rows}'
            f"{_setting_changes(ts, shared, same_base)}{notes}</div>")


def _game_cards(tests) -> str:
    """A card per game; one that ran with several settings has one card for all of them."""
    out, done = "", set()
    for t in tests:
        ts = [x for x in tests if x.name == t.name]
        if len({settings_used(x) for x in ts}) < 2:
            out += _card(t, t.file)
        elif t.name not in done:
            out += several_settings(ts)
        done.add(t.name)
    return out


def _group_word(level: str) -> tuple:
    return ("care", "Stopped") if level == "stopped" else LEVEL[level]


def _marks(up: int, down: int) -> str:
    bits = ([f"<span><i>{UP}</i>{up}</span>"] if up else []) + ([f"<span><i>{DOWN}</i>{down}</span>"] if down else [])
    return f'<span class="marks">{"".join(bits)}</span>' if bits else ""


def render_run_report(export, files: Optional[Dict[str, str]] = None, failed=()) -> str:
    """The run's report; export: one session's, or a list of them (a line of games, each game its own session);
    files: each test's own report file in the same folder by its name, or by (id(its export), its name) in a line
    (its name links there), or None (a History export of
    several tests: no files beside it); failed: tests that stored no run ({"title", "result"}), named under To check."""
    from app import device_name
    from app.method import section, summary_rows
    from app.report_set import one_test, test_outcome, tested_names
    exports = [export] if isinstance(export, Mapping) else list(export)
    export, files = exports[0], files or {}
    tests = []
    for one in exports:
        for name in tested_names(one):
            t = _Test(one_test(one, name))
            t.outcome = test_outcome(one, name)
            t.file = files.get((id(one), name)) or files.get(name)
            tests.append(t)
    names = [t.name for t in tests]
    for t in tests:                     # the same game more than once in the line: each card says its settings
        t.settings = settings_used(t) if t.kind == "game" and names.count(t.name) > 1 else ""
    levels = [t.verdict["level"] for t in tests] + ["none"] * len(failed)
    session = export.get("session") or {}

    # how long: the first run's start to the last run's end (stored in UTC: a difference only)
    stamps = []
    for r in (r for one in exports for r in one.get("runs") or []):
        try:
            start = datetime.fromisoformat(str(r.get("timestamp")))
        except ValueError:
            continue
        stamps.append((start, start + timedelta(seconds=r.get("duration_seconds") or 0)))
    wall = (max(b for _, b in stamps) - min(a for a, _ in stamps)).total_seconds() if stamps else None
    busy = sum(t.outcome.get("seconds") or 0 for t in tests)
    try:
        when = datetime.fromisoformat(str(session.get("created_at"))).strftime("%d %b %Y, %H:%M").lstrip("0")
    except ValueError:
        when = ""
    wall = max(wall or 0, busy)
    took = f"took {dur(wall)}" + (f" (tests {dur(busy)}, rests and cooling {dur(wall - busy)})" if wall - busy >= 60 else "")
    tiles = "".join(f'<div class="tile {cls}tile"><div class="v">{levels.count(level)}</div><div class="k">{word}</div>'
                    f"</div>" for level, (cls, word) in LEVEL.items())
    marks = [against_this_pc(t)[1] for t in tests]
    up, down = marks.count(UP), marks.count(DOWN)
    good, bad = ("better", "worse") if any(t.kind == "idle" for t in tests) else ("faster", "slower")
    changed = (f'<p class="line">{up + down} test{"s" if up + down > 1 else ""} outside this PC&#39;s earlier results: '
               f'<b class="marks"><span><i>{UP}</i>{up} {good} than ever</span><span><i>{DOWN}</i>{down} {bad} than ever</span></b>. '
               f"The mark is next to each test.</p>") if up + down else ""
    stopped = any(_stopped(t) for t in tests)
    head = (f'<div class="card"><p class="title">Run of {len(levels)} tests'
            + (' <span class="caret">· stopped by you</span>' if stopped else "") + "</p>"
            f'<p class="sub">{esc(" · ".join(x for x in (when, took) if x))}</p>'
            f'<div class="tiles four">{tiles}</div>{changed}</div>')

    # to check: the tests not trusted, grouped by reason, Run again first
    groups: Dict[tuple, list] = {}
    for t in tests:
        if t.verdict["level"] != "trusted":
            groups.setdefault(("stopped" if _stopped(t) else t.verdict["level"], _reason(t)), []).append(t)
    for f in failed:                            # a game that stored no run: its name and why
        why = main_reason(str(f.get("result") or "").replace("FAILED: ", "").replace("FAILED. Why: ", ""))
        groups.setdefault(("none", why), []).append(f)
    check = "".join(
        f'<li><span class="{_group_word(level)[0]}t"><b>{_group_word(level)[1]}</b></span> <span class="sub">{esc(reason)}</span><br>'
        + ", ".join(_name(t, t.file, "") if isinstance(t, _Test) else f'<span class="tname">{esc(t.get("title"))}</span>'
                    for t in ts) + "</li>"
        for (level, reason), ts in sorted(groups.items(), key=lambda kv: (CHECK_ORDER.get(kv[0][0], 3), kv[0][1])))
    not_ok = len(levels) - levels.count("trusted")
    check = (f'<details class="check"><summary>To check <span class="r">{not_ok} test{"s" if not_ok > 1 else ""}'
             f'</span></summary><div class="in"><ul class="todo">{check}</ul></div></details>') if check else ""

    # PC and conditions: once, folded; a graphics test's view when there is one (its driver settings shown)
    pc = _pc(next((t for t in tests if t.kind not in NO_GPU_KINDS), tests[0]), tests).replace("<details open>", "<details>", 1) \
        if tests else ""

    parts = []
    known = {k for k, _ in PARTS}
    for kind, label in PARTS + [(None, "Other")]:
        ts = [t for t in tests if (t.kind == kind if kind else t.kind not in known)]
        if not ts:
            continue
        ok = sum(1 for t in ts if t.verdict["level"] == "trusted")
        m = [against_this_pc(t)[1] for t in ts]
        state = f"{ok} of {len(ts)} trusted" + (f" · {len(ts) - ok} to check" if len(ts) > ok else "")
        opened = " open" if kind == "game" and len(ts) == len(tests) else ""   # a line of games: few, open (owner)
        parts.append(f'<details class="part"{opened}><summary>{label}<span class="cnt">{len(ts)}</span>{_marks(m.count(UP), m.count(DOWN))}'
                     f'<span class="r">{state} · {esc(dur(sum(t.outcome.get("seconds") or 0 for t in ts)))}</span></summary>'
                     f'<div class="in">{_game_cards(ts) if kind == "game" else "".join(_card(t, t.file) for t in ts)}'
                     f'</div></details>')

    body = (head + check + pc + "<h2>Tests</h2>" + "".join(parts) + section(summary_rows(tests))
            + '<p class="foot">DetailsBench · open a test for its charts, why and details for experts</p>')
    environment = (export.get("manifest") or {}).get("environment")
    title = device_name.titled(environment, f"Summary - {len(levels)} tests - Session #{session.get('id')}")
    settings_css = SETTINGS if 'class="card gs"' in body else ""
    page = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{esc(title)}</title><style>{_fonts()}{STYLE}{device_name.CSS}{EXTRA}{settings_css}</style></head>"
            f"<body><main>{device_name.header(environment)}{body}</main></body></html>")
    return page.replace("src=", "src&#61;")


EXTRA = """
body{font-size:14px}.card{padding:14px 16px}
.tiles.four{grid-template-columns:repeat(4,1fr);margin-top:14px}.four .tile{text-align:center}.four .tile .v{font-size:26px}
.four .oktile .v{color:var(--s)}.four .caretile .v{color:var(--a)}.four .badtile .v{color:var(--r)}
.okt{color:var(--s)}.caret{color:var(--a)}.badt{color:var(--r)}
.todo{list-style:none;padding:0;margin:0;font-size:14px}.todo li{padding:8px 0;border-top:1px solid var(--l)}
.todo li:first-child{border:0}
details.check{margin-bottom:10px}
details.part .in{padding:0 10px 4px}details.part .card{background:var(--g)}
details.part summary{display:flex;align-items:baseline;gap:10px}details.part summary .r{margin-left:auto}
.cnt{color:var(--m);font-weight:400}
.marks{display:inline-flex;gap:16px;font-weight:600;margin-left:4px}.marks i{font-style:normal;margin-right:5px}
.mark{color:var(--p);margin-left:6px}
.tname{font-size:15px;font-weight:600;text-decoration:none}.tname .dn{color:inherit;opacity:.7}
a.tname:hover{text-decoration:underline}
.tiles.runs{margin-top:10px}
@media (max-width:560px){.tiles.four{grid-template-columns:repeat(2,1fr)}details.part summary{flex-wrap:wrap}}
"""

# a game with several settings: one row each; on a phone the bar goes under the name and the numbers under it
SETTINGS = """
main{max-width:900px}
.gsm{color:var(--m);margin:2px 0 0;font-size:14px}.gsr .gsm{display:block}.gsm.okt{color:var(--s)}.gsm.caret{color:var(--a)}.gsm.badt{color:var(--r)}
.gsnote{margin-top:12px}.gs .title{overflow-wrap:anywhere}
.gs .grp{color:var(--m);font-weight:600;margin:12px 0 6px}
.gsr{display:grid;grid-template-columns:225px 1fr 64px 64px 96px 52px;gap:12px;align-items:center;padding:8px 0;border-top:1px solid var(--l)}
.gsh{border:0;color:var(--m);padding:8px 0 4px}.gsk{text-align:right}.gsr b,.gsn{text-align:right;font-family:"IBM Plex Mono",Consolas,monospace}
.gsb{display:block;height:12px;border-radius:0 4px 4px 0;background:var(--s)}.gsb.gsno{background:var(--m);opacity:.4}
.gsb.gsmade{background:repeating-linear-gradient(45deg,var(--s) 0 5px,transparent 5px 8px);border:1px solid var(--s)}
.gsf{display:grid;grid-template-columns:225px 1fr auto;gap:12px;padding:8px 0;border-top:1px solid var(--l)}.gsf .gsm{margin:0}
.gsf b{text-align:right;font-size:14px}
@media (max-width:640px){.gsh{display:none}.gsr{grid-template-columns:repeat(4,auto);justify-content:space-between;gap:6px 10px}
.gsr>span:first-child,.gsw{grid-column:1/-1}.gsr b,.gsn{text-align:left}
.gsr [data-k]::before{content:attr(data-k) " ";color:var(--m);font:14px "IBM Plex Sans","Segoe UI",sans-serif}
.gsf{grid-template-columns:1fr auto;gap:0 12px}.gsf span.gsm{grid-row:2;grid-column:1/-1}}
"""
