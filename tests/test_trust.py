"""Plan 4.2 (2026-12-03): one trust line per test, joined from the checks the app already makes."""
from app.trust import AGAIN, CARE, NONE, TRUSTED, session_text, short, verdict


def run(i, score=10.0, warm=False, status="completed", kind="cpu", name="t", note="", heat=None, manual=False):
    metrics = {"tel_cpu_at_heat_limit_avg": {"value": heat}} if heat is not None else {}
    return {"benchmark_name": name, "benchmark_type": kind, "run_index": i, "is_warmup": warm, "status": status,
            "score": score if status == "completed" else None, "note": note, "metrics": metrics,
            "is_manual": manual}


def export(runs, cv=1.0, items=(), name="t"):
    return {"runs": runs, "summaries": {name: {"stats": {"cv_percent": cv}}},
            "manifest": {"conditions": {"items": list(items)}}}


def test_trusted_and_each_reason_for_care():
    good = [run(0, warm=True), run(1), run(2), run(3)]
    assert verdict(export(good), "t") == {"level": TRUSTED, "text": "Trusted", "reasons": []}
    assert verdict(export(good, cv=4.2), "t")["text"] == "Use with care: runs differ 4.2%"
    assert verdict(export(good[:2]), "t")["text"] == "Use with care: 1 run only"
    failed = good + [run(4, status="failed")]
    assert "1 run(s) failed" in verdict(export(failed), "t")["text"]
    assert verdict(export(good + [run(4, status="cancelled")]), "t")["level"] == TRUSTED    # Stop is no failure
    hot = good[:3] + [run(3, heat=0.2)]
    assert verdict(export(hot), "t")["text"] == "Use with care: CPU slowed by heat"
    rest = [{"name": "Other programs at rest", "ok": False}, {"name": "Power plan", "ok": True}]
    v = verdict(export(good, cv=5.0, items=rest), "t")
    assert v["level"] == CARE and v["text"] == "Use with care: runs differ 5.0%; before the run: Other programs at rest"
    many = verdict(export([run(1, heat=0.5, manual=True)], cv=9.0, items=rest), "t")
    assert many["text"].endswith("and 2 more") and len(many["reasons"]) == 5


def test_typed_scores_are_trusted_only_when_watched_and_typed_twice():
    """Owner 2026-12-25: Geekbench AI, run and watched by the app, was "Use with care" only for being typed."""
    def typed(note, busy=1.0):
        return [dict(run(i, manual=True, note=note), metrics={} if busy is None else {"tel_cpu_other_avg": {"value": busy}})
                for i in (1, 2, 3)]
    twice = "typed twice; typed from https://browser.geekbench.com/ai/v1/1"
    assert verdict(export(typed(twice)), "t") == {"level": TRUSTED, "text": "Trusted", "reasons": []}
    assert verdict(export(typed(twice, None)), "t")["text"] == "Use with care: typed score, not watched by the app"
    assert verdict(export(typed("typed from https://x")), "t")["text"] == "Use with care: typed score, typed once only"
    assert verdict(export(typed(twice), cv=4.2), "t")["level"] == CARE       # every other rule still counts
    hot = typed(twice)
    hot[1]["metrics"]["tel_cpu_at_heat_limit_avg"] = {"value": 0.4}
    assert verdict(export(hot), "t")["text"] == "Use with care: CPU slowed by heat"


def test_power_limit_is_information_and_cinebench_runs_once():
    capped = [dict(r, metrics={"tel_cpu_at_power_limit_avg": {"value": 1.0}}) for r in (run(1), run(2), run(3))]
    assert verdict(export(capped), "t")["level"] == TRUSTED                  # how the PC is built: not a reason
    once = [run(1, name="cinebench_2026")]
    assert verdict(export(once, name="cinebench_2026"), "cinebench_2026")["level"] == TRUSTED


