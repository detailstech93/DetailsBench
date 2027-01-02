"""AutomationRunner with fake workloads (real runner, REAL temporary database)."""

import json
import threading
import time

import pytest

from app.automation.runner import AutomationRunner, PlanItem
from app.automation.workload import Workload, WorkloadResult
from app.database import Database


class Scripted(Workload):
    """Returns the scripted results in order."""

    def __init__(self, wid, results, on_run=None):
        self.id = wid
        self.display_name = wid
        self.results = list(results)
        self.contexts = []
        self.on_run = on_run

    def version(self):
        return "1.0"

    def run(self, ctx):
        self.contexts.append(ctx)
        if self.on_run:
            self.on_run(ctx)
        item = self.results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def ok(score):
    return WorkloadResult(status="completed", score=score, unit="pts")


@pytest.fixture
def db(tmp_path):
    database = Database(str(tmp_path / "r.db"))
    return database, database.create_session("auto")


def test_warmup_then_runs_stored_in_order(db, tmp_path):
    database, sid = db
    wl = Scripted("tool_a", [ok(1.0), ok(10.0), ok(11.0)])
    progress = []
    summary = AutomationRunner(database, sid, [PlanItem(wl, repetitions=2, warmup_runs=1, timeout_seconds=7)],
                               tmp_path / "out", on_progress=progress.append).run()
    assert [(r.run_index, r.is_warmup) for r in summary.records] == [(0, True), (1, False), (2, False)]
    assert wl.contexts[0].timeout_seconds == 7 and wl.contexts[0].is_warmup
    runs = database.get_runs(sid)
    assert [(r["run_index"], r["is_warmup"], r["score"], r["benchmark_version"]) for r in runs] == \
        [(0, 1, 1.0, "1.0"), (1, 0, 10.0, "1.0"), (2, 0, 11.0, "1.0")]
    assert not summary.stopped and summary.not_started == 0
    assert any("run 2 completed (11 pts)" in p for p in progress)


def test_failure_stored_without_score_and_gets_diagnostics(db, tmp_path):
    database, sid = db
    wl = Scripted("tool_b", [WorkloadResult(status="timed_out", error="timeout after 5 s"),
                             RuntimeError("boom")])
    summary = AutomationRunner(database, sid, [PlanItem(wl, repetitions=2, warmup_runs=0)], tmp_path / "o").run()
    runs = database.get_runs(sid)
    assert [(r["status"], r["score"], r["note"]) for r in runs] == \
        [("timed_out", None, "timeout after 5 s"), ("failed", None, "workload raised: boom")]
    diag = json.loads(summary.records[0].diagnostics.read_text(encoding="utf-8"))
    assert diag["result"]["status"] == "timed_out"
    assert diag["screenshot"]["taken"] is False and "system" in diag


def test_emergency_stop_mid_run(db, tmp_path):
    database, sid = db
    stop = threading.Event()
    runner = AutomationRunner(database, sid, [PlanItem(Scripted("x", [ok(1.0), ok(2.0)]), 2, 0),
                                              PlanItem(Scripted("y", [ok(3.0)]), 1, 0)],
                              tmp_path / "o", stop_event=stop)
    # the second run sees the stop and reports itself cancelled
    first = runner.plan[0].workload
    first.results[1] = WorkloadResult(status="cancelled", error="stopped by user")
    first.on_run = lambda ctx: stop.set() if ctx.run_index == 2 else None
    summary = runner.run()
    assert summary.stopped and summary.not_started == 1
    assert [r["status"] for r in database.get_runs(sid)] == ["completed", "cancelled"]


def test_stop_during_cooldown(db, tmp_path):
    database, sid = db
    stop = threading.Event()
    wl = Scripted("z", [ok(1.0), ok(2.0)], on_run=lambda ctx: threading.Timer(0.2, stop.set).start())
    summary = AutomationRunner(database, sid, [PlanItem(wl, 2, 0)], tmp_path / "o",
                               cooldown_seconds=30, stop_event=stop).run()
    assert summary.stopped and summary.not_started == 1 and len(summary.records) == 1


def test_screenshot_function_used(db, tmp_path):
    database, sid = db
    wl = Scripted("s", [WorkloadResult(status="failed", error="exit code 2")])

    def shot(path):
        path.write_bytes(b"png")
        return True

    summary = AutomationRunner(database, sid, [PlanItem(wl, 1, 0)], tmp_path / "o", screenshot=shot).run()
    diag = json.loads(summary.records[0].diagnostics.read_text(encoding="utf-8"))
    assert diag["screenshot"]["taken"] is True
    assert (summary.records[0].run_dir / "screenshot.png").read_bytes() == b"png"


