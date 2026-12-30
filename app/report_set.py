"""The reports of one run (owner, 2026-10-20).

- Every report is named after the test, then the date and time the run started: "Cinebench 2026 (Single Thread)" run
  at 2026-10-20 09:15:30 -> "Cinebench 2026 Single Thread_2026-10-20_09-15-30.html".
- A run of one test: that one report in the reports folder.
- A run of several tests: a folder named by the start date and time (2026-10-20_09-15-30) in the reports folder, with
  one report per test and a final report (Summary_<date and time>.html): the environment, then each test with how
  many times it ran, a short result (the score, or that it FAILED and why) and the time it took, linked to its
  own report.
"""

import statistics
import re
from datetime import datetime
from pathlib import Path
from typing import List, Mapping, Optional

SAFE = re.compile(r"[^\w\-. ]+")
# a step's text: "<display name>: run 2 of 3", "...: warmup 0 (retry)", "...: run 1 completed (12.5 pts)"; a display name
# may hold ': ' itself ("Stress test: CPU", "llama-benchy: Gemma 4 12B (Q4_0)")
STEP = re.compile(r"^(.*?): (?:warmup|run) \d+(?: of \d+)?(?: \((?:retry|extra)\))?(?: \w+ \(.*\))?$", re.S)


def stamp(created_at) -> str:
    """'2026-10-20T09:15:30.123' -> '2026-10-20_09-15-30' (no ':' in a Windows file name)."""
    try:
        when = datetime.fromisoformat(str(created_at).replace("Z", ""))
    except ValueError:
        when = datetime.now()
    return when.strftime("%Y-%m-%d_%H-%M-%S")


def safe_name(text: str) -> str:
    name = re.sub(r"\s+", " ", SAFE.sub(" ", str(text))).strip(" .")
    return name[:120] or "test"


def file_name(export: Mapping, title: str, when: str) -> str:
    """"Olares One - Blender Benchmark 5.2.0 CPU_2026-12-24_12-05-28.html" (owner 2026-12-24)."""
    from app.device_name import for_files
    device = for_files(export)
    return f"{device} - {safe_name(title)}_{when}.html" if device else f"{safe_name(title)}_{when}.html"


def tested_names(export: Mapping) -> List[str]:
    """The tests of the session in the order they ran (their first stored run; real runs only), each once."""
    first = {}
    for i, r in enumerate(export.get("runs") or []):
        name = r.get("benchmark_name")
        if not r.get("is_test") or (export.get("session") or {}).get("is_test"):
            if isinstance(name, str) and name:
                order = r.get("id") if isinstance(r.get("id"), int) else i
                first[name] = min(first.get(name, order), order)
    return sorted(first, key=first.get)


EMULATED = " (emulated)"     # next to a test that ran emulated (owner, 2026-10-23)


def display_names(export: Mapping) -> dict:
    used = (export.get("manifest") or {}).get("benchmarks") or []
    return {str(b.get("name")): str(b.get("display_name")) + (EMULATED if b.get("comparable_to_native") is False
                                                               else "")
            for b in used if isinstance(b, Mapping) and b.get("name") and b.get("display_name")}


def one_test(export: Mapping, name: str) -> dict:
    """The session's export cut down to one test: its runs, numbers and earlier results only."""
    out = dict(export)
    out["runs"] = [r for r in export.get("runs") or [] if r.get("benchmark_name") == name]
    out["summaries"] = {k: v for k, v in (export.get("summaries") or {}).items() if k == name}
    out["metric_summaries"] = {k: v for k, v in (export.get("metric_summaries") or {}).items() if k == name}
    out["earlier"] = [e for e in export.get("earlier") or [] if isinstance(e, Mapping)
                      and name in (e.get("name"), e.get("benchmark_name"), e.get("benchmark"))]
    return out


# the numbers worth seeing next to a test's score in the final report (owner, 2026-10-20: "so many points multi-core,
# so many single-core"): (test id pattern, [(metric name pattern, label)]); a {} in the label is the pattern's group
STORAGE = [(r"seq1m_q8t1_read_mib_s", "seq. read"), (r"seq1m_q8t1_write_mib_s", "seq. write"),
           (r"rnd4k_q32t1_read_iops", "4K read"), (r"rnd4k_q32t1_write_iops", "4K write")]
