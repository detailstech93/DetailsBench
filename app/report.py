"""Render a standalone HTML benchmark session report.

One file: inline CSS, no scripts, no external resources; every input value is
escaped by esc(). Drafted by the local agent, reviewed.
"""

import html
import math
import re
from collections.abc import Mapping
from typing import Any, Optional

ENVIRONMENT_FIELDS = (
    ("os_name", "Operating system"),
    ("os_version", "OS version"),
    ("os_build", "OS build"),
    ("native_arch", "Architecture"),
    ("cpu", "CPU"),
    ("ram_gb", "RAM (GB)"),
    ("gpu", "GPU"),
    ("is_virtual_machine", "Virtual machine"),
)


def esc(value: Any) -> str:
    """Escape input text and neutralize colon-based forbidden substrings."""
    return html.escape(str(value), quote=True).replace(":", "&#58;")


def _mapping(value: Any) -> Optional[Mapping]:
    if isinstance(value, Mapping):
        return value
    return None


def _truthy(value: Any) -> bool:
    try:
        return bool(value)
    except Exception:
        return False


RETRY_NOTE = "Retry after a failed try ("
# technical errors put in plain words first; the program's own words follow in brackets (owner, 2026-11-14: "always
# write why it failed so that I understand it easily")
PLAIN_REASONS = (
    ("DevTools port within 60 s (it closed by itself with exit code 0",
     "The browser closed itself at once and started again as a normal user, so the test lost it (Chrome and Edge "
     "do this when the app runs as administrator)"),
    ("DevTools port", "The browser did not start for the test"),
    ("did not become healthy", "LM Studio could not load the model: it is probably too big for this computer's "
                               "memory; choose a smaller model"),
    ("Loading model", "LM Studio could not load the model: it is probably too big for this computer's memory; "
                      "choose a smaller model"),
    ("CL_OUT_OF_RESOURCES", "The graphics ran out of memory"),
    ("could not start", "The program could not be started"),
    ("UAC prompt was not answered", "Windows asked for permission and nobody answered"),
)


def failure_reason(note: Any) -> str:
    """Why a run did not give a result, in words the owner reads at once: the retry's own error, not the retry note
    ("Retry after a failed try (failed: X); Y" -> Y), with a plain sentence first for a technical error."""
    text = str(note or "").strip()
    if text.startswith(RETRY_NOTE):
        depth = 0
        for i in range(len(RETRY_NOTE) - 1, len(text)):
            depth += {"(": 1, ")": -1}.get(text[i], 0)
            if depth == 0:
                text = text[i + 1:].lstrip("; ").strip() or text
                break
    for found, plain in PLAIN_REASONS:
        if found in text and not text.startswith(plain):
            return f"{plain} ({text[:240]})"
    return text or "no result and no reason was recorded"


def _text(value: Any, default: str = "-") -> str:
    if value is None:
        return default
    if isinstance(value, str) and value == "":
        return default
    return esc(value)


def _format_number(value: Any) -> str:
    if value is None or isinstance(value, bool):
        return "-"
    if isinstance(value, (int, float)):
        try:
            if not math.isfinite(value):
                return "-"
            return f"{value:,.2f}"
        except Exception:
            return "-"
    return "-"


def _format_percent(value: Any) -> str:
    formatted = _format_number(value)
    if formatted == "-":
        return "-"
    return formatted + " %"


def _cv_text(cv) -> str:
    """The spread, with a word when the runs differ more than the limit (their average is less sure)."""
    from app.automation.runner import CV_LIMIT_PERCENT
    text = _format_percent(cv)
    if isinstance(cv, (int, float)) and not isinstance(cv, bool) and cv > CV_LIMIT_PERCENT:
        text += f' <span class="uneven">uneven: the runs differ more than {CV_LIMIT_PERCENT:g}%</span>'
    return text


def _format_excluded(value: Any) -> str:
    excluded = _mapping(value)
    if excluded is None:
        return "-"

    parts = []
    for key in ("test", "warmup", "not_completed", "missing_score"):
        count = excluded.get(key)
        if isinstance(count, bool):
            continue
        if isinstance(count, int) and count > 0:
            parts.append(f"{key} {count}")

    if not parts:
        return "-"
    return ", ".join(parts)


def _format_environment_value(value: Any) -> str:
    if value is None:
        return "unavailable"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        if not value:
            return "unavailable"
        return ", ".join(esc(item) for item in value)
    return esc(value)


