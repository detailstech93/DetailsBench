"""One test's report in the new layout (owner's plan 4.4, mock-up agreed 2026-12-03).

Order: result card (trust, normal for this PC, runs differ) -> why this result -> the runs -> charts over time (every
run on top of each other) -> PC and conditions (open) -> summary of the run (a run of several tests) -> folded: on
this PC before, all readings, details for experts. Short lines only (owner: "easy, clear, short, always").
No scripts and nothing loaded (as app/report.py): the charts read values on hover and grow on click with CSS only;
IBM Plex (SIL OFL 1.1, app/assets/fonts) is embedded so the report looks the same on any PC or phone.
Games and stress tests keep app/report.py's report for now (their own step next).
"""

import base64
import math
import re
import statistics
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import List, Optional

from app import blender_public
from app.report import BLENDER_TESTS, TEST_PARTS_SHOWN, _emulated, _mtp_badges, esc
from app.stats import AVERAGE_WITHIN, MIN_RUNS, REAL, average_margin, difference_text

OWN_LAYOUT_NOT = ()                         # games joined 2026-12-07, stress tests too (app/stress_report.py)
FONTS = Path(__file__).parent / "assets" / "fonts"
IDLE_LOAD = 5.0             # % average load: a part this idle in every run is not charted (a CPU test's GPU)
SAME = 0.05                 # % from the average: "= average"
MOST_CHARTS = 8
WATTS = "watts"             # _Test.lower of the idle power test: less is better, but it is not speed
MOST_HOVER_SLOTS = 150      # the hover bands of one chart (a long test's readings are thinned to this many)
DASHES = ("", "5 3", "1.5 3", "8 3 2 3")
NO_GPU_KINDS = ("cpu", "storage", "web", "synthetic")      # tests that never use the graphics card

# a reading: (series name or names (first found), title, unit shown, decimals, part)
READINGS = {
    "cpu_power": (("tel_cpu_package_power",), "CPU power", "W", 0, "cpu"),
    "cpu_temp": (("tel_cpu_temperature_hottest",), "Hottest CPU core", "°C", 0, "cpu"),
    "cpu_clock": (("tel_cpu_core_clock_avg", "tel_cpu_clock_avg"), "CPU clock", "GHz", 2, "cpu"),
    "cpu_load": (("tel_cpu_load",), "CPU load", "%", 0, "cpu"),
    "gpu_load": (("tel_gpu0_load",), "GPU load", "%", 0, "gpu"),
    "gpu_power": (("tel_gpu0_power",), "GPU power", "W", 0, "gpu"),
    "gpu_temp": (("tel_gpu0_temperature",), "GPU temperature", "°C", 0, "gpu"),
    "gpu_clock": (("tel_gpu0_sm_clock",), "GPU clock", "GHz", 2, "gpu"),
    "gpu_mem": (("tel_gpu0_vram_used", "tel_gpumem0_dedicated"), "GPU memory used (VRAM)", "GiB", 1, "gpu"),
    "model_mem": (("tel_gpu_model_dedicated",), "Model's GPU memory", "GiB", 1, "gpu"),
    "shared_mem": (("tel_gpu_model_shared", "tel_gpumem0_shared"), "Shared GPU memory (in the RAM)", "GiB", 1, "gpu"),
    "npu_load": (("tel_npu_load",), "NPU load", "%", 0, "npu"),
    "ram": (("tel_ram_used_gib",), "RAM used", "GiB", 1, "pc"),
    "fps": (("fps",), "Frames per second", "FPS", 0, "game"),
    "drive_busy": (("tel_drive_activity",), "Drive busy", "%", 0, "drive"),
    "drive_temp": (("tel_drive_temperature",), "Drive temperature", "°C", 0, "drive"),
    "plug": (("tel_plug_power",), "Whole PC power (plug)", "W", 0, "pc"),
    "idle_plug": (("tel_plug_power",), "Whole PC power (plug)", "W", 1, "pc"),          # a few watts: one decimal
    "idle_battery": (("tel_battery_power",), "Whole PC power (battery)", "W", 1, "pc"),
}
# the charts of each kind of test, most telling first (owner 2026-12-03: what matters for this test): the tested
# part's power, heat, clock and load; a graphics or AI test adds its memory and the CPU's load (a CPU that holds
# the GPU back shows there); a drive test its drive. The whole PC's power (a smart plug) is added where measured.
CHARTS_OF = {
    "cpu": ("cpu_power", "cpu_temp", "cpu_clock", "cpu_load"),
    "web": ("cpu_power", "cpu_temp", "cpu_clock", "cpu_load"),
    "synthetic": ("cpu_power", "cpu_temp", "cpu_clock", "cpu_load"),
    "gpu": ("gpu_load", "gpu_power", "gpu_temp", "gpu_clock", "gpu_mem", "cpu_load"),
    "ai": ("gpu_load", "gpu_power", "model_mem", "gpu_mem", "shared_mem", "gpu_temp", "ram", "cpu_load", "cpu_power"),
    "storage": ("drive_busy", "drive_temp", "cpu_load", "cpu_power"),
    "game": ("fps", "gpu_load", "gpu_power", "gpu_temp", "gpu_clock", "gpu_mem", "cpu_load"),
    "idle": ("idle_plug", "idle_battery", "cpu_load", "cpu_power"),
}
# a kind's charts when its main part was idle (an AI model run on the CPU): the CPU's instead
CPU_INSTEAD = ("cpu_load", "cpu_power", "cpu_temp", "cpu_clock", "ram")
# All readings, by part: (group, [(label, telemetry key, unit, share)]) - a share (0-1) is shown in %
ALL_READINGS = (
    ("CPU", [("Power", "tel_cpu_package_power", "W", False), ("Clock", "tel_cpu_core_clock_avg", "MHz", False),
             ("Hottest core", "tel_cpu_temperature_hottest", "°C", False), ("Load", "tel_cpu_load", "%", False),
             ("Time at its heat limit", "tel_cpu_at_heat_limit", "%", True)]),
    ("NPU", [("Load", "tel_npu_load", "%", False)]),             # shown for an NPU test only
    ("Graphics card", [("Load", "tel_gpu0_load", "%", False), ("Power", "tel_gpu0_power", "W", False),
                       ("Temperature", "tel_gpu0_temperature", "°C", False), ("Clock", "tel_gpu0_sm_clock", "MHz", False),
                       ("Memory used", "tel_gpu0_vram_used", "GiB", False),
                       ("Time at its power limit", "tel_gpu0_limit_power", "%", True),
                       ("Time at its heat limit", "tel_gpu0_limit_heat", "%", True)]),
    ("Memory", [("RAM used", "tel_ram_used_gib", "GiB", False)]),
    ("Drive", [("Busy", "tel_drive_activity", "%", False), ("Temperature", "tel_drive_temperature", "°C", False),
               ("Time at its heat limit", "tel_drive_at_heat_limit", "%", True)]),
    ("Whole PC", [("Power (plug)", "tel_plug_power", "W", False), ("Power (battery)", "tel_battery_power", "W", False),
                  ("Power (board's own meter)", "tel_board_power", "W", False)]),
)
PART_NAME = {"cpu": "CPU", "gpu": "GPU", "drive": "Drive"}
# per part: (power, hottest, heat-limit share, power-limit share, load) keys of a run's own readings
PART_KEYS = {
    "cpu": ("tel_cpu_package_power_avg", "tel_cpu_temperature_hottest_max", "tel_cpu_at_heat_limit_avg",
            "tel_cpu_at_power_limit_avg", "tel_cpu_load_avg"),
    "gpu": ("tel_gpu0_power_avg", "tel_gpu0_temperature_max", "tel_gpu0_limit_heat_avg",
            "tel_gpu0_limit_power_avg", "tel_gpu0_load_avg"),
    "drive": (None, "tel_drive_temperature_max", "tel_drive_at_heat_limit_avg", None, "tel_drive_activity_avg"),
}
SLOWER = 0.5               # % slower than the best run: a run with a cause (heat, less power) is told apart
NO_CAUSE = 3.0               # % slower with nothing seen to explain it: said (the games' own limit between runs)
POWER_DROP = 0.93           # a run under 93 % of the strongest run's power "dropped"
LIMIT_SHARE = 0.5           # at its power limit half the time or more: held by it (app/report.py CAP_SHARE)


def own_layout(export: Mapping) -> bool:
    """A report of one test that is not a game or a stress test: the new layout."""
    from app.report_set import tested_names
    names = tested_names(export)
    if len(names) != 1:
        return False
    kinds = {r.get("benchmark_type") for r in export.get("runs") or [] if r.get("benchmark_name") == names[0]}
    return not kinds & set(OWN_LAYOUT_NOT)


# ---------------------------------------------------------------- numbers and words

def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def number(v, unit: str = "") -> str:
    """19.33 s, 424.3 FPS, 19,963 points: 4 significant digits at most, thousands with commas."""
    if not _num(v):
        return "-"
    a = abs(v)
    text = f"{v:,.0f}" if a >= 1000 else f"{v:.1f}" if a >= 100 else f"{v:.2f}" if a >= 1 else f"{v:.3g}"
    return text + (f" {unit}" if unit else "")


def lower_is_better(unit, test_id: str = "") -> bool:
    from app.library.compare import lower_is_better as lower
    return lower(unit, test_id)


def faster_percent(now: float, other: float, lower) -> float:
    """How much faster `now` is than `other`, by speed (a time: other/now - 1; a score: now/other - 1), in %.
    lower = WATTS: how much less power it is, 1 - now/other."""
    if not (_num(now) and _num(other)) or now <= 0 or other <= 0:
        return 0.0
    if lower == WATTS:
        return 100.0 - 100.0 * now / other
    return 100.0 * ((other / now) if lower else (now / other)) - 100.0


def _than(pct: float, words=("faster", "slower")) -> str:
    return "= average" if abs(pct) < SAME else f"{abs(pct):.1f}% {words[0 if pct > 0 else 1]}"


def _value(run: Mapping, key: Optional[str]):
    v = ((run.get("metrics") or {}).get(key) or {}).get("value") if key else None
    return v if _num(v) else None


def _local_time(stamp) -> str:
    """A run's stored time (UTC, SQLite) as this PC's clock time."""
    try:
        t = datetime.fromisoformat(str(stamp).replace("Z", ""))
        return t.replace(tzinfo=timezone.utc).astimezone().strftime("%H:%M:%S")
    except ValueError:
        return esc(stamp or "-")


def _started(run: Mapping) -> str:
    """When the run began: a run is stored as it ends, so its length is taken off."""
    try:
        end = datetime.fromisoformat(str(run.get("timestamp")).replace("Z", ""))
    except ValueError:
        return _local_time(run.get("timestamp"))
    took = run.get("duration_seconds")
    return _local_time(end - timedelta(seconds=took if _num(took) else 0))


def _day(stamp, with_time: bool = True) -> str:
    try:
        t = datetime.fromisoformat(str(stamp))
    except ValueError:
        return esc(stamp or "-")
    return f"{t.day} {t:%b %Y}" + (f", {t:%H:%M}" if with_time else "")


