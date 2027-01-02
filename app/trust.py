"""One trust line per test (owner's plan 4.2, 2026-12-03): every check the app already makes, joined into one verdict,
the worst first, with at most three short reasons.

- Trusted: 3+ measured runs done, the average sure enough (uneven() below), no Run again, every rest-check row OK (a busy rest before the
  runs is forgiven when the runs themselves were measured quiet), not slowed by heat (in a graphics test a hot CPU counts only when it
  lowered the score: held_its_score() below).
- Use with care: the average of any of its results is not sure enough; 1-2 runs; some runs failed; a rest-check row not OK; slowed by heat
  (a heat-limited score depends on the room and the start temperature, so it may not repeat - SPEC CPU's run rules
  ask results to be reproducible); a typed score the app did not watch or that was typed once only; an emulated build; an AI test with MTP on; a game held by a frame
  limit (the score is the limit, not the PC).
- Use with care, Blender on a graphics card: a scene needs more memory than the card has (too_big() below); said before the spread it causes.
- Use with care, a game: the graphics card's memory held it back (memory_full() below) and its runs differ; said first as well.
- Use with care, idle power only: the CPU was busy during a reading, whoever kept it busy, this app too (not_at_rest()).
- Run again: other programs or drivers were busy during the runs (report_set.busy_runs).
- No result: no measured run completed.
A power limit is information only (SPEC asks to disclose power management, it does not make a result invalid; the
sustained limit is set by the PC's cooling). A stress test keeps its own verdict (steady at 97 %, as UL's 3DMark; NOT stable: a wrong answer).
"""

import re
import statistics
from typing import List, Mapping

TRUSTED, CARE, AGAIN, NONE = "trusted", "care", "again", "none"
HEAT_SHARE = 0.05          # share of a run at the heat limit: slowed by heat (app/report.py HEAT_SHARE, 5 %)
MOST_REASONS = 3
WORD = {TRUSTED: "Trusted", CARE: "Use with care", AGAIN: "Run again"}
TYPED = "Typed by you"      # beside the verdict: where the numbers come from, not how good they are
TWICE = "typed twice"       # in a run's note: its scores were typed twice and agreed
# tests built to run once (fixed_counts (0, 1)): Cinebench averages its own passes over its ~10 min (owner 2026-10-19)
ONE_RUN_BY_DESIGN = ("cinebench",)
HEAT_FALL = 3.0            # %: a graphics score that fell more than this as the runs went on (3DMark's stress test passes at 97 %)
HEAT_RULE = "2026-12-25"    # the day of that rule: a result from before it shows both verdicts
IDLE_RULE = "2026-12-26"    # the day of not_at_rest()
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


# a card with memory of its own, by its name: an integrated GPU works in the PC's memory anyway
OWN_MEMORY = re.compile(r"NVIDIA|GeForce|Quadro|Radeon(?:\(TM\))? (?:RX \d{4}|Pro)|Arc.* [AB]\d{3}\b")
MIN_CARD_GB = 2.0           # as app/ai/model_fit.py: less is an integrated GPU's share of the PC's memory


def too_big(done: List[Mapping]) -> List[dict]:
    """[{"scene", "text"}]: Blender's scenes that need more memory than the graphics card has. The rest of such a scene
    lies in the PC's memory, slower and not the same each run (ASUS TUF A15, 2026-12-29: Junkshop, 4.4 GB on a 4 GB
    card, its runs 5.5 % apart, the two small scenes under 0.4 %)."""
    cards = [m.group(1) for r in done for m in [re.search(r"\bDevice:\s*([^;]+)", str(r.get("note") or ""))] if m]
    if not cards or not OWN_MEMORY.search(cards[0]):
        return []
    has = max((_value(r, key) or 0 for r in done for key in ("tel_gpu0_vram_total_max",
                                                             "tel_gpumem0_dedicated_total_max")), default=0)
    needs = {}
    for r in done:
        for key in r.get("metrics") or {}:
            if key.startswith("peak_memory_mb@") and _value(r, key):
                scene = key.partition("@")[2].capitalize()
                needs[scene] = max(needs.get(scene, 0), _value(r, key) / 1024)
    return [{"scene": s, "text": f"{s} needs {gb:.1f} GB, the card has {round(has, 1):g} GB"}
            for s, gb in sorted(needs.items()) if has >= MIN_CARD_GB and gb > has]


