"""What did not work on a device, kept in the library with its reason and never as a number (app/library/failures.py)."""

import json
from types import SimpleNamespace

import pytest

from app.library import compare, failures, store, view
from app.library import package as pk
from tests.test_library_store import HW, run

DRIVER = "3 of Geekbench's GPU workloads failed in the driver (clBuildProgram() failed); the score leaves them out"
LONG = "one run took 40 min, over 2 times its usual 12 min; its other 2 run(s) would take about 80 min more"


@pytest.fixture(scope="module")
def qapp():
    import sys
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


def session(runs, at="2026-12-25T12:00:00", sid=7, hw=HW):
    from app.stats import summarize_runs
    names = {r["benchmark_name"] for r in runs}
    return {"app": {"version": "0.1.30"}, "session": {"id": sid, "name": "Automated", "created_at": at, "is_test": False},
            "manifest": {"environment": {"hardware": hw}, "run_settings": {},
                         "benchmarks": [{"name": n, "display_name": n.title()} for n in names]},
            "runs": runs, "metric_summaries": {},
            "summaries": {n: summarize_runs([r for r in runs if r["benchmark_name"] == n]) for n in names}}


def tried(name, kind, *said, warm=False):
    """Runs of one test from (status, score, note)."""
    return [dict(run(name, kind, score, warm=warm, status=status, note=note), run_index=i)
            for i, (status, score, note) in enumerate(said, 1)]


def packages(*args, **kw):
    return pk.build_packages(session(*args, **kw), now="2026-12-25T13:00:00")[0]


def test_a_test_that_failed_in_every_run_is_kept_with_its_reason_and_no_number():
    (p,) = packages(tried("geekbench7_gpu_opencl", "gpu", *[("invalid", None, DRIVER)] * 3))
    assert p["attribution"]["kind"] == "failed" and not p["attribution"]["ranked"] and pk.check(p) is None
    assert p["result"] == {"mean": None, "runs": 0, "scores": [], "trust": "Did not work", "why": DRIVER, "tried": 3}
    assert compare._scorable(p) is False
    (row,) = view.rows([dict(p, deleted=None)], p["attribution"]["part_key"])
    assert row["result"] == f"Did not work: {DRIVER}"


@pytest.mark.parametrize("status, note, why, times", [
    ("skipped", "Skipped: " + LONG, None, 0),            # alone: it has its counted run then, see below
    ("skipped", "not enough memory: the model needs 14 GB, 12 GB are installed",
     "not enough memory: the model needs 14 GB, 12 GB are installed", 0),
    ("skipped", "Blender found no GPU it can render on (HIP, OneAPI)", "Blender found no GPU it can render on (HIP, OneAPI)", 0),
    ("timed_out", "timeout after 1800 s", "not finished within 30 min", 1),
    ("skipped", "Geekbench 7 is not installed", None, 0),
    ("skipped", "Skipped by the user before any result", None, 0),
    ("cancelled", "stopped by user", None, 0),
    ("failed", "the app ended during this run (crash, power loss or forced close)", None, 0),
    ("failed", "the screen was locked: the test needs the desktop", None, 0)])
def test_only_what_says_something_of_the_device(status, note, why, times):
    found = failures.did_not_work(tried("x", "cpu", (status, None, note)), "2026-12-25T12:00:00")
    assert found == (None if why is None else {"why": why, "tried": times})


def test_a_run_whose_score_waits_to_be_typed_did_not_fail():
    """GMKtec s17, 2026-12-26: Geekbench 6's own words were not known here, only Geekbench AI's."""
    from app.pro import geekbench, geekbench_ai
    page = "Upload succeeded. Visit the following link:\n  https://browser.geekbench.com/v6/compute/7028241\n"
    ai = "https://browser.geekbench.com/ai/v1/7028241"
    for note in (geekbench._why(page, "GPU Score"), geekbench_ai._why(ai)):
        assert "7028241" in note
        assert packages(tried("geekbench6_gpu_vulkan", "gpu", *[("invalid", None, note)] * 3)) == []


def test_games_and_earlier_sessions_are_left_out():
    assert packages(tried("cyberpunk2077_builtin_benchmark", "game", ("failed", None, "it did not start"))) == []
    assert packages(tried("vray_benchmark", "cpu", ("failed", None, "exit code 5")), at="2026-12-24T23:00:00") == []


def test_a_model_too_slow_for_its_warm_up_is_kept_under_the_device():
    (p,) = packages(tried("llama_benchy_x", "ai", ("timed_out", None, "timeout after 3600 s"), warm=True))
    assert p["attribution"]["part"] == "system" and p["result"]["why"] == "not finished within 60 min"


def test_a_failed_geekbench_ai_is_one_line_not_three():
    (p,) = packages(tried("geekbench_ai_cpu_onnx", "ai", ("failed", None, "exit code 1")))
    assert p["test"]["id"] == "geekbench_ai_cpu_onnx" and "run_as" not in p["test"]


