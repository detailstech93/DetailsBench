"""How it was measured: the last section of every report, from what the run stored (nothing of this PC read)."""

import re

from app.battery_report import render_three
from app.run_report import render_run_report
from app.test_report import render_test_report
from tests.test_run_report import _two
from tests.test_stress import _stress_export
from tests.test_test_report import _export, _run, _ycruncher


def _said(page):
    """{line: text} of the section; it is the last one of the page."""
    assert page.count("How it was measured") == 1
    part = page.split("How it was measured")[1]
    assert "<details" not in part and "http" not in part
    return dict(re.findall(r"<tr><td>(.*?)</td><td>(.*?)</td></tr>", part))


def test_three_quiet_runs_say_their_count_warm_up_and_limits():
    said = _said(render_test_report(_ycruncher()))
    assert said["Counted runs"] == "3, the result is their average" and said["Warm-up"] == "1 run first, not counted"
    assert said["Trusted means"].startswith("3 or more runs that differ 3% or less")
    assert "over 1% with 95% confidence" in said["Real difference"]
    assert said["During the runs"] == "load, temperature, power read about once a second"      # no clock average here
    assert "Other programs" not in said                 # their use was not stored: not claimed
    assert not {"Extra runs", "Failed runs", "Left out", "Cooling"} & set(said)
    assert "graphics driver" not in said["Can change it"]


def test_what_happened_in_the_run_is_said():
    runs = [_run(i, 19.3) for i in (1, 2, 3, 4)]
    runs[0]["note"] = "Retry after a failed try (failed: exit code 1)"
    runs[3]["note"] = "Extra run: the scores varied 4.0% (above 3%), extra run 1 of 2; Before it: waited 40 s for the PC to cool: CPU 95 -> 80 C, rested, 120 s after the last test"
    for r in runs:
        r["metrics"]["tel_cpu_other_avg"] = {"value": 0.4}
    said = _said(render_test_report(_export(runs)))
    assert said["Counted runs"].startswith("4,") and said["Warm-up"] == "none"
    assert said["Extra runs"].startswith("1 added") and said["Failed runs"].startswith("1 run once more")
    assert said["Cooling"] == "waited for the PC to cool before 1 run" and "Other programs" in said
    assert said["Rest before it"] == "it started 2 min after the last test ended"


def test_one_run_says_why_the_others_were_left_out():
    skipped = _run(2, None, status="skipped")
    skipped["note"] = "Skipped after one counted run: one run took 85 min"
    said = _said(render_test_report(_export([_run(1, 22.4), skipped])))
    assert said["Counted runs"] == "1, so how much runs differ is not known" and "one run took 85 min" in said["Left out"]


def test_a_game_whose_settings_changed_between_runs_says_so():
    runs = [_run(i, 60.0, kind="game", name="frames_sottr", unit="FPS") for i in (1, 2, 3)]
    for r in runs:
        r["note"] = "Settings used: Preset: High"
    said = _said(render_test_report(_export(runs, name="frames_sottr")))
    assert said["Game settings"] == "kept with every run, the same in all" and "game updates" in said["Can change it"]
    runs[2]["note"] = "Settings used: Preset: Low"
    assert "NOT the same" in _said(render_test_report(_export(runs, name="frames_sottr")))["Game settings"]


def test_stress_summary_and_battery_have_their_own_lines():
    stress = _said(render_test_report(_stress_export({"cpu_stability": (99.0, "%"), "stress_minutes": (10, "min")}, {})))
    assert "97% or more" in stress["Stable means"] and "Trusted means" not in stress
    said = _said(render_run_report(_two()))
    assert "average of the counted runs" in said["Result"] and "More" in said
    run = {"started": "2026-12-12T10:00:00", "hours": 8.0, "watts": 6.0, "drain_per_hour": 12.0, "brightness": 40}
    assert "between 95% and 75%" in _said(render_three([run] * 3, "Trusted: 8.0 h", pc="x"))["Result"]