# ASUS TUF A15 (4 GB), 2026-12-30: Far Cry 6 with ray tracing, its memory 99.5-99.9 % full on average, the card 100 % busy
# at its highest clock but only 54-62 W of 82, its runs up to 15.5 % apart. The 8 other results of that card that day kept
# 97.3 % or less and were held by their power limit 79-100 % of the time. FULL lies between, an estimate from one card.
# "Full" alone is no sign (a game fills what it finds), nor is a little shared memory (Far Cry 6: 2 GiB on a 24 GB card too).
# SHARED: a game with much of itself in the PC's RAM is held back with the card only 89 % full. Tomb Raider with ray tracing
# there, 2026-12-30: 0.9 of the card's memory in the RAM, and the slower the run, the more it carried over from the RAM
FULL, FULL_BUSY, FULL_POWER, FULL_CLOCK, SHARED = 98.5, 95, 0.5, 0.95, 0.75


def memory_full(run: Mapping) -> bool:
    """A game's run held back by the graphics card's memory: full all the time, or much of the game in the PC's RAM, the
    card busy, and yet not at its power limit. Only where that limit is read (NVIDIA): elsewhere it is not known, and nothing is said."""
    full, busy, power, has = (_value(run, key) for key in (
        "tel_gpumem0_dedicated_pct_avg", "tel_gpu0_load_avg", "tel_gpu0_limit_power_avg", "tel_gpumem0_dedicated_total_max"))
    return None not in (full, busy, power, has) and has >= MIN_CARD_GB and busy >= FULL_BUSY and power < FULL_POWER \
        and (full >= FULL or (_value(run, "tel_gpumem0_shared_avg") or 0) >= SHARED * has)


def heat_share(run: Mapping, part: str):
    """The share of a run at a part's heat limit. The driver's mark comes for single seconds at 72 °C too; on a card
    held back by its full memory, whose clock stayed up, that heat slowed nothing: 0."""
    share = _value(run, HEAT_KEYS[part][0])
    if share and part == "gpu" and run.get("benchmark_type") == "game" and memory_full(run):
        clock, top = _value(run, "tel_gpu0_sm_clock_avg"), _value(run, "tel_gpu0_sm_clock_max")
        if clock and top and clock >= FULL_CLOCK * top:
            return 0.0
    return share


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


def by_average(export: Mapping) -> bool:
    """Judged by how sure the average is (owner 2026-12-25). An older session keeps the rule of its day, and
    a game goes by its spread: its runs are fixed, so the average rule would only be a tighter limit, not a surer one."""
    return bool((export.get("manifest") or {}).get("trust_rule"))


def uneven(cv, runs: int, average: bool) -> str:
    """Why the runs of one result are too uneven to trust their average, or ""."""
    from app.automation.runner import CV_LIMIT_PERCENT
    from app.stats import AVERAGE_WITHIN, average_margin
    if not isinstance(cv, (int, float)):
        return ""
    if average:
        margin = average_margin(cv, runs)           # None under 3 runs: "2 runs only" says it
        return f"average known only to ±{margin:.1f}%" if margin is not None and margin > AVERAGE_WITHIN else ""
    return f"runs differ {cv:.1f}%" if cv > CV_LIMIT_PERCENT else ""


# owner 2026-12-29: the verdict is two or three words, the details stand under "Why this result". The full reasons stay
# what is stored and compared; they are only shown short, so an older library result reads the same as a new one
HUNG_BEFORE = "Graphics card: it hung earlier in this line, in "
SHORT = [(re.compile(pattern), words) for pattern, words in (
    (r"(?:(.+): )?average known only to (±[\d.]+%)", r"\1: Uneven runs \2"),
    (r"(?:(.+): )?runs differ ([\d.]+%(?: or more)?)", r"\1: Uneven runs \2"),
    (r"(?:(.+): )?runs may differ (up to [\d.]+%)", r"\1: Uneven runs \2"),
    (r"(.+): (\d+) of \d+ runs gave it", r"\1: Only \2 results"),
    (r"(\w+) needs [\d.]+ GB, the card has [\d.]+ GB", r"\1: Not enough VRAM"),
    (r"the graphics card's memory was full.*", "Not enough VRAM"),
    (r"the game needs more than the graphics card's memory.*", "Not enough VRAM"),
    (r"a frame limit held it at \d+ FPS", "FPS limit"),
    (r"the CPU was (\d+)% busy, not at rest", r"CPU \1% busy"),
    (r"1 run\(s\) failed", "1 run failed"),
    (r"(\d+) run\(s\) failed", r"\1 runs failed"),
    (r"CPU slowed by heat", "CPU heat limit"),
    (r"graphics card slowed by heat", "GPU heat limit"),
    (r"before the run: (?:Other programs at rest|Background load)", "Busy before the run"),
    (r"before the run: Drivers at rest", "Drivers busy"),
    (r"before the run: (?:Start temperature|Cooling wait)", "Warm start"),
    (r"before the run: Power plan", "Power saver on"),
    (r"before the run: BC-250 GPU governor", "GPU governor off"),
    (r"before the run: KDE input permission", "Input not allowed"),
    (r"before the run: Power", "On battery"),          # said by results from before 2026-12-13 only, as is the next
    (r"typed score", "Typed"),
    (r"power changed between runs", "Power changed"),
    (r"power mode changed", "Power mode changed"),
    (r"typed score, not watched by the app", "Typed, not watched"),
    (r"not watched by the app", "Not watched"),
    (r"typed score, typed once only", "Typed once"),
    (r"ran emulated", "Emulated"),
    (r"MTP on \(not the steady speed\)", "MTP on"),
    (r"no measured run completed", "No run finished"),
    (r"not run: the graphics card stopped answering.*", "Graphics card hung before it"),
    (r"not run: .*found no (?:NVIDIA )?GPU.*", "No GPU it can use"),
    (r"not run: .*", "Not run"),
    (r"the graphics card hung earlier in this line", "Graphics card hung before it"),
    (r"not enough graphics memory for these settings", "Not enough graphics memory"),
    (r"the warm-up failed: .*", "Warm-up failed"),
    (r"Skipped by the user.*", "Skipped"),
    (r"[Ss]peed not steady", "Speed dropped"),
    (r"NOT stable", "Not stable"),
    (r"[Tt]oo short to judge", "Too short"),
)]


