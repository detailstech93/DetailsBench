"""The app's libraries: every version fixed with its SHA-256 (owner 2026-12-27), and asked about at OSV."""

import io
import json
import re
from pathlib import Path

import pytest

from scripts import check_libraries

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("name", ["requirements.txt", "requirements-dev.txt"])
def test_every_library_has_a_fixed_version_and_its_hash(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    entries = re.split(r"\n(?=\S)", text.split("\n", 1)[1].strip())
    assert len(entries) > 50
    assert [e.splitlines()[0] for e in entries if not re.match(r"[A-Za-z0-9_.-]+==\S+", e) or "--hash=sha256:" not in e] == []


def test_the_lists_hold_what_the_app_asks_for():
    locked = {n.lower() for n, _ in check_libraries.versions((ROOT / "requirements.txt").read_text(encoding="utf-8"))}
    dev = {n.lower() for n, _ in check_libraries.versions((ROOT / "requirements-dev.txt").read_text(encoding="utf-8"))}
    asked = lambda f: {n.lower() for n in re.findall(r"^([A-Za-z0-9_-]+)[=>]=", (ROOT / f).read_text(encoding="utf-8"), re.M)}
    assert len(asked("requirements.in")) == 10 and asked("requirements.in") <= locked <= dev
    assert asked("requirements-dev.in") <= dev


@pytest.mark.parametrize("name", ["requirements.txt", "requirements-dev.txt"])
def test_qt_is_asked_for_by_its_parts(name):
    """The outer "PySide6" package's update took PySide6/__init__.py away: the app did not start (2026-12-29)."""
    names = {n.lower() for n, _ in check_libraries.versions((ROOT / name).read_text(encoding="utf-8"))}
    assert "pyside6" not in names
    assert {"pyside6-essentials", "pyside6-addons", "pyside6-pdf", "pyside6-webengine"} <= names


def test_known_vulnerabilities_are_named():
    answer = lambda r, timeout: io.BytesIO(json.dumps({"results": [{}, {"vulns": [{"id": "GHSA-x"}]}]}).encode())
    assert check_libraries.advisories([("a", "1"), ("b", "2")], answer) == [("b", "2", "GHSA-x")]
    with pytest.raises(ValueError):             # half an answer is not "no vulnerability"
        check_libraries.advisories([("a", "1")], answer)
