"""Geekbench AI's free command line (app/pro/geekbench_ai.py). Fakes only: nothing runs, nothing is uploaded.
LIST is the owner's PC's own --ai-list and RUN_OUT the shape of its own runs there (1.8.0, 2026-12-24)."""

import csv
import subprocess
import threading

import pytest

from app.automation.process import ProcessOutcome
from app.automation.workload import RunContext
from app.pro import geekbench_ai as ga

HEAD = "Geekbench AI 1.8.0 : https://www.geekbench.com/ai/\n\n"
LIST = HEAD + """Geekbench AI requires an active internet connection and automatically uploads 
benchmark results to the Geekbench Browser.

+-----------+----+----------+----+------------------------------------+----+
| Framework | ID | Backend  | ID | Device                             | ID |
+-----------+----+----------+----+------------------------------------+----+
| ONNX      | 3  | CPU      | 1  | Intel Core Ultra 9 275HX           | 0  |
+-----------+----+----------+----+------------------------------------+----+
| ONNX      | 3  | DirectML | 2  | Intel(R) Graphics                  | 1  |
+-----------+----+----------+----+------------------------------------+----+
| ONNX      | 3  | DirectML | 2  | NVIDIA GeForce RTX 5090 Laptop GPU | 0  |
+-----------+----+----------+----+------------------------------------+----+
| OpenVINO  | 4  | CPU      | 1  | Intel(R) Core(TM) Ultra 9 275HX    | 0  |
+-----------+----+----------+----+------------------------------------+----+
| OpenVINO  | 4  | GPU      | 2  | Intel(R) Graphics (iGPU)           | 1  |
+-----------+----+----------+----+------------------------------------+----+
| OpenVINO  | 4  | NPU      | 3  | Intel(R) AI Boost                  | 3  |
+-----------+----+----------+----+------------------------------------+----+
"""
LINK = """Upload succeeded. Visit the following link and view your results online:

  https://browser.geekbench.com/ai/v1/123456

Visit the following link and add this result to your profile:

  https://browser.geekbench.com/ai/v1/123456/claim?key=000000
"""
RUN_OUT = HEAD + "  Running Image Classification (SP)\n  Running Machine Translation (Q)\n\n" + LINK
CARD = "NVIDIA GeForce RTX 5090 Laptop GPU"


def _run(test_id, tmp_path, monkeypatch, text=RUN_OUT, exit_code=0, listed=LIST):
    seen = []

    def fake_run_process(command, out, err, timeout, stop, cwd=None, env=None):
        seen.append(command)
        out.write_text(text, encoding="utf-8")
        err.write_text("", encoding="utf-8")
        return ProcessOutcome(exit_code, False, False, 300.0)
    monkeypatch.setattr(ga, "run_process", fake_run_process)

    def runner(command, **kw):
        # its list ends with -1 although it worked
        return subprocess.CompletedProcess(command, -1, stdout=listed if command[1] == "--ai-list" else HEAD, stderr="")
    wl = ga.GeekbenchAIWorkload(test_id, exe=r"C:\GA\banff.exe", gpu_name=lambda: CARD, runner=runner)
    wl._opencl_plan = None              # not this machine's own graphics driver
    ctx = RunContext(output_dir=tmp_path, stop_event=threading.Event())
    return wl, wl.run(ctx), seen


@pytest.mark.parametrize("test_id, ids", [("geekbench_ai_cpu_onnx", ("3", "1", "0")),
                                          ("geekbench_ai_gpu_directml", ("3", "2", "0")),     # the card, not row one
                                          ("geekbench_ai_cpu_openvino", ("4", "1", "0")),
                                          ("geekbench_ai_gpu_openvino", ("4", "2", "1")),
                                          ("geekbench_ai_npu_openvino", ("4", "3", "3"))])
def test_the_ids_come_from_the_programs_own_list(test_id, ids, tmp_path, monkeypatch):
    wl, result, seen = _run(test_id, tmp_path, monkeypatch)
    assert result.status == "invalid" and result.score is None      # its page has the scores, the owner types them
    assert seen == [[wl.exe, "--ai", "--ai-framework", ids[0], "--ai-backend", ids[1], "--ai-device", ids[2]]]


