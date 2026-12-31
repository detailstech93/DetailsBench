"""PugetBench for Creators: a typed score per application, its own report section, and never inside a run of several
tests (REAL temporary database and window code; only the dialog answers and message boxes are faked)."""

import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication

from app.benchmark_manager import BenchmarkInfo, BenchmarkStatus, BenchmarkType
from app.catalog import MANUAL
from app.database import Database
from app.pro import pugetbench
from app.ui.main_window import MainWindow
from app.ui.record_dialog import PugetResultDialog
from app.ui import run_tests
from app.ui.tests_page import TestsPage
from tests.test_tests_screen_ui import entry

PUGET = BenchmarkInfo(name="pugetbench_creators", display_name="PugetBench for Creators", type=BenchmarkType.SYNTHETIC,
                      status=BenchmarkStatus.READY_MANUAL, version="1.4.2", architecture="x64")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


def library(id="pugetbench_creators", ref=PUGET):
    return entry(id, mode=MANUAL, source="library", ref=ref)


def test_the_dialog_stores_one_test_per_application(qapp):
    d = PugetResultDialog("new session", "1.4.2")
    d.puget.application.setCurrentText("Premiere Pro")
    d.score.setText("1234")
    d.puget.app_version.setText("Premiere Pro 25.5")
    d._try_accept()
    assert d.values is None and "version" in d.error.text()         # 2.0 and 1.x are two score scales
    d.puget.version.setText("Puget Bench for Premiere Pro Version 2.0.2")
    d._try_accept()
    assert d.values is None and "preset" in d.error.text()
    d.puget.preset.setCurrentText("Standard")
    d._try_accept()
    assert d.values["benchmark_version"] == "2.0.2"
    assert d.values["benchmark_name"] == "pugetbench_premiere_pro" and d.values["score"] == 1234.0
    assert d.values["note"] == ("Entered by: you (typed from PugetBench's results screen); PugetBench version: 1.4.2; "
                                "Benchmark version: 2.0.2; "
                                "Application version: Premiere Pro 25.5; Preset: Standard")
    empty = PugetResultDialog("new session", None)
    empty.puget.version.setText("1.0.7")
    empty.puget.preset.setCurrentText("Standard")
    empty._try_accept()
    assert empty.values is None and "enter the score" in empty.error.text()     # no score is never stored


def test_typed_scores_go_into_the_report_with_their_own_section(qapp, tmp_path):
    db = Database(str(tmp_path / "p.db"))
    with patch.object(MainWindow, "start_scan"):
        w = MainWindow(db, {})
    try:
        w.automation_panel.output_root = tmp_path / "automation_runs"
        for app, score in (("pugetbench_photoshop", 9876.0), ("pugetbench_premiere_pro", 1234.0)):
            answer = {"scores": [score], "unit": "points",
                      "benchmark_name": app, "display_name": app,
                      "note": pugetbench.note_text("1.4.2", "27.0", "Standard")}
            opened = []
            with patch.object(run_tests, "_ask_scores", return_value=answer), \
                    patch("app.manifest.git_commit", return_value="c" * 40):
                path = run_tests.record_and_report(w, library(), opener=opened.append)
        runs = db.get_runs(w.current_session_id)
        assert [(r["benchmark_name"], r["score"], r["is_manual"]) for r in runs] == \
            [("pugetbench_photoshop", 9876.0, 1), ("pugetbench_premiere_pro", 1234.0, 1)]
        assert opened == [path] and path.parent == tmp_path / "reports"
        html = path.read_text(encoding="utf-8")
        assert "Typed by you" in html and "Typed, not watched" in html and "The app did not watch this run." in html      # the one-test report (plan 4.4)
        # each typed score gets its own report, named after the test and the time (owner, 2026-10-20)
        assert "1,234" in html and "9,876" not in html and "PugetBench version" in html   # the other one: its own
        assert path.name.startswith("pugetbench_premiere_pro_") or path.name.startswith("PugetBench")
        assert "Over time" not in html          # typed in: no readings were taken
        with patch.object(run_tests, "_ask_scores", return_value=None):         # cancelled: nothing, no report
            assert run_tests.record_and_report(w, library(), opener=opened.append) is False     # still waits
    finally:
        with patch.object(w.automation_panel, "shutdown"):
            w.close()


def test_a_test_waiting_for_a_typed_score_never_runs_with_others(qapp):
    puget, auto, game = library(), entry("a"), entry("s", source="steam")
    assert run_tests.leave_out_typed([puget]) == ([puget], [])                     # alone: it runs
    assert run_tests.leave_out_typed([auto, puget, game]) == ([auto, game], [puget])
    page = TestsPage()
    page.set_entries([auto, puget])
    page.select_all_installed()
    assert page.selected_ids() == ["a"]

    class Window:
        status_label = type("L", (), {"setText": lambda self, t: None})()
    with patch.object(run_tests, "QMessageBox") as box, patch.object(run_tests, "start_other") as other:
        assert not run_tests.start_tests(Window(), [puget, library("geekbench6_cpu", ref=None)],
                                         licenses=lambda w, e: e)
    assert "only run one at a time" in box.information.call_args[0][2] and not other.called


