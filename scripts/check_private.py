"""Nothing private may be public (owner, 2026-12-27). Run before every push and release, on the owner's PC:

    python scripts/check_private.py

Reads this commit and everything the public branches and tags on GitHub ever held (git's whole history) and looks for keys, tokens,
databases and results, and for this PC's own secrets: its settings, its library signing key and its id. Prints names
only, never a value. Exit code 1 when something is found. tests/test_check_private.py looks at today's files in every
test run."""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = re.compile(r"\.(db|sqlite3?|pem|key|env|log|zip)$|(^|/)(settings\.json|library_signing_key.*|packages/.+\.json)$", re.I)
SECRETS = {
    "private key": rb"-----BEGIN [A-Z ]*PRIVATE KEY-----\s+[A-Za-z0-9+/]{40}",
    "GitHub token": rb"\b(gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{60})",
    "Home Assistant token": rb"\beyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{20,}",
    "Geekbench claim key": rb"claim\?key=(?!0+\b)\w*\d\w*",
}
# this PC's settings that say something about its owner; the others (a game's resolution, ...) are ordinary words
MINE = re.compile(r"token|topic|plug|room|url$|folder|password|secret", re.I)
# found 2026-12-27, harmless, taken out of the tests but still in the history up to that commit: the id of the owner's
# PC (a hash) and the claim key of one trial Geekbench run
KNOWN_UNTIL, KNOWN = "944f7b7", {"this PC's id", "Geekbench claim key"}


def found_in(data: bytes) -> list:
    return [name for name, pattern in SECRETS.items() if re.search(pattern, data)]


def _git(*args, given: bytes = None) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, input=given, capture_output=True, timeout=300, check=True).stdout


def _my_secrets(data_dir: Path) -> dict:
    mine = {}

    def walk(value, name):
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, f"{name}/{k}")
        elif isinstance(value, str) and len(value) > 7 and MINE.search(name) and "license" not in name:
            mine[f"setting {name}"] = value.encode()
    settings = data_dir / "settings.json"
    if settings.is_file():
        walk(json.loads(settings.read_text(encoding="utf-8")), "")
    for f in data_dir.glob("library_signing_key*"):
        for i, word in enumerate(w for w in f.read_text(encoding="utf-8").split() if len(w) > 40):
            mine[f"{f.name} part {i + 1}"] = word.encode()
    return mine


def main() -> int:
    sys.path.insert(0, str(ROOT))
    from app.environment.hardware import capture
    from app.paths import get_data_dir
    mine = _my_secrets(get_data_dir())
    unit = (capture() or {}).get("unit_id")
    if unit:
        mine["this PC's id"] = unit.encode()
    print("This PC's own values looked for:", ", ".join(sorted(mine)) or "none")
    bad = []
    objects = dict((line.split(" ", 1) + [""])[:2] for line in
                   _git("rev-list", "--objects", "HEAD", "--remotes", "--tags").decode("utf-8", "replace").splitlines())
    bad += [f"file {name}" for name in sorted(set(objects.values())) if FILES.search(name)]
    known = {line.split()[0] for line in _git("rev-list", "--objects", KNOWN_UNTIL).decode("utf-8", "replace").splitlines()}
    data, at = _git("cat-file", "--batch", given="\n".join(objects).encode()), 0
    while at < len(data):
        end = data.index(b"\n", at)
        sha, _, size = data[at:end].split()
        body, at = data[end + 1:end + 1 + int(size)], end + 2 + int(size)
        where = f"{objects[sha.decode()] or 'commit'} ({sha.decode()[:7]})"
        bad += [f"{name} in {where}" for name in found_in(body) + [k for k, v in mine.items() if v in body]
                if not (name in KNOWN and sha.decode() in known)]
    print(f"{len(objects)} files and commits of the public history read.")
    print("\n".join(["FOUND:"] + bad) if bad else "Nothing private found.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
