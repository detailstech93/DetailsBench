"""The last section of every report: "How it was measured" (lab step 3 item 3, vault "Plan - how it was measured
(2026-12-23)"). The method in short lines, from what the run stored: a fact that was not stored is not claimed, and the
limits are the ones the app judges by. After SPEC CPU's run rules: how many runs and which number is reported, and the
conditions that matter to the result."""

from typing import List, Mapping, Tuple

from app.automation.runner import CV_LIMIT_PERCENT
from app.report import _note_parts, esc
from app.stats import AVERAGE_WITHIN, MIN_RUNS, SMALLEST_PERCENT

Row = Tuple[str, str]

# what can change a score, by kind of test
ANY = "room temperature and cooling, power mode, power limit, other programs, version of the test"
CHANGES = {"cpu": "RAM speed", "gpu": "graphics driver and its settings",
           "game": "graphics driver and its settings, game updates, game settings, resolution",
           "ai": "graphics driver, the model file, context length, version of the program that runs the model",
           "storage": "free space, drive temperature", "web": "browser and its version"}


def section(rows: List[Row]) -> str:
    table = "".join(f"<tr><td>{esc(k)}</td><td>{esc(v)}</td></tr>" for k, v in rows)
    return ('<details><summary>How it was measured <span class="r">the method, and what can change the result</span>'
            f'</summary><div class="in"><table>{table}</table></div></details>')


def _changes(kinds) -> Row:
    more = ", ".join(dict.fromkeys(CHANGES[k] for k in kinds if k in CHANGES))
    return "Can change it", ANY + (f", {more}" if more else "")


def _judged(average: bool, kinds=()) -> List[Row]:
    from app.trust import HEAT_FALL
    heat = "not slowed by heat" + (f" (graphics tests: a hot CPU counts only when a later run fell over {HEAT_FALL:g}%, "
                                   "or when the card's own heat was not read)" if "gpu" in kinds else "")
    sure = (f"{MIN_RUNS} or more runs whose average is known to ±{AVERAGE_WITHIN:g}% (95% confidence; the "
            f"{AVERAGE_WITHIN:g}% is this app's choice), " if average else
            f"{MIN_RUNS} or more runs that differ {CV_LIMIT_PERCENT:g}% or less (standard deviation), ")
    return [("Trusted means", sure + "the PC check OK, other programs quiet, " + heat),
            ("Real difference", f"the gap between two averages is over {SMALLEST_PERCENT:g}% with 95% confidence, "
                                f"from {MIN_RUNS} or more runs on each side")]


def _watched(done: List[Mapping], env: Mapping = {}) -> List[Row]:
    """What was read during the counted runs, only when every one of them has it."""
    from app.report_set import OTHER
    from app.test_report import ROOM
    metrics = [r.get("metrics") or {} for r in done]
    rows = []
    read = [word for word in ("load", "temperature", "power", "clock")
            if metrics and all(any(k.startswith("tel_") and k != ROOM + "_avg" and "_power_mode" not in k and f"_{word}" in k for k in m)
                               for m in metrics)]
    if read:
        rows.append(("During the runs", ", ".join(read) + " read about once a second"))
    # Windows gives this clock on ARM only (app/telemetry/windows_arm.py): where the readings came from (owner 2026-12-28)
    if str(env.get("os_name") or "").startswith("Windows") and metrics and all("tel_cpu_clock_avg_avg" in m for m in metrics):
        own = [word for key, word in (("cpu_clock_avg", "CPU clock"), ("cpu_temperature_hottest", "CPU temperature"),
                                      ("gpu0_load", "GPU load"), ("gpu0_temperature", "GPU temperature"),
                                      ("board_power", "board power")) if all(f"tel_{key}_avg" in m for m in metrics)]
        rows.append(("Sensors", "from Windows' own counters: " + ", ".join(own)))
    if metrics and all(OTHER + "avg" in m for m in metrics):
        rows.append(("Other programs", "their CPU use read in every run; a run they disturbed is marked Run again"))
    return rows


