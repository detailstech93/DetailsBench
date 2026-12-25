"""The run's report (Summary.html) when several tests ran in one session (plan 4.4, owner's mock-ups 2026-12-03/04).

Top to bottom: one card (how many tests, when, how long, Trusted / Use with care / Run again / No result, how many
are faster or slower than ever on this PC), "To check" folded (the tests not trusted, grouped by reason), "PC and
conditions" folded, then one folded line per part (CPU, Graphics card...) with its tests inside: each test's name
(its trust colour, the link to its own report), ★ / ▼ when it is outside every earlier session here, its run tiles
(the same tiles as its own report) and one line against this PC. Charts, why and details for experts stay in each
test's own report. Nothing loads or runs (no scripts, no links out), as app/report.py's reports.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timedelta
from typing import Dict, Optional

from app.report import esc
from app.stats import MIN_RUNS, REAL, difference, difference_text
from app.test_report import (NO_GPU_KINDS, STYLE, _earlier_means, _fonts, _pc, _Test, faster_percent, outside_percent, run_tiles,
                             settings_used, typed_pill)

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
    if _stopped(t):
        return "stopped by you" + (f" after {len(t.done)} run{'s' if len(t.done) > 1 else ''}" if t.done else "")
    if t.outcome.get("skipped"):                # the Skip button: how far it got (owner, 2026-10-20)
        return str(t.outcome["skipped"])
    if t.verdict["level"] == "none":
        return str(t.outcome.get("result") or "").replace("FAILED. Why: ", "").split(": ")[0].split("; ")[0]
    return str((t.verdict.get("reasons") or [""])[0])


def _card(t: _Test, file: Optional[str]) -> str:
    level = t.verdict["level"]
    cls = _word(t)[0] + "t"
    text, mark = against_this_pc(t)
    if t.kind == "stress":
        ok = level == "trusted"
        why = (f'<p class="line {"okt" if ok else "caret"}">{esc(t.verdict["text"])}'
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
    return (f'<div class="card"><div class="row"><span>{_name(t, file, cls)} {typed_pill(t)}'
            + (f' <span class="mark" title="{esc(text)} on this PC">{mark}</span>' if mark else "") + "</span>"
            f'<span class="line sub">{"" if t.scores else esc(t.unit)}{" · " + t.better if t.lower and t.unit else ""}</span></div>'
            f'{why}{tiles}' + (f'<p class="line sub">{end}</p>' if end else "") + "</div>")


def several_settings(tests) -> str:
    """One game run with several settings in the line (owner 2026-12-16): side by side, each against the first, with
    the word of the difference (app/stats). "" when no game has two."""
    from app.test_report import _metric_avg, number
    out = ""
    for name in dict.fromkeys(t.name for t in tests):
        ts = [t for t in tests if t.name == name]
        if len({settings_used(t) for t in ts}) < 2:
            continue
        first, rows = ts[0], ""
        for t in ts:
            low = _metric_avg(t, "low_1pct_fps")
            if t is first:
                word = "the first"
            elif t.mean is None:
                word = ""
            elif first.mean is None or "again" in (t.verdict["level"], first.verdict["level"]):
                word = "not compared"
            else:
                found = difference([r["score"] for r in first.done], [r["score"] for r in t.done])
                word = f"{(t.mean / first.mean - 1) * 100:+.1f}%" + (
                    "" if found["word"] == REAL else f" · {difference_text(found)}")
            rows += (f"<tr><td>{esc(settings_used(t)) or 'not recorded'}</td>"
                     f'<td class="n">{"No result" if t.mean is None else esc(number(t.mean))}</td>'
                     f'<td class="n">{"" if low is None else esc(number(low))}</td><td class="n">{word}</td></tr>')
        out += (f'<div class="card"><p class="tname">{esc(first.title)}: {len(ts)} settings</p><table class="sets">'
                f'<tr><th>Settings</th><th class="n">FPS</th><th class="n">1% low</th>'
                f'<th class="n">Against the first</th></tr>{rows}</table></div>')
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
        why = str(f.get("result") or "").replace("FAILED: ", "").replace("FAILED. Why: ", "")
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
                     f'<div class="in">{several_settings(ts) if kind == "game" else ""}'
                     f'{"".join(_card(t, t.file) for t in ts)}</div></details>')

    body = (head + check + pc + "<h2>Tests</h2>" + "".join(parts) + section(summary_rows(tests))
            + '<p class="foot">DetailsBench · open a test for its charts, why and details for experts</p>')
    environment = (export.get("manifest") or {}).get("environment")
    title = device_name.titled(environment, f"Summary - {len(levels)} tests - Session #{session.get('id')}")
    page = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{esc(title)}</title><style>{_fonts()}{STYLE}{device_name.CSS}{EXTRA}</style></head>"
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
