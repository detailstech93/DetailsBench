"""PassMark PerformanceTest 12 with a fake helper and a fake program: no UAC prompt, nothing of PassMark runs."""

import json
import threading
from multiprocessing import Pipe
from pathlib import Path

from app.automation.workload import RunContext
from app.frames import admin_helper
from app.install.plans import Host, plan_for
from app.library import attribution
from app.pro import passmark12
from app.report import _passmark12_section
from app.ui.tests_page import program_key
from data.test_catalog import TEST_INFO


def _file(**values):
    """The shape of PT_Baseline_<time>.json (12.0.17696, 2026-12-28), with made-up values."""
    marks = [{"BenchmarkId": i, "BenchmarkName": name, "BinaryPackageId": 0, "Primary": "0.000000",
              "Secondary": "0.000000", "Blob": "", "Error": ""}
             for i, name, _group, _type in passmark12.MODES.values()]
    for m in marks:
        m.update(values.get(f"m{m['BenchmarkId']}", {}))
    return {"BaselineFileVersion": 12, "Version": {"Major": 12, "Minor": 0, "Build": 17696},
            "Results": {"GPUTestedIndex": 1, "DriveTestedIndex": 0, "NPUTestedIndex": 0, "Benchmarks": marks},
            "SystemInformation": {
                "GPUInfo": [{"Model": "Inside GPU"}, {"Model": "Big GPU"}],
                "NPUInfo": [{"Model": "Some NPU"}],
                "DriveInfo": {"PhysicalInfo": [{"Model": "Drive A", "Serial": "SECRET-SERIAL"}]},
                "ProcessList": ["secret-program"], "ApplicationList": ["secret-app"]}}


def _write(folder, name="PT_Baseline_2026-12-28T-10-00-00.json", **values):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(json.dumps(_file(**values)), encoding="utf-8-sig")
    return path


def test_the_marks_are_read_and_nothing_private_is_kept(tmp_path):
    text = passmark12.read_marks(_write(tmp_path, m252={"Primary": "50123.456"}))
    assert "secret" not in text.lower() and json.loads(text)["version"] == "12.0.17696"
    assert passmark12.parse_mark(252, "CPU Multi Threaded Mark", text) == (50123.456, None)
    # a test that did not run has 0 in the file
    assert passmark12.parse_mark(286, "3D Mark", text) == (None, "no '3D Mark' in PerformanceTest's results")
    failed = passmark12.read_marks(_write(tmp_path, m286={"Primary": "12.0", "Error": "no device"}))
    assert passmark12.parse_mark(286, "3D Mark", failed)[0] is None
    assert "3D Mark: no device" in passmark12.parse_mark(286, "3D Mark", failed)[1]
    assert passmark12.parse_mark(252, "CPU Multi Threaded Mark", "")[1] == "PerformanceTest wrote no results file"
    broken = tmp_path / "x.json"
    broken.write_text("{}", encoding="utf-8")
    assert passmark12.read_marks(broken) == "" and passmark12.read_marks(tmp_path / "none.json") == ""


class FakeHelper:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def passmark12(self, group, timeout, stop=None):
        self.asked.append(group)
        return self.answer


def _run(tmp_path, monkeypatch, test_id, answer):
    monkeypatch.setattr(passmark12.sys, "platform", "win32")
    helper = FakeHelper(answer)
    w = passmark12.PassMark12Workload(test_id, exe=tmp_path / passmark12.EXE_NAME, helper=helper)
    r = w.run(RunContext(output_dir=str(tmp_path / "run"), timeout_seconds=60, stop_event=threading.Event()))
    return w, r, helper


def test_a_run_keeps_its_own_mark_and_the_tested_part(tmp_path, monkeypatch):
    text = passmark12.read_marks(_write(tmp_path, m286={"Primary": "30456.78"}))
    w, r, helper = _run(tmp_path, monkeypatch, "passmark12_3d", {"status": "exited", "exit_code": 0, "marks": text})
    assert (r.status, r.score, r.unit) == ("completed", 30456.8, "points") and helper.asked == ["3D_ALL"]
    assert "tested: Big GPU" in r.note and w.needs_admin and w.needs_desktop
    assert "sends the results and this PC's system information to PassMark" in w.warning
    for status, said in (("stopped", "cancelled"), ("timed_out", "timed_out"), ("start_failed", "failed"),
                         ("exited", "invalid")):
        r = _run(tmp_path, monkeypatch, "passmark12_cpu", {"status": status, "marks": text})[1]
        assert r.status == said and r.score is None
    from app.automation.runner import SAME_EVERY_RUN
    from app.library.failures import did_not_work
    assert passmark12.ALREADY_OPEN.startswith(SAME_EVERY_RUN)       # its other runs are not started
    assert did_not_work([{"status": "failed", "note": passmark12.ALREADY_OPEN}], "2026-12-29") is None
    assert "writes test files" in passmark12.PassMark12Workload("passmark12_disk", exe=Path("x")).warning


