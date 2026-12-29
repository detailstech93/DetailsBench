"""An update cut off half-way (the PC lost power, the app was ended) is put right at the next start, before anything
else is loaded (owner 2026-12-29). Only Python's own modules here: Qt or any other library may be the missing part.

While it updates, <app>/.update holds state.json with what is being changed:
  libraries  pip was at work: every library is installed again from the list of the version that is there
  files      the new version was being put in place: that is finished from .update/new (nothing is downloaded)
  git        git was moving to a tag: moved there, then the libraries
A lock, which the system lets go when a program ends however it ended, says whether an update is still at work."""

import json
import os
import shutil
import subprocess
import sys
import time
from importlib.util import find_spec
from pathlib import Path
from typing import Callable, Optional

ROOT = Path(__file__).resolve().parent.parent.parent
FOLDER, STATE = ".update", "state.json"
AGAIN = ("Run the install again (the same line as the first time, or DetailsBench-Setup.bat on Windows). "
         "Your results and settings stay.")


class Lock:
    """One holder at a time, over all programs. take() is False while another has it."""

    def __init__(self, path: Path):
        self.path, self.file = Path(path), None

    def take(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        file = open(self.path, "a+")
        try:
            if os.name == "nt":
                import msvcrt
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            file.close()
            return False
        self.file = file
        return True

    def release(self) -> None:
        if self.file:
            self.file.close()           # closing lets the lock go
            self.file = None


def update_lock(root: Path) -> Lock:
    return Lock(Path(root) / FOLDER / "update.lock")


def pip_lock(root: Path) -> Lock:
    return Lock(Path(root) / FOLDER / "pip.lock")


def state(root: Path) -> Optional[dict]:
    path = Path(root) / FOLDER / STATE
    if not path.exists():
        return None
    try:
        said = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        said = None
    return said if isinstance(said, dict) else {"stage": "libraries"}


def mark(root: Path, stage: str, **more) -> None:
    """Before the change it names, on the disk itself: a power cut right after must find it."""
    path = Path(root) / FOLDER / STATE
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"stage": stage, **more}, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def clear(root: Path) -> None:
    """The update is over: the state first, then what it kept for a cut-off one."""
    folder = Path(root) / FOLDER
    (folder / STATE).unlink(missing_ok=True)
    for path in (folder / "new", folder / "app.zip"):
        shutil.rmtree(path, ignore_errors=True) if path.is_dir() else path.unlink(missing_ok=True)


def pip_command(python: str, *args: str) -> list:
    """pip, holding pip_lock itself: it can go on after the app that started it was ended."""
    return [python, str(Path(__file__).resolve()), "--pip", *args]


def _qt_there() -> bool:
    spec = find_spec("PySide6")
    return bool(spec and spec.origin)       # without its __init__.py there is a spec with no origin


def _tell(text: str) -> None:
    print(text, flush=True)
    if sys.platform.startswith("linux") and shutil.which("notify-send"):
        subprocess.run(["notify-send", "DetailsBench", text], timeout=10, check=False)


def _libraries(root: Path, run: Callable) -> bool:
    # a record pip was writing or taking away when it ended: pip refuses to replace a library that has none
    for info in (Path(p) for p in sys.path if Path(p).name == "site-packages"):
        for left in info.glob("*.dist-info"):
            if not (left / "RECORD").exists():
                shutil.rmtree(left, ignore_errors=True)
    return run(pip_command(sys.executable, "install", "--disable-pip-version-check", "-q", "--force-reinstall",
                           "--no-deps", "-r", str(Path(root) / "requirements.txt")), cwd=str(root)).returncode == 0


def _git(root: Path, tag: str, run: Callable) -> bool:
    """The copy had no changes of its own when the update began (updater.py looks first), so what differs is git's own
    half-done work; it is kept in .previous all the same."""
    def git(*args):
        return run(["git", *args], cwd=str(root), capture_output=True, text=True, timeout=300)
    (Path(root) / ".git" / "index.lock").unlink(missing_ok=True)
    changed = git("diff", "--name-only", "-z", "HEAD")
    if changed.returncode != 0:
        return False
    kept = Path(root) / ".previous" / f"cut-{int(time.time())}"
    for name in filter(None, changed.stdout.split("\0")):
        if (Path(root) / name).is_file():
            (kept / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(Path(root) / name, kept / name)
    return git("reset", "--hard", f"refs/tags/{tag}").returncode == 0


def finish(root: Path = ROOT, run: Callable = subprocess.run, tell: Callable = _tell, sleep: Callable = time.sleep,
           qt_there: Callable = _qt_there) -> str:
    """At the app's start. "" nothing to do; "again" start the app anew (its files changed); "busy" an update is at
    work in another window; "failed" said to the user, the start may still work."""
    root = Path(root)
    cut = state(root)
    ours = Path(sys.prefix).resolve().parent == root.resolve()          # the app's own .venv, never another Python
    if cut is None and (not ours or qt_there()):
        return ""
    lock = update_lock(root)
    for _ in range(5):                  # Windows lets the lock of an ended program go a moment later
        if lock.take():
            break
        sleep(1)
    else:
        tell("DetailsBench is being updated in its other window. Wait until it is done.")
        return "busy"
    pip = pip_lock(root)
    try:
        cut = state(root)               # the other one may have ended while this one started
        if cut is None and qt_there():
            return ""
        said = False
        while not pip.take():           # pip of the app that was ended, still at work
            if not said:
                tell("The last update is still installing. Please wait...")
                said = True
            sleep(1)
        pip.release()
        stage, done = (cut or {}).get("stage", "libraries"), "again"
        if stage == "files":
            tell("The last update was cut off. Finishing it...")
            from app.update import zip_copy
            zip_copy.place(root / FOLDER / "new", root)
        else:
            tell("The last update was cut off. Installing the app's libraries again: a few minutes, keep this open...")
            if stage == "git":
                if not _git(root, str(cut.get("tag")), run):
                    raise OSError("git could not finish")
                mark(root, "libraries")
            elif cut is None:
                mark(root, "libraries")
            if not _libraries(root, run):
                raise OSError("the libraries could not be installed (is the internet there?)")
        clear(root)
        tell("Done. Starting DetailsBench...")
        return done
    except Exception as e:              # said, never a start that ends without a word
        tell(f"The last update could not be finished: {e}. {AGAIN}")
        return "failed"
    finally:
        lock.release()


def _pip(args: list) -> None:
    import runpy
    lock = pip_lock(ROOT)
    if not lock.take():
        sys.exit("pip is already at work in this copy")
    sys.path.pop(0)                     # this file's folder: pip must find only its own modules
    sys.argv = ["pip", *args]
    runpy.run_module("pip", run_name="__main__", alter_sys=True)


if __name__ == "__main__" and sys.argv[1:2] == ["--pip"]:
    _pip(sys.argv[2:])