KEY_METRICS = [
    (r"geekbench\d*_cpu", [(r"single_core_score", "Single-Core"), (r"multi_core_score", "Multi-Core")]),
    (r"geekbench_ai_.*", [(r"quantized_score", "Quantized"), (r"half_precision_score", "Half Precision"),
                          (r"single_precision_score", "Single Precision")]),
    (r"diskspd|fio", STORAGE),
    (r"llama_benchy.*", [(r"pp_tok_s@d0_c1", "prompt"), (r"tg_tok_s@d0_c1", "generation"),
                         (r"e2e_ttft_ms@d0_c1", "first token")]),
    (r"mlperf_client.*", [(r"ttft_s", "first token")]),
    (r"blender_benchmark.*", [(r"samples_per_minute@(\w+)", "{}")]),
    (r"sevenzip_fm_benchmark", [(r"compress_rating", "compress"), (r"decompress_rating", "decompress")]),
    (r"stress_.*", [(r"(cpu|gpu)_stability", "{} stability"), (r"(cpu|gpu)_errors", "{} wrong answers"), (r"drive_errors", "wrong blocks"),
                    (r"drive_mbps", "drive MB/s"),
                    (r"memory_errors", "wrong words"), (r"memory_gb$", "RAM checked (GB)"),
                    (r"stress_minutes", "length (min)")]),
]


def _number(value: float) -> str:
    return f"{value:,.0f}" if abs(value) >= 1000 else f"{value:,.2f}".rstrip("0").rstrip(".")


# the tests that give several results in each run (owner 2026-12-25: every one of them stands at the top, with its own
# runs and its own trust): (test id pattern, [(metric name pattern, None = the run's score; label; how it is shown)]).
# part: the test has one official total, this is a part of it. A {} in the label is the pattern's group
DISK = [(None, "Sequential read"), (r"seq1m_q8t1_write_mib_s", "Sequential write"),
        (r"rnd4k_q32t1_read_iops", "4K read"), (r"rnd4k_q32t1_write_iops", "4K write")]
SCORES = [
    (r"geekbench\d*_cpu", [(None, "Multi-Core"), (r"single_core_score", "Single-Core")]),
    (r"geekbench_ai_.*", [(None, "Quantized"), (r"half_precision_score", "Half Precision"),
                          (r"single_precision_score", "Single Precision")]),
    (r"diskspd|fio", DISK),
    (r"llama_benchy.*", [(None, "Token generation"), (r"pp_tok_s@d0_c1", "Prompt processing")]),
    (r"mlperf_client.*", [(None, "Token generation"),
                          (r"ttft_s", "Time to first token", {"scale": 1000, "unit": "ms", "lower": True})]),
    (r"sevenzip_fm_benchmark", [(None, "Total rating"), (r"compress_rating", "Compress", {"part": True}),
                                (r"decompress_rating", "Decompress", {"part": True})]),
    (r"blender_benchmark.*", [(None, "Total"), (r"samples_per_minute@(\w+)", "{}", {"part": True})]),
]


def scores(name: str, runs) -> List[dict]:
    """Every result of a test that gives several in each run, the main one first: {label, unit, lower, part, values:
    [(run, value)], mean, cv} over its counted runs. [] for a test with one result."""
    from app.stats import compute_stats
    wanted = next((w for test, w in SCORES if re.fullmatch(test, name)), [])

    def value(run, metric):
        v = run.get("score") if metric is None else ((run.get("metrics") or {}).get(metric) or {}).get("value")
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
    done = [r for r in runs if not r.get("is_warmup") and r.get("status") == "completed" and value(r, None) is not None]
    out = []
    for pattern, label, *how in wanted:
        how = how[0] if how else {}
        found = [None] if pattern is None else sorted({k for r in done for k in r.get("metrics") or {}
                                                       if re.fullmatch(pattern, k)})
        for metric in found:
            values = [(r, value(r, metric) * how.get("scale", 1)) for r in done if value(r, metric) is not None]
            if not values:
                continue
            first = values[0][0]
            unit = how.get("unit") or (first.get("unit") if metric is None else first["metrics"][metric].get("unit"))
            stats = compute_stats([v for _, v in values])
            named = label.format(*(g.capitalize() for g in re.fullmatch(pattern, metric).groups())) if metric else label
            out.append({"label": named, "unit": unit or "", "lower": how.get("lower", False),
                        "part": how.get("part", False), "values": values, "mean": stats["mean"],
                        "cv": stats["cv_percent"]})
    return out if len(out) > 1 else []


