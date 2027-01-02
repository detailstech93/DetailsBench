"""Earlier runs of the same tests on the same PC, for the report (ReBench's idea of comparing over time, owner
2026-10-19).

"Same PC" is read from the sessions' manifests: the same unit id (the PC itself), or, for sessions made before it was
recorded, the same CPU, GPU(s), RAM size and OS family. A session without those (or with a different one) is never
used. A part or setting that changed between the two (RAM, graphics memory, kernel, driver, BIOS...) does not stop the
comparison: it is named next to it, so the difference can be put down to it (owner 2026-12-16: the BC-250's RAM went
from 14.8 to 9.4 GB when its graphics memory went to 6 GB, and every memory-heavy test dropped). For each test of this session the earlier sessions with completed
runs of it are listed, newest first (at most HISTORY_LIMIT); the newest is compared with this one through
app/compare.py, so a different major version, architecture, runtime or emulation still says "not comparable".
A session whose test is marked "Run again" is left out (owner 2026-12-23: it made this PC's "normal" range wider), and
so is a game's session whose settings were not recorded (owner 2026-12-27).
Test sessions are only compared with test sessions. Nothing is changed in the database.
"""

import re
from typing import Any, Dict, List, Mapping, Optional, Tuple

from app.compare import used_version
from app.stats import against_sessions, summarize_runs

HISTORY_LIMIT = 5           # earlier sessions shown per test
SESSIONS_SCANNED = 300      # newest earlier sessions looked at


def _value(env: Mapping, name: str) -> Any:
    item = env.get(name)
    return item.get("value") if isinstance(item, Mapping) else None


def pc_key(manifest: Optional[Mapping]) -> Optional[tuple]:
    """(cpu, gpus, ram GB, OS family) from a manifest, or None when the CPU is not known."""
    env = (manifest or {}).get("environment") if isinstance(manifest, Mapping) else None
    if not isinstance(env, Mapping):
        return None
    cpu = _value(env, "cpu")
    if not cpu:
        return None
    gpu = _value(env, "gpu")
    gpus = tuple(sorted(str(g) for g in gpu)) if isinstance(gpu, (list, tuple)) else (str(gpu),) if gpu else ()
    ram = _value(env, "ram_gb")
    try:
        ram = round(float(ram))
    except (TypeError, ValueError):
        ram = None
    return str(cpu).strip(), gpus, ram, _value(env, "os_family")


def _hardware(manifest: Optional[Mapping]) -> Mapping:
    env = (manifest or {}).get("environment") if isinstance(manifest, Mapping) else None
    hw = env.get("hardware") if isinstance(env, Mapping) else None
    return hw if isinstance(hw, Mapping) else {}


def same_pc(a: Optional[Mapping], b: Optional[Mapping]) -> bool:
    """The same PC: its unit id when both sessions have one, else the same CPU, GPUs, RAM and OS family."""
    ua, ub = _hardware(a).get("unit_id"), _hardware(b).get("unit_id")
    if ua and ub:
        return ua == ub
    key = pc_key(a)
    return key is not None and key == pc_key(b)


REMOTE_ADAPTER = "Microsoft Remote Display Adapter"
# Windows lists it as a graphics card while Remote Desktop is used: no part of the PC, its coming and going is no
# change of the graphics card or its driver (owner's PC, 14 times in 273 sessions, 2026-12-27)


