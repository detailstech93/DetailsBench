"""Updating without Git (the release's own zip) and naming Smart App Control where it blocks a library
(owner 2026-12-24). No network, no real git needed by the update."""

import hashlib
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

from app import windows_block
from app.update import updater, zip_copy

TAG = "v0.2.0"
URL = f"https://github.com/{updater.REPO}/releases/download/{TAG}/DetailsBench-0.2.0.zip"


def _files(root: Path, files: dict, version: str) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(text.encode())
    info = {"version": version, "commit": "c" * 40,
            "files": {n: hashlib.sha256(t.encode()).hexdigest() for n, t in files.items()}}
    (root / zip_copy.INFO).write_text(json.dumps(info), encoding="utf-8")
    return root


OLD = {"app/a.py": "old", "app/same.py": "same", "app/gone.py": "gone", "requirements.txt": "x"}
NEW = {"app/a.py": "new", "app/same.py": "same", "app/added.py": "added", "requirements.txt": "x"}


def _zip(files=NEW, extra=None) -> bytes:
    out = io.BytesIO()
    info = {"version": "0.2.0", "commit": "d" * 40,
            "files": {n: hashlib.sha256(t.encode()).hexdigest() for n, t in files.items()}}
    with zipfile.ZipFile(out, "w") as z:
        for name, text in {**files, **(extra or {}), zip_copy.INFO: json.dumps(info)}.items():
            z.writestr(name, text)
    return out.getvalue()


def _release(data: bytes, digest=None) -> updater.Release:
    return updater.Release("0.2.0", TAG, "https://x/r", zip_url=URL, zip_size=len(data),
                           zip_digest=digest or "sha256:" + hashlib.sha256(data).hexdigest())


class Run:
    """pip and the start check work, git answers as told."""

    def __init__(self, git=None, fail=None):
        self.git, self.fail, self.calls = git, fail, []

    def __call__(self, command, **kw):
        self.calls.append((command, kw))
        if command[0] == "git":
            if isinstance(self.git, OSError):
                raise self.git
            return subprocess.CompletedProcess(command, self.git, "", "")
        return subprocess.CompletedProcess(command, 1 if self.fail in command else 0, "", "it broke")


def _update(root, data, run=None, release=None):
    return updater.update(release or _release(data), root=root, python="py", run=run or Run(),
                          opener=lambda request, timeout: io.BytesIO(data))


def _content(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and zip_copy.KEPT not in p.parts and p.suffix != ".lock"}


def test_a_copy_from_a_zip_updates_and_keeps_what_it_replaced(tmp_path):
    root = _files(tmp_path / "app dir", OLD, "0.1.0")
    (root / ".venv").mkdir()
    (root / ".venv" / "mine.txt").write_text("mine")
    (root / "notes.txt").write_text("my own file")
    out = _update(root, _zip())
    assert out.ok, out.message
    now = _content(root)
    assert now["app/a.py"] == b"new" and now["app/added.py"] == b"added" and "app/gone.py" not in now
    assert now[".venv/mine.txt"] == b"mine" and now["notes.txt"] == b"my own file"
    kept = Path(out.previous)
    assert kept == root / ".previous" / "0.1.0"
    assert (kept / "app/a.py").read_bytes() == b"old" and (kept / "app/gone.py").read_bytes() == b"gone"
    assert not (kept / "app/same.py").exists()
    assert zip_copy.read_info(root)["version"] == "0.2.0"


@pytest.mark.parametrize("git", [FileNotFoundError("git"), 0xC0E90002])
def test_a_git_copy_where_git_cannot_start_takes_the_zip(tmp_path, git):
    root = tmp_path / "copy"
    (root / ".git").mkdir(parents=True)
    (root / ".git" / "HEAD").write_text("ref")
    (root / "app").mkdir()
    (root / "app" / "a.py").write_text("old")
    out = _update(root, _zip(), Run(git=git))
    assert out.ok, out.message
    assert not (root / ".git").exists() and (Path(out.previous) / ".git" / "HEAD").is_file()
    assert (root / "app" / "a.py").read_text() == "new"


def test_git_that_runs_and_refuses_does_not_fall_back_to_the_zip(tmp_path):
    (tmp_path / ".git").mkdir()
    out = _update(tmp_path, _zip(), Run(git=128))
    assert not out.ok and "git could not read" in out.message and (tmp_path / ".git").exists()


@pytest.mark.parametrize("release, words", [
    (lambda d: _release(d, "sha256:" + "0" * 64), "checksum"),
    (lambda d: _release(d + b"x", "sha256:" + hashlib.sha256(d).hexdigest()), "checksum"),
    (lambda d: updater.Release("0.2.0", TAG, "u", zip_url=URL, zip_size=len(d)), "no size and checksum")])