def test_no_result_stress_and_run_again():
    assert verdict(export([run(1, status="failed")]), "t")["level"] == NONE
    stress = [run(1, kind="stress", note="Stress: 10 min; CPU NOT stable: stability 85 %, 0 wrong answers")]
    # a run from before 2026-12-23: its note said NOT stable for a fall too, and no answer was wrong
    assert verdict(export(stress), "t") == {"level": CARE, "text": "Speed not steady", "reasons": ["speed not steady"]}
    for note in ("Stress: 10 min; CPU NOT stable: stability 99 %, 10 wrong answers",
                 "Stress: 10 min; CPU stable: stability 99 %, 0 wrong answers; 5.0 GB of RAM checked; MEMORY FAIL: 20 "
                 "wrong words, 9.0 GB/s", "Stress: 1 min; CPU NOT stable: stability 90 %, 3 wrong answers"):
        assert verdict(export([run(1, kind="stress", note=note)]), "t")["text"] == "NOT stable"
    ok = [run(1, kind="stress", note="Stress: 10 min; GPU stable: stability 99 %, 0 wrong answers")]
    assert verdict(export(ok), "t")["text"] == "Stable"
    busy = [dict(r, metrics={"tel_cpu_driver_avg": {"value": 3.0}, "tel_cpu_driver_core_avg": {"value": 2.0}})
            for r in (run(1), run(2), run(3))]
    e = export(busy)
    e["manifest"]["conditions"]["driver_cpu_idle"] = 0.3
    v = verdict(e, "t")
    assert v["level"] == AGAIN and v["text"].startswith("Run again: other programs were using")
    assert session_text(e).startswith("t: Run again")
    assert session_text(export([run(1), run(2), run(3)])) == ""


def test_a_busy_rest_is_forgiven_when_the_runs_were_measured_quiet():
    # owner 2026-12-13 (StarLite): Firefox open in the rest check, closed from the warm-up on; the runs read 0.4 %
    rest = [{"name": "Other programs at rest", "ok": False}]
    quiet = [dict(run(i), metrics={"tel_cpu_other_avg": {"value": 0.4}}) for i in (1, 2, 3)]
    assert verdict(export(quiet, items=rest), "t")["level"] == TRUSTED
    unmeasured = [run(1), run(2), run(3)]                       # no reading during the runs: the rest row counts
    assert verdict(export(unmeasured, items=rest), "t")["text"] == "Use with care: before the run: Other programs at rest"


def test_battery_or_charger_is_said_never_judged_and_a_change_between_runs_is():
    """Owner 2026-12-13: forgot the charger for part of a line; the top says which, no right or wrong."""
    from app.trust import power

    def on(i, share):
        return dict(run(i), metrics={"tel_on_battery_avg": {"value": share}})
    start = [{"name": "Power", "value": "on battery (87%)", "ok": False}]
    battery = export([on(1, 100), on(2, 100), on(3, 100)], items=start)
    assert power(battery, "t") == {"source": "battery", "mode": None, "text": "On battery"}
    assert verdict(battery, "t")["level"] == TRUSTED
    charger = export([on(1, 0), on(2, 0), on(3, 0)], items=start)                 # plugged in after the start check
    assert power(charger, "t")["text"] == "On charger" and verdict(charger, "t")["level"] == TRUSTED
    mixed = export([on(1, 100), on(2, 40), on(3, 0)], items=start)
    assert power(mixed, "t")["text"] == "Power changed: battery in runs 1, 2, charger in the rest"
    assert verdict(mixed, "t")["text"] == "Use with care: power changed between runs"
    assert power(export([run(1)], items=start), "t")["text"] == "On battery (at the start)"   # older runs
    assert power(export([run(1)]), "t") == {"source": None, "mode": None, "text": ""}                         # a desktop