def test_python_spec_is_unavailable_in_the_packaged_app():
    from app.automation.cli_workload import CliWorkload, load_tool_specs
    spec = next(s for s in load_tool_specs()[0] if s.id == "selftest_python")
    packaged = CliWorkload(spec, python_executable=None)
    assert packaged.availability() == (False, "needs Python, which the packaged app does not include")
    assert CliWorkload(spec, python_executable="py.exe").availability()[0]


def bad(error="exit code 1", status="failed"):
    return WorkloadResult(status=status, error=error)


def test_a_failed_run_is_kept_and_run_once_more(db, tmp_path):
    database, sid = db
    wl = Scripted("tool_a", [ok(1.0), bad(), ok(10.0), ok(11.0)])
    summary = AutomationRunner(database, sid, [PlanItem(wl, repetitions=2, warmup_runs=1, retries=1)],
                               tmp_path / "out").run()
    runs = database.get_runs(sid, include_test=True)
    assert [(r["run_index"], r["status"], r["score"]) for r in runs] == \
        [(0, "completed", 1.0), (1, "failed", None), (1, "completed", 10.0), (2, "completed", 11.0)]
    assert runs[2]["note"] == "Retry after a failed try (failed: exit code 1)"
    assert summary.records[2].run_dir.name == "tool_a_r1_retry1" and len(wl.contexts) == 4


def test_retries_are_limited_and_skip_what_a_retry_cannot_fix(db, tmp_path):
    database, sid = db
    twice = Scripted("tool_a", [bad(), bad("timeout", "timed_out"), ok(5.0)])
    AutomationRunner(database, sid, [PlanItem(twice, repetitions=2, warmup_runs=0, retries=1)], tmp_path / "a").run()
    assert [r["status"] for r in database.get_runs(sid, "tool_a", include_test=True)] == \
        ["failed", "timed_out", "completed"]                 # one retry only, then the next run
    for result in (bad("could not start: not found"), bad("x", "invalid"), bad("x", "skipped")):
        wl = Scripted("tool_b", [result, ok(1.0)])
        AutomationRunner(database, sid, [PlanItem(wl, repetitions=1, warmup_runs=0, retries=1)], tmp_path / "b").run()
        assert len(wl.contexts) == 1
    warm = Scripted("tool_c", [bad(), ok(2.0)])              # warmups are not retried
    AutomationRunner(database, sid, [PlanItem(warm, repetitions=1, warmup_runs=1, retries=1)], tmp_path / "c").run()
    assert len(warm.contexts) == 2
    off = Scripted("tool_d", [bad()])                        # retries=0 (game plans): as before
    AutomationRunner(database, sid, [PlanItem(off, repetitions=1, warmup_runs=0)], tmp_path / "d").run()
    assert len(off.contexts) == 1


def test_a_crash_is_not_run_again(db, tmp_path):
    # Radxa Dragon Q8B, 2026-10-21: vkmark crashed in its warm-up and its run, the retry started and the board went off
    database, sid = db
    crash = bad("crashed (SIGSEGV, exit code -11)")
    crash.exit_code = -11
    wl = Scripted("vkmark", [crash, ok(1.0), ok(2.0)])
    nxt = Scripted("stress", [ok(3.0)])
    progress = []
    AutomationRunner(database, sid, [PlanItem(wl, repetitions=2, warmup_runs=1, retries=1),
                                     PlanItem(nxt, repetitions=1, warmup_runs=0)],
                     tmp_path / "o", on_progress=progress.append).run()
    assert len(wl.contexts) == 1 and len(nxt.contexts) == 1
    assert [r["status"] for r in database.get_runs(sid, "vkmark", include_test=True)] == ["failed"]
    assert any("crashed" in p and "not started" in p for p in progress)


