"""Is there a newer DetailsBench, and update this copy to it (owner, 2026-10-20: "either the user goes to Advanced and
updates, or the app checks when it opens, says there is an update, and they download it if they want").

Where new versions come from: the GitHub Releases of detailstech93/DetailsBench. A release is a tag vX.Y.Z (a
"-beta.N" or "-rc.N" ending is a test version, offered only when "Include beta versions" is on); app/__init__.py's __version__
is this copy's version. The check is one HTTPS GET of the public releases list (GitHub's REST API, no sign-in):
nothing about this PC is sent. While the repository is private GitHub answers 404 and the check says "no published
release yet".

When: at every start (settings.json "update_check", on by default; "update_last_check" keeps the last), and Advanced >
Updates > "Check now". Never while tests run (app/ui/update_ui.py). A version the user skipped is not offered again
("update_skip").

Update: only on the user's click. A git copy (install.sh on Linux and WSL, a git clone on Windows):
  git status (no changes of its own) -> git fetch <the project's GitHub> <tag> -> git merge --ff-only <tag> (the copy moves to the
  release; a copy with commits of its own, such as a development copy, is never changed) -> pip install -r
  requirements.txt with the app's own Python -> restart. The commit it came from is kept ("update_previous") to go
  back with git. The data folder (database, settings, reports) is not touched.
A copy without git, or where git cannot start (Smart App Control blocks it, GEEKOM 2026-12-23), takes the release's
own zip (app/update/zip_copy.py): download and check -> libraries -> the new version starts -> only then swap.
A packaged build gets the release page to download from instead.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from app import __version__
from app.update import unfinished, zip_copy

REPO = "detailstech93/DetailsBench"
RELEASES_URL = f"https://api.github.com/repos/{REPO}/releases?per_page=20"
PAGE_URL = f"https://github.com/{REPO}/releases"
USER_AGENT = "DetailsBench-update-check"
ROOT = Path(__file__).resolve().parent.parent.parent
VERSION = re.compile(r"^v?(\d+)\.(\d+)(?:\.(\d+))?(?:-([0-9A-Za-z.]+))?$")
# settings.json keys
CHECK_KEY, LAST_KEY, SKIP_KEY, BETA_KEY, PREVIOUS_KEY = (
    "update_check", "update_last_check", "update_skip", "update_beta", "update_previous")
# owner, 2026-10-24: every version is a beta for now, so "Include beta versions" is on until someone unticks it
# (the check at start then finds betas too). Set it to False with the first final release.
BETA_DEFAULT = True


def version_key(text: str) -> Optional[tuple]:
    """A sortable key for "v1.2.3" / "1.2.3-beta.2", or None. A final version sorts after its betas."""
    m = VERSION.match((text or "").strip())
    if not m:
        return None
    pre = m.group(4)
    parts = tuple((0, int(p)) if p.isdigit() else (1, p) for p in pre.split(".")) if pre else ()
    return int(m.group(1)), int(m.group(2)), int(m.group(3) or 0), 0 if pre else 1, parts


def is_beta(text: str) -> bool:
    m = VERSION.match((text or "").strip())
    return bool(m and m.group(4))


@dataclass
class Release:
    version: str            # "0.2.0" (the tag without its v)
    tag: str                # "v0.2.0"
    url: str                # the release's page
    notes: str = ""
    beta: bool = False
    zip_url: str = ""       # the release's own zip (zip_name), GitHub's size and "sha256:..." of it
    zip_size: int = 0
    zip_digest: str = ""


def zip_name(tag: str) -> str:
    return f"DetailsBench-{tag.lstrip('v')}.zip"


def _zip_of(release: dict, tag: str) -> dict:
    for a in release.get("assets") or []:
        url = str(a.get("browser_download_url") or "")
        if a.get("name") == zip_name(tag) and url.startswith(f"https://github.com/{REPO}/releases/download/"):
            return {"zip_url": url, "zip_size": int(a.get("size") or 0), "zip_digest": str(a.get("digest") or "")}
    return {}


@dataclass
class Check:
    release: Optional[Release] = None       # a newer version, or None
    message: str = ""                       # what to show (the newest version, or why nothing is known)
    error: bool = False


def newest(releases: list, current: str = __version__, beta: bool = False) -> Optional[Release]:
    """The newest release above the current version (no drafts; betas only when asked for), from GitHub's list."""
    best, best_key = None, version_key(current)
    if best_key is None:
        return None
    for r in releases if isinstance(releases, list) else []:
        if not isinstance(r, dict) or r.get("draft"):
            continue
        tag = str(r.get("tag_name") or "")
        key = version_key(tag)
        if key is None or ((r.get("prerelease") or is_beta(tag)) and not beta):
            continue
        if key > best_key:
            best, best_key = r, key
    if best is None:
        return None
    tag = str(best["tag_name"])
    return Release(version=tag.lstrip("v"), tag=tag, url=str(best.get("html_url") or PAGE_URL),
                   notes=str(best.get("body") or "")[:4000], beta=bool(best.get("prerelease") or is_beta(tag)),
                   **_zip_of(best, tag))