class FakeProgram:
    """Reads the script it was given and writes a results file, as PerformanceTest 12 does."""
    writes = None
    done = 0

    def __init__(self, command, cwd=None):
        self.pid, self.returncode = -1, self.done
        assert command[1] == "--script"
        self.seen = Path(command[2]).read_text(encoding="ascii")
        type(self).script = self.seen
        if self.writes:
            _write(self.writes, "PT_Baseline_2026-12-28T-11-00-00.json", m290={"Primary": "2000.5"})

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        return self.returncode


def test_the_helper_gives_back_the_file_of_this_run_only(tmp_path, monkeypatch):
    results, work = tmp_path / "results", tmp_path / "work"
    _write(results, m290={"Primary": "1111"})                   # an older run's file

    def job(group="MEM_ALL", already=False, timeout=5):
        return admin_helper._passmark12_job(group, timeout, threading.Event(), popen=FakeProgram,
                                            folder_maker=lambda: work.mkdir() or work, program=tmp_path / "p.exe",
                                            results=results, already=lambda: already)
    assert job()["marks"] == ""                                 # it wrote nothing: the older file is not taken
    monkeypatch.setattr(FakeProgram, "writes", results)
    answer = job()
    assert passmark12.parse_mark(290, "Memory Mark", answer["marks"]) == (2000.5, None)
    assert FakeProgram.script.split()[0] == "#PT_SCRIPT_V2" and "RUN MEM_ALL" in FakeProgram.script
    assert FakeProgram.script.split()[-2:] == ["EXPORT", "EXIT"] and not work.exists()
    assert job("FORMAT_C")["status"] == "refused"
    assert job(already=True)["error"] == passmark12.ALREADY_OPEN
    ended = []
    monkeypatch.setattr("app.automation.process.terminate_tree", ended.append)
    monkeypatch.setattr(FakeProgram, "done", None)
    assert job(timeout=0.1)["status"] == "timed_out" and ended == [-1] and not work.exists()


def test_the_helper_tells_version_12_from_11():
    here, there = Pipe()
    answers = {"job": lambda g, t, s: {"op": "done", "marks": "11 " + g},
               "job12": lambda g, t, s: {"op": "done", "marks": "12 " + g}}
    t = threading.Thread(target=admin_helper.serve, args=(there,), kwargs=answers, daemon=True)
    t.start()
    here.recv_bytes()
    h = admin_helper.AdminHelper(api=object())
    h._conn = here
    assert h.passmark12("CPU_ALL", 60)["marks"] == "12 CPU_ALL"
    assert h.passmark("CPU_ALL", 60)["marks"] == "11 CPU_ALL"
    h.close()
    t.join(5)


def test_version_12_is_found_beside_11_and_installed_on_its_own(tmp_path):
    env = {"ProgramFiles": str(tmp_path)}
    folder = tmp_path / "PerformanceTest"
    folder.mkdir()
    (folder / "PerformanceTest64.exe").write_bytes(b"")
    assert passmark12.program_path("win32", env) is None        # version 11 alone
    (folder / "PerformanceTest.exe").write_bytes(b"")
    (folder / "BenchmarkSets").mkdir()
    assert passmark12.program_path("win32", env) == folder / "PerformanceTest.exe"
    assert passmark12.program_path("linux", env) is None
    keys = set()
    for arch in ("x64", "arm64"):
        for test_id in passmark12.MODES:
            keys.add(program_key(plan_for(test_id, host=Host("windows", arch)), test_id))
            assert "windows" in TEST_INFO[test_id]["supported_os"]
    eleven = program_key(plan_for("passmark_cpu", host=Host("windows", "x64")), "passmark_cpu")
    assert len(keys) == 1 and eleven not in keys                # one install for the seven, another one for version 11