def _short_day(stamp) -> str:
    try:
        t = datetime.fromisoformat(str(stamp))
    except ValueError:
        return esc(stamp or "-")
    return f"{t.day} {t:%b} {t:%H:%M}"


def _runs_text(indexes: List[int]) -> str:
    return (f"Run {indexes[0]}" if len(indexes) == 1 else f"Runs {indexes[0]}-{indexes[-1]}"
            if indexes == list(range(indexes[0], indexes[-1] + 1)) else "Runs " + ", ".join(map(str, indexes)))


# ---------------------------------------------------------------- the parts of the report

class _Test:
    """What the sections share: the test's runs, its numbers and words."""

    def __init__(self, export: Mapping):
        from app.report_set import display_names, scores, tested_names
        self.export = export
        self.name = tested_names(export)[0]
        self.runs = [r for r in export.get("runs") or [] if r.get("benchmark_name") == self.name]
        self.runs.sort(key=lambda r: (not r.get("is_warmup"), r.get("run_index") or 0, r.get("id") or 0))
        self.measured = [r for r in self.runs if not r.get("is_warmup")]
        self.done = [r for r in self.measured if r.get("status") == "completed" and _num(r.get("score"))]
        self.warmups = [r for r in self.runs if r.get("is_warmup") and _num(r.get("score"))]
        self.kind = str((self.runs[0] if self.runs else {}).get("benchmark_type") or "")
        self.unit = str(next((r.get("unit") for r in self.done + self.runs if r.get("unit")), "") or "")
        self.lower = lower_is_better(self.unit, self.name)
        self.words, self.better = ("faster", "slower"), f"{'lower' if self.lower else 'higher'} is faster"
        if self.kind == "idle":
            self.lower, self.words, self.better = WATTS, ("less power", "more power"), "lower is better"
        stats = ((export.get("summaries") or {}).get(self.name) or {}).get("stats") or {}
        self.mean = stats.get("mean") if _num(stats.get("mean")) else None
        self.cv = stats.get("cv_percent") if _num(stats.get("cv_percent")) else None
        self.scores = scores(self.name, self.runs)          # every result of a test that gives several, else []
        from app.trust import by_average
        self.average = by_average(export)                   # judged by how sure the average is, else by the spread
        self.spread = max((s["cv"] or 0 for s in self.scores), default=0) if self.scores and self.cv is not None else self.cv
        if any(s["lower"] for s in self.scores):
            self.better = "more tok/s and a shorter time are faster"
        from app.pro import pugetbench                      # named in the session only since 2026-12-31
        full = display_names(export).get(self.name) or pugetbench.name_of(self.name) or self.name
        self.title, _, rest = full.partition(" (")
        self.detail = rest.rstrip(")") if rest else ""
        manifest = export.get("manifest") or {}
        self.version = next((str(b.get("version")) for b in manifest.get("benchmarks") or []
                             if isinstance(b, Mapping) and b.get("name") == self.name and b.get("version")), "")
        # "Geekbench 7", not "Geekbench 7 7"
        self.program = self.title if self.title.endswith(f" {self.version}") else f"{self.title} {self.version}".strip()
        conditions = manifest.get("conditions") or {}
        self.items = [i for i in conditions.get("items") or [] if isinstance(i, Mapping)]
        self.env = {k: (v.get("value") if isinstance(v, Mapping) else v)
                    for k, v in (manifest.get("environment") or {}).items()}
        from app.trust import verdict
        self.verdict = verdict(export, self.name)
        self.earlier = next((e for e in export.get("earlier") or [] if isinstance(e, Mapping)
                             and e.get("benchmark") == self.name), None)
        self.playable = _playable(self)

    def series(self, keys) -> list:
        """[(run index, [(t, value)])] of the first stored series of keys, for every measured run with readings."""
        out = []
        for r in self.done:
            stored = r.get("series") or {}
            key = next((k for k in keys if (stored.get(k) or {}).get("points")), None)
            if not key:
                continue
            unit = (stored[key].get("unit") or "")
            scale = 0.001 if unit == "MHz" else 1 / 1024 if unit in ("MiB", "MB") else 1
            pts = [(p[0], p[1] * scale) for p in stored[key]["points"]
                   if isinstance(p, (list, tuple)) and len(p) == 2 and _num(p[0]) and _num(p[1])]
            if len(pts) >= 3:
                out.append((r.get("run_index"), pts))
        return out

    def idle(self, part: str) -> bool:
        """The part was hardly used in every run (a CPU test's graphics card)."""
        key = {"gpu": "tel_gpu0_load_avg", "cpu": "tel_cpu_load_avg", "drive": "tel_drive_activity_avg"}.get(part)
        loads = [_value(r, key) for r in self.done]
        loads = [v for v in loads if v is not None]
        return bool(loads) and max(loads) < IDLE_LOAD


def typed_pill(t: _Test) -> str:
    """Grey, beside the verdict: where the numbers come from, not how good they are (owner 2026-12-25)."""
    from app.trust import TYPED, is_typed
    return f'<span class="pill typed">{TYPED}</span> ' if is_typed(t.done) else ""


def _header(t: _Test) -> str:
    from app.trust import power, power_html, short_reasons
    level = t.verdict["level"]
    pill = {"trusted": ("ok", "✓ Trusted"), "care": ("care", "Use with care"), "again": ("bad", "Run again"),
            "none": ("bad", "No result")}[level]
    if level == "trusted" and len(t.done) > 1:
        why = f"{len(t.done)} runs" + (" · all checks OK" if _shown_items(t) else "")
    else:
        why = "; ".join(short_reasons(t.verdict["reasons"]))
    facts = []
    if t.scores:
        score = _score_cells(t)
        facts = [f.replace("(earlier:", f"({esc(t.scores[0]['label'])}, earlier:") for f in _compare_facts(t)
                 if "Last session" not in f] + [f"<span>{t.better[0].upper() + t.better[1:]}</span>"]
    elif t.mean is not None:
        score = (f'<div class="score">{esc(number(t.mean))}<small> {esc(t.unit)}</small></div>'
                 f'<span class="dir">{t.better}</span>')
        facts = _compare_facts(t)
        if t.cv is not None and len(t.done) > 1:
            facts.append(f"<span>Runs differ <b>{t.cv:.1f}%</b></span>")
            margin = average_margin(t.cv, len(t.done)) if t.average else None
            if margin is not None:
                facts.append(f"<span>Average known to <b>±{margin:.1f}%</b></span>")
    else:
        score = '<div class="score none">No result</div>'
    session = t.export.get("session") or {}
    plan = next((str(i.get("value")) for i in t.items if i.get("name") == "Power plan"), "")
    if not plan and t.done:
        from app.by_hand import plan_of
        plan = plan_of(t.done[-1].get("note")) or ""
    where = [f"Session #{esc(session.get('id'))}", esc("" if str(session.get("name") or "").startswith(("Automated", t.title)) else session.get("name") or ""), _day(session.get("created_at")),
             esc(str(t.env.get("cpu") or "").replace("(R)", "").replace("(TM)", "")),
             esc(" ".join(str(t.env.get(k)) for k in ("os_name",) if t.env.get(k))), esc(plan),
             power_html(power(t.export, t.name)["text"])]
    badges = ""
    if session.get("is_test"):
        badges += '<p class="flag bad">TEST DATA - not real results</p>'
    if t.name in _emulated(t.export):
        badges += '<p class="flag">Ran emulated: not compared with native results.</p>'
    badges += _mtp_badges(t.export).replace('class="badge mtp"', 'class="flag"')
    return ('<div class="card">'
            f'<div class="row"><div><p class="title">{esc(t.title)}</p>'
            f'<p class="sub">{esc(" · ".join(x for x in (t.detail, ("v" + t.version) if t.version else "") if x))}'
            f'</p></div><span class="pills">{typed_pill(t)}<span class="pill {pill[0]}">{pill[1]}</span></span></div>'
            + (f'<p class="sub right">{esc(why)}</p>' if why else "") + score
            + (f'<div class="facts">{"".join(facts)}</div>' if facts else "")
            + f'<p class="sub" style="margin-top:10px">{" · ".join(w for w in where if w)}</p>{badges}</div>')


def _score_cells(t: _Test) -> str:
    """Every result of the test side by side (owner 2026-12-25), each with its own spread and last session; the parts of
    an official total in a second, smaller row."""
    from app.report_set import shown_order
    from app.stats import difference
    from app.trust import uneven
    earlier = _earlier_means(t)
    blocked = t.verdict["level"] == "again" or ((t.earlier or {}).get("compare") or {}).get("status") == "not_comparable"
    before = {} if blocked or not earlier else earlier[0].get("scores") or {}

    def cell(s: Mapping) -> str:
        said = []
        if s["cv"] is not None:
            n = len(s["values"])
            warn, margin = " class=warn" if uneven(s["cv"], n, t.average) else "", average_margin(s["cv"], n)
            said.append(f'Runs differ <b{"" if t.average else warn}>{s["cv"]:.1f}%</b>')
            if t.average and margin is not None:
                said.append(f'Average known to <b{warn}>±{margin:.1f}%</b>')
        old = before.get(s["label"])
        if old:
            last = statistics.mean(old)
            pct = faster_percent(last, s["mean"], s["lower"])
            real = "" if len(earlier) >= MIN_RUNS else \
                " · " + difference_text(difference(old, [v for _, v in s["values"]]))
            said.append(f"Last session {esc(number(last))}" + (f", {_than(pct)}" if abs(pct) >= SAME else "") + real)
        return (f'<div><div class="lab">{esc(s["label"])}</div><div class="score">{esc(number(s["mean"]))}'
                f'<small> {esc(s["unit"])}</small></div><p class="sub">{"<br>".join(said)}</p></div>')
    out = ""
    for part in (False, True):
        cells = [cell(s) for s in sorted(t.scores, key=lambda s: shown_order(s["label"])) if s["part"] == part]
        if cells:
            columns = " three" if len(cells) == 3 else " one" if len(cells) == 1 else ""
            out += f'<div class="scores{columns}{" parts" if part else ""}">{"".join(cells)}</div>'
    return out


def _earlier_means(t: _Test) -> list:
    return [e for e in (t.earlier or {}).get("earlier") or [] if isinstance(e, Mapping) and _num(e.get("mean"))]


def outside_percent(t: _Test, means: list) -> float:
    """How far this result is outside 3 or more earlier sessions, in % (+ faster, - slower); 0 when it is normal for
    this PC: inside their range, or the sessions' own spread can explain it (app/stats.against_sessions)."""
    if ((t.earlier or {}).get("usual") or {}).get("word") != REAL:
        return 0.0
    lo, hi = min(means), max(means)
    return 0.0 if lo <= t.mean <= hi else faster_percent(t.mean, hi if t.mean > hi else lo, t.lower)