def test_the_intel_gpu_test_needs_intels_own_opencl_on_linux(monkeypatch):
    from app.install.plans import Host, plan_for
    from app.pro import opencl
    monkeypatch.setattr(ga.sys, "platform", "linux")
    wl = ga.GeekbenchAIWorkload("geekbench_ai_gpu_openvino", exe="/ga/banff")
    wl._opencl_plan = lambda: opencl.Plan("rusticl", "")
    assert wl.availability() == (False, "OpenVINO needs Intel graphics with Intel's own OpenCL driver")
    wl._opencl_plan = lambda: opencl.Plan("intel", "", blocked="Intel's own OpenCL driver is not installed")
    assert wl.availability() == (False, "Intel's own OpenCL driver is not installed")
    wl._opencl_plan = lambda: opencl.Plan("intel", "", env={"OCL_ICD_VENDORS": "/v"})
    assert wl.availability()[0] and wl._env["OCL_ICD_VENDORS"] == "/v"
    assert ga.GeekbenchAIWorkload("geekbench_ai_cpu_openvino", exe="/ga/banff")._opencl_plan is None
    host = Host("linux", "x64", "debian")
    assert plan_for("geekbench_ai_gpu_openvino", host=host)["then"] == "opencl"
    assert plan_for("geekbench_ai_cpu_onnx", host=host).get("then") is None


def test_the_list_is_asked_in_the_programs_own_folder(tmp_path, monkeypatch):
    """Linux: banff finds its libraries only from its own folder (RUNPATH starts with the current one; GMKtec,
    2026-12-25: "Geekbench AI listed no device" on every test)."""
    folder = tmp_path / "GeekbenchAI-1.8.0-Linux"
    folder.mkdir()

    def runner(command, cwd=None, **kw):
        if cwd != str(folder):
            return subprocess.CompletedProcess(command, 127, stdout="", stderr="banff: error while loading shared "
                                               "libraries: libonnxruntime.so.1.18.1: cannot open shared object file")
        return subprocess.CompletedProcess(command, -1, stdout=LIST if command[1] == "--ai-list" else HEAD, stderr="")
    wl = ga.GeekbenchAIWorkload("geekbench_ai_cpu_onnx", exe=str(folder / "banff"), runner=runner)
    assert wl.version() == "1.8" and wl._device()[0].backend == "CPU"
    elsewhere = ga.GeekbenchAIWorkload("geekbench_ai_cpu_onnx", exe=str(tmp_path / "banff"), runner=runner)
    assert "libonnxruntime.so.1.18.1" in elsewhere._device()[1]        # its own words, not "listed no device"


def test_a_run_ends_on_its_result_page_for_the_typed_scores(tmp_path, monkeypatch):
    from types import SimpleNamespace as NS
    from app.ui.automation_panel import failed_tests
    from app.ui.run_tests import RESULT_PAGE
    wl, result, _ = _run("geekbench_ai_cpu_onnx", tmp_path, monkeypatch)
    assert wl.typed_score and wl.version() == "1.8" and "claim" not in result.error
    assert RESULT_PAGE.findall(result.error) == ["https://browser.geekbench.com/ai/v1/123456"]
    assert RESULT_PAGE.findall(LINK) == ["https://browser.geekbench.com/ai/v1/123456"]          # never the claim link
    assert failed_tests([NS(workload_id=wl.id, result=result)]) == []


