"""run_process with REAL child processes (the current Python), no mocks."""

import os
import sys
import threading
import time

import psutil
import pytest

from app.automation.process import run_process
from app.automation.workload import WorkloadResult

PY = sys.executable


def run(tmp_path, code, timeout=30, stop=None):
    stop = stop or threading.Event()
    return run_process([PY, "-c", code], tmp_path / "out.txt", tmp_path / "err.txt", timeout, stop)


def test_exit_code_and_output_files(tmp_path):
    outcome = run(tmp_path, "import sys; print('hello'); print('oops', file=sys.stderr); sys.exit(3)")
    assert outcome.exit_code == 3 and not outcome.timed_out and not outcome.cancelled
    assert (tmp_path / "out.txt").read_text(encoding="utf-8").strip() == "hello"
    assert (tmp_path / "err.txt").read_text(encoding="utf-8").strip() == "oops"


def test_large_output_does_not_block(tmp_path):
    outcome = run(tmp_path, "print('x' * 5_000_000)")
    assert outcome.exit_code == 0
    assert (tmp_path / "out.txt").stat().st_size >= 5_000_000


def test_timeout_terminates_only_our_tree(tmp_path):
    code = ("import subprocess, sys, time\n"
            "c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
            "print(c.pid, flush=True)\n"
            "time.sleep(60)\n")
    start = time.monotonic()
    outcome = run(tmp_path, code, timeout=2)
    assert outcome.timed_out and not outcome.cancelled
    assert time.monotonic() - start < 15
    child_pid = int((tmp_path / "out.txt").read_text(encoding="utf-8").split()[0])
    assert child_pid in outcome.terminated
    time.sleep(0.5)
    assert not psutil.pid_exists(child_pid) or psutil.Process(child_pid).status() == psutil.STATUS_ZOMBIE


def test_stop_event_cancels(tmp_path):
    stop = threading.Event()
    threading.Timer(0.5, stop.set).start()
    outcome = run(tmp_path, "import time; time.sleep(60)", timeout=None, stop=stop)
    assert outcome.cancelled and not outcome.timed_out
    assert outcome.duration_seconds < 15


def test_missing_executable(tmp_path):
    outcome = run_process([str(tmp_path / "nope.exe")], tmp_path / "o", tmp_path / "e", 5, threading.Event())
    assert outcome.exit_code is None and outcome.start_error


@pytest.mark.parametrize("kwargs", [
    {"status": "failed", "score": 0.0},
    {"status": "completed"},
    {"status": "weird"},
])
def test_workload_result_rejects_inconsistent(kwargs):
    with pytest.raises(ValueError):
        WorkloadResult(**kwargs)


@pytest.mark.skipif(os.name != "nt", reason="Windows consoles only")
def test_a_hidden_console_still_writes_to_the_files(tmp_path):
    out, err = tmp_path / "out.txt", tmp_path / "err.txt"
    r = run_process([sys.executable, "-c", "print('CB 123.4')"], out, err, 30, threading.Event(), hidden_console=True)
    assert r.exit_code == 0 and "CB 123.4" in out.read_text()


@pytest.mark.skipif(os.name != "nt", reason="Windows consoles only")
def test_text_written_only_into_the_console_is_caught(tmp_path):
    """Cinebench 2026 writes its score into its console, not into a file (session 15: an empty file)."""
    from app.automation.console_capture import capture_command
    out, err = tmp_path / "out.txt", tmp_path / "err.txt"
    command = 'cmd.exe /d /c "echo CB 2101.53 (0.00)> CON & echo plain line"'
    run_process(command, out, err, 30, threading.Event(), hidden_console=True)
    assert "CB" not in out.read_text()                      # the old way: lost
    r = run_process(capture_command(command), out, err, 60, threading.Event(), hidden_console=True)
    assert r.exit_code == 0 and out.read_text().splitlines() == ["plain line", "CB 2101.53 (0.00)"]


def test_full_speed_tree_sets_each_process_once(monkeypatch):
    """Throttling off for the started program and its children, each once; nothing off Windows (2026-12-03)."""
    import app.automation.process as process
    import app.stress.cpu as cpu

    class P:
        def __init__(self, pid, kids=()):
            self.pid, self.kids = pid, list(kids)

        def children(self, recursive=False):
            return self.kids

    tree = {10: P(10, [P(11), P(12)])}
    monkeypatch.setattr(process.psutil, "Process", lambda pid: tree[pid])
    calls = []
    monkeypatch.setattr(cpu, "full_speed", lambda pid=None: calls.append(pid) or True)
    monkeypatch.setattr(process.os, "name", "nt")
    done = set()
    process.full_speed_tree(10, done)
    process.full_speed_tree(10, done)
    assert calls == [10, 11, 12]
    monkeypatch.setattr(process.os, "name", "posix")
    process.full_speed_tree(10, set())
    assert calls == [10, 11, 12]