def test_uneven_scores_get_extra_runs_until_even_or_used_up(db, tmp_path):
    database, sid = db
    wl = Scripted("tool_a", [ok(100.0), ok(100.0), ok(130.0), ok(100.0), ok(101.0), ok(99.0)])
    other = Scripted("tool_b", [ok(7.0)])
    progress = []
    AutomationRunner(database, sid, [PlanItem(wl, repetitions=3, warmup_runs=0, max_extra_runs=2),
                                     PlanItem(other, repetitions=1, warmup_runs=0, max_extra_runs=2)],
                     tmp_path / "out", on_progress=progress.append).run()
    runs = database.get_runs(sid, "tool_a", include_test=True)
    assert [r["run_index"] for r in runs] == [1, 2, 3, 4, 5]        # 2 extra runs, the 6th score is never asked
    assert runs[3]["note"].startswith("Extra run: average known only to ±39.1% (limit ±5%), extra run 1 of 2")
    assert runs[4]["note"].startswith("Extra run: average known only to ±22.")
    assert len(wl.results) == 1 and len(other.contexts) == 1         # then the next test as planned
    even = Scripted("tool_c", [ok(100.0), ok(101.0), ok(100.0)])
    AutomationRunner(database, sid, [PlanItem(even, repetitions=3, warmup_runs=0, max_extra_runs=2)],
                     tmp_path / "e").run()
    assert len(even.contexts) == 3
    two = Scripted("tool_d", [ok(1.0), ok(9.0), ok(5.0)])            # 2 scores: too few to judge
    AutomationRunner(database, sid, [PlanItem(two, repetitions=2, warmup_runs=0, max_extra_runs=2)],
                     tmp_path / "t").run()
    assert len(two.contexts) == 2


def test_the_report_tile_counts_retries_and_extra_runs():
    from app.report import _passmark_section
    run = {"benchmark_name": "passmark_cpu", "is_warmup": False, "unit": "points"}
    export = {"session": {}, "summaries": {"passmark_cpu": {"stats": {"mean": 100.0}}}, "runs": [
        {**run, "status": "failed", "note": "exit code 1"},
        {**run, "status": "completed", "note": "Retry after a failed try (failed: exit code 1)"},
        {**run, "status": "completed", "note": "x"}, {**run, "status": "completed", "note": "y"},
        {**run, "status": "completed", "note": "Extra run: the scores varied 9.0% (above 3%), extra run 1 of 2"}]}
    html = _passmark_section(export)
    assert "Run again after a failure</th><td>1 (" in html and "Extra runs</th><td>1 (" in html


def test_skip_mid_run_ends_only_that_test(db, tmp_path):
    database, sid = db
    holder = {}

    def skip_on_second(ctx):
        if ctx.run_index == 2:
            holder["runner"].skip_test()
            assert ctx.stop_event.is_set()          # the run in progress sees the skip as its stop

    x = Scripted("x", [ok(1.0), WorkloadResult(status="cancelled", error="stopped by user"), ok(9.0)],
                 on_run=skip_on_second)
    runner = AutomationRunner(database, sid, [PlanItem(x, 3, 0), PlanItem(Scripted("y", [ok(3.0)]), 1, 0)],
                              tmp_path / "o")
    holder["runner"] = runner
    summary = runner.run()
    assert not summary.stopped
    assert [(r["status"], r["note"]) for r in database.get_runs(sid)] ==         [("completed", None), ("skipped", "Skipped by the user after 1 of 3 runs"), ("completed", None)]
    assert len(x.contexts) == 2 and not x.contexts[1].stop_event.is_set()


def test_skip_during_a_pause_skips_the_test_about_to_run(db, tmp_path):
    database, sid = db
    holder = {}
    def skip_in_the_pause():                 # once x's result is stored (a slow CI machine: x outlasted 0.2 s)
        import time
        for _ in range(500):
            if database.get_runs(sid):
                break
            time.sleep(0.02)
        time.sleep(0.2)
        holder["runner"].skip_test()
    x = Scripted("x", [ok(1.0)], on_run=lambda ctx: threading.Thread(target=skip_in_the_pause, daemon=True).start())
    y = Scripted("y", [ok(3.0), ok(4.0)])
    runner = AutomationRunner(database, sid, [PlanItem(x, 1, 0), PlanItem(y, 2, 0)], tmp_path / "o",
                              cooldown_seconds=30)
    holder["runner"] = runner
    summary = runner.run()
    assert not summary.stopped and y.contexts == []
    assert [(r["status"], r["note"]) for r in database.get_runs(sid)] == \
        [("completed", None), ("skipped", "Skipped by the user before any result")]


def test_skip_as_a_run_ends_well_skips_its_other_runs(db, tmp_path):
    database, sid = db
    holder = {}
    x = Scripted("x", [ok(1.0), ok(2.0), ok(3.0)],
                 on_run=lambda ctx: holder["runner"].skip_test() if ctx.run_index == 2 else None)
    runner = AutomationRunner(database, sid, [PlanItem(x, 3, 0)], tmp_path / "o")
    holder["runner"] = runner
    runner.run()
    assert [(r["run_index"], r["status"], r["score"], r["note"]) for r in database.get_runs(sid)] == \
        [(1, "completed", 1.0, None), (2, "completed", 2.0, None),
         (3, "skipped", None, "Skipped by the user after 2 of 3 runs")]


