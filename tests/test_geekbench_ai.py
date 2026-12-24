"""Geekbench AI's free command line (app/pro/geekbench_ai.py). Fakes only: nothing runs, nothing is uploaded.
LIST is the owner's PC's own --ai-list (1.8.0, 2026-12-24). SCORES_OUT is made up from the labels in the program's text
file: no whole run was seen yet."""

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
SCORES_OUT = HEAD + LINK + """
Benchmark Summary
  Single Precision Score         5100
  Half Precision Score           2600
  Quantized Score               11200
"""
CARD = "NVIDIA GeForce RTX 5090 Laptop GPU"


def _run(test_id, tmp_path, monkeypatch, text=SCORES_OUT, exit_code=0, listed=LIST):
    seen = []

    def fake_run_process(command, out, err, timeout, stop, cwd=None):
        seen.append(command)
        out.write_text(text, encoding="utf-8")
        err.write_text("", encoding="utf-8")
        return ProcessOutcome(exit_code, False, False, 300.0)
    monkeypatch.setattr(ga, "run_process", fake_run_process)

    def runner(command, **kw):
        # its list ends with -1 although it worked
        return subprocess.CompletedProcess(command, -1, stdout=listed if command[1] == "--ai-list" else HEAD, stderr="")
    wl = ga.GeekbenchAIWorkload(test_id, exe=r"C:\GA\banff.exe", gpu_name=lambda: CARD, runner=runner)
    ctx = RunContext(output_dir=tmp_path, stop_event=threading.Event())
    return wl, wl.run(ctx), seen


@pytest.mark.parametrize("test_id, ids", [("geekbench_ai_cpu_onnx", ("3", "1", "0")),
                                          ("geekbench_ai_gpu_directml", ("3", "2", "0")),     # the card, not row one
                                          ("geekbench_ai_cpu_openvino", ("4", "1", "0")),
                                          ("geekbench_ai_gpu_openvino", ("4", "2", "1")),
                                          ("geekbench_ai_npu_openvino", ("4", "3", "3"))])
def test_the_ids_come_from_the_programs_own_list(test_id, ids, tmp_path, monkeypatch):
    wl, result, seen = _run(test_id, tmp_path, monkeypatch)
    assert result.status == "completed"
    assert seen == [[wl.exe, "--ai", "--ai-framework", ids[0], "--ai-backend", ids[1], "--ai-device", ids[2]]]


def test_three_scores_and_the_note(tmp_path, monkeypatch):
    wl, result, _ = _run("geekbench_ai_gpu_directml", tmp_path, monkeypatch)
    assert (result.score, result.unit, wl.version()) == (11200.0, "points", "1.8")
    assert result.metrics == {"quantized_score": (11200.0, "points"), "single_precision_score": (5100.0, "points"),
                              "half_precision_score": (2600.0, "points")}
    assert f"Device: {CARD}" in result.note and "Result online: https://browser.geekbench.com/ai/v1/123456;" in result.note
    assert "claim" not in result.note and "uploaded" in result.note


def test_the_npus_single_precision_may_be_the_processors(tmp_path, monkeypatch):
    _, npu, _ = _run("geekbench_ai_npu_openvino", tmp_path, monkeypatch)
    assert "Single Precision Score: 5100 (may have run on the CPU)" in npu.note and npu.note.count("may have") == 1
    _, cpu, _ = _run("geekbench_ai_cpu_openvino", tmp_path, monkeypatch)
    assert "may have" not in cpu.note


def test_a_device_the_program_does_not_offer_is_skipped(tmp_path, monkeypatch):
    wl, result, seen = _run("geekbench_ai_cpu_tflite", tmp_path, monkeypatch)
    assert result.status == "skipped" and not seen
    assert "does not offer TensorFlow Lite CPU" in result.error and "ONNX CPU" in result.error


def test_no_scores_is_never_a_number(tmp_path, monkeypatch):
    _, only_link, _ = _run("geekbench_ai_cpu_onnx", tmp_path, monkeypatch, text=HEAD + LINK)
    assert only_link.status == "invalid" and only_link.score is None
    assert "only its result page: https://browser.geekbench.com/ai/v1/123456" in only_link.error
    assert "claim" not in only_link.error
    _, offline, _ = _run("geekbench_ai_cpu_onnx", tmp_path, monkeypatch, text=HEAD + "Upload failed\n", exit_code=1)
    assert offline.status == "invalid" and "internet" in offline.error and "exit code 1" in offline.error
    _, zero, _ = _run("geekbench_ai_cpu_onnx", tmp_path, monkeypatch, text=SCORES_OUT.replace("11200", "0"))
    assert zero.status == "invalid" and "no Quantized Score" in zero.error


def test_a_wrong_exit_code_counts_only_when_a_score_is_missing(tmp_path, monkeypatch):
    _, whole, _ = _run("geekbench_ai_cpu_onnx", tmp_path, monkeypatch, exit_code=-1)
    assert whole.status == "completed" and "Exit code: -1" in whole.note
    cut = SCORES_OUT.replace("  Half Precision Score           2600\n", "")
    _, part, _ = _run("geekbench_ai_cpu_onnx", tmp_path, monkeypatch, text=cut, exit_code=-1)
    assert part.status == "failed"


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
