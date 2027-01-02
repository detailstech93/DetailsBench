"""One package per finished test of a session: what the hardware results library stores (phase 3).

A package is a small JSON file written once and never edited: the PC (unit id, device, OS), the session, the test
(id, version, unit, the settings it ran with), where it is filed (app/library/attribution.py), and the result: the
mean of the measured runs (warm-ups, failed and cancelled runs left out, as in the reports), N, spread, min/max,
or why the test did not work (app/library/failures.py),
every measured score and the extra numbers' means. Its hash covers everything else, so a changed or cut file is
seen. Built from the session export (app/export.py), so it says the same as the session's report.
"""

import hashlib
import json
import math
import re
from collections import Counter
from datetime import datetime
from typing import Callable, List, Mapping, Optional, Tuple

from app import blender_public
from app.library import failures
from app.library.attribution import attribute, flags_of, system_part
from app.environment.driver_settings import for_test
from app.report_set import scores as each_score
from app.history import screen_brightness
from app.trust import by_average, corrections, is_typed, power, uneven, verdict

FORMAT = "detailsbench.library.package"
FORMAT_VERSION = 1
# Every app reads every package it can (owner, 2026-10-24): a newer app only ADDS fields, which an older one does
# not look at, so FORMAT_VERSION stays as it is. Only when the meaning of a field already there changes (mean
# becomes median, another unit) does READABLE_BY go up: an older app then leaves those packages out and says how
# many need a newer app, instead of comparing numbers that do not mean the same.
READABLE_BY = 1


def accuracy(n: int, cv: Optional[float]) -> str:
    if n <= 0:
        return "no measured run"
    if n == 1:
        return "1 run (low confidence)"
    return f"average of {n}" + (f" (+/-{cv:.1f}%)" if cv is not None else "")


def _finite(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def content_hash(package: Mapping) -> str:
    body = {k: v for k, v in package.items() if k != "hash"}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def safe_name(text) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(text))[:80] or "_"


def package_id(unit_id: str, session_id, test_id: str) -> str:
    return f"{safe_name(unit_id)}_s{session_id}_{safe_name(test_id)}"


def _settings(manifest: Mapping, test_id: str) -> dict:
    """What the test ran with, as far as the session recorded it: its entry in the manifest (version, model,
    drive, architecture) and the run settings that change scores."""
    entry = next((b for b in (manifest.get("benchmarks") or []) if b.get("name") == test_id), {}) or {}
    keep = {k: entry.get(k) for k in ("version", "architecture", "model", "drive", "comparable_to_native")
            if entry.get(k) is not None}
    run = manifest.get("run_settings") or {}
    if run.get("stress_minutes"):
        keep["stress_minutes"] = run["stress_minutes"]
    if run.get("ai_model"):
        keep["ai_model"] = run["ai_model"]
    return keep


# what changes a score, the only fields of a test's settings its fingerprint reads (owner, 2026-11-17: architecture,
# drive and the version are facts about the PC or have their own note; a field added later must not split a test)
REAL_SETTINGS = ("model", "ai_model", "stress_minutes", "prompt_book", "browser", "model_placement", "lmstudio_saved",
                 "puget_preset", "puget_major")


def browser_settings(pkg: Mapping) -> Mapping:
    """The saved settings of a package, and Edge said where a web test ran in it (until 2027-01-02 it could, and its
    file did not count it as a setting): an Edge result is not like a Google Chrome one."""
    settings = pkg["test"].get("settings") or {}
    browser = str(((pkg.get("attribution") or {}).get("context") or {}).get("browser") or "")
    return {**settings, "browser": "Edge"} if browser.startswith("Edg") else settings


def fingerprint_of(test_id: str, settings: Mapping) -> str:
    """The test's fingerprint from its real settings (and emulated, which a native run is not like)."""
    real = {k: settings[k] for k in REAL_SETTINGS if settings.get(k) is not None}
    if settings.get("comparable_to_native") is False:
        real["emulated"] = True
    return hashlib.sha256(json.dumps({"test": test_id, **real}, sort_keys=True, default=str).encode()).hexdigest()[:16]


