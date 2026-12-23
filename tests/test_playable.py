"""app/playable.py: is a game playable at the tested settings."""

from types import SimpleNamespace

import pytest

from app.playable import MAYBE_SMOOTH, NOT, PLAYABLE, SMOOTH, UNEVEN, UNKNOWN, kept, level, verdict
from app.run_report import render_run_report
from app.test_report import render_test_report
from tests.test_test_report import _export, _run


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _game(i, fps, floor=None, sd=4.0, long=0, **more):
    r = _run(i, fps, kind="game", name="frames_sottr", unit="FPS")
    r["metrics"].update({"low_1pct_fps": {"value": 20.0}, "avg_fps": {"value": fps}})
    if floor is not None:
        r["metrics"].update({"floor_95_fps": {"value": floor}, "stdev_frametime_ms": {"value": sd},
                             "stutters": {"value": long}, "stutters_long": {"value": long}})
    r["metrics"].update({k: {"value": v} for k, v in more.items()})
    return r


def test_the_limits():
    assert level(29.9, 28, 3) == NOT and level(30, 25, 3) == PLAYABLE
    assert level(60, 50, 10.7) == SMOOTH and level(59.9, 55, 2) == PLAYABLE
    assert level(83, 39, 7) == PLAYABLE                  # RDR2: a slow last scene
    assert level(47, 20, 16) == UNEVEN and level(126, 103, 130) == UNEVEN     # slow parts; a hold of 12 seconds
    assert level(140, 105, 12) == PLAYABLE


def test_a_low_one_percent_does_not_make_a_game_unplayable():
    word, colour, why = verdict([_game(1, 64.4, 45.2, 4.7, 3), _game(2, 64.4, 45.2, 4.7, 2)])
    assert (word, colour) == (PLAYABLE, "ok")
    assert why == "64 FPS on average, 95% of frames at 45 FPS or faster, 2.5 long stutters per run (in 2 of 2 runs)"


def test_the_longest_hold_is_named_and_does_not_change_the_word():
    runs = [_game(1, 111, 91, max_frametime_ms=20), _game(2, 111, 91, max_frametime_ms=60),
            _game(3, 111, 91, long=1, max_frametime_ms=261.4)]
    word, _, why = verdict(runs)
    assert word == SMOOTH and why.endswith("0.3 long stutters per run (in 1 of 3 runs, longest 261 ms)")
    assert "stutter" not in verdict(runs[:2])[2]                    # a slow scene's 60 ms frame is not a stutter
    page = render_test_report(_export(runs, name="frames_sottr", mean=111.0))
    assert "Longest frame, ms" in page and '<td class="n">261</td>' in page
    kept_now = _kept(111, floor_95_fps=91, stdev_frametime_ms=4, stutters_long=1, max_frametime_ms=261.4)
    assert kept_now[0] == SMOOTH and kept_now[2].endswith("1.0 long stutters per run (longest 261 ms)")


def test_the_run_that_differs_is_named():
    word, _, why = verdict([_game(1, 31, 27), _game(2, 32, 27), _game(3, 29, 26)])
    assert word == PLAYABLE and why.endswith("run 3 alone: not playable")
    why = verdict([_game(1, 31, 27), _game(2, 34, 27), _game(3, 29, 26), _game(4, 29, 26)])[2]
    assert why.endswith("the runs differ: 2 playable; 2 not playable")


def test_generated_frames_do_not_make_a_game_playable():
    word, _, why = verdict([_game(1, 90, 24, rendered_fps=28.0)], [("Frame generation", "DLSS 4x")])
    assert word == NOT and "28 FPS before frame generation" in why
    assert verdict([_game(1, 90, 70)], [("DLSS frame generation", "On")]) is None       # how many were made: not known
    assert verdict([_game(1, 90, 70)], [("Frame generation", "Off")])[0] == SMOOTH
    from app.games.far_cry6 import NOT_IN_GAME         # its report had no verdict (owner's run, 2026-12-24)
    assert verdict([_game(1, 90, 70)], [("Frame generation", NOT_IN_GAME["frame_gen"])])[0] == SMOOTH