def check(opener: Callable = urllib.request.urlopen, current: str = __version__, beta: bool = False,
          timeout: float = 20) -> Check:
    req = urllib.request.Request(RELEASES_URL, headers={"User-Agent": USER_AGENT,
                                                       "Accept": "application/vnd.github+json"})
    try:
        with opener(req, timeout=timeout) as resp:
            releases = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return Check(message="No published release yet (the project's releases page is not public).")
        return Check(message=f"The check failed: GitHub answered {e.code}.", error=True)
    except (OSError, ValueError) as e:
        return Check(message=f"The check failed (no internet?): {e}", error=True)
    found = newest(releases, current, beta)
    if found:
        return Check(release=found, message=f"Version {found.version} is out (this is {current}).")
    return Check(message=f"DetailsBench {current} is the newest version.")


def due(settings: dict, now: Optional[datetime] = None) -> bool:
    """Check at start? Every start unless turned off (owner, 2026-11-17: 0.1.13 came out after that day's check and
    the GEEKOM said nothing; most apps check at every start). The last check is still kept (update_last_check)."""
    return settings.get(CHECK_KEY, True) is not False


def offered(found: Optional[Release], settings: dict) -> bool:
    """Offer it in the bar, unless the user skipped this version."""
    return bool(found) and settings.get(SKIP_KEY) != found.version


# ---- the update ------------------------------------------------------------------------------------------------
@dataclass
class Outcome:
    ok: bool
    message: str
    previous: Optional[str] = None          # the commit the copy was on
    log: List[str] = field(default_factory=list)


NOT_STARTED = -1000                     # the program could not be started at all


@contextmanager
def _no_error_windows():
    """Windows shows "Bad Image" in a window and waits for a click when it blocks a program's library; the programs
    started in here end with the error instead."""
    if os.name != "nt":
        yield
        return
    import ctypes
    before = ctypes.windll.kernel32.SetErrorMode(0x0001)        # SEM_FAILCRITICALERRORS
    ctypes.windll.kernel32.SetErrorMode(before | 0x0001)
    try:
        yield
    finally:
        ctypes.windll.kernel32.SetErrorMode(before)


def git_copy(root: Path = ROOT) -> bool:
    return (root / ".git").exists() and not getattr(sys, "frozen", False)


def can_update(release: Release, root: Path = ROOT) -> bool:
    return git_copy(root) or bool(release.zip_url and not getattr(sys, "frozen", False))


# the new version's own start: every module its window needs, nothing opened and nothing written
QT_CHECK = "from PySide6 import __version__"       # fails when PySide6/__init__.py is gone (requirements.in says how)
START_CHECK = "import app, app.ui.main_window; print(app.__version__)"


def update(release: Release, root: Path = ROOT, python: str = sys.executable, run: Callable = subprocess.run,
           progress: Callable[[str], None] = lambda text: None,
           opener: Callable = urllib.request.urlopen) -> Outcome:
    """Move this copy to the release and install its Python libraries. Never forces anything. Cut off half-way, the
    next start puts it right (app/update/unfinished.py)."""
    lock = unfinished.update_lock(root)
    try:
        if not lock.take():
            return Outcome(False, "This copy is already being updated in another window.")
        return _update(release, root, python, run, progress, opener)
    except OSError as e:
        return Outcome(False, f"Not updated: {e}")
    finally:
        lock.release()


