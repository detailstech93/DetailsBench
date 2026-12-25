"""One more run offered after typed scores whose average is not sure enough (owner 2026-12-25)."""

from types import SimpleNamespace as NS

import pytest
from PySide6.QtWidgets import QApplication

from app.automation.workload import Workload, WorkloadResult
from app.database import Database
from app.profiles import RunProfile
from app.ui import reports_folder, run_tests
from app.ui.automation_panel import AutomationPanel


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class PageOnly(Workload):
    """Like Geekbench AI: prints no score, only its result page."""
    id, display_name, benchmark_type, typed_score = "page_only", "Page only", "cpu", True
    timeout_seconds, verified = 30, True

    def __init__(self):
        self.ran = []

    def availability(self):
        return True, ""

    def version(self):
        return "1"

    def run(self, ctx):
        self.ran.append((ctx.run_index, ctx.output_dir.parent.name))
        return WorkloadResult(status="invalid", error=f"no score printed: https://browser.geekbench.com/ai/v1/{ctx.run_index}")


@pytest.fixture
def rig(qapp, tmp_path, monkeypatch):
    from app.library import sync
    wl, db = PageOnly(), Database(str(tmp_path / "a.db"))
    panel = AutomationPanel(db, lambda: RunProfile(name="q", repetitions=3, warmup_runs=0, cooldown_seconds=0),
                            lambda: {}, loader=lambda: ([wl], []), output_root=tmp_path / "runs")
    panel.confirm = lambda text: True
    panel.telemetry_box.setChecked(False)
    r = NS(wl=wl, db=db, panel=panel, offers=[], sent=[], reports=[], opened=[], asked=[], after=[], before=[], answer=True)
    r.window = NS(db=db, automation_panel=panel, status_label=NS(setText=lambda t: None), tests_page=NS(
        open_url=r.opened.append, offer_record=lambda text, fn, then, more=False: r.offers.append((fn, then)),
        offer_report=lambda fn: None, watch=lambda *a, **k: None))
    monkeypatch.setattr(sync, "after_run", lambda w, sid: r.sent.append(len(typed(r, sid))))
    monkeypatch.setattr(reports_folder, "folder", lambda w: tmp_path)
    monkeypatch.setattr(run_tests, "write_report", lambda db, sid, *a, **k: r.reports.append(len(typed(r, sid))) or "r")
    monkeypatch.setattr(run_tests, "ask_more", lambda w, name, why, nth: r.asked.append((why, nth)) or r.answer)
    monkeypatch.setattr(run_tests, "when_free", lambda w, start: (panel.worker.wait(20000), start(w)))
    panel.start_plan(tools_ready=True, workloads=[wl])
    finish(qapp, panel)
    r.sid = panel.last_session_id
    return r


def typed(r, sid):
    return [x for x in r.db.get_runs(sid, "page_only", include_test=True) if x["is_manual"]]


def finish(qapp, panel):
    assert panel.worker.wait(20000)
    qapp.processEvents()


def enter(r):
    fn, then = r.offers.pop(0)
    fn()
    then(False)


@pytest.fixture
def typing(rig, monkeypatch):
    def start(*scores):
        """The run's follow-up; each time scores are asked, the next ones are typed (None: cancelled)."""
        left = list(scores)

        def ask(window, name, label, count, links, **k):
            got = left.pop(0)
            rig.before.append(k.get("earlier"))
            return got and {"scores": got, "runs": list(enumerate(got)), "unit": "points", "note": None}
        monkeypatch.setattr(run_tests, "_ask_scores", ask)
        entry = NS(id="page_only", name="Page only", ref=rig.wl)
        run_tests.typed_followup(rig.window, entry, rig.sid, opener=lambda p: None, after=rig.after.append)
        enter(rig)
        return rig
    return start


def test_uneven_typed_scores_get_one_more_run_in_the_same_session_twice_at_most(qapp, typing):
    r = typing([100.0, 110.0, 120.0], [90.0], [130.0])
    assert r.asked == [("average known only to ±22.6%", 1)] and r.reports == r.sent == r.after == []
    finish(qapp, r.panel)
    assert r.opened[3:] == ["https://browser.geekbench.com/ai/v1/4"]        # only the new run's page
    enter(r)
    finish(qapp, r.panel)
    enter(r)
    # an extra run's score is checked against the ones typed before it
    assert r.before == [None, {"": [100, 110, 120]}, {"": [100, 110, 120, 90]}]
    assert [n for _, n in r.asked] == [1, 2] and not r.offers               # never a third
    assert [i for i, _ in r.wl.ran] == [1, 2, 3, 4, 5] and len({f for _, f in r.wl.ran}) == 1       # one run folder
    rows = typed(r, r.sid)
    assert [(x["run_index"], x["score"]) for x in rows] == [(1, 100), (2, 110), (3, 120), (4, 90), (5, 130)]
    assert rows[3]["note"].startswith("Extra run: average known only to ±22.6%, extra run 1 of 2; typed from ")
    assert len(r.db.get_sessions(include_test=True)) == 1
    assert r.reports == r.sent == [5] and r.after == [False]                # written once, with every run


def test_even_scores_or_two_runs_ask_nothing(typing):
    r = typing([100.0, 100.5, 101.0])
    assert r.asked == [] and r.reports == r.sent == [3] and r.after == [False]


def test_two_typed_scores_ask_nothing(typing):
    r = typing([100.0, 150.0])
    assert r.asked == [] and r.reports == [2] and r.after == [False]


def test_keeping_the_scores_writes_the_report_at_once(rig, typing):
    rig.answer = False
    r = typing([100.0, 110.0, 120.0])
    assert len(r.wl.ran) == 3 and r.reports == r.sent == [3] and r.after == [False]


def test_an_extra_run_whose_score_is_not_typed_leaves_the_first_ones(qapp, typing):
    r = typing([100.0, 110.0, 120.0], None)
    finish(qapp, r.panel)
    enter(r)
    assert r.reports == r.sent == [3] and r.after == [False]


def test_an_extra_run_that_cannot_start_still_writes_the_report(rig, typing, monkeypatch):
    monkeypatch.setattr(rig.panel, "_rest_check", lambda *a: (False, None))         # Stop in the rest check
    r = typing([100.0, 110.0, 120.0])
    assert len(r.wl.ran) == 3 and r.reports == r.sent == [3] and r.after == [True]
    assert r.panel.on_plan_finished is None
