"""KDE input plan (owner 2026-12-11): on Linux the app runs as "detailsbench", so KDE's yes covers only the app."""
import os

import pytest

from app.linux_name import DONE, NAME, own_name


def _python(tmp_path):
    exe = tmp_path / "bin" / "python"
    exe.parent.mkdir()
    exe.write_text("")
    exe.chmod(0o755)
    return exe


def test_nothing_on_windows_outside_a_venv_or_when_already_named(tmp_path):
    exe, called = _python(tmp_path), []
    run = lambda *a: called.append(a)
    assert not own_name(["main.py"], str(exe), "win32", {}, True, run)
    assert not own_name(["main.py"], str(exe), "linux", {}, False, run)       # a system Python: nothing written
    assert not own_name(["main.py"], str(exe), "linux", {DONE: "1"}, True, run)
    assert not own_name(["main.py"], str(tmp_path / "bin" / NAME), "linux", {}, True, run)
    assert called == [] and not (tmp_path / "bin" / NAME).exists()


def test_restarts_once_through_the_link(tmp_path):
    exe, called, env = _python(tmp_path), [], {}
    try:
        os.symlink("python", tmp_path / "probe")
    except (OSError, NotImplementedError):
        pytest.skip("this PC cannot make links (Windows without developer mode)")
    assert own_name(["main.py", "--x"], str(exe), "linux", env, True, lambda *a: called.append(a))
    link = tmp_path / "bin" / NAME
    assert link.is_symlink() and os.readlink(link) == "python" and env[DONE] == "1"
    assert called == [(str(link), [str(link), "main.py", "--x"])]


def test_a_link_that_cannot_be_made_keeps_the_app_running(tmp_path, monkeypatch):
    from pathlib import Path

    def refuse(self, target):
        raise PermissionError("read-only")
    monkeypatch.setattr(Path, "symlink_to", refuse)
    assert not own_name(["main.py"], str(_python(tmp_path)), "linux", {}, True, lambda *a: 1 / 0)