def test_skip_with_nothing_going_on_does_nothing(db, tmp_path):
    database, sid = db
    runner = AutomationRunner(database, sid, [PlanItem(Scripted("x", [ok(1.0)]), 1, 0)], tmp_path / "o")
    assert runner.skip_test() is None
    runner.run()
    assert [r["status"] for r in database.get_runs(sid)] == ["completed"]


def test_after_skips_the_last_step_reaches_the_end(db, tmp_path):
    """Owner, 2026-10-21: two tests, each skipped while running; the bar stayed at 50 % (the count had shrunk)."""
    database, sid = db
    holder, steps, texts = {}, [], []
    skip = lambda ctx: holder["runner"].skip_test() if ctx.run_index == 1 else None
    x = Scripted("x", [WorkloadResult(status="cancelled", error="stopped")] * 3, on_run=skip)
    y = Scripted("y", [WorkloadResult(status="cancelled", error="stopped")] * 3, on_run=skip)
    runner = AutomationRunner(database, sid, [PlanItem(x, 3, 0), PlanItem(y, 3, 0)], tmp_path / "o",
                              on_step=lambda done, total, text: (steps.append((done, total)), texts.append(text)))
    holder["runner"] = runner
    assert not runner.run().stopped
    assert steps[-1][0] == steps[-1][1]
    assert "x: run 1 of 3" in texts            # the test's own runs, said once (owner 2026-12-23)


def test_marks_follow_each_test_for_its_dot(db, tmp_path):
    # owner, 2026-10-22: a dot by each test of the plan, green blinking while it runs, then green or red
    database, sid = db
    seen = []
    first = Scripted("tool_a", [ok(1.0), ok(2.0)])
    broken = Scripted("tool_b", [bad(), bad()])
    last = Scripted("tool_c", [ok(3.0)])
    plan = [PlanItem(first, repetitions=2, warmup_runs=0), PlanItem(broken, repetitions=2, warmup_runs=0),
            PlanItem(last, repetitions=1, warmup_runs=0)]
    runner = AutomationRunner(database, sid, plan, tmp_path / "o")
    for wl in (first, broken, last):
        wl.on_run = lambda ctx: seen.append(runner.marks())
    assert runner.marks() == {}
    runner.run()
    assert seen[0] == {"tool_a": "running", "tool_b": "queued", "tool_c": "queued"}   # still to come: in line
    assert seen[1] == seen[0]
    assert seen[2] == {"tool_a": "ok", "tool_b": "running", "tool_c": "queued"}
    assert seen[-1] == {"tool_a": "ok", "tool_b": "failed", "tool_c": "running"}
    assert runner.marks() == {"tool_a": "ok", "tool_b": "failed", "tool_c": "ok"}     # solid after the run


def test_not_enough_memory_is_not_tried_again(db, tmp_path):
    # Radxa Dragon Q8B, 2026-10-22: LM Studio refused the 27B model three times in a row
    database, sid = db
    wl = Scripted("llama_benchy", [bad("not enough memory: LM Studio would not load q (it needs about 19.24 GB)"),
                                   ok(1.0)])
    AutomationRunner(database, sid, [PlanItem(wl, repetitions=1, warmup_runs=0, retries=1)], tmp_path / "o").run()
    assert len(wl.contexts) == 1


@pytest.mark.parametrize("kind, runs", [("ai", 1), ("game", 3)])
def test_an_ai_warm_up_that_reaches_its_time_limit_is_not_repeated(db, tmp_path, kind, runs):
    """GEEKOM 2026-12-23: Llama 3.1 8B needs over its hour; each other run would have taken an hour to fail too.
    A game goes on: its first start may only have built its shaders."""
    database, sid = db
    wl = Scripted("slow", [WorkloadResult(status="timed_out", error="timeout after 3600 s"), ok(1.0), ok(1.0)])
    wl.benchmark_type = kind
    after = Scripted("tool_b", [ok(2.0)])
    AutomationRunner(database, sid, [PlanItem(wl, repetitions=2, warmup_runs=1, retries=1),
                                     PlanItem(after, repetitions=1, warmup_runs=0)], tmp_path / "o").run()
    assert len(wl.contexts) == runs and len(after.contexts) == 1