def test_a_download_that_is_not_the_one_github_lists_changes_nothing(tmp_path, release, words):
    root = _files(tmp_path / "copy", OLD, "0.1.0")
    before, run = _content(root), Run()
    out = _update(root, _zip(), run, release(_zip()))
    assert not out.ok and words in out.message and _content(root) == before and not run.calls


@pytest.mark.parametrize("name", ["../out.py", "/abs.py", "C:/x.py", "app\\..\\x.py", ".venv/x.py", ".git/hooks/x"])
def test_a_zip_that_leaves_the_app_folder_is_refused(tmp_path, name):
    assert not zip_copy.safe_name(name)
    if "\\" in name:
        return                                      # Python's zipfile turns it into / when it writes
    root = _files(tmp_path / "copy", OLD, "0.1.0")
    before = _content(root)
    out = _update(root, _zip(extra={name: "x"}))
    assert not out.ok and "not as expected" in out.message and _content(root) == before


@pytest.mark.parametrize("fail, words", [("--pip", "libraries failed"), (updater.START_CHECK, "does not start here")])
def test_libraries_or_a_start_that_fail_leave_the_old_version(tmp_path, fail, words):
    root = _files(tmp_path / "copy", OLD, "0.1.0")
    before = _content(root)
    out = _update(root, _zip(), Run(fail=fail))
    assert not out.ok and words in out.message and _content(root) == before


def test_own_changes_are_not_overwritten(tmp_path):
    root = _files(tmp_path / "copy", OLD, "0.1.0")
    (root / "app" / "a.py").write_text("my change")
    out = _update(root, _zip())
    assert not out.ok and "changes of its own" in out.message and "app/a.py" in out.message
    assert (root / "app" / "a.py").read_text() == "my change"


def test_an_error_half_way_puts_the_old_files_back(tmp_path, monkeypatch):
    root = _files(tmp_path / "copy", OLD, "0.1.0")
    before, real = _content(root), zip_copy.shutil.copyfile

    def copy(source, target, **kw):         # Linux copies whole folders through it too: only the move itself fails
        if Path(target).name == "build_info.json.new":
            raise PermissionError("in use")
        return real(source, target, **kw)
    monkeypatch.setattr(zip_copy.shutil, "copyfile", copy)
    out = _update(root, _zip())
    assert not out.ok and "the old ones are back" in out.message and _content(root) == before


def test_the_release_list_gives_the_zip_only_from_this_project():
    def listed(url):
        return updater.newest([{"tag_name": TAG, "assets": [
            {"name": "DetailsBench-0.2.0.zip", "browser_download_url": url, "size": 5, "digest": "sha256:ab"}]}], "0.1.0")
    assert (listed(URL).zip_url, listed(URL).zip_size, listed(URL).zip_digest) == (URL, 5, "sha256:ab")
    assert listed("https://evil.example/DetailsBench-0.2.0.zip").zip_url == ""


def test_the_installer_runs_the_file_alone_into_a_new_folder(tmp_path):
    new, target = _files(tmp_path / "new", NEW, "0.2.0"), tmp_path / "Details Bench"
    command = [sys.executable, "-I", "-B", zip_copy.__file__, str(new), str(target)]
    done = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert (target / "app" / "a.py").read_text() == "new"
    (target / "app" / "a.py").write_text("my change")
    done = subprocess.run(command, capture_output=True, text=True, timeout=60)
    assert done.returncode != 0 and "Nothing was changed" in done.stderr


def test_a_copy_from_a_zip_knows_its_commit(tmp_path):
    from app.manifest import git_commit
    assert git_commit(str(_files(tmp_path, NEW, "0.2.0"))) == "c" * 40


# Windows' block, named

def test_a_blocked_library_is_not_called_missing():
    error = ImportError("long text\nDLL load failed while importing _multiarray_umath")
    say = windows_block.import_problem
    assert say("numpy", error, lambda: False, lambda m: None) == "numpy is not installed"
    assert "Smart App Control" in say("numpy", error, lambda: True, lambda m: "spec")
    assert "does not load: DLL load failed" in say("numpy", error, lambda: False, lambda m: "spec")


def test_every_stress_part_says_so(monkeypatch):
    from app.stress import cpu, drive, memory
    monkeypatch.setitem(sys.modules, "numpy", None)             # import numpy now raises ImportError
    for module in (cpu, drive, memory):
        monkeypatch.setattr(module, "import_problem", lambda name, e: f"{name} blocked")
        assert module.available() == (False, "numpy blocked")


def test_the_exit_code_of_a_blocked_program_is_explained():
    assert "Smart App Control" in windows_block.exit_text(0xC0E90002)
    assert windows_block.exit_text(1) == "exit code 1"


def test_names_windows_would_shorten_are_refused():
    from app.update.zip_copy import safe_name
    assert safe_name("app/a.py") and safe_name(".github/workflows/tests.yml")
    assert not any(safe_name(n) for n in (".git./config", ".venv /x.py", "app/a.py.", ".git/config"))
