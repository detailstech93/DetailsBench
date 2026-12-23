"""app/playable.py: is a game playable at the tested settings."""

from app.playable import NOT, PLAYABLE, SMOOTH, UNEVEN, level, verdict
from app.run_report import render_run_report
from app.test_report import render_test_report
from tests.test_test_report import _export, _run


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
    assert why == "64 FPS on average, 95% of frames at 45 FPS or faster, 2.5 long stutters per run"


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


def test_the_reports_say_it_and_a_run_from_before_says_nothing():
    new = _export([_game(i, 64.4, 45.2) for i in (1, 2, 3)], kind="game", name="frames_sottr", mean=64.4)
    for page in (render_test_report(new), render_run_report(new)):
        assert "<b>Playable</b>: 64 FPS on average, 95% of frames at 45 FPS or faster" in page
    assert "Playable means" in render_test_report(new) and "studies with players" in render_test_report(new)
    old = _export([_game(i, 64.4) for i in (1, 2, 3)], kind="game", name="frames_sottr", mean=64.4)
    assert "layable" not in render_test_report(old) + render_run_report(old)