def test_a_test_queued_during_the_run_runs_after_the_planned_ones(db, tmp_path):
    """Queue next (owner, 2026-10-23): added while a test runs, it runs last in the same session; a test already in
    the run is not added twice; after the run nothing is queued."""
    from app.automation.journal import PlanJournal
    database, sid = db
    later = Scripted("later", [ok(5.0), ok(6.0)])
    seen = {}

    def add(ctx):
        if not seen:
            seen["queued"] = runner.queue([PlanItem(later, 1, 1), PlanItem(Scripted("a", []), 1, 0)])
            seen["marks"] = runner.marks()
            seen["order"] = runner.order()
    a = Scripted("a", [ok(1.0), ok(2.0)], on_run=add)
    journal = PlanJournal(tmp_path / "plan.json")
    journal.finish = lambda: None                       # keep the file to read it here
    runner = AutomationRunner(database, sid, [PlanItem(a, 2, 0)], tmp_path / "o", journal=journal)
    summary = runner.run()
    taken, refused = seen["queued"]
    assert [p.workload.id for p in taken] == ["later"] and refused == {"a": "already in this run"}
    assert seen["marks"]["later"] == "queued" and seen["order"] == ["a", "later"]     # the number in each dot
    assert [(r.workload_id, r.run_index, r.is_warmup) for r in summary.records] == \
        [("a", 1, False), ("a", 2, False), ("later", 0, True), ("later", 1, False)]
    assert {r["benchmark_name"] for r in database.get_runs(sid)} == {"a", "later"}
    assert [i["workload_id"] for i in json.loads((tmp_path / "plan.json").read_text())["items"]] == ["a", "later"]
    assert runner.marks()["later"] == "ok"
    assert runner.queue([PlanItem(Scripted("late", []), 1, 0)]) == ([], {"late": "the run has ended"})


def test_skip_on_a_test_in_line_takes_it_out_before_it_starts(db, tmp_path):
    """Owner, 2026-10-24: the grey Run of a test in line is Skip: it is taken out before the run reaches it."""
    from app.automation.runner import DROPPED_BY_USER
    database, sid = db
    seen = {}
    later, queued = Scripted("later", [ok(5.0)]), Scripted("extra", [ok(7.0)])

    def act(ctx):
        if not seen:
            runner.queue([PlanItem(queued, 1, 0)])
            # owner 2026-12-15: what the progress count loses when each is taken out (runs, warmups)
            seen["left"] = (runner.not_run_yet("extra"), runner.not_run_yet("later"))
            seen["running"] = runner.drop("a")
            seen["later"] = runner.drop("later")
            seen["extra"] = runner.drop("extra")
            seen["marks"] = runner.marks()
            seen["dropped_runs"] = runner.dropped_runs()
    a = Scripted("a", [ok(1.0)], on_run=act)
    runner = AutomationRunner(database, sid, [PlanItem(a, 1, 0), PlanItem(later, 2, 1)], tmp_path / "o")
    summary = runner.run()
    assert seen["running"] == "it is running: use Skip this test"
    assert seen["left"] == ((1, 0), (3, 1)) and seen["dropped_runs"] == 3    # "later" waits, still in the schedule
    assert seen["later"] is None and seen["extra"] is None
    assert seen["marks"] == {"a": "running", "later": "skipped"}
    assert later.contexts == [] and queued.contexts == []
    assert [(r.workload_id, r.result.status) for r in summary.records] == [("a", "completed"), ("later", "skipped")]
    assert summary.records[1].result.error == DROPPED_BY_USER
    assert runner.drop("a") == "the run has ended"


def test_queue_next_brings_back_a_test_skipped_in_line(db, tmp_path):
    database, sid = db
    seen = {}
    later = Scripted("later", [ok(5.0)])

    def act(ctx):
        if not seen:
            seen["drop"] = runner.drop("later")
            seen["back"] = runner.undrop("later")
            seen["again"] = runner.undrop("later")
    a = Scripted("a", [ok(1.0)], on_run=act)
    runner = AutomationRunner(database, sid, [PlanItem(a, 1, 0), PlanItem(later, 1, 0)], tmp_path / "o")
    summary = runner.run()
    assert seen == {"drop": None, "back": True, "again": False}
    assert [(r.workload_id, r.result.status) for r in summary.records] == [("a", "completed"), ("later", "completed")]
    assert runner.undrop("later") is False


def test_a_test_taken_out_of_the_line_does_not_cancel_the_shutdown(db, tmp_path):
    """Owner, 2026-10-24: Skip on the last test in line turned the shutdown off."""
    from types import SimpleNamespace
    from app.automation.runner import DROPPED_BY_USER, SKIPPED_BY_USER
    from app.ui import shutdown_after

    def rec(error):
        return SimpleNamespace(result=SimpleNamespace(error=error))
    summary = SimpleNamespace(stopped=False, records=[rec(None), rec(DROPPED_BY_USER)])
    report = tmp_path / "r.html"
    report.write_text("x")
    database = SimpleNamespace(get_runs=lambda *a, **k: [1])
    assert shutdown_after.why_not_now(database, 1, summary, report) is None
    summary.records.append(rec(SKIPPED_BY_USER))
    assert "skipped" in shutdown_after.why_not_now(database, 1, summary, report)