def _compare_facts(t: _Test) -> list:
    """Normal for this PC (3 or more earlier sessions), then the last session (owner 2026-12-03: one session against
    the last one alone says little; sessions on one PC differ several %). With fewer, whether the gap to the last
    one is real by the runs of both."""
    if t.verdict["level"] == "again":
        return ["<span>Not compared until it is run again</span>"]
    earlier = _earlier_means(t)
    if not earlier:
        return []
    cmp = (t.earlier or {}).get("compare") or {}
    if cmp.get("status") == "not_comparable":
        why = "; ".join(str(i.get("message")) for i in cmp.get("issues") or [] if isinstance(i, Mapping))
        return [f"<span>Not compared with earlier sessions{': ' + esc(why) if why else ''}</span>"]
    means = [e["mean"] for e in earlier]
    facts = []
    several = len(means) >= MIN_RUNS
    if several:
        lo, hi = min(means), max(means)
        span = f"(earlier: {esc(number(lo))} - {esc(number(hi, t.unit))})"
        pct = outside_percent(t, means)
        if not pct:
            facts.append(f"<span><strong>Normal for this PC</strong> {span}</span>")
        else:
            facts.append(f"<span><strong>{t.words[0 if pct > 0 else 1].capitalize()} than ever on this PC</strong> {span}</span>")
    last = earlier[0]["mean"]
    pct = faster_percent(last, t.mean, t.lower)         # how that session did against this one
    facts.append(f"<span>Last session <b>{esc(number(last, t.unit))}</b>"
                 + (f", {_than(pct, t.words)}" if abs(pct) >= SAME else "")
                 + ("" if several else f" · {difference_text(cmp.get('difference'))}") + "</span>")
    return facts


def _busy(run: Mapping, part: str) -> dict:
    """The run's readings over the seconds the part was working (app/report._busy_readings: a Geekbench rests
    between its parts; those seconds would pull the power down), or {} without its stored readings."""
    from app.report import _busy_readings
    found = _busy_readings(run, [part]) if part in ("cpu", "gpu", "drive") else None
    return found[0] if found else {}


def _limit_words(part: str, capped: bool, heat_read: bool, power_read: bool) -> str:
    """What the readings say about a part's limits. A limit that was not read is named, never taken as "no limit"
    (GMKtec G2 Plus, 2026-12-24: "no limit" at 94 C, while its heat was what held it)."""
    if capped:
        return "at its power limit"
    if part == "drive":
        return "no heat limit" if heat_read else "its heat limit is not read here"
    if heat_read:
        return "no limit" if power_read else "no heat limit, its power limit is not read here"
    return "no power limit, its heat limit is not read here" if power_read else "its limits are not read here"


def _details(t: _Test) -> List[str]:
    """What stands behind the verdict's short words, one line per reason. Heat is said by the part's own line (_why)."""
    from app.automation.runner import CV_LIMIT_PERCENT
    from app.report_set import busy_runs, failure_reason
    from app.stats import AVERAGE_WITHIN
    from app.trust import power, short
    lines = []
    for reason in t.verdict["reasons"]:
        said = short(reason)
        if "average known only to" in reason:
            lines.append(f"{said}. The limit is ±{AVERAGE_WITHIN:g}%.")
        elif "runs differ" in reason:
            lines.append(f"{said}. The limit is {CV_LIMIT_PERCENT:g}%.")
        elif reason.startswith("other programs were"):
            lines += [f"{x[0].upper()}{x[1:]}." for x in busy_runs(t.export, t.name)]
        elif said == "FPS limit":
            lines += [f"The FPS stayed at {reason.split()[-2]} in every run: this looks like a frame limit, so the PC may be faster.",
                      "Places to look: the game's settings (FPS limit, VSync), the graphics driver, a frame limiter program."]
        elif said.endswith("Not enough VRAM"):
            rest = "That memory is slower" if reason.endswith("in the PC's RAM)") else "The rest used the PC's slower memory"
            lines.append(f"{reason[0].upper()}{reason[1:]}. {rest}.")
        elif reason.endswith("not at rest"):
            lines.append(f"{reason[0].upper()}{reason[1:]}.")
        elif reason.endswith("only") and "run" in reason:
            lines.append("3 runs are needed.")
        elif "run(s) failed" in reason:
            done = {r.get("run_index") for r in t.done}
            lines += [f"Run {r.get('run_index')} failed: {failure_reason(r.get('note') or r.get('status')).split('; ')[0]}."
                      for r in t.export.get("runs") or [] if r.get("benchmark_name") == t.name and not r.get("is_warmup")
                      and r.get("status") not in ("completed", "skipped", "cancelled") and r.get("run_index") not in done]
        elif reason.startswith("before the run: "):
            name = reason.partition(": ")[2]
            lines += [f"{name}: {i.get('value')}." for i in t.items if i.get("name") == name and not i.get("ok")]
        elif said == "Not enough graphics memory":
            lines.append("The game ran out of graphics memory and closed. Try a lower preset or resolution.")
            used = next((m[1] for r in t.export.get("runs") or [] if r.get("benchmark_name") == t.name
                         for m in [re.search(r"; Settings used: (.*?)(?:; |$)", str(r.get("note") or ""))] if m), "")
            lines += [f"Tried at: {used}."] if used else []
        elif reason.startswith("the warm-up failed: ") or said == "Skipped":
            lines.append(f"{reason[0].upper()}{reason[1:]}.")
        elif said == "Power changed":
            lines.append(power(t.export, t.name)["text"] + ".")
        elif said in DETAIL:
            lines.append(DETAIL[said])
    # ASUS TUF A15, 2026-12-30: DiskSpd gave no 4K read in run 1, and the average was of 4 runs without a word
    for s in t.scores:
        got = {id(r) for r, _ in s["values"]}
        gone = [r.get("run_index") for r in t.done if id(r) not in got]
        if gone:
            lines.append(f"{s['label']}: no result in {_runs_text(gone).lower()}. Its average is of {len(got)} of {len(t.done)} runs.")
    return lines


DETAIL = {"Power mode changed": "The power mode changed during the test.",
          "Typed, not watched": "The app did not watch this run.",
          "Not watched": "You started this run yourself: the app did not watch it.",
          "Typed once": "Type it twice to confirm it.",
          "Emulated": "This version is not made for this processor.",
          "MTP on": "MTP makes the speed vary."}


def _why(t: _Test) -> str:
    """Per tested part: what held it back, in one or two short lines (owner: short, one fact per line)."""
    from app.trust import frame_limit, heat_share, memory_full
    parts = [p for p in TEST_PARTS_SHOWN.get(t.kind, ["cpu"]) if p in PART_KEYS]
    lines = [f'<p class="why">• {esc(x)}</p>' for x in _details(t)]
    held = frame_limit(t.done) if t.kind == "game" else None
    best = max((r["score"] for r in t.done), default=None) if not t.lower else \
        min((r["score"] for r in t.done), default=None)
    for n, part in enumerate(parts):
        if n and (t.idle(part) or not any((_value(r, PART_KEYS[part][2]) or 0) * 100 >= 5 for r in t.done)):
            continue        # a second part (a graphics test's CPU) is said only when heat slowed it
        name = PART_NAME[part]
        power_key, temp_key, heat_key, cap_key, _ = PART_KEYS[part]
        rows = []
        for r in t.done:
            busy = _busy(r, part)

            def read(key, field="mean"):
                v = ((busy.get(key) or {}).get(field if key.endswith("_avg") else "max")) if key else None
                return v if _num(v) else _value(r, key)
            rows.append({"i": r.get("run_index"), "score": r.get("score"), "power": read(power_key),
                         "temp": read(temp_key), "cap": read(cap_key),
                         "heat": 0.0 if part == "gpu" and heat_share(r, part) == 0 else read(heat_key),
                         "full": part == "gpu" and t.kind == "game" and memory_full(r),
                         "hot_elsewhere": any((_value(r, PART_KEYS[p][2]) or 0) * 100 >= 5 for p in parts if p != part)})
        if not any(x["power"] is not None or x["temp"] is not None for x in rows):
            continue        # nothing read (a typed score): nothing to say
        top = max((x["power"] for x in rows if x["power"] is not None), default=None)
        odd = []
        for x in rows:
            said = []
            # from the verdict's own limit on: a mark of single seconds slowed nothing (ASUS TUF A15, 2026-12-30: 2 %
            # of the coolest run, and it "got hot")
            if 100 * (x["heat"] or 0) >= 5:
                said.append(f"slowed by heat ({100 * x['heat']:.0f}% of the time)")
            if top and x["power"] is not None and x["power"] < POWER_DROP * top:
                said.append(f"dropped to {x['power']:.0f} W")
            pct = faster_percent(x["score"], best, t.lower)
            # a run is told apart only when it was slowed by heat, or lost time with a cause (owner: short lines)
            if said and ((x["heat"] or 0) * 100 >= 5 or pct <= -SLOWER):
                if pct <= -SAME:
                    said.append(f"{-pct:.1f}% slower")
                odd.append((x["i"], said))
            elif (not said and not n and t.kind in ("cpu", "gpu", "game") and pct <= -NO_CAUSE and not held
                  and not x["full"] and not x["hot_elsewhere"]):
                odd.append((x["i"], [f"{-pct:.1f}% slower, the cause was not seen"]))
        steady = [x for x in rows if x["i"] not in {i for i, _ in odd}]
        watts = [x["power"] for x in steady if x["power"] is not None]
        temps = [x["temp"] for x in steady if x["temp"] is not None]
        capped = [x for x in steady if x["cap"] is not None and x["cap"] >= LIMIT_SHARE]
        if steady:
            who = name if not odd else f"{_runs_text([x['i'] for x in steady])}"
            what = []
            if watts:
                what.append(f"{statistics.mean(watts):.0f} W")
            if temps:
                what.append(f"hottest {max(temps):.0f} °C")
            limit = "not the limit here" if held and part == "gpu" else \
                "its memory was the limit" if all(x["full"] for x in steady) else _limit_words(
                part, len(capped) == len(steady), all(x["heat"] is not None for x in steady),
                all(x["cap"] is not None for x in steady))
            head = f"{who}{' (' + name + ')' if odd and len(parts) > 1 else ''}"
            lines.append(f'<p class="why">✓ {head}: {limit}{" (" + ", ".join(what) + ")" if what else ""}.</p>')
        for i, said in odd:
            lines.append(f'<p class="why">• Run {esc(i)}{" (" + name + ")" if len(parts) > 1 else ""}: '
                         f'{", ".join(said)}.</p>')
    if not lines:
        return ""
    if "_npu_" in t.name:
        load = _metric_avg(t, "tel_npu_load_avg")
        busy = f"{load:.0f}% busy on average" if load is not None else "its load was not read"
        lines.append(f'<p class="why">• NPU: {busy}, its power is part of the CPU\'s.</p>'
                     '<p class="why">• Single Precision may have run on the CPU.</p>')
    return '<h2>Why this result</h2><div class="card">' + "".join(lines) + "</div>"