def shown_order(label: str) -> int:
    """Geekbench's own page puts Single-Core first, so it is shown first (owner 2026-12-28); the test's score stays
    Multi-Core. A sort key: every other score keeps its place."""
    return label != "Single-Core"


def key_numbers(export: Mapping, name: str) -> str:
    """"Single-Core 2,033 points · Multi-Core 19,963 points": a test's main numbers besides its score (the mean of
    its measured runs), or ""."""
    metrics = (export.get("metric_summaries") or {}).get(name) or {}
    parts = []
    for test, wanted in KEY_METRICS:
        if not re.fullmatch(test, name):
            continue
        for pattern, label in wanted:
            for metric, m in sorted(metrics.items()):
                found = re.fullmatch(pattern, metric)
                if found and isinstance(m, Mapping) and isinstance(m.get("mean"), (int, float)):
                    unit = m.get("unit") if m.get("unit") not in (None, "-", "count", "min") else ""
                    text = label.format(*(g.upper() if len(g) == 3 else g for g in found.groups()))
                    parts.append(f"{text} {_number(m['mean'])}{' ' + unit if unit else ''}")
        break
    return " · ".join(parts)


def duration_text(seconds: Optional[float]) -> str:
    if not isinstance(seconds, (int, float)) or seconds < 0:
        return "-"
    seconds = int(round(seconds))
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    return (f"{h} h {m} min" if h else f"{m} min {s} s" if m else f"{s} s")


def skipped_note(runs) -> str:
    """The Skip button's note ("Skipped by the user after 2 of 3 runs"), or "" when the test was not skipped."""
    from app.automation.runner import SKIPPED_BY_USER
    return next((str(r.get("note")) for r in runs if r.get("status") == "skipped"
                 and str(r.get("note") or "").startswith(SKIPPED_BY_USER)), "")


# a run where programs that are not the test used this share of the whole CPU on average: run it again. An estimate
# (owner, 2026-11-12, to check on the next line): idle is 0.3-1.7%; the low BL3/SOTTR runs had 12-24 points more load
BUSY_PERCENT = 5.0
# owner, 2026-11-15: each PC against its own rest (the owner's laptop is at 6-10% with nothing open, so every run was
# flagged): a run is flagged at ABOVE_IDLE points over the other programs at rest before it, never under BUSY_PERCENT,
# and always at BUSY_LIMIT (FC6 s118 at 10.3% scored ~5% lower; Android's and MySQL's runners call 10% busy)
ABOVE_IDLE = 3.0
BUSY_LIMIT = 10.0
# owner, 2026-11-16: against the session's own runs instead (their middle), since a load in every run alike (WmiPrvSE
# 3.3-3.9% in all of the laptop's game runs) makes no run unlike the others. 2 points: over the 34 saved tests it
# kept every lower run (BL3 s146 +2.1 points, -2.8%; SOTTR s144 +2.4, s149 +2.8) and no even session (RDR2 s156
# 6.2-6.3%); 3 missed those three.
ABOVE_RUNS = 2.0
OTHER = "tel_cpu_other_"
# owner, 2026-12-25 (G2 Plus, vkmark: gnome-shell 16% of the CPU in every run, 0.6% at rest): in a graphics test the
# desktop puts the test's own window on the screen, so its share is measured against the other runs only (ABOVE_RUNS).
# Results without this reading (before that day) keep the rule above
DESKTOP = "tel_cpu_desktop_avg"
# owner's to change (2026-11-27, plan "GPU per program" step 2): a run where programs that are not the test used this
# share of its graphics card on average. Nothing else used it during the games of 2026-11-16 (Windows' own share,
# gpu_windows, is kept apart and never flagged).
GPU_BUSY_PERCENT = 5.0
GPU_OTHER = "tel_gpu_other_"
NO_GPU_TYPES = ("cpu", "storage")          # catalog groups whose tests never use the graphics card


