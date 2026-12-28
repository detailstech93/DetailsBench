"""One report per test, a folder per run of several tests and a final report (owner, 2026-10-20)."""

import pytest

from app.database import Database
from app.export import build_session_export
from app import report_set as rs


def _session(tmp_path, tests):
    db = Database(str(tmp_path / "r.db"))
    sid = db.create_session("Automated")
    for name, score, status, seconds in tests:
        db.create_result(sid, name, "cpu", score, unit="pts", status=status, run_index=1,
                         note=None if status == "completed" else "exit code 3; more", duration_seconds=seconds)
    export = build_session_export(db, sid)
    export["session"]["created_at"] = "2026-10-20T09:15:30.123456"
    return db, sid, export


def test_names_and_times():
    assert rs.stamp("2026-10-20T09:15:30.123456") == "2026-10-20_09-15-30"
    assert rs.safe_name("Cinebench 2026 (Single Thread)") == "Cinebench 2026 Single Thread"
    assert rs.safe_name("a/b\\c:d*?") == "a b c d"
    assert rs.duration_text(372) == "6 min 12 s" and rs.duration_text(42) == "42 s"
    assert rs.duration_text(3 * 3600 + 120) == "3 h 2 min" and rs.duration_text(None) == "-"


def test_one_test_is_one_report_named_after_it(tmp_path):
    _, _, export = _session(tmp_path, [("cinebench_2026", 7899.2, "completed", 680.0)])
    path = rs.write_report_set(export, tmp_path / "reports")
    assert path == tmp_path / "reports" / "cinebench_2026_2026-10-20_09-15-30.html"
    assert path.is_file() and [p.name for p in (tmp_path / "reports").iterdir()] == [path.name]


def test_several_tests_get_a_folder_a_report_each_and_a_summary(tmp_path):
    _, _, export = _session(tmp_path, [("cinebench_2026", 7899.2, "completed", 680.0),
                                       ("geekbench7_cpu", None, "failed", 30.0),
                                       ("ycruncher_pi_1b", 21.5, "completed", 40.0)])
    path = rs.write_report_set(export, tmp_path / "reports")
    folder = tmp_path / "reports" / "2026-10-20_09-15-30"
    assert path == folder / "Summary_2026-10-20_09-15-30.html"
    assert sorted(p.name for p in folder.iterdir()) == [
        "Summary_2026-10-20_09-15-30.html", "cinebench_2026_2026-10-20_09-15-30.html",
        "geekbench7_cpu_2026-10-20_09-15-30.html", "ycruncher_pi_1b_2026-10-20_09-15-30.html"]
    own = (folder / "cinebench_2026_2026-10-20_09-15-30.html").read_text(encoding="utf-8")
    # its own numbers only: the run's other tests are in the Summary report, not here (owner, 2026-12-03)
    assert "cinebench_2026" in own and "ycruncher_pi_1b" not in own and "geekbench7_cpu" not in own
    assert "Summary of the run" not in own and "Details for experts" in own
    summary = path.read_text(encoding="utf-8")         # the run's report (plan 4.4, owner's mock-up 2026-12-04)
    assert "Run of 3 tests" in summary
    assert 'href="cinebench_2026_2026-10-20_09-15-30.html"' in summary          # the name is the link
    assert "No result" in summary and "exit code 3" in summary and "7,899" in summary
    assert "took 11 min" in summary and summary.index("To check") < summary.index("<h2>Tests</h2>")


def test_outcome_counts_runs_and_warmups(tmp_path):
    db = Database(str(tmp_path / "r.db"))
    sid = db.create_session("x")
    db.create_result(sid, "t", "cpu", 10.0, unit="pts", is_warmup=True, run_index=1, duration_seconds=5)
    db.create_result(sid, "t", "cpu", 12.0, unit="pts", run_index=1, duration_seconds=6)
    db.create_result(sid, "t", "cpu", 14.0, unit="pts", run_index=2, duration_seconds=7)
    o = rs.test_outcome(build_session_export(db, sid), "t")
    assert o["passed"] and o["result"] == "13 points (average of 2 runs)"
    assert o["runs"] == "2 of 2 measured run(s) completed, 1 warm-up" and o["time"] == "18 s"