def _spread_tile(cv: float, runs: int, average: bool) -> str:
    from app.automation.runner import CV_LIMIT_PERCENT
    margin = average_margin(cv, runs) if average else None
    if average:
        if margin is None:                          # under 3 runs: nothing to hold against the limit
            return f'<div class="tile"><div class="k">Runs differ</div><div class="v">{cv:.1f}%</div></div>'
        ok = margin <= AVERAGE_WITHIN
        return (f'<div class="tile spread{"" if ok else " over"}"><div class="k">Average known to</div><div class="v">'
                f'±{margin:.1f}%</div><div class="k">{"OK up to" if ok else "over"} ±{AVERAGE_WITHIN:g}%</div></div>')
    ok = cv <= CV_LIMIT_PERCENT
    return (f'<div class="tile spread{"" if ok else " over"}"><div class="k">Runs differ</div>'
            f'<div class="v">{cv:.1f}%</div><div class="k">{"OK up to" if ok else "over"} {CV_LIMIT_PERCENT:g}%</div></div>')


def _score_block(label: str, tiles: str, mean: float, unit: str) -> str:
    return (f'<p class="line">{esc(label)}, average <b class="mono">{esc(number(mean, unit))}</b></p>'
            f'<div class="tiles runs">{tiles}</div>')


def run_tiles(t: _Test) -> str:
    """Run 1..N, Runs differ, then the test's own numbers (Geekbench single-core, a drive's 4K...): the same tile
    everywhere, the number only, its unit said once (owner 2026-12-03: one size everywhere; "samples/min" in a tile
    broke onto two lines). A test with several scores in each run (Geekbench) shows every run of each (owner
    2026-12-25). A run retried after a failure is shown once, its last try. Then the average and warm-ups.
    Shared by one test's report and the run's report (app/run_report.py)."""
    import re
    from app.report import failure_reason
    from app.report_set import key_numbers, shown_order
    last = {}
    for r in t.measured:
        if r.get("status") != "skipped":
            last[r.get("run_index") if r.get("run_index") is not None else id(r)] = r
    tiles = []
    for r in last.values():
        # typed scores have their run's number too; the line under the result says they were typed
        label = f"Run {esc(r.get('run_index'))}" if r.get("run_index") or not r.get("is_manual") else "Typed score"
        if r in t.done:
            pct = faster_percent(r["score"], t.mean, t.lower) if t.mean else 0
            tiles.append(f'<div class="tile"><div class="k">{label}</div><div class="v">{esc(number(r["score"]))}</div>'
                         f'<div class="k">{_than(pct, t.words) if len(t.done) > 1 else "&nbsp;"}</div></div>')
        else:
            stop = r.get("status") == "cancelled"         # ended by Stop: not a failure of the test
            tiles.append(f'<div class="tile"><div class="k">{label}</div><div class="v {"warn" if stop else "badtext"}">'
                         f'{"stopped" if stop else "failed"}</div>'
                         f'<div class="k">{esc(failure_reason(r.get("note") or r.get("status")))}</div></div>')
    if t.cv is not None and len(t.done) > 1:
        tiles.append(_spread_tile(t.cv, len(t.done), t.average))
    for x in (key_numbers(t.export, t.name).split(" · ") if t.done and t.kind != "ai" and not t.scores else []):   # AI: its own section
        m = re.match(r"^(.*?)\s([\d,.]+)\s*(.*)$", x)
        if m:
            tiles.append(f'<div class="tile"><div class="k">{esc(m.group(1))}</div><div class="v">{esc(m.group(2))}</div>'
                         f'<div class="k">{esc(m.group(3)) or "&nbsp;"}</div></div>')
    if not tiles:
        return ""
    out = f'<div class="tiles runs">{"".join(tiles)}</div>'
    if t.scores and t.mean is not None:
        blocks = {t.scores[0]["label"]: _score_block(t.scores[0]["label"], "".join(tiles), t.mean, t.unit)}
        for s in t.scores[1:]:
            row = "".join(f'<div class="tile"><div class="k">Run {esc(r.get("run_index"))}</div><div class="v">{esc(number(v))}'
                          f'</div><div class="k">{_than(faster_percent(v, s["mean"], s["lower"])) if len(s["values"]) > 1 else "&nbsp;"}'
                          "</div></div>" for r, v in s["values"])
            if s["cv"] is not None:
                row += _spread_tile(s["cv"], len(s["values"]), t.average)
            blocks[s["label"]] = _score_block(s["label"], row, s["mean"], s["unit"])
        out = "".join(blocks[label] for label in sorted(blocks, key=shown_order))
    elif t.mean is not None:
        out += f'<p class="line">Average <b class="mono">{esc(number(t.mean, t.unit))}</b></p>'
    out += "".join(f'<p class="line sub">Warm-up <span class="mono">{esc(number(w["score"], t.unit))}</span>, '
                   f'not counted.</p>' for w in t.warmups)
    return out


def _runs(t: _Test) -> str:
    tiles = run_tiles(t)
    return f'<h2>The runs</h2><div class="card">{tiles}</div>' if tiles else ""


# ---------------------------------------------------------------- charts: every run on top of each other

W, H, L, R, T, B = 300, 130, 34, 16, 8, 20


def _chart(t: _Test, key: str) -> str:
    keys, title, unit, dec, _ = READINGS[key]
    runs = t.series(keys)
    if not runs:
        return ""
    tmax = max(p[-1][0] for _, p in runs) or 1
    values = [v for _, p in runs for _, v in p]
    lo, hi = min(values), max(values)
    if unit == "%":
        lo, hi = 0.0, max(100.0, hi)
    else:
        pad = (hi - lo) * 0.08 or max(abs(hi) * 0.05, 1)
        lo, hi = (lo - pad if lo - pad >= 0 or lo < 0 else 0.0), hi + pad   # memory, watts: never below 0 (2026-12-14)

    def x(s):
        return L + (W - L - R) * s / tmax

    def y(v):
        return T + (H - T - B) * (1 - (v - lo) / (hi - lo))

    fmt = f"{{:.{dec}f}}"
    means = [statistics.mean(v for _, v in p) for _, p in runs]
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{esc(title)}">']
    for v in (lo, (lo + hi) / 2, hi):
        out.append(f'<line x1="{L}" x2="{W - R}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="grid"/>'
                   f'<text x="{L - 5}" y="{y(v) + 3:.1f}" class="ax" text-anchor="end">{fmt.format(v)}</text>')
    for s in (0, tmax / 2, tmax):
        out.append(f'<text x="{x(s):.1f}" y="{H - 5}" class="ax" text-anchor="middle">{s:.0f} s</text>')
    for n, (_, p) in enumerate(runs):
        dash = DASHES[n % len(DASHES)]
        out.append(f'<polyline points="{" ".join(f"{x(s):.1f},{y(v):.1f}" for s, v in p)}" class="run"'
                   + (f' stroke-dasharray="{dash}"' if dash else "") + "/>")
    # hover: one band per reading time, with every run's value then (CSS only: no scripts in a report)
    times = [s for s, _ in max(runs, key=lambda r: len(r[1]))[1]]
    step = max(1, math.ceil(len(times) / MOST_HOVER_SLOTS))
    times = times[::step]
    width = (W - L - R) / max(len(times), 1)
    for s in times:
        cx = x(s)
        vals = []
        for i, p in runs:
            near = min(p, key=lambda q: abs(q[0] - s))
            vals.append(f"Run {esc(i)}  {fmt.format(near[1])} {esc(unit)}")
        box_w, box_h = 78, 12 + 10 * len(vals)
        bx = cx + 6 if cx < W / 2 else cx - 6 - box_w
        text = "".join(f'<tspan x="{bx + 6:.1f}" dy="10">{v}</tspan>' for v in [f"{s:.0f} s"] + vals)
        out.append(f'<g class="hv"><rect x="{cx - width / 2:.1f}" y="{T}" width="{width:.2f}" height="{H - T - B}" '
                   f'class="band"/><line x1="{cx:.1f}" x2="{cx:.1f}" y1="{T}" y2="{H - B}" class="cross"/>'
                   f'<g class="tp" style="transform-origin:{cx:.1f}px {T}px"><rect x="{bx:.1f}" y="{T}" '
                   f'width="{box_w}" height="{box_h}" rx="3" class="tipbox"/><text y="{T + 1}" class="tiptext">'
                   f"{text}</text></g></g>")
    out.append("</svg>")
    each = " / ".join(fmt.format(m) for m in means)
    return (f'<div class="tchart" tabindex="0" title="Click to enlarge"><div class="thead"><span class="k">{esc(title)}'
            f'</span><span class="big">{fmt.format(statistics.mean(means))} <small>{esc(unit)}</small></span></div>'
            f'<div class="csub">{"average of " + str(len(runs)) + " runs · each run " + each if len(runs) > 1 else "the run"}'
            f"</div>{''.join(out)}</div>")


def chosen_charts(t: _Test) -> List[str]:
    """The charts that matter for this kind of test, leaving out a part that was idle (its place goes to the CPU's)."""
    wanted = list(CHARTS_OF.get(t.kind, CHARTS_OF["cpu"]))
    if "_npu_" in t.name:
        wanted.insert(0, "npu_load")
    if t.kind not in NO_GPU_KINDS and t.idle("gpu"):
        wanted = [k for k in wanted if READINGS[k][4] != "gpu"] + list(CPU_INSTEAD)
    # an AI test shows both the model's own GPU memory and the whole card's (owner 2026-12-11: a VRAM chart)
    if t.kind != "ai" and "model_mem" in wanted and t.series(READINGS["model_mem"][0]):
        wanted.remove("gpu_mem")
    if t.kind != "idle":
        wanted.append("plug")
    def used(key):
        return any(v >= 0.05 for _, pts in t.series(READINGS[key][0]) for _, v in pts)
    if not used("gpu_mem") and used("shared_mem"):          # graphics that work in the RAM have no VRAM of their own:
        wanted = ["shared_mem" if k == "gpu_mem" else k for k in wanted]       # "0.0 GiB" misled (owner 2026-12-29)
    seen, out = set(), []
    for k in wanted:
        found = t.series(READINGS[k][0])
        if k == "shared_mem" and not used(k):
            continue                      # a model all in the card's own memory: no shared chart (owner 2026-12-14)
        if k not in seen and len(out) < MOST_CHARTS and found:
            seen.add(k)
            out.append(k)
    return out


def _charts(t: _Test) -> str:
    charts = [c for c in (_chart(t, k) for k in chosen_charts(t)) if c]
    if not charts:
        return ""
    n = len([r for r in t.done if r.get("series")])
    legend = "".join(f'<span><svg viewBox="0 0 22 6"><line x1="0" x2="22" y1="3" y2="3" class="run"'
                     + (f' stroke-dasharray="{DASHES[i % len(DASHES)]}"' if DASHES[i % len(DASHES)] else "")
                     + f'/></svg>Run {esc(r.get("run_index"))}</span>'
                     for i, r in enumerate(x for x in t.done if x.get("series")))
    gpu_note = ' GPU readings: under "All readings" (idle).' if t.kind in NO_GPU_KINDS or t.idle("gpu") else ""
    return (f'<h2>Over time ({"all " + str(n) + " runs" if n > 1 else "the run"})</h2>'
            + (f'<div class="legend">{legend}</div>' if n > 1 else "")
            + '<div class="charts">' + "".join(charts) + "</div>"
            + f'<p class="sub chartnote">{"Lines on top of each other = the runs behaved the same." if n > 1 else ""}'
              f"{gpu_note} Click a chart to enlarge it.</p>")


