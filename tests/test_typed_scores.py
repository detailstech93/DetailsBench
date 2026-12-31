"""Tests whose score is typed, run several times (owner, 2026-10-21): how many runs first, one field per run,
each score stored as a measured MANUAL run so the report averages them."""

import sys
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from app.ui import run_tests
from app.ui.record_dialog import ScoresDialog


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


def twice(d, ask=None):
    """OK, then the same scores typed once more, as the window asks."""
    d.ask = ask or (lambda text: pytest.fail(f"asked: {text}"))
    before = [f.text() for f in d.seconds + d.scores]
    d._try_accept()
    if d.first is not None and d.values is None:
        assert [f.text() for f in d.seconds + d.scores] == [""] * len(before)
        for field, text in zip(d.seconds + d.scores, before):
            field.setText(text)
        d._try_accept()


def geekbench_ai(rows, **more):
    """The window with these (Single, Half, Quantized) scores in it."""
    d = ScoresDialog("Geekbench AI", "#241", len(rows), metric=(("s", "Single Precision"), ("h", "Half Precision")),
                     score_label="Quantized", **more)
    fill(d, rows)
    return d


def fill(d, rows):
    for n, (s, h, q) in enumerate(rows):
        for field, v in zip((d.seconds[2 * n], d.seconds[2 * n + 1], d.scores[n]), (s, h, q)):
            field.setText(str(v))


CPU = [(6048, 2154, 10104), (6100, 2120, 10050), (5990, 2200, 10200)]      # Olares s241: Half under Single
NPU = [(8571, 10438, 16375), (8795, 10399, 16240), (8722, 10398, 16286)]     # Olares s240: Half above Single


def test_scores_count_once_typed_twice_the_same(qapp):
    for rows in (CPU, NPU):
        d = geekbench_ai(rows)
        twice(d)
        assert d.values["scores"] == [q for _, _, q in rows] and d.values["twice"] is True
        assert d.values["metrics"][1] == {"s": rows[1][0], "h": rows[1][1]}


def test_a_score_typed_differently_the_second_time_is_asked_for_again(qapp):
    d = geekbench_ai(CPU)
    d._try_accept()
    fill(d, [CPU[0], (6100, 2210, 10050), CPU[2]])          # 2120 the first time
    d._try_accept()
    assert d.values is None
    assert d.error.text() == "Run 2, Half Precision: 2,120 first, 2,210 now. Type the one on the page"
    assert d.seconds[3].text() == "" and d.seconds[2].text() == "6100"         # only that one is asked for
    d.seconds[3].setText("2120")
    d._try_accept()
    assert d.values is None                                  # not the same as the last one yet
    d.seconds[3].setText("2120")
    d._try_accept()
    assert d.values["metrics"][1]["h"] == 2120


def test_the_library_and_the_general_report_say_a_result_was_typed():
    from app.library import view
    from app.run_report import render_run_report
    from tests.test_library_failures import packages, session, tried

    def shown(manual):
        runs = [dict(r, is_manual=manual) for r in
                tried("geekbench6_cpu", "cpu", *[("completed", 18000.0 + i, "typed twice") for i in range(3)])]
        (p,) = packages(runs)
        (row,) = view.rows([dict(p, deleted=None)], p["attribution"]["part_key"])
        return p["result"].get("typed"), row["accuracy"], render_run_report(session(runs))
    typed, line, report = shown(True)
    assert typed is True and line.endswith("; Typed by you") and "Typed by you" in report
    typed, line, report = shown(False)
    assert typed is None and "Typed by you" not in line + report


def test_swapped_and_far_scores_are_asked_about_and_can_be_right(qapp):
    said = []
    d = geekbench_ai([CPU[0], (2120, 6100, 10050), CPU[2]])
    d.ask = lambda text: said.append(text) and False
    d._try_accept()
    assert said == ["Run 2: Single Precision 2,120 and Half Precision 6,100 look swapped"]
    assert d.values is None and d.first is None and d.seconds[2].text() == "2120"         # to be corrected
    said.clear()
    d = geekbench_ai([CPU[0], CPU[1], (5990, 2200, 1020)])
    twice(d, ask=lambda text: said.append(text) or True)
    assert said == ["Run 3: Quantized 1,020 is far from the other runs (about 10,050)"]      # asked once only
    assert d.values["scores"][2] == 1020


def test_two_runs_and_an_extra_run_are_checked_too(qapp):
    said = []
    d = geekbench_ai([CPU[0], (2120, 6100, 10050)])
    d.ask = lambda text: said.append(text) and False
    d._try_accept()
    assert said == ["Single Precision: 6,048 in run 1, 2,120 in run 2\nHalf Precision: 2,154 in run 1, 6,100 in run 2"]
    said.clear()
    before = {k: [r[i] for r in CPU] for i, k in enumerate(("s", "h", ""))}
    d = geekbench_ai([(2150, 6010, 10110)], earlier=before)
    d.ask = lambda text: said.append(text) and False
    d._try_accept()
    assert said == ["Run 1: Single Precision 2,150 and Half Precision 6,010 look swapped"]
    d = geekbench_ai([(2150, 6010, 10110)])                   # nothing to compare a lone run with
    twice(d)
    assert d.values


def test_one_field_per_run_empty_ones_skipped_and_only_numbers(qapp):
    d = ScoresDialog("Speedometer 3", "#4", 3, "score", links=["https://x/1"])
    assert len(d.scores) == 3 and d.unit.text() == "score"
    d._try_accept()
    assert d.values is None and "at least one" in d.error.text()
    d.scores[0].setText("31,5")
    d.scores[2].setText("abc")
    d._try_accept()
    assert d.values is None and d.error.text().startswith("Run 3:")
    d.scores[2].setText("33")
    twice(d)
    assert d.values["scores"] == [31.5, 33.0] and d.values["runs"] == [(0, 31.5), (2, 33.0)]