def _setup(manifest: Optional[Mapping]) -> Dict[str, Any]:
    """The parts and settings a score depends on, by name; None where not recorded."""
    env = (manifest or {}).get("environment") if isinstance(manifest, Mapping) else None
    hw = _hardware(manifest)
    gpus = [g for g in hw.get("gpus") or [] if isinstance(g, Mapping) and g.get("name") != REMOTE_ADAPTER]
    ram = hw.get("ram") if isinstance(hw.get("ram"), Mapping) else {}
    modules = [m for m in ram.get("modules") or [] if isinstance(m, Mapping)]
    speeds = sorted({m.get("configured_mts") or m.get("speed_mts") for m in modules} - {None})
    os_ = hw.get("os") if isinstance(hw.get("os"), Mapping) else {}
    conditions = (manifest or {}).get("conditions") if isinstance(manifest, Mapping) else None
    conditions = conditions if isinstance(conditions, Mapping) else {}
    plan = next((i.get("value") for i in conditions.get("items") or []
                 if isinstance(i, Mapping) and i.get("name") == "Power plan"), None)
    usable = _value(env, "ram_gb") if isinstance(env, Mapping) else None

    def joined(values):
        values = [str(v) for v in values if v not in (None, "")]
        return " + ".join(values) or None
    return {
        "CPU": (hw.get("cpu") or {}).get("name") if isinstance(hw.get("cpu"), Mapping) else
               (_value(env, "cpu") if isinstance(env, Mapping) else None),
        "GPU": joined(g.get("name") for g in gpus),
        "RAM installed": f"{ram['total_gb']:g} GB" if isinstance(ram.get("total_gb"), (int, float)) else None,
        "RAM speed": " + ".join(f"{v} MT/s" for v in speeds) or None,
        "RAM usable": f"{float(usable):g} GB" if isinstance(usable, (int, float)) else None,
        "graphics memory": joined(f"{g['vram_mb']} MB" for g in gpus if isinstance(g.get("vram_mb"), int)),
        **{f"{g.get('name') or 'GPU'} driver": g.get("driver") for g in gpus},     # only the changed one is named
        "Mesa": conditions.get("mesa"),
        "OS": joined((os_.get("name"), os_.get("version"), os_.get("build"))),
        "kernel": os_.get("kernel"),
        "BIOS": (hw.get("device") or {}).get("bios") if isinstance(hw.get("device"), Mapping) else None,
        "power plan": plan,
    }


def setup_changes(before: Optional[Mapping], now: Optional[Mapping]) -> List[str]:
    """What changed between two sessions of the same PC, as "name old -> new"; only what both recorded."""
    a, b = _setup(before), _setup(now)
    return [f"{k} {a[k]} -> {b[k]}" for k in a if a[k] is not None and b.get(k) is not None and a[k] != b[k]]


def engine_change(before: List[Mapping], now: List[Mapping]) -> List[str]:
    """["AI engine old -> new"] when LM Studio's engine is another one: a new version alone can change the speed (owner
    2026-12-27). Read from the runs' notes; [] when the same or not recorded."""
    a, b = (next((m.group(1).strip() for r in runs if r.get("status") == "completed"
                  for m in [re.search(r"Backend: ([^;]+)", str(r.get("note") or ""))] if m), None) for runs in (before, now))
    if not a or not b or a == b:
        return []
    (name, _, old), (other, _, new) = a.partition("@"), b.partition("@")
    return [f"AI engine {old} -> {new}" if name == other else f"AI engine {a} -> {b}"]


def _side(runs: List[Mapping], manifest, is_test: bool) -> dict:
    return {"summary": summarize_runs(runs, include_test=is_test),
            "version": used_version(runs), "manifest": manifest, "is_test": is_test,
            "runs": runs, "speculative": speculative(runs), "noted": noted_settings(runs)}


def noted_settings(runs: List[Mapping]) -> Optional[Dict[str, str]]:
    """A game's settings from its run's note ("Settings used: Upscaler: DLSS, ...; Forced: frame_gen DLSS x3, ..."):
    Cyberpunk's manifest has none, and its 3x frame generation was compared with 2x (owner's PC, 2026-12-22)."""
    note = next((str(r.get("note")) for r in runs if r.get("status") == "completed" and not r.get("is_warmup")
                 and "Settings used: " in str(r.get("note"))), "")
    out = {}
    for part in note.split("; "):
        kind, _, text = part.partition(": ")
        if kind in ("Settings used", "Forced"):
            for item in text.split(", "):
                name, sep, value = item.partition(": " if kind == "Settings used" else " ")
                if sep and name != "Game version":          # the version is compared on its own
                    out[name] = value
    return out or None


SPECULATIVE = re.compile(r"Speculative: ([^;]+)")


MODEL = re.compile(r"Model: ([^;\s]+)")
# Before 2026-11-27 MTP was not recorded: LM Studio turned it on by itself for a model with an MTP head. Our models,
# read in LM Studio's log on the owner's laptop 2026-11-27 ("creating MTP draft context" for Qwen3.8 27B only).
# shortcut: only these keys are known; a model the owner added stays "not recorded" until it is added here.
MTP_BEFORE = {"qwen/qwen3.8-27b": "MTP on", "qwen/qwen3.5-4b": "MTP off", "google/gemma-4-12b-qat": "MTP off"}