# ---------------------------------------------------------------- PC, summary, folded parts

def _efficiency(t: _Test) -> str:
    """Plan 3.2: the work per watt of the tested part (and the whole PC with a smart plug), the middle of the runs
    (app/efficiency.py says how and when there is no number)."""
    from app import efficiency as eff
    found = eff.efficiency(t.kind, t.unit, t.done, _value, gpu_idle=t.idle("gpu"))
    if not found:
        return ""
    rows = "".join(
        f'<tr><td>{"Energy" if e["lower"] else "Per watt"}, {esc(e["part"])}</td>'
        f'<td class="n"><b>{esc(eff.text(e))}</b></td>'
        f'<td class="sub">{e["watts"]:.0f} W average · {"less is better" if e["lower"] else "more is better"}</td></tr>'
        for e in found)
    return ('<details open><summary>Efficiency <span class="r">the middle of the runs; the power at rest is '
            'included</span></summary><div class="in"><table>' + rows + "</table></div></details>")


ROOM = "tel_room_temperature"


def room_text(tests: list) -> str:
    """The room during the measured runs of these tests: "24.1 °C (23.4 to 25.0)", the range from half a degree on."""
    runs = [r for t in tests for r in t.done if _value(r, ROOM + "_avg") is not None]
    if not runs:
        return "not measured"
    mean = sum(_value(r, ROOM + "_avg") for r in runs) / len(runs)
    low, high = min(_value(r, ROOM + "_min") for r in runs), max(_value(r, ROOM + "_max") for r in runs)
    return f"{mean:.1f} °C" + (f" ({low:.1f} to {high:.1f})" if high - low >= 0.5 else "")


def driver_text(t) -> str:
    """The driver of every graphics card in the PC, as the results library keeps it (owner, 2026-12-27). With several
    cards each is named: not every program says which one it used, and that is never guessed. "" for a test that does
    not use the graphics card."""
    # the load read is the first card's: a graphics test on the second one (Intel beside NVIDIA) leaves it idle
    if not hasattr(t, "done") or t.kind in NO_GPU_KINDS + ("idle",) or t.kind not in ("gpu", "game") and t.idle("gpu"):
        return ""
    return drivers_of(t.export.get("manifest") or {}) or "not recorded"


def drivers_of(manifest: Mapping) -> str:
    """The graphics drivers a session's manifest recorded; "" when none."""
    from app.history import REMOTE_ADAPTER
    hw = (manifest.get("environment") or {}).get("hardware") or {}
    kernel, mesa = (hw.get("os") or {}).get("kernel"), (manifest.get("conditions") or {}).get("mesa")
    cards = [g for g in hw.get("gpus") or [] if isinstance(g, Mapping) and g.get("name") and g["name"] != REMOTE_ADAPTER]
    found = []
    for g in cards:
        driver = g.get("driver") or (g.get("driver_name") and g["driver_name"] + (f" (kernel {kernel})" if kernel else ""))
        found.append(" ".join(x for x in (g["name"] if len(cards) > 1 else "", str(driver or "not recorded")) if x))
    return " · ".join(found + ([f"Mesa {mesa}"] if mesa else []))


def _pc(t: _Test, tests: Optional[list] = None) -> str:
    """tests: every test of the run, for the room (a summary); the battery test (no done) does not read it."""
    items = _shown_items(t)
    rows = "".join(f'<tr><td>{esc(i.get("name"))}</td><td>{esc(i.get("value"))}</td>'
                   f'<td class="{"" if i.get("ok") else "warn"}">{"OK" if i.get("ok") else "Check"}</td></tr>'
                   + ("" if i.get("ok") or not i.get("advice") else
                      f'<tr><td></td><td colspan="2" class="sub">{esc(i.get("advice"))}</td></tr>')
                   for i in items)
    if items and hasattr(t, "done"):
        rows += f'<tr><td>Room temperature</td><td colspan="2">{esc(room_text(tests or [t]))}</td></tr>'
    gpus = t.env.get("gpu")
    hardware = " · ".join(x for x in (
        esc(str(t.env.get("cpu") or "").replace("(R)", "").replace("(TM)", "")), f"{t.env['ram_gb']:.0f} GB RAM" if _num(t.env.get("ram_gb")) else "",
        esc(" + ".join(gpus) if isinstance(gpus, list) else gpus or ""),
        esc(" ".join(str(t.env.get(k)) for k in ("os_name", "os_version") if t.env.get(k))
            + (f" ({t.env['os_build']})" if t.env.get("os_build") else ""))) if x)
    if hardware:
        rows += f'<tr><td>Hardware</td><td colspan="2">{hardware}</td></tr>'
        driver = driver_text(t)
        rows += f'<tr><td>Graphics driver</td><td colspan="2">{esc(driver)}</td></tr>' if driver else ""
    if not rows:
        return ""
    bad = sum(1 for i in items if not i.get("ok"))
    state = f"{bad} to check" if bad else f"all {len(items)} checks OK" if items else ""
    return (f'<details open><summary>PC and conditions <span class="r">{state}</span></summary>'
            f'<div class="in"><table>{rows}</table></div></details>')


def _shown_items(t: "_Test") -> list:
    """The rest-check rows the report shows: a CPU or drive test leaves out the graphics driver settings."""
    from app.environment.conditions import idle_items
    items = t.items
    if t.kind == "idle":
        hw = ((t.export.get("manifest") or {}).get("environment") or {}).get("hardware") or {}
        items = idle_items(items, (hw.get("cpu") or {}).get("threads"))
    return [i for i in items
            if not (t.kind in NO_GPU_KINDS and str(i.get("name")).startswith("Driver settings"))]


def _before(t: _Test) -> str:
    earlier = _earlier_means(t)
    if t.mean is None:
        return ""
    out = len((t.earlier or {}).get("left_out") or [])
    left = f"{out} earlier session{'s' if out > 1 else ''} left out: marked Run again." if out else ""
    if not earlier and left:
        return ('<details><summary>On this PC before <span class="r">no good earlier result</span></summary>'
                f'<div class="in"><p class="sub">{left}</p></div></details>')
    if not earlier:         # shown also then, so it is never missing (owner 2026-12-11)
        return ('<details><summary>On this PC before <span class="r">first time here</span></summary><div class="in">'
                '<p class="sub">No earlier result of this test on this PC (the same processor, graphics card, '
                'memory and system).</p></div></details>')
    read = [v for v in (_value(r, ROOM + "_avg") for r in t.done) if v is not None]
    now_room = sum(read) / len(read) if read else None
    rooms = any(_num(v) for v in (now_room, *(e.get("room") for e in earlier)))        # a column only where measured

    def room(v) -> str:
        return (f'<td class="n">{f"{v:.1f} °C" if _num(v) else "-"}</td>') if rooms else ""

    from app.report_set import shown_order
    order = sorted(range(len(t.scores)), key=lambda i: shown_order(t.scores[i]["label"]))

    def results(mean, old=None) -> str:
        """The result's cell, or one cell for each result of a test that gives several."""
        if not t.scores:
            return f'<td class="n">{esc(number(mean, t.unit))}</td>'
        means = [s["mean"] for s in t.scores] if old is None else \
            [mean] + [statistics.mean(old[s["label"]]) if old.get(s["label"]) else None for s in t.scores[1:]]
        return "".join(f'<td class="n">{esc(number(means[i]))}</td>' for i in order)
    rows = [f'<tr class="now"><td>{_short_day((t.export.get("session") or {}).get("created_at"))} (this one)</td>'
            f'{results(t.mean)}{room(now_room)}<td class="n">-</td></tr>']
    blocked = ((t.earlier or {}).get("compare") or {}).get("status") == "not_comparable"
    for e in earlier:
        than = "not compared" if blocked else _than(faster_percent(e["mean"], t.mean, t.lower), t.words).replace("= average", "the same")
        rows.append(f'<tr><td>{_short_day(e.get("created_at"))}</td>{results(e["mean"], e.get("scores") or {})}{room(e.get("room"))}'
                    f'<td class="n">{than}</td></tr>')
    means = [e["mean"] for e in earlier] + [t.mean]
    spread = 100.0 * max(means) / min(means) - 100.0 if min(means) > 0 else 0.0
    wide = 3 + max(len(t.scores) - 1, 0) + bool(rooms)
    of = f"{esc(t.scores[0]['label'])} here differs" if t.scores else "Sessions here differ"
    note = (f'<tr><td colspan="{wide}" class="sub">{of} up to {spread:.0f}%: compare with the range, '
            "not only the last one.</td></tr>") if len(earlier) > 1 and not blocked else ""
    note += f'<tr><td colspan="{wide}" class="sub">{left}</td></tr>' if left else ""
    # what else changed can be the reason of a difference (owner 2026-12-27); a graphics driver is none for a CPU
    # or drive test
    changes = [str(c) for c in (t.earlier or {}).get("changes") or []
               if not (t.kind in ("cpu", "storage") and re.match(r"Mesa |.* driver .+ -> ", str(c)))]
    if changes and not blocked:
        note += (f'<tr><td colspan="{wide}" class="sub">Changed since the last session:<br>'
                 + "<br>".join(esc(c) for c in changes) + "</td></tr>")
    facts = _compare_facts(t)
    state = facts[0].replace("<span>", "").replace("</span>", "").replace("<strong>", "").replace("</strong>", "")         if facts else ""
    state = state.split(" (")[0]
    return (f'<details><summary>On this PC before <span class="r">{state}</span></summary><div class="in"><div class="wide"><table>'
            '<tr><th>When</th>'
            + ("".join(f'<th class="n">{esc(s["label"])}<br>{esc(s["unit"])}</th>' for s in (t.scores[i] for i in order))
               or '<th class="n">Result</th>') + ('<th class="n">Room</th>' if rooms else "")
            + f'<th class="n">{esc(t.scores[0]["label"]) + " was" if t.scores else "That session was"}</th></tr>'
            + "".join(rows) + note + "</table></div></div></details>")