def short(reason: str) -> str:
    """One reason in two or three words; one that is not known here stays as it is."""
    for pattern, words in SHORT:
        found = pattern.fullmatch(reason)
        if found:
            return found.expand(words).removeprefix(": ")
    return reason


def short_reasons(reasons: List[str]) -> List[str]:
    """Each said once, what belongs to one score together ("Junkshop: Not enough VRAM, uneven runs ±6.8%"), at most
    MOST_REASONS."""
    out, more = [], 0
    for reason in reasons:
        counted = re.fullmatch(r"and (\d+) more", reason)
        if counted:
            more += int(counted[1])
            continue
        said = short(reason)
        label, sep, rest = said.partition(": ")
        if sep and out and out[-1].startswith(label + sep):
            out[-1] += ", " + rest[0].lower() + rest[1:]
        elif said not in out:
            out.append(said)
    more += len(out[MOST_REASONS:])
    return out[:MOST_REASONS] + ([f"and {more} more"] if more else [])


def shown(text: str) -> str:
    """A verdict's stored line as it is shown."""
    head, sep, said = str(text or "").partition(": ")
    if head == "No result":
        return f"{head}: {short(said)}"
    return f"{head}: {'; '.join(short_reasons(said.split('; ')))}" if sep and head in WORD.values() else short(str(text or ""))


def corrections(note) -> List[str]:
    """What a run's note says about typed scores that were put right later: ["Corrected 2026-12-25: Score was 2,210
    (replaces result 45)"]."""
    return [p for p in str(note or "").split("; ") if p.startswith(("Corrected ", "Typed again "))]


def is_typed(done: List[Mapping]) -> bool:
    from app.pro.threedmark import FROM_FILE
    return any(r.get("is_manual") and FROM_FILE not in str(r.get("note") or "") for r in done)


def idle_limit(threads) -> float:
    """The CPU load an idle power reading may have (the reasons: not_at_rest)."""
    from app.report_set import BUSY_PERCENT
    return min(BUSY_PERCENT, max(2.0, 50.0 / threads)) if threads else BUSY_PERCENT


def not_at_rest(load, threads) -> str:
    """Why an idle power result is not the PC at rest, or "": the CPU's whole load, this app's own share in it (G2 Plus,
    2026-12-25: 9% busy, 2.6% of it other programs, "Trusted"). The limit is report_set.BUSY_PERCENT, and at most half
    a thread, as 5% of 24 threads is a whole core at work; never under 2%: a quiet Windows keeps 0.3-1.7% busy."""
    if not isinstance(load, (int, float)):
        return ""
    return f"the CPU was {load:.0f}% busy, not at rest" if load > idle_limit(threads) else ""


