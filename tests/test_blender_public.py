"""A Blender score among the public results (lab step 3 item 8, owner 2026-12-24): no network, small made-up tables."""

import json
import zipfile
from datetime import date

import pytest

from app import blender_public as bp
from app.pro.blender_benchmark import BLENDER_VERSION, SCENES
from app.test_report import render_test_report
from scripts import make_blender_public as maker
from scripts.make_blender_public import groups
from tests.test_test_report import _export, _run

CPU, GPU = "Intel Core Ultra 9 275HX", "NVIDIA GeForce RTX 5090 Laptop GPU"


def _note(device=CPU, kind="CPU", threads=24, version=BLENDER_VERSION, scenes=SCENES):
    return (f"Blender: {version} LTS; Launcher: 3.3.0; Device: {device} ({kind}); "
            + (f"CPU threads: {threads}; " if kind == "CPU" else "") + "Scenes: " + ", ".join(scenes))


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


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
    assert "3 public results for this CPU on Linux, 20 are needed" in page and "is typical" not in page
    page = _report(8600.0, _note(GPU, "OPTIX"), "blender_benchmark_gpu")
    assert "more than half of the 35 public results for this graphics card on Windows are from one setup" in page
    assert "no public results for this CPU" in _report(500.0, _note("Intel Core 7 999X"))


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


def test_a_report_made_again_keeps_the_public_results_of_the_day_it_ran(small, monkeypatch):
    note = bp.with_kept(_note(), "Windows")
    assert note.endswith("; Public results: 75 for this CPU on Windows, 2026-12-24, middle 80 % 400.0 to 600.0")
    few = bp.with_kept(_note(), "Linux")
    monkeypatch.setattr(bp, "table", lambda: {"date": "2027-02-01", "blender": "6.0.0", "groups": [
        [CPU, "CPU", "Windows", 24, 90, 300.0, 350.0], [CPU, "CPU", "Linux", 24, 90, 300.0, 350.0]]})
    page = _report(500.0, note)
    assert "500 is typical" in page and "Blender Open Data, 2026-12-24" in page
    assert "3 public results for this CPU on Linux, 20 are needed" in _report(500.0, few, os_name="Bazzite")
    assert bp.with_kept(_note(version="4.5.0"), "Windows") == _note(version="4.5.0")      # nothing to compare: as it was


def _pkg(score=500.0, part="cpu", chip=CPU, key="cpu:x:24c24t", trust="Trusted", **result):
    return {"test": {"id": "blender_benchmark" + ("" if part == "cpu" else "_gpu"), "version": BLENDER_VERSION},
            "attribution": {"part": part, "part_name": chip, "part_key": key},
            "pc": {"os": {"name": "Microsoft Windows 11 Pro"}},
            "result": {"mean": score, "trust": trust, "metrics": {f"samples_per_minute@{s}": {} for s in SCENES}, **result}}


def test_a_library_result_has_its_place_too(small):
    assert bp.said(bp.of(_pkg())) == "typical among 75 public results (400 to 600)"
    kept = {"kind": "CPU", "system": "Windows", "date": "2026-10-01", "count": 40, "low": 510.0, "high": 700.0}
    assert bp.of(_pkg(public=kept))["word"] == "low"                       # its own day first
    assert "more than half" in bp.said(bp.of(_pkg(part="gpu", chip=GPU, key="gpu:1")))      # OptiX on an RTX card
    assert bp.of(_pkg(trust="Run again: another program was busy")) is None
    assert bp.of(_pkg(part="gpu", chip="NVIDIA GeForce GTX 1080", key="gpu:1")) is None     # CUDA or OptiX: not known
    other = _pkg()
    other["test"]["id"] = "cinebench_2026"
    assert bp.of(other) is None


def _table(**changes):
    return {"date": "2026-12-24", "blender": BLENDER_VERSION, "groups": [
        [CPU, "CPU", "Windows", 24, 75, 400.0, 600.0], ["Chip 2", "CPU", "Linux", 8, 3]], **changes}