AI_RUN_KEYS = ("tool", "tool_version", "model", "quantization", "arch", "backend", "device_type", "context_length",
               "gpu_layers", "pp", "tg", "depths", "concurrency", "sampling", "speculative", "lmstudio_saved")


DRAWN_AT = re.compile(r"[Dd]rawn at:? (\d+x\d+)")


def run_context(manifest: Mapping, hw: Mapping, ai_run: Optional[Mapping], note: Optional[str] = None,
                test_id: str = "") -> dict:
    """What the test ran on besides its parts (owner, 2026-11-19): the screen, the power plan, every GPU's driver, the
    other programs' CPU at rest and, for an AI test, its backend and quantization. None where it was not recorded
    (an older session), never a guess."""
    from app.automation.program_build import build_in
    conditions = manifest.get("conditions") or {}
    plan = next((i.get("value") for i in conditions.get("items") or [] if i.get("name") == "Power plan"), None)
    if plan is None:
        from app.by_hand import plan_of
        plan = plan_of(note)                # a program run by hand: no check before it
    drivers = [" ".join(str(x) for x in (g.get("name") or g.get("driver_name"), g.get("driver")) if x)
               for g in hw.get("gpus") or []]
    ai = {k: ai_run[k] for k in AI_RUN_KEYS if (ai_run or {}).get(k) is not None} if ai_run else None
    return {"screen": conditions.get("screen"), "power_plan": plan, "gpu_drivers": [d for d in drivers if d] or None,
            "other_cpu_idle": conditions.get("other_cpu_idle"), "ai": ai or None,
            "driver_cpu_idle": conditions.get("driver_cpu_idle"), "driver_core_idle": conditions.get("driver_core_idle"),
            "power_at_rest": conditions.get("power_at_rest"),      # plan 3.1: watts at rest, by part
            "features": conditions.get("features"), "driver_settings": for_test(conditions.get("driver_settings"), test_id),   # a game: its own profile only
            "cpu_power_limit": conditions.get("cpu_power_limit"), "mesa": conditions.get("mesa"),
            "file_system": conditions.get("data_file_system"),
            # the size a graphics tool printed it drew at (GravityMark, glmark2), from its result note
            "drawn_at": (DRAWN_AT.search(note or "") or [None, None])[1],
            "program_build": build_in(note)}      # 7-Zip: each Linux system builds its own


def memory_of(environment: Mapping, hw: Mapping) -> Optional[dict]:
    """RAM installed and usable and each card's own memory (owner 2026-12-16: the BC-250's graphics memory took 5.4 GB
    of its RAM, and the library could not tell those results apart). None when none was recorded."""
    ram = hw.get("ram") if isinstance(hw.get("ram"), Mapping) else {}
    usable = environment.get("ram_gb")
    usable = usable.get("value") if isinstance(usable, Mapping) else None
    graphics = [g["vram_mb"] for g in hw.get("gpus") or [] if isinstance(g, Mapping) and isinstance(g.get("vram_mb"), int)]
    out = {"installed_gb": ram.get("total_gb"), "usable_gb": usable, "graphics_mb": graphics or None}
    return out if any(v is not None for v in out.values()) else None


def work_curves(measured: List[Mapping]) -> Optional[List[dict]]:
    """A stress test's per-second work (% of its best second) of each measured run, so a dip can be matched to the
    other programs' share at that time (owner, 2026-11-19); None for other tests."""
    curves = []
    for run in measured:
        one = {name: [[t, round(v, 1)] for t, v in (s.get("points") or [])]
               for name, s in (run.get("series") or {}).items() if name.endswith("_work") and isinstance(s, Mapping)}
        if one:
            curves.append(one)
    return curves or None


def _display_name(manifest: Mapping, test_id: str) -> str:
    entry = next((b for b in (manifest.get("benchmarks") or []) if b.get("name") == test_id), {}) or {}
    from app.pro import pugetbench
    return entry.get("display_name") or pugetbench.name_of(test_id) or test_id


