"""LM Studio's service started with a hidden console on Windows (Dragon Q8B, 2026-12-28: empty terminal windows)."""
import json
import subprocess

from app.ai import lmstudio


def _home(tmp_path):
    (tmp_path / "bin").mkdir()
    (tmp_path / ".internal").mkdir()
    exe = tmp_path / "llmster.exe"
    exe.write_bytes(b"")
    (tmp_path / ".internal" / "llmster-install-location.json").write_text(
        json.dumps({"path": str(exe), "argv": [], "cwd": str(tmp_path)}), encoding="utf-8")
    return tmp_path / "bin" / "lms.exe", exe


def _wake(lms, answers, started, windows=True):
    class Service:
        def poll(self):
            return None
    lmstudio.wake(lms, popen=lambda argv, **kw: started.append((argv, kw)) or Service(),
                  runs=lambda folder: answers.pop(0), sleep=lambda s: None, windows=windows)


def test_the_service_starts_hidden_and_is_waited_for(tmp_path):
    lms, exe = _home(tmp_path)
    started, answers = [], [False, False, True, "not asked"]
    _wake(lms, answers, started)
    (argv, kw), = started
    assert argv == [str(exe)] and kw["cwd"] == str(tmp_path) and answers == ["not asked"]
    assert kw["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)


def test_nothing_starts_when_it_runs_or_is_not_there(tmp_path):
    lms, exe = _home(tmp_path)
    started = []
    _wake(lms, [True], started)                         # running already
    _wake(lms, [], started, windows=False)              # Linux: no such windows
    exe.unlink()
    _wake(lms, [], started)                             # an old record
    _wake(tmp_path / "other" / "lms.exe", [], started)  # LM Studio's own window program: no service here
    _wake(None, [], started)
    assert started == []


def test_the_published_process_tells_whether_it_runs(tmp_path, monkeypatch):
    import os
    import psutil
    monkeypatch.setattr(psutil, "process_iter", lambda fields: [])
    record = tmp_path / "http-server.json"
    assert not lmstudio._service_runs(tmp_path)
    record.write_text(json.dumps({"port": 1, "pid": os.getpid()}), encoding="utf-8")
    assert lmstudio._service_runs(tmp_path)
    monkeypatch.setattr(psutil, "pid_exists", lambda pid: False)
    assert not lmstudio._service_runs(tmp_path)         # left by a closed one
