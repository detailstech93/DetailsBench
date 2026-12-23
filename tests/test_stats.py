"""Tests for app/stats.py (pure) plus one integration with Database.get_runs."""

"""Tests for app.stats."""

from app.stats import compute_stats, summarize_runs


def test_compute_stats_three_values():
    stats = compute_stats([100, 110, 90])

    assert stats["count"] == 3
    assert stats["mean"] == 100.0
    assert stats["median"] == 100.0
    assert stats["min"] == 90.0
    assert stats["max"] == 110.0
    assert stats["stdev"] == 10.0
    assert stats["cv_percent"] == 10.0


def test_compute_stats_single_value():
    stats = compute_stats([42])

    assert stats["count"] == 1
    assert stats["mean"] == 42.0
    assert stats["median"] == 42.0
    assert stats["min"] == 42.0
    assert stats["max"] == 42.0
    assert stats["stdev"] is None
    assert stats["cv_percent"] is None


def test_compute_stats_empty():
    stats = compute_stats([])

    assert stats["count"] == 0
    assert stats["mean"] is None
    assert stats["median"] is None
    assert stats["min"] is None
    assert stats["max"] is None
    assert stats["stdev"] is None
    assert stats["cv_percent"] is None


def test_compute_stats_mean_zero_has_no_cv():
    stats = compute_stats([-1, 1])

    assert stats["count"] == 2
    assert stats["mean"] == 0.0
    assert stats["stdev"] is not None
    assert stats["cv_percent"] is None


def test_summarize_runs_counts_and_stats():
    runs = [
        {"score": 80.0, "status": "completed", "is_warmup": 1, "is_test": 0, "is_manual": 0},
        {"score": 100.0, "status": "completed", "is_warmup": 0, "is_test": 0, "is_manual": 0},
        {"score": 110.0, "status": "completed", "is_warmup": 0, "is_test": 0, "is_manual": 0},
        {"score": 90.0, "status": "completed", "is_warmup": 0, "is_test": 0, "is_manual": 0},
        {"score": None, "status": "failed", "is_warmup": 0, "is_test": 0, "is_manual": 0},
        {"score": 0.0, "status": "failed", "is_warmup": 0, "is_test": 0, "is_manual": 0},
        {"score": 120.0, "status": "completed", "is_warmup": 0, "is_test": 1, "is_manual": 0},
        {"score": None, "status": "completed", "is_warmup": 0, "is_test": 0, "is_manual": 0},
        {"score": float("nan"), "status": "completed", "is_warmup": 0, "is_test": 0, "is_manual": 0},
        None,
    ]

    result = summarize_runs(runs)

    assert result["included"] == 3
    assert result["excluded"] == {
        "test": 1,
        "warmup": 1,
        "not_completed": 2,
        "missing_score": 3,
    }

    stats = result["stats"]
    assert stats["count"] == 3
    assert stats["mean"] == 100.0
    assert stats["median"] == 100.0
    assert stats["min"] == 90.0
    assert stats["max"] == 110.0
    assert stats["stdev"] == 10.0
    assert stats["cv_percent"] == 10.0

    assert result["manual_included"] == 0
    assert result["real_included"] == 3
    assert result["mixed_sources"] is False


def test_summarize_runs_include_test():
    runs = [
        {"score": 100.0, "status": "completed", "is_warmup": 0, "is_test": 0, "is_manual": 0},
        {"score": 110.0, "status": "completed", "is_warmup": 0, "is_test": 0, "is_manual": 0},
        {"score": 90.0, "status": "completed", "is_warmup": 0, "is_test": 0, "is_manual": 0},
        {"score": 120.0, "status": "completed", "is_warmup": 0, "is_test": 1, "is_manual": 0},
    ]

    result = summarize_runs(runs, include_test=True)

    assert result["included"] == 4
    assert result["excluded"]["test"] == 0
    assert result["stats"]["count"] == 4
    assert result["stats"]["mean"] == 105.0
    assert result["real_included"] == 4
    assert result["manual_included"] == 0
    assert result["mixed_sources"] is False