def test_the_cooling_wait_comes_once_before_each_test_and_is_kept_on_its_first_run(db, tmp_path):
    # trust fix 3b (owner, 2026-11-12): before every test of a line, not between the runs of one test
    database, sid = db
    asked = []

    def cool(stop, say):
        asked.append(len(asked))
        return "waited 40 s for the PC to cool: CPU 93 -> 86 C" if len(asked) == 2 else ""
    AutomationRunner(database, sid, [PlanItem(Scripted("x", [ok(1.0), ok(2.0)]), 2, 0),
                                     PlanItem(Scripted("y", [ok(3.0), ok(4.0)]), 2, 0)],
                     tmp_path / "o", cool=cool).run()
    assert len(asked) == 2
    notes = [r["note"] for r in database.get_runs(sid)]
    assert notes == [None, None, "Before it: waited 40 s for the PC to cool: CPU 93 -> 86 C", None]


def test_a_processor_test_starts_rested_after_another_test(db, tmp_path):
    # measured 2027-01-02: 7-Zip right after a heavy test was 4 % slower than after two minutes of rest
    database, sid = db
    began, ended = {}, {}

    def times(wid):
        def on_run(ctx):
            began.setdefault(wid, []).append(time.monotonic())
            ended[wid] = time.monotonic()
        return on_run
    first, cpu, gpu, web = (Scripted(w, [ok(1.0), ok(1.0)], times(w)) for w in ("first", "cpu", "gpu", "web"))
    gpu.benchmark_type, web.benchmark_type = "gpu", "web"
    said = []
    AutomationRunner(database, sid, [PlanItem(w, 2, 0) for w in (first, cpu, gpu, web)], tmp_path / "o",
                     on_progress=said.append, rest_seconds=0.6).run()
    assert began["cpu"][0] - ended["first"] >= 0.55 and began["web"][0] - ended["gpu"] >= 0.55
    assert sum(text.startswith("Rest of") for text in said) == 2      # not before the first, not for a graphics test
    notes = {(r["benchmark_name"], r["run_index"]): r["note"] for r in database.get_runs(sid) if r["note"]}
    rested = "Before it: rested, 0.6 s after the last test"
    assert notes == {("cpu", 1): rested, ("web", 1): rested}           # never between the runs of one test


@pytest.mark.parametrize("button", ["stop", "skip"])
def test_stop_and_skip_end_the_rest(db, tmp_path, button):
    database, sid = db
    a, b, c = Scripted("a", [ok(1.0)]), Scripted("b", [ok(1.0)]), Scripted("c", [ok(1.0)])
    c.benchmark_type = "gpu"
    stop = threading.Event()

    def press(text):
        if text.startswith("Rest of"):
            threading.Timer(0.1, stop.set if button == "stop" else runner.skip_test).start()
    runner = AutomationRunner(database, sid, [PlanItem(w, 1, 0) for w in (a, b, c)], tmp_path / "o", stop_event=stop,
                              on_progress=press, rest_seconds=30)
    start = time.monotonic()
    summary = runner.run()
    assert time.monotonic() - start < 10 and b.contexts == [] and a.contexts
    assert summary.stopped == (button == "stop") and bool(c.contexts) == (button == "skip")


def test_stop_during_the_cooling_wait_starts_nothing(db, tmp_path):
    database, sid = db
    stop = threading.Event()
    wl = Scripted("x", [ok(1.0)])
    summary = AutomationRunner(database, sid, [PlanItem(wl, 1, 0)], tmp_path / "o", stop_event=stop,
                               cool=lambda s, say: stop.set() or "").run()
    assert summary.stopped and wl.contexts == [] and database.get_runs(sid) == []


