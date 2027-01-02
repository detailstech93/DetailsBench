"""Owner's plan 4.1 (2026-12-03): the expected time before a run, from this PC's past runs of each test."""
from app.automation.plan_text import expected_text, expected_total, plan_overview, short_time
from app.catalog import minutes_text, run_minutes
from app.database import Database


def test_typical_run_seconds_from_this_pcs_last_runs(tmp_path):
    db = Database(str(tmp_path / "t.db"))
    sid = db.create_session("s")
    for seconds in (100, 110, 300, 120):                       # median of the last runs
        db.create_result(sid, "7zip", "cpu", 1.0, duration_seconds=seconds)
    db.create_result(sid, "7zip", "cpu", status="failed", duration_seconds=5)        # a failed run: not counted
    db.create_result(sid, "typed", "cpu", 1.0, is_manual=True, duration_seconds=9)    # typed: no time
    for seconds in (60, 70):
        db.create_result(sid, "few", "gpu", 1.0, duration_seconds=seconds)            # under 3 runs: none
    assert db.typical_run_seconds() == {"7zip": 115.0}
    assert db.typical_run_seconds(last=2) == {}                 # only 2 kept, under 3


def test_this_pc_first_then_the_catalog_marked_rough():
    typical = {"7zip": 240.0, "stress_cpu": 999.0}
    assert run_minutes("7zip", "cpu", 10.0, typical) == (4.0, "this PC")
    assert run_minutes("ycruncher", "cpu", 10.0, typical) == (10.0, "rough")
    assert run_minutes("stress_cpu", "stress", 10.0, typical) == (10.0, "rough")      # stress: the minutes chosen
    assert run_minutes("x", "cpu", None, None) == (None, "")
    assert minutes_text(4.0, "this PC") == "~4 min" and minutes_text(0.5, "this PC") == "~30 s"
    assert minutes_text(25, "rough") == "~25 min (rough)" and minutes_text(None, "") == ""


def test_the_plans_expected_time():
    total = expected_total([(120, 4, "this PC"), (600, 1, "set"), (None, 4, "")], 30)
    assert total == {"seconds": 120 * 4 + 600 + 30 * 8, "unknown": 1, "rough": False, "this_pc": True,
                     "known": True, "rest": 0, "between": 0}
    assert expected_text(total) == ("Expected: about 22 min (this PC's past runs; 1 test(s) without a time not "
                                    "counted; cooling waits and extra runs for uneven scores not counted)")
    with_rest = expected_total([(120, 4, "this PC")], 30, rest_seconds=30)
    assert with_rest["seconds"] == 120 * 4 + 30 * 3 + 30
    assert "with the 30 s rest check" in expected_text(with_rest)
    assert expected_text(expected_total([(None, 4, "")], 30)).startswith("Expected: unknown")
    assert "some rough" in expected_text(expected_total([(60, 1, "rough")], 0))
    assert short_time(total) == "about 22 min, plus 1 test with no known time"
    assert short_time(expected_total([(None, 4, "")], 30)) == "time not known yet"
    info = plan_overview([{"display_name": "7-Zip", "command": "7z b", "warmup_runs": 1, "repetitions": 3,
                           "timeout_seconds": 600, "expected_seconds": 60, "time_source": "this PC"}], 10)
    assert info["expected_seconds"] == 4 * 60 + 3 * 10
    assert "Expected: about 4 min 30 s (this PC's past runs;" in info["text"]
    assert "at most" in info["text"]


def test_the_rests_before_the_processor_tests_are_in_the_expected_time():
    total = expected_total([(60, 1, "this PC"), (60, 1, "this PC")], 0, between_seconds=120)
    assert total["seconds"] == 240 and "2 min of rest before the processor tests" in expected_text(total)
