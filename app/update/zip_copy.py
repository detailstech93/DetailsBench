"""Install or update a copy from the release's own zip, with Python alone (owner 2026-12-24): on a PC with Smart App
Control on, Windows blocks Git (GEEKOM, 2026-12-23), and a normal user has no other use for it.

The zip (scripts/make_release_zip.py) holds the app and build_info.json: version, commit, and each file's SHA-256.
fetch: HTTPS from this project's releases only; size and SHA-256 against GitHub's before anything is unpacked.
place: every file checked again, then the changed ones swapped; what they replace is kept in .previous/. Any error
puts the old files back. Files that are not the app's (.venv, the user's own) are never touched.

install.ps1 runs this file on its own:  python zip_copy.py <unpacked folder> <app folder>
so it imports nothing of the app."""

import hashlib
import json
import os
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Callable, List, Optional

INFO = "build_info.json"
KEPT = ".previous"
MAX_ZIP, MAX_UNPACKED = 100 * 2 ** 20, 400 * 2 ** 20


class ZipProblem(Exception):
    pass


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(2 ** 20), b""):
            h.update(block)
    return h.hexdigest()


def safe_name(name: str) -> bool:
    """A plain path inside the app folder, not in the folders that are not the app's."""
    parts = PurePosixPath(name).parts
    return bool(parts) and not any(c in name for c in '\\:') and not name.startswith("/") and \
        ".." not in parts and parts[0].lower() not in (".venv", ".git", ".update", KEPT) and \
        not any(p.endswith((".", " ")) for p in parts)          # Windows drops these: ".git." would be .git


def read_info(root: Path) -> Optional[dict]:
    """build_info.json of a copy made from a release zip, or None."""
    try:
        info = json.loads((Path(root) / INFO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return info if isinstance(info, dict) and isinstance(info.get("files"), dict) and info["files"] else None


def changed_files(root: Path) -> List[str]:
    """The app's files that are no longer as the release had them (the user's own changes)."""
    files = (read_info(root) or {}).get("files", {})
    return [n for n, h in files.items() if safe_name(n) and (Path(root) / n).is_file() and sha256(Path(root) / n) != h]


def fetch(url: str, size: int, digest: str, folder: Path, opener: Callable = urllib.request.urlopen) -> Path:
    """Download the zip, check it against GitHub's size and SHA-256, unpack it; the unpacked folder."""
    if not url.startswith("https://") or not 0 < size <= MAX_ZIP or not digest.startswith("sha256:"):
        raise ZipProblem("GitHub gave no size and checksum for this version")
    archive = Path(folder) / "app.zip"
    request = urllib.request.Request(url, headers={"User-Agent": "DetailsBench-update"})
    got = 0
    with opener(request, timeout=60) as answer, open(archive, "wb") as out:
        for block in iter(lambda: answer.read(2 ** 18), b""):
            got += len(block)
            if got > size:
                break
            out.write(block)
    if got != size or sha256(archive) != digest[len("sha256:"):].lower():
        raise ZipProblem("the downloaded file is not the one GitHub lists (size or checksum differs)")
    new = Path(folder) / "new"
    with zipfile.ZipFile(archive) as z:
        entries = [i for i in z.infolist() if not i.is_dir()]
        bad = [i.filename for i in entries if not safe_name(i.filename)]
        if bad or sum(i.file_size for i in entries) > MAX_UNPACKED:
            raise ZipProblem(f"the zip is not as expected ({bad[0] if bad else 'too large'})")
        z.extractall(new, entries)
    verify(new)
    return new


def verify(new: Path) -> dict:
    """The unpacked folder holds exactly what its build_info.json lists."""
    info = read_info(new)
    if info is None:
        raise ZipProblem(f"{INFO} is missing or not readable")
    for name, digest in info["files"].items():
        if not safe_name(name) or not (new / name).is_file() or sha256(new / name) != digest:
            raise ZipProblem(f"a file is missing or damaged: {name}")
    return info


def _keep_folder(root: Path) -> Path:
    old = str((read_info(root) or {}).get("version") or "before-zip")
    n = 1
    while (root / KEPT / (old if n == 1 else f"{old}-{n}")).exists():
        n += 1
    return root / KEPT / (old if n == 1 else f"{old}-{n}")


def place(new: Path, root: Path) -> Path:
    """Put the unpacked version in the app folder; the folder that keeps what it replaced."""
    new, root = Path(new), Path(root)
    info, old = verify(new), read_info(root)
    names = list(info["files"]) + [INFO]                                        # its list of files goes last
    gone = [n for n in (old or {}).get("files", {}) if n not in info["files"] and safe_name(n)]
    root.mkdir(parents=True, exist_ok=True)
    kept = _keep_folder(root)               # shortcut: older ones stay (changed files only), clean up if they grow
    moved, added = [], []

    def put_away(name: str) -> None:
        (kept / name).parent.mkdir(parents=True, exist_ok=True)
        os.replace(root / name, kept / name)
        moved.append(name)

    try:                                    # its list of files goes last: with it, this copy is the new version
        for name in gone:
            if (root / name).is_file():
                put_away(name)
        if (root / ".git").exists():                    # it describes the old version, and Git does not run here
            put_away(".git")
        for name in names:
            target = root / name
            if target.is_file() and sha256(target) == sha256(new / name):
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            fresh = target.with_name(target.name + ".new")
            shutil.copyfile(new / name, fresh)          # a new time, so Python does not use an old .pyc
            with open(fresh, "rb+") as f:
                os.fsync(f.fileno())                    # on the disk before it counts: a power cut left empty files
            if target.exists():                         # a copy: the file is there, old or new, at every moment
                (kept / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(target, kept / name)
                moved.append(name)
            else:
                added.append(name)
            os.replace(fresh, target)
    except OSError as e:
        for name in moved:
            os.replace(kept / name, root / name)
        for name in added:
            (root / name).unlink(missing_ok=True)
        raise ZipProblem(f"the new files could not be put in place, the old ones are back: {e}") from e
    return kept


if __name__ == "__main__":
    try:
        folder = Path(sys.argv[2])
        cut = folder / ".update" / "state.json"         # an update cut off (unfinished.py): not the user's changes
        own = [] if cut.exists() else changed_files(folder)
        if own:
            raise ZipProblem("this copy has changes of its own: " + ", ".join(own[:8]))
        place(Path(sys.argv[1]), folder)
        cut.unlink(missing_ok=True)
    except (ZipProblem, OSError) as problem:
        sys.exit(f"Nothing was changed: {problem}")
