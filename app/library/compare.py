"""Compare parts of the results library (phase 5): two or more parts side by side, test by test.

For each part and test the result shown is the one on the newest driver the part has a result for, the newest date
on that driver (plan, "Compare rules"). Windows results line up with Windows ones and Linux with Linux; one part's
Windows results against its Linux ones is a comparison of its own (owner, 2026-10-24). What does not compare cleanly
is said, not hidden: another benchmark version or settings, one run only, a noisy result. Also one part across
its drivers (a drop after an update shows), every part ranked by one test, and filters by OS and kind of device. Pure, so
the screen and the HTML report show the same thing.
"""

import html
import re
import statistics
from datetime import datetime
from typing import Dict, List, Mapping, Optional

from app import blender_public
from app.library import failures, games, view
from app.library.index import device_name
from app.library.package import browser_settings, fingerprint_of
from app.trust import short, uneven
from app.stats import CLOSE, MIN_RUNS, REAL, SMALLEST_PERCENT, difference, difference_text, interval_text

LOWER_IS_BETTER = {"s", "sec", "seconds", "ms", "min", "minutes", "wh"}  # time to finish, energy used: less is better
IDLE_POWER = "idle_power"                        # app/idle_power.py
NO_WORD_KINDS = ("power", "efficiency")          # one number made from the runs: no run scores of its own
SKIP_KINDS = {"info", "stress", "failed"}                                          # text and load checks: no score to line up
SET_ASIDE = ("WSL", "virtual machine", "emulated")        # never in a ranking (owner, 2026-10-21)
CHARGER = "charger"
USUAL_RESULTS, USUAL_PCS = 5, 3          # fewer say too little about a test's usual spread


def condition(p: Mapping) -> Optional[str]:
    """The power the result was measured on, for its ranking (owner 2026-12-13, replacing "never on battery" of
    2026-10-21): "charger" (desktops too), "battery · <mode>" ranked only with the same, None when it changed
    between or during runs (in no ranking)."""
    r = p.get("result") or {}
    source = r.get("power") or ("battery" if "on battery" in (p["attribution"].get("flags") or []) else CHARGER)
    if source == "mixed" or r.get("power_mode") == "changed":
        return None
    return CHARGER if source == CHARGER else f"battery · {r.get('power_mode') or 'mode unknown'}"
# A stress test is compared by the power it drew (owner, 2026-10-27): its own score is a load check. No part is
# "best" there: less power can be thriftier or held back by a lower limit.
POWER = (("tel_cpu_package_power_avg", "CPU power, average"), ("tel_cpu_package_power_max", "CPU power, peak"),
         ("tel_gpu0_power_avg", "GPU power, average"), ("tel_gpu0_power_max", "GPU power, peak"),
         ("tel_plug_power_avg", "whole device power (plug), average"),
         ("tel_plug_power_max", "whole device power (plug), peak"))
ROOM_GAP = 3.0      # °C between rooms worth a note: parts follow the room about 1:1, two thermometers differ by about 1
TOTAL = "CPU + GPU power, average"      # peaks are not added: the CPU's and the GPU's need not come at one moment


def _metric(p: Mapping, name: str) -> Optional[float]:
    value = (((p["result"].get("metrics") or {}).get(name)) or {}).get("mean")
    return value if isinstance(value, (int, float)) else None


def power(results: List[Mapping]) -> List[Mapping]:
    """The results, each stress test followed by one result per power reading it has, any other test by one per
    efficiency it has (plan 3.2; in memory only)."""
    out = []
    for p in results:
        out.append(p)
        if p.get("deleted"):
            continue
        if p["attribution"].get("kind") != "stress":
            for e in p["result"].get("efficiency") or []:
                label = f'{"energy" if e["lower"] else "per watt"}, {e["part"]}'
                out.append(dict(p, attribution=dict(p["attribution"], kind="efficiency",
                                                    test_id=f"{_test_key(p)[0]}:{label}"),
                                test=dict(p["test"], name=f"{_test_name(p)}: {label}", unit=e["unit"]),
                                result=dict(p["result"], mean=e["value"], noisy=False)))
            continue
        values = [(label, _metric(p, name)) for name, label in POWER]
        cpu, gpu = values[0][1], values[2][1]
        if cpu is not None and gpu is not None:
            values.append((TOTAL, cpu + gpu))
        for label, value in values:
            if value is None:
                continue
            q = dict(p, attribution=dict(p["attribution"], kind="power", test_id=f"{_test_key(p)[0]}:{label}"),
                     test=dict(p["test"], name=f"{_test_name(p)}: {label}", unit="W", no_best=True),
                     result=dict(p["result"], mean=value, noisy=False))
            out.append(q)
    return out