def speculative(runs: List[Mapping]) -> Optional[str]:
    """An AI test's MTP setting from its runs' notes ("Speculative: MTP off"); an older run without it: what LM
    Studio did then for its model (MTP_BEFORE); None when not known."""
    done = [str(r.get("note") or "") for r in runs if r.get("status") == "completed"]
    found = {m.group(1).strip() for n in done for m in [SPECULATIVE.search(n)] if m}
    if not found:
        found = {MTP_BEFORE.get(m.group(1).lower()) for n in done for m in [MODEL.search(n)] if m}
        found = set() if None in found else found
    return " / ".join(sorted(found)) if found else None


PP_TG = re.compile(r"pp/tg: (\d+)/(\d+)")


def scored_at(names) -> Tuple[Optional[int], Optional[int]]:
    """(context depth, requests at once) of the llama-benchy measurement its score is taken from: the fewest requests,
    then the lowest depth (app/ai/llama_benchy.parse_result), read from its numbers' names ("tg_tok_s@d2048_c5")."""
    found = [(int(m.group(2)), int(m.group(1))) for n in names for m in [re.fullmatch(r"tg_tok_s@d(\d+)_c(\d+)", n)] if m]
    return min(found)[::-1] if found else (None, None)


def ai_settings(runs: List[Mapping], names) -> Dict[str, Any]:
    """What a llama-benchy run with chosen settings was asked, from its runs' notes and its numbers' names; None
    where not recorded."""
    done = [str(r.get("note") or "") for r in runs if r.get("status") == "completed"]
    model = next((m.group(1) for n in done for m in [MODEL.search(n)] if m), None)
    tokens = next((m.groups() for n in done for m in [PP_TG.search(n)] if m), (None, None))
    depth, at_once = scored_at(names)
    return {"model": model, "prompt tokens": tokens[0], "generated tokens": tokens[1], "context depth": depth,
            "requests at once": at_once}


def ai_settings_issue(name: str, before: Mapping, now: Mapping) -> Optional[dict]:
    """Owner 2026-12-27: five requests at once (187.0 tok/s together) stood against one (167.0) as "slower". Only the
    test whose settings are chosen for the run: the others always run the same."""
    if name != "llama_benchy":
        return None
    a, b = before.get("ai") or {}, now.get("ai") or {}
    said = lambda v: "not recorded" if v is None else v
    differ = [f"{k} {said(a.get(k))} -> {said(b.get(k))}" for k in b if a.get(k) != b.get(k)]
    return {"level": "block", "code": "ai_settings", "message": "Different settings: " + ", ".join(differ) + "."} \
        if differ else None


def speculative_issue(name: str, before: Mapping, now: Mapping) -> Optional[dict]:
    """Owner 2026-11-27: a run with MTP is never compared with one without (Qwen3.8 27B: 28.5 tok/s off, about 37.7
    on). Not recorded on one side (before 2026-11-27): not compared either, LM Studio may have turned it on."""
    if not name.startswith("llama_benchy"):
        return None
    a, b = before.get("speculative"), now.get("speculative")
    if a == b:
        return None
    if a is None or b is None:
        return {"level": "block", "code": "speculative_unknown",
                "message": "MTP (speculative decoding) not recorded for the "
                           + ("earlier run (before 2026-11-27): LM Studio may have turned it on"
                              if a is None else "run now") + "."}
    return {"level": "block", "code": "speculative", "message": f"Different MTP: {a} -> {b}."}


BRIGHT = re.compile(r"Built-in screen: on, ([\d% to]+) bright")


def screen_brightness(runs: List[Mapping]) -> Optional[str]:
    """The built-in screen's brightness in the measured runs of the idle power test, from their notes ("44%", or
    "30% / 44%" when it changed between them); None when not recorded or without such a screen."""
    found = {m.group(1) for r in runs if r.get("status") == "completed" and not r.get("is_warmup")
             for m in [BRIGHT.search(str(r.get("note") or ""))] if m}
    return " / ".join(sorted(found, key=lambda t: int(t.split("%")[0]))) or None