def _efficiency(group, unit, measured) -> list:
    """Plan 3.2: work per watt of the tested part and the whole PC, from each run's own power (app/efficiency.py)."""
    from app import efficiency as eff
    from app.test_report import IDLE_LOAD, _value
    if unit is None:
        return []
    loads = [_value(r, "tel_gpu0_load_avg") for r in measured]
    loads = [v for v in loads if v is not None]
    try:
        return eff.efficiency(group, unit, measured, _value,
                              gpu_idle=bool(loads) and max(loads) < IDLE_LOAD)
    except Exception:
        return []


def _each_score(export: Mapping) -> Tuple[Mapping, dict]:
    """(the export with each of a Geekbench AI test's three scores as a test of its own, {its id: the test's id}): it has
    no overall score, so each is ranked by itself."""
    from app.pro.geekbench_ai import MODES, SCORES
    from app.stats import summarize_runs
    scored = {r.get("benchmark_name") for r in export.get("runs") or [] if r.get("status") == "completed"}
    names = [n for n in export.get("summaries") or {} if n in MODES and n in scored]     # failed: one line, not three
    if not names:
        return export, {}
    manifest = dict(export.get("manifest") or {})
    runs = [r for r in export.get("runs") or [] if r.get("benchmark_name") not in names]
    entries = [b for b in manifest.get("benchmarks") or [] if b.get("name") not in names]
    summaries = {k: v for k, v in export["summaries"].items() if k not in names}
    metrics, source = dict(export.get("metric_summaries") or {}), {}
    for name in names:
        whole, of = metrics.pop(name, {}), [r for r in export.get("runs") or [] if r.get("benchmark_name") == name]
        for key, (suffix, label) in SCORES.items():
            one = f"{name}_{suffix}"
            mine = [dict(r, benchmark_name=one, score=((r.get("metrics") or {}).get(key) or {}).get("value"),
                         metrics={k: v for k, v in (r.get("metrics") or {}).items() if k not in SCORES}) for r in of]
            runs += mine
            summaries[one] = summarize_runs(mine)
            metrics[one] = {k: v for k, v in whole.items() if k not in SCORES}
            entries += [dict(b, name=one, display_name=(b.get("display_name") or name).replace("AI (", f"AI, {label} ("))
                        for b in manifest.get("benchmarks") or [] if b.get("name") == name]
            source[one] = name
    return dict(export, runs=runs, summaries=summaries, metric_summaries=metrics,
                manifest=dict(manifest, benchmarks=entries)), source


