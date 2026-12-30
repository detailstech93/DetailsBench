"""One test's report in the new layout (plan 4.4): built from fake exports, nothing of this PC read."""

from app.export import export_to_html
from app.test_report import chosen_charts, faster_percent, own_layout, render_test_report, _Test


def _series(values, unit):
    return {"points": [[float(i), v] for i, v in enumerate(values)], "unit": unit}


def _run(i, score, kind="cpu", name="ycruncher_pi_1b", unit="s", warmup=False, power=130.0, heat=0.0, temp=95.0,
         gpu_load=1.0, status="completed", series=True):
    metrics = {"tel_cpu_package_power_avg": {"value": power}, "tel_cpu_temperature_hottest_max": {"value": temp},
               "tel_cpu_at_heat_limit_avg": {"value": heat}, "tel_cpu_at_power_limit_avg": {"value": 0.0},
               "tel_gpu0_load_avg": {"value": gpu_load},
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
    assert own_layout(_export([_run(1, 60.0, kind="game", name="frames_sottr")], name="frames_sottr"))   # games too (2026-12-07)
    assert own_layout(_export([_run(1, 1.0, kind="stress", name="stress_cpu")], name="stress_cpu"))   # and stress
    two = _ycruncher()
    two["runs"] = two["runs"] + [_run(5, 400.0, kind="gpu", name="gravitymark_d3d12")]
    assert not own_layout(two)
    assert "Why this result" in export_to_html(_ycruncher())


def test_a_score_a_run_did_not_give_is_said():
    """ASUS TUF A15, 2026-12-30: DiskSpd's run 1 had no 4K read; the report showed runs 2 to 5 only."""
    runs = [_run(i, 2800.0, kind="storage", name="diskspd", unit="MiB/s") for i in (1, 2, 3)]
    for r in runs:
        r["metrics"]["seq1m_q8t1_write_mib_s"] = {"value": 1500.0, "unit": "MiB/s"}
        if r["run_index"] != 1:
            r["metrics"]["rnd4k_q32t1_read_iops"] = {"value": 100000.0, "unit": "IOPS"}
    page = export_to_html(_export(runs, kind="storage", name="diskspd", mean=2800.0))
    assert "4K read&#58; no result in run 1. Its average is of 2 of 3 runs." in page.replace(": no", "&#58; no")
    assert page.count("no result in run") == 1


def test_faster_is_by_speed_for_times_and_scores():
    assert round(faster_percent(19.33, 20.16, lower=True), 1) == 4.3       # a shorter time: 4.3% faster
    assert round(faster_percent(20.16, 19.33, lower=True), 1) == -4.1
    assert round(faster_percent(430.0, 400.0, lower=False), 1) == 7.5


def test_the_card_the_why_and_the_runs_say_it_short():
    page = render_test_report(_ycruncher())
    assert "✓ Trusted" in page and "3 runs" in page and "nothing else busy" not in page
    assert "19.33" in page and "lower is faster" in page and "Runs differ" in page and "0.3%" in page
    assert "Runs 1-2: no limit" in page and "Run 3: dropped to 119 W, 0.6% slower." in page
    assert "Warm-up <span class=\"mono\">18.87 s</span>, not counted." in page
    assert "Intel Core Ultra 9 275HX" in page                   # (R) and (TM) left out


def test_a_game_on_a_full_card_names_the_memory_and_not_heat():
    """ASUS TUF A15, 2026-12-30: the runs "got hot (73 °C)" while the card's 4 GB were full."""
    runs = [_run(i, fps, kind="game", name="frames_farcry6", unit="FPS", gpu_load=99.8, series=False)
            for i, fps in ((1, 29.5), (2, 38.2), (3, 29.5))]
    for r, watts, heat in zip(runs, (59.4, 66.9, 60.1), (0.07, 0.05, 0.02)):
        for key, value in {"tel_gpu0_power_avg": watts, "tel_gpu0_temperature_max": 74.0, "tel_gpu0_limit_heat_avg": heat,
                           "tel_gpu0_limit_power_avg": 0.05, "tel_gpumem0_dedicated_pct_avg": 99.7,
                           "tel_gpumem0_dedicated_max": 3.86, "tel_gpumem0_dedicated_total_max": 3.87,
                           "tel_gpu0_sm_clock_avg": 1939.0, "tel_gpu0_sm_clock_max": 1942.0}.items():
            r["metrics"][key] = {"value": value}
    page = render_test_report(_export(runs, kind="game", name="frames_farcry6", mean=32.4, cv=15.5)).replace("&#x27;", "'")
    why = page[page.index("Why this result"):][:1500]
    assert "The graphics card's memory was full (3.9 of 3.9 GB). The rest used the PC's slower memory." in why
    assert "its memory was the limit (67 W" in why and "dropped to 59 W, 22.8% slower" in why
    assert "hot (" not in why and "slowed by heat" not in why and "heat limit" not in why.lower()


def test_a_slow_run_is_not_put_down_to_single_seconds_of_heat():
    """Tomb Raider on the ASUS TUF A15, 2026-12-30: the coolest run "got hot" for a mark in 2 % of its seconds."""
    runs = [_run(i, fps, kind="game", name="frames_sottr", unit="FPS", gpu_load=99.0, series=False)
            for i, fps in ((1, 50.0), (2, 49.0), (3, 44.0))]
    for heat, words in ((0.02, "Run 3 (GPU): 12.0% slower, the cause was not seen."),
                        (0.06, "Run 3 (GPU): slowed by heat (6% of the time), 12.0% slower.")):
        for r, watts, temp in zip(runs, (74.0, 74.0, 72.0), (84.0, 84.0, 81.0)):
            for key, value in {"tel_gpu0_power_avg": watts, "tel_gpu0_temperature_max": temp,
                               "tel_gpu0_limit_heat_avg": heat if r is runs[2] else 0.0,
                               "tel_gpu0_limit_power_avg": 0.0}.items():
                r["metrics"][key] = {"value": value}
        page = render_test_report(_export(runs, kind="game", name="frames_sottr", mean=47.7, cv=6.7))
        assert words in page and "got hot" not in page


def test_a_limit_that_was_not_read_is_said_never_taken_as_none():
    # GMKtec G2 Plus, 2026-12-24: "no limit (11 W, hottest 94 °C)" while heat held it and nothing had read that
    for gone, words in ((("heat",), "CPU: no power limit, its heat limit is not read here (130 W"),
                        (("power",), "CPU: no heat limit, its power limit is not read here (130 W"),
                        (("heat", "power"), "CPU: its limits are not read here (130 W")):
        runs = [_run(i, 19.3) for i in (1, 2, 3)]
        for run in runs:
            for limit in gone:
                del run["metrics"][f"tel_cpu_at_{limit}_limit_avg"]
        page = render_test_report(_export(runs))
        assert words in page and ": no limit" not in page


def test_normal_for_this_pc_uses_the_earlier_sessions_range():
    earlier = [{"benchmark": "ycruncher_pi_1b", "earlier": [{"mean": 20.16, "created_at": "2026-12-03T16:49:00"},
                                                           {"mean": 18.81, "created_at": "2026-10-24T21:32:00"},
                                                           {"mean": 19.4, "created_at": "2026-10-20T21:32:00"}],
                "usual": {"word": "too close to call"}, "compare": {"status": "ok"}}]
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
    import re      # owner 2026-12-13: the top line counts the same rows as "PC and conditions" (it said 8 vs 7)
    counts = set(re.findall(r"all (\d+) checks OK", cpu))
    assert len(counts) <= 1
    gpu = render_test_report(_export([_run(i, 400.0, kind="gpu", name="gravitymark_d3d12", unit="FPS", gpu_load=97.0)
                                      for i in (1, 2, 3)], kind="gpu", name="gravitymark_d3d12", mean=400.0))
    assert "Driver settings changed" in gpu


def test_one_test_s_report_leaves_out_the_run_s_other_tests_and_folds_the_experts_part_last():
    page = render_test_report(_ycruncher())          # the run's other tests: the Summary report only (owner 2026-12-03)
    assert "Summary of the run" not in page and page.index("PC and conditions") < page.index("Details for experts")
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


def test_a_game_shows_its_settings_its_lows_and_each_run_s_lows():
    runs = []
    for i, (avg, low1, low01) in enumerate(((100.0, 80.0, 60.0), (102.0, 82.0, 62.0)), 1):
        r = _run(i, avg, kind="game", name="frames_sottr", unit="FPS")
        r["metrics"].update({"low_1pct_fps": {"value": low1}, "low_01pct_fps": {"value": low01}})
        r["note"] = "Settings used: Resolution: 1920x1080, Quality preset: Highest, Ray tracing: Off; Forced: fullscreen"
        runs.append(r)
    page = render_test_report(_export(runs, name="frames_sottr", mean=101.0))
    assert "1920×1080 · Highest" in page and "Ray tracing Off" not in page
    assert "1% low" in page and ">81.0<" in page and ">61.0<" in page          # averages of the two runs
    assert "Lows of each run" in page and ">80.0<" in page and ">62.0<" in page   # each run's own
    assert "Set by the app before the run: fullscreen." in page and 'class="tchart wide"' in page
    assert "Stutter" not in page                                               # a run from before they were counted
    for r, (count, long_ones) in zip(runs, ((22.0, 1.0), (25.0, 0.0))):
        r["metrics"].update({"stutters": {"value": count}, "stutters_long": {"value": long_ones}})
    page = render_test_report(_export(runs, name="frames_sottr", mean=101.0))
    assert "Lows and stutters of each run" in page and "50 ms or longer" in page
    assert ">23.5<" in page and '<td class="n">22</td><td class="n">1</td>' in page
    for bad in ("<script", "http://", "https://", "src="):
        assert bad not in page


def test_a_stress_test_says_its_verdict_and_charts_its_steadiness_as_the_app_judges_it():
    from app.stress.workload import stability
    from app.stress_report import steadiness
    work = [100.0] * 90 + [80.0] * 40 + [100.0] * 470            # 10 minutes, a fall in minute 2
    run = _run(1, 88.0, kind="stress", name="stress_system", unit="%")
    run["series"]["cpu_work"] = {"points": [[float(i), v] for i, v in enumerate(work)], "unit": "% of best second"}
    run["series"]["tel_cpu_load"] = {"points": [[float(i), 98.0] for i in range(0, 600, 3)], "unit": "%"}
    run["metrics"].update({"cpu_stability": {"value": stability(work)}, "cpu_errors": {"value": 0.0},
                           "memory_errors": {"value": 0.0}, "stress_minutes": {"value": 10.0}})
    line, worst = steadiness(work)
    assert round(worst[2], 6) == round(stability(work), 6) and min(v for _, v in line) == worst[2]
    page = render_test_report(_export([run], name="stress_system", mean=88.0, cv=None))
    assert '<p class="verdict care">Speed dropped</p>' in page and "this is not a fault" in page
    assert "CPU steadiness" in page and "CPU work" in page and "RAM" in page
    assert "why it slowed is not known" in page                 # no clock was read
    # owner's Raspberry Pi 5, 2026-12-23: its one clock held at 2400 MHz through the fall
    run["series"].pop("tel_cpu_core_clock_avg", None)
    for low, words in ((2400.0, "its clock did not fall (2.40 and 2.40 GHz)"), (1500.0, "its clock fell with it, 2.40 to")):
        run["series"]["tel_cpu_clock_avg"] = {"unit": "MHz", "points": [
            [float(i), low if 90 <= i < 130 else 2400.0] for i in range(0, 600, 3)]}
        held = render_test_report(_export([run], name="stress_system", mean=88.0, cv=None))
        assert words in held and ">Clock</span>" in held
    run["metrics"]["cpu_errors"]["value"] = 1.0
    assert '<p class="verdict bad">Not stable</p>' in render_test_report(_export([run], name="stress_system", mean=88.0, cv=None))
    assert "steady needs 97 %" in page and "not measured in this run (no smart plug set)" in page
    assert "10 minutes · High performance" in page      # the plan at the top, as other reports (2026-12-14)
    for bad in ("<script", "http://", "https://", "src="):
        assert bad not in page


def test_a_memory_stress_test_passes_by_its_wrong_words():
    run = _run(1, 71.0, kind="stress", name="stress_memory", unit="GB/s")
    run["metrics"].update({"memory_errors": {"value": 0.0}, "memory_gb": {"value": 69.3},
                           "memory_passes": {"value": 299.0}, "memory_gbps": {"value": 71.0},
                           "memory_share": {"value": 72.6}, "stress_minutes": {"value": 10.0}})
    page = render_test_report(_export([run], name="stress_memory", mean=71.0, cv=None))
    assert ">PASS<" in page and "0 wrong words in 299 full passes of 69.3 GB." in page


def test_an_ai_report_has_its_own_numbers_and_settings():
    note = "Model: qwen; Quantization: Q4_K_M; Context: 4096; pp/tg: 512/128; Speculative: MTP off"
    runs = [dict(_run(i, 33.0, kind="ai", name="llama_benchy", unit="tok/s"), note=note) for i in (1, 2, 3)]
    ex = _export(runs, kind="ai", name="llama_benchy", mean=33.0)
    ex["metric_summaries"] = {"llama_benchy": {"pp_tok_s@d0_c1": {"mean": 927.0}, "tg_tok_s@d0_c1": {"mean": 33.0},
                                               "e2e_ttft_ms@d0_c1": {"mean": 485.0}}}
    page = render_test_report(ex)
    for text in ("The AI test", "Prompt processing · tok/s", "927", "Time to first token · s", "0.48",
                 "Generated tokens (tg)", "128", "Context depth (tokens)", "Concurrency (requests at once)",
                 "Speculative decoding (MTP)", "MTP off", "Q4_K_M"):
        assert text in page, text


def test_all_measurements_lists_each_run():
    runs = []
    for i, tg in ((1, 33.4), (2, 37.1)):
        r = _run(i, tg, kind="ai", name="llama_benchy", unit="tok/s")
        r["metrics"].update({"tg_tok_s@d0_c1": {"value": tg}, "pp_tok_s@d0_c1": {"value": 900.0 + i}})
        runs.append(r)
    ex = _export(runs, kind="ai", name="llama_benchy", mean=35.25)
    ex["metric_summaries"] = {"llama_benchy": {"tg_tok_s@d0_c1": {"mean": 35.25}, "pp_tok_s@d0_c1": {"mean": 901.5}}}
    page = render_test_report(ex)
    assert "Each run · 1 request at once, context depth 0 tokens" in page
    assert "<td>Run 1</td>" in page and "33.4" in page and "37.1" in page and "Average of the runs" in page


def test_an_ai_test_charts_vram_and_both_powers():
    runs = []
    for i in (1, 2, 3):
        r = _run(i, 33.0, kind="ai", name="llama_benchy", unit="tok/s", gpu_load=95.0)
        r["series"].update({"tel_gpu_model_dedicated": _series([15.0] * 10, "GiB"),
                            "tel_gpu0_vram_used": _series([16.0] * 10, "GiB")})
        runs.append(r)
    got = chosen_charts(_Test(_export(runs, kind="ai", name="llama_benchy", mean=33.0)))
    assert {"gpu_power", "cpu_power", "model_mem", "gpu_mem"} <= set(got)


def test_on_this_pc_before_is_shown_also_the_first_time():
    page = render_test_report(_ycruncher())
    assert "On this PC before" in page and "first time here" in page


def test_an_ai_test_charts_the_shared_gpu_memory_only_when_the_model_spilled_into_it():
    """Owner 2026-12-14: Qwen4 35B had 10.5 GiB in the PC's memory and the report showed no shared chart."""
    def runs(shared):
        out = [_run(i, 33.0, kind="ai", name="llama_benchy", unit="tok/s", gpu_load=95.0) for i in (1, 2, 3)]
        for r in out:
            r["series"]["tel_gpu_model_shared"] = _series([shared] * 10, "GiB")
        return out
    spilled = chosen_charts(_Test(_export(runs(10.5), kind="ai", name="llama_benchy", mean=33.0)))
    assert "shared_mem" in spilled and len(spilled) <= 8
    assert "shared_mem" not in chosen_charts(_Test(_export(runs(0.0), kind="ai", name="llama_benchy", mean=33.0)))


def test_an_ai_test_says_when_the_model_did_not_fit_on_the_card():
    runs = [_run(i, 33.0, kind="ai", name="llama_benchy", unit="tok/s", gpu_load=12.0) for i in (1, 2, 3)]
    split = {"tel_gpu_model_dedicated_max": {"mean": 11.42}, "tel_gpu_model_shared_max": {"mean": 10.48}}
    page = render_test_report(_export(runs, kind="ai", name="llama_benchy", mean=33.0,
                                      metric_summaries={"llama_benchy": split}))
    assert "All on the graphics card?" in page and "it did not fit" in page
    split["tel_gpu_model_shared_max"]["mean"] = 0.79
    page = render_test_report(_export(runs, kind="ai", name="llama_benchy", mean=33.0,
                                      metric_summaries={"llama_benchy": split}))
    assert "All on the graphics card?" not in page


def test_a_chart_of_values_from_zero_never_shows_a_negative_axis():
    """Owner 2026-12-14: the VRAM chart's axis started at -0.2 GiB (the model loads from 0)."""
    runs = [_run(i, 33.0, kind="ai", name="llama_benchy", unit="tok/s", gpu_load=95.0) for i in (1, 2, 3)]
    for r in runs:
        r["series"]["tel_gpu0_vram_used"] = _series([0.0, 0.0, 6.0, 13.0, 13.0, 13.0, 13.0, 13.0, 13.0, 13.0], "GiB")
    page = render_test_report(_export(runs, kind="ai", name="llama_benchy", mean=33.0))
    part = page[page.index('aria-label="GPU memory used (VRAM)"'):]
    part = part[:part.index("</svg>")]
    import re
    axis = re.findall(r'class="ax" text-anchor="end">([^<]*)<', part)
    assert axis and axis[0] == "0.0" and not any(a.startswith("-") for a in axis)


def test_graphics_that_work_in_the_ram_show_the_shared_memory_not_a_vram_of_zero():
    """Owner 2026-12-29: the Radxa Dragon Q8B's reports said "GPU memory used (VRAM) 0.0 GiB"."""
    def page(vram, shared, kind="gpu", name="vkmark"):
        runs = [_run(i, 800.0, kind=kind, name=name, unit="points", gpu_load=95.0) for i in (1, 2, 3)]
        for r in runs:
            r["series"].pop("tel_gpu0_vram_used", None)
            r["series"].update({"tel_gpumem0_dedicated": _series([vram] * 10, "GiB"),
                                "tel_gpumem0_shared": _series([shared] * 10, "GiB")})
        return render_test_report(_export(runs, kind=kind, name=name, mean=800.0))
    own, ram = 'aria-label="GPU memory used (VRAM)"', 'aria-label="Shared GPU memory (in the RAM)"'
    for kind, name in (("gpu", "vkmark"), ("ai", "llama_benchy")):
        integrated = page(0.0, 1.6, kind, name)
        assert own not in integrated and integrated.count(ram) == 1
    card = page(6.0, 0.4)
    assert own in card and ram not in card              # a card with memory of its own: as before


def test_how_it_ran_says_the_runs_there_were():
    """G2 Plus, 2026-12-29: Geekbench leaves the warm-up out, its report said "3 + 1 warm-up"."""
    from app.test_report import render_test_report
    planned = {"run_settings": {"repetitions": 3, "warmup_runs": 1}}
    def said(runs, title="y-cruncher (Pi)", version="0.8.7"):
        export = _export(runs)
        export["manifest"].update(planned, benchmarks=[{"name": "ycruncher_pi_1b", "display_name": title,
                                                        "version": version}])
        return render_test_report(export)
    three = [_run(i, 19.3) for i in (1, 2, 3)]
    assert "3 + 0 warm-up" in said(three)
    assert "3 + 1 warm-up" in said([_run(0, 19.5, warmup=True)] + three)
    assert "4 + 0 warm-up" in said(three + [_run(4, 19.3)])                  # one was added by "Run again"
    assert "3 + 0 warm-up" in said(three + [dict(_run(3, 19.3), id=99)])     # a second try is the same run
    html = said(three, "Geekbench 7 (GPU, OpenCL)", "7")
    assert "Geekbench 7 7" not in html and "y-cruncher 0.8.7" in said(three)
