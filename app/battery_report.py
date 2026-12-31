"""The battery test's report (plan 3.4): one run of app/battery_test.py on one page, in the reports' own look
(app/test_report.py STYLE): how long, how far to trust it, the battery line over time, the facts, the conditions."""

import platform
from types import SimpleNamespace
from html import escape as esc
from typing import List, Mapping, Optional

from app import battery_test as bt
from app import device_name
from app.method import battery_rows, section
from app.test_report import H, STYLE, W, _fonts, _pc, _short_day

L, R, T, B = 38, 10, 10, 22


def _chart(lines: List[Mapping]) -> str:
    """Battery % over the hours of the run (one line); the quick run's counted part 95 -> 75 % is the plain line."""
    pts = [(x["t"] / 3600.0, x["percent"]) for x in lines
           if x.get("kind") == "sample" and isinstance(x.get("percent"), (int, float))]
    if len(pts) < 2:
        return ""
    tmax = pts[-1][0] or 1.0
    lo, hi = 0.0, 100.0

    def x(h):
        return L + (W - L - R) * h / tmax

    def y(v):
        return T + (H - T - B) * (1 - (v - lo) / (hi - lo))
    out = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Battery over time">']
    for v in (0, 50, 100):
        out.append(f'<line x1="{L}" x2="{W - R}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="grid"/>'
                   f'<text x="{L - 5}" y="{y(v) + 3:.1f}" class="ax" text-anchor="end">{v}</text>')
    for h in (0, tmax / 2, tmax):
        out.append(f'<text x="{x(h):.1f}" y="{H - 5}" class="ax" text-anchor="middle">{h:.1f} h</text>')
    out.append(f'<polyline points="{" ".join(f"{x(h):.1f},{y(v):.1f}" for h, v in pts)}" class="run"/>')
    out.append("</svg>")
    return ('<div class="tchart"><div class="thead"><span class="k">Battery</span>'
            f'<span class="big">{pts[0][1]:.0f} → {pts[-1][1]:.0f} <small>%</small></span></div>'
            f'<div class="csub">read every {bt.SAMPLE_SECONDS} s</div>{"".join(out)}</div>')


def environment_of(lines: List[Mapping]) -> dict:
    """The laptop, as the run kept it when it started."""
    return next((x for x in lines if x.get("kind") == "start"), {}).get("environment") or {}


def _pc_section(lines: List[Mapping]) -> str:
    """The same "PC and conditions" as the tests' reports, from what the run kept when it started."""
    start = next((x for x in lines if x.get("kind") == "start"), {})
    env = {k: (v.get("value") if isinstance(v, Mapping) else v) for k, v in (start.get("environment") or {}).items()}
    items = [i for i in start.get("items") or [] if isinstance(i, Mapping)]
    return _pc(SimpleNamespace(items=items, env=env, kind="battery"))


def _before(result: Mapping, others: List[Mapping]) -> str:
    """Earlier finished runs of the same kind on this laptop, newest first, against this one."""
    same = [r for r in others if r["mode"] == result["mode"] and r["done"] and r.get("file") != result.get("file")]
    if not result["done"]:
        return ""
    if not same:
        return ('<details><summary>On this PC before <span class="r">first time here</span></summary><div class="in">'
                '<p class="sub">No earlier finished run of this kind on this laptop.</p></div></details>')
    rows = [f'<tr><td><b>{_short_day(result.get("started"))} (this one)</b></td><td class="n"><b>'
            f'{esc(bt.hours_text(result["hours"]))}</b></td><td class="n">{_light(result)}</td>'
            f'<td class="n">{esc(result.get("power_mode") or "-")}</td><td class="n">-</td></tr>']
    for r in same[:10]:
        pct = 100.0 * result["hours"] / r["hours"] - 100.0 if r["hours"] else 0.0
        was = "the same" if abs(pct) < 0.5 else f"{abs(pct):.0f}% " + ("longer" if pct > 0 else "shorter")
        rows.append(f'<tr><td>{_short_day(r.get("started"))}</td><td class="n">{esc(bt.hours_text(r["hours"]))}</td>'
                    f'<td class="n">{_light(r)}</td><td class="n">{esc(r.get("power_mode") or "-")}</td><td class="n">'
                    f"{was}</td></tr>")
    return ('<details><summary>On this PC before <span class="r">'
            f'{len(same)} earlier {"quick" if result["mode"] == bt.QUICK else "full"} run{"s" if len(same) > 1 else ""}'
            '</span></summary><div class="in"><table><tr><th>When</th><th class="n">Battery life</th>'
            '<th class="n">Brightness</th><th class="n">Power mode</th><th class="n">This one was</th></tr>' + "".join(rows)
            + '<tr><td colspan="5" class="sub">Compare runs at the same brightness and power mode.</td></tr>'
            '</table></div></details>')