def test_the_reports_say_it_and_a_run_from_before_says_nothing():
    new = _export([_game(i, 64.4, 45.2) for i in (1, 2, 3)], kind="game", name="frames_sottr", mean=64.4)
    for page in (render_test_report(new), render_run_report(new)):
        assert "<b>Playable</b>: 64 FPS on average, 95% of frames at 45 FPS or faster" in page
    assert "Playable means" in render_test_report(new) and "studies with players" in render_test_report(new)
    old = _export([_game(i, 64.4) for i in (1, 2, 3)], kind="game", name="frames_sottr", mean=64.4)
    assert "layable" not in render_test_report(old) + render_run_report(old)


def test_a_game_without_frame_generation_gets_its_word():
    """Owner's RDR2 run, 2026-12-24: its file names no frame generation, and the report said nothing."""
    def page(name):
        run = _game(1, 74.3, 53, 5)
        run["benchmark_name"] = name
        run["note"] = "Settings used: Resolution: 1920x1080, Frame generation: not in the game's file"
        return render_test_report(_export([run], kind="game", name=name, mean=74.3))
    rdr2 = page("frames_rdr2")
    assert "<b>Smooth</b>" in rdr2 and "the game has none" in rdr2
    cyberpunk = page("cyberpunk2077_builtin_benchmark")         # it has it: not found in its file is not off
    assert "<b>Smooth</b>" not in cyberpunk and "not in the game&#x27;s file" in cyberpunk


def _kept(fps, frame_gen=False, **numbers):
    return kept({k: {"mean": v, "min": v, "max": v} for k, v in numbers.items()}, fps, frame_gen)


def test_a_library_result_from_before_says_only_what_its_numbers_settle():
    """Owner 2026-12-23. The 95% speed is never under the 99% one, which most results in the library keep."""
    assert _kept(28, p99_fps=16, stdev_frametime_ms=4)[:2] == (NOT, "bad")
    assert _kept(80.5, p99_fps=57.2, stdev_frametime_ms=2.9)[0] == SMOOTH
    assert _kept(57.7, p99_fps=42.1, stdev_frametime_ms=10.2)[0] == PLAYABLE
    assert _kept(64.5, p99_fps=39.5, stdev_frametime_ms=4.7)[0] == MAYBE_SMOOTH
    word, _, why = _kept(30.7, p99_fps=19.7, stdev_frametime_ms=7.1)
    assert word == UNKNOWN and "before the speed of 95% of the frames was kept" in why
    assert _kept(None) is None


def test_cyberpunk_from_before_kept_only_its_lows():
    """The unevenness it can have at most comes from its 1% and 0.1% lows."""
    assert _kept(140, low_1pct_fps=105, low_01pct_fps=80)[0] == SMOOTH
    assert _kept(140, low_1pct_fps=105, low_01pct_fps=2)[0] == UNKNOWN           # one long hold is possible
    assert _kept(90, low_1pct_fps=75)[0] == UNKNOWN
    # generated frames: only the made ones count, and the old lows were of the frames shown
    assert _kept(130, True, rendered_fps=43, low_1pct_fps=64.8, low_01pct_fps=60)[0] == UNKNOWN
    assert _kept(90, True, rendered_fps=28, low_1pct_fps=64)[0] == NOT
    assert _kept(90, True, low_1pct_fps=64, low_01pct_fps=60) is None


def test_a_new_library_result_has_the_report_s_words():
    now = dict(avg_fps=64.4, floor_95_fps=45.2, stdev_frametime_ms=4.7, stutters_long=3, p99_fps=30)
    assert _kept(64.4, **now) == verdict([_game(1, 64.4, 45.2, 4.7, 3)])


def test_a_new_run_s_95_percent_speed_goes_into_its_library_package():
    from app.library import games, package
    from tests.test_library_games import CP
    from tests.test_library_store import export, run
    e = export(runs=[run("cyberpunk2077_builtin_benchmark", "game", 80.0, unit="FPS", note=CP.format(up="Off", rt="Off"))])
    e["session"]["created_at"] = "2026-12-23T23:00:00"
    e["metric_summaries"] = {"cyberpunk2077_builtin_benchmark": {
        "floor_95_fps": {"mean": 70.0}, "stdev_frametime_ms": {"mean": 1.4}}}
    p, = package.build_packages(e, now="2026-12-23T23:10:00")[0]
    assert p["result"]["metrics"]["floor_95_fps"]["mean"] == 70.0
    assert games.playable(p) == (SMOOTH, "ok", "80 FPS on average, 95% of frames at 70 FPS or faster")