def test_a_result_says_why_its_other_runs_are_missing():
    (p,) = packages(tried("vray_benchmark", "cpu", ("completed", 100.0, None), ("failed", None, "exit code 5"),
                          ("failed", None, "exit code 5")))
    assert p["result"]["mean"] == 100.0 and p["result"]["left_out"] == ["Runs 2 and 3 failed: exit code 5"]
    (p,) = packages(tried("ycruncher", "cpu", ("completed", 100.0, None),
                          ("skipped", None, "Skipped after one counted run: " + LONG)))
    assert p["result"]["left_out"] == ["The other runs were skipped, it takes too long: " + LONG]
    (p,) = packages(tried("vray_benchmark", "cpu", ("completed", 100.0, None), ("completed", 101.0, None)))
    assert "left_out" not in p["result"]


def test_a_run_that_worked_on_its_retry_is_not_missing():
    runs = tried("vray_benchmark", "cpu", ("completed", 100.0, None), ("failed", None, "exit code 5"))
    runs.append(dict(runs[0], run_index=2, note="Retry after a failed try (failed: exit code 5); x"))
    assert "left_out" not in packages(runs)[0]["result"]


def test_the_device_list_drops_a_test_that_works_now():
    failed = dict(packages(tried("vray_benchmark", "cpu", ("failed", None, "exit code 5")))[0], deleted=None)
    works = dict(packages(tried("vray_benchmark", "cpu", ("completed", 9.0, None)), at="2026-12-26T12:00:00", sid=8)[0], deleted=None)
    key = failed["attribution"]["part_key"]
    (f,) = failures.on_device([failed], key)
    assert f["why"] == "exit code 5" and f["tried"] == 1 and f["date"] == "2026-12-25"
    assert failures.on_device([failed, works], key) == []
    linux = json.loads(json.dumps(works))
    linux["attribution"]["context"]["os"] = "Ubuntu 26.04"
    assert len(failures.on_device([failed, linux], key)) == 1             # works on another system only


def test_the_device_page_lists_it_and_counts_only_results(qapp):
    from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget
    from app.ui.results_page import ResultDialog, ResultsPage
    failed = dict(packages(tried("vray_benchmark", "cpu", ("failed", None, "exit code 5")))[0], deleted=None)

    class Page(ResultsPage):
        def __init__(self):
            QWidget.__init__(self)
            self.library = SimpleNamespace(results=[failed], names={}, _unit=lambda: "")

        def showEvent(self, e):
            pass
    page = Page()
    col = QVBoxLayout(page)
    page._did_not_work(col, failed["attribution"]["part_key"])
    texts = [w.text() for w in page.findChildren(QLabel)]
    assert "Did not work" in texts and "Exit code 5." in texts and "Windows · tried 1 time" in texts
    assert page._kept() == []
    dialog = ResultDialog("x", [{"value": "1", "scores": [1.0], "runs": 1, "left_out": ["Run 2 failed: exit code 5"]}])
    assert "Run 2 failed: exit code 5." in [w.text() for w in dialog.findChildren(QLabel)]


def test_it_goes_to_the_library(tmp_path):
    lib = tmp_path / "lib"
    lib.mkdir()
    store.open_library(lib, create=True)
    store.to_outbox(tmp_path / "o", packages(tried("vray_benchmark", "cpu", ("failed", None, "exit code 5"))))
    assert store.send(tmp_path / "o", lib) == (1, [])


def test_no_readings_are_kept_of_it(tmp_path, monkeypatch):
    from app.library import readings
    monkeypatch.setattr(readings, "session_folder", lambda *a: tmp_path)
    monkeypatch.setattr(readings, "from_runs", lambda *a: [])
    monkeypatch.setattr(readings, "build", lambda pkg, found: {"x": 1})
    worked = packages(tried("vray_benchmark", "cpu", ("completed", 9.0, None)))
    failed = packages(tried("vray_benchmark", "cpu", ("failed", None, "exit code 5")))
    assert readings.to_outbox(tmp_path / "a", worked, tmp_path) == 1
    assert readings.to_outbox(tmp_path / "b", failed, tmp_path) == 0


def test_a_test_the_graphics_cannot_run_says_so_until_it_gives_a_score():
    """Owner, 2026-12-26: it stays listed and says it is not supported; a new driver can change that."""
    import sqlite3
    from types import SimpleNamespace
    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE results (id INTEGER PRIMARY KEY, session_id, benchmark_name, score, passed, is_test, "
                "timestamp, note)")

    def add(sid, name, score, note):
        con.execute("INSERT INTO results (session_id, benchmark_name, score, passed, is_test, timestamp, note) "
                    "VALUES (?, ?, ?, ?, 0, '2026-12-25 11:32:00', ?)", (sid, name, score, int(score is not None), note))
    db = SimpleNamespace(_get_connection=lambda: con)
    add(4, "blender_benchmark_gpu", None, "Blender found no GPU it can render on (Intel N150 CPU)")
    add(4, "geekbench7_gpu_opencl", None, DRIVER)
    add(4, "vray_benchmark", None, "exit code 5")                       # says nothing of what the graphics can do
    add(4, "llama", None, "not enough memory: the model needs 14 GB")
    assert failures.not_supported(db)["blender_benchmark_gpu"] == \
        "Blender found no GPU it can render on (Intel N150 CPU) (tried on 2026-12-25)"
    assert set(failures.not_supported(db)) == {"blender_benchmark_gpu", "geekbench7_gpu_opencl"}
    add(11, "geekbench7_gpu_opencl", 4301.0, None)                      # G2 Plus: Intel's own driver
    assert set(failures.not_supported(db)) == {"blender_benchmark_gpu"}
    assert failures.not_supported(None) == {}