def test_the_power_mode_is_said_and_a_change_is_use_with_care():
    from app.trust import power

    def on(i, share, low, high=None):
        high = low if high is None else high
        return dict(run(i), metrics={"tel_on_battery_avg": {"value": share}, "tel_power_mode_min": {"value": low},
                                     "tel_power_mode_max": {"value": high}, "tel_power_mode_avg": {"value": low}})
    same = export([on(1, 100, 3.0), on(2, 100, 3.0), on(3, 100, 3.0)])
    assert power(same, "t")["text"] == "On battery · Best performance" and verdict(same, "t")["level"] == TRUSTED
    moved = export([on(1, 0, 2.0), on(2, 0, 2.0, 3.0), on(3, 0, 3.0)])
    assert power(moved, "t")["text"] == "On charger · power mode changed"
    assert verdict(moved, "t")["text"] == "Use with care: power mode changed"


def test_power_html_colors_source_and_mode():
    from app.trust import power_html
    out = power_html("On battery · Best performance")
    assert '<b style="color:#dc2626">On battery</b>' in out and '<b style="color:#7c3aed">Best performance</b>' in out
    mixed = power_html("Power changed: battery in runs 1, 2, charger in the rest · Power saving")
    assert '#dc2626">battery<' in mixed and '#16a34a">charger<' in mixed and '#d97706">Power saving<' in mixed
    assert power_html("Balanced performance") == '<b style="color:#2563eb">Balanced performance</b>'
    assert power_html("a < b") == "a &lt; b"


def test_a_game_held_by_a_frame_limit_is_said():
    """Owner 2026-12-22: God of War stood at 160 FPS for 7 minutes and the report said "GPU: at its power limit"."""
    from app.test_report import render_test_report

    def game(i, fps, load=80):
        return dict(run(i, score=160.0, kind="game"), unit="FPS", series={"fps": {"unit": "FPS", "points": [
            [s + 1, v] for s, v in enumerate(fps)]}}, metrics={
                "tel_gpu0_load_avg": {"value": load}, "tel_gpu0_power_avg": {"value": 166.0, "unit": "W"},
                "tel_gpu0_limit_power_avg": {"value": 1.0}})
    flat = [160.0, 159.9, 160.1] * 19 + [158.2, 158.0]
    held = export([game(i, flat) for i in (1, 2, 3)])
    assert verdict(held, "t")["text"] == "Use with care: a frame limit held it at 160 FPS"
    page = render_test_report(held)
    assert "The FPS stayed at 160 in every run" in page and "GPU: not the limit here (166 W)" in page
    doom = [198.0, 196.3, 199.8, 197.1] * 15 + [189.0, 202.0]      # s221: held near 200, less even
    assert verdict(export([game(i, doom, load=22) for i in (1, 2)]), "t")["text"].startswith(
        "Use with care: a frame limit held it at 198 FPS")
    moving = [160.0 + (s % 9 - 4) for s in range(59)]              # a game's own benchmark
    for other in ([game(i, moving) for i in (1, 2, 3)],
                  [game(i, flat, load=99) for i in (1, 2, 3)],      # a still scene on a full card
                  [game(1, flat), game(2, flat), game(3, moving)]):
        e = export(other)
        assert verdict(e, "t")["level"] == TRUSTED
        page = render_test_report(e)
        assert "frame limit" not in page and "GPU: at its power limit (166 W)" in page


def test_a_new_session_is_judged_by_how_sure_its_average_is_an_old_one_by_its_spread():
    """Vault plan 2026-12-25: 3 runs pass up to 2.0 % spread, 4 up to 3.1 %, 5 up to 4.0 %."""
    def said(n, cv, new=True):
        e = export([run(i) for i in range(1, n + 1)], cv=cv)
        if new:
            e["manifest"]["trust_rule"] = "average"
        return verdict(e, "t")["text"]
    assert [said(3, 2.0), said(4, 3.1), said(5, 4.0)] == ["Trusted"] * 3
    assert said(3, 2.5) == "Use with care: average known only to ±6.2%"
    assert said(5, 4.5) == "Use with care: average known only to ±5.6%"
    assert said(3, 2.5, new=False) == "Trusted" and said(5, 3.5, new=False) == "Use with care: runs differ 3.5%"
    assert said(2, 0.1) == "Use with care: 2 runs only"