def lower_is_better(unit: Optional[str], test_id: str = "") -> bool:
    """Watts are the result only of the idle power test; everywhere else they are a reading with no better side."""
    return test_id == IDLE_POWER or (unit or "").strip().lower() in LOWER_IS_BETTER


def os_family(pkg: Mapping) -> str:
    """'Windows', 'Linux', 'macOS' or '' (not recorded), from the result's context or its PC."""
    name = ((pkg["attribution"].get("context") or {}).get("os") or ((pkg["pc"].get("os") or {}).get("name")) or "")
    low = name.lower()
    if not low:
        return ""
    if "windows" in low:
        return "Windows"
    if "mac" in low or "darwin" in low:
        return "macOS"
    return "Linux"


def _test_key(pkg: Mapping) -> tuple:
    a = pkg["attribution"]
    test = a.get("test_id") or pkg["test"]["id"]
    if games.of(pkg):                   # the game + build + resolution + preset level
        test = f"{test}@{pkg['test'].get('fingerprint')}#{a.get('part')}"
    elif view.ai_settings(pkg):         # llama-benchy with chosen settings: the same model and settings only
        test = f"{test}@{view.ai_settings(pkg)}"
    return (test, os_family(pkg), pkg["test"].get("unit") or "")


def _test_name(pkg: Mapping) -> str:
    """The test's name without the ' - Linux' an imported result carries (the OS has its own column)."""
    return re.sub(r" - (Linux|Windows|macOS)$", "", view.full_name(pkg))


def _pick(pkgs: List[Mapping]) -> Mapping:
    return view.pick(pkgs)


def _scorable(p: Mapping) -> bool:
    # "3DMark" alone: which of its tests it was is not known (before 2026-12-31), so it is like no other
    return (not p.get("deleted") and p["test"]["id"] != "d3dmark" and p["attribution"].get("kind") not in SKIP_KINDS
            and isinstance(p["result"].get("mean"), (int, float)))


def _scores(results: List[Mapping], key: str) -> List[Mapping]:
    """The part's results that have a score to line up."""
    return [p for p in results if p["attribution"]["part_key"] == key and _scorable(p)]


def _difference(a: Mapping, b: Mapping) -> Optional[dict]:
    """b's runs against a's (app/stats.difference); None for a number without run scores of its own."""
    if a["attribution"].get("kind") in NO_WORD_KINDS:
        return None
    return difference(a["result"].get("scores") or [], b["result"].get("scores") or [])


def usual_spread(results: List[Mapping], test_id: str) -> Optional[dict]:
    """How much the runs of a test usually differ (lab step 3 item 5, vault "Plan - typical spread per test
    (2026-12-23)"): the standard deviation of each result's runs in % of their average, the middle one of each PC,
    then the middle one of the PCs, so a PC measured often does not decide alone and one bad day does not count much.
    A PC on Windows and on Linux counts as two. Every version and setting of the test together. None under 5 results or 3 PCs, and for a number made from
    the runs. "noisy": over the smallest difference the app calls real, whichever PC is left out."""
    if ":" in test_id:                          # watts, efficiency: no run scores of its own
        return None
    test_id = test_id.split("@")[0]             # a game's key names its settings too
    by_pc: Dict[str, List[float]] = {}
    for p in results:
        a, r = p["attribution"], p["result"]
        if (a.get("test_id") or p["test"]["id"]) != test_id or not _scorable(p) or p.get("old_session") \
                or a.get("kind") or (p["test"].get("group") == "battery"):
            continue
        trust, scores = r.get("trust") or "", r.get("scores") or []
        # runs disturbed, on changing power, or held at one frame rate: not the test's own spread
        if len(scores) < MIN_RUNS or min(scores) <= 0 or condition(p) is None \
                or trust.startswith("Run again") or "a frame limit held it" in trust:
            continue
        by_pc.setdefault(view.unit_of(p), []).append(100 * statistics.stdev(scores) / statistics.mean(scores))
    count = sum(map(len, by_pc.values()))
    if count < USUAL_RESULTS or len(by_pc) < USUAL_PCS:
        return None
    each = [statistics.median(v) for v in by_pc.values()]
    noisy = all(statistics.median(each[:n] + each[n + 1:]) > SMALLEST_PERCENT for n in range(len(each)))
    return {"percent": statistics.median(each), "low": min(each), "high": max(each), "results": count,
            "pcs": len(each), "noisy": noisy}