def test_the_library_shows_it_everywhere(qapp):
    from PySide6.QtWidgets import QLabel, QWidget
    from app.library import compare, view
    from app.ui import library_tab, results_page
    from tests.test_library_games import _game as pkg
    a, b = pkg("a", 140), pkg("b", 20)
    for p, low in ((a, 105), (b, 14)):
        p["test"]["unit"] = "FPS"
        p["result"]["metrics"] = {k: {"mean": v, "min": v, "max": v} for k, v in
                                  (("low_1pct_fps", low), ("low_01pct_fps", low - 5))}
    assert view.rows([a], "a")[0]["playable"][0] == SMOOTH
    row, = [r for r in compare.compare([a, b], ["a", "b"])["rows"]]
    assert [c["playable"][0] for c in row["cells"]] == [SMOOTH, NOT]
    assert "Not playable" in compare.report_html(compare.compare([a, b], ["a", "b"]))
    assert compare.ranking([a, b], compare._test_key(a))["rows"][0]["cells"][1]["playable"][0] == NOT
    lib = QWidget()
    lib.results, lib.names = [a, b], {}
    page = results_page.ResultsPage(lib, lambda: None)
    card = page._compare_card(row, ["A", "B"], ["#fff", "#fff"])
    said = {w.text(): w.property("tone") for w in card.findChildren(QLabel)}
    assert said[SMOOTH] == "ok" and said[NOT] == "bad"
    item = library_tab.LibraryTab._item(None, view.rows([b], "b")[0])
    at = library_tab.COLUMNS.index("Playable")
    assert item.text(at) == NOT and item.toolTip(at) == "Not playable: 20 FPS on average"


def test_my_runs_says_it_for_old_runs_too(qapp, monkeypatch):
    from PySide6.QtWidgets import QLabel
    from app import export, report_set
    from app.ui import results_page
    old = _export([_game(i, 64.4) for i in (1, 2, 3)], kind="game", name="frames_sottr", mean=64.4)
    old["metric_summaries"] = {"frames_sottr": {"p99_fps": {"mean": 39.5}, "stdev_frametime_ms": {"mean": 4.7}}}
    monkeypatch.setattr(export, "build_session_export", lambda db, sid, listed=None: old)
    monkeypatch.setattr(report_set, "tested_names", lambda e: ["frames_sottr"])
    monkeypatch.setattr(report_set, "one_test", lambda e, n: e)
    cursor = SimpleNamespace(execute=lambda *a: None, fetchall=lambda: [(1,)])
    db = SimpleNamespace(_get_connection=lambda: SimpleNamespace(cursor=lambda: cursor),
                         search_sessions=lambda include_test: [{"id": 1}])
    run, = results_page.my_runs(db)
    assert run["tests"][0]["playable"][0] == MAYBE_SMOOTH
    card = results_page.RunCard(run, lambda sid: None, True)
    assert MAYBE_SMOOTH in [w.text() for w in card.findChildren(QLabel)]
    window = results_page.ResultDialog("SOTTR", run["tests"])
    assert any(w.text().startswith("Playable, maybe smooth: 64 FPS") for w in window.findChildren(QLabel))


def test_the_phone_says_it(tmp_path):
    from app.ui.remote_control import _playable, report_title
    db = SimpleNamespace(get_result_metrics=lambda i: {"floor_95_fps": (22.0, "FPS"), "stdev_frametime_ms": (9.0, "ms")})
    assert _playable(db, "cp", [{"id": 1, "score": 35.0, "unit": "FPS"}]) == [UNEVEN, "care"]
    assert _playable(db, "7zip", [{"id": 1, "score": 35.0, "unit": "MIPS"}]) is None
    new = _export([_game(1, 64.4, 45.2)], kind="game", name="frames_sottr", mean=64.4)
    (tmp_path / "r.html").write_text(render_test_report(new), encoding="utf-8")
    assert report_title(tmp_path / "r.html").endswith(" · Playable")
