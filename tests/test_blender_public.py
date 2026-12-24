"""A Blender score among the public results (lab step 3 item 8, owner 2026-12-24): no network, small made-up tables."""

import json

import pytest

from app import blender_public as bp
from app.pro.blender_benchmark import BLENDER_VERSION, SCENES
from app.test_report import render_test_report
from scripts.make_blender_public import groups
from tests.test_test_report import _export, _run

CPU, GPU = "Intel Core Ultra 9 275HX", "NVIDIA GeForce RTX 5090 Laptop GPU"


def _note(device=CPU, kind="CPU", threads=24, version=BLENDER_VERSION, scenes=SCENES):
    return (f"Blender: {version} LTS; Launcher: 3.3.0; Device: {device} ({kind}); "
            + (f"CPU threads: {threads}; " if kind == "CPU" else "") + "Scenes: " + ", ".join(scenes))


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(bp, "table", lambda: {"date": "2026-12-24", "blender": BLENDER_VERSION, "groups": [
        [CPU, "CPU", "Windows", 24, 75, 400.0, 600.0], [CPU, "CPU", "Linux", 24, 3],
        [GPU, "OPTIX", "Windows", 0, 35]]})


def _report(score, note=None, name="blender_benchmark", os_name="Windows 11 Pro", scores=None):
    runs = [_run(i, s, name=name, unit="samples/min") for i, s in enumerate(scores or [score] * 3, 1)]
    for r in runs:
        r["note"] = note or _note()
    out = _export(runs, name=name, mean=score)
    out["manifest"]["environment"]["os_name"]["value"] = os_name
    return render_test_report(out)


def test_the_bar_says_low_typical_or_high_and_stands_to_scale(small):
    assert bp.place(399.9, 400, 600)[0] == "low" and bp.place(600.1, 400, 600)[0] == "high"
    assert bp.place(400, 400, 600) == ("typical", 20.0) and bp.place(500, 400, 600) == ("typical", 50.0)
    assert bp.place(600, 400, 600) == ("typical", 80.0)
    assert bp.place(10, 400, 600) == ("low", 2.0) and bp.place(9000, 400, 600) == ("high", 98.0)
    page = _report(500.0)
    assert "500 is typical" in page and "left:50.0%" in page and ">400</span>" in page and ">600</span>" in page
    assert "the middle 80 % of 75 public results for this CPU on Windows" in page
    assert "386 is low" in _report(386.0)


def test_no_range_says_why(small):
    page = _report(500.0, os_name="Bazzite")
    assert "3 public results for this CPU on Linux: 20 are needed" in page and "is typical" not in page
    page = _report(8600.0, _note(GPU, "OPTIX"), "blender_benchmark_gpu")
    assert "more than half of the 35 public results for this graphics card on Windows are from one setup" in page
    assert "No public results for this CPU" in _report(500.0, _note("Intel Core 7 999X"))


@pytest.mark.parametrize("note", [
    _note(version="4.5.0"), _note(scenes=SCENES[:2]), _note("AMD Radeon(TM) Graphics", "HIP"), "", "Scenes: monster"])
def test_another_version_other_scenes_or_a_name_of_many_chips_is_not_compared(small, note):
    assert bp.section(500.0, note, "Windows 11 Pro") == ""
    assert "Among public results" not in _report(500.0, note or "x")


def test_not_shown_in_other_tests_or_without_the_file(small, monkeypatch):
    assert "Among public results" not in _report(500.0, name="cinebench_2026")
    monkeypatch.setattr(bp, "table", dict)
    assert "Among public results" not in _report(500.0)


def _line(score, day=1, chip=CPU, ram=0, system="Windows", version=BLENDER_VERSION):
    device = {"name": chip, "type": "CPU"}
    return json.dumps({"data": [{
        "scene": {"label": s}, "blender_version": {"version": version + " LTS"}, "timestamp": f"2026-12-{day:02}T10:00",
        "stats": {"samples_per_minute": score / 3}, "device_info": {"compute_devices": [device], "device_type": "CPU"},
        "system_info": {"system": system, "dist_name": "", "dist_version": str(ram), "num_cpu_cores": 24,
                        "num_cpu_threads": 24, "num_cpu_sockets": 1, "devices": [device]}} for s in SCENES]}).encode()


def test_one_setup_counts_once_a_day_and_never_makes_the_range_alone():
    many = [_line(100 + i, ram=i) for i in range(21)]
    assert groups(many)[0] == [CPU, "CPU", "Windows", 24, 21, 102.0, 118.0]
    assert groups(many + [_line(900)] * 8)[0][4] == 21                       # the same setup, the same day
    assert groups(many + [_line(500, version="4.5.0"), _line(500, system="Darwin"),
                          _line(500, chip="AMD Radeon(TM) Graphics")]) == groups(many)
    assert len(groups(many[:19])[0]) == 5                                    # too few
    one = [_line(500, day=d) for d in range(1, 24)]
    assert groups(many[1:] + one)[0] == [CPU, "CPU", "Windows", 24, 43]      # 23 of 43 from one setup


def test_the_table_that_comes_with_the_app_is_for_the_blender_the_app_runs():
    data = bp.table()
    assert data["blender"] == BLENDER_VERSION and len(data["groups"]) > 1000
    keys = [tuple(g[:4]) for g in data["groups"]]
    assert len(set(keys)) == len(keys)
    for g in data["groups"]:
        assert len(g) == 5 or (len(g) == 7 and g[4] >= bp.MIN_RESULTS and 0 < g[5] < g[6])