def with_word(text: str, found: Optional[Mapping]) -> str:
    """"+5.8%" and whether it is real."""
    return f"{text} · {difference_text(found)}" if found else text


def device_kind(pkg: Mapping) -> str:
    return (pkg["pc"].get("device") or {}).get("kind") or ""


def filtered(results: List[Mapping], os: str = "", kind: Optional[str] = None, rt: str = "",
             upscaling: str = "") -> List[Mapping]:
    """Only one OS family ('' = all) and one kind of device (None = all, '' = not recorded); games: ray tracing
    and upscaling ('' any, 'on', 'off')."""
    return [p for p in results if (not os or os_family(p) == os) and (kind is None or device_kind(p) == kind)
            and games.passes(p, rt, upscaling)]


def _line(p: Mapping, with_os: bool = True) -> tuple:
    """The line of a comparison a result stands on."""
    k = _test_key(p)
    k = k if with_os else (k[0], "", k[2])
    options = games.option_set(p)               # a game lines up only with the same options (owner 2026-12-22)
    return k + (options,) if options else k


def _chosen(pkgs: List[Mapping], with_os: bool = True) -> Dict[tuple, Mapping]:
    by_test: Dict[tuple, List[Mapping]] = {}
    for p in pkgs:
        by_test.setdefault(_line(p, with_os), []).append(p)
    return {k: _pick(v) for k, v in by_test.items()}


def compare(results: List[Mapping], part_keys: List[str], names: Optional[Mapping[str, str]] = None) -> dict:
    """{"parts": [{key, name}], "rows": [...]}. Each row is one test on one OS: its result per part (None where the
    part has none), the % difference to the first part, the best part, and notes. Tests all parts have come first."""
    names = names or {}
    results = power(results)
    parts, chosen, devices = [], {}, view._device_keys(results)
    cannot, dead = failures.games_not_run(results), {}
    for key in part_keys:
        own = [p for p in results if p["attribution"]["part_key"] == key]
        # a whole device: what its processor, card, RAM and drive measured too (owner 2026-12-23: two PCs lined up on
        # their stress tests only), a game once, not again under its CPU
        mine = own + [p for p in results if p["attribution"]["part_key"] != key and not p["attribution"].get("paired")
                      and (p["pc"].get("system_key") or devices.get(p["pc"]["unit_id"])) == key]
        if not mine:
            continue
        parts.append({"key": key, "name": view.part_name(own, names) if own
                      else names.get(key) or view.device_said(mine) or device_name(mine[0]["pc"])})
        chosen[key] = _chosen([p for p in mine if _scorable(p)])
        dead[key] = {_line(p): failures.said(p) for p in mine if any(p is x for x in cannot)}
    return {"mode": "parts", "title": " vs ".join(p["name"] for p in parts), "parts": parts,
            "rows": _rows(parts, chosen, dead)}


def options_compare(results: List[Mapping], names: Optional[Mapping[str, str]] = None) -> List[dict]:
    """One device's games, each with its own results on different options side by side (owner 2026-12-22): what
    upscaling, frame generation and ray tracing change there. An upscaled result is measured against native with the
    same ray tracing, native with ray tracing against native without it. Only results of one PC on one kind of
    power; a game with one set of options has nothing to line up."""
    groups: Dict[tuple, Dict[tuple, List[Mapping]]] = {}
    for p in results:
        options, on = games.option_set(p, exact=True), condition(p)
        if options and on and _scorable(p):
            groups.setdefault((_test_name(p).lower(), _test_key(p), view.unit_of(p), on), {}) \
                .setdefault(options, []).append(p)
    out, devices = [], view._device_keys(results)
    several = len({view.pc_name(p, names or {}, devices) for sets in groups.values() for ps in sets.values()
                   for p in ps}) > 1
    for (_, key, _unit, on), sets in sorted(groups.items()):
        if len(sets) < 2:
            continue
        picks = {o: _pick(sets[o]) for o in sorted(sets, key=games.set_order)}
        drivers = {o: view.driver_label(p) for o, p in picks.items()}
        lines = []
        for o, p in picks.items():
            against = (o[0], "Off", "Off") if o[1:] != ("Off", "Off") else ("Off", "Off", "Off")
            base = picks.get(against) if against != o else None
            mean = p["result"]["mean"]
            lines.append({"name": games.set_name(o), "mean": mean, "text": view._number(mean),
                          "date": (p["session"].get("created_at") or p.get("created_at") or "")[:10],
                          "driver": drivers[o] if len(set(drivers.values())) > 1 else "",
                          "against": games.set_name(against) if base else "", "playable": games.playable(p),
                          "diff": (mean / base["result"]["mean"] - 1) * 100 if base and base["result"]["mean"]
                          else None,
                          "difference": _difference(base, p) if base else None})
        out.append({"test": _test_name(next(iter(picks.values()))), "os": key[1], "unit": key[2],
                    "power": "" if on == CHARGER else on, "lines": lines,
                    "pc": view.pc_name(next(iter(picks.values())), names or {}, devices) if several else ""})
    return out