def held_its_score(name: str, runs: List[Mapping], done: List[Mapping]) -> bool:
    """Whether a graphics test's scores show that the hot CPU did not lower them (owner 2026-12-25): no run came out
    more than HEAT_FALL % worse than an earlier one, the warm-up counted. Never said from under 3 counted runs, nor
    where the graphics card's own heat was not read."""
    from app.library.compare import lower_is_better
    from app.report_set import scores
    if len(done) < 3 or any(_value(r, HEAT_KEYS["gpu"][0]) is None for r in done):
        return False
    ran = sorted((r for r in runs if r.get("status") == "completed" and r.get("score") is not None),
                 key=lambda r: (not r.get("is_warmup"), r.get("run_index") or 0))
    lists = [(s["lower"], [v for _, v in s["values"]]) for s in scores(name, [dict(r, is_warmup=False) for r in ran])]
    return not any(fell(values, lower) for lower, values in
                   lists or [(lower_is_better(done[0].get("unit"), name), [r["score"] for r in ran])])


def fell(values: List[float], lower: bool) -> bool:
    """One of these scores, in the order they were run, is over HEAT_FALL % worse than an earlier one."""
    return any(earlier and 100 * ((later - earlier) if lower else (earlier - later)) / earlier > HEAT_FALL
               for i, later in enumerate(values) for earlier in values[:i])


def verdict_today(pkg: Mapping) -> str:
    """Idle power: "Use with care" when its own numbers show a busy CPU (the rule of IDLE_RULE). Then
    "Trusted" for a library result whose stored verdict had one reason only, the hot CPU in a graphics test, and whose
    own numbers show that the score held (the rule of HEAT_RULE); "" where the stored verdict stands. Worked out at
    each reading and never written: the file keeps the verdict of its day (owner 2026-12-26; MHRA data integrity 6.13:
    a change never overwrites the first record). The file has no warm-up: it goes by the counted runs."""
    from app.library.compare import lower_is_better
    r, test = pkg.get("result") or {}, pkg.get("test") or {}
    values = r.get("scores") or []
    if test.get("group") == "idle" and r.get("trust") == "Trusted":
        cpu = next((re.search(r":\d+c(\d+)t$", str(p.get("part_key"))) for p in
                    (pkg.get("attribution") or {}).get("linked") or [] if p.get("part") == "cpu"), None)
        why = not_at_rest(((r.get("metrics") or {}).get("tel_cpu_load_avg") or {}).get("max"), int(cpu[1]) if cpu else None)
        return f"Use with care: {why}" if why else ""
    heat = (r.get("metrics") or {}).get(HEAT_KEYS["gpu"][0]) or {}
    if test.get("group") != "gpu" or r.get("trust") != "Use with care: CPU slowed by heat" or r.get("each") \
            or len(values) < 3 or len(values) != r.get("runs") or heat.get("count") != len(values) \
            or not isinstance(heat.get("max"), (int, float)) or heat["max"] >= HEAT_SHARE:
        return ""
    return "" if fell(values, lower_is_better(test.get("unit"), test.get("id") or "")) else "Trusted"


def typed_reasons(done: List[Mapping]) -> List[str]:
    """Why typed scores need care (owner 2026-12-25). A run the app watched like any other, whose scores were typed
    twice and agreed, is judged like any other; that they were typed is said beside the verdict."""
    from app.report_set import OTHER
    typed = [r for r in done if r.get("is_manual")]
    if any(_value(r, OTHER + "avg") is None for r in typed):
        return ["typed score, not watched by the app" if is_typed(typed) else "not watched by the app"]
    return ["typed score, typed once only"] if any(TWICE not in str(r.get("note") or "") for r in typed) else []