def test_the_runs_tile_shows_the_rule_its_session_was_judged_by():
    from app.test_report import _spread_tile
    assert "±1.2%" in _spread_tile(0.5, 3, True) and "OK up to ±5%" in _spread_tile(0.5, 3, True)
    assert "over ±5%" in _spread_tile(7.2, 3, True) and "OK up to" not in _spread_tile(0.5, 2, True)
    assert "OK up to 3%" in _spread_tile(0.5, 3, False)


def test_a_hot_cpu_counts_in_a_graphics_test_only_when_the_score_fell():
    def said(scores, gpu=0.0, kind="gpu", unit="points"):
        runs = [run(i, score=s, warm=i == 0, kind=kind, heat=0.9) for i, s in enumerate(scores)]
        for r in runs:
            r["unit"] = unit
            if gpu is not None:
                r["metrics"]["tel_gpu0_limit_heat_avg"] = {"value": gpu}
        return verdict(export(runs), "t")["text"]
    hot = "Use with care: CPU slowed by heat"
    assert said([7300, 7309, 7304, 7306]) == "Trusted"                      # GMKtec G2 Plus vkmark, 2026-12-25
    assert said([29.9, 32.0, 32.1, 32.2]) == "Trusted"                      # a slow warm-up is no fall
    assert said([100, 96, 96, 96]) == hot                                   # even runs, all below the warm-up
    assert said([100, 100, 99, 96.5]) == hot
    assert said([10, 10, 10, 10.4], unit="s") == hot and said([10.4, 10, 10, 10], unit="s") == "Trusted"
    assert said([100, 100, 100, 100], gpu=None) == hot                      # the card's own heat not read: as before
    assert said([100, 100, 100, 100], gpu=0.2) == "Use with care: graphics card slowed by heat"
    assert "CPU slowed by heat" in said([100, 100, 100])                    # 2 counted runs show nothing
    assert said([100, 100, 100, 100], kind="cpu") == hot
    assert "CPU slowed by heat" in said([100, 100, 100, 100], kind="ai")


def test_a_test_that_ended_in_its_warm_up_says_why():
    why = "LM Studio's engine crashed while running a model; it is not run again"
    v = verdict(export([run(0, warm=True, status="failed", note=why)]), "t")
    assert v["text"] == "No result: the warm-up failed: LM Studio's engine crashed while running a model"
    both = [run(0, warm=True, status="failed", note=why), run(1, status="failed", note=why)]
    assert verdict(export(both), "t")["text"] == "No result: no measured run completed"      # run 1 says it below


def test_a_blender_scene_bigger_than_the_card_is_the_first_reason():
    """ASUS TUF A15, 2026-12-29: Junkshop on a 4 GB card. An integrated GPU works in the PC's memory anyway."""
    def runs(device, has, need):
        note = f"Blender: 5.2.0; Device: {device} (OPTIX); Scenes: monster, junkshop"
        return [dict(run(i, kind="gpu", note=note), metrics={
            "peak_memory_mb@junkshop": {"value": need}, "peak_memory_mb@monster": {"value": 958.0},
            "tel_gpu0_vram_total_max": {"value": has}}) for i in (1, 2, 3)]
    rtx = "NVIDIA GeForce RTX 3050 Ti Laptop GPU"
    said = "Junkshop needs 4.4 GB, the card has 4 GB"
    assert verdict(export(runs(rtx, 4.0, 4483.0), cv=5.5), "t")["text"] == f"Use with care: {said}; runs differ 5.5%"
    assert verdict(export(runs(rtx, 4.0, 4483.0)), "t")["reasons"] == [said]
    assert verdict(export(runs(rtx, 23.9, 4821.0)), "t")["level"] == TRUSTED
    assert verdict(export(runs("AMD Radeon(TM) 780M Graphics", 4.0, 4483.0)), "t")["level"] == TRUSTED
    assert verdict(export(runs("AMD Radeon RX 6500 XT", 4.0, 4483.0)), "t")["level"] == CARE