def other_cpu_idle(export: Mapping) -> Optional[float]:
    """The other programs' CPU share at rest before the session's run (app/environment/conditions.timed_check)."""
    manifest = export.get("manifest")
    conditions = manifest.get("conditions") if isinstance(manifest, Mapping) else None
    rest = conditions.get("other_cpu_idle") if isinstance(conditions, Mapping) else None
    return float(rest) if isinstance(rest, (int, float)) else None


def busy_percent(export: Mapping) -> float:
    """The share of other programs at which this session's runs are flagged."""
    rest = other_cpu_idle(export)
    return BUSY_PERCENT if rest is None else min(BUSY_LIMIT, max(BUSY_PERCENT, rest + ABOVE_IDLE))


def busy_runs(export: Mapping, name: str, stress: bool = False) -> List[str]:
    """Each measured run of the test where other programs kept the CPU busy: "run 2: 12% (chrome.exe 9%), the
    other runs 6%". With two runs or more, each against the middle of its session's runs (ABOVE_RUNS over it, always
    at BUSY_LIMIT); a lone run against the rest before the session (busy_percent). Then the runs where they kept the
    test's graphics card busy: "run 2: graphics card 9% (msedge.exe 7%)", never under GPU_BUSY_PERCENT.
    A stress test is never "Run again" (owner 2026-12-02: its result is its stability / PASS, not a score compared
    with others, and a memory or drive load makes Windows' own System / Memory Compression work too); stress=True
    gives its runs, for the report to show as information."""
    if not stress and any(r.get("benchmark_name") == name and r.get("benchmark_type") == "stress"
                          for r in export.get("runs") or []):
        return []
    # a CPU or drive test does not use the graphics card, so another program on it (a remote desktop) changes nothing
    # (s177: RustDesk 12% flagged 7-Zip and y-cruncher)
    no_gpu = any(r.get("benchmark_name") == name and r.get("benchmark_type") in NO_GPU_TYPES
                 for r in export.get("runs") or [])
    return (_busy(export, name, OTHER, "") + ([] if no_gpu else _busy(export, name, GPU_OTHER, "graphics card "))
            + _driver_busy(export, name))


DRIVER = "tel_cpu_driver_avg"
DRIVER_CORE = "tel_cpu_driver_core_avg"
DRIVER_ABOVE_REST = 1.0      # points over the drivers' share at rest (2026-12-03, vault Log: research for the limit)