def brightness_issue(name: str, before: Mapping, now: Mapping) -> Optional[dict]:
    """The screen's watts are in the idle power result: 4.46 W at 30% stood against 5.08 W at 44% as a "real"
    difference (StarLite, owner 2026-12-27). Another brightness, or one that changed in the test, is not compared."""
    if name != "idle_power":
        return None
    a, b = screen_brightness(before.get("runs") or []), screen_brightness(now.get("runs") or [])
    if a == b and (a is None or a.count("%") == 1):
        return None
    return {"level": "block", "code": "screen_brightness",
            "message": f"screen brightness {a or 'not recorded'} then, {b or 'not recorded'} now, "
                       "and its watts are in the result"}


DEVICE = re.compile(r"\bDevice:\s*([^;]+)")


def used_card(side: Mapping) -> Optional[str]:
    """The graphics card the test says it ran on, when it is one of this PC's cards by name; else None (Linux drivers
    and OpenCL name a card their own way)."""
    from app.library.attribution import clean_name
    said = {clean_name(m.group(1)) for r in side.get("runs") or [] if r.get("status") == "completed"
            for m in [DEVICE.search(str(r.get("note") or ""))] if m}
    cards = {clean_name(g.get("name")) for g in _hardware(side.get("manifest")).get("gpus") or []}
    return said.pop() if len(said) == 1 and said <= cards else None


def card_issue(before: Mapping, now: Mapping) -> Optional[dict]:
    """ASUS TUF A15, 2026-12-29: Geekbench's Vulkan test on the RTX stood against its run on the built-in graphics."""
    a, b = used_card(before), used_card(now)
    if not a or not b or a == b:
        return None
    return {"level": "block", "code": "graphics_card", "message": f"Different graphics card: {a} -> {b}."}


def _unit(runs: List[Mapping]) -> str:
    units = [r.get("unit") for r in runs if r.get("status") == "completed" and r.get("unit")]
    return units[-1] if units else ""


def effective_game_settings(manifest: Optional[Mapping]) -> Optional[Dict[str, object]]:
    """Every setting the game ran with, as far as the app knows: what its settings file held before the run
    ("before": all settings the app reads, also those it does not change, like DLSS, frame generation, ray tracing)
    with the values the app forced on top (minus refused ones), or the values the owner entered. None: unknown."""
    rs = (manifest or {}).get("run_settings") if isinstance(manifest, Mapping) else None
    record = (rs or {}).get("game_settings") if isinstance(rs, Mapping) else None
    if not isinstance(record, Mapping):
        return None
    if isinstance(record.get("declared"), Mapping):
        return dict(record["declared"])
    before = record.get("before") if isinstance(record.get("before"), Mapping) else {}
    requested = record.get("requested") if isinstance(record.get("requested"), Mapping) else {}
    refused = record.get("refused") if isinstance(record.get("refused"), Mapping) else {}
    forced = {k: v for k, v in requested.items() if k not in refused}
    # what a forced preset writes itself is no longer what the file held before (Tomb Raider on the ASUS TUF A15,
    # 2026-12-30: two sessions at Highest were told apart by the shadows the file had before them)
    from app.games.settings_file import written_with
    replaced = written_with(rs.get("steam_app_id"), forced)
    values = {k: v for k, v in before.items() if k not in replaced}
    values.update(forced)
    return values or None


def _capture_seconds(manifest: Optional[Mapping]):
    rs = (manifest or {}).get("run_settings") if isinstance(manifest, Mapping) else None
    return rs.get("capture_seconds") if isinstance(rs, Mapping) else None


def _is_game(name: str, *manifests) -> bool:
    from data.test_catalog import TEST_INFO
    return (TEST_INFO.get(name, {}).get("group") == "game" or "builtin_benchmark" in name
            or any(isinstance((m or {}).get("run_settings"), Mapping) and "steam_app_id" in m["run_settings"]
                   for m in manifests if isinstance(m, Mapping)))


def _show(value) -> str:
    return "-" if value is None else str(value)


