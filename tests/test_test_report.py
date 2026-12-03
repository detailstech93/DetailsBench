"""One test's report in the new layout (plan 4.4): built from fake exports, nothing of this PC read."""

from app.export import export_to_html
from app.test_report import chosen_charts, faster_percent, own_layout, render_test_report, _Test


def _series(values, unit):
    return {"points": [[float(i), v] for i, v in enumerate(values)], "unit": unit}


def _run(i, score, kind="cpu", name="ycruncher_pi_1b", unit="s", warmup=False, power=130.0, heat=0.0, temp=95.0,
         gpu_load=1.0, status="completed", series=True):
    metrics = {"tel_cpu_package_power_avg": {"value": power}, "tel_cpu_temperature_hottest_max": {"value": temp},
               "tel_cpu_at_heat_limit_avg": {"value": heat}, "tel_gpu0_load_avg": {"value": gpu_load},
               "tel_cpu_load_avg": {"value": 90.0}}
    stored = {"tel_cpu_package_power": _series([power] * 10, "W"), "tel_cpu_temperature_hottest": _series([temp] * 10, "C"),
              "tel_cpu_core_clock_avg": _series([4000.0] * 10, "MHz"), "tel_cpu_load": _series([90.0] * 10, "%"),
              "tel_gpu0_load": _series([gpu_load] * 10, "%"), "tel_gpu0_power": _series([20.0] * 10, "W"),
              "tel_ram_used_gib": _series([20.0] * 10, "GiB")} if series else {}
    return {"id": i + (0 if warmup else 10), "benchmark_name": name, "benchmark_type": kind, "score": score,
            "unit": unit, "status": status, "is_warmup": warmup, "is_test": False, "is_manual": False,
            "run_index": 0 if warmup else i, "timestamp": "2026-12-03 18:01:35", "duration_seconds": 20.0,
            "note": "", "metrics": metrics, "series": stored}


def _export(runs, kind="cpu", name="ycruncher_pi_1b", earlier=None, items=None, cv=0.3, mean=19.33, **extra):
    out = {"session": {"id": 181, "name": "", "created_at": "2026-12-03T20:01:15"},
           "manifest": {"benchmarks": [{"name": name, "display_name": "y-cruncher (Pi, 1 billion digits)",
                                        "version": "0.8.7"}],
                        "conditions": {"items": items if items is not None else [
                            {"name": "Power plan", "value": "High performance", "ok": True},
                            {"name": "Driver settings changed", "value": "NVIDIA: present method = 1", "ok": True}]},
                        "environment": {"cpu": {"value": "Intel(R) Core(TM) Ultra 9 275HX"},
                                        "os_name": {"value": "Windows 11 Professional"}}},
           "runs": runs, "summaries": {name: {"stats": {"mean": mean, "cv_percent": cv}}},
           "metric_summaries": {}, "earlier": earlier or [], "app": {"version": "0.1.23", "git_commit": "c81419c0"},
           "exported_at": "2026-12-03T20:36:59"}
    out.update(extra)
    return out


def _ycruncher(**kw):
    runs = [_run(0, 18.87, warmup=True), _run(1, 19.27, power=132.0), _run(2, 19.34, power=133.0),
            _run(3, 19.39, power=119.0, heat=0.0476, temp=105.0)]
    return _export(runs, **kw)


def test_one_test_that_is_not_a_game_or_stress_gets_the_new_report():
    assert own_layout(_ycruncher())
    assert not own_layout(_export([_run(1, 60.0, kind="game", name="frames_sottr")], name="frames_sottr"))
    assert not own_layout(_export([_run(1, 1.0, kind="stress", name="stress_cpu")], name="stress_cpu"))
    two = _ycruncher()
    two["runs"] = two["runs"] + [_run(5, 400.0, kind="gpu", name="gravitymark_d3d12")]
    assert not own_layout(two)
    assert "Why this result" in export_to_html(_ycruncher())


def test_faster_is_by_speed_for_times_and_scores():
    assert round(faster_percent(19.33, 20.16, lower=True), 1) == 4.3       # a shorter time: 4.3% faster
    assert round(faster_percent(20.16, 19.33, lower=True), 1) == -4.1
    assert round(faster_percent(430.0, 400.0, lower=False), 1) == 7.5


def test_the_card_the_why_and_the_runs_say_it_short():
    page = render_test_report(_ycruncher())
    assert "✓ Trusted" in page and "3 runs within 0.3% · nothing else busy" in page
    assert "19.33" in page and "lower is faster" in page and "Runs differ" in page and "0.3%" in page
    assert "Runs 1-2: no limit" in page and "Run 3: got hot (105 °C), dropped to 119 W, 0.6% slower." in page
    assert "Warm-up <span class=\"mono\">18.87 s</span>, not counted." in page
    assert "Intel Core Ultra 9 275HX" in page                   # (R) and (TM) left out


