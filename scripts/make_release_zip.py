"""The release's own zip, for copies that update without Git (app/update/zip_copy.py).

    python scripts/make_release_zip.py v0.1.30-beta <folder>

Makes DetailsBench-<version>.zip from that tag: its files as git keeps them, and build_info.json (version, commit,
each file's SHA-256). Upload it to the GitHub release of the same tag; GitHub adds the checksum the app checks."""

import hashlib
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.update.updater import zip_name
from app.update.zip_copy import INFO, fetch, sha256

ROOT = Path(__file__).resolve().parent.parent


def make(tag: str, folder: Path, root: Path = ROOT) -> Path:
    def git(*args) -> bytes:
        return subprocess.run(["git", "-C", str(root), "-c", "core.autocrlf=false", *args], check=True,
                              capture_output=True, timeout=120).stdout
    commit = git("rev-parse", f"{tag}^{{commit}}").decode().strip()
    out = Path(folder) / zip_name(tag)
    with zipfile.ZipFile(io.BytesIO(git("archive", "--format=zip", commit))) as source, \
            zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        files = {}
        for entry in source.infolist():
            if not entry.is_dir():
                data = source.read(entry)
                files[entry.filename] = hashlib.sha256(data).hexdigest()
                z.writestr(entry, data, zipfile.ZIP_DEFLATED)
        z.writestr(INFO, json.dumps({"version": tag.lstrip("v"), "commit": commit, "files": files}, indent=1))
    return out


if __name__ == "__main__":
    import tempfile
    made = make(sys.argv[1], Path(sys.argv[2]))
    with tempfile.TemporaryDirectory() as tmp:          # read it back the way the app will
        fetch("https://check", made.stat().st_size, "sha256:" + sha256(made), Path(tmp),
              opener=lambda request, timeout: open(made, "rb"))
    print(made, made.stat().st_size, "sha256:" + sha256(made))