def test_the_three_typed_scores_of_each_run_are_stored(tmp_path, monkeypatch):
    from types import SimpleNamespace as NS
    from PySide6.QtWidgets import QApplication
    from app.database import Database
    from app.library import sync
    from app.ui import reports_folder, run_tests
    from app.ui.record_dialog import ScoresDialog
    app = QApplication.instance() or QApplication([])
    wl, result, _ = _run("geekbench_ai_npu_openvino", tmp_path, monkeypatch)
    db = Database(str(tmp_path / "r.db"))
    sid = db.create_session("Automated")
    for i in (1, 2):
        db.create_result(sid, wl.id, "cpu", None, unit="points", status="invalid", run_index=i,
                         note=result.error.replace("123456", str(i)))
    offered = []
    window = NS(db=db, status_label=NS(setText=lambda t: None), tests_page=NS(
        open_url=lambda u: None, offer_record=lambda text, fn, *after: offered.append(fn)))
    monkeypatch.setattr(sync, "after_run", lambda *a: None)
    monkeypatch.setattr(reports_folder, "folder", lambda w: None)

    def ask(window, name, label, count, links, metric, score_label):
        d = ScoresDialog(name, label, count, links=links, metric=metric, score_label=score_label)
        for field, text in zip(d.seconds, ("5000", "2500", "5100", "")):
            field.setText(text)
        for field, text in zip(d.scores, ("11000", "11200")):
            field.setText(text)
        d._try_accept()
        assert d.values is None                     # typed once: asked for once more
        for field, text in zip(d.seconds + d.scores, ("5000", "2500", "5100", "", "11000", "11200")):
            field.setText(text)
        d._try_accept()
        return d.values
    pages = run_tests.typed_followup(window, NS(id=wl.id, name="Geekbench AI", ref=wl), sid, ask=ask)
    assert pages == ["https://browser.geekbench.com/ai/v1/1", "https://browser.geekbench.com/ai/v1/2"]
    offered[0]()
    typed = [r for r in db.get_runs(sid, wl.id, include_test=True) if r["is_manual"]]
    assert [r["score"] for r in typed] == [11000.0, 11200.0]
    assert typed[0]["note"] == ("Single Precision may have run on the CPU; typed twice; "
                                "typed from https://browser.geekbench.com/ai/v1/1")
    from app.metrics_summary import metrics_dict
    got = [{k: v["value"] for k, v in metrics_dict(db.get_result_metrics(r["id"])).items()} for r in typed]
    assert got == [{"quantized_score": 11000.0, "single_precision_score": 5000.0, "half_precision_score": 2500.0},
                   {"quantized_score": 11200.0, "single_precision_score": 5100.0}]


def test_a_typed_score_keeps_its_own_runs_time_length_and_readings(tmp_path):
    """Olares s240, 2026-12-25: the report of three typed runs said each "started" at the minute of typing and took
    "-", with no temperature, power or chart, although every run's readings were in its run folder."""
    import sqlite3
    from datetime import datetime
    from app.database import Database
    from app.export import build_session_export
    from app.library.readings import add_to_typed
    from app.test_report import _all_readings, _charts, _experts, _started, _Test, _why, chosen_charts, run_tiles
    name, page = "geekbench_ai_npu_openvino", "https://browser.geekbench.com/ai/v1/"
    db = Database(str(tmp_path / "r.db"))
    sid = db.create_session("Automated")
    folder = tmp_path / "runs" / f"session_{sid}_{datetime.now():%Y%m%d_%H%M%S}"
    for i in (1, 2):
        db.create_result(sid, name, "cpu", None, status="invalid", run_index=i, duration_seconds=90.0,
                         note=f"finished and uploaded: {page}{i}")
        (folder / f"{name}_r{i}").mkdir(parents=True)
        (folder / f"{name}_r{i}" / "telemetry.csv").write_text(
            "seconds,cpu_load [%],cpu_package_power [W],npu_load [%]\n"
            + "".join(f"{t}.0,{10 * i},{40 + i},{60 + i}\n" for t in range(20)),
            encoding="utf-8")
    with sqlite3.connect(str(tmp_path / "r.db")) as conn:
        conn.execute("UPDATE results SET timestamp = '2026-12-25 09:37:54'")
    for i in (1, 2):
        db.create_result(sid, name, "cpu", 16000.0 + i, is_manual=True, run_index=i, note=f"typed from {page}{i}")
    assert add_to_typed(db, sid, name, tmp_path / "runs") == 2
    assert add_to_typed(db, sid, name, tmp_path / "runs") == 0          # never stored twice
    export = build_session_export(db, sid)
    assert [(r["timestamp"], r["duration_seconds"]) for r in export["runs"]] == [("2026-12-25 09:37:54", 90.0)] * 2
    assert [r["metrics"]["tel_cpu_package_power_avg"]["value"] for r in export["runs"]] == [41.0, 42.0]
    assert all(r["series"]["tel_cpu_load"]["points"] for r in export["runs"])
    t = _Test(export)
    assert _started(t.done[0]) == _started({"timestamp": "2026-12-25 09:36:24"})        # stored as it ended
    assert "90.00 s" in _experts(t) and "Typed score" not in run_tiles(t) and "Run 2" in run_tiles(t)
    assert chosen_charts(t)[0] == "npu_load" and "NPU load" in _charts(t) and ">NPU<" in _all_readings(t)
    assert "NPU: 62% busy on average" in _why(t) and "Single Precision may have run on the CPU" in _why(t)