@pytest.mark.parametrize("new, said", [
    (_table(), ""), (_table(date="2026-12-01"), "date goes back"), (_table(blender="6.0.0"), "another Blender"),
    (_table(groups=[[CPU, "CPU", "Windows", 24, 80, 400.0, 631.0], ["Chip 2", "CPU", "Linux", 8, 3]]), "high end"),
    (_table(groups=[[CPU, "CPU", "Windows", 24, 80, 410.0, 610.0], ["Chip 2", "CPU", "Linux", 8, 30, 1.0, 2.0]]), ""),
    (_table(groups=[[CPU, "CPU", "Windows", 24, 80], ["Chip 2", "CPU", "Linux", 8, 3]]), "range is gone"),
    (_table(groups=[[CPU, "CPU", "Windows", 24, 75, 400.0, 600.0]]), "3 -> 0 results")])
def test_a_new_table_that_does_not_look_like_the_old_one_is_named(new, said):
    found = maker.differences(_table(), new)
    assert (said in found[0] and len(found) == 1) if said else found == []


def _zip(path, name="opendata-2026-12-25-060000+0000.jsonl", chips=(CPU,), top=100):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, b"\n".join(_line(top + i, ram=i, chip=c) for i in range(21) for c in chips))
    return path


def test_the_table_is_written_only_when_it_is_right(tmp_path, monkeypatch, capsys):
    out = tmp_path / "table.json"
    monkeypatch.setattr(maker, "FILE", out)

    def run(*args):
        monkeypatch.setattr("sys.argv", ["x", *map(str, args)])
        return maker.main()
    assert run(_zip(tmp_path / "a.zip")) == 0
    first = out.read_text(encoding="utf-8")
    assert json.loads(first)["groups"] == [[CPU, "CPU", "Windows", 24, 21, 102.0, 118.0]]
    assert len(json.loads(first)["sha256"]) == 64
    moved = _zip(tmp_path / "b.zip", top=200)
    assert run(moved) == 1 and out.read_text(encoding="utf-8") == first and "NOT written" in capsys.readouterr().out
    assert run(moved, "--reviewed") == 0 and out.read_text(encoding="utf-8") != first
    with pytest.raises(SystemExit):
        run(_zip(tmp_path / "c.zip", name="other.jsonl"))
    bad = bytearray((tmp_path / "a.zip").read_bytes())
    bad[len(bad) // 3] ^= 0xFF
    (tmp_path / "d.zip").write_bytes(bad)
    with pytest.raises(Exception):
        run(tmp_path / "d.zip")


def test_an_old_table_stops_a_release():
    assert maker.too_old(_table(), date(2027, 1, 23)) == ""
    assert "31 days old" in maker.too_old(_table(), date(2027, 1, 24))
    assert "is for 4.5.0" in maker.too_old(_table(blender="4.5.0"), date(2026, 12, 25))


def test_an_impossible_score_is_left_out():
    many = [_line(100 + i, ram=i) for i in range(21)]
    assert groups(many + [_line(float("inf"), ram=99), _line(0, ram=98), _line(float("nan"), ram=97)]) == groups(many)


def test_the_bar_is_in_the_results_page(qapp):
    from PySide6.QtWidgets import QLabel
    from app.ui.results_page import PublicBar, _with_options
    f = {"kind": "CPU", "system": "Windows", "date": "2026-12-24", "count": 75, "low": 400.0, "high": 600.0,
         "word": "typical", "at": 50.0}
    shown = _with_options(QLabel("x"), "", None, f)
    assert shown.findChild(PublicBar).at == 50.0
    assert "typical among public results" in [w.text() for w in shown.findChildren(QLabel)]
    plain = QLabel("x")
    assert _with_options(plain, "", None, {"count": 3}) is plain        # no range: no bar in the lists
