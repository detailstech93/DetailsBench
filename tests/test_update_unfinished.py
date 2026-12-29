"""An update cut off half-way is put right at the next start (app/update/unfinished.py; owner 2026-12-29)."""

import subprocess
import sys
from pathlib import Path

import pytest

from app.update import unfinished, updater, zip_copy
from tests.test_update_zip import NEW, OLD, _content, _files


class Cut(BaseException):
    """The power goes: nothing after it runs, no "except Exception" either."""


@pytest.fixture
def root(tmp_path, monkeypatch):
    root = _files(tmp_path / "copy", OLD, "0.1.0")
    monkeypatch.setattr(unfinished.sys, "prefix", str(root / ".venv"))
    return root


def _finish(root, run=None, qt=True, **kw):
    said = []
    out = unfinished.finish(root, run=run or (lambda c, **k: subprocess.CompletedProcess(c, 0, "", "")),
                            tell=said.append, qt_there=lambda: qt, **kw)
    return out, said


def test_nothing_to_do_says_nothing_and_writes_nothing(root):
    before = {p for p in root.rglob("*")}
    assert _finish(root) == ("", []) and {p for p in root.rglob("*")} == before


@pytest.mark.parametrize("at", range(4))
def test_a_move_cut_at_any_file_is_finished_and_the_apps_files_are_there_at_every_moment(root, monkeypatch, at):
    _files(root / ".update" / "new", NEW, "0.2.0")
    unfinished.mark(root, "files")
    real, count = zip_copy.os.replace, [0]

    def replace(a, b):
        if count[0] == at:
            raise Cut
        count[0] += 1
        real(a, b)
    with monkeypatch.context() as m:
        m.setattr(zip_copy.os, "replace", replace)
        with pytest.raises(Cut):
            zip_copy.place(root / ".update" / "new", root)
    assert (root / "app/a.py").read_text() in ("old", "new") and zip_copy.read_info(root)["version"] == "0.1.0"
    out, said = _finish(root)
    assert out == "again" and "Finishing it" in said[0]
    now = _content(root)
    assert now["app/a.py"] == b"new" and now["app/added.py"] == b"added" and "app/gone.py" not in now
    assert zip_copy.read_info(root)["version"] == "0.2.0" and not zip_copy.changed_files(root)
    assert unfinished.state(root) is None and not (root / ".update" / "new").exists()
    assert any(p.read_bytes() == b"old" for p in (root / ".previous").rglob("a.py"))


def test_pip_cut_off_installs_every_library_of_the_version_that_is_there(root, monkeypatch):
    site = root / ".venv" / "Lib" / "site-packages"
    for name in ("whole-1.dist-info", "half-1.dist-info"):
        (site / name).mkdir(parents=True)
    (site / "whole-1.dist-info" / "RECORD").write_text("x")
    monkeypatch.setattr(unfinished.sys, "path", [str(site)])
    unfinished.mark(root, "libraries")
    calls = []

    def run(command, **kw):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0)
    assert _finish(root, run)[0] == "again" and unfinished.state(root) is None
    assert len(calls) == 1 and {"--force-reinstall", "--no-deps", str(root / "requirements.txt")} <= set(calls[0])
    assert (site / "whole-1.dist-info").exists() and not (site / "half-1.dist-info").exists()     # pip refuses it


def test_it_is_tried_again_at_the_next_start_when_it_could_not(root):
    unfinished.mark(root, "libraries")
    out, said = _finish(root, lambda c, **k: subprocess.CompletedProcess(c, 1))
    assert out == "failed" and "Run the install again" in said[-1] and unfinished.state(root)


def test_a_missing_qt_file_alone_is_enough_but_never_in_another_python(root, monkeypatch):
    assert _finish(root, qt=False)[0] == "again"
    monkeypatch.setattr(unfinished.sys, "prefix", str(root.parent / "conda"))
    assert _finish(root, qt=False) == ("", [])