def test_a_device_the_program_does_not_offer_is_skipped(tmp_path, monkeypatch):
    wl, result, seen = _run("geekbench_ai_cpu_tflite", tmp_path, monkeypatch)
    assert result.status == "skipped" and not seen
    assert "does not offer TensorFlow Lite CPU" in result.error and "ONNX CPU" in result.error


def test_no_result_page_says_it_needs_the_internet(tmp_path, monkeypatch):
    _, offline, _ = _run("geekbench_ai_cpu_onnx", tmp_path, monkeypatch, text=HEAD + "Upload failed\n", exit_code=1)
    assert offline.status == "invalid" and "internet" in offline.error and "Upload failed" in offline.error
    assert "exit code 1" in offline.error


def test_program_found_per_system(tmp_path):
    exe = r"C:\PF\Geekbench AI\banff.exe"
    assert ga.program_path("win32", {"ProgramFiles": r"C:\PF"}, isfile=lambda p: p == exe) == exe
    assert ga.program_path("win32", {}, isfile=lambda p: True) is None
    folder = tmp_path / "GeekbenchAI-1.8.0-Linux"
    folder.mkdir()
    (folder / "banff").write_text("")
    here = str(folder / "banff")
    assert ga.program_path("linux", {}, isfile=lambda p: p == here, which=lambda n: None, home=str(tmp_path)) == here


def test_every_test_is_listed_with_its_group_and_report_tile():
    from app import report
    from data.test_catalog import TEST_INFO
    assert {TEST_INFO[t]["group"] for t in ga.MODES} == {"ai"}
    assert [t[0] for t in report.GEEKBENCH_AI_TESTS] == list(ga.MODES)
    assert [wl.id for wl in ga.geekbench_ai_workloads()] == list(ga.MODES)


def _session(tmp_path, test_id, kind, hw):
    from app.database import Database
    from app.export import build_session_export
    db = Database(str(tmp_path / "r.db"))
    sid = db.create_session("Automated")
    for i, (q, s, h) in enumerate(((11000.0, 5000.0, 2500.0), (11200.0, 5100.0, 2600.0)), 1):
        rid = db.create_result(sid, test_id, kind, q, unit="points", run_index=i, benchmark_version="1.8")
        db.save_result_metrics(rid, {"quantized_score": (q, "points"), "single_precision_score": (s, "points"),
                                     "half_precision_score": (h, "points")})
    export = build_session_export(db, sid)
    export["manifest"] = {"environment": {"hardware": hw}, "benchmarks": [
        {"name": test_id, "display_name": f"Geekbench AI ({ga.MODES[test_id][0]})", "version": "1.8"}]}
    return export


def test_the_reports_show_the_three_scores(tmp_path):
    from app.report import render_session_report
    from app.report_set import key_numbers
    from tests.test_library_attribution import LAPTOP
    export = _session(tmp_path, "geekbench_ai_cpu_onnx", "cpu", LAPTOP)
    html = render_session_report(export)
    for label, value in (("Quantized", "11,100"), ("Half Precision", "2,550"), ("Single Precision", "5,050")):
        assert f'<div class="label">CPU, ONNX, {label}</div><div class="value">{value} ' in html
    assert key_numbers(export, "geekbench_ai_cpu_onnx") == ("Quantized 11,100 points · Half Precision 2,550 points · "
                                                            "Single Precision 5,050 points")


def test_the_library_files_each_score_by_itself_under_the_part_it_ran_on(tmp_path):
    from app.library import package, readings
    from tests.test_library_attribution import LAPTOP
    export = _session(tmp_path, "geekbench_ai_gpu_openvino", "gpu", LAPTOP)
    pkgs, left = package.build_packages(export, now="2026-12-24T19:00:00")
    assert left == [] and all(package.check(p) is None for p in pkgs)
    assert {p["test"]["name"]: p["result"]["mean"] for p in pkgs} == {
        "Geekbench AI, Quantized (Intel GPU, OpenVINO)": 11100.0,
        "Geekbench AI, Single Precision (Intel GPU, OpenVINO)": 5050.0,
        "Geekbench AI, Half Precision (Intel GPU, OpenVINO)": 2550.0}
    assert len({p["test"]["fingerprint"] for p in pkgs}) == len({p["package_id"] for p in pkgs}) == 3
    for p in pkgs:              # OpenVINO runs on the Intel GPU, never the NVIDIA card beside it
        assert p["attribution"]["part_key"].startswith("gpu:8086") and p["attribution"]["test_id"] == p["test"]["id"]
        assert p["attribution"]["ranked"] and p["attribution"]["guessed"] == []
    # the readings lie in the run folders of the test that ran
    folder = tmp_path / "runs" / "session_1_20261224_190000" / "geekbench_ai_gpu_openvino_r1"
    folder.mkdir(parents=True)
    with open(folder / "telemetry.csv", "w", newline="", encoding="utf-8") as f:
        csv.writer(f).writerows([["seconds", "cpu_power [W]"], [0, 40], [1, 41], [2, 42]])
    for p in pkgs:
        p["session"]["created_at"] = "2026-12-24 19:00:00"
    assert readings.to_outbox(tmp_path / "outbox", pkgs, tmp_path / "runs") == 3