def os_compare(results: List[Mapping], part_key: str, names: Optional[Mapping[str, str]] = None) -> dict:
    """One part's Windows results against its Linux ones, test by test (owner, 2026-10-24)."""
    results = power(results)
    mine = [p for p in results if p["attribution"]["part_key"] == part_key]
    if not mine:
        return {"mode": "os", "parts": [], "rows": []}
    name = view.part_name(mine, names or {})
    parts, chosen = [], {}
    for family in ("Windows", "Linux"):
        key = f"{part_key}|{family}"
        parts.append({"key": key, "name": f"{name} ({family})"})
        chosen[key] = _chosen([p for p in _scores(results, part_key) if os_family(p) == family], with_os=False)
    rows = _rows(parts, chosen)
    for row in rows:
        row["os"] = "Windows vs Linux"
    return {"mode": "os", "title": f"{name}: Windows vs Linux", "parts": parts, "rows": rows}


def device_systems(results: List[Mapping], names: Optional[Mapping[str, str]] = None) -> List[dict]:
    """The rows of os_compare for each part, only where one device ran the test on both (owner 2026-12-22: Windows
    against Linux says something only on the same device)."""
    devices = view._device_keys(results)
    groups: Dict[tuple, List[Mapping]] = {}
    for p in results:
        device = p["pc"].get("system_key") or devices.get(p["pc"]["unit_id"]) or p["pc"]["unit_id"]
        groups.setdefault((device, p["attribution"]["part_key"]), []).append(p)
    rows = [r for (_, part), mine in groups.items() for r in os_compare(mine, part, names)["rows"] if r["all"]]
    return sorted(rows, key=lambda r: (view.test_order(r["test"]), games.set_order(r["options"]) if r["options"] else ()))


def drivers_compare(results: List[Mapping], part_key: str, names: Optional[Mapping[str, str]] = None) -> dict:
    """One part on each driver (or firmware, browser) it was tested with, oldest first: the difference is against
    the oldest, so a drop after an update shows as a minus."""
    results = power(results)
    mine = [p for p in results if p["attribution"]["part_key"] == part_key]
    if not mine:
        return {"mode": "drivers", "title": "", "parts": [], "rows": []}
    name = view.part_name(mine, names or {})
    by_label: Dict[str, List[Mapping]] = {}
    for p in _scores(results, part_key):
        by_label.setdefault(view.driver_label(p), []).append(p)

    def order(label):
        known = label not in ("-", "driver unknown")
        return (known, view._version_key(label), min(q["session"].get("created_at") or q.get("created_at") or ""
                                                      for q in by_label[label]))
    labels = sorted(by_label, key=order)
    parts = [{"key": f"{part_key}|{label}", "name": label} for label in labels]
    chosen = {f"{part_key}|{label}": _chosen(by_label[label]) for label in labels}
    rows = _rows(parts, chosen)
    for row in rows:                                    # the column already says "driver unknown"
        row["notes"] = [n for n in row["notes"] if not n.startswith("driver unknown")]
    return {"mode": "drivers", "title": f"{name}: " + (" vs ".join(labels) or "no results"), "parts": parts,
            "rows": rows}


def tests(results: List[Mapping]) -> List[tuple]:
    """[(test key, 'name (OS)')] of every test with a score, for the ranking list."""
    out = {}
    for p in power(results):
        if _scorable(p):
            key = _test_key(p)
            by = {"cpu": " - processors", "gpu": " - graphics cards"}.get(p["attribution"].get("part"), "") \
                if games.of(p) else ""
            on = condition(p)
            if on and on != CHARGER:            # its own ranking: battery results only, same power mode
                out.setdefault(key + (on,), f"{_test_name(p)}{by} ({key[1] or 'OS not recorded'}, on {on})")
            out.setdefault(key, f"{_test_name(p)}{by} ({key[1] or 'OS not recorded'})")
    return sorted(out.items(), key=lambda kv: kv[1].lower())


