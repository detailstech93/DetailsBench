"""Nothing private may be in the public files (owner, 2026-12-27: "always")."""
import subprocess
from pathlib import Path

import pytest

from scripts.check_private import FILES, found_in

ROOT = Path(__file__).resolve().parent.parent


def test_no_key_token_database_or_result_is_among_the_apps_files():
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, timeout=60)
    except OSError:
        pytest.skip("no git here")
    if out.returncode:
        pytest.skip("not a git copy (installed from the zip)")
    names = [n for n in out.stdout.decode("utf-8").split("\0") if n and (ROOT / n).is_file()]
    assert len(names) > 100
    assert [n for n in names if FILES.search(n)] == []
    assert [(n, found_in((ROOT / n).read_bytes())) for n in names if found_in((ROOT / n).read_bytes())] == []


def test_what_counts_as_private():
    token = "ey" + "J" + ".".join(["a" * 30] * 3)         # put together here: this file must pass its own test
    assert found_in(token.encode()) == ["Home Assistant token"]
    assert found_in(("ghp_" + "a" * 36).encode()) == ["GitHub token"]
    assert found_in(("-----BEGIN OPENSSH " + "PRIVATE KEY-----\n" + "b" * 60).encode()) == ["private key"]
    assert found_in(("claim?" + "key=123456").encode()) == ["Geekbench claim key"]
    assert found_in(b"claim?key=000000 and plain words") == []
    assert all(FILES.search(n) for n in ("my.db", "a/settings.json", "library_signing_key", "packages/x/s1/a.json"))
    assert not FILES.search("app/settings.py")
