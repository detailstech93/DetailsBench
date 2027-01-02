"""What the library screen shows (phase 4), from the index's packages: the parts by kind, and each part's results
with their driver, accuracy and the PC they ran on. Pure, so the screen only lays it out."""

import re
from typing import Dict, List, Mapping, Optional

from app import blender_public
from app.history import REMOTE_ADAPTER
from app.library import failures, games
from app.library.package import browser_settings
from app.trust import HEAT_RULE, IDLE_RULE, TYPED, shown

KINDS = (("system", "Devices"), ("cpu", "Processors"), ("gpu", "Graphics cards"), ("memory", "Memory"),
         ("storage", "Storage"))
CONTEXT_KEYS = (("driver", "Driver"), ("firmware", "Firmware"), ("browser", "Browser"), ("ai_runtime", "AI runtime"),
                ("bios", "BIOS"), ("proton", "Proton"))


def device_said(pkgs: List[Mapping]) -> Optional[str]:
    """The name a device gave itself (Advanced, Name on reports), from its newest result that has one."""
    own = [p for p in pkgs if p["pc"].get("name") and not str(p["pc"].get("unit_id")).startswith("imported-")]
    return max(own, key=lambda p: p.get("created_at") or "")["pc"]["name"] if own else None


def part_name(pkgs: List[Mapping], names: Mapping[str, str]) -> str:
    """The owner's name in the library, else the one given on the device itself, else the name of the part's first
    result (a build keeps the date it was first tested)."""
    key = pkgs[0]["attribution"]["part_key"]
    if names.get(key):
        return names[key]
    given = [names[j] for p in pkgs for j in [p["attribution"].get("joined_from")] if j and names.get(j)]
    if given:                       # the name given to the imported device it joined (BC-250, 2026-12-15)
        return given[0]
    said = device_said(pkgs) if pkgs[0]["attribution"]["part"] == "system" else None
    if said:
        return said
    first = min(pkgs, key=lambda p: p.get("created_at") or "")
    return first["attribution"]["part_name"]


def parts(results: List[Mapping], names: Mapping[str, str]) -> Dict[str, List[dict]]:
    """{kind: [{key, name, results, deleted, unnamed}]} sorted by name; deleted results count apart."""
    by_key: Dict[str, List[Mapping]] = {}
    for pkg in results:
        by_key.setdefault(pkg["attribution"]["part_key"], []).append(pkg)
    devices, also, only = _device_keys(results), {}, {}
    for pkg in results:                     # a device's page holds all it ran (rows() below): counted with it
        device = pkg["pc"].get("system_key") or devices.get(pkg["pc"]["unit_id"])
        if device in by_key and device != pkg["attribution"]["part_key"]:
            also.setdefault(device, []).append(pkg)
        elif device and device not in by_key:   # a device with no device test of its own (BC-250, 2026-12-15)
            only.setdefault(device, []).append(pkg)
    out: Dict[str, List[dict]] = {k: [] for k, _ in KINDS}
    for key, pkgs in by_key.items():
        kind = pkgs[0]["attribution"]["part"]
        if kind not in out:
            continue
        out[kind].append({"key": key, "name": part_name(pkgs, names),
                          "results": sum(1 for p in pkgs + also.get(key, []) if not p.get("deleted")),
                          "deleted": sum(1 for p in pkgs + also.get(key, []) if p.get("deleted")),
                          "unnamed": "(not named yet)" in pkgs[0]["attribution"]["part_name"] and key not in names,
                          "kind": kind})
    from app.library.index import device_name
    for key, pkgs in only.items():
        out["system"].append({"key": key, "name": names.get(key) or device_said(pkgs) or device_name(pkgs[0]["pc"]),
                              "results": sum(1 for p in pkgs if not p.get("deleted")),
                              "deleted": sum(1 for p in pkgs if p.get("deleted")), "unnamed": False,
                              "kind": "system"})
    for kind in out:
        out[kind].sort(key=lambda p: p["name"].lower())
    return out