def ranking(results: List[Mapping], test_key: tuple, names: Optional[Mapping[str, str]] = None,
            options: Optional[tuple] = None) -> dict:
    """Every part with a result of the test on that OS, best first (its newest driver). Results run in WSL, a VM,
    emulated, or whose power changed between runs are set aside and counted; battery results rank only with battery results in the same power mode (test_key[3]).
    A game ranks one set of options at a time (owner 2026-12-22): options, else the first it has, native without ray
    tracing; "sets" are the ones to choose from."""
    names = names or {}
    results = power(results)
    ranked, aside = [], 0
    test_key = tuple(test_key)
    wanted = test_key[3] if len(test_key) > 3 else CHARGER
    for p in results:
        if not _scorable(p) or _test_key(p) != test_key[:3]:
            continue
        on = condition(p)
        if any(f in (p["attribution"].get("flags") or []) for f in SET_ASIDE) or on is None:
            aside += 1
            continue
        if on != wanted:                        # in its own ranking (charger, or battery in that mode)
            continue
        ranked.append(p)
    sets = sorted({o for o in map(games.option_set, ranked) if o}, key=games.set_order)
    if options not in sets:
        options = sets[0] if sets else None
    by_part: Dict[str, List[Mapping]] = {}
    for p in ranked:
        if games.option_set(p) == options:
            by_part.setdefault(p["attribution"]["part_key"], []).append(p)
    picks = {k: _pick(v) for k, v in by_part.items()}
    devices = view._device_keys(results)
    lower = lower_is_better(test_key[2], test_key[0])
    order = sorted(picks, key=lambda k: picks[k]["result"]["mean"], reverse=not lower)
    parts = [{"key": k, "name": view.part_name([q for q in results if q["attribution"]["part_key"] == k], names)}
             for k in order]
    rows = _rows(parts, {k: {test_key[:3]: picks[k]} for k in order}) if parts else []
    # too close to call with the first of a place: the same place ("2="), so nobody shares one with a real leader
    places, first = [], 0
    for n, k in enumerate(order):
        same = n and (_difference(picks[order[first]], picks[k]) or {}).get("word") == CLOSE
        first = first if same else n
        places.append(first + 1)
    places = [f"{p}=" if places.count(p) > 1 else str(p) for p in places]
    # after the last place, without one: the devices that cannot run the game at these settings (owner 2026-12-30)
    dead = {p["attribution"]["part_key"]: p for p in failures.games_not_run(results)
            if _test_key(p) == test_key[:3] and games.option_set(p) == options
            and p["attribution"]["part_key"] not in picks
            and not any(f in (p["attribution"].get("flags") or []) for f in SET_ASIDE)}
    dead = [{"key": k, "name": view.part_name([q for q in results if q["attribution"]["part_key"] == k], names),
             "text": failures.said(p)} for k, p in dead.items()]
    test = rows[0]["test"] if rows else str(test_key[0])
    where = test_key[1] or 'OS not recorded'
    return {"mode": "ranking", "title": f"Ranking: {test} ({where}{'' if wanted == CHARGER else ', on ' + wanted})"
            + (f", {games.set_name(options)}" if options else ""),
            "parts": parts,
            "does_not_run": sorted(dead, key=lambda d: d["name"].lower()),
            "rows": rows, "places": places, "set_aside": aside, "options": options, "sets": sets,
            "pcs": [view.pc_name(picks[k], names, devices) for k in order]}


def _screen(p: Mapping) -> Optional[str]:
    s = (p.get("run") or {}).get("screen") or {}
    return f"{s['width']}x{s['height']}" if s.get("width") and s.get("height") else None


def _ai(p: Mapping) -> Optional[str]:
    ai = (p.get("run") or {}).get("ai") or {}
    return " ".join(str(ai[k]) for k in ("backend", "quantization") if ai.get(k)) or None


def _limit(p: Mapping) -> Optional[str]:
    limit = (p.get("run") or {}).get("cpu_power_limit") or {}
    return " ".join(f"{k} {limit[k]:g}" for k in sorted(limit) if limit.get(k) is not None) or None


def _features(p: Mapping) -> Optional[str]:
    f = (p.get("run") or {}).get("features") or {}
    if "gamemode_running" in f:
        return "GameMode " + ("running" if f["gamemode_running"] else "not running")
    names = (("game_mode", "Game Mode"), ("gpu_scheduling", "GPU scheduling"), ("memory_integrity", "memory integrity"))
    return ", ".join(f"{label} {'on' if f[k] else 'off'}" for k, label in names if f.get(k) is not None) or None


def _driver_settings(p: Mapping) -> Optional[str]:
    found = (p.get("run") or {}).get("driver_settings")
    if found is None:
        return None
    return "; ".join(f"{maker} {s['name']} = {s['value']}" for maker, settings in found.items()
                     for s in settings) or "none changed"