def _driver_busy(export: Mapping, name: str) -> List[str]:
    """CPU tests only: the runs where drivers took the CPU (interrupts + DPCs / irq + softirq) more than the same test
    usually does on this PC, or the busiest core over its limit. In graphics, drive and game tests the drivers are part
    of the work (the graphics and storage drivers), so they are not flagged there.

    The baseline is the same test under the same load (owner 2026-12-13, StarLite N350: y-cruncher 1.2 % in every run
    against 0.1 % at rest): Linux stops the scheduler tick on idle CPUs and keeps it on busy ones (kernel NO_HZ docs,
    1000 a second on Fedora), so the kernel's own share rises with the load itself, most on a slow CPU. In order: the
    median of this test's earlier runs on this PC (3 or more), else the median of this session's runs (2 or more),
    else the PC at rest. A run over the baseline + DRIVER_ABOVE_REST is flagged."""
    # a share at the runs-differ limit or over is flagged whatever the baseline: drivers take CPU time from the test
    # directly, so that much is the whole spread allowed between runs (and catches a driver busy in every run)
    from app.automation.runner import CV_LIMIT_PERCENT
    from app.environment.conditions import DRIVER_CORE_LIMIT, DRIVER_LIMIT
    manifest = export.get("manifest")
    conditions = manifest.get("conditions") if isinstance(manifest, Mapping) else None
    rest = conditions.get("driver_cpu_idle") if isinstance(conditions, Mapping) else None
    runs = [r for r in export.get("runs") or []
            if r.get("benchmark_name") == name and not r.get("is_warmup") and r.get("benchmark_type") == "cpu"]
    shares = [((r.get("metrics") or {}).get(DRIVER) or {}).get("value") for r in runs]
    shares = [v for v in shares if isinstance(v, (int, float)) and not isinstance(v, bool)]
    before = [v for row in export.get("earlier") or [] if isinstance(row, Mapping) and row.get("benchmark") == name
              for e in (row.get("earlier") or []) + (row.get("left_out") or []) if isinstance(e, Mapping)
              for v in e.get("driver") or [] if isinstance(v, (int, float))]
    if len(before) >= 3:
        base, said = statistics.median(before), "this test's earlier runs here"
    elif len(shares) >= 2:
        base, said = statistics.median(shares), "the other runs"
    elif isinstance(rest, (int, float)):
        base, said = rest, "at rest"
    else:
        base, said = None, ""
    limit = DRIVER_LIMIT if base is None else max(DRIVER_LIMIT, base + DRIVER_ABOVE_REST)
    out = []
    for r in runs:
        m = r.get("metrics") or {}
        whole, core = ((m.get(k) or {}).get("value") for k in (DRIVER, DRIVER_CORE))
        if (isinstance(whole, (int, float)) and (whole > limit or whole >= CV_LIMIT_PERCENT)
                or isinstance(core, (int, float)) and core > DRIVER_CORE_LIMIT):
            out.append(f"run {r.get('run_index')}: drivers {whole or 0:.1f}% of the CPU, busiest core {core or 0:.0f}%"
                       + (f", {base:.1f}% {said}" if base is not None else ""))
    return out


def _busy(export: Mapping, name: str, prefix: str, what: str) -> List[str]:
    gpu = prefix == GPU_OTHER
    out, rest, runs = [], None if gpu else other_cpu_idle(export), []
    for r in export.get("runs") or []:
        if r.get("benchmark_name") != name or r.get("is_warmup"):
            continue
        share = ((r.get("metrics") or {}).get(prefix + "avg") or {}).get("value")
        if isinstance(share, (int, float)):
            desktop = ((r.get("metrics") or {}).get(DESKTOP) or {}).get("value")
            own = desktop if not gpu and r.get("benchmark_type") == "gpu" and isinstance(desktop, (int, float)) else 0.0
            runs.append((r, share, share - own))
    said = statistics.median(v for _, v, _ in runs) if len(runs) > 1 else None
    middle = statistics.median(v for _, _, v in runs) if len(runs) > 1 else None      # without the desktop
    if gpu:
        limit = GPU_BUSY_PERCENT if middle is None else min(BUSY_LIMIT, max(GPU_BUSY_PERCENT, middle + ABOVE_RUNS))
    else:
        limit = busy_percent(export) if middle is None else min(BUSY_LIMIT, middle + ABOVE_RUNS)
    for r, share, without in runs:
        if without < limit and (share == without or said is None or share < said + ABOVE_RUNS):
            continue
        m = r.get("metrics") or {}
        named = sorted(((k[len(prefix):-len("_avg")], v.get("value")) for k, v in m.items()
                        if k.startswith(prefix) and k.endswith("_avg") and k != prefix + "avg"
                        and isinstance(v.get("value"), (int, float))), key=lambda p: -p[1])[:3]
        which = ", ".join(f"{n} {v:.0f}%" for n, v in named)
        others = sorted(v for other, v, _ in runs if other is not r)
        low, high = (f"{others[0]:.0f}", f"{others[-1]:.0f}") if others else ("", "")
        out.append(f"run {r.get('run_index')}: {what}{share:.0f}%" + (f" ({which})" if which else "")
                   + (f", the other runs {low if low == high else low + '-' + high}%" if others else
                      f", {rest:.0f}% at rest" if rest is not None else ""))
    return out