def test_summarize_runs_mixed_sources():
    runs = [
        {"score": 10.0, "status": "completed", "is_warmup": 0, "is_test": 0, "is_manual": 1},
        {"score": 20.0, "status": "completed", "is_warmup": 0, "is_test": 0, "is_manual": 0},
    ]

    result = summarize_runs(runs)

    assert result["included"] == 2
    assert result["manual_included"] == 1
    assert result["real_included"] == 1
    assert result["mixed_sources"] is True


def test_summarize_runs_bool_score_is_not_numeric():
    runs = [
        {"score": True, "status": "completed", "is_warmup": 0, "is_test": 0, "is_manual": 0},
    ]

    result = summarize_runs(runs)

    assert result["included"] == 0
    assert result["excluded"]["missing_score"] == 1
    assert result["stats"]["count"] == 0


def test_summarize_rows_from_database(tmp_path):
    from app.database import Database
    db = Database(str(tmp_path / "s.db"))
    sid = db.create_session("s")
    db.create_result(sid, "cinebench", "cpu", 1500.0, is_warmup=True, is_manual=True)
    for score in (1000.0, 1100.0, 900.0):
        db.create_result(sid, "cinebench", "cpu", score, is_manual=True)
    db.create_result(sid, "cinebench", "cpu", None, status="timed_out", is_manual=True)
    summary = summarize_runs(db.get_runs(sid, "cinebench"))
    assert summary["included"] == 3
    assert summary["stats"]["mean"] == 1000.0 and summary["stats"]["cv_percent"] == 10.0
    assert summary["excluded"] == {"test": 0, "warmup": 1, "not_completed": 1, "missing_score": 0}
    assert summary["manual_included"] == 3 and summary["mixed_sources"] is False


def test_welch_against_the_nist_handbook():
    """NIST e-Handbook 7.3.1: t 2.269 at 15.5 degrees of freedom; tables: 2.776 at 4, 4.303 at 2, 12.706 at 1."""
    from app.stats import _t_tail, t_critical
    assert [round(t_critical(df), 3) for df in (1, 2, 4, 10, 1000)] == [12.706, 4.303, 2.776, 2.228, 1.962]
    assert t_critical(15.5) < 2.269 and 0.037 < _t_tail(2.269, 15.5) < 0.039


def test_a_difference_is_real_only_when_its_whole_interval_is_past_one_percent():
    from app.stats import difference, difference_text, interval_text
    # GEEKOM, Geekbench 7 CPU, Windows against Linux (2026-12-23)
    d = difference([8481.0, 8433.0, 8478.0], [8970.0, 8913.0, 8984.0])
    assert d["word"] == "real" and interval_text(d) == "+4.9% to +6.7%" and round(d["percent"], 1) == 5.8
    back = difference([8970.0, 8913.0, 8984.0], [8481.0, 8433.0, 8478.0])
    assert back["word"] == "real" and back["high"] < -1                         # the same answer the other way round
    assert difference([100.0, 100.1, 99.9], [100.9, 101.0, 100.8])["word"] == "too close to call"   # sure, but small
    assert difference([100.0, 104.0, 96.0], [105.0, 109.0, 101.0])["word"] == "too close to call"   # big, not sure
    assert difference([100.0] * 3, [102.0] * 3)["word"] == "real"               # no spread: no division by zero
    assert difference([100.0] * 3, [100.0] * 3)["word"] == "too close to call"
    assert difference_text(difference([100.0] * 3, [150.0])) == "not known (1 run)"
    assert difference_text(difference([100.0] * 3, [150.0, 151.0])) == "not known (2 runs)"
    assert difference_text(difference([], [150.0] * 3)) == difference_text(None) == "not known"
    assert difference([0.0] * 3, [150.0] * 3)["word"] == "not known"


def test_a_session_is_judged_by_the_spread_of_the_earlier_sessions():
    from app.stats import against_sessions
    assert against_sessions([100.0] * 3, [100.0, 101.0]) is None
    assert against_sessions([106.0] * 3, [100.0, 100.5, 101.0])["word"] == "real"
    assert against_sessions([106.0] * 3, [100.0, 103.0, 98.0])["word"] == "too close to call"
    assert against_sessions([96.0, 106.0, 116.0], [100.0] * 3)["word"] == "too close to call"   # three equal by luck