def test_each_test_is_saved_when_it_is_over_and_the_end_uses_the_same_folder(tmp_path):
    _, _, export = _session(tmp_path, [("a", 1.0, "completed", 1), ("b", 2.0, "completed", 1)])
    assert rs.finished_tests(export, "b: run 1") == ["a"]          # b is still going on
    assert rs.finished_tests(export, "c: run 1") == ["a", "b"]
    early = rs.write_test_report(export, tmp_path / "reports", "a")
    assert early == tmp_path / "reports" / "2026-10-20_09-15-30" / "a_2026-10-20_09-15-30.html"
    summary = rs.write_report_set(export, tmp_path / "reports")
    assert summary.parent == early.parent                          # no second folder
    assert sorted(p.name for p in early.parent.iterdir()) == [
        "Summary_2026-10-20_09-15-30.html", "a_2026-10-20_09-15-30.html", "b_2026-10-20_09-15-30.html"]


def test_the_phone_lists_reports_inside_run_folders():
    from app.ui.remote_control import REPORT_NAME
    assert REPORT_NAME.match("2026-10-20_09-15-30/Summary_2026-10-20_09-15-30.html")
    assert REPORT_NAME.match("Cinebench 2026 Single Thread_2026-10-20_09-15-30.html")
    assert not REPORT_NAME.match("a/b/c.html") and not REPORT_NAME.match("../x.txt")


class _Label:
    def setText(self, text):
        self.text = text


class _Page:
    def watch(self, *a, skip=None, line=False):
        self.skip = skip

    def offer_report(self, fn):
        self.offered = fn


class _Panel:
    def __init__(self, db, sid):
        self.step, self.last_session_id, self.db, self.sid = (0, 4, ""), sid, db, sid
        self.on_plan_finished = self.on_step_report = None
        self.lhm = type("L", (), {"active": lambda self: False})()

    def start_plan(self, **kw):
        return True

    def emergency_stop(self):
        pass

    def skip_test(self):
        pass