def busy_what(busy: List[str]) -> str:
    """What the other programs kept busy, for the "Run again" texts."""
    gpu = any("graphics card" in b for b in busy)
    cpu = any("graphics card" not in b for b in busy)       # drivers on the CPU count as the CPU
    return "the CPU and the graphics card" if gpu and cpu else "the graphics card" if gpu else "the CPU"


def failure_reason(note) -> str:
    from app.report import failure_reason as plain
    return plain(note)


def trust_verdict(export: Mapping, name: str) -> dict:
    from app.trust import verdict
    return verdict(export, name)


def test_outcome(export: Mapping, name: str) -> dict:
    """How one test went: runs, a short result, passed, skipped (Skip button) or not, and the time it took."""
    runs = [r for r in export.get("runs") or [] if r.get("benchmark_name") == name]
    skipped = skipped_note(runs)
    measured = [r for r in runs if not r.get("is_warmup") and not (skipped and r.get("note") == skipped)]
    done = [r for r in measured if r.get("status") == "completed"]
    warmups = sum(1 for r in runs if r.get("is_warmup"))
    times = [r.get("duration_seconds") for r in runs if isinstance(r.get("duration_seconds"), (int, float))]
    stats = ((export.get("summaries") or {}).get(name) or {}).get("stats") or {}
    mean = stats.get("mean")
    unit = (done[-1].get("unit") if done else None) or ""
    if done and isinstance(mean, (int, float)):
        result = f"{mean:,.2f}".rstrip("0").rstrip(".") + (f" {unit}" if unit else "")
        if len(done) > 1:
            result += f" (average of {len(done)} runs)"
    elif done:
        result = f"{done[-1].get('score')} {unit}".strip()
    elif skipped:
        result = skipped
    else:
        last = measured[-1] if measured else (runs[-1] if runs else {})
        if last.get("status") == "skipped":      # not run, and why (owner, 2026-10-23)
            why = str(last.get("note") or "no result").split("; ")[0]
            result = skipped = f"Skipped: {why}"
        else:
            result = f"FAILED. Why: {failure_reason(last.get('note') or last.get('status'))}"
    # a retry is the same run once more: runs are counted by their number (session 15: "0 of 6" for 3 runs)
    planned = {r.get("run_index") for r in measured}
    failed = sorted({r.get("run_index") for r in measured if r.get("status") not in ("completed", "skipped")}
                    - {r.get("run_index") for r in done})
    if done and failed:
        # NucBox K10, 2026-11-14: Phi-4 reasoning read "Passed" with 1 of its runs done, the others out of memory
        last = [r for r in measured if r.get("run_index") == failed[-1]][-1]
        result += f"; {len(failed)} run(s) FAILED. Why: {failure_reason(last.get('note') or last.get('status'))}"
    if skipped and done:
        result += f"; {skipped[0].lower()}{skipped[1:]}"
    count = f"{len(done)} of {len(planned)} measured run(s) completed" + (
        f", {warmups} warm-up" if warmups else "")
    return {"name": name, "passed": bool(done) and not skipped, "skipped": skipped, "result": result, "runs": count,
            "details": key_numbers(export, name) if done else "",
            "seconds": sum(times) if times else None, "time": duration_text(sum(times) if times else None),
            "busy": busy_runs(export, name), "trust": trust_verdict(export, name)}