def _drivers_at_rest(p: Mapping) -> Optional[str]:
    from app.environment.conditions import DRIVER_CORE_LIMIT, DRIVER_LIMIT
    run = p.get("run") or {}
    whole, core = run.get("driver_cpu_idle"), run.get("driver_core_idle")
    if whole is None:
        return None
    return "busy" if whole > DRIVER_LIMIT or (core or 0) > DRIVER_CORE_LIMIT else "normal"


def power_mode(p: Mapping) -> str:
    """The system's power mode in the runs, "" when not recorded (owner 2026-12-24: said beside each result, no
    classes). Named in full: "Balanced" alone is an upscaler's setting too."""
    mode = (p.get("result") or {}).get("power_mode")
    return "" if not mode else "Power mode changed" if mode == "changed" else f"Power mode: {mode}"


def run_notes(present: List[Mapping]) -> List[str]:
    """What the results ran with that is not the same (owner, 2026-11-19): the screen for graphics tests, the power
    plan, an AI test's backend and quantization; since phase 2.3 (2026-12-03) the Windows features, the graphics
    driver settings changed from their defaults and drivers busy at rest. Said also when one result recorded it and
    another did not."""
    group = (present[0]["test"].get("group") or "") if present else ""
    checks = [("build of the program", lambda p: (p.get("run") or {}).get("program_build")),
              ("power plan", lambda p: (p.get("run") or {}).get("power_plan")), ("CPU power limit", _limit),
              ("Windows features", _features), ("driver time at rest", _drivers_at_rest)]
    if group in ("gpu", "game"):
        checks.append(("driver settings", _driver_settings))
    if group == "gpu":
        checks.insert(0, ("screen", _screen))
        checks.append(("Mesa", lambda p: (p.get("run") or {}).get("mesa")))
        checks.insert(1, ("size drawn at", lambda p: (p.get("run") or {}).get("drawn_at")))
    if group == "battery":              # owner 2026-12-13: a full run's start (98 % reads ~2 % shorter than 100 %)
        checks.append(("battery start", lambda p: (lambda v: f"{v:.0f} %" if v is not None else None)(
            ((p.get("run") or {}).get("battery") or {}).get("start_percent"))))
    if group == "storage":
        checks.append(("file system", lambda p: (p.get("run") or {}).get("file_system")))
    if group == "ai":
        checks.insert(0, ("AI backend and quantization", _ai))
        # llama-benchy's word picking, fixed from 2026-11-27: older results picked at random (steadier now)
        checks.insert(1, ("AI sampling", lambda p: ((p.get("run") or {}).get("ai") or {}).get("sampling")))
        checks.insert(2, ("speculative decoding", lambda p: ((p.get("run") or {}).get("ai") or {}).get("speculative")))
    notes = []
    for label, get in checks:
        values = [get(p) for p in present]
        known = sorted({v for v in values if v})
        if len(known) > 1:
            notes.append(f"another {label}: " + " / ".join(known))
        elif known and None in values:
            notes.append(f"{label} not recorded for some (older results)")
    if group == "idle":                 # the built-in screen's watts are in the result; a desktop has no such screen
        bright = [(p.get("run") or {}).get("screen_brightness") for p in present
                  if (p.get("run") or {}).get("screen_brightness")
                  or ((p.get("pc") or {}).get("device") or {}).get("kind") == "laptop"]
        if len(set(bright)) > 1 or None in bright:
            notes.append("screen brightness (its watts are in the result): "
                         + " / ".join(sorted({b or "not recorded for some" for b in bright})))
    modes = sorted({p["result"].get("power_mode") for p in present if p.get("result")} - {None, "", "changed"})
    if len(modes) > 1:
        notes.append("another power mode: " + " / ".join(modes))
    rooms = [v for v in (_metric(p, "tel_room_temperature_avg") for p in present if p.get("result")) if v is not None]
    if rooms and max(rooms) - min(rooms) >= ROOM_GAP:
        notes.append(f"another room temperature: {min(rooms):.0f} to {max(rooms):.0f} °C")
    return notes