def _update(release: Release, root: Path, python: str, run: Callable, progress: Callable[[str], None],
            opener: Callable) -> Outcome:
    if not can_update(release, root):
        return Outcome(False, f"This copy cannot update itself: download version {release.version} from "
                              f"{release.url}")
    if version_key(release.tag) is None:
        return Outcome(False, f"Not a version tag: {release.tag!r}")
    log: List[str] = []

    def step(command: List[str], timeout: int, **kw) -> Tuple[int, str]:
        try:
            res = run(command, **{"cwd": str(root), "capture_output": True, "text": True, "timeout": timeout,
                                  "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0), **kw})
        except (OSError, subprocess.SubprocessError) as e:
            log.append(f"$ {' '.join(command)}\n{e}")
            return NOT_STARTED if isinstance(e, OSError) else -1, str(e)
        text = ((res.stdout or "") + (res.stderr or "")).strip()
        log.append(f"$ {' '.join(command)}\n{text}")
        return res.returncode, text

    def last_line(text: str) -> str:
        lines = [l for l in text.splitlines() if l.strip()]
        return lines[-1][:300] if lines else "no output"

    def pip_install(folder: Path) -> Tuple[int, str]:
        progress("Installing the Python libraries...")
        unfinished.mark(root, "libraries")
        pip = unfinished.pip_command(python, "install", "--disable-pip-version-check")
        code, text = step([*pip, "-r", str(folder / "requirements.txt")], 1800)
        if code == 0 and step([python, "-c", QT_CHECK], 60)[0] != 0:
            progress("Some library files are missing: installing the Python libraries again...")
            code, text = step([*pip, "--force-reinstall", "--no-deps", "-r", str(folder / "requirements.txt")], 1800)
        if code == 0 or step([python, "-c", QT_CHECK], 60)[0] == 0:
            unfinished.clear(root)              # else the next start puts the libraries right
        return code, text

    def from_zip() -> Outcome:
        own = zip_copy.changed_files(root)
        if own:
            return Outcome(False, "This copy has changes of its own, so it was not updated (nothing was changed):\n"
                           + "\n".join(own[:8]), log=log)
        try:
            with tempfile.TemporaryDirectory(prefix="detailsbench-") as tmp:
                progress("Downloading the new version...")
                new = zip_copy.fetch(release.zip_url, release.zip_size, release.zip_digest, Path(tmp), opener)
                code, text = pip_install(new)
                if code != 0:
                    return Outcome(False, "Not updated: installing the new version's Python libraries failed: "
                                          f"{last_line(text)}", log=log)
                progress("Checking that the new version starts...")
                code, text = step([python, "-B", "-c", START_CHECK], 180, cwd=str(new),
                                  env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
                if code != 0:
                    return Outcome(False, f"Not updated: the new version does not start here: {last_line(text)}",
                                   log=log)
                progress(f"Moving to {release.tag}...")
                ready = root / unfinished.FOLDER / "new"        # beside the app: a cut-off move is finished from it
                shutil.rmtree(ready, ignore_errors=True)
                shutil.copytree(new, ready)
                unfinished.mark(root, "files")
                kept = zip_copy.place(ready, root)
                unfinished.clear(root)
        except (OSError, ValueError, zip_copy.ZipProblem, zipfile.BadZipFile) as e:
            unfinished.clear(root)
            return Outcome(False, f"Not updated: {e}", log=log)
        return Outcome(True, f"Updated to {release.version}. Restart the app to use it.", str(kept), log)

    if not git_copy(root):
        return from_zip()
    progress("Checking this copy...")
    with _no_error_windows():
        code, text = step(["git", "status", "--porcelain", "--untracked-files=no"], 60)
    if code == NOT_STARTED or code >= 0xC0000000:       # no git, or Windows refused to load it
        if release.zip_url:
            return from_zip()
        return Outcome(False, f"Git does not start here (not installed, or blocked by Windows): download version "
                              f"{release.version} from {release.url}", log=log)
    if code != 0:
        return Outcome(False, f"git could not read this copy: {last_line(text)}", log=log)
    if text:
        return Outcome(False, "This copy has changes of its own, so it was not updated (nothing was changed):\n"
                       + "\n".join(text.splitlines()[:8]), log=log)
    code, previous = step(["git", "rev-parse", "HEAD"], 60)
    previous = previous.strip() if code == 0 else None
    progress("Downloading the new version...")
    # the tag itself, from the project's GitHub: a copy whose "origin" is elsewhere (copied from another PC) got
    # nothing from "git fetch origin" (owner, 2026-10-24, Fedora: "refs/tags/v0.1.1-beta - not something we can merge")
    code, text = step(["git", "fetch", "--no-tags", f"https://github.com/{REPO}.git",
                       f"+refs/tags/{release.tag}:refs/tags/{release.tag}"], 600)
    if code != 0:
        return Outcome(False, f"Downloading failed (git fetch): {last_line(text)}", log=log)
    progress(f"Moving to {release.tag}...")
    unfinished.mark(root, "git", tag=release.tag)
    code, text = step(["git", "merge", "--ff-only", f"refs/tags/{release.tag}"], 120)
    if code != 0:
        unfinished.clear(root)
        return Outcome(False, f"This copy could not move to {release.tag} without changing its own commits (a "
                              f"development copy?), so it was left as it was: {last_line(text)}", previous, log)
    code, text = pip_install(root)
    if code != 0:
        return Outcome(False, f"The app is now {release.version}, but installing its Python libraries failed: "
                              f"{last_line(text)}. Close it and run the install again.", previous, log)
    return Outcome(True, f"Updated to {release.version}. Restart the app to use it.", previous, log)


def restart_command(root: Path = ROOT, python: str = sys.executable) -> List[str]:
    return [python, str(root / "scripts" / "main.py")]