def test_geekbench_cpu_gets_its_single_core_score_beside_each_run(qapp):
    d = ScoresDialog("Geekbench 6 (CPU)", "#4", 2, metric=("single_core_score", "Single-Core"), score_label="Multi-Core")
    assert len(d.seconds) == 2
    d.seconds[0].setText("2900")
    d._try_accept()
    assert d.values is None and "score too" in d.error.text()           # a Single-Core alone is not a run
    d.scores[0].setText("21000")
    d.scores[1].setText("21500")
    d.seconds[1].setText("x")
    d._try_accept()
    assert d.values is None and d.error.text().startswith("Run 2, Single-Core:")
    d.seconds[1].setText("")
    twice(d)
    assert d.values["scores"] == [21000.0, 21500.0] and d.values["metrics"] == {0: {"single_core_score": 2900.0}}
    # Fedora s8, 2026-11-19: the two numbers were typed swapped (1990 as Multi-Core, 7996 as Single-Core)
    d.values = None
    d.scores[0].setText("1990")
    d.seconds[0].setText("7996")
    d._try_accept()
    assert d.values is None and "swapped" in d.error.text()


def test_pugetbench_keeps_its_application_and_details(qapp):
    from app.pro import pugetbench
    d = ScoresDialog("PugetBench", "#4", 2, puget=True, puget_version="1.2")
    d.puget.application.setCurrentIndex(0)
    d.puget.version.setText("1.0.3")
    d.puget.preset.setCurrentText("Standard")
    d.scores[0].setText("1000")
    d.scores[1].setText("1100")
    twice(d)
    app = pugetbench.TESTS[0][1]
    assert d.values["benchmark_name"] == pugetbench.test_for(app) and d.values["scores"] == [1000.0, 1100.0]


class Db:
    def get_session_manifest(self, sid):
        return None

    def __init__(self):
        self.rows = []

    def get_runs(self, sid, name=None, include_test=False):
        return [r for r in self.rows if r[1] == name]

    def create_result(self, *a, **k):
        self.rows.append((a[0], a[1], a[3], k))


def _window():
    log = []
    return SimpleNamespace(current_session_id=None, db=Db(), run_log=SimpleNamespace(append=log.append), log=log,
                           _ensure_session=lambda: 9, refresh_history_screen=lambda: None)


def test_every_typed_score_is_its_own_measured_manual_run():
    w = _window()
    bm = SimpleNamespace(name="speedometer", display_name="Speedometer 3", version="3.1",
                         type=SimpleNamespace(value="web"))
    seen = []

    def ask(window, name, label, count, puget=False, puget_version=None):
        seen.append((name, label, count, puget))
        return {"scores": [30.0, 31.0, 32.0], "unit": "score", "note": "Chrome"}
    assert run_tests.record_scores(w, bm, 3, ask=ask) == 9
    assert seen == [("Speedometer 3", "new session", 3, False)]
    assert [(r[2], r[3]["run_index"], r[3]["is_manual"], r[3]["status"], r[3]["is_warmup"]) for r in w.db.rows] == \
        [(30.0, 0, True, "completed", False), (31.0, 1, True, "completed", False), (32.0, 2, True, "completed", False)]
    assert run_tests.record_scores(w, bm, 3, ask=lambda *a, **k: None) is None and len(w.db.rows) == 3


def test_typed_scores_are_sent_to_the_library(monkeypatch):
    """GEEKOM, 2026-11-18: 3DMark typed in a manual session never reached the library."""
    from app.library import sync
    sent = []
    monkeypatch.setattr(sync, "after_run", lambda window, sid: sent.append(sid))
    bm = SimpleNamespace(name="d3dmark", display_name="3DMark", version="1", type=SimpleNamespace(value="gpu"))
    run_tests.record_scores(_window(), bm, 1, ask=lambda *a, **k: {"scores": [5.0], "unit": "points", "note": ""})
    assert sent == [9]


def test_a_typed_test_asks_how_many_runs_before_it_starts(monkeypatch):
    launched, offered = [], []
    w = SimpleNamespace(automation_panel=SimpleNamespace(is_running=lambda: False),
                        frame_panel=SimpleNamespace(is_running=lambda: False),
                        _on_launch_clicked=launched.append,
                        tests_page=SimpleNamespace(offer_record=lambda text, fn, *after: offered.append(text)))
    e = SimpleNamespace(source="library", id="speedometer", name="Speedometer 3", ref="bm")
    monkeypatch.setattr(run_tests, "ask_count", lambda window, name: None)
    assert not run_tests.start_other(w, e) and launched == []
    monkeypatch.setattr(run_tests, "ask_count", lambda window, name: 3)
    assert run_tests.start_other(w, e) and launched == ["bm"] and "3 times" in offered[0]


def test_the_score_window_draws_without_an_error(qapp, monkeypatch):
    # Fedora, 2026-11-19: "'tuple' object is not callable" at every cursor blink while the Geekbench 6 scores were
    # typed: the dialog's own "metric" hid QWidget.metric(), which Qt calls when it paints
    errors = []
    monkeypatch.setattr(sys, "excepthook", lambda t, v, tb: errors.append(f"{t.__name__}: {v}"))
    for metric in (None, ("single_core_score", "Single-Core")):
        d = ScoresDialog("Geekbench 6", "#1", 3, links=["https://browser.geekbench.com/v6/cpu/1"], metric=metric)
        d.grab()
        d.close()
    assert errors == []