def _rows(parts: List[dict], chosen: Mapping[str, Mapping[tuple, Mapping]],
          dead: Optional[Mapping[str, Mapping[tuple, str]]] = None) -> List[dict]:
    """dead: {part: {line: what is said in place of a number}}, for a game a device cannot run."""
    rows = []
    for test_key in {k for c in chosen.values() for k in c}:
        picked = [chosen[p["key"]].get(test_key) for p in parts]
        said = [None if p else ((dead or {}).get(part["key"]) or {}).get(test_key) for part, p in zip(parts, picked)]
        first = next(p for p in picked if p)
        lower = lower_is_better(test_key[2], test_key[0])
        means = [p["result"]["mean"] if p else None for p in picked]
        base = means[0]
        cells, notes, one_run, old = [], [], [], []
        for part, p, mean in zip(parts, picked, means):
            if p is None:
                cells.append(None)
                continue
            diff = (mean - base) / base * 100 if base and p is not picked[0] else None
            r = p["result"]
            cells.append({"mean": mean, "text": view._number(mean), "diff": diff,
                          "difference": _difference(picked[0], p) if diff is not None else None, "runs": r.get("runs"),
                          "accuracy": r.get("accuracy") or "", "software": view.software(p),
                          "variant": "; ".join(x for x in (p["attribution"].get("variant"), games.options_text(p),
                                                         power_mode(p)) if x),
                          "power_mode": power_mode(p),
                          "options": games.options_text(p), "playable": games.playable(p),
                          "public": blender_public.of(p),
                          "date": (p["session"].get("created_at") or p.get("created_at") or "")[:10],
                          "package_id": p["package_id"]})
            if r.get("runs") == 1 or "low confidence" in (r.get("accuracy") or ""):
                one_run.append(part["name"])
            if r.get("noisy"):
                why = uneven(r.get("cv_percent"), r.get("runs") or 0, bool(r.get("trust_rule")))
                notes.append(f"{part['name']}: noisy ({short(why) or 'spread over 3%'})")
            if p.get("old_session"):
                old.append(part["name"])
        present = [p for p in picked if p]
        if one_run:
            notes.insert(0, "low confidence: all of them (one run, or imported)" if len(one_run) == len(present) > 1
                         else "low confidence (one run, or imported): " + ", ".join(one_run))
        if old:
            notes.append("driver unknown (older session): " + ", ".join(old))
        if len({p["test"].get("version") for p in present if p["test"].get("version")}) > 1:
            notes.append("another benchmark version: not the same test")
        # read from the saved settings, not the saved fingerprint: older packages hashed every field (owner, 2026-11-17)
        if len({p["test"].get("fingerprint") if games.of(p) else
                fingerprint_of(p["test"]["id"], browser_settings(p))
                for p in present if p["test"].get("fingerprint")}) > 1:
            notes.append("other settings: not the same test")
        notes += run_notes(present)
        valued = [m for m in means if m is not None]
        best = lead = None                      # the lead: the best against the next, + is faster
        if len(valued) > 1:
            order = sorted((i for i, m in enumerate(means) if m is not None), key=lambda i: means[i], reverse=not lower)
            top, rest = picked[order[0]], [picked[i] for i in order[1:]]
            ahead = [_difference(top, p) if lower else _difference(p, top) for p in rest]
            lead = ahead[0]
            if not first["test"].get("no_best") and all(d is None or d["word"] == REAL for d in ahead):
                best = order[0]
        rows.append({"test": _test_name(first), "os": test_key[1], "unit": test_key[2], "lower_is_better": lower,
                     "key": test_key[:3], "options": test_key[3] if len(test_key) > 3 else None,
                     "group": first["test"].get("group") or "", "cells": cells, "best": best, "lead": lead,
                     "no_best": bool(first["test"].get("no_best")),
                     "dead": said, "all": all(c or d for c, d in zip(cells, said)), "notes": notes})
    rows.sort(key=lambda r: (not r["all"], view.test_order(r["test"]), r["os"],
                             games.set_order(r["options"]) if r["options"] else (), r["key"]))
    return rows


def _e(value) -> str:
    return html.escape(str(value), quote=True)