def _ai(t: _Test) -> str:
    """An AI test's own numbers and settings (owner 2026-12-11: the report lacked prompt processing, time to first
    token, generated tokens, context depth, requests at once and MTP), from the runs' notes and llama-benchy's rows."""
    if t.kind != "ai":
        return ""
    from app.report import _ai_rows, _ai_settings, model_memory_text
    metrics = (t.export.get("metric_summaries") or {}).get(t.name) or {}
    rows = _ai_rows(metrics)
    main = rows[min(k for k in rows if k[2])] if any(k[2] for k in rows) else {}
    tiles = [(label, main.get(key) * scale if _num(main.get(key)) else None, unit, dec) for label, key, unit, scale, dec in (
        ("Prompt processing", "pp_tok_s", "tok/s", 1, 0), ("Token generation", "tg_tok_s", "tok/s", 1, 1),
        ("Time to first token", "e2e_ttft_ms", "s", 0.001, 2), ("Peak generation", "peak_tok_s", "tok/s", 1, 1),
        ("Time to first response", "ttfr_ms", "s", 0.001, 2))]
    tiles = "".join(f'<div class="tile"><div class="k">{esc(label)} · {esc(unit)}</div><div class="v">{v:,.{dec}f}</div>'
                    "</div>" for label, v, unit, dec in tiles if v is not None)
    notes = dict(_notes(t))
    settings = _ai_settings(notes, metrics) if notes else {}
    latency = (metrics.get("api_latency_ms") or {}).get("mean")
    if _num(latency):
        settings["Server delay (no work)"] = f"{latency:,.1f} ms, measured before the run"
    memory = model_memory_text(metrics)
    if memory:
        settings["The model's program"] = memory
    from app.ai import model_fit
    placed = model_fit.split_text(metrics)
    if placed:
        settings["All on the graphics card?"] = placed
    if not tiles and not settings:
        return ""
    table = "".join(f"<tr><td>{esc(k)}</td><td>{esc(v)}</td></tr>" for k, v in settings.items())
    return ('<details open><summary>The AI test <span class="r">average of the measured runs</span></summary>'
            '<div class="in">' + (f'<div class="tiles">{tiles}</div>' if tiles else "")
            + (f"<table>{table}</table>" if table else "")
            + '<p class="sub">Time to first token: from sending the prompt to the first word, prompt processing '
            "included. Higher tok/s is faster, a shorter time is faster.</p></div></details>")


def _measurements(t: _Test) -> str:
    """llama-benchy's every measurement (each depth and concurrency), folded: its main ones are in the runs' tiles."""
    from app.report import _ai_table
    table = _ai_table((t.export.get("metric_summaries") or {}).get(t.name) or {}) if t.kind == "ai" else ""
    if not table:
        return ""
    return ('<details><summary>All measurements <span class="r">each run, each context depth and requests at once'
            '</span></summary><div class="in">' + _ai_each_run(t) + '<p class="grp">Average of the runs</p>'
            + table.replace("<h4>All llama-benchy measurements</h4>", "").replace('class="muted"', 'class="sub"')
            + "</div></details>")


def _ai_each_run(t: _Test) -> str:
    """Every measured run's own llama-benchy numbers (owner 2026-12-11: the table showed one row, the average)."""
    from app.report import AI_COLUMNS, AI_METRIC, _ai_value
    by: dict = {}
    for r in t.done:
        for key, m in (r.get("metrics") or {}).items():
            found = AI_METRIC.match(str(key))
            v = m.get("value") if isinstance(m, Mapping) else m
            if found and not found.group(1) and _num(v):
                _, name, depth, conc = found.groups()
                by.setdefault((int(conc), int(depth)), {}).setdefault(r.get("run_index"), {})[name] = float(v)
    if not by:
        return ""
    out = []
    for (conc, depth), runs in sorted(by.items()):
        cols = [c for c in AI_COLUMNS if any(c[0] in v for v in runs.values())]
        head = "".join(f'<th class="n">{esc(label)}</th>' for _, label in cols)
        rows = "".join(f"<tr><td>Run {esc(i)}</td>" + "".join(f'<td class="n">{_ai_value(n, v.get(n))}</td>' for n, _ in cols)
                       + "</tr>" for i, v in sorted(runs.items(), key=lambda x: x[0] or 0))
        title = f"{conc} request{'s' if conc > 1 else ''} at once, context depth {depth:,} tokens"
        out.append(f'<p class="grp">Each run · {esc(title)}</p><table><tr><th>Run</th>{head}</tr>{rows}</table>')
    return "".join(out)


def _all_readings(t: _Test) -> str:
    metrics = (t.export.get("metric_summaries") or {}).get(t.name) or {}

    def get(key, field):
        v = (metrics.get(key) or {}).get(field)
        return v if _num(v) else None

    body = []
    for group, rows in ALL_READINGS:
        if group == "NPU" and "_npu_" not in t.name:
            continue
        lines = []
        for label, key, unit, share in rows:
            if share:       # the share of each run's time: the least, average and most of the runs
                low, avg, top = (get(f"{key}_avg", f) for f in ("min", "mean", "max"))
            else:           # every reading: the lowest, the runs' average, the highest
                low, avg, top = get(f"{key}_min", "min"), get(f"{key}_avg", "mean"), get(f"{key}_max", "max")
            if avg is None and top is None:
                continue
            scale = 100 if share else 0.001 if unit == "MHz" else 1
            shown = "GHz" if unit == "MHz" else unit
            dec = 1 if share or unit == "GiB" else 2 if unit == "MHz" else 0
            cells = "".join(f'<td class="n">{"" if v is None else f"{v * scale:,.{dec}f} {esc(shown)}"}</td>'
                            for v in (low, avg, top))
            lines.append(f"<tr><td>{esc(label)}</td>{cells}</tr>")
        if lines:
            idle = " (idle in this test)" if group == "Graphics card" and t.idle("gpu") else ""
            body.append(f'<tr><td colspan="4" class="grp">{esc(group + idle)}</td></tr>' + "".join(lines))
    if not body:
        return ""
    n = len(t.done)
    return (f'<details><summary>All readings <span class="r">by part, over the {n} measured run{"s" if n > 1 else ""}'
            '</span></summary><div class="in"><table><tr><th>Reading</th><th class="n">Lowest</th>'
            '<th class="n">Average</th><th class="n">Highest</th></tr>' + "".join(body) + "</table></div></details>")


def _not_run(r: Mapping) -> str:
    """Skipped by the user, or not run and why (GEEKOM, 2027-01-02: Blender GPU said only "skipped")."""
    from app.report_set import skipped_note
    why = str(r.get("note") or "").removeprefix("not run: ")
    return f"not run: {why}" if why and not skipped_note([r]) else "skipped"


def _experts(t: _Test) -> str:
    from app.report import failure_reason
    rows = []
    for r in t.runs:
        label = "Warm-up" if r.get("is_warmup") else f"Run {esc(r.get('run_index'))}"
        if r.get("is_warmup"):
            label += ' <span class="sub">(not counted)</span>'
        ok = r.get("status") == "completed" and _num(r.get("score"))
        result = esc(number(r.get("score"), t.unit)) if ok else esc(
            _not_run(r) if r.get("status") == "skipped" else "failed: " + failure_reason(r.get("note") or r.get("status")))
        took = r.get("duration_seconds")
        rows.append(f'<tr><td>{label}</td><td class="n">{result}</td><td class="n">{_started(r)}</td>'
                    f'<td class="n">{esc(number(took, "s")) if _num(took) else "-"}</td></tr>')
    manifest = t.export.get("manifest") or {}
    app = t.export.get("app") or {}
    commit = str(app.get("git_commit") or "")[:7]
    from app.trust import is_typed
    how = [("Test", t.title + (f" ({t.detail})" if t.detail else "")),
           ("Program", t.program
            + (" (typed in by you)" if is_typed(t.done) else "")),
           # what ran, not what was planned: Geekbench leaves the warm-up out, "Run again" adds runs
           ("Runs", f"{len({r.get('run_index') for r in t.measured})} + {len([r for r in t.runs if r.get('is_warmup')])} "
                    f"warm-up · {'emulated' if t.name in _emulated(t.export) else 'native'}"),
           *_notes(t),
           ("App", f"DetailsBench {app.get('version') or '-'}" + (f" · {commit}" if commit else "")),
           ("Report made", _day(t.export.get("exported_at")))]
    raw = []
    for key, m in sorted(((t.export.get("metric_summaries") or {}).get(t.name) or {}).items()):
        if isinstance(m, Mapping):
            raw.append(f'<tr><td class="mono">{esc(key)}</td>' + "".join(
                f'<td class="n">{esc(number(m.get(k)))}</td>' for k in ("mean", "min", "max"))
                + f'<td>{esc(m.get("unit") or "")}</td></tr>')
    return ('<details><summary>Details for experts <span class="r">each run, how it ran, raw readings</span></summary>'
            '<div class="in"><p class="grp">Each run</p><table><tr><th>Run</th><th class="n">Result</th>'
            '<th class="n">Started</th><th class="n">Took</th></tr>' + "".join(rows) + "</table>"
            '<p class="grp">How it ran</p><table>' + "".join(f"<tr><td>{esc(k)}</td><td>{esc(v)}</td></tr>" for k, v in how)
            + "</table>"
            + (f'<details class="inner"><summary>Raw readings <span class="r">{len(raw)} rows, the names the app stores'
               '</span></summary><div class="in"><table><tr><th>Reading</th><th class="n">Average</th>'
               '<th class="n">Lowest</th><th class="n">Highest</th><th>Unit</th></tr>' + "".join(raw)
               + "</table></div></details>" if raw else "")
            + "</div></details>")


def _notes(t: _Test) -> list:
    """What the program said about its last run ("Test: Pi, 1 billion digits; Tuning profile: ..."), as rows."""
    last = (t.done or t.measured or [{}])[-1]
    from app.stress.workload import said
    from app.pro.threedmark import FROM_FILE
    from app.trust import corrections
    out = []
    files = [p.partition(": ")[2] for r in t.done for p in str(r.get("note") or "").split("; ") if p.startswith(FROM_FILE)]
    for part in said(last.get("note")).split("; "):
        key, sep, value = part.partition(": ")
        if sep and key and value and len(key) <= 40 and not corrections(part):      # those: How it was measured
            out.append((key, ", ".join(files) if key == FROM_FILE else value))      # each run has a file of its own
    return out[:12]


def _footer(t: _Test) -> str:
    bits = ["DetailsBench", t.program]
    if t.done:
        bits.append(f"average of {len(t.done)} run{'s' if len(t.done) > 1 else ''}"
                    + (f" after {len(t.warmups)} warm-up" if t.warmups else ""))
    if t.unit:
        bits.append(t.better)
    return f'<p class="foot">{esc(" · ".join(bits))}</p>'


# ---------------------------------------------------------------- the page

def _fonts() -> str:
    """IBM Plex Sans and Mono (Latin), inside the page: nothing is loaded from anywhere."""
    faces = []
    for family, weight, name in (("IBM Plex Sans", 400, "IBMPlexSans-Regular-Latin1"),
                                 ("IBM Plex Sans", 600, "IBMPlexSans-SemiBold-Latin1"),
                                 ("IBM Plex Mono", 400, "IBMPlexMono-Regular-Latin1"),
                                 ("IBM Plex Mono", 600, "IBMPlexMono-SemiBold-Latin1")):
        path = FONTS / f"{name}.woff2"
        if path.is_file():
            data = base64.b64encode(path.read_bytes()).decode("ascii")
            faces.append(f'@font-face{{font-family:"{family}";font-weight:{weight};font-display:swap;'
                         f'src:url(data:font/woff2;base64,{data}) format("woff2")}}')
    return "".join(faces)