def test_the_npu_test_is_hidden_only_when_there_is_surely_none():
    w = passmark12.PassMark12Workload("passmark12_npu", exe=Path("x"))
    assert "needs an NPU" in w.system_blocks(npu=lambda: False)
    assert w.system_blocks(npu=lambda: True) is None and w.system_blocks(npu=lambda: None) is None
    assert passmark12.PassMark12Workload("passmark12_cpu", exe=Path("x")).system_blocks(npu=lambda: False) is None


def test_report_and_library_know_the_seven():
    export = {"session": {}, "runs": [
        {"benchmark_name": "passmark12_npu", "status": "completed", "is_warmup": False, "unit": "points", "note": ""}],
        "summaries": {"passmark12_npu": {"stats": {"mean": 4321.0}}}}
    page = _passmark12_section(export)
    assert "PassMark PerformanceTest 12" in page and "NPU Mark" in page and "4,321" in page
    hw = {"cpu": {"name": "Some CPU", "cores": 8, "threads": 16}, "gpus": [{"name": "Big GPU", "vram_gb": 8}],
          "ram": {"total_gb": 32}, "drives": [{"model": "Drive A", "size_gb": 1000, "holds_app_data": True}]}
    parts = {t: attribution.attribute(t, m[3], hw)["part"] for t, m in passmark12.MODES.items()}
    assert parts == {"passmark12_cpu": "cpu", "passmark12_cpu_single": "cpu", "passmark12_2d": "gpu",
                     "passmark12_3d": "gpu", "passmark12_memory": "memory", "passmark12_disk": "storage",
                     "passmark12_npu": "cpu"}


def test_no_npu_is_said_and_the_test_is_then_listed_as_not_supported(tmp_path):
    from app.automation.runner import SAME_EVERY_RUN
    from app.library.failures import NOT_SUPPORTED
    data = _file()
    data["SystemInformation"]["NPUInfo"], data["Results"]["NPUTestedIndex"] = [], -1        # Radxa Dragon Q8B, 2026-12-29
    path = tmp_path / "PT_Baseline_x.json"
    path.write_text(json.dumps(data), encoding="utf-8-sig")
    why = passmark12.parse_mark(302, "NPU Mark", passmark12.read_marks(path))[1]
    assert why == passmark12.NO_NPU and why.startswith(SAME_EVERY_RUN) and any(x in why for x in NOT_SUPPORTED)
    assert "no NPU" not in passmark12.parse_mark(286, "3D Mark", passmark12.read_marks(path))[1]
    there = passmark12.read_marks(_write(tmp_path))                 # an NPU it lists, and no mark: another failure
    assert passmark12.parse_mark(302, "NPU Mark", there)[1] != passmark12.NO_NPU


class FakeDesk:
    """Windows: PerformanceTest's window (pid -1) opens behind another program's."""
    def __init__(self, takes=True):
        self.front, self.takes, self.asked = 7, takes, []

    def foreground_pid(self):
        return self.front

    def windows(self, pids):
        from app.simulation.desktop import Window
        return [Window(5, -1, "c", ""), Window(6, -1, "c", "PerformanceTest")] if pids == {-1} else []

    def focus(self, hwnd):
        self.asked.append(hwnd)
        self.front = -1 if self.takes else self.front


def test_its_window_is_brought_to_the_front_once_or_the_note_says_it_was_not(tmp_path, monkeypatch):
    monkeypatch.setattr("app.automation.process.terminate_tree", lambda pid: None)
    monkeypatch.setattr(FakeProgram, "done", None)
    monkeypatch.setattr(FakeProgram, "writes", None)

    def job(desk):
        work = tmp_path / "work"
        return admin_helper._passmark12_job("CPU_ALL", 0.5, threading.Event(), popen=FakeProgram, desk=desk,
                                            folder_maker=lambda: work.mkdir() or work, program=tmp_path / "p.exe",
                                            results=tmp_path, already=lambda: False)["in_front"]
    desk, refused = FakeDesk(), FakeDesk(takes=False)
    assert job(desk) is True and desk.asked == [6]
    assert job(refused) is False
    text = passmark12.read_marks(_write(tmp_path, m252={"Primary": "5.0"}))
    for front, said in ((False, True), (True, False)):
        r = _run(tmp_path, monkeypatch, "passmark12_cpu", {"status": "exited", "marks": text, "in_front": front})[1]
        assert ("stayed behind" in r.note) is said