def _named(tmp_path):
    db = Database(str(tmp_path / "n.db"))
    sid = db.create_session("one")
    db.save_session_manifest(sid, {"benchmarks": [{"name": "pugetbench_creators", "display_name": "PugetBench for Creators",
                                                   "version": "1.4.2"}]})
    return db, sid, SimpleNamespace(db=db, current_session_id=sid, _ensure_session=lambda: sid,
                                    run_log=SimpleNamespace(append=lambda text: None), refresh_history_screen=lambda: None,
                                    tests_page=SimpleNamespace(entries=[]))


BM = SimpleNamespace(name="pugetbench_creators", display_name="PugetBench", version="1.4.2",
                     type=SimpleNamespace(value="synthetic"))
READ = {"on_battery": False, "mode": 2.0, "plan": "Made-up plan"}


def _answer(preset="Standard", version="1.0.3", scores=(100.0, 101.0, 102.0)):
    return {"scores": list(scores), "runs": list(enumerate(scores)), "unit": "points", "benchmark_name": "pugetbench_photoshop",
            "benchmark_version": version, "note": pugetbench.note_text("1.4.2", "27.0", preset, "", version)}


def test_the_report_and_the_library_say_which_benchmark_and_which_power(tmp_path, monkeypatch):
    from app import by_hand, trust
    from app.export import build_session_export
    from app.library.package import _display_name, fingerprint_of, run_context
    from app.test_report import _Test, _header
    monkeypatch.setattr("app.library.sync.after_run", lambda window, sid: None)
    db, sid, window = _named(tmp_path)
    monkeypatch.setattr(by_hand, "read_power", lambda: dict(READ, mode=3.0))        # switched while it ran
    run_tests.record_scores(window, BM, 3, ask=lambda *a, **k: _answer(), power=READ)
    export = build_session_export(db, sid)
    assert {r["benchmark_version"] for r in db.get_runs(sid)} == {"1.0.3"}
    assert trust.power(export, "pugetbench_photoshop")["text"] == "On charger · power mode changed"
    t = _Test(export)
    head = _header(t)
    assert t.title == "PugetBench Photoshop" and "v1.0.3" in head and "Made-up plan" in head
    assert trust.typed_reasons(t.done) == ["typed score, not watched by the app"]     # two readings are no watching
    note = t.done[-1]["note"]
    assert run_context({}, {}, None, note)["power_plan"] == "Made-up plan"
    assert _display_name({}, "pugetbench_photoshop") == "PugetBench Photoshop"         # a session from before
    settings = [pugetbench.group_settings(_answer(*a)["note"]) for a in (("Standard", "1.0.3"), ("Extended", "1.0.3"),
                                                                         ("Standard", "2.0.2"))]
    assert settings[0] == {} and len({fingerprint_of("x", s) for s in settings}) == 3


def test_a_score_saved_without_the_version_gets_it_when_corrected(tmp_path, monkeypatch):
    from app.trust import TWICE
    db, sid, window = _named(tmp_path)
    old = pugetbench.note_text("1.4.2", "27.0", "Standard", "Puget Bench for Photoshop Version 1.0.3") + "; " + TWICE
    db.create_result(sid, "pugetbench_photoshop", "synthetic", 100.0, "points", benchmark_version="1.4.2", is_manual=True,
                     status="completed", run_index=0, note=old)
    seen = {}

    def ask(*a, **k):
        seen.update(k)
        return _answer(scores=(100.0,))
    monkeypatch.setattr(run_tests, "show_typed", lambda *a: None)
    run_tests.enter_scores(window, sid, "pugetbench_photoshop", ask=ask, name="PugetBench Photoshop")
    row = db.get_runs(sid, "pugetbench_photoshop")[-1]
    assert row["benchmark_version"] == "1.0.3" and "Benchmark version was empty" in row["note"]
    assert row["note"].count("Preset: ") == 1 and row["score"] == 100.0
    assert seen["application"] == "Photoshop" and seen["puget_saved"]["Note"].endswith("1.0.3")


def test_what_was_noted_fills_the_version(qapp):
    from app.ui.record_dialog import ScoresDialog
    d = ScoresDialog("x", "#1", 1, puget=True, application="DaVinci Resolve",
                     puget_saved={"Note": "Puget Bench for DaVinci Resolve Version 2.1.1", "Preset": "Extended"})
    assert (d.puget.application.currentText(), d.puget.version.text(), d.puget.preset.currentData()) == \
        ("DaVinci Resolve", "2.1.1", "Extended")


def test_power_this_pc_does_not_tell_is_not_said():
    from app import by_hand
    none = {"on_battery": None, "mode": None, "plan": None}
    assert by_hand.metrics(none, none) == {} and by_hand.with_power(None, none, none) is None
    assert by_hand.plan_of(by_hand.with_power("a: b", READ, dict(READ, plan="Other"))) == "Made-up plan, then Other"