def test_normal_for_this_pc_uses_the_earlier_sessions_range():
    earlier = [{"benchmark": "ycruncher_pi_1b", "earlier": [{"mean": 20.16, "created_at": "2026-12-03T16:49:00"},
                                                           {"mean": 18.81, "created_at": "2026-10-24T21:32:00"}],
                "compare": {"status": "ok"}}]
    page = render_test_report(_ycruncher(earlier=earlier))
    assert "Normal for this PC</strong> (earlier: 18.81 - 20.16 s)" in page
    assert "Last session <b>20.16 s</b>, 4.1% slower" in page
    assert "On this PC before" in page and "Sessions here differ up to 7%" in page


def test_a_run_again_test_is_not_compared():
    earlier = [{"benchmark": "ycruncher_pi_1b", "earlier": [{"mean": 20.0, "created_at": "2026-12-03T16:49:00"}],
                "compare": {"status": "ok"}}]
    export = _ycruncher(earlier=earlier)
    from app import trust
    real = trust.verdict
    trust.verdict = lambda e, n: {"level": "again", "text": "Run again", "reasons": ["other programs"]}
    try:
        page = render_test_report(export)
    finally:
        trust.verdict = real
    assert "Not compared until it is run again" in page and "Last session" not in page.split("Why this result")[0]


def test_a_cpu_test_charts_the_cpu_and_leaves_out_its_idle_graphics_card():
    t = _Test(_ycruncher())
    assert chosen_charts(t) == ["cpu_power", "cpu_temp", "cpu_clock", "cpu_load"]
    page = render_test_report(_ycruncher())
    assert page.count('class="tchart"') == 4 and "Over time (all 3 runs)" in page and "GPU load" not in page
    assert page.count('class="run"') >= 12          # every run on top of each other, in every chart


def test_an_ai_test_on_the_cpu_charts_the_cpu_instead_of_the_idle_graphics_card():
    runs = [_run(i, 40.0, kind="ai", name="llama_benchy", unit="tok/s", gpu_load=0.5) for i in (1, 2, 3)]
    t = _Test(_export(runs, kind="ai", name="llama_benchy", mean=40.0))
    assert chosen_charts(t) == ["ram", "cpu_load", "cpu_power", "cpu_temp", "cpu_clock"]
    busy = [_run(i, 40.0, kind="ai", name="llama_benchy", unit="tok/s", gpu_load=95.0) for i in (1, 2, 3)]
    assert chosen_charts(_Test(_export(busy, kind="ai", name="llama_benchy", mean=40.0)))[:2] == ["gpu_load", "gpu_power"]


def test_the_graphics_driver_settings_are_shown_for_graphics_tests_only():
    cpu = render_test_report(_ycruncher())
    assert "Driver settings changed" not in cpu and "PC and conditions" in cpu and "<details open><summary>PC" in cpu
    gpu = render_test_report(_export([_run(i, 400.0, kind="gpu", name="gravitymark_d3d12", unit="FPS", gpu_load=97.0)
                                      for i in (1, 2, 3)], kind="gpu", name="gravitymark_d3d12", mean=400.0))
    assert "Driver settings changed" in gpu


def test_the_runs_summary_is_shown_in_a_run_of_several_tests_and_the_experts_part_is_folded_last():
    tests = [{"name": "ycruncher_pi_1b", "title": "y-cruncher", "passed": True, "result": "19.33 s", "time": "1 min",
              "seconds": 60, "trust": {"level": "trusted"}, "file": "y.html"},
             {"name": "gravitymark_d3d12", "title": "GravityMark", "passed": True, "result": "424 FPS", "time": "11 min",
              "seconds": 660, "trust": {"level": "again"}, "busy": ["run 1: rustdesk 6%"], "file": "g.html"}]
    page = render_test_report(_ycruncher(run_tests=tests))
    assert page.index("PC and conditions") < page.index("Summary of the run") < page.index("Details for experts")
    assert '<a href="g.html">open its report</a>' in page and "this report" in page and "2 tests" in page
    assert "<details><summary>Details for experts" in page and page.rstrip().endswith("</html>")


def test_nothing_runs_or_loads_and_every_text_is_escaped():
    export = _ycruncher()
    export["session"]["name"] = '<script>https://x src="y"'
    export["runs"][1]["note"] = "<script>"
    export["runs"][2]["status"] = "failed"
    export["runs"][2]["note"] = 'src="http://x"'
    page = render_test_report(export)
    for bad in ("<script", "http://", "https://", "src="):
        assert bad not in page
    assert "@font-face" in page and "data&#58;" not in page and "font/woff2;base64," in page


def test_a_test_with_no_result_says_so():
    page = render_test_report(_export([_run(1, None, status="failed")], mean=None, cv=None))
    assert "No result" in page and "failed" in page