def verdict(export: Mapping, name: str) -> dict:
    """{"level": trusted | care | again | none, "text": the line, "reasons": [...]} for one test of a session."""
    from app.automation.runner import NOT_RUN
    from app.library.failures import game_cannot
    from app.report import TEST_PARTS_SHOWN, _emulated
    from app.report_set import busy_runs, busy_what, failure_reason, scores, skipped_note
    runs = [r for r in export.get("runs") or [] if r.get("benchmark_name") == name]
    measured = [r for r in runs if not r.get("is_warmup")]
    done = [r for r in measured if r.get("status") == "completed"]
    kind = str((runs[0] if runs else {}).get("benchmark_type") or "")
    if not done:
        why = skipped_note(runs) or "no measured run completed"
        warm = [r for r in runs if r.get("is_warmup") and r.get("status") in ("failed", "timed_out", "invalid")]
        cannot = next(filter(None, (game_cannot(r.get("note")) for r in runs)), None) if kind == "game" else None
        if cannot:                          # owner 2026-12-30: "No run finished" did not say it was the memory
            why = f"{cannot} for these settings"
        elif warm and all(str(r.get("note") or "").startswith(NOT_RUN) for r in measured):  # no run below says why
            why = "the warm-up failed: " + failure_reason(warm[-1].get("note") or warm[-1].get("status")).split("; ")[0]
        elif runs and not skipped_note(runs) and all(r.get("status") == "skipped" for r in runs):
            why = "not run: " + failure_reason(runs[-1].get("note")).removeprefix("not run: ")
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
    if any(HUNG_BEFORE in str(r.get("note") or "") for r in done):      # not measured yet if it changes the score
        reasons.append("the graphics card hung earlier in this line")
    if kind == "gpu":
        reasons += [x["text"] for x in too_big(done)]
    cv = (((export.get("summaries") or {}).get(name) or {}).get("stats") or {}).get("cv_percent")
    # only with uneven runs (owner 2026-12-30): even ones are what the card gives, whatever its memory
    held = [r for r in done if memory_full(r)] if kind == "game" and uneven(cv, len(done), by_average(export)) else []
    if held:
        used, has = (max(_value(r, f"tel_gpumem0_dedicated_{k}") or 0 for r in done) for k in ("max", "total_max"))
        if any((_value(r, "tel_gpumem0_dedicated_pct_avg") or 0) >= FULL for r in held):
            reasons.append(f"the graphics card's memory was full ({used:.1f} of {has:.1f} GB)" if used else
                           "the graphics card's memory was full")
        else:
            ram = max(_value(r, "tel_gpumem0_shared_avg") or 0 for r in held)
            reasons.append(f"the game needs more than the graphics card's memory ({ram:.1f} GB of it was in the PC's RAM)")
    several = scores(name, runs)         # owner 2026-12-25: each of its results is judged, not only the main one
    average = by_average(export)
    if several:
        reasons += [f"{s['label']}: {why}" for s in several for why in [uneven(s["cv"], len(s["values"]), average)] if why]
    elif uneven(cv, len(done), average):
        reasons.append(uneven(cv, len(done), average))
    if kind == "idle":
        hw = ((export.get("manifest") or {}).get("environment") or {}).get("hardware") or {}
        why = not_at_rest(max((_value(r, "tel_cpu_load_avg") or 0 for r in done)), (hw.get("cpu") or {}).get("threads"))
        reasons += [why] if why else []
    for s in several:                       # owner 2026-12-30: how sure its average is, is not known under 3 values
        if len(s["values"]) < 3 <= len(done):
            reasons.append(f"{s['label']}: {len(s['values'])} of {len(done)} runs gave it")
    if len(done) < 3 and not name.startswith(ONE_RUN_BY_DESIGN):
        reasons.append(f"{len(done)} run{'s' if len(done) > 1 else ''} only")
    # a run stopped with Stop is no failure (owner 2026-12-15, BC-250: the second extra run, stopped, read "1 run failed")
    failed = {r.get("run_index") for r in measured if r.get("status") not in ("completed", "skipped", "cancelled")} \
        - {r.get("run_index") for r in done}
    if failed:
        reasons.append(f"{len(failed)} run(s) failed")
    for part in TEST_PARTS_SHOWN.get(kind, []):
        key, label = HEAT_KEYS.get(part, (None, None))
        if key and any((heat_share(r, part) or 0) >= HEAT_SHARE for r in done) and not (
                kind == "gpu" and part == "cpu" and held_its_score(name, runs, done)):
            reasons.append(f"{label} slowed by heat")
    items = (((export.get("manifest") or {}).get("conditions") or {}).get("items")) or []
    if kind == "idle":
        from app.environment.conditions import idle_items
        items = idle_items([i for i in items if isinstance(i, Mapping)], (hw.get("cpu") or {}).get("threads"))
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
    reasons += typed_reasons(done)
    if name in _emulated(export):
        reasons.append("ran emulated")
    if name.startswith("llama_benchy"):
        from app.history import speculative
        if "MTP on" in (speculative(done) or ""):
            reasons.append("MTP on (not the steady speed)")
    level = AGAIN if busy else CARE if reasons else TRUSTED
    shown = reasons[:MOST_REASONS] + ([f"and {len(reasons) - MOST_REASONS} more"]
                                      if len(reasons) > MOST_REASONS else [])
    head = WORD[level]
    return {"level": level, "text": head + (": " + "; ".join(shown) if shown else ""), "reasons": reasons}


def session_text(export: Mapping) -> str:
    """One line for the PC and the phone at the end: the tests that are not trusted, by name and reason."""
    from app.report_set import display_names, tested_names
    titles = display_names(export)
    lines = [f"{titles.get(n, n)}: {shown(v['text'])}" for n in tested_names(export)
             for v in [verdict(export, n)] if v["level"] in (CARE, AGAIN)]
    return " · ".join(lines)