def test_a_plan_of_several_tests_saves_each_report_and_opens_only_the_summary(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from app.ui import reports_folder, run_tests
    db = Database(str(tmp_path / "r.db"))
    sid = db.create_session("Automated")
    panel = _Panel(db, sid)
    window = SimpleNamespace(db=db, automation_panel=panel, status_label=_Label(), tests_page=_Page(),
                             selected_profile=lambda: None)
    monkeypatch.setattr(reports_folder, "folder", lambda w: tmp_path / "reports")
    monkeypatch.setattr(run_tests, "plan_profile", lambda profile, choice: None)
    opened = []
    entries = [SimpleNamespace(ref="a"), SimpleNamespace(ref="b")]
    choice = SimpleNamespace(extra_runs=0)
    assert run_tests.launch(window, entries, choice, opener=opened.append)
    assert window.tests_page.skip == panel.skip_test        # several tests: the Skip button
    db.create_result(sid, "a", "cpu", 5.0, unit="pts", run_index=1, duration_seconds=3)
    panel.on_step_report(1, 2, "b: run 1")                      # a is over, b starts
    stamp = rs.stamp(build_session_export(db, sid)["session"]["created_at"])
    folder = tmp_path / "reports" / stamp
    assert [p.name for p in folder.iterdir()] == [f"a_{stamp}.html"] and opened == []    # saved, not opened
    db.create_result(sid, "b", "cpu", None, unit="pts", status="failed", run_index=1, note="exit code 2",
                     duration_seconds=4)
    panel.on_plan_finished(sid, "Session done: 1 completed, 1 failed.")
    assert opened == [folder / f"Summary_{stamp}.html"]          # only the final report opens
    assert sorted(p.name for p in folder.iterdir()) == [f"Summary_{stamp}.html", f"a_{stamp}.html", f"b_{stamp}.html"]


def test_a_run_is_marked_until_it_ends_and_nothing_is_packaged_mid_run(tmp_path, monkeypatch):
    """Owner, 2026-10-24: a run cut short is added at the next start; a run that ends is added then."""
    from types import SimpleNamespace
    from app.library import sync
    from app.ui import reports_folder, run_tests
    db = Database(str(tmp_path / "r.db"))
    sid = db.create_session("Automated")
    panel = _Panel(db, sid)
    window = SimpleNamespace(db=db, automation_panel=panel, status_label=_Label(), tests_page=_Page(),
                             selected_profile=lambda: None, frame_panel=SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(reports_folder, "folder", lambda w: None)
    monkeypatch.setattr(run_tests, "plan_profile", lambda profile, choice: None)
    sent = []
    monkeypatch.setattr(sync, "after_run", lambda w, s: sent.append(s))
    assert run_tests.launch(window, [SimpleNamespace(id="a", name="A", ref="a", waits_for_typed_score=lambda: False)],
                            SimpleNamespace(extra_runs=0), opener=lambda p: None, after=lambda s: None)
    assert window.tests_page.skip is None                       # one test, nothing in line: Stop only
    window.run_line = ["game"]
    assert run_tests.launch(window, [SimpleNamespace(id="a", name="A", ref="a", waits_for_typed_score=lambda: False)],
                            SimpleNamespace(extra_runs=0), opener=lambda p: None, after=lambda s: None)
    assert window.tests_page.skip == panel.skip_test            # games in line after it: Skip (owner, 2026-11-19)
    window.run_line = []
    db.create_result(sid, "a", "cpu", 5.0, unit="pts", run_index=1, duration_seconds=3)
    panel.on_step_report(0, 3, "a: run 2")
    assert sync.cut_short(tmp_path) == [sid] and sent == []
    assert not (tmp_path / sync.OUTBOX / "packages").exists()          # nothing packaged while it runs
    panel.on_plan_finished(sid, "Session done.")
    assert sent == [sid]


def test_a_name_with_a_colon_is_one_test(tmp_path):
    """Stress tests and llama-benchy have ': ' in their names (real run 2026-10-20: their reports waited for the end)."""
    assert rs.test_of_step("Stress test: CPU: run 1") == "Stress test: CPU"
    assert rs.test_of_step("Stress test: CPU: run 1 of 3 (retry) completed (5 pts)") == "Stress test: CPU"
    assert rs.test_of_step("Stress test: CPU + GPU together: warmup 0 (retry)") == "Stress test: CPU + GPU together"
    assert rs.test_of_step("llama-benchy: Gemma 4 12B (Q4_0): run 2 completed (84.7 tok/s)") == \
        "llama-benchy: Gemma 4 12B (Q4_0)"
    assert rs.test_of_step("7-Zip: run 3 failed (could not start: no file)") == "7-Zip"
    assert rs.test_of_step("Pause 30 s before the next run") == "Pause 30 s before the next run"
    db = Database(str(tmp_path / "r.db"))
    sid = db.create_session("x")
    db.create_result(sid, "stress_cpu", "cpu", 97.0, unit="%", run_index=1)
    export = build_session_export(db, sid)
    export["manifest"] = dict(export.get("manifest") or {}, benchmarks=[{"name": "stress_cpu", "display_name": "Stress test: CPU"}])
    assert rs.finished_tests(export, "Stress test: CPU: run 1") == []
    assert rs.finished_tests(export, "Stress test: GPU: run 1") == ["stress_cpu"]


def _with(db, sid, name, kind, score, metrics, **kw):
    db.save_result_metrics(db.create_result(sid, name, kind, score, **kw), metrics)


def test_the_summary_shows_each_tests_main_numbers_in_run_order(tmp_path):
    """Owner, 2026-10-20: not only links: "so many points multi-core, so many single-core" for Geekbench, etc."""
    db = Database(str(tmp_path / "r.db"))
    sid = db.create_session("Automated")
    _with(db, sid, "geekbench7_cpu", "cpu", 19963.0, unit="points", run_index=1, duration_seconds=275,
                     metrics={"multi_core_score": (19963.0, "points"), "single_core_score": (2033.0, "points")})
    _with(db, sid, "diskspd", "storage", 6790.6, unit="MiB/s", run_index=1, duration_seconds=30,
                     metrics={"seq1m_q8t1_read_mib_s": (6790.62, "MiB/s"), "seq1m_q8t1_write_mib_s": (6188.1, "MiB/s"),
                              "rnd4k_q32t1_read_iops": (165680.9, "IOPS"), "rnd4k_q32t1_write_iops": (153643.8, "IOPS")})
    _with(db, sid, "stress_cpu_gpu", "stress", 81.25, unit="%", run_index=1, duration_seconds=64,
                     metrics={"cpu_stability": (97.0, "%"), "gpu_stability": (81.25, "%"), "cpu_errors": (0, "count"),
                              "gpu_errors": (0, "count"), "stress_minutes": (1.0, "min")})
    export = build_session_export(db, sid)
    assert rs.tested_names(export) == ["geekbench7_cpu", "diskspd", "stress_cpu_gpu"]     # as they ran
    assert rs.key_numbers(export, "geekbench7_cpu") == "Single-Core 2,033 points · Multi-Core 19,963 points"
    assert rs.key_numbers(export, "diskspd") == ("seq. read 6,791 MiB/s · seq. write 6,188 MiB/s · "
                                                 "4K read 165,681 IOPS · 4K write 153,644 IOPS")
    assert rs.key_numbers(export, "stress_cpu_gpu") == ("CPU stability 97 % · GPU stability 81.25 % · "
                                                        "CPU wrong answers 0 · GPU wrong answers 0 · length (min) 1")
    assert rs.key_numbers(export, "sevenzip_benchmark") == ""
    path = rs.write_report_set(export, tmp_path / "reports")
    page = path.read_text(encoding="utf-8")                  # its own tiles: the number, the unit under it
    assert 'Sequential write, average <b class="mono">6,188 MiB/s</b>' in page
    assert 'Single-Core, average <b class="mono">2,033 points</b>' in page       # a score of its own: its own runs
    assert page.index("geekbench7_cpu") < page.index("diskspd") < page.index("stress_cpu_gpu")     # as they ran


def test_a_skipped_test_says_how_far_it_got(tmp_path):
    """Owner, 2026-10-20: the Skip button; the final report and the test's own report say "skipped after N runs"
    or "before any result"."""
    db = Database(str(tmp_path / "r.db"))
    sid = db.create_session("Automated")
    for i, score in ((1, 100.0), (2, 110.0)):
        db.create_result(sid, "tool_a", "cpu", score, unit="pts", run_index=i, duration_seconds=10)
    db.create_result(sid, "tool_a", "cpu", None, status="skipped", run_index=3,
                     note="Skipped by the user after 2 of 3 runs")
    db.create_result(sid, "tool_b", "cpu", None, status="skipped", run_index=1,
                     note="Skipped by the user before any result")
    db.create_result(sid, "tool_c", "cpu", 5.0, unit="pts", run_index=1, duration_seconds=10)
    export = build_session_export(db, sid)
    export["session"]["created_at"] = "2026-10-20T09:15:30"
    a, b, c = (rs.test_outcome(export, n) for n in ("tool_a", "tool_b", "tool_c"))
    assert a["skipped"] == "Skipped by the user after 2 of 3 runs" and not a["passed"]
    assert a["result"].startswith("105") and a["result"].endswith("; skipped by the user after 2 of 3 runs")
    assert a["runs"] == "2 of 2 measured run(s) completed"
    assert b["result"] == "Skipped by the user before any result" and not b["passed"] and not b["details"]
    assert c["passed"] and not c["skipped"]
    summary = rs.write_report_set(export, tmp_path / "out").read_text(encoding="utf-8")
    assert summary.count("Skipped by the user after 2 of 3 runs") == 2 and "FAILED" not in summary
    assert "Skipped by the user before any result" in summary and "Run of 3 tests" in summary
    own = next((tmp_path / "out").rglob("tool_b_*.html")).read_text(encoding="utf-8")
    assert "Skipped by the user before any result" in own


def test_a_skipped_test_says_why_in_the_report():
    """Owner, 2026-10-23: a test that was not run says "Skipped" and why, not FAILED."""
    from app.report_set import test_outcome
    runs = [{"benchmark_name": "m", "status": "skipped", "is_warmup": False,
             "note": "not enough memory: Gemma 4 12B QAT needs about 8.6 GB"}]
    out = test_outcome({"runs": runs, "summaries": {}}, "m")
    assert out["result"] == "Skipped: not enough memory: Gemma 4 12B QAT needs about 8.6 GB"
    assert out["skipped"] and not out["passed"]


def test_a_line_of_games_gets_a_general_report_of_all_its_sessions(tmp_path):
    """Owner, 2026-11-04: a plan and the games after it (each its own session) end with one general report."""
    db = Database(str(tmp_path / "r.db"))
    exports = []
    for name, score in (("cyberpunk2077_builtin_benchmark", 98.5), ("steam_397540", 120.0)):
        sid = db.create_session(name)
        db.create_result(sid, name, "game", score, unit="fps", status="completed", run_index=1, duration_seconds=90)
        export = build_session_export(db, sid)
        export["session"]["created_at"] = f"2026-11-04T15:{30 + len(exports)}:00"
        exports.append(export)
    failed = [{"title": "Far Cry 6", "passed": False, "skipped": "", "runs": "no run stored",
               "result": "FAILED: the UAC prompt was not answered within 120 s; run 0: menu steps: saw 'options' at 49 s",
               "time": "", "seconds": None}]
    path = rs.write_line_summary(exports, tmp_path / "reports", failed)
    folder = tmp_path / "reports" / "2026-11-04_15-30-00_games"
    assert path == folder / "Summary_2026-11-04_15-30-00.html"
    assert sorted(p.name for p in folder.iterdir()) == [
        "Summary_2026-11-04_15-30-00.html", "cyberpunk2077_builtin_benchmark_2026-11-04_15-30-00.html",
        "steam_397540_2026-11-04_15-31-00.html"]
    text = path.read_text(encoding="utf-8")
    assert "Run of 3 tests" in text and 'href="steam_397540_2026-11-04_15-31-00.html"' in text   # the group report
    assert 'href="cyberpunk2077_builtin_benchmark_2026-11-04_15-30-00.html"' in text and "<h2>Tests</h2>" in text
    assert '<details class="part" open><summary>Games' in text          # a line of games: open (owner 2026-12-07)
    assert "Far Cry 6" in text and "the UAC prompt was not answered" in text and "FAILED" not in text  # named, why
    assert "menu steps" not in text                     # its runs' notes stay in the run folder (2026-12-27)


def test_a_failed_test_says_why_in_plain_words():
    """Owner, NucBox K10 session 15 (2026-11-14): "FAILED (failed): Retry after a failed try (failed: ..." cut short,
    "0 of 6" for 3 runs, and Phi-4 reasoning read only "Passed" with 4 of its runs out of memory."""
    from app.report_set import test_outcome
    port = "the browser did not open its DevTools port within 60 s"
    runs = [{"benchmark_name": "j", "status": "failed", "is_warmup": True, "run_index": 0, "note": port}]
    for k in (1, 2, 3):
        runs += [{"benchmark_name": "j", "status": "failed", "is_warmup": False, "run_index": k, "note": port},
                 {"benchmark_name": "j", "status": "failed", "is_warmup": False, "run_index": k,
                  "note": f"Retry after a failed try (failed: {port}); {port}"}]
    out = test_outcome({"runs": runs, "summaries": {}}, "j")
    assert out["result"] == f"FAILED. Why: The browser did not start for the test ({port})"
    assert out["runs"] == "0 of 3 measured run(s) completed, 1 warm-up" and not out["passed"]
    oom = "not enough memory: the graphics ran out of memory for this model (CL_OUT_OF_RESOURCES)"
    runs = [{"benchmark_name": "p", "status": "completed", "is_warmup": False, "run_index": 1, "score": 4.45},
            {"benchmark_name": "p", "status": "failed", "is_warmup": False, "run_index": 2, "note": oom},
            {"benchmark_name": "p", "status": "failed", "is_warmup": False, "run_index": 2,
             "note": f"Retry after a failed try (failed: {oom}); {oom}"}]
    out = test_outcome({"runs": runs, "summaries": {"p": {"stats": {"mean": 4.45}}}}, "p")
    assert out["result"].endswith(f"; 1 run(s) FAILED. Why: The graphics ran out of memory ({oom})")
    assert out["runs"] == "1 of 2 measured run(s) completed"


def test_typed_scores_replace_the_runs_that_printed_none_and_the_report_is_written_again(tmp_path):
    """Owner, 2026-11-17 (Geekbench 6 on Windows prints no score): the report showed "Run 1-3 invalid" next to the
    typed scores, "Run 3" twice, and a second report file. Only the typed scores, numbered by their run, one file."""
    db, sid, export = _session(tmp_path, [("geekbench6_cpu", None, "invalid", 60.0)] * 3)
    first = rs.write_report_set(export, tmp_path / "reports")
    for n, score in enumerate((2011.0, 1937.0, 1933.0)):
        db.create_result(sid, "geekbench6_cpu", "cpu", score, unit="points", status="completed", is_manual=True,
                         run_index=n + 1)
    export = build_session_export(db, sid)
    export["session"]["created_at"] = "2026-10-20T09:15:30.123456"
    assert [(r["run_index"], r["score"]) for r in export["runs"]] == [(1, 2011.0), (2, 1937.0), (3, 1933.0)]
    again = rs.write_report_set(export, tmp_path / "reports", only="geekbench6_cpu", again=True)
    assert again == first and [p.name for p in (tmp_path / "reports").iterdir()] == [first.name]
    assert "invalid" not in first.read_text(encoding="utf-8").lower()


@pytest.mark.parametrize("printed", [False, True])
def test_a_test_whose_score_is_typed_opens_its_report_only_after_the_scores(tmp_path, monkeypatch, printed):
    # Fedora s10, 2026-11-19: the report of the 3 "invalid" Geekbench 6 runs opened before the scores were typed
    from types import SimpleNamespace
    from app.ui import reports_folder, run_tests
    db = Database(str(tmp_path / "r.db"))
    sid = db.create_session("Automated")
    panel = _Panel(db, sid)
    window = SimpleNamespace(db=db, automation_panel=panel, status_label=_Label(), tests_page=_Page(),
                             selected_profile=lambda: None)
    monkeypatch.setattr(reports_folder, "folder", lambda w: tmp_path / "reports")
    monkeypatch.setattr(run_tests, "plan_profile", lambda profile, choice: None)
    from app.library import sync
    monkeypatch.setattr(sync, "after_run", lambda w, s: None)
    followed = []
    monkeypatch.setattr(run_tests, "typed_followup", lambda *a, **k: followed.append(a[2]) or ["page"])
    opened = []
    entry = SimpleNamespace(id="geekbench6_cpu", name="Geekbench 6", ref="geekbench6_cpu", waits_for_typed_score=lambda: True)
    assert run_tests.launch(window, [entry], SimpleNamespace(extra_runs=0), opener=opened.append,
                            after=lambda s: None)
    db.create_result(sid, "geekbench6_cpu", "cpu", 2000.0 if printed else None, unit="pts",
                     status="completed" if printed else "invalid", run_index=1,
                     note="https://browser.geekbench.com/v6/cpu/1", duration_seconds=3)
    panel.on_plan_finished(sid, "Session done: 1 invalid.")
    if printed:                         # the program gave its score after all: nothing to type (owner 2026-12-28)
        assert followed == [] and len(opened) == 1
        return
    assert followed == [sid] and opened == []                   # saved, waiting for the scores
    assert window.tests_page.offered is not None                # "Open the report" stays offered


def test_a_game_run_with_several_settings_is_compared_and_keeps_a_report_of_each(tmp_path):
    """Owner 2026-12-16: the same game twice in a line: each card opens its own report (both opened the last one),
    and the settings stand side by side with the word of the difference."""
    db, exports = Database(str(tmp_path / "r.db")), []
    for n, (forced, scores) in enumerate((("preset Ultra", (98.5, 99.0, 98.7)), ("preset High", (120.0, 120.6, 120.2)),
                                          ("preset Low", (98.6, 98.9, 98.8)))):
        sid = db.create_session("Cyberpunk")
        for k, score in enumerate(scores, 1):
            db.create_result(sid, "cyberpunk2077_builtin_benchmark", "game", score, unit="fps", status="completed",
                             run_index=k, duration_seconds=90, note="Settings used: Resolution: 1920x1080, "
                             "Preset: Custom, Upscaler: Off, Ray tracing: Off; Forced: " + forced)
        export = build_session_export(db, sid)
        export["session"]["created_at"] = f"2026-11-04T15:{30 + n}:00"
        exports.append(export)
    text = rs.write_line_summary(exports, tmp_path / "reports", []).read_text(encoding="utf-8")
    for n in range(3):
        assert text.count(f'href="cyberpunk2077_builtin_benchmark_2026-11-04_15-3{n}-00.html"') >= 1
    assert "1080p · 3 settings · " in text and text.count('class="card gs"') == 1 and "instead of Ultra" in text
    assert text.count(">Report</a>") == 3 and "98.73 to 120.3 FPS" in text and ">+22%</b>" in text
    assert ">Too close to call</b>" in text                 # Low against Ultra: 98.77 and 98.73
    one = rs.write_line_summary(exports[:1], tmp_path / "one", []).read_text(encoding="utf-8")
    assert 'class="card gs"' not in one


def _line_of(tmp_path, runs, busy_first=False):
    db, exports = Database(str(tmp_path / "r.db")), []
    for n, (forced, scores) in enumerate(runs):
        sid = db.create_session("line")
        for k, score in enumerate(scores, 1):
            rid = db.create_result(sid, "cyberpunk2077_builtin_benchmark", "game", score, unit="fps", run_index=k,
                                   status="completed", duration_seconds=90, note="Settings used: Resolution: 1920x1080, "
                                   "Preset: Custom, Upscaler: Off, Ray tracing: Off, Frame generation: Off; Forced: " + forced)
            db.save_result_metrics(rid, {"low_1pct_fps": (round(score * 0.7, 2), "FPS"),
                                         "tel_cpu_other_avg": (13.0 if busy_first and n == 0 and k == 1 else 1.0, "%")})
        export = build_session_export(db, sid)
        export["session"]["created_at"] = f"2026-12-26T16:{10 + n}:00"
        exports.append(export)
    return rs.write_line_summary(exports, tmp_path / "reports", []).read_text(encoding="utf-8")


def test_the_settings_card_says_what_each_setting_changed(tmp_path):
    """Owner 2026-12-26: the old table was not understood, and the same results stood again under it."""
    near = lambda x: (x - 0.2, x, x + 0.2)
    text = _line_of(tmp_path, (
        ("preset Ultra, ray_tracing Off, upscaler Off", near(142.8)),
        ("preset Ultra, ray_tracing Ultra, upscaler Off", near(80.4)),
        ("preset Ultra, ray_tracing Off, upscaler DLSS Quality", near(141.3)),
        ("preset Ultra, ray_tracing Ultra, upscaler DLSS Quality", near(108.7)),
        ("preset Ultra, ray_tracing Ultra, upscaler DLSS Quality, frame_gen DLSS x2", near(201.8)),
        ("preset Ultra, ray_tracing Ultra, upscaler DLSS Quality, frame_gen DLSS x4", near(366.7))))
    assert "With generated frames, on Ultra · DLSS Quality · RT Ultra" in text and "Frame generation 4x" in text
    changed = text[text.index("What each setting changed"):]
    assert "141.3 to 108.7 FPS, with DLSS Quality" in changed and ">-23%</b>" in changed
    assert "80.40 to 108.7 FPS, with RT Ultra" in changed and ">+35%</b>" in changed
    assert "108.7 to 366.7 FPS</span>" in changed and ">+237%</b>" in changed
    assert text.count('class="gsb gsmade"') == 2 and 'class="tiles runs"' not in text      # no card per setting under it


def test_a_setting_to_run_again_is_shown_and_not_compared(tmp_path):
    text = _line_of(tmp_path, (("preset Ultra, upscaler Off", (129.8, 130.0, 130.2)),
                               ("preset Ultra, upscaler DLSS Quality", (150.0, 150.2, 150.4)),
                               ("preset Ultra, upscaler DLSS Performance", (190.0, 190.2, 190.4))), busy_first=True)
    card = text[text.index('class="card gs"'):]
    assert "is not compared: " in card and "Run it again." in card and "gsb gsno" in card
    assert "DLSS Performance instead of DLSS Quality" in card and "130.0 to" not in card