def rows_of(t) -> List[Row]:
    """t: app/test_report._Test."""
    from app.trust import ONE_RUN_BY_DESIGN, corrections, is_typed
    if t.kind == "stress":
        return _stress_rows(t)
    if t.kind == "idle":
        return _idle_rows(t)
    n, notes = len(t.done), [str(r.get("note") or "") for r in t.measured]
    extra = sum(x.startswith("Extra run:") for x in notes)
    again = sum(x.startswith("Retry after a failed try") for x in notes)
    cooled = sum("Before it: waited" in str(r.get("note") or "") for r in t.runs)
    rested = any("rested, " in str(r.get("note") or "") for r in t.runs)
    rows = [("Counted runs", "none finished" if not n else f"{n}, the result is their average" if n > 1 else
             "1, the program repeats its work and averages it itself" if t.name.startswith(ONE_RUN_BY_DESIGN) else
             "1, so how much runs differ is not known")]
    if any(r.get("is_manual") for r in t.done):
        rows.append(("Score", "typed in from the program's own screen, not read by the app" if is_typed(t.done) else
                     "read from the name of the result file 3DMark saved, not typed"))
        rows += [(f"Run {n}, typed again" if part.startswith("Typed") else f"Run {n}, corrected",
                  part.split(" ", 2 if part.startswith("Typed") else 1)[-1].partition(" (replaces ")[0])
                 for n, r in enumerate(t.done, 1) for part in corrections(r.get("note"))]
    rows.append(("Warm-up", f"{len(t.warmups)} run{'s' if len(t.warmups) > 1 else ''} first, not counted"
                 if t.warmups else "none"))
    if extra:
        rows.append(("Extra runs", f"{extra} added, because " + (
            f"the average was not known to ±{AVERAGE_WITHIN:g}%" if t.average else
            f"the runs differed over {CV_LIMIT_PERCENT:g}%")))
    if again:
        rows.append(("Failed runs", f"{again} run once more; a failed run is never counted"))
    rows += [("Left out", str(r.get("note"))) for r in t.measured if r.get("status") == "skipped" and r.get("note")]
    if cooled:
        rows.append(("Cooling", f"waited for the PC to cool before {cooled} run{'s' if cooled > 1 else ''}"))
    if rested:
        rows.append(("Rest before it", "it started 2 min after the last test ended"))
    if t.items:
        rows.append(("Before the runs", "the PC was checked (PC and conditions)"))
    rows += _watched(t.done, t.env)
    if t.kind == "game" and n:
        used = [_note_parts(r.get("note")).get("Settings used") for r in t.done]
        if all(used):
            rows.append(("Game settings", "kept with every run, " + ("the same in all" if len(set(used)) == 1 else
                                                                  "NOT the same in all") if n > 1 else
                         "kept with the run"))
    if t.playable:
        from app import playable
        rows += playable.rows()
    return rows + _judged(t.average, [t.kind]) + [_changes([t.kind])]


def _stress_rows(t) -> List[Row]:
    from app.stress.workload import JUDGE_MINUTES, STABLE_PERCENT, WINDOW_SECONDS
    rows = [("Run", "one long run without a break; it checks the PC, it is not a speed test")]
    if t.name == "stress_memory":
        rows.append(("Pass means", "every word written to the RAM was read back the same"))
    elif t.name == "stress_drive":
        rows.append(("Pass means", "every block written to the drive was read back the same"))
    else:
        rows.append(("Stable means", f"no answer was wrong, and the slowest {WINDOW_SECONDS} seconds stayed at "
                                     f"{STABLE_PERCENT:g}% or more of the best"))
        rows.append(("Speed dropped means", f"no answer was wrong, but the speed fell under {STABLE_PERCENT:g}%"))
        rows.append(("Not stable means", "an answer was wrong, or the test crashed"))
        rows.append(("Not judged", f"under {JUDGE_MINUTES} minutes, that is mostly warm-up"))
    if t.items:
        rows.append(("Before the run", "the PC was checked (PC and conditions)"))
    rows += [("During the run", v) for k, v in _watched(t.done, t.env) if k == "During the runs"]
    return rows + [("Can change it", "room temperature and cooling, power mode, power limit, length of the run")]


def _idle_rows(t) -> List[Row]:
    from app.idle_power import MINUTES
    n, notes = len(t.done), [x.partition(": ") for x in str(t.done[-1].get("note") if t.done else "").split("; ")]
    rows = [("Idle means", "the PC is ready for work and does nothing; the screen stays on, no sleep"),
            ("Before", f"{MINUTES} minutes of rest, not counted" if t.warmups else "no rest before it"),
            ("Counted runs", f"{n} of {MINUTES} minutes, the result is their average" if n else "none finished")]
    rows += [(key, said) for key, sep, said in notes if sep]
    rows.append(("Graphics card", "not read during the test: reading it can keep it awake"))
    return rows + _watched(t.done) + _judged(t.average) + [
        ("Can change it", "screen brightness, connected devices, network, power mode, other programs, room temperature"),
        ("Method after", "SPEC Power and Performance Methodology 2.3, section 3.2 (active idle)")]


def summary_rows(tests) -> List[Row]:
    """The report of a line of tests: what holds for all of them; each test's own report has its own lines."""
    kinds = list(dict.fromkeys(t.kind for t in tests if t.kind != "stress"))
    if not kinds:
        return [("Stress tests", "one long run each; what stable or pass means is in each test's own report")]
    return [("Result", "the average of the counted runs; warm-up and failed runs are left out")] + _judged(all(t.average for t in tests), [t.kind for t in tests]) + \
        [_changes(kinds), ("More", "each test's own report says how that test was measured")]


def battery_rows(quick: bool) -> List[Row]:
    from app import battery_test as bt
    return [("Work", f"the same round of work every {bt.ROUND_SECONDS // 60} minutes, idle in between"),
            ("Result", f"worked out for the whole battery from the energy used between {bt.START_AT:g}% and "
                       f"{bt.QUICK_END:g}%" if quick else "the time until the laptop shut down"),
            ("Trusted means", f"{bt.TRUSTED_RUNS} quick runs at the same brightness and power mode that differ {bt.TRUSTED_CV:g}% or less "
                              "(standard deviation)"),
            ("Can change it", "screen brightness, power mode, battery wear, room temperature, Wi-Fi, other programs")]