def _version_key(text: Optional[str]):
    """'617.42' > '581.8': numbers compared as numbers, so the newest driver comes first."""
    return [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", text or "")]


def pick(pkgs: List[Mapping]) -> Mapping:
    """The result compared with other PCs: the one last chosen with "Use to compare" (owner 2026-12-16: one setup
    of a PC at a time), else the newest driver, then the newest date on it."""
    return max(pkgs, key=lambda p: (p.get("used") or "",
                                    _version_key((p["attribution"].get("context") or {}).get("driver")),
                                    p["session"].get("created_at") or p.get("created_at") or ""))


def setup(pkg: Mapping) -> Dict[str, Optional[str]]:
    """What a result's PC was set up with besides its parts; None where not recorded."""
    pc, run = pkg.get("pc") or {}, pkg.get("run") or {}
    mem, os_ = pc.get("memory") or {}, pc.get("os") or {}
    gb = lambda v: f"{v:g} GB" if isinstance(v, (int, float)) else None
    return {"RAM installed": gb(mem.get("installed_gb")), "RAM usable": gb(mem.get("usable_gb")),
            "graphics memory": " + ".join(f"{v} MB" for v in mem.get("graphics_mb") or []) or None,
            "GPU driver": "; ".join(d for d in run.get("gpu_drivers") or [] if not d.startswith(REMOTE_ADAPTER)) or None, "Mesa": run.get("mesa"),
            "OS": " ".join(str(os_[k]) for k in ("name", "version") if os_.get(k)) or None,
            "kernel": os_.get("kernel"), "BIOS": (pc.get("device") or {}).get("bios"),
            "power plan": run.get("power_plan")}


def setup_changes(before: Mapping, now: Mapping) -> List[str]:
    """"name old -> new" for what both results recorded and differs."""
    a, b = setup(before), setup(now)
    return [f"{k} {a[k]} -> {b[k]}" for k in a if a[k] is not None and b[k] is not None and a[k] != b[k]]


def _setups(pkgs: List[Mapping]) -> Dict[str, dict]:
    """{package id: {"changed": text or None, "in_comparisons": True/False/None}} for one PC's results of one test:
    what changed since its result before, and, when it had more than one setup, whether it is the one compared
    with other PCs."""
    pkgs = sorted(pkgs, key=lambda p: p["session"].get("created_at") or p.get("created_at") or "")
    out, several = {}, False
    for before, now in zip([None] + pkgs[:-1], pkgs):
        changes = setup_changes(before, now) if before else []
        text = None
        if changes:
            several = True
            a, b = before["result"].get("mean"), now["result"].get("mean")
            delta = f"; {(b - a) / a * 100:+.1f}% vs then" if isinstance(a, (int, float)) and isinstance(b, (int, float)) and a else ""
            text = (f"setup changed since {(before['session'].get('created_at') or '')[:10]}: "
                    + ", ".join(changes) + delta)
        out[now["package_id"]] = {"changed": text, "in_comparisons": None}
    if several:
        chosen = pick([p for p in pkgs if not p.get("deleted")] or pkgs)["package_id"]
        for pid in out:
            out[pid]["in_comparisons"] = pid == chosen
    return out


def _number(value: Optional[float]) -> str:
    if value is None:
        return "-"
    return f"{value:,.0f}" if abs(value) >= 1000 else f"{value:,.2f}".rstrip("0").rstrip(".")


def ai_settings(pkg: Mapping) -> str:
    """What a llama-benchy result with chosen settings was asked, in words, "" for every other result. Two of them
    are the same test only when this is the same (owner 2026-12-27: five requests at once ranked with one)."""
    if (pkg["attribution"].get("test_id") or pkg["test"]["id"]) != "llama_benchy":
        return ""
    from app.history import MTP_BEFORE, scored_at
    ai = (pkg.get("run") or {}).get("ai") or {}
    model = str(ai.get("model") or (pkg["test"].get("settings") or {}).get("model") or "model not recorded")
    depth, at_once = scored_at((pkg.get("result") or {}).get("metrics") or {})
    return ", ".join((
        model, f"{ai['pp']} + {ai['tg']} tokens" if ai.get("pp") and ai.get("tg") else "tokens not recorded",
        f"depth {depth}, {at_once} at once" if at_once else "requests at once not recorded",
        ai.get("speculative") or MTP_BEFORE.get(model.lower()) or "MTP not recorded"))


def full_name(pkg: Mapping) -> str:
    """The test's name, with the settings chosen for the run where they make it another test."""
    chosen = ai_settings(pkg)
    return (pkg["test"].get("name") or pkg["test"]["id"]) + (f": {chosen}" if chosen else "")


def software(pkg: Mapping) -> str:
    ctx = pkg["attribution"].get("context") or {}
    text = "; ".join([f"{label} {ctx[k]}" for k, label in CONTEXT_KEYS if ctx.get(k)] + ran_with(pkg))
    return text or ("driver unknown" if pkg.get("old_session") else "-")      # phase 6: an older session


def ran_with(pkg: Mapping) -> List[str]:
    """The package's run block (a1ef799) as short texts: the screen (graphics and device tests), the power plan, the
    other programs at rest, an AI test's backend and quantization. Nothing for what was not recorded. Drivers are
    left out: the context's driver is shown already."""
    run = pkg.get("run") or {}
    out = []
    screen = run.get("screen") or {}
    if screen.get("width") and pkg["attribution"].get("part") in ("gpu", "system"):
        hz = f" {screen['refresh_hz']:g} Hz" if screen.get("refresh_hz") else ""
        out.append(f"screen {screen['width']}x{screen['height']}{hz}")
    if run.get("screen_brightness"):
        out.append(f"built-in screen {run['screen_brightness']} bright")
    if run.get("program_build"):
        out.append(run["program_build"])
    if run.get("drawn_at"):
        out.append(f"drawn at {run['drawn_at']}")
    room = (((pkg.get("result") or {}).get("metrics") or {}).get("tel_room_temperature_avg") or {}).get("mean")
    if isinstance(room, (int, float)):
        out.append(f"room {room:.1f} °C")
    if run.get("power_plan"):
        out.append(f"power plan {run['power_plan']}")
    if isinstance(run.get("other_cpu_idle"), (int, float)):
        out.append(f"other programs {run['other_cpu_idle']:.1f}% CPU at rest")
    if isinstance(run.get("driver_cpu_idle"), (int, float)):
        out.append(f"driver time {run['driver_cpu_idle']:.2f}% CPU at rest (busiest core {run.get('driver_core_idle') or 0:.1f}%)")
    elif isinstance(run.get("other_cpu_idle"), (int, float)):     # the rest was checked, without driver time
        out.append("driver time at rest not measured (before v0.1.24)")
    power = run.get("power_at_rest") or {}
    if power:
        from app.environment.conditions import POWER_PARTS
        out.append("at rest " + ", ".join(f"{label} {power[k]:.1f} W" for k, label in POWER_PARTS if k in power))
    f = run.get("features") or {}
    if "game_mode" in f:
        word = {True: "on", False: "off", None: "unknown"}
        out.append(f"Game Mode {word[f.get('game_mode')]}, GPU scheduling {word[f.get('gpu_scheduling')]}, "
                   f"memory integrity {word[f.get('memory_integrity')]}")
    for maker, settings in (run.get("driver_settings") or {}).items():
        out.append(f"{'NVIDIA game profile' if maker.endswith('profiles') else maker + ' driver'}: " + (", ".join(f"{x['name']} = {x['value']}" for x in settings) or "defaults"))
    limit = run.get("cpu_power_limit") or {}
    if limit.get("long_w") or limit.get("short_w"):
        out.append("CPU limit " + " / ".join(f"{limit[k]:g} W" for k in ("long_w", "short_w") if limit.get(k)))
    if limit.get("max_state_ac") is not None:
        out.append(f"max processor state {limit['max_state_ac']}% (battery {limit.get('max_state_dc')}%)")
    if run.get("mesa") and pkg["attribution"].get("part") in ("gpu", "system"):
        out.append(f"Mesa {run['mesa']}")
    if run.get("file_system") and (pkg.get("test") or {}).get("group") == "storage":
        out.append(f"file system {run['file_system']}")
    ai = run.get("ai") or {}
    out += [f"{label} {ai[k]}" for k, label in (("backend", "backend"), ("quantization", "quant")) if ai.get(k)]
    return out


def driver_label(pkg: Mapping) -> str:
    """The one version a part's results are told apart by: its driver, else firmware, BIOS or browser."""
    ctx = pkg["attribution"].get("context") or {}
    return next((f"{label} {ctx[k]}" for k, label in CONTEXT_KEYS if k != "ai_runtime" and ctx.get(k)),
                "driver unknown" if pkg.get("old_session") else "-")


def stress_text(pkg: Mapping) -> str:
    """Owner, 2026-10-24: under load, stable or not, how much it drew, how hot it got."""
    m = pkg["result"].get("metrics") or {}

    def mean(name):
        v = (m.get(name) or {}).get("mean")
        return v if isinstance(v, (int, float)) else None
    kind = pkg["attribution"]["part"]
    out = []
    for side, power, temp in (("cpu", "tel_cpu_package_power", "tel_cpu_temperature_hottest"),
                              ("gpu", "tel_gpu0_power", "tel_gpu0_temperature")):
        if kind not in (side, "system") or mean(f"{side}_stability") is None:
            continue
        bits = [f"steadiness {mean(f'{side}_stability'):.1f}%"]
        errors = mean(f"{side}_errors")
        if errors:
            bits.append(f"{errors:.0f} errors")
        if mean(f"{power}_avg") is not None:
            bits.append(f"{mean(f'{power}_avg'):.0f} W avg / {mean(f'{power}_max'):.0f} W max")
        if mean(f"{temp}_max") is not None:
            bits.append(f"{mean(f'{temp}_max'):.0f} C max")
        out.append(side.upper() + " " + ", ".join(bits))
    if mean("tel_plug_power_avg") is not None:
        out.append(f"whole device {mean('tel_plug_power_avg'):.0f} W avg / {mean('tel_plug_power_max'):.0f} W max")
    minutes = (pkg["test"].get("settings") or {}).get("stress_minutes")
    return (f"{minutes:g} min: " if minutes else "") + ("; ".join(out) or "no load numbers")


def _pc(device: Mapping) -> str:
    """'Dell Inc. XPS 15'; a maker that repeats as the model ('CWL CWL') once."""
    maker, model = device.get("maker"), device.get("model")
    return " ".join(x for x in (maker, model if model != maker else None) if x)


def unit_of(pkg: Mapping) -> str:
    """The unit a result ran on; after its system was installed again, the unit it was before (same_device.py)."""
    return pkg["pc"].get("same_unit") or pkg["pc"]["unit_id"]


def _device_keys(results: List[Mapping]) -> Dict[str, str]:
    """unit id -> its device's part key, from its device results (packages before system_key was kept)."""
    out: Dict[str, str] = {}
    for p in sorted(results, key=lambda p: p.get("created_at") or ""):
        if p["attribution"]["part"] == "system":
            out[p["pc"]["unit_id"]] = p["attribution"]["part_key"]
    return out


def pc_name(pkg: Mapping, names: Mapping[str, str], devices: Mapping[str, str]) -> str:
    """The device a result ran on: the owner's name for it, else maker + model, else its unit id."""
    return (names.get(pkg["pc"].get("system_key") or devices.get(pkg["pc"]["unit_id"], ""))
            or _pc(pkg["pc"].get("device") or {}) or pkg["pc"]["unit_id"])


def rest_checks(results: List[Mapping], part_key: str) -> List[dict]:
    """A device's watts in the 30-second checks before its tests (owner 2026-12-24: shown with care, never ranked
    with the idle power test): [{"os", "part", "watts" (the middle), "low", "high", "checks"}], one value per
    session, each system apart (Windows and Linux on one device)."""
    from statistics import median
    from app.environment.conditions import POWER_PARTS
    from app.library.compare import os_family
    devices, sessions = _device_keys(results), {}
    for p in results:
        power = (p.get("run") or {}).get("power_at_rest")
        if power and not p.get("deleted") and (p["pc"].get("system_key") or devices.get(p["pc"]["unit_id"])) == part_key:
            sessions[(p["pc"]["unit_id"], p["session"].get("id") or p["session"].get("created_at"))] = (os_family(p), power)
    out = []
    for system in sorted({s for s, _ in sessions.values()}):
        for key, label in POWER_PARTS:
            read = [w[key] for s, w in sessions.values() if s == system and isinstance(w.get(key), (int, float))]
            if read:
                out.append({"os": system, "part": "whole PC, on battery" if key == "battery_power" else label,
                            "watts": median(read), "low": min(read), "high": max(read), "checks": len(read)})
    return out


def then_said(result: Mapping) -> str:
    """The verdict of its day, where today's rule gives another one."""
    was = result.get("trust_then")
    return f"when measured: {shown(was)} (rule changed {IDLE_RULE if was == 'Trusted' else HEAT_RULE})" if was else ""


def rows(results: List[Mapping], part_key: str, names: Optional[Mapping[str, str]] = None) -> List[dict]:
    """One row per result of the part: newest driver first, then newest date. "Tested on" is the device's name
    in the library when the owner gave one."""
    names = names or {}
    devices = _device_keys(results)
    # a device's page holds everything run on it, its CPU's and card's results too, each marked measured or
    # imported (owner, 2026-11-17: the K10's measured results sat on its CPU and GPU pages, apart from its imports)
    device = part_key.startswith("system:")
    pkgs = [p for p in results if p["attribution"]["part_key"] == part_key
            or device and (p["pc"].get("system_key") or devices.get(p["pc"]["unit_id"])) == part_key]
    pkgs.sort(key=lambda p: (_version_key((p["attribution"].get("context") or {}).get("driver")),
                             p["session"].get("created_at") or p.get("created_at") or ""), reverse=True)
    pkgs.sort(key=full_name)
    groups: Dict[tuple, List[Mapping]] = {}
    for p in pkgs:
        if p["attribution"].get("kind") not in ("info", "stress", "failed"):
            groups.setdefault((unit_of(p), p["test"]["id"], p["test"].get("fingerprint"), ai_settings(p),
                               browser_settings(p).get("browser")), []).append(p)
    setups = {pid: s for g in groups.values() for pid, s in _setups(g).items()}
    out = []
    for p in pkgs:
        a, r = p["attribution"], p["result"]
        stress = a.get("kind") == "stress"
        flags = list(a.get("flags") or []) + (["noisy"] if r.get("noisy") else []) + list(a.get("guessed") or [])
        source = "imported" if p["pc"]["unit_id"].startswith("imported-") else "measured"     # the sheets' units
        if device and source not in flags:
            flags.insert(0, source)
        s = setups.get(p["package_id"]) or {}
        if s.get("in_comparisons") is not None:     # owner 2026-12-16: one setup of a PC compared with other PCs
            flags.insert(0, "USED to compare with other PCs" if s["in_comparisons"]
                         else "another setup: NOT used to compare with other PCs")
        if s.get("changed"):
            flags.append(s["changed"])
        public = blender_public.of(p)
        out.append({"package_id": p["package_id"], "test": full_name(p),
                    "result": (r.get("text") or "-") if a.get("kind") == "info" else stress_text(p) if stress
                    else failures.said(p) if a.get("kind") == "failed"
                    else f"{_number(r.get('mean'))} {p['test'].get('unit') or ''}".strip(),
                    "accuracy": "" if a.get("kind") == "failed" else
                    "; ".join(x for x in ("" if stress else r.get("accuracy"), shown(r.get("trust")), r.get("typed") and TYPED, then_said(r)) if x),
                    "then": then_said(r),
                    "software": software(p),
                    "variant": "; ".join(x for x in (a.get("variant"), games.options_text(p)) if x),
                    "options": games.options_text(p), "left_out": r.get("left_out") or [], "playable": games.playable(p), "public": public,
                    "pc": pc_name(p, names, devices),
                    "date": (p["session"].get("created_at") or p.get("created_at") or "")[:16].replace("T", " "),
                    "notes": ", ".join(flags + ([blender_public.said(public)] if public else [])), "stress": stress,
                    "deleted": p.get("deleted"), "in_comparisons": s.get("in_comparisons")})
    return out


def test_order(name: str) -> str:
    """A test's place in a list by name; Single-Core stands before Multi-Core, as on Geekbench's page."""
    return name.lower().replace(": single-core", ": 0")


def by_test(rows_: List[dict]) -> List[tuple]:
    """[(test, [its rows, newest first])] by test name: a test run more than once is one line that opens
    (owner, 2026-10-24)."""
    groups: Dict[str, List[dict]] = {}
    for r in rows_:
        groups.setdefault(r["test"], []).append(r)
    return [(test, sorted(rs, key=lambda r: r["date"], reverse=True)) 
            for test, rs in sorted(groups.items(), key=lambda g: test_order(g[0]))]