def test_a_first_run_far_over_its_usual_time_skips_the_rest_in_a_line_and_asks_when_alone(db, tmp_path, monkeypatch):
    """Owner, 2026-11-17 (MLPerf Llama 3.1 8B on the GEEKOM's Vega 8: over 32 min in its warm-up): a line of tests
    skips the other runs and says why; a single test asks, and goes on when the answer is yes."""
    from data import test_catalog
    monkeypatch.setitem(test_catalog.TEST_INFO, "x", {"expected_minutes": 10})
    database, sid = db

    def slow(score, minutes):
        return WorkloadResult(status="completed", score=score, unit="pts", duration_seconds=minutes * 60)
    x = Scripted("x", [slow(1.0, 25), slow(2.0, 25)])
    runner = AutomationRunner(database, sid, [PlanItem(x, 3, 1), PlanItem(Scripted("y", [ok(3.0)]), 1, 0)],
                              tmp_path / "o", ask_long=lambda text: pytest.fail("a line does not ask"))
    runner.run()
    rows = [(r["benchmark_name"], r["status"], r["note"]) for r in database.get_runs(sid)]
    # owner 2026-12-13: the line keeps one counted run after the long warm-up, so x still has a result
    assert len(x.contexts) == 2 and rows[1][:2] == ("x", "completed") and rows[2][:2] == ("x", "skipped")
    assert rows[3][:2] == ("y", "completed")
    assert rows[2][2] == "Skipped after one counted run: one run took 25 min, over 2 times its usual 10 min; its " \
                         "other 3 run(s) would take about 75 min more"
    asked = []
    monkeypatch.setattr(database, "typical_run_seconds", lambda: {})     # no own time yet: the catalog's counts
    for answer, runs in ((True, 4), (False, 2)):                        # No: one counted run is kept
        x = Scripted("x", [slow(1.0, 25)] * 4)
        sid2 = database.create_session("alone")
        AutomationRunner(database, sid2, [PlanItem(x, 3, 1)], tmp_path / "o",
                         ask_long=lambda text: asked.append(text) or answer).run()
        assert len(x.contexts) == runs
    assert len(asked) == 2 and "about 75 min more" in asked[0]
    x = Scripted("x", [slow(1.0, 15)] * 4)                      # under twice its usual time: nothing happens
    AutomationRunner(database, database.create_session("ok"), [PlanItem(x, 3, 1), PlanItem(Scripted("y", [ok(3.0)]), 1, 0)],
                     tmp_path / "o").run()
    assert len(x.contexts) == 4


def test_a_long_run_counts_this_pcs_own_time_and_only_when_the_rest_costs_over_30_min(db, tmp_path, monkeypatch):
    """Owner 2026-12-13 (StarLite, Intel N): y-cruncher 1B took 6 min against the catalog's 3 and asked; nobody may
    be asked or lose runs for a normal slow PC."""
    from data import test_catalog
    monkeypatch.setitem(test_catalog.TEST_INFO, "x", {"expected_minutes": 3})
    database, sid = db

    def slow(minutes):
        return WorkloadResult(status="completed", score=1.0, unit="pts", duration_seconds=minutes * 60)
    never = lambda text: pytest.fail("not asked")
    x = Scripted("x", [slow(6)] * 4)                     # 3 more runs add 18 min: under 30, it just goes on
    AutomationRunner(database, sid, [PlanItem(x, 3, 1)], tmp_path / "o", ask_long=never).run()
    assert len(x.contexts) == 4
    x = Scripted("x", [slow(12)] * 4)                    # 36 min more, but this PC's own time is 6 min: under 2x
    AutomationRunner(database, database.create_session("own"), [PlanItem(x, 3, 1)], tmp_path / "o",
                     ask_long=never).run()
    assert len(x.contexts) == 4


def test_a_gpu_hang_stops_the_tests_on_the_card_but_not_the_cpu_ones(db, tmp_path):
    """Owner 2026-12-15 (BC-250): after Geekbench's OpenCL hung the card, every GPU test failed for 1.5 hours."""
    database, sid = db
    hung = WorkloadResult(status="failed", error="the graphics card hung (its driver reported a GPU hang)")
    hung.error = "HW Exception by GPU node-1 reason :GPU Hang"
    gb = Scripted("gb_opencl", [hung, ok(1.0)])
    gb.benchmark_type = "gpu"
    glmark = Scripted("glmark2", [ok(5.0)])
    glmark.benchmark_type = "gpu"
    cpu = Scripted("sevenzip", [ok(9.0)])
    cpu.benchmark_type = "cpu"
    AutomationRunner(database, sid, [PlanItem(gb, 2, 0, retries=1), PlanItem(glmark, 1, 0), PlanItem(cpu, 1, 0)],
                     tmp_path / "o").run()
    runs = database.get_runs(sid)
    assert [(r["benchmark_name"], r["status"]) for r in runs] == \
        [("gb_opencl", "failed"), ("glmark2", "skipped"), ("sevenzip", "completed")]
    assert "graphics card stopped answering in gb_opencl" in runs[1]["note"] and len(gb.results) == 1


def test_a_test_that_says_it_cannot_run_here_is_not_tried_again(db, tmp_path):
    """Owner 2026-12-15 (BC-250): Blender GPU said "no GPU it can render on" four times."""
    database, sid = db
    none = WorkloadResult(status="skipped", error="Blender found no GPU it can render on")
    wl = Scripted("blender_gpu", [none, none, none, none])
    AutomationRunner(database, sid, [PlanItem(wl, 3, 1)], tmp_path / "o").run()
    assert len(database.get_runs(sid)) == 1 and len(wl.results) == 3