STYLE = """
:root{--g:#0F1114;--c:#1A1D22;--l:#2A2F36;--p:#F2F0EB;--m:#9BA1A9;--a:#FFA51F;--s:#7FA7C9;--r:#E5484D}
*{box-sizing:border-box}
body{margin:0;background:var(--g);color:var(--p);font:15px/1.5 "IBM Plex Sans","Segoe UI",system-ui,sans-serif}
main{max-width:760px;margin:0 auto;padding:20px 16px 60px}
.mono,.n,.score,.big,.v,.res,.ax,.csub,.foot,.facts b{font-family:"IBM Plex Mono",Consolas,monospace}
h2{font-size:13px;letter-spacing:.08em;text-transform:uppercase;color:var(--m);margin:28px 0 10px;font-weight:600}
.card{background:var(--c);border:1px solid var(--l);border-radius:12px;padding:16px;margin-bottom:12px}
.title{font-size:20px;font-weight:600;margin:0}.title.small{font-size:16px}
.sub{color:var(--m);font-size:13px;margin:2px 0 0}.right{text-align:right;margin-top:4px}
.score{font-size:44px;font-weight:600;margin:14px 0 0;display:inline-block;border-bottom:3px solid var(--a);
line-height:1.1;padding-bottom:4px}.score small{font-size:18px;color:var(--m);font-weight:400}.score.none{font-size:28px}
.dir{color:var(--m);font-size:13px;margin-left:8px}
.scores{display:grid;grid-template-columns:repeat(2,1fr);gap:18px 20px;margin-top:16px}.scores.three{grid-template-columns:repeat(3,1fr)}
.scores.one{grid-template-columns:1fr}.scores .score{font-size:38px;margin:0}.scores .sub{margin-top:6px}.scores .lab{color:var(--m);font-size:14px}
.scores b{font-weight:400}.scores.parts .score{font-size:24px}.scores.parts .score small{font-size:14px}tr.now td{font-weight:600}
.wide{overflow-x:auto}.wide td:first-child:not([colspan]){white-space:nowrap}
.pill{display:inline-block;border-radius:999px;padding:3px 10px;font-size:13px;font-weight:600;border:1px solid;
white-space:nowrap}
.ok{color:var(--s);border-color:var(--s)}.care{color:var(--a);border-color:var(--a)}.bad{color:var(--r);border-color:var(--r)}
.typed{color:var(--m);border-color:var(--l)}.pills{text-align:right}
.badtext{color:var(--r)}.warn{color:var(--a)}
.facts strong{font-weight:600}.facts{display:flex;flex-wrap:wrap;gap:6px 18px;margin-top:12px;font-size:14px}.facts b{font-weight:600}
.flag{margin:10px 0 0;padding:6px 10px;border:1px solid var(--a);border-radius:8px;color:var(--a);font-size:13px}
.flag.bad{border-color:var(--r);color:var(--r)}
.why{margin:0 0 6px}.why:last-child{margin:0}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px}
.tile{background:var(--g);border:1px solid var(--l);border-radius:10px;padding:10px}
.tile .k{color:var(--m);font-size:12px}.tile .v{font-size:20px;font-weight:600}
.tile .r{color:var(--m);font-size:11px;font-family:"IBM Plex Mono",monospace}
.tile.spread{border-color:var(--s)}.tile.spread .v{color:var(--s)}
.tile.spread.over{border-color:var(--a)}.tile.spread.over .v{color:var(--a)}.badtile .v{color:var(--r)}
.means{margin:12px 0 0;font-size:14px}.tiles.more{margin-top:8px}.v.small{font-size:14px}
.legend{display:flex;gap:16px;font-size:12px;color:var(--m);margin:0 0 6px}
.legend svg{width:22px;height:6px;display:inline-block;margin-right:6px;vertical-align:middle}
.charts{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.tchart{background:var(--g);border:1px solid var(--l);border-radius:10px;padding:10px;cursor:zoom-in;outline:none}
.thead{display:flex;justify-content:space-between;align-items:baseline}.thead .k{font-size:14px}
.big{font-size:20px}.big small{font-size:12px;color:var(--m)}
.csub{font-size:11px;color:var(--m);margin:2px 0 4px}
.tchart svg{width:100%;height:auto;display:block;overflow:visible}
.grid{stroke:var(--l);stroke-width:1}.ax{fill:var(--m);font-size:10px}
.run{fill:none;stroke:var(--a);stroke-width:1.6}.run,.grid,.cross{vector-effect:non-scaling-stroke}
.band{fill:transparent}.cross{stroke:var(--m);stroke-width:1}
.hv .cross,.hv .tp{visibility:hidden}.hv:hover .cross,.hv:hover .tp{visibility:visible}
.tipbox{fill:var(--c);stroke:var(--l)}.tiptext{fill:var(--p);font:8px "IBM Plex Mono",monospace}
.tchart:focus{position:fixed;inset:0;margin:auto;width:min(1000px,94vw);height:fit-content;z-index:9;cursor:zoom-out;
padding:18px;box-shadow:0 0 0 100vmax rgba(15,17,20,.9)}
.tchart:focus .ax{font-size:5px}.tchart:focus .tp{transform:scale(.6)}.tchart:focus .big{font-size:30px}
.tchart:focus .run{stroke-width:2.2}
main:has(.tchart:focus,.shot:focus) :is(a,summary,.tchart,.shot):not(:focus){pointer-events:none}
.charts:focus-within .tchart:not(:focus),.shots:focus-within .shot:not(:focus){pointer-events:none}
.tchart.wide{grid-column:1/-1}.tchart.wide:not(:focus) .ax{font-size:5px}.tchart.wide:not(:focus) .tp{transform:scale(.6)}
.play{margin-top:14px;font-size:14px}.sub.game{color:var(--p);font-size:14px;margin-top:4px}.tiles.game{margin-top:14px}
.shots{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.shot{aspect-ratio:16/9;background-size:cover;background-position:center;border:1px solid var(--l);border-radius:8px;
cursor:zoom-in;position:relative;outline:none}
.shot span{position:absolute;left:6px;bottom:4px;font-size:12px;background:rgba(15,17,20,.8);padding:1px 6px;border-radius:4px}
.shot:focus{position:fixed;inset:0;margin:auto;width:min(1200px,94vw);height:auto;z-index:9;background-size:contain;
background-repeat:no-repeat;cursor:zoom-out;box-shadow:0 0 0 100vmax rgba(15,17,20,.92)}
details>summary{display:flex;gap:12px;align-items:baseline}details>summary .r{margin-left:auto;float:none;text-align:right}
.chartnote{margin:10px 0 22px}
details{background:var(--c);border:1px solid var(--l);border-radius:12px;margin-bottom:10px}
details.inner{background:var(--g);margin-top:14px}
summary{cursor:pointer;padding:12px 16px;font-weight:600;list-style:none}summary::-webkit-details-marker{display:none}
summary .r{float:right;color:var(--m);font-weight:400;font-size:13px}
details .in{padding:0 16px 14px;overflow-x:auto}
table{width:100%;border-collapse:collapse;font-size:13px}
td,th{padding:6px 4px;border-bottom:1px solid var(--l);text-align:left;vertical-align:top}
th{color:var(--m);font-weight:500}td.n,th.n{text-align:right}
.grp{color:var(--p);font-size:12px;letter-spacing:.06em;text-transform:uppercase;padding-top:14px;margin:12px 0 4px}
.row{display:flex;justify-content:space-between;gap:10px;align-items:center}
.res{font-size:20px;font-weight:600;margin:6px 0 0}
a{color:var(--s)}
.foot{font-size:11px;color:var(--m);margin-top:24px;border-top:1px solid var(--l);padding-top:10px}
.tiles.runs{grid-template-columns:repeat(4,1fr)}.tiles.five{grid-template-columns:repeat(5,1fr)}.runs .tile{padding:8px 10px}
.runs .tile .k{font-size:12px;color:var(--m);font-family:inherit}.runs .tile .v{font-size:18px;font-weight:600;line-height:1.3}
.line{font-size:13px;margin:8px 0 0}.line.sub{margin-top:4px}
@media (max-width:560px){.score{font-size:36px}.scores .score{font-size:26px}.scores .score small{font-size:13px}
.scores.three{grid-template-columns:repeat(2,1fr)}.charts{grid-template-columns:1fr}.tiles.runs{grid-template-columns:repeat(2,1fr)}}
"""


# ---------------------------------------------------------------- a game's own parts (plan 4.4, 2026-12-07)

def _game_notes(t: _Test) -> dict:
    from app.report import _note_parts
    return _note_parts(t.done[-1].get("note")) if t.done else {}


def _game_settings_list(t: _Test) -> list:
    from app.library.games import GAMES, _game
    game = _game(t.name)
    # RDR2's file names no frame generation because the game has none; in a game that has it, it was not found
    none = game is not None and not GAMES[game][2]
    return [(k, "the game has none" if none and k == "Frame generation" and v == "not in the game's file" else v)
            for k, sep, v in (p.partition(": ") for p in _game_notes(t).get("Settings used", "").split(", "))
            if sep and k]


def _playable(t: _Test):
    from app.playable import verdict
    return verdict(t.done, _game_settings_list(t)) if t.kind == "game" else None


def _metric_avg(t: _Test, key: str):
    vals = [r["metrics"][key]["value"] for r in t.done
            if isinstance((r.get("metrics") or {}).get(key), Mapping) and _num(r["metrics"][key].get("value"))]
    return sum(vals) / len(vals) if vals else None


def settings_parts(t: _Test) -> dict:
    """What the game ran with: resolution, preset, upscaler, ray_tracing, frame_gen ("" when off or not recorded);
    known: the library knows this game's options."""
    from app.library.games import NOT_READ, _forced, _off, game_settings
    note = _game_notes(t)
    g = game_settings(t.name, t.done[-1].get("note") if t.done else "", True)
    if g is None:                   # a game the library does not know: the size and quality its file says
        s = {k: v for k, v in _game_settings_list(t) if not v.startswith(NOT_READ)}
        return {"resolution": s.get("Resolution", "").replace("x", "×"),
                "preset": s.get("Quality preset") or s.get("Preset") or "", "upscaler": "", "ray_tracing": "",
                "frame_gen": "", "known": False}
    on = lambda key: "" if g[key] in (None, "Off") else g[key]
    rt = _forced(note.get("Forced", ""), "ray_tracing")
    rt = on("ray_tracing") if rt is None or _off(rt) else rt
    up = on("upscaler")
    if up in ("Quality", "Balanced", "Performance", "Ultra Performance", "DLAA"):      # SOTTR says "DLSS: Quality"
        up = f"DLSS {up}"
    return {"resolution": g["resolution"].replace("x", "×"), "preset": g["preset"], "upscaler": up,
            "ray_tracing": rt if on("ray_tracing") else "", "frame_gen": on("frame_gen"), "known": True}