def _whole(value: Any) -> Optional[int]:
    """76.43 -> 76: game numbers are shown without decimals."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return int(round(value))


# (label, telemetry key, unit shown): what the game section reports about the PC during the benchmark
PLUG = "Whole device power (smart plug)"     # only where a plug is set up: no "not measured" row elsewhere
GAME_READINGS = (
    ("CPU load", ("cpu_load",), "%"),
    ("CPU temperature", ("cpu_temperature_hottest",), "\u00b0C"),
    ("CPU clock", ("cpu_core_clock_avg", "cpu_clock_avg"), "MHz"),
    ("CPU power", ("cpu_package_power",), "W"),
    ("GPU load", ("gpu0_load",), "%"),
    ("GPU temperature", ("gpu0_temperature",), "\u00b0C"),
    ("GPU power", ("gpu0_power",), "W"),
    ("GPU clock", ("gpu0_sm_clock",), "MHz"),
    ("GPU memory clock", ("gpu0_mem_clock",), "MHz"),
    (PLUG, ("plug_power",), "W"),
    ("RAM used", ("ram_used",), "%"),
    ("RAM used (amount)", ("ram_used_gib",), "GiB"),
    ("Graphics card memory (VRAM) used", ("gpu0_vram_used_pct", "gpumem0_dedicated_pct"), "%"),
    ("Graphics card memory (VRAM) used (amount)", ("gpu0_vram_used", "gpumem0_dedicated"), "GiB"),
    ("Shared GPU memory used (taken from the RAM)", ("gpumem0_shared",), "GiB"),
    ("Second GPU: shared memory used", ("gpumem1_shared",), "GiB"),
)


DRIVE_READINGS = (
    ("Drive activity (busiest drive)", ("drive_activity",), "%"),
    ("Drive temperature", ("drive_temperature",), "\u00b0C"),
) + GAME_READINGS


def _note_parts(note: Any) -> dict:
    """"Settings used: a, b; Forced: c; Readings: ..." -> {"Settings used": "a, b", ...}."""
    out = {}
    for part in str(note or "").split("; "):
        key, sep, value = part.partition(": ")
        if sep and key in ("Settings used", "Forced", "Readings", "Proof screenshot", "Measured", "Scene",
                           "Scene shot"):
            out[key] = value
    return out


PROOF_MAX_BYTES = 6 * 1024 ** 2
PROOF_ATTR = re.compile(r'(<img class="proof" alt="[^"<>]*" )data-proof="([A-Za-z0-9+/=]+)"')


PROOF_SHOTS = {
    # the game's own results screen, kept before the game is closed (owner, 2026-10-23)
    "benchmark_result.png": ("The game's own result", "The game's results screen",
                             "The result the game itself showed at the end of its benchmark, before the app closed "
                             "it. The numbers above are the app's own measurement (PresentMon) of the same run."),
    "benchmark_started.png": ("When the benchmark started", "The game's screen when its benchmark started",
                              "The screen the app read when the game's own benchmark began; the measured windows "
                              "count from this moment."),
    "scene.png": ("Scene", "The game's screen just after the skipped seconds", ""),
}


def _proof_png(path: Any) -> Optional[tuple]:
    """(file name, base64) of a PNG the app wrote, and not a huge one; None for anything else."""
    if not path:
        return None
    import base64
    from pathlib import Path
    p = Path(str(path))
    try:
        data = p.read_bytes() if p.name in PROOF_SHOTS and p.stat().st_size <= PROOF_MAX_BYTES else b""
    except OSError:
        data = b""
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return None
    return p.name, base64.b64encode(data).decode("ascii")


def _proof_html(paths: list) -> str:
    """The game's results screen of each measured run (or, from older runs, the screen when its benchmark started),
    put into the report itself so it still shows when the report is sent alone. More than one run: small pictures,
    one per run, that open large when clicked (owner, 2026-11-01); no script, the click only focuses the picture."""
    shots = [(n, shot) for n, shot in enumerate(map(_proof_png, paths), 1) if shot]
    if not shots:
        return ""
    heading, alt, text = PROOF_SHOTS[shots[0][1][0]]
    if len(paths) == 1:
        return (f"<h4>{heading}</h4>"
                f'<img class="proof" alt="{alt}" data-proof="{shots[0][1][1]}">'
                f'<p class="muted">{text}</p>')
    figures = "".join(f'<figure><img class="proof" alt="{alt}, run {n}" data-proof="{data}" tabindex="0">'
                      f"<figcaption>Run {n}</figcaption></figure>" for n, (_, data) in shots)
    return (f"<h4>{heading}</h4>" f'<div class="shots">{figures}</div>'
            f'<p class="muted">{text} Click a picture to see it large; click beside it to close it.</p>')


def _scene_html(parts: Mapping) -> str:
    """A game with no benchmark of its own: what was measured, and that it is one scene (owner's plan step 5)."""
    if not parts.get("Scene"):
        return ""
    shot = _proof_png(parts.get("Scene shot"))
    return ("<h4>Scene</h4>" f'<p dir="auto">Measured in {esc(parts["Scene"])}.</p>'
            + (f'<img class="proof" alt="{PROOF_SHOTS["scene.png"][1]}" data-proof="{shot[1]}">' if shot else "")
            + '<p class="muted">One scene of the game, not the whole game: other places in it can run faster or '
              "slower. Compare only results of the same scene.</p>")


def _game_runs(export: Mapping) -> dict:
    """{benchmark: [measured runs]} for game benchmarks (completed, not warm-up; test runs only in a test session)."""
    session_is_test = _truthy((_mapping(export.get("session")) or {}).get("is_test"))
    out: dict = {}
    for run in export.get("runs") or []:
        m = _mapping(run) or {}
        if m.get("benchmark_type") != "game":
            continue
        out.setdefault(str(m.get("benchmark_name") or "-"), [])
        if (m.get("status") == "completed" and not _truthy(m.get("is_warmup"))
                and (session_is_test or not _truthy(m.get("is_test")))):
            out[str(m.get("benchmark_name") or "-")].append(m)
    return out


def _readings_rows(extra: Mapping, lowest: bool = False, hide_missing: bool = False,
                   rows_of=None) -> list:
    """Table rows (reading, [lowest,] average, highest) in whole numbers from a benchmark's metric summaries.
    hide_missing: leave out a reading with no value (the busy seconds: not every reading is kept per second)."""
    rows = []
    for label, keys, unit in rows_of or GAME_READINGS:
        key = next((k for k in keys if f"tel_{k}_avg" in extra), None)
        low = (_mapping(extra.get(f"tel_{key}_min")) or {}).get("min") if key and lowest else None
        avg = (_mapping(extra.get(f"tel_{key}_avg")) or {}).get("mean") if key else None
        top = (_mapping(extra.get(f"tel_{key}_max")) or {}).get("max") if key else None
        if unit == "GiB":           # memory in GiB with one decimal (0.4 GiB is not 0)
            low, avg, top = (round(v, 1) if _whole(v) is not None else None for v in (low, avg, top))
        else:
            low, avg, top = _whole(low), _whole(avg), _whole(top)
        if avg is None and top is None:
            if label == PLUG or hide_missing:
                continue
            rows.append(f'<tr><td>{label}</td><td colspan="{3 if lowest else 2}" class="muted">not measured (no '
                        "reading in this run)</td></tr>")
            continue
        cells = ([low] if lowest else []) + [avg, top]
        rows.append(f"<tr><td>{label}</td>" + "".join(f"<td>{'-' if v is None else f'{v:,} {unit}'}</td>"
                                                      for v in cells) + "</tr>")
    return rows


BUSY_LOAD = 80          # % load: the seconds a part was working (a test's pauses between its parts left out)
TEST_PARTS_SHOWN = {"cpu": ["cpu"], "web": ["cpu"], "gpu": ["gpu", "cpu"], "ai": ["gpu", "cpu"],
                    "game": ["gpu", "cpu"], "storage": ["drive"]}
BUSY_SERIES = {"gpu": "tel_gpu0_load", "cpu": "tel_cpu_load", "drive": "tel_drive_activity"}


def _busy_readings(run: Mapping, parts, scene: bool = False) -> Optional[tuple]:
    """(readings like the metric summaries, busy seconds, all seconds) from the run's stored series, over the
    seconds its main part was busy (owner 2026-12-02: a Geekbench rests between its parts; those seconds would
    make the lowest an idle reading and pull the average down). None without series or busy seconds."""
    series = _mapping(run.get("series")) or {}

    def points(name):
        out = {}
        for p in (_mapping(series.get(name)) or {}).get("points") or []:
            if isinstance(p, (list, tuple)) and len(p) == 2 and all(
                    isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in p):
                out[round(p[0], 1)] = p[1]
        return out

    load = points(BUSY_SERIES[parts[0]])
    if scene:       # a game: every second of its benchmark scene (the FPS curve's span); a CPU-bound game's
        fps = sorted(points("fps"))                     # graphics card is under 80 %, those seconds count most
        busy = {t for t in load if fps and fps[0] - 1 <= t <= fps[-1] + 1}
    else:
        busy = {t for t, v in load.items() if v >= BUSY_LOAD}
    if len(busy) < 5:
        return None
    import bisect
    times = sorted(load)
    gaps = sorted(b - a for a, b in zip(times, times[1:])) or [1.0]
    step = gaps[len(gaps) // 2]         # 1 s, or ~3 s once a long run's readings were thinned out

    def on(t):
        """A reading taken while the part was busy: the load point nearest in time is busy (each reading of a
        thinned-out run has its own times, owner 2026-12-02: Cinebench's power matched none of its load times)."""
        i = bisect.bisect_left(times, t)
        near = min((times[j] for j in (i - 1, i) if 0 <= j < len(times)), key=lambda x: abs(x - t))
        return abs(near - t) <= step / 2 + 0.6 and near in busy

    readings = {}
    for name in series:
        if not str(name).startswith("tel_"):
            continue
        values = [v for t, v in points(name).items() if on(t)]
        if values:
            readings[f"{name}_avg"] = {"mean": sum(values) / len(values)}
            readings[f"{name}_min"] = {"min": min(values)}
            readings[f"{name}_max"] = {"max": max(values)}
    power = [v for t, v in points("tel_cpu_package_power").items() if on(t)]
    if "cpu" in parts and "tel_cpu_power_limit" not in series and len(power) >= 30 and max(power) > 0:
        top = max(power)
        readings["tel_cpu_power_steady_share"] = {"mean": 100.0 * sum(v >= 0.97 * top for v in power) / len(power)}
    return readings, round(len(busy) * step), round(len(load) * step)        # seconds, not readings


def _during_test(run: Mapping, metrics: Mapping, scene: bool = False) -> str:
    """What held the test back and its readings (lowest / average / highest) over its busy seconds; without
    stored series, the whole run's average and highest as before."""
    parts = TEST_PARTS_SHOWN.get(str(run.get("benchmark_type") or ""), [])
    found = _busy_readings(run, parts, scene) if parts else None
    if found is None:
        return ('<div class="table-wrap"><table><thead><tr><th>Reading</th><th>Average</th><th>Highest</th></tr>'
                "</thead><tbody>" + "".join(_readings_rows(metrics)) + "</tbody></table></div>")
    readings, busy, total = found
    main = {"gpu": "graphics card", "drive": "drive"}.get(parts[0], "processor")
    span = (f"Readings over the {busy} seconds of the benchmark scene in the last run (the same seconds as the FPS)."
            if scene else f"Readings over the {busy} seconds the {main} was working ({BUSY_LOAD} % load or more) of "
            f"{total} in the last run; the pauses between the test's parts are left out.")
    return (_held_back(readings, parts, constant_load=False) + f'<p class="muted">{span}</p>'
            '<div class="table-wrap"><table><thead><tr><th>Reading</th><th>Lowest</th><th>Average</th>'
            "<th>Highest</th></tr></thead><tbody>" + "".join(_readings_rows(
                readings, lowest=True, hide_missing=True, rows_of=DRIVE_READINGS if parts == ["drive"] else None))
            + "</tbody></table></div>")


def _drive_held_back(get) -> str:
    """The busiest drive (the one tested): at its warning temperature an NVMe drive slows itself."""
    temp = get("tel_drive_temperature_max", "max")
    warning = get("tel_drive_warning_temperature_max", "max")
    heat = get("tel_drive_at_heat_limit_avg")
    limit = f" (it slows itself at {warning:.0f} \u00b0C)" if warning else ""
    if temp is None:
        return '<p class="held "><b>Drive:</b> not measured (no drive temperature reading here).</p>'
    if heat is not None and 100 * heat >= HEAT_SHARE:
        return (f'<p class="held bad"><b>Drive: slowed by heat.</b> It was at its warning temperature{limit} '
                f"{100 * heat:.0f} % of the time (hottest {temp:.0f} \u00b0C), so it slowed itself down.</p>")
    return (f'<p class="held good"><b>Drive: no limit seen.</b> Hottest {temp:.0f} \u00b0C{limit}'
            + ("" if warning else "; its warning temperature is not readable here") + ".</p>")


HEAT_SHARE = 5          # % of the time at the heat limit: slowed by heat
CAP_SHARE = 50          # % of the time at the power limit (read from the driver / Linux): held by it
STEADY_SHARE = 80       # % of the loaded time at one steady power (Windows CPU, the limit not readable)


def _held_back(readings: Mapping, parts, constant_load: bool = True) -> str:
    """What held each part back during the test (owner 2026-12-02): its heat limit, its power limit, or nothing.
    constant_load: a stress test, whose power should not move by itself; a benchmark's parts differ, so there a
    moving power says nothing."""
    def get(key, field="mean"):
        v = (_mapping(readings.get(key)) or {}).get(field)
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None

    lines = []
    for part in parts:
        if part == "drive":
            lines.append(_drive_held_back(get))
            continue
        cpu = part == "cpu"
        name = "CPU" if cpu else "GPU"
        power = get("tel_cpu_package_power_avg" if cpu else "tel_gpu0_power_avg")
        hottest = get("tel_cpu_temperature_hottest_max" if cpu else "tel_gpu0_temperature_max", "max")
        heat = get("tel_cpu_at_heat_limit_avg" if cpu else "tel_gpu0_limit_heat_avg")
        cap = get("tel_cpu_at_power_limit_avg" if cpu else "tel_gpu0_limit_power_avg")
        low_limit = get("tel_cpu_power_limit_min" if cpu else "tel_gpu0_power_limit_min", "min")
        limit = get("tel_cpu_power_limit_max" if cpu else "tel_gpu0_power_limit_max", "max")
        # a laptop card's limit moves (Dynamic Boost): its range, not an average
        limit_text = "" if not limit else f"{limit:.0f} W" if not low_limit or round(low_limit) == round(limit) \
            else f"{low_limit:.0f}-{limit:.0f} W"
        low_power = get("tel_cpu_package_power_min" if cpu else "tel_gpu0_power_min", "min")
        top_power = get("tel_cpu_package_power_max" if cpu else "tel_gpu0_power_max", "max")
        loaded = (get("tel_cpu_load_avg" if cpu else "tel_gpu0_load_avg") or 0) >= 90
        steady = get("tel_cpu_power_steady_share") if cpu and cap is None else None
        watts = f"{power:.0f} W on average" if power is not None else "power not measured"
        hot = f", hottest {hottest:.0f} \u00b0C" if hottest is not None else ""
        if power is None and hottest is None:
            cls, text = "", f"<b>{name}:</b> not measured (no power or temperature reading here)."
        elif heat is not None and 100 * heat >= HEAT_SHARE:
            cls, text = "bad", (f"<b>{name}: slowed by heat.</b> It was at its heat limit {100 * heat:.0f} % of the "
                                f"time and slowed itself to cool down ({watts}{hot}).")
        elif cap is not None and 100 * cap >= CAP_SHARE:
            held = f"its limit of {limit_text}" if limit else "its power limit"
            cls, text = "warn", (f"<b>{name}: power limit.</b> It was held at {held} {100 * cap:.0f} % of the "
                                 f"time ({watts}{hot}); the cooling was not what held it back.")
        elif steady is not None and steady >= STEADY_SHARE and power is not None:
            cls, text = "warn", (f"<b>{name}: power limit (read from its steady power).</b> Fully loaded, it stayed "
                                 f"at about {power:.0f} W {steady:.0f} % of the time{hot}: that is a ceiling. "
                                 "Windows does not report the processor's limit, so this is read from the power.")
        elif constant_load and cpu and cap is None and loaded and low_power and top_power and low_power < 0.85 * top_power:
            # fully loaded, no heat limit, no steady ceiling: the power itself was moved (seen on the 275HX laptop
            # 2026-12-02: 33-140 W, clock under its highest); Windows does not say who moved it
            cls, text = "warn", (f"<b>{name}: no clear limit seen.</b> It did not reach its heat limit{hot}, but "
                                 f"fully loaded its power moved between {low_power:.0f} and {top_power:.0f} W "
                                 f"({watts}). The laptop's or the board's own power management most likely set it; "
                                 "Windows does not report the processor's power limit.")
        else:
            limit_note = f" (its power limit: {limit_text})" if limit else ""
            unknown = "" if heat is not None else "; its heat limit is not readable here"
            cls, text = "good", (f"<b>{name}: {'nothing held it back' if constant_load else 'no limit seen'}.</b> "
                                 f"{watts[0].upper() + watts[1:]}{hot}"
                                 f"{limit_note}{unknown}.")
        lines.append(f'<p class="held {cls}">{text}</p>')
    return "<h4>What held it back</h4>" + "".join(lines) if lines else ""


# (chart title, [series names], unit shown): the charts of a stress test, from its stored series
STRESS_CHARTS = (
    ("Work done each second (stability)", ("cpu_work", "gpu_work"), "%"),
    ("Power", ("tel_cpu_package_power", "tel_gpu0_power", "tel_plug_power"), "W"),
    ("Temperature", ("tel_cpu_temperature_hottest", "tel_gpu0_temperature"), "\u00b0C"),
    ("Clock", ("tel_cpu_core_clock_avg", "tel_cpu_clock_avg", "tel_gpu0_sm_clock"), "MHz"),
    ("Load", ("tel_cpu_load", "tel_gpu0_load"), "%"),
)
# a game benchmark's charts (owner, 2026-10-23): its FPS over time, then how the CPU and GPU worked and how hot
GAME_CHARTS = (
    ("Frames per second", ("fps",), "FPS"),
    ("Load", ("tel_cpu_load", "tel_gpu0_load"), "%"),
    ("Temperature", ("tel_cpu_temperature_hottest", "tel_gpu0_temperature"), "°C"),
    ("Power", ("tel_cpu_package_power", "tel_gpu0_power", "tel_plug_power"), "W"),
    ("Clock", ("tel_cpu_core_clock_avg", "tel_cpu_clock_avg", "tel_gpu0_sm_clock"), "MHz"),
    ("Graphics card memory (VRAM) used", ("tel_gpu0_vram_used", "tel_gpumem0_dedicated"), "GiB"),
    ("RAM used", ("tel_ram_used_gib",), "GiB"),
)
SERIES_NAMES = {"fps": "each second of the last measured run", "cpu_work": "CPU", "gpu_work": "GPU", "tel_cpu_package_power": "CPU", "tel_gpu0_power": "GPU",
                "tel_plug_power": "whole device (plug)",
                "tel_cpu_temperature_hottest": "CPU (hottest core)", "tel_gpu0_temperature": "GPU",
                "tel_cpu_core_clock_avg": "CPU", "tel_cpu_clock_avg": "CPU", "tel_gpu0_sm_clock": "GPU",
                "tel_cpu_load": "CPU", "tel_gpu0_load": "GPU", "tel_gpu0_vram_used": "GPU",
                "tel_ram_used_gib": "PC", "tel_gpumem0_dedicated": "GPU", "tel_gpumem0_shared": "GPU",
                "tel_gpumem1_dedicated": "second GPU", "tel_gpumem1_shared": "second GPU",
                "tel_gpu_model_dedicated": "the model's program", "tel_gpu_model_shared": "the model's program"}


def _safe_svg(svg: str) -> str:
    # inline SVG needs no xmlns in HTML; no ":" may reach the page (see esc)
    return svg.replace(' xmlns="http://www.w3.org/2000/svg"', "").replace(":", "&#58;")


def _stress_section(export: Mapping) -> str:
    """Per stress test: stable or not (big), stability and wrong answers per part, power / temperature / clock
    numbers, and a chart over time for each reading of the last measured run."""
    from app.charts import line_chart
    session_is_test = _truthy((_mapping(export.get("session")) or {}).get("is_test"))
    by_test: dict = {}
    for run in export.get("runs") or []:
        m = _mapping(run) or {}
        if m.get("benchmark_type") != "stress":
            continue
        by_test.setdefault(str(m.get("benchmark_name") or "-"), [])
        if (m.get("status") == "completed" and not _truthy(m.get("is_warmup"))
                and (session_is_test or not _truthy(m.get("is_test")))):
            by_test[str(m.get("benchmark_name") or "-")].append(m)
        elif m.get("status") not in ("completed",) and not _truthy(m.get("is_warmup")):
            by_test[str(m.get("benchmark_name") or "-")].append(m)
    if not by_test:
        return ""
    metrics = _mapping(export.get("metric_summaries")) or {}
    blocks = []
    for name, runs in sorted(by_test.items()):
        title = esc({"stress_cpu": "CPU stress test", "stress_gpu": "GPU stress test",
                     "stress_cpu_gpu": "CPU + GPU stress test", "stress_memory": "Memory (RAM) stress test",
                     "stress_drive": "Drive stress test", "stress_system": "Whole system stress test (CPU + RAM + GPU)"}
                    .get(name, name))
        if not runs:
            blocks.append(f'<div class="game"><h3>{title}</h3><p>No run.</p></div>')
            continue
        last = runs[-1]
        if last.get("status") != "completed":
            blocks.append(f'<div class="game"><h3>{title}</h3><div class="tiles"><div class="tile bad">'
                          '<div class="label">Result</div><div class="value">NOT stable</div></div></div>'
                          f'<p>The test did not finish: {esc(failure_reason(last.get("note")))}.</p></div>')
            continue
        m = _mapping(last.get("metrics")) or {}

        def value(key):
            return (_mapping(m.get(key)) or {}).get("value")

        if name == "stress_memory" and value("memory_gbps") is not None:
            blocks.append(_memory_stress_block(title, last, value, _mapping(last.get("series")) or {},
                                               _mapping(metrics.get(name)) or {}))
            continue
        if name == "stress_drive" and value("drive_mbps") is not None:
            blocks.append(_drive_stress_block(title, last, value, _mapping(last.get("series")) or {},
                                              _mapping(metrics.get(name)) or {}))
            continue
        tiles, unstable = [], False
        minutes = value("stress_minutes")
        judged = minutes is None or minutes >= 3      # a shorter run is mostly the warm-up
        for part in ("cpu", "gpu", "memory"):
            score, errors = value(f"{part}_stability"), value(f"{part}_errors")
            if part == "memory" and value("memory_gbps") is not None:     # whole system: the RAM's PASS / FAIL
                unstable = unstable or bool(errors)
                share = value("memory_share")
                tiles.append(("RAM", "FAIL" if errors else "PASS", bool(errors)))
                tiles.append(("RAM checked", f"{value('memory_gb') or 0:.1f} <span>GB</span>"
                              + (f" <span>({share:.0f} %)</span>" if share else ""), False))
                tiles.append(("RAM wrong words", f"{_whole(errors) or 0}", bool(errors)))
                continue
            if score is None and errors is None:
                continue
            bad = bool(errors) or (judged and score is not None and round(score) < 97)
            unstable = unstable or bad
            label = "Memory" if part == "memory" else part.upper()
            tiles.append((f"{label} stability", f"{_whole(score)} <span>%</span>" if _whole(score) is not None
                          else "<span>not measured</span>", bad))
            tiles.append((f"{label} wrong answers", f"{_whole(errors) or 0}", bool(errors)))
        verdict = ('<div class="tile {}"><div class="label">Result</div><div class="value">{}</div></div>'
                   .format("bad" if unstable else "good" if judged else "",
                           "NOT stable" if unstable else "Stable" if judged else "Too short to judge"))
        tile_html = verdict + "".join(
            f'<div class="tile{" bad" if bad else ""}"><div class="label">{label}</div>'
            f'<div class="value">{text}</div></div>' for label, text, bad in tiles)
        series = _mapping(last.get("series")) or {}
        charts = []
        for chart_title, names, unit in STRESS_CHARTS:
            for s_name in names:
                s = _mapping(series.get(s_name))
                points = (s or {}).get("points") or []
                if len(points) < 2:
                    continue
                if s_name == "tel_cpu_clock_avg" and "tel_cpu_core_clock_avg" in series:
                    continue
                svg = line_chart(f"{chart_title}: {SERIES_NAMES.get(s_name, s_name)}", [p[0] for p in points],
                                 [p[1] for p in points], x_unit="s", y_unit=unit)
                if svg:
                    charts.append(f'<div class="chart">{_safe_svg(svg)}</div>')
        readings = _mapping(metrics.get(name)) or {}
        rows = _readings_rows(readings, lowest=True)
        parts = [p for p in ("cpu", "gpu") if value(f"{p}_stability") is not None or value(f"{p}_errors") is not None]
        blocks.append(
            f'<div class="game"><h3>{title}</h3><div class="tiles">{tile_html}</div>'
            f'<p class="muted">{_text(last.get("note"))}. Stable means: no wrong answer and the slowest 30 seconds '
            "did at least 97 % of the work of the fastest 30 seconds before them (no throttling); a slow start that "
            "speeds up later is not a fall, and the warm-up at the start (the first minute of a run of 3 minutes or "
            "more) is left out."
            + (" With both together a laptop shares one power limit between them: when the GPU takes more power "
               "the CPU slows down, and that shows here as lower CPU stability."
               if name in ("stress_cpu_gpu", "stress_system") else "")
            + (" In the whole system test half the processor's spare cores check the RAM (as in the memory test, "
               "PASS means no wrong word) while the rest run the CPU stress and one feeds the graphics card."
               if name == "stress_system" else "")
            + "</p>"
            + _held_back(readings, parts) + "<h4>Power, temperature and clocks</h4>"
            '<div class="table-wrap"><table><thead><tr><th>Reading</th><th>Lowest</th><th>Average</th>'
            "<th>Highest</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>"
            + ("<h4>Over time</h4>" + "".join(charts) if charts else
               "<p class=\"muted\">No readings over time were stored for this run.</p>")
            + "</div>")
    return "<section><h2>Stress tests</h2>" + "".join(blocks) + "</section>"


def _own_result_html(app_avg, app_low, game_avg, game_min, game_max) -> str:
    """The game's own numbers next to the app's (owner, 2026-10-23), with why they may differ."""
    if _whole(game_avg) is None:
        return ""

    def cell(v):
        return "-" if _whole(v) is None else f"{_whole(v):,} FPS"

    rows = (f"<tr><td>Average</td><td>{cell(app_avg)}</td><td>{cell(game_avg)}</td></tr>"
            f"<tr><td>Low</td><td>{cell(app_low)} (1% low)</td><td>{cell(game_min)} (slowest second)</td></tr>"
            f"<tr><td>High</td><td>-</td><td>{cell(game_max)} (fastest second)</td></tr>")
    return ("<h4>The app's numbers and the game's own</h4>"
            '<div class="table-wrap"><table><thead><tr><th></th><th>The app (PresentMon)</th>'
            "<th>The game's own result</th></tr></thead><tbody>" + rows + "</tbody></table></div>"
            '<p class="muted">Both measure the same benchmark runs (averages of the measured runs). The app counts '
            "every frame PresentMon saw from the benchmark's start for its length; the game counts its own frames "
            "and its start and end may differ by a second or so, so a difference of 1-2 % is normal. The game's "
            "low and high are its slowest and fastest whole second; the app's 1% low is the average of its "
            "slowest 1% of frames, which shows short stutters a per-second number hides.</p>"
            + ('<p class="muted">Here they differ by more than 3 %: the game works out its average its own way (Red Dead Redemption 2, checked on 2026-11-12: no span of the frames PresentMon saw gives its number, the highest is about 2 % under it). The app\'s number is the one stored and compared.</p>'
               if app_avg and abs(game_avg / app_avg - 1) > 0.03 else ""))


def _game_section(export: Mapping) -> str:
    """Per game: big whole numbers (average, 1% and 0.1% low, min, max), the settings the game used and how the
    CPU and GPU behaved during the benchmark."""
    games = _game_runs(export)
    if not games:
        return ""
    summaries = _mapping(export.get("summaries")) or {}
    metrics = _mapping(export.get("metric_summaries")) or {}
    used = (_mapping(export.get("manifest")) or {}).get("benchmarks") or []
    titles = {str(b.get("name")): str(b.get("display_name")).split(" (")[0] for b in used
              if isinstance(b, Mapping) and b.get("display_name")}
    blocks = []
    for name, runs in sorted(games.items()):
        title = esc(titles.get(name, name))
        if not runs:
            blocks.append(f'<div class="game"><h3 dir="auto">{title}</h3>'
                          "<p>No completed run: there are no results to show.</p></div>")
            continue
        stats = _mapping((_mapping(summaries.get(name)) or {}).get("stats")) or {}
        extra = _mapping(metrics.get(name)) or {}

        def mean_of(key):
            return (_mapping(extra.get(key)) or {}).get("mean")

        # no single-frame lowest / highest (owner, 2026-10-23): one frame says little; the 1% and 0.1% lows are
        # the average of the slowest 1% and 0.1% of frames (app/frames/stats.py)
        tiles = [("Average", stats.get("mean")), ("1% low", mean_of("low_1pct_fps")),
                 ("0.1% low", mean_of("low_01pct_fps"))]
        rendered = _whole(mean_of("rendered_fps"))
        if rendered is not None:
            tiles.append(("Rendered (no frame gen)", mean_of("rendered_fps")))
        tile_html = "".join(
            f'<div class="tile"><div class="label">{label}</div><div class="value">'
            + (f"{_whole(value):,} <span>FPS</span>" if _whole(value) is not None else '<span>not measured</span>')
            + "</div></div>"
            for label, value in tiles)
        count = len(runs)
        runs_text = f"{count} measured run" + ("" if count == 1 else "s") + (
            " (numbers are the average of the runs)" if count > 1 else "")

        parts = _note_parts(runs[-1].get("note"))
        if parts.get("Measured"):
            runs_text += f". Each run: {parts['Measured']}"
        own_html = _own_result_html(stats.get("mean"), mean_of("low_1pct_fps"), mean_of("game_avg_fps"),
                                    mean_of("game_min_fps"), mean_of("game_max_fps"))
        if parts.get("Settings used"):
            # Cyberpunk calls its Ultra "Custom" once the upscaler is off (2026-11-12); the app wrote the whole preset
            wrote = re.search(r"(?:^|, )preset ([^,]+)", parts.get("Forced") or "")
            if wrote:
                parts["Settings used"] = re.sub(r"(^|, )(Preset|Quality preset): Custom(?=,|$)",
                                                lambda m: f"{m.group(1)}{m.group(2)}: {wrote.group(1)} (set by the app; "
                                                          "the game shows Custom)", parts["Settings used"])
            settings_rows = "".join(
                "<tr><th>{}</th><td>{}</td></tr>".format(*(esc(x) for x in item.partition(": ")[::2]))
                for item in parts["Settings used"].split(", "))
            settings_html = ('<table class="kv">' + settings_rows + "</table>")
        else:
            settings_html = "<p>Not recorded for this run (runs before 2026-10-23 kept no test conditions).</p>"
        if parts.get("Forced"):
            settings_html += f'<p class="muted">Set by the app before the run: {esc(parts["Forced"])}.</p>'

        found = _busy_readings(runs[-1], ["gpu", "cpu"], scene=True)
        rows = _readings_rows(extra)
        charts = _series_charts(runs[-1], GAME_CHARTS)
        span = parts.get("Readings") or "the whole run (game start to close)"
        build = runs[-1].get("benchmark_version")
        if build:
            runs_text += f". Game build {build} (Steam's build number)"
        blocks.append(
            f'<div class="game"><h3 dir="auto">{title}</h3>'
            f'<div class="tiles">{tile_html}</div>'
            f'<p class="muted">{esc(runs_text)}.</p>'
            + own_html
            + "<h4>Test conditions</h4>" + settings_html
            + _scene_html(parts)
            + _proof_html([_note_parts(r.get("note")).get("Proof screenshot") for r in runs])
            + "<h4>During the benchmark</h4>"
            + (_during_test(runs[-1], extra, scene=True) if found else
               f'<p class="muted">Readings over {esc(span)}.</p>'
               '<div class="table-wrap"><table><thead><tr><th>Reading</th><th>Average</th><th>Highest</th></tr>'
               "</thead><tbody>" + "".join(rows) + "</tbody></table></div>")
            + ("<h4>Over time</h4>" + "".join(charts) if charts else "")
            + "</div>")
    return "<section><h2>Game results</h2>" + "".join(blocks) + "</section>"


BLENDER_TESTS = ("blender_benchmark", "blender_benchmark_gpu")
BLENDER_SCENES = ("monster", "junkshop", "classroom")
MEMORY_CHARTS = (
    ("Memory checked each second", ("memory_work",), "GB/s"),
    ("RAM in use", ("tel_ram_used_gib",), "GiB"),
)


DRIVE_CHARTS = (
    ("Drive speed each second (writes and reads)", "drive_work", "MB/s"),
    ("Drive temperature", "tel_drive_temperature", "\u00b0C"),
    ("Drive activity", "tel_drive_activity", "%"),
)


def _drive_stress_block(title, last, value, series, readings) -> str:
    """The drive test like H2testw / f3 (owner 2026-12-02): PASS / FAIL by blocks read back wrong, the speed, what
    was written; then what held the drive back (its heat) and its temperature over time."""
    from app.charts import line_chart
    errors = _whole(value("drive_errors")) or 0
    tiles = [("Result", "FAIL" if errors else "PASS", "bad" if errors else "good"),
             ("Wrong blocks", str(errors), "bad" if errors else ""),
             ("Average speed", f"{_whole(value('drive_mbps'))} <span>MB/s</span>", ""),
             ("Test file", f"{value('drive_test_gb') or 0:.0f} <span>GB</span>", ""),
             ("Written", f"{value('drive_written_gb') or 0:.0f} <span>GB</span>", "")]
    tile_html = "".join(f'<div class="tile {cls}"><div class="label">{label}</div><div class="value">{text}</div>'
                        "</div>" for label, text, cls in tiles)
    charts = []
    for chart_title, s_name, unit in DRIVE_CHARTS:
        points = (_mapping(series.get(s_name)) or {}).get("points") or []
        svg = line_chart(chart_title, [p[0] for p in points], [p[1] for p in points], x_unit="s",
                         y_unit=unit) if len(points) >= 2 else None
        if svg:
            charts.append(f'<div class="chart">{_safe_svg(svg)}</div>')
    return (f'<div class="game"><h3>{title}</h3><div class="tiles">{tile_html}</div>'
            f'<p class="muted">{_text(last.get("note"))}. PASS means no block read back wrong, as in H2testw / f3: '
            "a test file on the drive holding the app's data is written, then read back and checked ten times, "
            "again and again; every 64 MB block holds its own position, so a block from the wrong place is caught "
            "too. The operating system's cache is bypassed, so the drive itself is read. Writing wears a drive a "
            "little (see \"Written\" against its rated TBW). The test file is deleted at the end.</p>"
            + _held_back(readings, ["drive"])
            + '<div class="table-wrap"><table><thead><tr><th>Reading</th><th>Lowest</th><th>Average</th>'
            "<th>Highest</th></tr></thead><tbody>" + "".join(_readings_rows(readings, lowest=True, hide_missing=True,
                                                                          rows_of=DRIVE_READINGS))
            + "</tbody></table></div>" + ("<h4>Over time</h4>" + "".join(charts) if charts else "") + "</div>")


def _memory_stress_block(title, last, value, series, readings) -> str:
    """The RAM test like MemTest86's summary (owner 2026-12-02): PASS / FAIL by wrong words, how much RAM, the
    passes and the speed; then the speed and the RAM in use over time; the processor's readings last."""
    from app.charts import line_chart
    errors = _whole(value("memory_errors")) or 0
    share = value("memory_share")
    checked = f"{value('memory_gb') or 0:.1f} <span>GB</span>" + (f" <span>({share:.0f} %)</span>" if share else "")
    tiles = [("Result", "FAIL" if errors else "PASS", "bad" if errors else "good"),
             ("RAM checked", checked, ""), ("Wrong words", str(errors), "bad" if errors else ""),
             ("Full passes", str(_whole(value("memory_passes"))) if value("memory_passes") is not None else "-", ""),
             ("Average speed", f"{value('memory_gbps'):.1f} <span>GB/s</span>", "")]
    if value("memory_steadiness") is not None:
        tiles.append(("Speed steadiness (info)", f"{_whole(value('memory_steadiness'))} <span>%</span>", ""))
    tile_html = "".join(f'<div class="tile {cls}"><div class="label">{label}</div><div class="value">{text}</div>'
                        "</div>" for label, text, cls in tiles)

    def charts_of(groups):
        out = []
        for chart_title, names, unit in groups:
            for s_name in names:
                points = (_mapping(series.get(s_name)) or {}).get("points") or []
                if len(points) < 2 or (s_name == "tel_cpu_clock_avg" and "tel_cpu_core_clock_avg" in series):
                    continue
                svg = line_chart(f"{chart_title}: {SERIES_NAMES.get(s_name, s_name)}" if s_name.startswith("tel_")
                                 else chart_title, [p[0] for p in points], [p[1] for p in points], x_unit="s",
                                 y_unit=unit)
                if svg:
                    out.append(f'<div class="chart">{_safe_svg(svg)}</div>')
        return out

    memory_charts = charts_of(MEMORY_CHARTS)
    cpu_charts = charts_of(tuple((t, tuple(n for n in names if "gpu" not in n), u)       # no graphics card here
                                 for t, names, u in STRESS_CHARTS if names[0] != "cpu_work"))
    return (f'<div class="game"><h3>{title}</h3><div class="tiles">{tile_html}</div>'
            f'<p class="muted">{_text(last.get("note"))}. PASS means no wrong word, as in MemTest86: every word is '
            "checked one whole pass after it was written (own address, moving inversions, random patterns), and "
            "a run where Windows / Linux moved part of the test's memory to the disk does not count. Inside the "
            "operating system only the free RAM can be tested, and a wrong word cannot be traced to a memory "
            "stick. The speed steadiness is shown for information: other programs and heat change it, not the "
            "RAM's correctness.</p>"
            + ("<h4>Over time</h4>" + "".join(memory_charts) if memory_charts else "")
            + "<h4>The processor running the test</h4><p class=\"muted\">The memory controller is part of the "
            "processor, so its power and temperature are shown too.</p>" + _held_back(readings, ["cpu"])
            + '<div class="table-wrap"><table><thead><tr><th>Reading</th><th>Lowest</th><th>Average</th>'
            "<th>Highest</th></tr></thead><tbody>" + "".join(_readings_rows(readings, lowest=True))
            + "</tbody></table></div>"
            + "".join(cpu_charts) + "</div>")


BLENDER_CHARTS = tuple(c for c in STRESS_CHARTS if c[1][0] != "cpu_work")
# AI tests (owner, 2026-10-20): graphics card memory and the PC's memory over the whole test; a full VRAM (the model
# does not fit, layers move to the CPU) shows why a model is slow. Every GPU (owner, 2026-10-20): NVIDIA, AMD, Intel and
# integrated ones (app/telemetry/gpu_memory.py); "GPU" is the one with the most memory. Shared GPU memory is RAM the
# GPU uses: an integrated GPU works in it, a graphics card spills into it when its own is full. RAM is always there,
# also for a test on the CPU alone.
AI_CHARTS = BLENDER_CHARTS + (("Graphics card memory (VRAM) used", ("tel_gpu0_vram_used", "tel_gpumem0_dedicated",
                                                                    "tel_gpumem1_dedicated", "tel_gpu_model_dedicated"),
                               "GiB"),
                              ("Shared GPU memory used (RAM)", ("tel_gpumem0_shared", "tel_gpumem1_shared",
                                                                "tel_gpu_model_shared"), "GiB"),
                              ("Memory (RAM) used", ("tel_ram_used_gib",), "GiB"))
# memory charts: the whole of that memory, read during the test, so the chart shows the use out of all of it
TOTAL_OF = {"tel_gpu0_vram_used": "tel_gpu0_vram_total", "tel_gpumem0_dedicated": "tel_gpumem0_dedicated_total",
            "tel_gpumem1_dedicated": "tel_gpumem1_dedicated_total", "tel_ram_used_gib": "tel_ram_total_gib"}
# a series left out when another one of the same reading is there (nvidia-smi and the counters show the same VRAM)
SAME_AS = {"tel_cpu_clock_avg": "tel_cpu_core_clock_avg", "tel_gpumem0_dedicated": "tel_gpu0_vram_used"}


def _series_charts(run: Mapping, specs) -> list:
    from app.charts import line_chart
    series = _mapping(run.get("series")) or {}
    charts = []
    for chart_title, names, unit in specs:
        for s_name in names:
            points = (_mapping(series.get(s_name)) or {}).get("points") or []
            if len(points) < 2:
                continue
            if SAME_AS.get(s_name) in series:
                continue
            if s_name.startswith("tel_gpumem1_") and max(p[1] for p in points) < 0.05:
                continue            # a second GPU the test did not use
            totals = [p[1] for p in (_mapping(series.get(TOTAL_OF.get(s_name, ""))) or {}).get("points") or []
                      if isinstance(p[1], (int, float)) and p[1] > 0]
            full = max(totals) if totals else (100.0 if unit == "%" else None)   # a load's top is 100 %
            title = f"{chart_title}: {SERIES_NAMES.get(s_name, s_name)}" + (
                f" (of {full:,.1f} {unit})" if full and unit != "%" else "")
            svg = line_chart(title, [p[0] for p in points], [p[1] for p in points], x_unit="s", y_unit=unit,
                             y_full=full)
            if svg:
                note = ""
                if full and unit != "%":
                    values = [p[1] for p in points]
                    high, mean = max(values), sum(values) / len(values)
                    note = (f'<p class="muted">Highest {high:,.1f} of {full:,.1f} {esc(unit)} '
                            f"({100 * high / full:.0f}%) · average {mean:,.1f} {esc(unit)} "
                            f"({100 * mean / full:.0f}%)</p>")
                charts.append(f'<div class="chart">{_safe_svg(svg)}{note}</div>')
    return charts


def _blender_section(export: Mapping) -> str:
    """Per Blender test: the score (samples per minute of the three scenes added together, as Blender Open Data
    scores it), each scene, what ran (Blender, device), how the PC behaved and charts over time."""
    session_is_test = _truthy((_mapping(export.get("session")) or {}).get("is_test"))
    by_test: dict = {}
    for run in export.get("runs") or []:
        m = _mapping(run) or {}
        name = str(m.get("benchmark_name") or "")
        if name not in BLENDER_TESTS or _truthy(m.get("is_warmup")):
            continue
        by_test.setdefault(name, [])
        if m.get("status") != "completed" or session_is_test or not _truthy(m.get("is_test")):
            by_test[name].append(m)
    if not by_test:
        return ""
    summaries = _mapping(export.get("summaries")) or {}
    metrics = _mapping(export.get("metric_summaries")) or {}
    used = (_mapping(export.get("manifest")) or {}).get("benchmarks") or []
    titles = {str(b.get("name")): str(b.get("display_name")) for b in used
              if isinstance(b, Mapping) and b.get("display_name")}
    blocks = []
    for name in BLENDER_TESTS:
        if name not in by_test:
            continue
        title = esc(titles.get(name, "Blender Benchmark (" + ("GPU" if name.endswith("gpu") else "CPU") + ")"))
        done = [r for r in by_test[name] if r.get("status") == "completed"]
        if not done:
            last = by_test[name][-1] if by_test[name] else {}
            blocks.append(f'<div class="game"><h3>{title}</h3><div class="tiles"><div class="tile bad">'
                          '<div class="label">Result</div><div class="value">No score</div></div></div>'
                          f'<p>The test did not finish: {esc(failure_reason(last.get("note")))}.</p></div>')
            continue
        stats = _mapping((_mapping(summaries.get(name)) or {}).get("stats")) or {}
        extra = _mapping(metrics.get(name)) or {}

        def mean_of(key):
            return (_mapping(extra.get(key)) or {}).get("mean")

        score = _whole(stats.get("mean"))
        tiles = ['<div class="tile good"><div class="label">Score</div><div class="value">'
                 + (f"{score:,} <span>samples/min</span>" if score is not None else "<span>-</span>")
                 + "</div></div>"]
        rows = []
        for scene in BLENDER_SCENES:
            spm = _whole(mean_of(f"samples_per_minute@{scene}"))
            if spm is None:
                continue
            tiles.append(f'<div class="tile"><div class="label">{scene}</div><div class="value">{spm:,} '
                         "<span>samples/min</span></div></div>")
            render, memory = mean_of(f"render_time_s@{scene}"), mean_of(f"peak_memory_mb@{scene}")
            rows.append(f"<tr><td>{scene}</td><td>{spm:,}</td>"
                        f"<td>{'-' if render is None else f'{render:.1f} s'}</td>"
                        f"<td>{'-' if memory is None else f'{_whole(memory):,} MB'}</td></tr>")
        count = len(done)
        details = {}
        for part in str(done[-1].get("note") or "").split("; "):
            key, sep, value = part.partition(": ")
            if sep:
                details[key] = value
        details.setdefault("Blender", _text(done[-1].get("benchmark_version")))
        details.setdefault("Device", "not recorded by this run (older app version)")
        details.setdefault("Scenes", ", ".join(BLENDER_SCENES))
        details["Measured runs"] = str(count) + (" (numbers are their average)" if count > 1 else "")
        kv = "".join(f"<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>" for k, v in details.items())
        charts = _series_charts(done[-1], BLENDER_CHARTS)
        blocks.append(
            f'<div class="game"><h3>{title}</h3><div class="tiles">{"".join(tiles)}</div>'
            '<p class="muted">Score = samples per minute of the three scenes added together, the same score '
            "Blender Open Data shows (opendata.blender.org/benchmarks): higher is faster. Each scene renders for "
            "about 30 seconds. Nothing was uploaded.</p>"
            "<h4>Scenes</h4>"
            '<div class="table-wrap"><table><thead><tr><th>Scene</th><th>Samples per minute</th>'
            "<th>Render time</th><th>Peak memory</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>"
            "<h4>What ran</h4>" + f'<table class="kv">{kv}</table>'
            "<h4>During the test</h4>"
            '<div class="table-wrap"><table><thead><tr><th>Reading</th><th>Average</th><th>Highest</th></tr>'
            "</thead><tbody>" + "".join(_readings_rows(extra)) + "</tbody></table></div>"
            + ("<h4>Over time (last run)</h4>" + "".join(charts) if charts else
               '<p class="muted">No readings over time were stored for this run.</p>')
            + "</div>")
    return "<section><h2>Blender Benchmark</h2>" + "".join(blocks) + "</section>"


VRAY_TESTS = (("vray_benchmark", "V-Ray (CPU)", "vsamples"), ("vray_benchmark_gpu", "V-Ray GPU, CUDA", "vpaths"),
              ("vray_benchmark_rtx", "V-Ray GPU, RTX", "vpaths"))


def _vray_section(export: Mapping) -> str:
    """V-Ray Benchmark: one tile per engine with its own unit (scores of different engines are not comparable), what
    ran (version, devices), how the PC behaved and charts over time."""
    return _tiles_section(
        export, "V-Ray Benchmark", VRAY_TESTS,
        "V-Ray Benchmark's own scores: vsamples for V-Ray on the CPU, vpaths for V-Ray GPU "
        "(CUDA and RTX). Higher is faster; scores of different engines (CPU, CUDA, RTX) cannot be compared "
        "with each other, only with the same test on benchmark.chaos.com. Each test renders for 1 minute. Nothing "
        "was uploaded.")


CINEBENCH_TESTS = (("cinebench_2026", "Multiple Threads", "points"),
                   ("cinebench_2026_single", "Single Thread", "points"))


def _cinebench_section(export: Mapping) -> str:
    return _tiles_section(
        export, "Cinebench 2026", CINEBENCH_TESTS,
        "Cinebench 2026's own points (Maxon). Higher is faster. Multiple Threads uses every CPU thread, Single "
        "Thread one; they cannot be compared with each other, nor with Cinebench 2024 or R23. Each test runs for "
        "Maxon's default minimum time. Nothing was uploaded.")


GEEKBENCH_TESTS = (("geekbench7_cpu", "CPU, Multi-Core", "points"), ("geekbench7_gpu_opencl", "GPU, OpenCL", "points"),
                   ("geekbench7_gpu_vulkan", "GPU, Vulkan", "points"), ("geekbench7_gpu_cuda", "GPU, CUDA", "points"))
GEEKBENCH6_TESTS = (("geekbench6_cpu", "CPU, Multi-Core", "points"), ("geekbench6_gpu_opencl", "GPU, OpenCL", "points"),
                    ("geekbench6_gpu_vulkan", "GPU, Vulkan", "points"))
WEB_TESTS = (("speedometer", "Speedometer 3.1", "score"), ("jetstream", "JetStream 3.0", "points"))


def _geekbench_section(export: Mapping) -> str:
    return _tiles_section(
        export, "Geekbench 7", GEEKBENCH_TESTS,
        "Geekbench 7's own scores (Primate Labs). Higher is faster. CPU: a Multi-Core and a Single-Core tile, each "
        "the average of the measured runs. GPU scores compare only with the same API "
        "(OpenCL, Vulkan, CUDA). Scores compare only with Geekbench 7. Geekbench 7's free version UPLOADED every "
        "result to the Geekbench Browser (allowed by the owner); each run's link is shown.",
        metric_tiles={"geekbench7_cpu": [("single_core_score", "CPU, Single-Core")]}) + _tiles_section(
        export, "Geekbench 6", GEEKBENCH6_TESTS,
        "Geekbench 6's own scores (Primate Labs). Higher is faster. CPU: a Multi-Core and a Single-Core tile, each "
        "the average of the measured runs. GPU scores compare only with the same API (OpenCL, Vulkan). Scores "
        "compare only with Geekbench 6, never with Geekbench 7. Geekbench 6's free version UPLOADED every result to "
        "the Geekbench Browser (allowed by the owner); each run's link is shown.",
        metric_tiles={"geekbench6_cpu": [("single_core_score", "CPU, Single-Core")]})


def _web_section(export: Mapping) -> str:
    from app.web.benchmarks import CHROMIUM_NOTE
    html = _tiles_section(
        export, "Browser tests", WEB_TESTS,
        "The browserbench.org pages' own scores, run by the app in a new empty browser profile. Higher is faster. "
        "Scores compare only with the same browser and version (shown under each tile). Nothing was uploaded.",
        decimals=1)
    if html and any(CHROMIUM_NOTE in str((_mapping(r) or {}).get("note") or "") for r in export.get("runs") or []):
        html = html.replace("<h2>Browser tests</h2>", "<h2>Browser tests</h2><p class=\"uneven\">Run on Chromium, "
                            "not Google Chrome (this system has no Google Chrome): these scores are NOT comparable "
                            "with Google Chrome results.</p>", 1)
    return html


YCRUNCHER_TESTS = (("ycruncher_pi_1b", "Pi, 1 billion digits", "s"), ("ycruncher_pi_2_5b", "Pi, 2.5 billion digits", "s"))


def _ycruncher_section(export: Mapping) -> str:
    return _tiles_section(
        export, "y-cruncher", YCRUNCHER_TESTS,
        "y-cruncher's own time to compute Pi on every CPU thread, in seconds. Lower is faster. Each size can be "
        "compared only with the same size and y-cruncher version (HWBOT and numberworld.org list such times). It "
        "uses a lot of memory: 2.5 billion digits needs much more than 1 billion. Nothing was uploaded.",
        decimals=3)


GPU_TESTS = (("gravitymark_vulkan", "GravityMark, Vulkan", "FPS"), ("gravitymark_opengl", "GravityMark, OpenGL", "FPS"),
             ("gravitymark_d3d12", "GravityMark, Direct3D 12", "FPS"), ("vkmark", "vkmark (Vulkan)", "points"),
             ("glmark2", "glmark2 (OpenGL)", "points"))


def _gpu_bench_section(export: Mapping) -> str:
    return _tiles_section(
        export, "GPU benchmarks", GPU_TESTS,
        "GravityMark 1.89's average frames per second, full screen with vsync off: the same API compares between "
        "Windows and Linux on the same card. vkmark and glmark2 (Linux) give their own score for their default "
        "scenes in an 800x600 window. Higher is faster. Under WSL the GPU goes through a translation layer, so only "
        "a real Linux install measures the card. Nothing was uploaded.",
        decimals=1)


HANDBRAKE_TESTS = (("handbrake_x264_1080p", "H.264 (x264), 1080p", "FPS"),
                   ("handbrake_x265_1080p", "H.265 (x265), 1080p", "FPS"))


def _handbrake_section(export: Mapping) -> str:
    return _tiles_section(
        export, "HandBrake", HANDBRAKE_TESTS,
        "HandBrake's own average encoding speed, in frames per second, for the Big Buck Bunny 1080p clip (10:34 "
        "min) with HandBrake's presets Fast 1080p30 (H.264) and H.265 MKV 1080p30, on the CPU. Higher is faster. "
        "Comparable only with the same preset, clip and HandBrake version. Nothing was uploaded.",
        decimals=1)


def _model_sections(export: Mapping) -> str:
    """One section per fixed LM Studio model (app/ai/model_set.py), also one the owner removed since."""
    from app.ai.model_set import CONTEXT, PP, TG, all_models
    try:
        models = all_models()
    except Exception:                   # settings not readable: the built-in names only
        from app.ai.model_set import MODELS as models
    ids = list(models) + sorted({str(r.get("benchmark_name")) for r in export.get("runs") or []
                                 if str(r.get("benchmark_name", "")).startswith("llama_benchy_")} - set(models))
    sections = []
    for test_id in ids:
        title, key, quant, _size = models.get(test_id, (test_id, "", "", ""))
        model = f"{key} {quant}" if key else "the model named on the tile"
        sections.append(_tiles_section(
            export, f"{title} (llama-benchy)", ((test_id, f"{title}, {quant}" if quant else title, "tok/s"),),
            f"Token generation in tokens per second (llama-benchy, total tg at depth 0, one request, gpt2 token "
            f"counts) for {model} in LM Studio, loaded by the app with context {CONTEXT}, every layer on the "
            f"graphics card and one request at a time; prompt {PP} tokens, {TG} generated"
            + "; MTP (speculative decoding) off. Higher is faster. Comparable only with the same model, quantization, LM Studio engine, llama-benchy "
            "version and MTP setting. Nothing was uploaded.", decimals=1, chart_specs=AI_CHARTS, ai=True,
            settings={test_id: [("Prompt tokens (pp)", PP), ("Generated tokens (tg)", TG),
                                ("Context depth (tokens)", 0), ("Concurrency (requests at once)", 1),
                                ("Loaded context (tokens)", CONTEXT)]}))
    return "".join(sections)


MLPERF_TESTS = (("mlperf_client", "Phi-4 mini", "tok/s"), ("mlperf_client_llama31", "Llama 3.1 8B", "tok/s"),
                ("mlperf_client_phi4reason", "Phi-4 reasoning", "tok/s"), ("mlperf_client_qwen3", "Qwen3 8B", "tok/s"))


def _mlperf_section(export: Mapping) -> str:
    return _tiles_section(
        export, "MLPerf Client", MLPERF_TESTS,
        "MLPerf Client's own geomean token generation rate after the first token, in tokens per second, over its "
        "fixed prompts (all models Q4_0). Higher is faster. Comparable only with the same scenario, the same "
        "backend (llama.cpp CUDA, Windows ML DirectML or OpenVINO: shown on each tile) and the same MLPerf Client "
        "version. Nothing was uploaded.",
        decimals=1, chart_specs=AI_CHARTS)


PASSMARK_TESTS = (("passmark_cpu", "CPU Mark", "points"), ("passmark_2d", "2D Graphics Mark", "points"),
                  ("passmark_3d", "3D Graphics Mark", "points"), ("passmark_memory", "Memory Mark", "points"))


SEVENZIP_TESTS = (("sevenzip_benchmark", "Command line (7z b), total rating", "MIPS"),
                  ("sevenzip_fm_benchmark", "File Manager benchmark, total rating", "GIPS"))
STORAGE_TESTS = (("diskspd", "DiskSpd, sequential read", "MiB/s"), ("fio", "fio, sequential read", "MiB/s"))
FREE_LLAMA_TESTS = (("llama_benchy", "llama-benchy, model chosen for the run", "tok/s"),)


def _sevenzip_section(export: Mapping) -> str:
    return _tiles_section(
        export, "7-Zip", SEVENZIP_TESTS,
        "7-Zip's own benchmark rating (compress and decompress, every CPU thread). Higher is faster. 1 GIPS = "
        "1000 MIPS; the command line and the File Manager benchmark are separate tests and compare only with "
        "the same test and 7-Zip version. Nothing was uploaded.")


def _storage_section(export: Mapping) -> str:
    return _tiles_section(
        export, "Storage", STORAGE_TESTS,
        "Sequential read in MiB/s (1 MiB blocks, queue depth 8) on the drive that holds the app's data, with the "
        "OS cache off. Higher is faster. Each run also measured sequential write and random 4 KiB read and write "
        "(queue depth 32): MiB/s, IOPS and latency are in Extra metrics below and in storage_report.md in the run "
        "folder. DiskSpd and fio compare only with the same tool. Nothing was uploaded.", decimals=1)


def _free_llama_section(export: Mapping) -> str:
    return _tiles_section(
        export, "llama-benchy (model chosen for the run)", FREE_LLAMA_TESTS,
        "Token generation in tokens per second with the LM Studio model and settings chosen before the run (they "
        "are on the tile and in the runs table, MTP on or off with them). Higher is faster. Comparable only with "
        "the same model, quantization, settings, MTP setting and LM Studio engine; for results that compare between PCs use the fixed AI "
        "models. Nothing was uploaded.", decimals=1, chart_specs=AI_CHARTS, ai=True)


def _passmark_section(export: Mapping) -> str:
    return _tiles_section(
        export, "PassMark PerformanceTest", PASSMARK_TESTS,
        "PassMark PerformanceTest's own marks. Higher is faster. Each mark is PassMark's summary of its group of "
        "tests (CPU, 2D graphics, 3D graphics, memory) and can be compared only with the same mark of the same "
        "PerformanceTest version on passmark.com. PassMark's free version may send the results to PassMark.")


def _pugetbench_section(export: Mapping) -> str:
    from app.pro.pugetbench import TESTS
    return _tiles_section(
        export, "PugetBench for Creators", TESTS,
        "PugetBench's Overall Score for each application, TYPED IN BY YOU from PugetBench's results screen (a "
        "manual entry: the app did not read it). Higher is faster. Scores can be compared only with the same "
        "application, preset and PugetBench version. PugetBench's free version may upload its results to Puget "
        "Systems; command-line runs need Puget's paid license, so the app does not run it.", readings=False)


# llama-benchy's measurements (app/ai/llama_benchy.py COLUMNS), stored per depth and concurrency: "pp_tok_s@d0_c1",
# "ctx_..." for the request that loads the context when prefix caching is on (owner, 2026-10-22: the report showed
# only token generation)
AI_COLUMNS = (("pp_tok_s", "Prompt processing (tok/s)"), ("tg_tok_s", "Token generation (tok/s)"),
              ("tg_req_tok_s", "Token generation per request (tok/s)"), ("peak_tok_s", "Peak token generation (tok/s)"),
              ("ttfr_ms", "Time to first response (s)"), ("e2e_ttft_ms", "Time to first token (s)"))
AI_METRIC = re.compile(r"^(ctx_)?([a-z0-9_]+?)@d(\d+)_c(\d+)$")


def _ai_rows(metrics: Mapping) -> dict:
    """{(concurrency, depth, context prefill): {measurement: mean}} from a llama-benchy test's metric summaries."""
    rows: dict = {}
    for key, m in metrics.items():
        found = AI_METRIC.match(str(key))
        mean = (_mapping(m) or {}).get("mean")
        if found and isinstance(mean, (int, float)) and math.isfinite(mean):
            ctx, name, depth, conc = found.groups()
            rows.setdefault((int(conc), int(depth), not ctx), {})[name] = float(mean)
    return rows


def _ai_settings(details: dict, metrics: Mapping) -> dict:
    """The llama-benchy settings in words (owner, 2026-10-24: the report did not say pp, tg, context depth or
    concurrency): pp/tg split in two, then the depths and concurrency levels the run measured."""
    rows = _ai_rows(metrics)
    depths = sorted({depth for (_, depth, measured) in rows if measured})
    levels = sorted({conc for (conc, _, _) in rows})
    out: dict = {}
    for key, value in details.items():
        if key == "pp/tg" and "/" in value:
            pp, tg = value.split("/", 1)
            out["Prompt tokens (pp)"], out["Generated tokens (tg)"] = pp, tg
            if depths:
                out["Context depth (tokens)"] = ", ".join(f"{d:,}" for d in depths)
            if levels:
                out["Concurrency (requests at once)"] = ", ".join(str(c) for c in levels)
        elif key == "Context":
            out["Loaded context (tokens)"] = value
        elif key == "Parallel":
            out["Parallel requests LM Studio allows"] = value
        elif key == "Speculative":
            out["Speculative decoding (MTP)"] = value
        elif key == "LM Studio saved":
            out["LM Studio's saved settings for it"] = value
        else:
            out[key] = value
    return out


def _settings_table(details: Mapping) -> str:
    return ("<h4>Test settings</h4>" + '<table class="kv">'
            + "".join(f"<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>" for k, v in details.items()) + "</table>")


def _ai_value(name: str, value: Optional[float]) -> str:
    if value is None:
        return "-"
    return f"{value / 1000:,.2f}" if name.endswith("_ms") else f"{value:,.1f}"


def _ai_tiles(metrics: Mapping) -> list:
    """Prompt processing and time to first token next to the token generation tile (one request, smallest depth)."""
    rows = _ai_rows(metrics)
    measured = [k for k in rows if k[2]]
    first = rows[min(measured)] if measured else None
    if not first:
        return []
    return [f'<div class="tile good"><div class="label">{label}</div><div class="value">'
            f"{_ai_value(name, first[name])} <span>{unit}</span></div></div>"
            for name, label, unit in (("pp_tok_s", "Prompt processing", "tok/s"),
                                      ("e2e_ttft_ms", "Time to first token", "s")) if name in first]


def model_memory_text(metrics: Mapping) -> str:
    """The AI model program's own memory at its most (plan "GPU per program" step 3), mean of the measured runs."""
    def most(key):
        v = (_mapping(metrics.get(f"tel_gpu_model_{key}_max")) or {}).get("mean")
        return v if isinstance(v, (int, float)) and math.isfinite(v) else None
    dedicated, shared = most("dedicated"), most("shared")
    if dedicated is None:
        return ""
    return (f"{dedicated:.2f} GiB on the graphics card" + (f", {shared:.2f} GiB in the PC's memory (shared)"
                                                            if shared is not None else ""))


def _ai_table(metrics: Mapping) -> str:
    """Every llama-benchy measurement: one row per concurrency, context depth and phase (mean of the measured runs)."""
    rows = _ai_rows(metrics)
    if not rows:
        return ""
    cols = [c for c in AI_COLUMNS if any(c[0] in r for r in rows.values())]
    head = "".join(f"<th>{esc(label)}</th>" for _, label in cols)
    body = "".join(
        f"<tr><td>{conc}</td><td>{depth:,}</td><td>{'measured' if measured else 'context prefill (prefix cache)'}</td>"
        + "".join(f"<td>{_ai_value(name, values.get(name))}</td>" for name, _ in cols) + "</tr>"
        for (conc, depth, measured), values in sorted(rows.items()))
    return ("<h4>All llama-benchy measurements</h4>"
            '<div class="table-wrap"><table><thead><tr><th>Requests at once</th><th>Context depth (tokens)</th>'
            f"<th>Phase</th>{head}</tr></thead><tbody>{body}</tbody></table></div>"
            '<p class="muted">Average of the measured runs. Context depth: tokens already in the conversation before '
            "the prompt. Time to first token: from sending the prompt to the first generated token (it includes "
            "prompt processing). A context prefill row is the request that loads the context when prefix caching is "
            "on; the measured row after it reuses the cache. Higher tok/s is faster, a shorter time is faster.</p>")


def _tiles_section(export: Mapping, heading: str, tests, explanation: str, readings: bool = True,
                   decimals: int = 0, chart_specs=BLENDER_CHARTS, metric_tiles=None, ai: bool = False,
                   settings=None) -> str:
    """A tool with several tests, each with its own unit: one tile per test, what ran, how the PC behaved and
    charts over time. metric_tiles {test: [(metric, label)]}: more tiles of that test from its metrics (the mean
    of its measured runs), e.g. Geekbench's Single-Core Score next to the Multi-Core one. settings {test: [(label,
    value)]}: what a test is set to before it runs (the fixed AI models), shown also when it did not finish."""
    session_is_test = _truthy((_mapping(export.get("session")) or {}).get("is_test"))
    names = [t[0] for t in tests]
    by_test: dict = {}
    for run in export.get("runs") or []:
        m = _mapping(run) or {}
        name = str(m.get("benchmark_name") or "")
        if name not in names or _truthy(m.get("is_warmup")):
            continue
        if m.get("status") != "completed" or session_is_test or not _truthy(m.get("is_test")):
            by_test.setdefault(name, []).append(m)
    if not by_test:
        return ""
    summaries = _mapping(export.get("summaries")) or {}
    metrics = _mapping(export.get("metric_summaries")) or {}
    tiles, blocks = [], []
    for name, engine, unit in tests:
        runs = by_test.get(name)
        if not runs:
            continue
        done = [r for r in runs if r.get("status") == "completed"]
        if not done:
            tiles.append(f'<div class="tile bad"><div class="label">{esc(engine)}</div>'
                         '<div class="value"><span>no score</span></div></div>')
            known = (settings or {}).get(name)
            blocks.append(f"<h3>{esc(engine)}</h3><p>The test did not finish: {esc(failure_reason(runs[-1].get('note')))}.</p>"
                          + (_settings_table(dict((k, str(v)) for k, v in known)) if known else ""))
            continue
        mean = (_mapping((_mapping(summaries.get(name)) or {}).get("stats")) or {}).get("mean")
        score = _whole(mean) if not decimals or _whole(mean) is None else float(mean)
        unit = str(done[-1].get("unit") or unit)          # the unit the program printed
        tiles.append(f'<div class="tile good"><div class="label">{esc(engine)}</div><div class="value">'
                     + (f"{score:,.{decimals}f} <span>{unit}</span>" if score is not None else "<span>-</span>")
                     + "</div></div>")
        if ai:
            tiles += _ai_tiles(_mapping(metrics.get(name)) or {})
        for metric, label in (metric_tiles or {}).get(name, []):
            m = _mapping((_mapping(metrics.get(name)) or {}).get(metric)) or {}
            value = _whole(m.get("mean"))
            if value is not None:
                tiles.append(f'<div class="tile good"><div class="label">{esc(label)}</div><div class="value">'
                             f"{value:,} <span>{esc(m.get('unit') or unit)}</span></div></div>")
        details = {}
        for part in str(done[-1].get("note") or "").split("; "):
            key, sep, value = part.partition(": ")
            if sep:
                details[key] = value
        details["Measured runs"] = str(len(done)) + (" (the score is their average)" if len(done) > 1 else "")
        retried = sum(1 for r in runs if str(r.get("note") or "").startswith("Retry after a failed try"))
        extra = sum(1 for r in runs if str(r.get("note") or "").startswith("Extra run:"))
        if retried:
            details["Run again after a failure"] = f"{retried} (the failed tries are in the runs table, not in the score)"
        if extra:
            details["Extra runs"] = f"{extra} (the scores varied a lot, so more runs were added)"
        if ai:
            details = _ai_settings(details, _mapping(metrics.get(name)) or {})
        model = model_memory_text(_mapping(metrics.get(name)) or {})
        if model:
            details["The model's program"] = model
        from app.ai import model_fit
        if model_fit.split(_mapping(metrics.get(name)) or {}):
            details["All on the graphics card?"] = model_fit.SPLIT_TEXT
        kv = "".join(f"<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>" for k, v in details.items())
        if not readings:            # typed in by the owner: no readings were taken during the test
            blocks.append(f"<h3>{esc(engine)}</h3>" + f'<table class="kv">{kv}</table>')
            continue
        charts = _series_charts(done[-1], chart_specs)
        blocks.append(
            f"<h3>{esc(engine)}</h3>" + ("<h4>Test settings</h4>" if ai else "") + f'<table class="kv">{kv}</table>'
            + (_ai_table(_mapping(metrics.get(name)) or {}) if ai else "") +
            "<h4>During the test</h4>" + _during_test(done[-1], _mapping(metrics.get(name)) or {})
            + ("<h4>Over time (last run)</h4>" + "".join(charts) if charts else
               '<p class="muted">No readings over time were stored for this run.</p>'))
    return (f'<section><h2>{esc(heading)}</h2><div class="game"><div class="tiles">' + "".join(tiles) + "</div>"
            f'<p class="muted">{esc(explanation)}</p>' + "".join(blocks) + "</div></section>")


def _session_name(session: Any) -> str:
    mapping = _mapping(session)
    if mapping is not None:
        name = mapping.get("name")
        if isinstance(name, str) and name:
            return esc(name)
    return esc("Untitled session")


def _emulated(export: Mapping) -> set:
    """Tests whose program ran emulated (the session manifest says so; app/emulation.py)."""
    used = (_mapping(export.get("manifest")) or {}).get("benchmarks") or []
    return {str(b.get("name")) for b in used if isinstance(b, Mapping) and b.get("comparable_to_native") is False}


def _label(name: str, emulated: set, titles: Optional[Mapping] = None) -> str:
    """The test's name with "(emulated)" next to it when it ran emulated (owner, 2026-10-23: inside the report too);
    a game by its full name (titles: _game_titles)."""
    shown = (titles or {}).get(name, name)
    return f"{shown} (emulated)" if name in emulated else shown


def _game_titles(export: Mapping) -> dict:
    """{stored name: the game's full name} for the session's game runs, from its manifest (owner, 2026-11-11:
    "Red Dead Redemption 2" in the report, not "frames_rdr2"). Other tests keep their names."""
    used = (_mapping(export.get("manifest")) or {}).get("benchmarks") or []
    titles = {str(b.get("name")): str(b.get("display_name")).split(" (")[0] for b in used
              if isinstance(b, Mapping) and b.get("display_name")}
    return {name: titles[name] for name in _game_runs(export) if name in titles}


def _tested_names(export: Mapping) -> list:
    """The benchmarks of the session in run order (real runs only), each once."""
    runs = export.get("runs") if isinstance(export.get("runs"), list) else []
    names = []
    for r in runs:
        if isinstance(r, Mapping) and not _truthy(r.get("is_test")):
            name = r.get("benchmark_name")
            if isinstance(name, str) and name and name not in names:
                names.append(name)
    return names


def _tested_title(export: Mapping) -> str:
    """What was tested, for the big title (owner, 2026-10-19: not "Automated <date>"); "" when no run."""
    emulated = _emulated(export)
    titles = _game_titles(export)
    names = [_label(n, emulated, titles) for n in _tested_names(export)]
    if len(names) > 4:
        names = names[:3] + [f"and {len(names) - 3} more"]
    return esc(" · ".join(names))


def _header_section(export: Mapping) -> str:
    session = _mapping(export.get("session")) or {}
    name = _session_name(session)
    session_id = _text(session.get("id"), "-")
    created_at = _text(session.get("created_at"), "-")
    tested = _tested_title(export)

    parts = ["<section class=\"header\">"]
    if tested:
        parts += [f'<h1 dir="auto" class="tested">{tested}</h1>',
                  f'<p class="session" dir="auto">{name} · Session #{session_id} - created {created_at}</p>']
    else:
        parts += [f'<h1 dir="auto">{name}</h1>', f"<p>Session #{session_id} - created {created_at}</p>"]

    if _truthy(session.get("is_test")):
        parts.append('<p class="badge test">TEST DATA - not real results</p>')

    from app.report_set import busy_runs, busy_what, skipped_note
    used = (_mapping(export.get("manifest")) or {}).get("benchmarks") or []
    titles = {**{str(b.get("name")): str(b.get("display_name")) for b in used     # the badges name each test
                 if isinstance(b, Mapping) and b.get("display_name")}, **_game_titles(export)}
    from app.trust import AGAIN, power, power_html, verdict
    for name in _tested_names(export):        # one trust line per test, above the numbers (plan 4.2)
        v = verdict(export, name)
        if v["level"] != AGAIN:               # Run again: the badge below says it, with each run
            on = power(export, name)["text"]        # battery or charger, always said (owner 2026-12-13)
            parts.append(f'<p class="badge trust {v["level"]}">{esc(_label(name, _emulated(export), titles))}: '
                         f'{esc(v["text"])}{" · " + power_html(on) if on else ""}</p>')
    for name in _tested_names(export):        # seen at once, above the numbers (owner, 2026-11-12)
        busy = busy_runs(export, name)
        if busy:
            parts.append(f'<p class="badge again">Run again: other programs were using {busy_what(busy)} during '
                         f'{esc(_label(name, _emulated(export), titles))}: {esc("; ".join(busy))}</p>')
        info = [] if busy else busy_runs(export, name, stress=True)
        if info:            # a stress test: shown, not a reason to run it again
            parts.append(f'<p class="muted">Other programs during {esc(_label(name, _emulated(export), titles))} '
                         f'(information; a stress test is judged by its own work and checks): '
                         f'{esc("; ".join(info))}</p>')
    for name in _tested_names(export):        # the Skip button: how far the test got (owner, 2026-10-20)
        note = skipped_note([_mapping(r) or {} for r in export.get("runs") or []
                             if (_mapping(r) or {}).get("benchmark_name") == name])
        if note:
            parts.append(f'<p class="badge manual">{esc(note)}</p>')

    parts.append(_mtp_badges(export))
    if _truthy(session.get("is_manual")):
        parts.append('<p class="badge manual">Contains manually entered results</p>')

    parts.append("</section>")
    return "".join(parts)


def _mtp_badges(export: Mapping) -> str:
    """An AI test with MTP on, seen at once at the top: its speed is not the steady score (owner 2026-11-27)."""
    from app.history import MODEL, speculative
    runs = [_mapping(r) or {} for r in export.get("runs") or []]
    titles = _game_titles(export)
    badges = []
    for name in _tested_names(export):
        own = [r for r in runs if r.get("benchmark_name") == name]
        if name.startswith("llama_benchy") and "MTP on" in (speculative(own) or ""):
            models = sorted({m.group(1) for r in own for m in [MODEL.search(str(r.get("note") or ""))] if m})
            model = f" ({', '.join(models)})" if models else ""
            badges.append(f'<p class="badge mtp">MTP ON (speculative decoding): '
                          f'{esc(_label(name, _emulated(export), titles) + model)}. Faster, but each run differs; '
                          "compared only with other runs with MTP on.</p>")
    return "".join(badges)


def _run_lines(export: Mapping, name: Any) -> list:
    """Every run's own result for one benchmark, in run order: the warm-up first (not counted), then each
    measured run, as (label, value HTML, note)."""
    runs = export.get("runs") if isinstance(export.get("runs"), list) else []
    own = [r for r in runs if isinstance(r, Mapping) and r.get("benchmark_name") == name
           and not _truthy(r.get("is_test"))]
    own.sort(key=lambda r: (not _truthy(r.get("is_warmup")), r.get("run_index") or 0))
    lines = []
    for r in own:
        warmup = _truthy(r.get("is_warmup"))
        label = "Warm-up" if warmup else f"Run {r.get('run_index')}"
        score = r.get("score")
        ok = isinstance(score, (int, float)) and not isinstance(score, bool)
        value = (_format_number(score) + (f" {esc(r.get('unit'))}" if r.get("unit") else "")) if ok \
            else esc(r.get("status") or "no result")
        lines.append((label, value, "not counted" if warmup else ""))
    return lines


def _each_run(export: Mapping, name: Any) -> str:
    return "<br>".join(f"{label}: {value}" + (f" ({note})" if note else "")
                       for label, value, note in _run_lines(export, name)) or "-"


def _summary_section(export: Mapping) -> str:
    """One card per benchmark, readable on a phone: each run on its own line, then the average (mean) and the
    other numbers under it."""
    emulated = _emulated(export)
    summaries = _mapping(export.get("summaries"))
    if summaries is None or not summaries:
        return (
            "<section>"
            "<h2>Summary</h2>"
            "<p>No results recorded.</p>"
            "</section>"
        )

    cards = []
    for name in sorted(summaries.keys(), key=lambda item: str(item)):
        data = _mapping(summaries.get(name)) or {}
        stats = _mapping(data.get("stats")) or {}

        included = data.get("included")
        runs_used = str(included) if isinstance(included, int) and not isinstance(included, bool) else "-"
        if _truthy(data.get("mixed_sources")):
            runs_used += " (mixed manual/real)"
        lines = _run_lines(export, name)
        unit = ""
        runs = export.get("runs") if isinstance(export.get("runs"), list) else []
        for r in runs:
            if isinstance(r, Mapping) and r.get("benchmark_name") == name and r.get("unit"):
                unit = f" {esc(r.get('unit'))}"
                break

        run_rows = "".join(
            ('<tr class="warmup">' if note else "<tr>") + f"<th>{label}</th><td>{value}"
            + (f' <span class="muted">({note})</span>' if note else "") + "</td></tr>"
            for label, value, note in lines) or '<tr><th>Runs</th><td>-</td></tr>'
        mean = _format_number(stats.get("mean"))
        average = (f'<tr class="average"><th>Average (mean)</th><td>{mean}'
                   + (unit if mean != "-" else "") + "</td></tr>")
        numbers = [("Median", _format_number(stats.get("median"))), ("Min", _format_number(stats.get("min"))),
                   ("Max", _format_number(stats.get("max"))), ("Std dev", _format_number(stats.get("stdev"))),
                   ("CV %", _cv_text(stats.get("cv_percent"))), ("Runs used", runs_used),
                   ("Excluded", _format_excluded(data.get("excluded")))]
        stat_rows = "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in numbers)
        cards.append(
            '<div class="sum-card">'
            f'<h3 dir="auto">{esc(_label(name, emulated, _game_titles(export)))}</h3>'
            '<table class="sum">'
            f"<tbody>{run_rows}{average}{stat_rows}</tbody>"
            "</table>"
            "</div>"
        )

    return (
        "<section>"
        "<h2>Summary</h2>"
        '<div class="sum-cards">'
        + "".join(cards)
        + "</div>"
        "</section>"
    )


def _runs_section(export: Mapping) -> str:
    emulated = _emulated(export)
    titles = _game_titles(export)
    runs = export.get("runs")
    if not isinstance(runs, list) or not runs:
        return (
            "<section>"
            "<h2>Runs</h2>"
            "<p>No runs recorded.</p>"
            "</section>"
        )

    rows = []
    for run in runs:
        mapping = _mapping(run) or {}

        benchmark = _text(_label(str(mapping.get("benchmark_name") or ""), emulated, titles) or None, "-")
        run_index = _text(mapping.get("run_index"), "-")
        status = mapping.get("status")
        status_text = _text(status, "-")
        score = mapping.get("score")
        unit = _text(mapping.get("unit"), "-")
        time_text = _text(mapping.get("timestamp"), "-")
        note = _text(mapping.get("note"), "-")

        if status == "completed":
            score_text = _format_number(score)
        else:
            score_text = "-"

        flags = []
        if _truthy(mapping.get("is_warmup")):
            flags.append("warmup")
        if _truthy(mapping.get("is_test")):
            flags.append("test")
        if _truthy(mapping.get("is_manual")):
            flags.append("manual")
        flags_text = ", ".join(flags) if flags else "-"

        rows.append(
            "<tr>"
            f"<td>{benchmark}</td>"
            f"<td>{run_index}</td>"
            f"<td>{status_text}</td>"
            f"<td>{score_text}</td>"
            f"<td>{unit}</td>"
            f"<td>{flags_text}</td>"
            f"<td>{time_text}</td>"
            f'<td class="note" dir="auto">{note}</td>'
            "</tr>"
        )

    table = (
        "<table>"
        "<thead>"
        "<tr>"
        "<th>Benchmark</th>"
        "<th>Run</th>"
        "<th>Status</th>"
        "<th>Score</th>"
        "<th>Unit</th>"
        "<th>Flags</th>"
        "<th>Time</th>"
        "<th>Note</th>"
        "</tr>"
        "</thead>"
        "<tbody>"
        + "".join(rows)
        + "</tbody>"
        "</table>"
    )

    return (
        "<section>"
        "<h2>Runs</h2>"
        '<div class="table-wrap">'
        + table
        + "</div>"
        "</section>"
    )


def _charts_section(export: Mapping) -> str:
    """One bar per measured run of each test (completed, not warm-up; test runs only in a test session)."""
    from app.charts import bar_chart
    session_is_test = _truthy((_mapping(export.get("session")) or {}).get("is_test"))
    by_test: dict = {}
    for run in export.get("runs") or []:
        m = _mapping(run) or {}
        if (m.get("status") != "completed" or _truthy(m.get("is_warmup"))
                or (_truthy(m.get("is_test")) and not session_is_test)):
            continue
        by_test.setdefault(str(m.get("benchmark_name") or "-"), []).append(m)
    used = (_mapping(export.get("manifest")) or {}).get("benchmarks") or []
    titles = {str(b.get("name")): str(b.get("display_name")) for b in used
              if isinstance(b, Mapping) and b.get("display_name")}
    charts = []
    for name, runs in sorted(by_test.items()):
        if len(runs) < 2:
            continue                      # one bar says nothing the table does not
        svg = bar_chart(f"{titles.get(name, name)}, each measured run", [f"Run {_text(r.get('run_index'), str(i + 1))}"
                                                        for i, r in enumerate(runs)],
                        [r.get("score") for r in runs], unit=_text(runs[0].get("unit"), ""))
        if svg:
            # inline SVG needs no xmlns in HTML; no ":" may reach the page (see esc)
            svg = svg.replace(' xmlns="http://www.w3.org/2000/svg"', "").replace(":", "&#58;")
            charts.append(f'<div class="chart">{svg}</div>')
    if not charts:
        return ""
    return "<section><h2>Charts</h2>" + "".join(charts) + "</section>"


def _metric_group(name: str) -> str:
    return "Telemetry" if str(name).startswith("tel_") else "Run"


def _metrics_section(export: Mapping) -> str:
    """Extra numbers per benchmark (frame capture, telemetry) over the same runs as the statistics."""
    summaries = _mapping(export.get("metric_summaries"))
    if not summaries:
        return ""
    titles = _game_titles(export)
    rows = []
    for bench in sorted(summaries, key=str):
        metrics = _mapping(summaries.get(bench)) or {}
        for name in sorted(metrics, key=lambda n: (_metric_group(n) == "Telemetry", str(n))):
            m = _mapping(metrics.get(name)) or {}
            if _truthy(m.get("mixed_units")):
                numbers = '<td colspan="3">units differ between runs; not summarized</td>'
            else:
                numbers = "".join(f"<td>{_format_number(m.get(k))}</td>" for k in ("mean", "min", "max"))
            rows.append(
                "<tr>"
                f"<td>{_text(titles.get(bench, bench))}</td>"
                f"<td>{_metric_group(name)}</td>"
                f"<td>{_text(name)}</td>"
                f"{numbers}"
                f"<td>{_text(m.get('unit'))}</td>"
                f"<td>{_text(m.get('count'))}</td>"
                "</tr>"
            )
    if not rows:
        return ""
    return (
        "<section>"
        "<h2>Extra metrics</h2>"
        "<p>Frame capture numbers and telemetry (tel_*) recorded with each run, over the same runs as the "
        "statistics. A reading a source could not give is absent, never 0.</p>"
        '<div class="table-wrap"><table>'
        "<thead><tr><th>Benchmark</th><th>Kind</th><th>Metric</th><th>Mean</th><th>Min</th><th>Max</th>"
        "<th>Unit</th><th>Runs</th></tr></thead>"
        "<tbody>" + "".join(rows) + "</tbody>"
        "</table></div>"
        "</section>"
    )


def _environment_section(export: Mapping) -> str:
    manifest = _mapping(export.get("manifest"))
    environment = _mapping(manifest.get("environment")) if manifest is not None else None

    if environment is None:
        return (
            "<section>"
            "<h2>Environment</h2>"
            "<p>Environment not recorded for this session.</p>"
            "</section>"
        )

    rows = []
    for field, label in ENVIRONMENT_FIELDS:
        entry = _mapping(environment.get(field))
        if entry is None:
            value_text = "unavailable"
            status_text = "unavailable"
        else:
            value = entry.get("value")
            status = entry.get("status")

            if status == "unavailable" or value is None:
                value_text = "unavailable"
            else:
                value_text = _format_environment_value(value)

            if status is None:
                status_text = "unavailable"
            else:
                status_text = esc(status)

        rows.append(
            "<tr>"
            f"<td>{esc(label)}</td>"
            f"<td>{value_text}</td>"
            f"<td>{status_text}</td>"
            "</tr>"
        )

    table = (
        '<table class="env">'
        "<thead>"
        "<tr>"
        "<th>Field</th>"
        "<th>Value</th>"
        "<th>Status</th>"
        "</tr>"
        "</thead>"
        "<tbody>"
        + "".join(rows)
        + "</tbody>"
        "</table>"
    )

    return (
        "<section>"
        "<h2>Environment</h2>"
        '<div class="table-wrap">'
        + table
        + "</div>"
        "</section>"
    )


def _conditions_section(export: Mapping) -> str:
    """What the PC was doing right before the run (power, power plan, background load), read by the app."""
    manifest = _mapping(export.get("manifest")) or {}
    conditions = _mapping(manifest.get("conditions")) or {}
    items = [m for m in (_mapping(i) for i in conditions.get("items") or []) if m]
    if not items:
        return ""
    rows = "".join(
        f'<tr><td>{esc(i.get("name"))}</td><td>{esc(i.get("value"))}</td>'
        f'<td>{"OK" if _truthy(i.get("ok")) else "Check: " + esc(i.get("advice") or "may lower the scores")}</td></tr>'
        for i in items)
    bad = not all(_truthy(i.get("ok")) for i in items)
    return ("<section><h2>PC before the run</h2>"
            + (f'<p class="muted">Read at {esc(conditions.get("read_at"))}.'
               + (" Something here may have made the scores lower or uneven." if bad else "") + "</p>")
            + '<div class="table-wrap"><table><thead><tr><th>Check</th><th>Value</th><th>Result</th></tr></thead>'
            "<tbody>" + rows + "</tbody></table></div></section>")


def _earlier_section(export: Mapping) -> str:
    """This session's score next to the same test on the same PC before (newest earlier session first)."""
    rows = [m for m in (_mapping(r) for r in export.get("earlier") or []) if m]
    if not rows:
        return ""
    titles = _game_titles(export)
    body = []
    for r in rows:
        unit = esc(r.get("unit") or "")
        earlier = [m for m in (_mapping(e) for e in r.get("earlier") or []) if m]
        cmp = _mapping(r.get("compare")) or {}
        issues = [i for i in (_mapping(x) for x in cmp.get("issues") or []) if i]
        blocked = cmp.get("status") == "not_comparable"
        delta = cmp.get("delta_percent")
        change = "-" if blocked or not isinstance(delta, (int, float)) else f"{delta:+.1f}%"
        why = "; ".join(str(i.get("message")) for i in issues if i.get("code") not in ("few_runs", "test_data"))
        history = ", ".join(f"{_format_number(e.get('mean'))} ({esc(str(e.get('created_at') or '')[:10])})"
                            for e in earlier)
        body.append(
            f"<tr><td>{esc(titles.get(r.get('benchmark'), r.get('benchmark')))}</td>"
            f"<td>{_format_number(r.get('now'))} {unit}</td>"
            f"<td>{_format_number(earlier[0].get('mean'))} {unit}<br><span class=\"muted\">"
            f"{esc(earlier[0].get('name'))}</span></td>"
            f"<td>{'not comparable' if blocked else change}</td>"
            f'<td class="note">{esc(why) if why else "-"}</td><td>{history}</td></tr>')
    return ("<section><h2>Compared with earlier runs on this PC</h2>"
            '<p class="muted">The same test on the same PC in earlier sessions. A part or setting that changed since '
            "(RAM, graphics memory, kernel, driver...) is named in Notes. Change is this run against the newest earlier one. For scores, higher is faster; for times (ms, s) "
            "lower is faster. A different major version, architecture or runtime is not comparable.</p>"
            '<div class="table-wrap"><table><thead><tr><th>Test</th><th>Now</th><th>Before</th><th>Change</th>'
            "<th>Notes</th><th>Earlier sessions (newest first)</th></tr></thead><tbody>"
            + "".join(body) + "</tbody></table></div></section>")


def _reproducibility_section(export: Mapping) -> str:
    manifest = _mapping(export.get("manifest")) or {}
    run_settings = _mapping(manifest.get("run_settings")) or {}
    comparability = _mapping(manifest.get("comparability")) or {}
    app = _mapping(export.get("app")) or {}

    repetitions = _text(run_settings.get("repetitions"), "-")
    warmup_runs = _text(run_settings.get("warmup_runs"), "-")

    runtimes = comparability.get("runtimes")
    if isinstance(runtimes, (list, tuple)) and runtimes:
        runtimes_text = ", ".join(esc(item) for item in runtimes)
    else:
        runtimes_text = "-"

    any_emulated = comparability.get("any_emulated")
    if any_emulated is None:
        emulated_text = "-"
    else:
        emulated_text = "yes" if _truthy(any_emulated) else "no"

    app_version = _text(app.get("version"), "-")
    git_commit = _text(app.get("git_commit"), "-")
    exported_at = _text(export.get("exported_at"), "-")

    rows = (
        f"<tr><td>Repetitions</td><td>{repetitions}</td></tr>"
        f"<tr><td>Warmup runs</td><td>{warmup_runs}</td></tr>"
        f"<tr><td>Runtimes</td><td>{runtimes_text}</td></tr>"
        f"<tr><td>Emulated</td><td>{emulated_text}</td></tr>"
        f"<tr><td>App version</td><td>{app_version}</td></tr>"
        f"<tr><td>Git commit</td><td>{git_commit}</td></tr>"
        f"<tr><td>Exported at</td><td>{exported_at}</td></tr>"
    )

    table = (
        "<table>"
        "<thead>"
        "<tr>"
        "<th>Setting</th>"
        "<th>Value</th>"
        "</tr>"
        "</thead>"
        "<tbody>"
        + rows
        + "</tbody>"
        "</table>"
    )

    return (
        "<section>"
        "<h2>Reproducibility</h2>"
        '<div class="table-wrap">'
        + table
        + "</div>"
        "</section>"
    )


def _style_block() -> str:
    return (
        "<style>"
        ".chart{max-width:760px;margin:12px 0;--chart-bar:var(--accent);--chart-line:var(--accent);"
        "--chart-text:var(--muted);--chart-grid:var(--line);}"
        ":root{"
        "--bg:#f6f7fb;"
        "--panel:#ffffff;"
        "--text:#172033;"
        "--muted:#5b6478;"
        "--line:#d8dde8;"
        "--accent:#2456d6;"
        "--test:#b42318;"
        "--manual:#7a5af8;"
        "}"
        "@media (prefers-color-scheme: dark){"
        ":root{"
        "--bg:#10141c;"
        "--panel:#171d29;"
        "--text:#eef2fb;"
        "--muted:#a7b0c5;"
        "--line:#2b3447;"
        "--accent:#7aa2ff;"
        "--test:#ff8a80;"
        "--manual:#c4b5fd;"
        "}"
        "}"
        "body{"
        "margin:0;"
        "padding:24px;"
        "background:var(--bg);"
        "color:var(--text);"
        "font-family:system-ui,-apple-system,Segoe UI,Roboto,Arial,sans-serif;"
        "line-height:1.45;"
        "}"
        "main{"
        "max-width:1100px;"
        "margin:0 auto;"
        "}"
        "section{"
        "background:var(--panel);"
        "border:1px solid var(--line);"
        "border-radius:12px;"
        "padding:18px 20px;"
        "margin:0 0 18px;"
        "}"
        "h1,h2{"
        "margin:0 0 12px;"
        "line-height:1.2;"
        "}"
        "h1{"
        "font-size:1.7rem;"
        "}"
        "h1.tested{font-size:2rem;}"
        ".header p.session{color:var(--muted);margin:0;}"
        "h2{"
        "font-size:1.2rem;"
        "color:var(--accent);"
        "}"
        "p{"
        "margin:8px 0;"
        "}"
        ".badge{"
        "display:inline-block;"
        "padding:4px 10px;"
        "border-radius:999px;"
        "font-weight:600;"
        "font-size:0.9rem;"
        "}"
        ".badge.test{"
        "color:var(--test);"
        "border:1px solid var(--test);"
        "}"
        ".badge.again{display:block;border-radius:8px;color:#fff;background:#b45309;font-size:1rem;}"
        ".badge.trust{display:block;border-radius:8px;color:#fff;font-size:1rem;}.badge.trust.trusted{background:#1a7f37;}"
        ".badge.trust.care{background:#9a6700;}.badge.trust.none{background:#cf222e;}"
        ".badge.mtp{display:block;border-radius:8px;color:#fff;background:#7c3aed;font-size:1rem;}"
        ".badge.manual{"
        "color:var(--manual);"
        "border:1px solid var(--manual);"
        "}"
        ".table-wrap{"
        "overflow-x:auto;"
        "}"
        "table{"
        "width:100%;"
        "border-collapse:collapse;"
        "min-width:720px;"
        "}"
        "th,td{"
        "text-align:left;"
        "padding:9px 10px;"
        "border-bottom:1px solid var(--line);"
        "white-space:nowrap;"
        "}"
        "th{"
        "color:var(--muted);"
        "font-size:0.92rem;"
        "}"
        "tbody tr:last-child td{"
        "border-bottom:none;"
        "}"
        "td.note{white-space:normal;min-width:220px;}"
        ".sum-cards{display:flex;flex-wrap:wrap;gap:12px;}"
        ".sum-card{flex:1 1 280px;max-width:520px;border:1px solid var(--line);border-radius:10px;padding:10px 14px;}"
        ".sum-card h3{margin:2px 0 6px;font-size:1rem;overflow-wrap:anywhere;}"
        "table.sum{min-width:0;}"
        "table.env{min-width:0;}"
        "table.env td{white-space:normal;overflow-wrap:anywhere;}"
        "table.sum th,table.sum td{white-space:normal;padding:5px 6px;}"
        "table.sum th{width:45%;font-weight:400;}"
        "table.sum tr.warmup td,table.sum tr.warmup th{color:var(--muted);}"
        "table.sum tr.average th,table.sum tr.average td{font-weight:700;color:inherit;font-size:1.05rem;"
        "border-top:2px solid var(--line);}"
        ".tiles{display:flex;flex-wrap:wrap;gap:10px;margin:10px 0;}"
        ".tile{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px 16px;"
        "min-width:110px;}"
        ".tile .label{color:var(--muted);font-size:13px;}"
        ".tile .value{font-size:30px;font-weight:700;}"
        ".tile .value span{font-size:14px;font-weight:400;color:var(--muted);}"
        ".muted{color:var(--muted);}.uneven{color:#b45309;font-weight:600;}"
        ".tile.good .value{color:#1a7f37;}"
        ".tile.bad .value{color:var(--test);}"
        ".held{border-left:4px solid var(--line);padding:6px 12px;margin:6px 0;}"
        ".held.good{border-color:#1a7f37;}.held.warn{border-color:#d97706;}.held.bad{border-color:var(--test);}"
        "table.kv th{text-align:left;padding-right:16px;}"
        "img.proof{max-width:100%;height:auto;border-radius:6px;}"
        ".shots{display:flex;flex-wrap:wrap;gap:10px;}.shots figure{margin:0;width:220px;}"
        ".shots figcaption{color:var(--muted);font-size:13px;text-align:center;}.shots img.proof{cursor:zoom-in;}"
        ".shots img.proof:focus{position:fixed;inset:0;margin:auto;max-width:95vw;max-height:95vh;z-index:10;"
        "cursor:zoom-out;outline:none;box-shadow:0 0 0 100vmax rgba(0,0,0,0.8);}"
        "@media (max-width:600px){body{padding:16px;}section{padding:14px;}}"
        ".footer{"
        "color:var(--muted);"
        "font-size:0.95rem;"
        "}"
        "</style>"
    )


def render_summary_report(export: Mapping, outcomes: list) -> str:
    """The final report of a run of several tests (owner, 2026-10-20): the environment, then each test with how many
    times it ran, a short result (or that it failed, and why), the time it took and a link to its own report.
    outcomes: app/report_set.py test_outcome() rows with "title" and "file"."""
    from app.report_set import busy_what
    export_mapping = _mapping(export) or {}
    rows = []
    for o in outcomes:
        state = ('<span class="warn-text">Skipped</span>' if o.get("skipped") else
                 '<span class="good-text">Passed</span>' if o.get("passed") else '<span class="bad-text">FAILED</span>')
        link = f'<a href="{esc(o.get("file"))}">{esc(o.get("title"))}</a>' if o.get("file") else esc(o.get("title"))
        details = f'<div class="muted">{esc(o.get("details"))}</div>' if o.get("details") else ""
        trust = o.get("trust") or {}
        if trust.get("level") in ("trusted", "care"):     # Run again and failures are said below and above
            cls = "good-text" if trust["level"] == "trusted" else "warn-text"
            state += f'<div class="{cls}">{esc(trust["text"])}</div>'
        if o.get("busy"):
            state += '<div class="uneven">Run again</div>'
            details += (f'<div class="uneven">Other programs were using {busy_what(o["busy"])}: '
                        f'{esc("; ".join(o["busy"]))}</div>')
        rows.append(f"<tr><td>{link}</td><td>{state}</td><td>{esc(o.get('result'))}{details}</td>"
                    f"<td>{esc(o.get('runs'))}</td><td>{esc(o.get('time'))}</td></tr>")
    again = [o.get("title") for o in outcomes if o.get("busy")]
    what = busy_what([b for o in outcomes for b in o.get("busy") or []])
    # per test, never the whole run (owner 2026-12-03: s181 had one test to run again and one Trusted)
    others = len(outcomes) - len(again)
    again = (f'<p class="badge again">{len(again)} of {len(outcomes)} test{"s" if len(outcomes) > 1 else ""} '
             f'{"need" if len(again) > 1 else "needs"} running again (other programs were using {what}): '
             f'{esc(" · ".join(again))}.'
             + (f' The other{"s are" if others > 1 else " is"} not affected.' if others else "") + "</p>"
             if again else "")
    passed = sum(1 for o in outcomes if o.get("passed"))
    skipped = sum(1 for o in outcomes if o.get("skipped"))
    seconds = sum(o["seconds"] for o in outcomes if isinstance(o.get("seconds"), (int, float)))
    from app.report_set import duration_text
    tiles = (f'<div class="tiles"><div class="tile {"good" if passed + skipped == len(outcomes) else "bad"}">'
             f'<div class="label">Tests passed</div><div class="value">{passed} <span>of {len(outcomes)}'
             f'{f" ({skipped} skipped)" if skipped else ""}</span></div>'
             f'</div><div class="tile"><div class="label">Time of all tests</div><div class="value">'
             f"{esc(duration_text(seconds))}</div></div></div>")
    return (
        "<!doctype html>"
        '<html lang="en">'
        "<head>"
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>Benchmark report: Summary - {_session_name(export_mapping.get('session'))}</title>"
        + _style_block()
        + "<style>.good-text{color:#1a7f37;font-weight:600}.bad-text{color:#cf222e;font-weight:600}.warn-text{color:#9a6700;font-weight:600}</style>"
        + "</head><body><main>"
        + '<section class="header"><h1 dir="auto" class="tested">Summary of the run: '
          f"{len(outcomes)} tests</h1><p class=\"session\" dir=\"auto\">"
          f"{_session_name(export_mapping.get('session'))} · started "
          f"{_text((_mapping(export_mapping.get('session')) or {}).get('created_at'), '-')}</p>" + again + _mtp_badges(export_mapping) + "</section>"
        + _environment_section(export_mapping)
        + _conditions_section(export_mapping)
        + "<section><h2>Tests in this run</h2>" + tiles
        + '<div class="table-wrap"><table><thead><tr><th>Test</th><th>Outcome</th><th>Result</th><th>Runs</th>'
          "<th>Time taken</th></tr></thead><tbody>" + "".join(rows) + "</tbody></table></div>"
        + '<p class="muted">Each test has its own report in this folder (the link on its name), with every run, the '
          "readings and the charts. The time taken includes warm-ups.</p></section>"
        + '<section><p class="footer">Generated by DetailsBench.</p></section>'
        + "</main></body></html>")


def render_session_report(export: Mapping) -> str:
    """Render a complete offline HTML5 report for one benchmark session."""
    export_mapping = _mapping(export) or {}
    title_name = _session_name(export_mapping.get("session"))
    tested = _tested_title(export_mapping)
    if tested:
        title_name = f"{tested} - {title_name}"

    document = (
        "<!doctype html>"
        '<html lang="en">'
        "<head>"
        '<meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>Benchmark report: {title_name}</title>"
        + _style_block()
        + "</head>"
        "<body>"
        "<main>"
        + _header_section(export_mapping)
        + _environment_section(export_mapping)       # first: what the tests ran on (owner, 2026-10-19)
        + _conditions_section(export_mapping)
        + _game_section(export_mapping)
        + _stress_section(export_mapping)
        + _blender_section(export_mapping)
        + _vray_section(export_mapping)
        + _cinebench_section(export_mapping)
        + _geekbench_section(export_mapping)
        + _passmark_section(export_mapping)
        + _ycruncher_section(export_mapping)
        + _gpu_bench_section(export_mapping)
        + _handbrake_section(export_mapping)
        + _sevenzip_section(export_mapping)
        + _web_section(export_mapping)
        + _storage_section(export_mapping)
        + _free_llama_section(export_mapping)
        + _model_sections(export_mapping)
        + _mlperf_section(export_mapping)
        + _pugetbench_section(export_mapping)
        + _earlier_section(export_mapping)
        + _summary_section(export_mapping)
        + _charts_section(export_mapping)
        + _metrics_section(export_mapping)
        + _runs_section(export_mapping)
        + _reproducibility_section(export_mapping)
        + (
            "<section>"
            '<p class="footer">Generated by DetailsBench. '
            "Statistics exclude warmup, failed and test runs unless the session itself is a test session.</p>"
            "</section>"
        )
        + "</main>"
        "</body>"
        "</html>"
    )

    # nothing in the report loads anything: every "src=" is broken, then only the app's own proof screenshots
    # (written by _proof_html, base64 only; any text from a run is escaped, so it has no raw quote) get theirs back
    document = document.replace("src=", "src&#61;")
    return PROOF_ATTR.sub(lambda m: f'{m.group(1)}src="data:image/png;base64,{m.group(2)}"', document)