def game_settings_issue(name: str, before: Optional[Mapping], now: Optional[Mapping], noted_before=None,
                        noted_now=None) -> Optional[dict]:
    """A game's FPS depends on every setting (DLSS / FSR, frame generation, ray or path tracing, preset,
    resolution...): any difference makes the scores not comparable and is named; unknown settings are a warning.
    A setting known on one side only is named as unknown (owner, 2026-10-19)."""
    if not _is_game(name, before, now):
        return None
    a, b = effective_game_settings(before), effective_game_settings(now)
    if a is None and b is None:
        a, b = noted_before, noted_now
    if a is None or b is None:
        return {"level": "warn", "code": "game_settings_unknown",
                "message": "The game's settings are not known for both runs (DLSS, ray tracing, preset...): the "
                           "scores may come from different settings."}
    differ = [f"{k} {_show(a[k])} -> {_show(b[k])}" for k in sorted(set(a) & set(b)) if a[k] != b[k]]
    from app.games.settings_file import written_with
    app_id = next((m["run_settings"].get("steam_app_id") for m in (now, before) if isinstance(m, Mapping)
                   and isinstance(m.get("run_settings"), Mapping)), None)
    same = [k for k in set(a) & set(b) if a[k] == b[k] and a[k] not in (None, "Custom")]
    one_side = sorted((set(a) ^ set(b)) - written_with(app_id, same))      # the same preset: its own parts too
    # far heavier than the other levels: beside a session whose level was not kept it said "faster" or "slower" of two
    # different things (owner 2026-12-29: Psycho against a session of 11 November, drawn with Ultra)
    if "ray_tracing" in one_side and (level := a.get("ray_tracing", b.get("ray_tracing"))) in ("Psycho", "Overdrive"):
        differ.append(f"ray_tracing {level}, its level not recorded in the other session")
    seconds = _capture_seconds(before), _capture_seconds(now)
    if seconds[0] is not None and seconds[1] is not None and seconds[0] != seconds[1]:
        differ.append(f"measured time {seconds[0]} s -> {seconds[1]} s")
    if differ:
        return {"level": "block", "code": "game_settings",
                "message": "Different game settings: " + ", ".join(differ) + "."}
    if one_side:
        return {"level": "warn", "code": "game_settings_partly_unknown",
                "message": "Known for one run only: " + ", ".join(one_side) + "."}
    return None


POWER_KEY = "tel_on_battery_avg"         # % of the run on battery (app/telemetry/sources.PsutilSource)


def power_label(shares, start=None) -> Optional[str]:
    """"charger", "battery" or "mixed" from each run's share of time on battery; without readings, the check before
    the session ("on battery (87%)" / "plugged in"); None on a desktop. Owner 2026-12-13: a test condition, not a
    fault (laptops often lower power limits on battery), so results are compared only with the same power."""
    known = [v for v in shares if v is not None]
    if known:
        return "charger" if all(v == 0 for v in known) else "battery" if all(v == 100 for v in known) else "mixed"
    if start:
        return "battery" if str(start).startswith("on battery") else "charger"
    return None


MODE_KEY = "tel_power_mode_avg"           # POWER_MODES code of the run (app/telemetry/sources.power_mode)


def mode_label(values) -> Optional[str]:
    """The power mode the runs had ("Balanced"...), "changed" when they differ, None when not read."""
    from app.telemetry.sources import POWER_MODES
    known = {round(v, 2) for v in values if v is not None}
    if not known:
        return None
    return POWER_MODES.get(known.pop(), "changed") if len(known) == 1 else "changed"


def browser_kind(runs: List[Mapping]) -> Optional[str]:
    """Which browser a web test ran in ("Chrome", "Chromium", "Edge"), None for any other test. GEEKOM on CachyOS,
    2027-01-02: Speedometer in Chrome was 37% above Chromium of the same version, and the report read as if the PC had
    got faster."""
    for r in runs:
        found = re.search(r"Browser: [^;]*?\(([^)]+)\)", str(r.get("note") or ""))
        if found:
            name = found.group(1).lower()
            return "Chromium" if "chromium" in name else "Edge" if "edge" in name else "Chrome"
    return None


def start_power(manifest: Optional[Mapping]) -> Optional[str]:
    items = (((manifest or {}).get("conditions") or {}).get("items")) or []
    return next((str(i.get("value")) for i in items if isinstance(i, Mapping) and i.get("name") == "Power"), None)


def _driver_shares(db, runs: List[Mapping], key: str = "tel_cpu_driver_avg") -> List[float]:
    """The drivers' share of the CPU in each measured run (owner 2026-12-13: the baseline for report_set's drivers
    check is the same test under the same load on this PC, not the PC at rest). Any other run reading with key."""
    out = []
    for r in runs:
        if r.get("is_warmup") or r.get("status") != "completed" or not hasattr(db, "get_result_metrics"):
            continue
        try:
            from app.metrics_summary import metrics_dict
            v = (metrics_dict(db.get_result_metrics(r["id"])).get(key) or {}).get("value")
        except Exception:
            v = None
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out.append(float(v))
    return out