def write_report_set(export: Mapping, root: Path, only: Optional[str] = None, at: Optional[str] = None,
                     again: bool = False) -> Path:
    """Write the run's reports under root; return the one to open (the test's report, or the final report).
    only: just that test's report (a score typed in by the owner joins the open session: its own report, not the
    session's); at: the time in its name instead of the session's start (ISO)."""
    from app.export import write_export
    root = Path(root)
    if again and only:
        # typed scores (owner, 2026-11-17: two reports for Geekbench 6): the run's own reports are written again,
        # the same files, as write_test_report does at the end of a run
        if run_folder(export, root).is_dir():
            write_report_set(export, root)
            return write_test_report(export, root, only)
        when = stamp((export.get("session") or {}).get("created_at"))
        root.mkdir(parents=True, exist_ok=True)
        title = display_names(export).get(only, only)
        return write_export(one_test(export, only), root / file_name(export, title, when), "html")
    when = stamp(at or (export.get("session") or {}).get("created_at"))
    names = [only] if only else (tested_names(export) or [str((export.get("session") or {}).get("name") or "session")])
    titles = display_names(export)
    if len(names) == 1:
        root.mkdir(parents=True, exist_ok=True)
        return write_export(one_test(export, names[0]), _free(root / file_name(export, titles.get(names[0], names[0]),
                                                                                when)), "html")
    folder = run_folder(export, root)           # the same folder the reports of the finished tests went to
    folder.mkdir(parents=True, exist_ok=True)
    files = {name: write_test_report(export, root, name).name for name in names}
    from app.run_report import render_run_report
    summary = folder / file_name(export, "Summary", when)
    text = render_run_report(export, files)          # plan 4.4: the owner's group report
    partial = summary.with_name(summary.name + ".partial")
    partial.write_text(text, encoding="utf-8")
    partial.replace(summary)
    return summary


def line_folder(first: Mapping, root: Path) -> Path:
    """The folder of a line of games, named after its first run."""
    from app.device_name import for_files
    return Path(root) / f"{stamp((first.get('session') or {}).get('created_at'))}_games {for_files(first)}".strip()


def write_line_summary(exports: List[Mapping], root: Path, failed=()) -> Path:
    """A line of games (and the plan before it) ran as one run (owner, 2026-11-04: a general report as for apps, plus
    each game's own): a folder with every test's report (a game's is there since it ended) and a final report of all of
    them. Returns it."""
    from app.export import write_export
    from app.run_report import render_run_report
    first = exports[0]
    folder = line_folder(first, root)
    folder.mkdir(parents=True, exist_ok=True)
    files = {}
    for export in exports:
        titles, when = display_names(export), stamp((export.get("session") or {}).get("created_at"))
        for name in tested_names(export):
            title = titles.get(name, name)
            path = folder / file_name(export, title, when)
            if path.name in files.values():              # a game can be in the line more than once
                path = _free(path)
            files[id(export), name] = write_export(one_test(export, name), path, "html").name
    summary = folder / file_name(first, "Summary", stamp((first.get("session") or {}).get("created_at")))
    partial = summary.with_name(summary.name + ".partial")
    partial.write_text(render_run_report(exports, files, failed), encoding="utf-8")   # the group report (4.4)
    partial.replace(summary)
    return summary


def run_folder(export: Mapping, root: Path) -> Path:
    from app.device_name import for_files
    return Path(root) / f"{stamp((export.get('session') or {}).get('created_at'))} {for_files(export)}".strip()


def write_test_report(export: Mapping, root: Path, name: str) -> Path:
    """One test's report in the run's folder, written as soon as that test has finished (owner, 2026-10-20: saved
    after each test, only the final report is opened); written again (the same file) at the end."""
    from app.export import write_export
    folder = run_folder(export, root)
    folder.mkdir(parents=True, exist_ok=True)
    when = stamp((export.get("session") or {}).get("created_at"))
    title = display_names(export).get(name, name)
    return write_export(one_test(export, name), folder / file_name(export, title, when), "html")


def test_of_step(text: str) -> str:
    """The display name of the test a step's text is about (all of it, ': ' included)."""
    m = STEP.match(str(text or ""))
    return (m.group(1) if m else str(text or "").split(":")[0]).strip()


def finished_tests(export: Mapping, current: str) -> List[str]:
    """The tests of a running plan that are over: every test with a stored run except the one going on now
    (current: the step's text, "<display name>: run 2"); tests run one after the other."""
    titles = display_names(export)
    now = test_of_step(current)
    return [n for n in tested_names(export) if titles.get(n, n) != now and n != now]


def _free(path: Path) -> Path:
    """path, or path with _2, _3... when that name is taken (two runs started in the same second)."""
    if not path.exists():
        return path
    for i in range(2, 1000):
        other = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if not other.exists():
            return other
    return path