def test_a_game_held_back_by_a_full_card_says_so_and_not_heat():
    """ASUS TUF A15 (4 GB), 2026-12-30: Far Cry 6 with ray tracing was put down to heat at 73 °C; without it, hotter,
    it was at its power limit. The numbers are that card's."""
    def runs(full, cap, watts, clock=1939.0, heat=0.07, **other):
        values = {"tel_gpumem0_dedicated_pct_avg": full, "tel_gpu0_load_avg": 99.8, "tel_gpu0_limit_power_avg": cap,
                  "tel_gpumem0_dedicated_total_max": 3.87, "tel_gpumem0_dedicated_max": 3.86, "tel_gpu0_power_avg": watts,
                  "tel_gpu0_limit_heat_avg": heat, "tel_gpu0_temperature_max": 74.0, "tel_gpu0_sm_clock_avg": clock,
                  "tel_gpu0_sm_clock_max": 1942.0, **other}
        return [dict(run(i, kind="game"), metrics={k: {"value": v} for k, v in values.items() if v is not None})
                for i in (1, 2, 3)]
    said = "the graphics card's memory was full (3.9 of 3.9 GB)"
    assert verdict(export(runs(99.7, 0.05, 59.0), cv=15.5), "t")["reasons"] == [said, "runs differ 15.5%"]
    assert short(said) == "Not enough VRAM"
    hot = "graphics card slowed by heat"
    assert verdict(export(runs(99.7, 0.05, 59.0, clock=1500.0), cv=15.5), "t")["reasons"] == [
        said, "runs differ 15.5%", hot]                                                     # heat too: the clock fell
    assert verdict(export(runs(99.7, 0.05, 59.0)), "t")["level"] == TRUSTED     # even runs: what this card gives
    assert verdict(export(runs(97.3, 1.0, 85.0, heat=0.0)), "t")["level"] == TRUSTED         # nearly full, at its power limit
    assert verdict(export(runs(99.7, 1.0, 85.0, heat=0.0)), "t")["level"] == TRUSTED
    assert verdict(export(runs(99.7, None, 59.0, heat=0.0)), "t")["level"] == TRUSTED        # its limit is not read: not known
    assert verdict(export(runs(99.7, 0.05, 59.0, heat=0.0, tel_gpumem0_dedicated_total_max=0.5)), "t")["level"] == TRUSTED
    assert verdict(export(runs(97.3, 0.8, 75.0)), "t")["reasons"] == [hot]                   # as before


def test_a_game_with_much_of_itself_in_the_ram_names_the_memory_only_when_its_runs_differ():
    """Owner 2026-12-30, Tomb Raider with ray tracing on a 4 GB card: 89 % full, the rest in the PC's RAM."""
    def runs(ram, cap=0.3):
        values = {"tel_gpumem0_dedicated_pct_avg": 89.0, "tel_gpu0_load_avg": 98.0, "tel_gpu0_limit_power_avg": cap,
                  "tel_gpumem0_dedicated_total_max": 4.0, "tel_gpumem0_dedicated_max": 3.7, "tel_gpumem0_shared_avg": ram}
        return [dict(run(i, kind="game"), metrics={k: {"value": v} for k, v in values.items()}) for i in (1, 2, 3)]
    said = "the game needs more than the graphics card's memory (3.4 GB of it was in the PC's RAM)"
    assert verdict(export(runs(3.4), cv=6.0), "t")["reasons"] == [said, "runs differ 6.0%"]
    assert short(said) == "Not enough VRAM"
    assert verdict(export(runs(3.4), cv=2.0), "t")["level"] == TRUSTED
    assert verdict(export(runs(2.0), cv=6.0), "t")["reasons"] == ["runs differ 6.0%"]
    assert verdict(export(runs(3.4, cap=0.7), cv=6.0), "t")["reasons"] == ["runs differ 6.0%"]     # at its power limit


