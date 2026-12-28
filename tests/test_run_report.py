"""The run's report (Summary.html, plan 4.4): built from fake exports, nothing of this PC read."""

from app.export import export_to_html
from app.run_report import against_this_pc, dur, render_run_report
from app.test_report import _Test
from tests.test_test_report import _export, _run


def _two(earlier=None):
    runs = [_run(i, 19.3 + i / 100) for i in (1, 2, 3)]
    runs += [dict(_run(i, 400.0 + i, kind="gpu", name="gravitymark_d3d12", unit="FPS", gpu_load=97.0), id=100 + i)
             for i in (1, 2, 3)]
    export = _export(runs, earlier=earlier)
    export["summaries"]["gravitymark_d3d12"] = {"stats": {"mean": 402.0, "cv_percent": 0.2}}
    return export


def test_the_run_report_has_the_card_to_check_pc_and_one_folded_line_per_part():
    page = render_run_report(_two(), {"ycruncher_pi_1b": "y.html", "gravitymark_d3d12": "g.html"})
    assert "Run of 2 tests" in page and "✓ Trusted" in page and "No result" in page
    assert '<details class="part"><summary>CPU<span class="cnt">1</span>' in page
    assert '<details class="part"><summary>Graphics card<span class="cnt">1</span>' in page
    assert page.index("Graphics card") > page.index("<summary>CPU")
    assert '<a class="tname okt" href="y.html">' in page and "open its report" not in page   # the name is the link
    assert "<details open>" not in page and "Details for experts" not in page and "Why this result" not in page
    assert '<div class="tiles runs">' in page and "Average" in page
    for bad in ("<script", "http://", "https://", "src="):
        assert bad not in page


def test_to_check_groups_the_tests_by_reason_and_a_history_export_has_no_links():
    export = _two()
    from app import trust
    real = trust.verdict
    trust.verdict = lambda e, n: ({"level": "again", "text": "Run again", "reasons": ["other programs were using the CPU"]}
                                  if n == "gravitymark_d3d12" else real(e, n))
    try:
        page = render_run_report(export)
        assert export_to_html(export) == page          # several tests from History: the same report, no files
    finally:
        trust.verdict = real
    assert "<summary>To check" in page and "other programs were using the CPU" in page
    assert "href=" not in page and "Run again" in page


def test_a_star_only_outside_every_earlier_session_by_more_than_the_runs_differ():
    def mark(mean, cv=0.3, earlier=(20.0, 19.5, 19.8)):
        from app.stats import against_sessions, difference
        now, last = [mean * (1 + s * cv / 100) for s in (-1, 0, 1)], [earlier[0]] * 3
        export = _export([_run(i, mean) for i in (1, 2, 3)], mean=mean, cv=cv, earlier=[
            {"benchmark": "ycruncher_pi_1b", "earlier": [{"mean": m, "created_at": "2026-12-01T10:00:00"} for m in earlier],
             "usual": against_sessions(now, earlier),
             "compare": {"status": "ok", "difference": difference(last, now)}}])
        return against_this_pc(_Test(export))
    assert mark(19.6) == ("normal", "")
    assert mark(19.4) == ("normal", "")                            # 0.5% shorter than the best: noise
    assert mark(18.0) == ("8.3% faster than ever", "★")              # seconds: lower is faster
    assert mark(18.0, cv=9.0) == ("normal", "")                    # its own runs differ too much
    assert mark(18.0, earlier=(20.0, 18.5, 19.8)) == ("normal", "")    # the sessions do
    assert mark(22.0)[1] == "▼"
    assert mark(18.0, earlier=(20.0,)) == ("11.1% faster than last", "")   # one earlier session: no mark


def test_long_times_are_said_in_minutes():
    assert dur(1308) == "22 min" and dur(20220) == "5 h 37 min" and dur(7200) == "2 h" and dur(68) == "1 min 8 s"


def test_stop_skip_and_failure_are_said_as_the_old_report_did():
    runs = [_run(i, 19.3) for i in (1, 2, 3)]
    runs += [dict(_run(1, 400.0, kind="gpu", name="gravitymark_d3d12", unit="FPS", gpu_load=97.0), id=101),
             dict(_run(2, None, kind="gpu", name="gravitymark_d3d12", unit="FPS", status="cancelled"), id=102,
                  note="stopped by the user")]
    export = _export(runs)
    export["summaries"]["gravitymark_d3d12"] = {"stats": {"mean": 400.0, "cv_percent": None}}
    page = render_run_report(export)
    assert "Run of 2 tests <span class=\"caret\">· stopped by you</span>" in page
    assert "<b>Stopped</b></span> <span class=\"sub\">stopped by you after 1 run</span>" in page
    assert '<div class="v warn">stopped</div>' in page and '<div class="v badtext">failed</div>' not in page


def test_a_passmark_result_says_the_version_used_beside_its_name():
    """PassMark allows publishing one's own results with its name and the version (its answer, 2026-12-28)."""
    from app.report_set import one_test
    from app.test_report import render_test_report
    export = _export([_run(i, 17000.0 + i, name="passmark_cpu", unit="points") for i in (1, 2, 3)]
                     + [dict(_run(i, 19.3 + i / 100), id=100 + i) for i in (1, 2, 3)])
    export["manifest"]["benchmarks"] = [{"name": "passmark_cpu", "version": "11.9.1"},
                                        {"name": "ycruncher_pi_1b", "version": "0.7.7"}]
    page = render_run_report(export)
    assert 'passmark_cpu</span> <span class="sub">v11.9.1</span>' in page
    assert page.count("v11.9.1") == 1 and "v0.7.7" not in page          # the others say it in their own report
    assert "v11.9.1" in render_test_report(one_test(export, "passmark_cpu"))