def build_packages(export: Mapping, read_ai_run: Callable[[str], Optional[dict]] = lambda test_id: None,
                   now: Optional[str] = None) -> Tuple[List[dict], List[Tuple[str, str]]]:
    """(packages, [(test id, why it is left out)]) for one session. A test with no measured run, one the library
    does not take (games for now, stress, the self-test), or a session without its PC's parts gives no package."""
    export, source = _each_score(export)
    manifest = export.get("manifest") or {}
    environment = manifest.get("environment") or {}
    hw = environment.get("hardware") or {}
    session = export.get("session") or {}
    left: List[Tuple[str, str]] = []
    if session.get("is_test"):
        return [], [("*", "a test session of the app")]
    if not hw.get("unit_id"):
        return [], [("*", "this session has no record of the PC's parts (made before 0.1.3)")]
    runs_by_test = {}
    for run in export.get("runs") or []:
        runs_by_test.setdefault(run.get("benchmark_name"), []).append(run)
    out = []
    for test_id, summary in sorted((export.get("summaries") or {}).items()):
        runs = runs_by_test.get(test_id, [])
        measured = [r for r in runs if not r.get("is_warmup") and r.get("status") == "completed"
                    and _finite(r.get("score")) and not r.get("is_test")]
        group = (measured or runs or [{}])[0].get("benchmark_type") or ""
        # a game's failed run is mostly its settings or its start: only what the device cannot run is kept
        dead = None if measured else (failures.game_did_not_run if group == "game" else failures.did_not_work)(
            runs, session.get("created_at"))
        if not measured and not dead:
            left.append((test_id, "no measured run"))
            continue
        settings = _settings(manifest, test_id)
        minutes = next((m.get("mean") for name, m in ((export.get("metric_summaries") or {}).get(test_id) or {}).items()
                        if name == "stress_minutes"), None)
        if minutes and "stress_minutes" not in settings:
            settings["stress_minutes"] = minutes        # a stress run compares only with one of the same length
        note = dead.pop("note", None) if dead else next((r.get("note") for r in measured if r.get("note")), None)
        if "Chromium, not Google Chrome" in (note or ""):
            settings["browser"] = "Chromium"            # web tests: never in one group with Google Chrome's
        from app.pro import pugetbench
        if pugetbench.name_of(test_id):
            settings.update(pugetbench.group_settings(note))
        emulated = settings.get("comparable_to_native") is False
        ai_run = read_ai_run(test_id) if group == "ai" else None
        if (ai_run or {}).get("prompt_book"):
            settings["prompt_book"] = ai_run["prompt_book"]     # llama-benchy on another version of its book
        if group == "ai":               # owner 2026-12-14: ranked apart, never with a model all on the card
            from app.ai import model_fit
            if model_fit.split((export.get("metric_summaries") or {}).get(test_id) or {}):
                settings["model_placement"] = "split: graphics card + PC memory"
            saved = (ai_run or {}).get("lmstudio_saved")
            if saved and not str(saved).startswith("none"):
                settings["lmstudio_saved"] = saved
        attr = attribute(source.get(test_id, test_id), group, hw, ai_run=ai_run, note=note,
                         drive=settings.get("drive"), flags=flags_of(environment, manifest.get("conditions"),
                                                                     emulated, power(export, test_id)["source"]))
        attr["test_id"] = test_id
        if dead:
            part = system_part(hw)
            if not attr["library"] and part and (group == "ai" or attr["why_not"].startswith("no ")):
                attr.update(part, library=True, why_not=None)       # its part is not known: the device
            attr.update(kind=failures.KIND, ranked=False)
        if not attr["library"]:
            left.append((test_id, attr["why_not"]))
            continue
        name = _display_name(manifest, test_id)
        group_of = settings
        if group == "game":
            from app.library import games
            if str(session.get("created_at") or "").replace(" ", "T") < games.FROM:
                left.append((test_id, "a game measured before its numbers were checked against the game's own "
                                      f"(the library takes games from {games.FROM.replace('T', ' ')} on)"))
                continue
            g = games.game_settings(name, note, bool(dead) or "whole benchmark" in (note or "")
                                    or test_id.endswith("_benchmark"), never_ran=bool(dead))
            if g is None:
                left.append((test_id, "not a built-in benchmark of a game the library takes, or its resolution or "
                                      "preset was not recorded"))
                continue
            settings["game"] = g
            name = games.group_name(name, g)
            group_of = {"game": [g[k] for k in ("game", "build", "resolution", "level")],
                        "version": settings.get("version")}
        stats, judged = (summary or {}).get("stats") or {}, verdict(export, test_id)
        cv = stats.get("cv_percent")
        units = {r.get("unit") for r in measured}
        unit = units.pop() if len(units) == 1 else "FPS" if dead and group == "game" else None
        fingerprint = (hashlib.sha256(json.dumps({"test": test_id, **group_of}, sort_keys=True,
                                                 default=str).encode()).hexdigest()[:16] if group == "game"
                       else fingerprint_of(test_id, settings))
        pkg = {
            "format": FORMAT, "format_version": FORMAT_VERSION, "readable_by": READABLE_BY,
            "package_id": package_id(hw["unit_id"], session.get("id"), test_id),
            "created_at": now or datetime.now().isoformat(timespec="seconds"),
            "app": export.get("app"),
            "pc": {"unit_id": hw["unit_id"], "name": hw.get("report_name"), "device": hw.get("device"),
                   "os": hw.get("os"),
                   "system_key": (system_part(hw) or {}).get("part_key"), "memory": memory_of(environment, hw)},
            "session": {k: session.get(k) for k in ("id", "name", "created_at")},
            "test": {"id": test_id, "name": name, "group": group, "version": (measured or runs)[0].get("benchmark_version"),
                     "unit": unit, "settings": settings,
                     "fingerprint": fingerprint},
            "attribution": attr,
            "run": run_context(manifest, hw, ai_run, note, test_id),
            "result": {"mean": stats.get("mean"), "median": stats.get("median"), "min": stats.get("min"),
                       "max": stats.get("max"), "stdev": stats.get("stdev"), "cv_percent": cv,
                       "runs": len(measured), "accuracy": accuracy(len(measured), cv),
                       "trust": judged["text"], "trust_reasons": judged["reasons"],
                       "power": power(export, test_id)["source"],          # battery / charger / mixed
                       "power_mode": power(export, test_id)["mode"],       # Balanced... / changed / None
                       "trust_rule": (export.get("manifest") or {}).get("trust_rule"),
                       "noisy": bool(uneven(cv, len(measured), by_average(export))),
                       "scores": [r["score"] for r in measured],
                       "run_numbers": [r.get("run_index") for r in measured],      # a failed run has readings too
                       "measured_at": [r.get("timestamp") for r in measured],
                       "metrics": (export.get("metric_summaries") or {}).get(test_id) or {},
                       "efficiency": _efficiency(group, unit, measured) or None},     # plan 3.2
        }
        bright = screen_brightness(measured) if test_id == "idle_power" else None
        if bright:                                  # the screen's watts are in the result
            pkg["run"]["screen_brightness"] = bright
        if is_typed(measured):                      # said beside the verdict
            pkg["result"]["typed"] = True
        fixed = [part for r in measured for part in corrections(r.get("note"))]
        if fixed:                                   # typed scores put right later, and what they were
            pkg["result"]["corrected"] = fixed
        if dead:                                    # no number: in no ranking, average or comparison
            pkg["result"] = {"mean": None, "runs": 0, "scores": [], "trust": "Did not work", **dead}
        elif failures.left_out(runs):               # why it has fewer runs than it should
            pkg["result"]["left_out"] = failures.left_out(runs)
        if test_id in source:                       # whose run folders hold its readings (app/library/readings.py)
            pkg["test"]["run_as"] = source[test_id]
        public = blender_public.kept(note)          # a Blender score's public results of its day
        if public:
            pkg["result"]["public"] = public
        each = {s["label"]: [v for _, v in s["values"]] for s in each_score(test_id, runs)[1:]}
        if each:                                    # the other scores' runs: app/library/scores.py
            pkg["result"]["each"] = each
        curves = work_curves(measured)
        if curves:
            pkg["result"]["work_per_second"] = curves
        pkg["hash"] = content_hash(pkg)
        out.append(pkg)
    return out, left