def test_a_second_window_never_touches_an_update_at_work(root):
    unfinished.mark(root, "libraries")
    lock = unfinished.update_lock(root)
    assert lock.take()
    waits = []
    out, said = _finish(root, lambda *a, **k: pytest.fail("changed while it updates"), sleep=waits.append)
    assert out == "busy" and "other window" in said[0] and len(waits) == 5
    lock.release()
    assert _finish(root)[0] == "again"


def test_pip_that_outlived_the_app_is_waited_for(root):
    unfinished.mark(root, "libraries")
    pip, order = unfinished.pip_lock(root), []
    assert pip.take()

    def sleep(_):
        order.append("waited")
        pip.release()

    def run(command, **kw):
        order.append("pip")
        return subprocess.CompletedProcess(command, 0)
    assert _finish(root, run, sleep=sleep)[0] == "again" and order == ["waited", "pip"]


def test_the_lock_is_let_go_when_its_program_is_ended(root):
    code = ("import os, sys; sys.path.insert(0, sys.argv[1]); from app.update.unfinished import update_lock; "
            "lock = update_lock(sys.argv[2]); assert lock.take(); print('held', flush=True); "
            "sys.stdin.readline(); os._exit(1)")
    other = subprocess.Popen([sys.executable, "-c", code, str(Path(unfinished.__file__).parents[2]), str(root)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        assert other.stdout.readline().strip() == "held"
        assert not unfinished.update_lock(root).take()
    finally:
        other.communicate("end\n", timeout=30)
    lock = unfinished.update_lock(root)
    assert lock.take()
    lock.release()


def test_git_cut_off_is_moved_to_its_tag_and_what_differed_is_kept(root):
    (root / ".git").mkdir()
    (root / ".git" / "index.lock").write_text("")
    unfinished.mark(root, "git", tag="v0.2.0")
    calls = []

    def run(command, **kw):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, "app/a.py\0" if "diff" in command else "", "")
    assert _finish(root, run)[0] == "again"
    assert calls[1] == ["git", "reset", "--hard", "refs/tags/v0.2.0"] and "--force-reinstall" in calls[2]
    assert not (root / ".git" / "index.lock").exists()
    assert [p.read_text() for p in (root / ".previous").rglob("a.py")] == ["old"]


def test_the_installer_takes_a_cut_off_copy_that_looks_changed(root, tmp_path):
    (root / "app/a.py").write_text("half")
    new = _files(tmp_path / "new", NEW, "0.2.0")
    command = [sys.executable, "-I", "-B", zip_copy.__file__, str(new), str(root)]
    assert subprocess.run(command, capture_output=True, timeout=60).returncode != 0      # the user's own change
    unfinished.mark(root, "files")
    assert subprocess.run(command, capture_output=True, timeout=60).returncode == 0
    assert (root / "app/a.py").read_text() == "new" and unfinished.state(root) is None


def test_the_repair_needs_no_library_of_the_app():
    """Any of them may be the missing one: it runs with Python alone."""
    root = Path(unfinished.__file__).parents[2]
    code = (f"import sys; sys.path.insert(0, {str(root)!r}); from app.update import unfinished, zip_copy; "
            "print(sorted(m for m in sys.modules if m.split('.')[0] in ('PySide6', 'psutil', 'requests')))")
    done = subprocess.run([sys.executable, "-I", "-S", "-c", code], capture_output=True, text=True, timeout=60)
    assert done.stdout.strip() == "[]", done.stderr


def test_the_update_marks_each_change_before_it(tmp_path):
    from tests.test_update_zip import Run, _update, _zip
    root, seen = _files(tmp_path / "copy", OLD, "0.1.0"), []

    class Look(Run):
        def __call__(self, command, **kw):
            seen.append(("--pip" in command, (unfinished.state(root) or {}).get("stage")))
            return super().__call__(command, **kw)
    assert _update(root, _zip(), Look()).ok
    assert seen[0] == (True, "libraries") and seen[-1] == (False, None) and unfinished.state(root) is None
    assert updater.update(updater.Release("0.2.0", "v0.2.0", "u"), root=root).ok is False
