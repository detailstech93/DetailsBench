"""The administrator helper with fake connections, a fake PassMark and a plain folder: nothing runs elevated."""

import json
import sys
import threading
from multiprocessing import Pipe
from pathlib import Path

import pytest

from app.frames import admin_helper


def _talk(conn, message):
    conn.send_bytes(json.dumps(message).encode("utf-8"))
    return json.loads(conn.recv_bytes().decode("utf-8"))


def test_the_helper_does_only_its_fixed_job_and_ends_when_told():
    app_end, helper_end = Pipe()
    jobs = []

    def job(group, timeout, stop):
        jobs.append((group, timeout))
        return {"op": "done", "status": "exited", "exit_code": 0, "csv": "CPU Mark,1\n"}
    t = threading.Thread(target=admin_helper.serve, args=(helper_end,), kwargs={"job": job}, daemon=True)
    t.start()
    assert json.loads(app_end.recv_bytes())["hello"] == "pcbm-admin-helper"
    assert _talk(app_end, {"op": "passmark", "group": "CPU_ALL", "timeout": 60})["csv"] == "CPU Mark,1\n"
    answer = _talk(app_end, {"op": "run", "exe": r"C:\Windows\System32\cmd.exe", "args": ["/c", "whoami"]})
    assert answer["status"] == "refused" and "unknown job" in answer["error"]
    app_end.send_bytes(json.dumps({"op": "exit"}).encode("utf-8"))
    t.join(5)
    assert not t.is_alive() and jobs == [("CPU_ALL", 60.0)]


def test_the_helper_ends_when_the_app_goes_away():
    app_end, helper_end = Pipe()
    t = threading.Thread(target=admin_helper.serve, args=(helper_end,), daemon=True)
    t.start()
    app_end.recv_bytes()
    app_end.close()
    t.join(5)
    assert not t.is_alive()


class FakeProc:
    def __init__(self, command, cwd=None, startupinfo=None):
        self.command, self.returncode = command, None
        script = Path(command[2])
        text = script.read_text(encoding="ascii")
        FakeProc.seen = (command, cwd, text)
        csv_line = next(l for l in text.splitlines() if l.startswith("EXPORTCSV"))
        Path(csv_line.split('"')[1]).write_text("CPU Mark,31245.6\n", encoding="utf-8")
        self.returncode = 0

    def poll(self):
        return self.returncode

    def kill(self):
        pass

    def wait(self, timeout=None):
        return self.returncode


def test_passmark_job_uses_its_own_folder_and_names(tmp_path):
    work = tmp_path / "admin-only"
    program = tmp_path / "PerformanceTest" / "PerformanceTest64.exe"

    def make():
        work.mkdir()
        return work
    answer = admin_helper._passmark_job("CPU_ALL", 60, threading.Event(), popen=FakeProc, folder_maker=make,
                                        program=program)
    assert answer["status"] == "exited" and answer["csv"] == "CPU Mark,31245.6\n"
    command, cwd, text = FakeProc.seen
    assert command[0] == str(program) and command[1] == "/s" and Path(command[2]).parent == work
    assert cwd == str(program.parent) and "RUN CPU_ALL" in text and str(work) in text
    assert not work.exists()                       # the work folder is deleted afterwards
    bad = admin_helper._passmark_job("CPU_ALL\r\nEXECUTE x", 60, threading.Event(), popen=FakeProc,
                                     folder_maker=make, program=program)
    assert bad["status"] == "refused" and not work.exists()


def test_the_app_side_sends_a_job_and_reads_the_answer():
    app_end, helper_end = Pipe()
    t = threading.Thread(target=admin_helper.serve, args=(helper_end,),
                         kwargs={"job": lambda g, t, s: {"op": "done", "status": "exited", "csv": g}}, daemon=True)
    t.start()
    app_end.recv_bytes()
    h = admin_helper.AdminHelper(api=object())
    h._conn = app_end
    assert h.active() and h.passmark("G3D_ALL", 60)["csv"] == "G3D_ALL"
    h.close()
    t.join(5)
    assert not h.active() and not t.is_alive()
    assert h.passmark("CPU_ALL", 60)["status"] == "start_failed"


def test_the_helper_command_and_a_declined_prompt(monkeypatch):
    program, params = admin_helper.helper_command(r"\\.\pipe\pcbm-admin-x", "ab")
    assert program == sys.executable and params.endswith(r"main.py --admin-helper \\.\pipe\pcbm-admin-x ab")
    assert params.startswith("-I ")
    assert admin_helper.helper_main(["not-our-pipe", "ab"]) == 2


@pytest.mark.skipif(sys.platform != "win32", reason="named pipes of multiprocessing are Windows-only")
def test_a_declined_prompt_starts_nothing():
    class Api:
        def shell_execute(self, program, params, cwd, show):
            return None, 1223
    h = admin_helper.AdminHelper(api=Api())
    assert h.start() == "the administrator prompt was declined" and not h.active()
    assert admin_helper.begin(h) == "the administrator prompt was declined" and admin_helper.session() is None


