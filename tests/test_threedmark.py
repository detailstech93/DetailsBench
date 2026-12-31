"""3DMark: each of its tests is a test of its own, its score read from the name of the file 3DMark saves (2026-12-31)."""

from datetime import datetime
from types import SimpleNamespace

import pytest

from app import trust
from app.database import Database
from app.export import build_session_export
from app.pro import threedmark
from app.report_set import display_names
from app.ui import run_tests

SINCE = datetime(2026, 1, 2, 10, 0, 0, 500)


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(tmp_path, monkeypatch):
    db = Database(str(tmp_path / "t.db"))
    sid = db.create_session("one")
    db.save_session_manifest(sid, {"benchmarks": [{"name": "d3dmark", "display_name": "3DMark", "version": "2.1"}]})
    monkeypatch.setattr("app.library.sync.after_run", lambda window, sid: None)
    return SimpleNamespace(db=db, current_session_id=sid, _ensure_session=lambda: sid, run_log=[],
                           refresh_history_screen=lambda: None)


BM = SimpleNamespace(name="d3dmark", display_name="3DMark", version="2.1", type=SimpleNamespace(value="gpu"))


def saved(folder, *names):
    folder.mkdir(exist_ok=True)
    for name in names:
        (folder / name).write_bytes(b"")
    return folder


def test_only_finished_runs_since_the_start_are_read(tmp_path):
    where = saved(tmp_path / "3DMark",
                  "3DMark-SteelNomad-1111-20260102095959.3dmark-result",       # before the start
                  "3DMark-SolarBay-3000-20260102100500.3dmark-result",
                  "3DMark-SteelNomad-2000-20260102100300.3dmark-result",
                  "3DMark-SteelNomad-FAILED-20260102100100.3dmark-result",
                  "3DMark-SomethingNew-5-20260102100100.3dmark-result",
                  "3DMark-SteelNomad-2000-20269902100300.3dmark-result", "3DMark.log")
    assert [(r["test"], r["score"]) for r in threedmark.saved_since(SINCE, where)] == \
        [("d3dmark_steel_nomad", 2000.0), ("d3dmark_solar_bay", 3000.0)]
    assert threedmark.saved_since(SINCE, tmp_path / "none") == []


def test_two_tests_become_two_results_nobody_typed(window, tmp_path, monkeypatch):
    where = saved(tmp_path / "3DMark", "3DMark-SolarBay-3000-20260102100500.3dmark-result",
                  "3DMark-SteelNomad-2000-20260102100300.3dmark-result", "3DMark-SteelNomad-2010-20260102100400.3dmark-result")
    monkeypatch.setattr(threedmark, "folder", lambda: where)
    window.run_log = SimpleNamespace(append=lambda text: None)

    def never(*a, **k):
        raise AssertionError("nothing is asked")
    sid = run_tests.record_scores(window, BM, 2, ask=never, since=SINCE)
    runs = window.db.get_runs(sid)
    assert [(r["benchmark_name"], r["score"], r["run_index"]) for r in runs] == \
        [("d3dmark_solar_bay", 3000.0, 1), ("d3dmark_steel_nomad", 2000.0, 1), ("d3dmark_steel_nomad", 2010.0, 2)]
    assert not trust.is_typed(runs) and trust.typed_reasons(runs) == ["not watched by the app"]
    export = build_session_export(window.db, sid)
    assert display_names(export)["d3dmark_solar_bay"] == "3DMark Solar Bay"
    assert [b["version"] for b in export["manifest"]["benchmarks"]] == ["2.1"] * 3     # named once each


def test_without_files_the_test_must_be_chosen(qapp):
    from app.ui.record_dialog import ScoresDialog
    d = ScoresDialog("3DMark", "#1", 1, tests=threedmark.TESTS)
    d.scores[0].setText("2000")
    d._try_accept()
    assert d.values is None and "Choose which test" in d.error.text()
    d.test.setCurrentIndex(d.test.findData("d3dmark_solar_bay"))
    d._try_accept()
    d.scores[0].setText("2000")
    d._try_accept()
    assert d.values["benchmark_name"] == "d3dmark_solar_bay"


def test_a_result_without_its_test_gets_it_later(window, monkeypatch):
    db, sid = window.db, window.current_session_id
    for n in (1, 2):
        db.create_result(sid, "d3dmark", "gpu", 2000.0 + n, "points", is_manual=True, status="completed", run_index=n,
                         note=trust.TWICE)
    window.tests_page = SimpleNamespace(entries=[])
    monkeypatch.setattr(run_tests, "show_typed", lambda window, sid, test_id, opener=None: test_id)

    def ask(*a, tests=(), test=None, **k):
        assert test == "d3dmark" and tests == threedmark.TESTS
        return {"runs": [(0, 2001.0), (1, 2002.0)], "unit": "points", "note": None, "metrics": {}, "twice": True,
                "benchmark_name": "d3dmark_steel_nomad"}
    assert run_tests.enter_scores(window, sid, "d3dmark", ask=ask) == "d3dmark_steel_nomad"
    runs = db.get_runs(sid)
    assert {r["benchmark_name"] for r in runs} == {"d3dmark_steel_nomad"} and len(runs) == 2     # the old rows give way
    assert "the test was not named" in runs[0]["note"]
    assert display_names(build_session_export(db, sid))["d3dmark_steel_nomad"] == "3DMark Steel Nomad"