def _score_values(db, name: str, runs: List[Mapping]) -> dict:
    """{label: [each run's value]} of a test that gives several results in each run (app/report_set.SCORES), else {}."""
    from app.metrics_summary import metrics_dict
    from app.report_set import SCORES, scores
    if not hasattr(db, "get_result_metrics") or not any(re.fullmatch(test, name) for test, _ in SCORES):
        return {}
    runs = [dict(r, metrics=metrics_dict(db.get_result_metrics(r["id"]))) for r in runs]
    return {s["label"]: [v for _, v in s["values"]] for s in scores(name, runs)}


def run_again(db, manifest: Optional[Mapping], runs: List[Mapping]) -> bool:
    """Other programs or drivers were busy during these runs of one test: its report says Run again (app/trust.py).
    shortcut: drivers are judged against the session's own runs, not its earlier ones; pass those too if a report
    and this ever disagree."""
    from app.export import typed_only
    from app.metrics_summary import metrics_dict
    from app.report_set import busy_runs
    if not hasattr(db, "get_result_metrics"):
        return False
    runs = [dict(r, metrics=metrics_dict(db.get_result_metrics(r["id"]))) for r in typed_only(runs)]
    return any(busy_runs({"runs": runs, "manifest": manifest}, name) for name in {r["benchmark_name"] for r in runs})