def settings_used(t: _Test) -> str:
    """The same in a line, to tell its runs with several settings apart ("" when not recorded)."""
    s = settings_parts(t)
    return " · ".join(x for x in (
        s["resolution"], s["preset"], s["upscaler"] or ("no upscaling" if s["known"] else ""),
        s["ray_tracing"] and f"ray tracing {s['ray_tracing']}",
        s["frame_gen"] and f"frame generation {s['frame_gen']}") if x)


def _game_header(t: _Test) -> str:
    """The card with the tested settings in one line under the name, and the frame numbers as tiles."""
    # a setting without a value ("not read", "not in the game's file") stays in the settings table, out of the title
    from app.library.games import NOT_READ
    s = {k: v for k, v in _game_settings_list(t) if not v.startswith(NOT_READ)}
    # its level: with path tracing the game itself says "Ray tracing: Off"
    rt = settings_parts(t)["ray_tracing"] or s.get("Ray tracing")
    pick = [s.get("Resolution", "").replace("x", "×"), s.get("Quality preset") or s.get("Preset"),
            f"Ray tracing {rt}" if rt and rt not in ("0", "Off") else "",
            f"DLSS {s['DLSS']}" if s.get("DLSS") else (f"Upscaler {s['Upscaler']}" if s.get("Upscaler") else ""),
            s.get("Graphics api")]
    line = " · ".join(x for x in pick if x)
    tiles = []
    for key, label, unit in (("low_1pct_fps", "1% low", "FPS"), ("low_01pct_fps", "0.1% low", "FPS"),
                             ("p99_frametime_ms", "Frame time 99%", "ms"), ("stutters", "Stutters", "per run")):
        v = _metric_avg(t, key)
        if v is not None:
            tiles.append(f'<div class="tile"><div class="k">{label}</div><div class="v">{v:.1f}</div>'
                         f'<div class="k">{unit}</div></div>')
    own = _metric_avg(t, "game_avg_fps")
    if own is not None:
        scene = ", its last scene" if _metric_avg(t, "last_scene_fps") is not None else ""
        tiles.append(f'<div class="tile"><div class="k">The game&#39;s own</div><div class="v">{own:.1f}</div>'
                     f'<div class="k">FPS{scene}</div></div>')
    head = _header(t)
    if line:
        end = head.index("</p>", head.index('<p class="title">')) + 4
        head = head[:end] + f'<p class="sub game">{esc(line)}</p>' + head[end:]
    if t.playable:
        word, colour, why = t.playable
        tiles_at = len(head) - len("</div>")
        head = head[:tiles_at] + f'<p class="play {colour}"><b>{word}</b>: {esc(why)}</p>' + head[tiles_at:]
    if tiles:
        five = " five" if len(tiles) == 5 else ""
        head = head[:-len("</div>")] + f'<div class="tiles runs game{five}">{"".join(tiles)}</div></div>'
    return head


def _game_settings(t: _Test) -> str:
    rows = "".join(f"<tr><td>{esc(k)}</td><td>{esc(v)}</td></tr>" for k, v in _game_settings_list(t))
    if not rows:
        return ""
    forced = _game_notes(t).get("Forced")
    return (f'<details open><summary>Game settings <span class="r">{len(_game_settings_list(t))} settings</span>'
            f'</summary><div class="in"><table>{rows}</table>'
            + (f'<p class="line sub">Set by the app before the run: {esc(forced)}.</p>' if forced else "")
            + "</div></details>")


def _small_jpeg(path) -> Optional[tuple]:
    """(mime, base64) of the game's own result screen: a JPEG 1280 wide (a full PNG made a report 12 MB), else the
    PNG as app/report.py keeps it; None when there is no picture."""
    from app.report import _proof_png
    found = _proof_png(path)
    if not found:
        return None
    try:
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
        from PySide6.QtGui import QImage
        img = QImage.fromData(QByteArray(base64.b64decode(found[1])), "PNG")
        if not img.isNull():
            if img.width() > 1280:
                img = img.scaledToWidth(1280, Qt.SmoothTransformation)
            buf = QBuffer()
            buf.open(QIODevice.WriteOnly)
            if img.save(buf, "JPG", 80):
                return "image/jpeg", base64.b64encode(bytes(buf.data())).decode("ascii")
    except Exception:           # no Qt image plugin: the PNG as it is
        pass
    return "image/png", found[1]


def _game_shots(t: _Test) -> str:
    """The game's own result screen of each run: small, a click shows it large (a CSS background: nothing loads)."""
    from app.report import _note_parts
    shots = [(r.get("run_index"), _small_jpeg(_note_parts(r.get("note")).get("Proof screenshot"))) for r in t.done]
    shots = [(n, s) for n, s in shots if s]
    if not shots:
        return ""
    return ('<details><summary>The game&#39;s own result screen <span class="r">each run · click to enlarge</span>'
            '</summary><div class="in"><div class="shots">'
            + "".join(f'<div class="shot" tabindex="0" style="background-image:url(data:{mime};base64,{data})">'
                      f"<span>Run {esc(n)}</span></div>" for n, (mime, data) in shots) + "</div></div></details>")


def _game_scene(t: _Test) -> str:
    """A game with no benchmark of its own: what was measured, its picture, and that it is one scene (it was only in
    the session's older report; owner's God of War run 2026-12-22 had none)."""
    parts = _game_notes(t)
    if not parts.get("Scene"):
        return ""
    shot = _small_jpeg(parts.get("Scene shot"))
    return ('<details open><summary>Scene <span class="r">one scene, not the whole game</span></summary><div class="in">'
            + (f'<div class="shots"><div class="shot" tabindex="0" style="background-image:url(data:{shot[0]};base64,'
               f'{shot[1]})"><span>Just before the counted runs</span></div></div>' if shot else "")
            + f'<p class="line">Measured in {esc(parts["Scene"])}.</p>'
              '<p class="line sub">Other places in the game can run faster or slower. Compare only results of the same '
              "scene.</p></div></details>")


def _game_lows(t: _Test) -> str:
    """Every run's 1% and 0.1% low (owner 2026-12-07: to see them per run) and its stutters."""
    from app.frames.stats import STUTTER_FACTOR, STUTTER_LONG_MS, STUTTER_MIN_MS

    def cell(r, key, digits=1):
        v = ((r.get("metrics") or {}).get(key) or {}).get("value")
        return f'<td class="n">{v:.{digits}f}</td>' if _num(v) else '<td class="n">-</td>'
    if _metric_avg(t, "low_1pct_fps") is None:
        return ""
    counted = _metric_avg(t, "stutters") is not None       # not in runs before 2026-12-23
    longest = counted and any("max_frametime_ms" in (r.get("metrics") or {}) for r in t.done)
    rows = "".join(f'<tr><td>Run {esc(r.get("run_index"))}</td><td class="n">{r["score"]:.1f}</td>'
                   + cell(r, "low_1pct_fps") + cell(r, "low_01pct_fps")
                   + (cell(r, "stutters", 0) + cell(r, "stutters_long", 0) if counted else "")
                   + (cell(r, "max_frametime_ms", 0) if longest else "") + "</tr>" for r in t.done)
    low01 = _metric_avg(t, "low_01pct_fps")
    rows += (f'<tr><td><b>Average</b></td><td class="n"><b>{t.mean:.1f}</b></td>'
             f'<td class="n"><b>{_metric_avg(t, "low_1pct_fps"):.1f}</b></td>'
             f'<td class="n"><b>{"-" if low01 is None else f"{low01:.1f}"}</b></td>'
             + "".join(f'<td class="n"><b>{_metric_avg(t, k) or 0:.1f}</b></td>' for k in ("stutters", "stutters_long")
                       if counted) + ('<td></td>' if longest else "") + "</tr>") if t.mean is not None else ""
    return ((f'<details><summary>Lows{" and stutters" if counted else ""} of each run '
             '<span class="r">1% low and 0.1% low, FPS</span></summary>')
            + '<div class="in"><table><tr><th>Run</th><th class="n">Average</th><th class="n">1% low</th>'
            '<th class="n">0.1% low</th>'
            + (f'<th class="n">Stutters</th><th class="n">{STUTTER_LONG_MS:.0f} ms or longer</th>' if counted else "")
            + ('<th class="n">Longest frame, ms</th>' if longest else "")
            + f'</tr>{rows}</table><p class="line sub">1% low: the average of the slowest '
            "1% of frames; 0.1% low: of the slowest 0.1%.</p>"
            + (f'<p class="line sub">Stutter: a frame over {STUTTER_FACTOR:g} times as long as the frames around it, '
               f'by {STUTTER_MIN_MS:.0f} ms or more.</p><p class="line sub">Players accepted single ones under '
               f'{STUTTER_LONG_MS:.0f} ms (WPI and NVIDIA study, 2026).</p>' if counted else "")
            + "</div></details>")


def _stress_css(t: _Test) -> str:
    if t.kind != "stress":
        return ""
    from app.stress_report import CSS
    return CSS


def _public(t: _Test) -> str:
    """A Blender score among the public ones; not for a result that has to be run again."""
    if t.name not in BLENDER_TESTS or not t.done or t.verdict["level"] == "again":
        return ""
    return blender_public.section(t.mean, t.done[-1].get("note"), str(t.env.get("os_name") or ""))


def render_test_report(export: Mapping) -> str:
    """The whole page for one test (an export cut to it, app/report_set.one_test)."""
    from app import device_name
    from app.method import section, rows_of
    t = _Test(export)
    environment = (export.get("manifest") or {}).get("environment")
    method = section(rows_of(t))
    session = export.get("session") or {}
    if t.kind == "game":            # a game (owner's mock-up, 2026-12-07)
        body = (_game_header(t) + _why(t) + _runs(t) + _efficiency(t) + _charts(t).replace('class="tchart"', 'class="tchart wide"', 1)
                + _game_scene(t) + _game_settings(t) + _pc(t) + _game_shots(t) + _game_lows(t)
                + _before(t) + _measurements(t) + _all_readings(t) + _experts(t) + method + _footer(t))
    elif t.kind == "stress" and t.done:      # its own layout (owner's mock-up, 2026-12-07)
        from app.stress_report import render_body
        body = render_body(t)
    else:
        body = (_header(t) + _public(t) + _why(t) + _runs(t) + _ai(t) + _efficiency(t) + _charts(t) + _pc(t)
                + _before(t) + _measurements(t) + _all_readings(t) + _experts(t) + method + _footer(t))
    page = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{esc(device_name.titled(environment, t.title))} - Session #{esc(session.get("id"))}'
            f'{" · " + t.playable[0] if t.playable else ""}</title>'
            f"<style>{_fonts()}{STYLE}{device_name.CSS}{_stress_css(t)}{blender_public.STYLE if t.name in BLENDER_TESTS else ''}</style></head>"
            f"<body><main>{device_name.header(environment)}{body}</main></body></html>")
    return page.replace("src=", "src&#61;")     # nothing loads (app/report.py's rule); the fonts use src: in CSS
