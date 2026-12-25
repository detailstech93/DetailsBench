"""One trust line per test (owner's plan 4.2, 2026-12-03): every check the app already makes, joined into one verdict,
the worst first, with at most three short reasons.

- Trusted: 3+ measured runs done, spread within the limit, no Run again, every rest-check row OK (a busy rest before the
  runs is forgiven when the runs themselves were measured quiet), not slowed by heat.
- Use with care: runs of any of its results differ over the limit; 1-2 runs; some runs failed; a rest-check row not OK; slowed by heat
  (a heat-limited score depends on the room and the start temperature, so it may not repeat - SPEC CPU's run rules
  ask results to be reproducible); a typed score; an emulated build; an AI test with MTP on; a game held by a frame
  limit (the score is the limit, not the PC).
- Run again: other programs or drivers were busy during the runs (report_set.busy_runs).
- No result: no measured run completed.
A power limit is information only (SPEC asks to disclose power management, it does not make a result invalid; the
sustained limit is set by the PC's cooling). A stress test keeps its own verdict (steady at 97 %, as UL's 3DMark; NOT stable: a wrong answer).
"""

import statistics
from typing import List, Mapping

TRUSTED, CARE, AGAIN, NONE = "trusted", "care", "again", "none"
HEAT_SHARE = 0.05          # share of a run at the heat limit: slowed by heat (app/report.py HEAT_SHARE, 5 %)
MOST_REASONS = 3
# tests built to run once (fixed_counts (0, 1)): Cinebench averages its own passes over its ~10 min (owner 2026-10-19)
ONE_RUN_BY_DESIGN = ("cinebench",)
HEAT_KEYS = {"cpu": ("tel_cpu_at_heat_limit_avg", "CPU"), "gpu": ("tel_gpu0_limit_heat_avg", "graphics card")}


def _value(run: Mapping, key: str):
    v = ((run.get("metrics") or {}).get(key) or {}).get("value")
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


# owner 2026-12-22: God of War flat at 160 FPS, DOOM at 198 (its seconds up to 1 % apart, the card 22 % busy). Of 209
# stored game runs only God of War's 5 have 90 % of their seconds within 1.5 % of the middle one; the next has 86 %
FLAT, FLAT_SHARE, FULL_LOAD = 0.015, 0.9, 97


def frame_limit(runs: List[Mapping]):
    """The FPS a frame limit held these completed runs of a game at, or None. Flat in every run, second by second, and
    the graphics card not full: a scene that stands still can be flat on a full card too."""
    held = []
    for r in runs:
        points = (((r.get("series") or {}).get("fps") or {}).get("points")) or []
        fps = [p[1] for p in points if isinstance(p[1], (int, float))]
        if len(fps) < 20 or (_value(r, "tel_gpu0_load_avg") or 0) >= FULL_LOAD:
            return None
        middle = statistics.median(fps)
        if middle <= 0 or sum(abs(x - middle) <= FLAT * middle for x in fps) < FLAT_SHARE * len(fps):
            return None
        held.append(middle)
    return statistics.median(held) if held and max(held) - min(held) <= FLAT * max(held) else None


def power(export: Mapping, name: str) -> dict:
    """{"source": charger | battery | mixed | None, "text": the report's line}: what each measured run ran on (owner
    2026-12-13: always said at the top, neither right nor wrong); "" on a desktop."""
    from app.history import MODE_KEY, POWER_KEY, mode_label, power_label, start_power
    runs = [r for r in export.get("runs") or [] if r.get("benchmark_name") == name and not r.get("is_warmup")
            and r.get("status") == "completed"]
    known = {r.get("run_index"): _value(r, POWER_KEY) for r in runs if _value(r, POWER_KEY) is not None}
    source = power_label(list(known.values()), start_power(export.get("manifest")))
    # a run whose lowest and highest mode differ changed during the run
    modes = [v for r in runs for k in ("min", "max", "avg")
             for v in [_value(r, MODE_KEY.replace("_avg", "_" + k))] if v is not None]
    mode = mode_label(modes)
    said = {None: "", "changed": "power mode changed"}.get(mode, mode)
    if source is None:
        return {"source": None, "mode": mode, "text": said}
    if source == "mixed":
        on = [str(i) for i, v in sorted(known.items(), key=lambda x: x[0] or 0) if v > 0]
        text = f"Power changed: battery in run{'s' if len(on) > 1 else ''} {', '.join(on)}, charger in the rest"
    else:
        text = f"On {source}" + ("" if known else " (at the start)")
    return {"source": source, "mode": mode, "text": text + (f" · {said}" if said else "")}


def power_html(text: str) -> str:
    """The power line, escaped, each source and mode in its color (owner 2026-12-14: battery red, charger green,
    Balanced / Best performance blue, Power saving amber), the same as on the run screens."""
    import html
    import re
    from app.telemetry.sources import POWER_COLORS
    colors = {**POWER_COLORS, "battery": POWER_COLORS["On battery"], "charger": POWER_COLORS["On charger"]}
    words = sorted(colors, key=len, reverse=True)
    pattern = re.compile(r"\b(" + "|".join(re.escape(w) for w in words) + r")\b")
    return pattern.sub(lambda m: f'<b style="color:{colors[m.group(1)]}">{m.group(1)}</b>', html.escape(text))