def test_an_unnamed_3dmark_result_is_ranked_with_nothing():
    from app.library.compare import _scorable
    pkg = {"attribution": {}, "result": {"mean": 5.0}, "test": {"id": "d3dmark"}}
    assert not _scorable(pkg) and _scorable(dict(pkg, test={"id": "d3dmark_solar_bay"}))


def test_a_run_by_hand_says_the_power_it_ran_on(window, tmp_path, monkeypatch):
    from app import by_hand
    where = saved(tmp_path / "3DMark", "3DMark-SolarBay-3000-20260102100500.3dmark-result")
    monkeypatch.setattr(threedmark, "folder", lambda: where)
    window.run_log = SimpleNamespace(append=lambda text: None)
    power = {"on_battery": False, "mode": 3.0, "plan": "Made-up plan"}
    monkeypatch.setattr(by_hand, "read_power", lambda: power)
    sid = run_tests.record_scores(window, BM, 1, since=SINCE, power=power)
    export = build_session_export(window.db, sid)
    assert trust.power(export, "d3dmark_solar_bay")["text"] == "On charger · Best performance"
    run = window.db.get_runs(sid)[0]
    assert by_hand.plan_of(run["note"]) == "Made-up plan" and not trust.is_typed([run])


def test_a_typed_run_after_one_from_a_file_has_its_own_number(window, tmp_path, monkeypatch):
    where = saved(tmp_path / "3DMark", "3DMark-SolarBay-3000-20260102100500.3dmark-result")
    monkeypatch.setattr(threedmark, "folder", lambda: where)
    window.run_log = SimpleNamespace(append=lambda text: None)
    sid = run_tests.record_scores(window, BM, 1, since=SINCE)
    run_tests.record_scores(window, BM, 1, ask=lambda *a, **k: {
        "scores": [3010.0], "unit": "points", "note": None, "benchmark_name": "d3dmark_solar_bay"})
    assert [r["run_index"] for r in window.db.get_runs(sid, "d3dmark_solar_bay")] == [1, 2]


def test_a_press_before_the_last_run_keeps_the_test_going(window, tmp_path, monkeypatch):
    name = "3DMark-SolarBay-{}-2026010210050{}.3dmark-result"
    where = saved(tmp_path / "3DMark", name.format(3000, 1), "3DMark-SteelNomad-2000-20260102100300.3dmark-result")
    monkeypatch.setattr(threedmark, "folder", lambda: where)
    window.run_log = SimpleNamespace(append=lambda text: None)
    asked = []

    def press(save):
        return run_tests.record_scores(window, BM, 3, since=SINCE,
                                       save_now=lambda w, found, count: asked.append((dict(found), count)) or save)
    sid = window.current_session_id
    assert press(False) is None and window.db.get_runs(sid) == []
    assert asked == [({"Steel Nomad": 1, "Solar Bay": 1}, 3)]
    saved(where, name.format(3010, 2), name.format(3020, 3))
    assert press(False) == sid and len(asked) == 1                         # three of one test: finished, nothing asked
    assert [r["score"] for r in window.db.get_runs(sid, "d3dmark_solar_bay")] == [3000.0, 3010.0, 3020.0]


def test_the_question_goes_on_with_the_test_unless_told_otherwise(qapp, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    seen = {}

    def shown(box, press):
        seen.update(text=box.text(), default=box.defaultButton().text())
        next(b for b in box.buttons() if b.text() == press).click()
    for press, wanted in (("Continue the test", False), ("Save only these", True)):
        monkeypatch.setattr(QMessageBox, "exec", lambda box, p=press: shown(box, p))
        assert run_tests._save_fewer(None, {"Solar Bay": 1}, 3) is wanted
    assert "Solar Bay: 1 of 3 runs" in seen["text"] and "2 more times" in seen["text"]
    assert seen["default"] == "Continue the test"


def test_the_report_says_how_these_scores_were_read(window, tmp_path, monkeypatch):
    from app import by_hand, method
    from app.test_report import _notes, _Test
    names = [f"3DMark-SolarBay-30{n}0-2026010210050{n}.3dmark-result" for n in (1, 2)]
    where = saved(tmp_path / "3DMark", *names)
    monkeypatch.setattr(threedmark, "folder", lambda: where)
    window.run_log = SimpleNamespace(append=lambda text: None)
    power = {"on_battery": False, "mode": 3.0, "plan": "Made-up plan"}
    monkeypatch.setattr(by_hand, "read_power", lambda: power)
    run_tests.record_scores(window, BM, 2, since=SINCE, power=power)
    t = _Test(build_session_export(window.db, window.current_session_id))
    said = dict(method.rows_of(t))
    assert "not typed" in said["Score"] and "During the runs" not in said       # the power was read twice, not each second
    assert dict(_notes(t))[threedmark.FROM_FILE] == ", ".join(names)