def test_the_library_says_it_on_the_total_and_that_scene_only():
    from app.library.scores import _trust
    r = {"trust": "Use with care: x", "trust_rule": "2026-12-25", "trust_reasons": [
        "Junkshop needs 4.4 GB, the card has 4 GB", "Junkshop: average known only to ±6.8%"]}
    big = "Use with care: Junkshop needs 4.4 GB, the card has 4 GB"
    assert _trust(r, 5, 1.5, 1.5) == big
    assert _trust(r, 5, 5.5, 5.5, "Junkshop") == big + "; average known only to ±6.8%"
    assert _trust(r, 5, 0.3, 0.3, "Classroom") == "Trusted"
    few = {**r, "trust_reasons": ["4K read: 2 of 5 runs gave it"]}
    assert _trust(few, 2, 0.3, 0.3, "4K read") == "Use with care: 4K read: 2 of 5 runs gave it"
    assert _trust(few, 5, 0.3, 0.3, "4K write") == "Trusted"


def test_a_verdict_is_shown_in_a_few_words_old_results_too():
    """Owner 2026-12-29. What is stored stays the full line."""
    from app.trust import short_reasons, shown
    for full, words in {
            "Use with care: Junkshop needs 4.4 GB, the card has 4 GB; Junkshop: average known only to ±6.8%":
                "Use with care: Junkshop: Not enough VRAM, uneven runs ±6.8%",
            "Use with care: average known only to ±6.8%": "Use with care: Uneven runs ±6.8%",
            "Use with care: runs differ 4.2%; 1 run(s) failed": "Use with care: Uneven runs 4.2%; 1 run failed",
            "Run again: other programs were using the CPU; CPU slowed by heat; and 2 more":
                "Run again: other programs were using the CPU; CPU heat limit; and 2 more",
            "Use with care: a frame limit held it at 160 FPS": "Use with care: FPS limit",
            "Use with care: the CPU was 9% busy, not at rest": "Use with care: CPU 9% busy",
            "Use with care: before the run: Start temperature; before the run: Cooling wait; power mode changed":
                "Use with care: Warm start; Power mode changed",
            "No result: the warm-up failed: it crashed: badly": "No result: Warm-up failed",
            "No result: Skipped by the user after 2 of 3 runs": "No result: Skipped",
            "Use with care: before the run: Power; typed score": "Use with care: On battery; Typed",
            "Speed not steady": "Speed dropped", "NOT stable": "Not stable", "Trusted": "Trusted", "": ""}.items():
        assert shown(full) == words
    assert shown(None) == "" and short_reasons(["a", "b", "c", "d"]) == ["a", "b", "c", "and 1 more"]


def test_every_reason_the_verdict_gives_has_short_words_and_its_details():
    from app.test_report import _details, _Test
    rest = [{"name": n, "ok": False, "value": "v"} for n in ("Background load", "Drivers at rest", "Power plan",
            "Start temperature", "BC-250 GPU governor", "KDE input permission")]
    e = export([run(1, heat=0.5, manual=True), run(2, status="failed", note="it broke; more")], items=rest)
    reasons = verdict(e, "t")["reasons"]
    assert [r for r in reasons if short(r) == r] == ["1 run only"]
    lines = _details(_Test(dict(e, session={"id": 1})))
    assert "3 runs are needed." in lines and "Run 2 failed: it broke." in lines and "Power plan: v." in lines


def test_a_score_only_two_runs_gave_is_not_trusted():
    """Owner 2026-12-30: how sure its average is, is not known under 3 values, and nothing said so."""
    from app.trust import shown
    def runs(gave):
        return [dict(run(i, kind="storage"), metrics={"seq1m_q8t1_write_mib_s": {"value": 1500.0, "unit": "MiB/s"}, **(
            {"rnd4k_q32t1_read_iops": {"value": 90000.0, "unit": "IOPS"}} if i <= gave else {})}) for i in (1, 2, 3)]
    def said(gave):
        e = export(runs(gave))
        for r in e["runs"]:
            r["benchmark_name"] = "diskspd"
        e["summaries"] = {"diskspd": e["summaries"]["t"]}
        return verdict(e, "diskspd")["text"]
    assert said(3) == "Trusted"
    assert said(2) == "Use with care: 4K read: 2 of 3 runs gave it"
    assert shown(said(2)) == "Use with care: 4K read: Only 2 results"