def report_html(result: Mapping, now: Optional[str] = None) -> str:
    """One page that stands on its own: a table and a bar per part for each test, light or dark like the system."""
    parts = result["parts"]
    when = now or datetime.now().isoformat(timespec="minutes").replace("T", " ")
    title = result.get("title") or " vs ".join(p["name"] for p in parts)
    blocks = []
    for row in result["rows"]:
        values = [c["mean"] for c in row["cells"] if c]
        top = max(values) if values else 0
        bars = []
        for i, (part, cell) in enumerate(zip(parts, row["cells"])):
            if cell is None:
                bars.append(f'<div class="bar-row"><span class="who">{_e(part["name"])}</span>'
                            f'<span class="none">{_e(row["dead"][i] or "no result")}</span></div>')
                continue
            width = cell["mean"] / top * 100 if top else 0
            between = interval_text(cell["difference"])
            change = "" if cell["diff"] is None else with_word(f"{cell['diff']:+.1f}%", cell["difference"])
            diff = f' <span class="diff">{_e(change)}</span>' if change else ""
            best = " best" if row["best"] == i else ""
            detail = ", ".join(x for x in (cell["playable"][0] if cell["playable"] else "", f"95% interval {between}" if between else "", cell["accuracy"], cell["software"] if cell["software"] != "-" else "",
                                           cell["variant"], cell["date"],
                                           blender_public.said(cell["public"]) if cell["public"] else "") if x)
            bars.append(f'<div class="bar-row"><span class="who">{_e(part["name"])}</span>'
                        f'<span class="track"><span class="bar{best}" style="width:{width:.1f}%"></span></span>'
                        f'<span class="val">{_e(cell["text"])} {_e(row["unit"])}{diff}</span>'
                        f'<span class="detail">{_e(detail)}</span></div>')
        bars += [f'<div class="bar-row"><span class="who">{_e(d["name"])}</span><span class="none">{_e(d["text"])}'
                 '</span></div>' for d in result.get("does_not_run") or ()]
        better = ("power drawn: no best" if row.get("no_best") else
                  "lower is better" if row["lower_is_better"] else "higher is better")
        notes = "".join(f"<li>{_e(n)}</li>" for n in row["notes"])
        blocks.append(f'<section><h2>{_e(row["test"])}<span class="os">{_e(row["os"] or "OS not recorded")}'
                      f' &middot; {better}</span></h2>{"".join(bars)}'
                      + (f'<ul class="notes">{notes}</ul>' if notes else "") + "</section>")
    first = _e(parts[0]["name"]) if parts else ""
    return (
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{_e(title)}</title><style>"
        ":root{--bg:#f6f7fb;--panel:#fff;--text:#172033;--muted:#5b6478;--line:#d8dde8;--bar:#9db3ea;"
        "--best:#2456d6;--warn:#9a6700}"
        "@media (prefers-color-scheme:dark){:root{--bg:#10141c;--panel:#171d29;--text:#eef2fb;--muted:#a7b0c5;"
        "--line:#2b3447;--bar:#3c5288;--best:#7aa2ff;--warn:#e3b341}}"
        "body{margin:0;padding:24px 16px;background:var(--bg);color:var(--text);"
        "font-family:system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif;line-height:1.45}"
        "main{max-width:980px;margin:0 auto}h1{margin:0 0 4px;font-size:22px}"
        ".sub{color:var(--muted);margin:0 0 20px}"
        "section{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:14px 16px;"
        "margin:0 0 12px}h2{font-size:16px;margin:0 0 10px}.os{color:var(--muted);font-weight:400;"
        "font-size:13px;margin-left:10px}"
        ".bar-row{display:grid;grid-template-columns:minmax(120px,220px) 1fr auto;gap:4px 12px;"
        "align-items:center;margin:6px 0}"
        ".track{height:14px;background:var(--line);border-radius:7px;overflow:hidden}"
        ".bar{display:block;height:100%;background:var(--bar);border-radius:7px}.bar.best{background:var(--best)}"
        ".val{font-variant-numeric:tabular-nums;white-space:nowrap}.diff{color:var(--muted)}"
        ".detail{grid-column:2/4;color:var(--muted);font-size:12px}.none{color:var(--muted);grid-column:2/4}"
        ".notes{margin:8px 0 0;padding-left:18px;color:var(--warn);font-size:13px}"
        "@media (max-width:600px){.bar-row{grid-template-columns:1fr auto}.who{grid-column:1/3}"
        ".detail,.none{grid-column:1/3}}"
        "</style></head><body><main>"
        f"<h1>{_e(title)}</h1>"
        f'<p class="sub">DetailsBench results library, {_e(when)}. Each column shows its result on the newest '
        f"driver it was tested with. Differences are against {first}. Real: the whole 95% interval of the runs is "
        "past 1%. Too close to call: the runs do not show it. Not known: fewer than 3 runs. "
        + {"os": "The same part on Windows and on Linux.",
           "drivers": "The same part on each driver it was tested with, oldest first.",
           "ranking": "Every part with a result of this test, best first. Results run in WSL, a virtual machine, "
                      "emulated or with the power changed between runs are left out; battery results have their own ranking."}.get(result.get("mode"),
                                                                 "Windows results are compared with Windows, Linux "
                                                                 "with Linux.") + "</p>"
        + ("".join(blocks) or "<p>These parts have no results to compare.</p>")
        + "</main></body></html>")