def battery_package(found: List[Mapping], hw: Mapping, app: Optional[Mapping] = None,
                    now: Optional[str] = None, pick: Optional[str] = None) -> Tuple[Optional[dict], Optional[str]]:
    """Plan 3.4: the battery test as a library result of the whole laptop (the system part). Quick: the trusted
    middle of the last 3 quick runs at one brightness (app/battery_test.trust); full: the newest full run.
    (package, None) or (None, why not)."""
    import statistics
    from app import battery_test as bt
    from app.library.attribution import attribute
    if not hw.get("unit_id"):
        return None, "the laptop's parts could not be read"
    # owner 2026-12-12: only the everyday test; the old idle runs never go to the library
    full = [r for r in found if r["mode"] == bt.FULL and r["done"] and r.get("work") == bt.EVERYDAY]
    # owner 2026-12-13: the row picked says which (a full run was never added while 3 trusted quick runs existed)
    if pick == bt.FULL and not full:
        return None, "no finished full run yet"
    if pick != bt.FULL and (bt.trust(found) or "").startswith("Trusted"):
        runs = bt.trusted_runs(found)
        test_id, name = "battery_quick", "Battery life (quick, 95 to 75 %)"
    elif full:
        runs, test_id, name = full[:1], "battery_full", "Battery life (full, until it shuts down)"
    else:
        return None, "no trusted quick result (3 runs within 5 %) and no finished full run yet"
    hours = [r["hours"] for r in runs]
    mean = statistics.mean(hours)
    cv = 100.0 * statistics.stdev(hours) / mean if len(hours) > 1 else None
    settings = {"brightness_percent": runs[0].get("brightness"), "round_seconds": bt.ROUND_SECONDS,
                "work": bt.EVERYDAY}
    attr = attribute(test_id, "battery", hw)
    if not attr["library"]:
        return None, attr["why_not"]
    started = runs[0].get("started") or ""
    session = {"id": "battery-" + started.replace(":", "").replace("-", "").replace("T", "_"), "name": name,
               "created_at": started}
    pkg = {
        "format": FORMAT, "format_version": FORMAT_VERSION, "readable_by": READABLE_BY,
        "package_id": package_id(hw["unit_id"], session["id"], test_id),
        "created_at": now or datetime.now().isoformat(timespec="seconds"), "app": app,
        "pc": {"unit_id": hw["unit_id"], "name": hw.get("report_name"), "device": hw.get("device"),
               "os": hw.get("os"),
               "system_key": (system_part(hw) or {}).get("part_key")},
        "session": session,
        "test": {"id": test_id, "name": name, "group": "battery", "version": "2", "unit": "h", "settings": settings,
                 "fingerprint": fingerprint_of(test_id, settings)},
        "attribution": attr,
        # owner 2026-12-13: a full run started below 100 % says so (the StarLite's charger stops at 98 %)
        "run": {"battery": {k: runs[0].get(k) for k in ("watts", "drain_per_hour", "wear_percent", "round_seconds",
                                                        "brightness", "start_percent", "power_plan")}},
        "result": {"mean": mean, "median": statistics.median(hours), "min": min(hours), "max": max(hours),
                   "stdev": statistics.stdev(hours) if len(hours) > 1 else None, "cv_percent": cv,
                   "runs": len(hours), "accuracy": accuracy(len(hours), cv),
                   "trust": "trusted" if test_id == "battery_quick" else "one run",
                   "power": "battery", "power_mode": runs[0].get("power_mode"),
                   "noisy": False, "scores": hours, "measured_at": [r.get("started") for r in runs],
                   "metrics": {"battery_watts": {"mean": statistics.mean(r["watts"] for r in runs if r.get("watts"))
                                                 if any(r.get("watts") for r in runs) else None, "unit": "W"}}},
    }
    pkg["hash"] = content_hash(pkg)
    return pkg, None


def completes(new: Mapping, old: Mapping) -> bool:
    """`new` is `old` with runs it missed: more runs, and every score of `old` still in it; or `old` with a typed score
    corrected, which it says beside what the score was; the only ways a result in the library may change (0df42f7
    packaged llama-benchy after 2 of its 3 runs; typed scores 2026-12-25). A verdict never changes in the file: today's
    is worked out from its numbers when it is read (app/trust.py verdict_today)."""
    before, after = ((p.get("result") or {}).get("scores") or [] for p in (old, new))
    was, now = (set((p.get("result") or {}).get("corrected") or ()) for p in (old, new))
    if now > was and len(after) >= len(before):
        return True
    return now >= was and len(after) > len(before) and not Counter(before) - Counter(after)


def check(package: Mapping, newest: int = FORMAT_VERSION) -> Optional[str]:
    """None when the package can be read by this app, else why not."""
    if package.get("format") != FORMAT:
        return "not a library package"
    needs = package.get("readable_by", package.get("format_version"))
    if not isinstance(needs, int) or needs > newest:
        return f"needs a newer app (its numbers mean something else in format {needs}): update the app to read it"
    if package.get("hash") != content_hash(package):
        return "the file was changed or cut after it was written"
    return None