def earlier_comparisons(db, session: Mapping, manifest: Optional[Mapping], runs: List[Mapping]) -> List[dict]:
    """One row per test of this session that has earlier results on this PC:
    {benchmark, unit, now: mean, earlier: [{session_id, name, created_at, mean, runs, version}], compare: {...},
    usual: this session against 3 or more earlier ones (app/stats.against_sessions), else None,
    left_out: [the sessions marked Run again]}; earlier is empty when all of them are."""
    from app.compare import compare_benchmark
    if pc_key(manifest) is None and not _hardware(manifest).get("unit_id"):
        return []
    is_test = bool(session.get("is_test"))
    grouped: Dict[str, List[Mapping]] = {}
    for run in runs:
        grouped.setdefault(run["benchmark_name"], []).append(run)
    now_sides = {n: _side(g, manifest, is_test) for n, g in grouped.items()}

    def with_ai(name, side, group):
        if name == "llama_benchy":
            side["ai"] = ai_settings(group, {n for r in group for n in db.get_result_metrics(r["id"])})
        return side
    for n, g in grouped.items():
        with_ai(n, now_sides[n], g)
    wanted = {n for n, s in now_sides.items() if (s["summary"].get("stats") or {}).get("mean") is not None}
    if not wanted:
        return []
    found: Dict[str, List[dict]] = {n: [] for n in wanted}
    left_out: Dict[str, List[dict]] = {n: [] for n in wanted}
    others: Dict[str, List[dict]] = {n: [] for n in wanted}      # a game's or llama-benchy's sessions with other settings
    now_power = {n: power_label(_driver_shares(db, grouped[n], POWER_KEY), start_power(manifest)) for n in wanted}
    now_mode = {n: mode_label(_driver_shares(db, grouped[n], MODE_KEY)) for n in wanted}
    sessions = [s for s in db.search_sessions(include_test=True)
                if s["id"] != session.get("id") and bool(s.get("is_test")) == is_test
                and str(s.get("created_at") or "") < str(session.get("created_at") or "")
                and set(s.get("benchmarks") or ()) & wanted][:SESSIONS_SCANNED]
    for s in sessions:                      # newest first
        if all(len(v) >= HISTORY_LIMIT for v in found.values()):
            break
        other_manifest = db.get_session_manifest(s["id"])
        if not same_pc(other_manifest, manifest):
            continue
        other_runs: Dict[str, List[Mapping]] = {}
        for run in db.get_runs(s["id"], include_test=True):
            if run["benchmark_name"] in wanted:
                other_runs.setdefault(run["benchmark_name"], []).append(run)
        for name, group in other_runs.items():
            if len(found[name]) >= HISTORY_LIMIT:
                continue
            side = with_ai(name, _side(group, other_manifest, is_test), group)
            mean = (side["summary"].get("stats") or {}).get("mean")
            if mean is None:
                continue
            power = power_label(_driver_shares(db, group, POWER_KEY), start_power(other_manifest))
            if power and now_power[name] in ("charger", "battery") and power != now_power[name]:
                continue                    # battery vs charger: not the same conditions (owner 2026-12-13)
            mode = mode_label(_driver_shares(db, group, MODE_KEY))
            if mode and now_mode[name] and "changed" not in (mode, now_mode[name]) and mode != now_mode[name]:
                continue                    # another power mode (Balanced vs Best performance)
            browsers = {browser_kind(group), browser_kind(grouped[name])} - {None}
            if len(browsers) > 1:
                continue                    # another browser: the test measures it as much as the PC
            issue = (game_settings_issue(name, other_manifest, manifest, side["noted"], now_sides[name]["noted"])
                     or ai_settings_issue(name, side, now_sides[name])
                     or brightness_issue(name, side, now_sides[name]) or card_issue(side, now_sides[name]) or {})
            if issue.get("code") == "game_settings_unknown":
                continue                    # its settings were not recorded: it says nothing beside any (owner 2026-12-27)
            if run_again(db, other_manifest, group):
                left_out[name].append({"session_id": s["id"], "driver": _driver_shares(db, group)})
                continue
            rooms = _driver_shares(db, group, "tel_room_temperature_avg")
            # a game: only its sessions with these settings, when there are any (RDR2 with DLSS had its earlier range
            # from the runs without it too, 2026-12-22); the others take no place, or a line of several settings
            # would push the same ones out
            block = issue.get("level") == "block"
            if block and len(others[name]) >= HISTORY_LIMIT:
                continue
            (others if block else found)[name].append({"session_id": s["id"], "name": s.get("name"), "created_at": s.get("created_at"),
                                "mean": mean, "runs": side["summary"].get("included"), "version": side["version"],
                                "driver": _driver_shares(db, group), "side": side,
                                "scores": _score_values(db, name, group),
                                "room": sum(rooms) / len(rooms) if rooms else None})
    rows = []
    found = {n: found[n] or others[n] for n in wanted}
    for name in sorted(n for n in wanted if found[n] or left_out[n]):
        if not found[name]:
            rows.append({"benchmark": name, "unit": _unit(grouped[name]), "changes": [], "earlier": [], "compare": {},
                         "now": now_sides[name]["summary"]["stats"]["mean"], "left_out": left_out[name]})
            continue
        same = [e for e in found[name] if e["side"]["speculative"] == now_sides[name]["speculative"]]
        if name.startswith("llama_benchy") and same:     # only runs with the same MTP setting, when there are any
            found[name] = same
        issues = {e["session_id"]: game_settings_issue(name, e["side"]["manifest"], manifest, e["side"]["noted"],
                                                       now_sides[name]["noted"]) for e in found[name]}
        latest = found[name][0]
        before = latest.pop("side")
        result = compare_benchmark(name, before, now_sides[name])
        for issue in [i for i in (issues[latest["session_id"]],
                                  ai_settings_issue(name, before, now_sides[name]),
                                  brightness_issue(name, before, now_sides[name]),
                                  card_issue(before, now_sides[name]),
                                  speculative_issue(name, before, now_sides[name])) if i]:
            result["issues"].append(issue)
            if issue["level"] == "block":
                result["status"] = "not_comparable"
            elif result["status"] == "ok":
                result["status"] = "warning"
        changes = setup_changes(before["manifest"], manifest) + engine_change(before["runs"], grouped[name])
        if changes:                         # named, not blocking: the change may be the point (owner 2026-12-16)
            result["issues"].append({"level": "info", "code": "setup_changed",
                                     "message": "Changed since then: " + ", ".join(changes) + "."})
        for e in found[name][1:]:
            e.pop("side", None)
        rows.append({"benchmark": name, "unit": _unit(grouped[name]), "changes": changes,
                     "now": now_sides[name]["summary"]["stats"]["mean"], "earlier": found[name],
                     "left_out": left_out[name],
                     "usual": against_sessions(now_sides[name]["summary"]["scores"], [e["mean"] for e in found[name]]),
                     "compare": {k: result.get(k) for k in ("status", "delta_percent", "issues", "difference")}})
    return rows
