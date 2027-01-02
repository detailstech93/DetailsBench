"""After a hang the line goes on when the graphics card works again (owner 2027-01-02, GEEKOM)."""
import sys
import threading
import types

import pytest

from app.automation import gpu_alive
from app.automation.runner import AutomationRunner, PlanItem, needs_card
from app.automation.workload import WorkloadResult
from app.database import Database
from app.stress.workload import MODES, StressWorkload
from tests.test_automation_runner import Scripted, ok

REAL = gpu_alive.card_works             # conftest puts a stand-in there for each test


@pytest.fixture
def db(tmp_path):
    database = Database(str(tmp_path / "t.db"))
    return database, database.create_session("line")


def line(db, tmp_path, answer):
    database, sid = db
    hung = WorkloadResult(status="failed", error="the graphics card hung (its driver reported a GPU hang)")
    items = []
    for name, kind, results in (("gb_opencl", "gpu", [hung, ok(1.0), ok(1.0)]), ("glmark2", "gpu", [ok(5.0)]),
                                ("stress_memory", "stress", [ok(7.0)]), ("sevenzip", "cpu", [ok(9.0)])):
        w = Scripted(name, results)
        w.benchmark_type = kind
        if kind == "stress":
            w.uses_card = False
        items.append(PlanItem(w, 1, 1 if name == "gb_opencl" else 0, retries=1))
    asked = []
    AutomationRunner(database, sid, items, tmp_path / "o",
                     card_works=lambda stop: asked.append(1) or (answer, "seen")).run()
    runs = {r["benchmark_name"]: r for r in database.get_runs(sid)}
    assert len(asked) == 1 and len(database.get_runs(sid)) == 4        # the hung test is not run again
    return runs


def test_the_card_came_back_so_the_line_goes_on(db, tmp_path):
    runs = line(db, tmp_path, True)
    assert [r["status"] for r in runs.values()] == ["failed", "completed", "completed", "completed"]
    assert runs["gb_opencl"]["note"].endswith("After it: the graphics card works again")
    assert "Graphics card: it hung earlier in this line, in gb_opencl, and works again" in runs["glmark2"]["note"]
    assert "Graphics card" not in str(runs["stress_memory"]["note"]) + str(runs["sevenzip"]["note"])


@pytest.mark.parametrize("answer, said", [(False, "did not come back"), (None, "could not be checked")])
def test_the_card_did_not_come_back_only_its_tests_are_not_run(db, tmp_path, answer, said):
    runs = line(db, tmp_path, answer)
    assert {k: r["status"] for k, r in runs.items()} == {
        "gb_opencl": "failed", "glmark2": "skipped", "stress_memory": "completed", "sevenzip": "completed"}
    assert said in runs["gb_opencl"]["note"] and "restart the PC" in runs["glmark2"]["note"]


def test_a_test_that_hung_the_card_stays_out_until_it_finished_all_its_runs(tmp_path):
    """Owner 2027-01-02: out of runs of several tests, never blocked for good."""
    from app.library.failures import hung_here
    database = Database(str(tmp_path / "t.db"))

    def session(*runs, mesa=None, version="7 (Rusticl)"):
        sid = database.create_session("s")
        if mesa:
            database.save_session_manifest(sid, {"conditions": {"mesa": mesa}})
        for n, (score, status, note) in enumerate(runs):
            database.create_result(sid, "gb", "gpu", score, unit="points", passed=score is not None, status=status,
                                   note=note, run_index=n + 1)
    good, hang = (5.0, "completed", None), (None, "failed", "the graphics card hung (its driver reported a GPU hang)")
    assert hung_here(database) == {} == hung_here(None)
    session((None, "failed", "the graphics card hung with ROCm's OpenCL (its driver reported a GPU hang)"))
    assert hung_here(database) == {}                    # the next run uses Mesa's by itself
    session(good, hang, mesa="26.3.3")
    assert hung_here(database)["gb"]["driver"] == "Mesa 26.3.3" and len(hung_here(database)["gb"]["on"]) == 10
    session(good, (None, "cancelled", "stopped"))
    session(good, (None, "failed", "exit code 1; After it: the graphics card works again"), mesa="26.4.0")
    assert hung_here(database)["gb"]["driver"] == "Mesa 26.4.0"         # the last hang counts
    session((None, "skipped", "not installed"))
    assert "gb" in hung_here(database)
    session(good, good)
    assert hung_here(database) == {}


def test_which_stress_tests_use_the_card():
    assert {m for m in MODES if needs_card(StressWorkload(m))} == {"gpu", "both", "system"}


def test_the_reports_say_it(db, tmp_path):
    from app.export import build_session_export
    from app.test_report import render_test_report
    from app.trust import verdict
    database, sid = db
    line(db, tmp_path, True)
    got = build_session_export(database, sid)
    assert "the graphics card hung earlier in this line" in verdict(got, "glmark2")["reasons"]
    assert "the graphics card hung earlier in this line" not in verdict(got, "sevenzip")["reasons"]
    other = database.create_session("other")
    database.create_result(other, "blender_gpu", "gpu", None, status="skipped", is_warmup=True,
                           note="Blender found no GPU it can render on (CPU only)")
    got = build_session_export(database, other)
    page = render_test_report(got).replace("&#58;", ":")
    assert "No GPU it can use" in page and "not run: Blender found no GPU it can render on" in page
    assert verdict(got, "blender_gpu")["text"].startswith("No result: not run: Blender found no GPU")


def test_a_check_that_never_ends_is_not_waited_for():
    said = gpu_alive._once(0.5, threading.Event(), [sys.executable, "-c", "import time; time.sleep(60)"])
    assert said == {"ok": False, "text": "no answer in 0.5 s"}


def test_a_check_that_crashes_is_no_answer():
    assert gpu_alive._once(30, threading.Event(), [sys.executable, "-c", "import os; os._exit(3)"])["ok"] is False
    said = gpu_alive._once(30, threading.Event(), [sys.executable, "-c", "print('x'); print('{\"ok\": true}')"])
    assert said == {"ok": True}


def test_it_is_asked_twice_and_unknown_is_said():
    def ask(*answers):
        left = list(answers)
        return REAL(once=lambda s, stop: {"ok": left.pop(0), "text": "t"}, settle=0), len(left)
    assert ask(False, True) == ((True, "t"), 0) and ask(False, False)[0][0] is False
    assert ask(True, False) == ((True, "t"), 1) and ask(None, True) == ((None, "t"), 1)


def test_each_real_card_once_and_never_the_processor():
    def card(backend, device, kind="DiscreteGPU"):
        return types.SimpleNamespace(info={"backend_type": backend, "adapter_type": kind, "vendor_id": 1,
                                           "device_id": device})
    a, b = card("Vulkan", 1), card("D3D12", 2)
    assert gpu_alive.real_cards([card("OpenGL", 0), card("D3D12", 1), a, b, card("Vulkan", 9, "CPU")]) == [a, b]