def verdict(export: Mapping, name: str) -> dict:
    """{"level": trusted | care | again | none, "text": the line, "reasons": [...]} for one test of a session."""
    from app.automation.runner import CV_LIMIT_PERCENT
    from app.report import TEST_PARTS_SHOWN, _emulated
    from app.report_set import busy_runs, busy_what, scores, skipped_note
    runs = [r for r in export.get("runs") or [] if r.get("benchmark_name") == name]
    measured = [r for r in runs if not r.get("is_warmup")]
    done = [r for r in measured if r.get("status") == "completed"]
    kind = str((runs[0] if runs else {}).get("benchmark_type") or "")
    if not done:
        why = skipped_note(runs) or "no measured run completed"
        return {"level": NONE, "text": f"No result: {why}", "reasons": [why]}
    if kind == "stress":                    # judged by its own work: stable / speed not steady / NOT stable
        from app.stress.workload import STABLE, run_state
        note = str(done[-1].get("note") or "")
        word = run_state({k: _value(done[-1], k) for k in done[-1].get("metrics") or {}}, note)
        level = TRUSTED if word == STABLE else CARE
        return {"level": level, "text": word[0].upper() + word[1:], "reasons": [] if level == TRUSTED else [word]}
    busy = busy_runs(export, name)
    reasons: List[str] = [f"other programs were using {busy_what(busy)}"] if busy else []
    limit = frame_limit(done) if kind == "game" else None
    if limit:
        reasons.append(f"a frame limit held it at {limit:.0f} FPS")
    cv = (((export.get("summaries") or {}).get(name) or {}).get("stats") or {}).get("cv_percent")
    several = scores(name, runs)         # owner 2026-12-25: each of its results is judged, not only the main one
    if several:
        reasons += [f"{s['label']}: runs differ {s['cv']:.1f}%" for s in several if (s["cv"] or 0) > CV_LIMIT_PERCENT]
    elif isinstance(cv, (int, float)) and cv > CV_LIMIT_PERCENT:
        reasons.append(f"runs differ {cv:.1f}%")
    if len(done) < 3 and not name.startswith(ONE_RUN_BY_DESIGN):
        reasons.append(f"{len(done)} run{'s' if len(done) > 1 else ''} only")
    # a run stopped with Stop is no failure (owner 2026-12-15, BC-250: the second extra run, stopped, read "1 run failed")
    failed = {r.get("run_index") for r in measured if r.get("status") not in ("completed", "skipped", "cancelled")} \
        - {r.get("run_index") for r in done}
    if failed:
        reasons.append(f"{len(failed)} run(s) failed")
    for part in TEST_PARTS_SHOWN.get(kind, []):
        key, label = HEAT_KEYS.get(part, (None, None))
        if key and any((_value(r, key) or 0) >= HEAT_SHARE for r in done):
            reasons.append(f"{label} slowed by heat")
    items = (((export.get("manifest") or {}).get("conditions") or {}).get("items")) or []
    # owner 2026-12-13: Firefox open in the rest check, closed from the warm-up on: the runs themselves were measured
    # quiet (busy_runs found nothing), so the rest row before them is no reason any more
    from app.report_set import DRIVER, OTHER
    measured_quiet = {name_: not busy and all(_value(r, key) is not None for r in done)
                      for name_, key in (("Other programs at rest", OTHER + "avg"), ("Drivers at rest", DRIVER))}
    reasons += [f"before the run: {i.get('name')}" for i in items if isinstance(i, Mapping) and not i.get("ok")
                and not measured_quiet.get(i.get("name")) and i.get("name") != "Power"]   # power: said, not judged
    on = power(export, name)
    if on["source"] == "mixed":
        reasons.append("power changed between runs")
    if on["mode"] == "changed":
        reasons.append("power mode changed")
    if any(r.get("is_manual") for r in done):
        reasons.append("typed score")
    if name in _emulated(export):
        reasons.append("ran emulated")
    if name.startswith("llama_benchy"):
        from app.history import speculative
        if "MTP on" in (speculative(done) or ""):
            reasons.append("MTP on (not the steady speed)")
    level = AGAIN if busy else CARE if reasons else TRUSTED
    shown = reasons[:MOST_REASONS] + ([f"and {len(reasons) - MOST_REASONS} more"]
                                      if len(reasons) > MOST_REASONS else [])
    head = {TRUSTED: "Trusted", CARE: "Use with care", AGAIN: "Run again"}[level]
    return {"level": level, "text": head + (": " + "; ".join(shown) if shown else ""), "reasons": reasons}


def session_text(export: Mapping) -> str:
    """One line for the PC and the phone at the end: the tests that are not trusted, by name and reason."""
    from app.report_set import display_names, tested_names
    titles = display_names(export)
    lines = [f"{titles.get(n, n)}: {v['text']}" for n in tested_names(export)
             for v in [verdict(export, n)] if v["level"] in (CARE, AGAIN)]
    return " · ".join(lines)