def test_presentmon_job_takes_only_the_apps_capture_flags(tmp_path):
    """Owner, 2026-11-04: a line of games asks once; the helper runs PresentMon with checked flags only."""
    from app.frames.presentmon import capture_game_args
    args = capture_game_args(r"C:\Users\x\run\presentmon.csv", ["Game.exe", "Launcher (x64).exe"], 600)
    out = admin_helper.presentmon_args(args, r"C:\Windows\Temp\pcbm-1\r.csv")
    assert out[out.index("--output_file") + 1] == r"C:\Windows\Temp\pcbm-1\r.csv"
    assert out.count("--process_name") == 2 and "--terminate_on_proc_exit" in out
    for bad in (["--process_name", r"..\x.exe", "--output_file", "a"], ["--process_name", "g.exe"],
                ["--process_name", "g.exe", "--output_file", "a", "--etl_file", "b"],
                ["--process_name", "g.exe", "--output_file", "a", "--session_name", "Other"]):
        with pytest.raises(ValueError):
            admin_helper.presentmon_args(bad, "x")

    work = tmp_path / "admin-only"
    program = tmp_path / "PresentMon-2.6.0-x64.exe"
    program.write_bytes(b"MZ")
    seen = {}

    class Proc:
        def __init__(self, command, cwd=None, creationflags=0):
            seen["command"] = command
            Path(command[command.index("--output_file") + 1]).write_text("Application,MsBetweenPresents\n")
            self.returncode = 0

        def poll(self):
            return self.returncode

    def make():
        work.mkdir()
        return work
    started = threading.Event()
    answer = admin_helper._presentmon_job(str(program), args, 60, threading.Event(), started, popen=Proc,
                                          folder_maker=make)
    assert answer["status"] == "exited" and answer["text"] == "Application,MsBetweenPresents\n"
    assert started.is_set() and Path(seen["command"][seen["command"].index("--output_file") + 1]).parent == work
    assert not work.exists()
    other = tmp_path / "cmd.exe"
    other.write_bytes(b"MZ")
    assert admin_helper._presentmon_job(str(other), args, 60, threading.Event(), threading.Event(), popen=Proc,
                                        folder_maker=make)["status"] == "refused"


def test_a_capture_through_the_helper_comes_back_in_parts(tmp_path, monkeypatch):
    monkeypatch.setattr(admin_helper, "PART", 5)
    app_end, helper_end = Pipe()

    def job(program, args, timeout, stop, started):
        started.set()
        import time
        time.sleep(0.5)
        return {"op": "done", "status": "exited", "exit_code": 0, "duration_seconds": 1.0, "text": "a,b\n1,2\n3,4\n"}
    t = threading.Thread(target=admin_helper.serve, args=(helper_end,), kwargs={"presentmon_job": job}, daemon=True)
    t.start()
    app_end.recv_bytes()
    h = admin_helper.AdminHelper(api=object())
    h._conn = app_end
    monkeypatch.setattr(admin_helper, "_session", h)
    out = tmp_path / "presentmon.csv"
    began = []
    outcome = admin_helper.run_presentmon("PresentMon.exe", ["--process_name", "g.exe", "--output_file", str(out)],
                                          None, 60, on_started=lambda: began.append(1))
    assert outcome.status == "exited" and outcome.exit_code == 0 and began == [1]
    assert out.read_text() == "a,b\n1,2\n3,4\n"
    h.close()
    t.join(5)


def test_a_game_s_runs_record_every_program_so_no_run_is_lost_by_name():
    """Owner 2026-12-21: PresentMon 2.6 filtered by name missed BL3 runs 1-2 twice; the app picks each run's game by
    its process id, so the capture names no process and the helper takes that."""
    from app.frames.presentmon import capture_game_args
    args = capture_game_args(r"C:\Users\x\run\presentmon.csv", [], 600, until_exit=False)
    assert "--process_name" not in args and "--terminate_on_proc_exit" not in args
    out = admin_helper.presentmon_args(args, r"C:\Windows\Temp\pcbm-1\r.csv")
    assert out[out.index("--output_file") + 1] == r"C:\Windows\Temp\pcbm-1\r.csv"


class WaitingProc(FakeProc):
    """PerformanceTest behind a box nobody answers."""
    def __init__(self, command, cwd=None, startupinfo=None):
        super().__init__(command, cwd, startupinfo)
        self.returncode = None

    def kill(self):
        self.returncode = 1


def test_passmark_3d_on_windows_arm_does_not_wait_on_its_own_box(tmp_path):
    from app.pro import passmark

    def ended(exe, group, box):
        work = tmp_path / "work"
        return admin_helper._passmark_job(group, 0.5, threading.Event(), popen=WaitingProc, program=tmp_path / exe,
                                          folder_maker=lambda: work.mkdir() or work, arm_box=lambda: box)["status"]
    assert ended(passmark.ARM64_EXE_NAME, "G3D_ALL", True) == "arm_box"
    assert ended(passmark.ARM64_EXE_NAME, "G3D_ALL", False) == "timed_out"
    assert ended(passmark.EXE_NAME, "G3D_ALL", True) == "timed_out"        # only on Windows ARM, only the 3D tests
    assert ended(passmark.ARM64_EXE_NAME, "G2D_ALL", True) == "timed_out"