def test_efficiency_of_a_gpu_test_that_left_the_card_idle_is_the_processors():
    from app.efficiency import parts
    assert parts("gpu", gpu_idle=True)[0][1] == "CPU" and parts("gpu")[0][1] == "graphics card"


def test_windows_installs_the_vendors_own_checked_installer(tmp_path):
    """Owner 2026-12-26: "why does the tool not download them by itself?" (Windows had only the page's button)."""
    import hashlib
    from types import SimpleNamespace
    from app.install import direct
    from app.install.plans import Host, plan_for
    from app.install.winget import Outcome
    from app.ui.install_flow import THEN
    from data.test_catalog import TEST_INFO
    for test_id in ga.MODES:
        plan = plan_for(test_id, host=Host("windows", "x64"))
        if "windows" in TEST_INFO[test_id]["supported_os"]:
            assert plan["kind"] == "zip" and plan["then"] in THEN and direct.problem(plan) is None
            text = direct.confirm_text("Geekbench AI", plan)
            assert "asks for administrator rights" in text and "No administrator" not in text
    setup = tmp_path / "setup" / "s.exe"
    good, asked = hashlib.sha256(b"MZ").hexdigest(), []

    def go(status, there, sha=good):
        setup.parent.mkdir(exist_ok=True)
        setup.write_bytes(b"MZ")
        return ga.run_setup(setup, elevate=lambda exe, args, cwd, limit: asked.append(args) or SimpleNamespace(
            status=status, exit_code=0, error=None), find=lambda: there, sha256=sha,
            runtime=lambda exe, progress, program: Outcome(True, f"{program} is ready."))
    changed = go("exited", "banff", sha="0" * 64)          # not the checked file: never gets administrator rights
    assert not changed.ok and not asked and not setup.exists()
    declined = go("uac_declined", None)
    assert not declined.ok and "not accepted" in declined.message and setup.exists()
    assert not go("exited", None).ok
    done = go("exited", "banff")
    assert done.ok and asked[-1] == ["/S"] and not setup.parent.exists()


def test_a_pc_without_intel_graphics_or_npu_does_not_list_those_tests(monkeypatch):
    """Owner 2026-12-26: a device that does not support a test must not show it at all."""
    from app.catalog import workload_entries
    wl = {t: ga.GeekbenchAIWorkload(t, exe="") for t in ga.MODES}
    gpu, npu = wl["geekbench_ai_gpu_openvino"], wl["geekbench_ai_npu_openvino"]
    assert "Intel graphics only" in gpu.system_blocks(gpus=lambda: ["AMD Radeon 780M"])
    assert gpu.system_blocks(gpus=lambda: [CARD, "Intel(R) Graphics"]) is None
    assert gpu.system_blocks(gpus=lambda: []) is None                       # not read: hides nothing
    assert npu.system_blocks(npu=lambda: False) and npu.system_blocks(npu=lambda: None) is None
    assert ga.intel_npu([("VEN_8086&DEV_AD1D&SUBSYS_1", "")]) is True       # no driver yet: it still has one
    assert ga.intel_npu([("VEN_8086&DEV_FFFF", ga.COMPUTE_CLASS)]) is True
    assert ga.intel_npu([("VEN_1022&DEV_1502", ga.COMPUTE_CLASS), ("VEN_8086&DEV_7D55", "{x}")]) is False
    monkeypatch.setattr("app.ai.mlperf_client.gpu_names", lambda: ["AMD Radeon 780M"])
    env = {"os_family": "windows", "native_arch": "x64"}
    shown = {e.id: e.compatible for e in workload_entries(list(wl.values()), env)}
    assert shown["geekbench_ai_gpu_openvino"] is False and shown["geekbench_ai_gpu_directml"] is True