def _power(r: Mapping) -> str:
    """The same line as at the top of the other tests' reports; "" for a run from before it was recorded."""
    from app.trust import power_html
    plan = r.get("power_plan")
    parts = ["On battery", plan if not plan or plan.lower().endswith("plan") else plan + " plan", r.get("power_mode")]
    if not any(parts[1:]):
        return ""
    return f'<p class="sub" style="margin-top:4px">{power_html(" · ".join(x for x in parts if x))}</p>'


def _light(r: Mapping) -> str:
    return f'{r["brightness"]} %' if r.get("brightness") is not None else "-"


def render(result: Mapping, lines: List[Mapping], trust: Optional[str] = None, pc: Optional[str] = None,
           others: Optional[List[Mapping]] = None) -> str:
    quick = result["mode"] == bt.QUICK
    environment = environment_of(lines)
    if not result["done"]:
        pill = ("bad", "No result")
    elif quick:
        pill = ("ok", "✓ Trusted") if (trust or "").startswith("Trusted") else ("care", "Use with care")
    else:
        pill = ("care", "One run")
    life = bt.hours_text(result["hours"])
    rows = [("Kind", "Quick: 95 % to 75 %, the whole battery worked out from the energy used" if quick else
             "Full: until the laptop shut down"),
            ("Measured", f"{bt.hours_text(result['measured_hours'])}, {result['used_percent']:.0f} % of the battery"
             + (f", {result['used_wh']:.1f} Wh" if result.get("used_wh") else "")),
            ("Average power", f"{result['watts']:.1f} W" if result.get("watts") else "not read"),
            ("Drain", f"{result['drain_per_hour']:.1f} % an hour"),
            ("Work", "Everyday: writing, web pages, 1080p video, compressing files, then idle" if result.get("work") ==
             bt.EVERYDAY else "Idle with a 4 s round (old test: not everyday use)"),
            ("Rounds of work", f"{result['rounds']}, one every {bt.ROUND_SECONDS // 60} min"
             + (f", {result['round_seconds']:.0f} s each (middle)" if result.get("round_seconds") else "")),
            ("Each part (middle)", " · ".join(f"{k} {v:.0f} s" for k, v in (result.get("parts") or {}).items())
             or "-"),
            ("Performance on battery", "the last round took the same time as the first"
             if result.get("slower_percent") is not None and abs(result["slower_percent"]) < 3 else
             f"the last round was {abs(result['slower_percent']):.0f} % "
             + ("slower" if result["slower_percent"] > 0 else "faster") + " than the first"
             if result.get("slower_percent") is not None else "-"),
            ("Energy, two ways", f"{result['used_wh']:.2f} Wh from the drain read every {bt.SAMPLE_SECONDS} s, "
             f"{result['gauge_wh']:.2f} Wh from the charge (1 % steps)"
             if result.get("gauge_wh") and result.get("used_wh") and result.get("work") == bt.EVERYDAY else "-"),
            ("Battery voltage", f"{result['volts']:.2f} V on average "
             f"({result['volts_range'][0]:.2f} V at the start, {result['volts_range'][1]:.2f} V at the end)"
             if result.get("volts") and result.get("volts_range") else "not read"),
            ("Power saver", f"turned on by the system at {result['saver_at']:.0f} %: the run after it is not at one "
             "power mode" if result.get("saver_at") is not None else
             "off for the whole run" if result.get("saver_read") else "not read"),
            ("Power mode", result.get("power_mode") or "not read"),
            ("Battery wear", f"{result['wear_percent']:.0f} % (full charge against its design)"
             if result.get("wear_percent") is not None else "not read"),
            ("Screen brightness", f"{result['brightness']} % (not measured in nits)"
             if result.get("brightness") is not None else "not read")]
    if not result["done"]:
        rows.insert(0, ("Not a result", result.get("why") or ""))
    table = "".join(f"<tr><td>{esc(k)}</td><td>{esc(str(v))}</td></tr>" for k, v in rows)
    when = (result.get("started") or "").replace("T", " ")[:16]
    where = " · ".join(x for x in (esc(when), esc(pc or platform.node())) if x)
    body = ('<div class="card"><div class="row"><div><p class="title">Battery life</p>'
            f'<p class="sub">{"Quick run" if quick else "Full run"}</p></div>'
            f'<span class="pill {pill[0]}">{pill[1]}</span></div>'
            + (f'<p class="sub right">{esc(trust)}</p>' if trust and quick else "")
            + f'<div class="score">{esc(life)}</div>'
            f'<span class="dir">{"worked out for the whole battery" if quick else "until it shut down"}</span>'
            f'<p class="sub" style="margin-top:10px">{where}</p>{_power(result)}</div>'
            + _chart(lines)
            + f'<details open><summary>The run</summary><div class="in"><table>{table}</table></div></details>'
            + _pc_section(lines) + _before(result, others or []) + section(battery_rows(quick))
            + '<p class="foot">DetailsBench · battery test · '
            + ("Microsoft's method: 95 % to 75 %, 3 runs within 5 % to trust it" if quick else "one run")
            + "</p>")
    page = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{esc(device_name.titled(environment, f'Battery life - {when}'))}</title>"
            f"<style>{_fonts()}{STYLE}{device_name.CSS}</style></head>"
            f"<body><main>{device_name.header(environment)}{body}</main></body></html>")
    return page.replace("src=", "src&#61;")