@pytest.mark.parametrize("why", ["settings not set: resolution: x", "settings not written as asked: resolution",
                                 "Remote Desktop session: the game was not started"])
def test_a_game_that_cannot_start_as_asked_is_tried_once(db, tmp_path, why):
    """Olares One 2026-12-23: a warm-up, 3 runs and 3 retries all said the same."""
    database, sid = db
    wl, after = Scripted("game", [bad(why)] * 7), Scripted("tool_b", [ok(2.0)])
    AutomationRunner(database, sid, [PlanItem(wl, repetitions=3, warmup_runs=1, retries=1),
                                     PlanItem(after, repetitions=1, warmup_runs=0)], tmp_path / "o").run()
    assert len(wl.contexts) == 1 and len(after.contexts) == 1


def test_an_extra_run_when_a_score_besides_the_main_one_is_not_sure(db, tmp_path):
    """Owner 2026-12-25: DiskSpd's 4K read counts as much as its sequential read, and more runs make it surer."""
    database, sid = db

    def disk(read4k):
        return WorkloadResult("completed", score=6750.0, unit="MiB/s",
                              metrics={"rnd4k_q32t1_read_iops": (read4k, "IOPS")})
    wl = Scripted("diskspd", [disk(100.0), disk(104.0), disk(106.0), disk(103.0), disk(103.0)])
    AutomationRunner(database, sid, [PlanItem(wl, repetitions=3, warmup_runs=0, max_extra_runs=2)],
                     tmp_path / "out").run()
    runs = database.get_runs(sid, "diskspd", include_test=True)
    assert [r["run_index"] for r in runs] == [1, 2, 3, 4]           # known to 7.3 %, then to 3.8 %: enough
    assert runs[3]["note"].startswith("Extra run: 4K read: average known only to ±7.3% (limit ±5%), extra run 1 of 2")


def test_a_run_whose_numbers_have_no_unit_does_not_end_the_plan():
    """Owner's PC 2026-12-27: 7-Zip gives {name: value}, and after its third run the plan was aborted:
    'float' object is not subscriptable."""
    from app.automation.runner import least_sure
    from app.automation.workload import WorkloadResult
    runs = [WorkloadResult(status="completed", score=s, unit="MIPS", metrics={"compress_mips": s, "threads": 24, "cpu": "x"})
            for s in (170000.0, 171000.0, 170500.0)]
    label, margin = least_sure("sevenzip_benchmark", runs)
    assert 0 < margin < 5


CLOSED = "the game closed before its benchmark ended"


def test_a_game_that_closes_twice_in_a_row_gets_no_more_runs(db, tmp_path):
    """Session 276, 2026-12-27: Cyberpunk 2077 crashed at all 4 starts. The warm-up is tried again too."""
    database, sid = db
    wl = Scripted("cyber", [bad(CLOSED), bad(CLOSED), ok(1.0), ok(2.0)])
    nxt = Scripted("stress", [ok(3.0)])
    progress = []
    summary = AutomationRunner(database, sid, [PlanItem(wl, repetitions=2, warmup_runs=1, retries=1),
                                               PlanItem(nxt, repetitions=1, warmup_runs=0)],
                               tmp_path / "o", on_progress=progress.append).run()
    assert len(wl.contexts) == 2 and len(nxt.contexts) == 1
    runs = database.get_runs(sid, "cyber", include_test=True)
    assert [(r["run_index"], r["is_warmup"], r["status"]) for r in runs] == [(0, 1, "failed")] * 2
    assert CLOSED + " (2 tries in a row)" in runs[1]["note"]
    assert summary.records[1].run_dir != summary.records[0].run_dir
    assert any("2 tries in a row" in p and "not started" in p for p in progress)


def test_closes_with_a_good_run_between_them_are_only_repeated(db, tmp_path):
    database, sid = db
    wl = Scripted("cyber", [bad(CLOSED), ok(1.0), bad(CLOSED), ok(10.0), bad(CLOSED), ok(11.0)])
    AutomationRunner(database, sid, [PlanItem(wl, repetitions=2, warmup_runs=1, retries=1)], tmp_path / "o").run()
    assert [(r["run_index"], r["status"]) for r in database.get_runs(sid, "cyber", include_test=True)] == \
        [(0, "failed"), (0, "completed"), (1, "failed"), (1, "completed"), (2, "failed"), (2, "completed")]