def render_three(runs: List[Mapping], trust: str, pc: Optional[str] = None,
                 environment: Optional[Mapping] = None) -> str:
    """Owner 2026-12-12: the 3 quick runs in one file, saved by itself after the third: the trusted (or not) life."""
    good = trust.startswith("Trusted")
    hours = [r["hours"] for r in runs]
    mean = sum(hours) / len(hours)
    rows = "".join(f'<tr><td>{_short_day(r.get("started"))}</td><td class="n">{esc(bt.hours_text(r["hours"]))}</td>'
                   f'<td class="n">{r["watts"]:.1f} W</td><td class="n">{r["drain_per_hour"]:.1f} %</td>'
                   f'<td class="n">{_light(r)}</td></tr>' if r.get("watts") else
                   f'<tr><td>{_short_day(r.get("started"))}</td><td class="n">{esc(bt.hours_text(r["hours"]))}</td>'
                   f'<td class="n">-</td><td class="n">{r["drain_per_hour"]:.1f} %</td><td class="n">{_light(r)}</td></tr>'
                   for r in runs)
    when = (runs[0].get("started") or "").replace("T", " ")[:16]
    body = ('<div class="card"><div class="row"><div><p class="title">Battery life</p>'
            f'<p class="sub">{len(runs)} quick runs</p></div>'
            f'<span class="pill {"ok" if good else "care"}">{"✓ Trusted" if good else "Not trusted"}</span></div>'
            f'<p class="sub right">{esc(trust)}</p><div class="score">{esc(bt.hours_text(mean))}</div>'
            '<span class="dir">the average, worked out for the whole battery</span>'
            f'<p class="sub" style="margin-top:10px">{esc(when)} · {esc(pc or platform.node())}</p>{_power(runs[0])}</div>'
            '<details open><summary>The runs</summary><div class="in"><table><tr><th>When</th>'
            '<th class="n">Battery life</th><th class="n">Power</th><th class="n">Drain an hour</th>'
            f'<th class="n">Brightness</th></tr>{rows}</table></div></details>'
            + section(battery_rows(True)) +
            '<p class="foot">DetailsBench · battery test · 95 % to 75 %, 3 runs within 5 % to trust it</p>')
    page = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{esc(device_name.titled(environment, f'Battery life - 3 runs - {when}'))}</title>"
            f"<style>{_fonts()}{STYLE}{device_name.CSS}</style></head>"
            f"<body><main>{device_name.header(environment)}{body}</main></body></html>")
    return page.replace("src=", "src&#61;")
