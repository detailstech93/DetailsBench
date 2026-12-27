"""install.sh: the one-command Linux install (owner, 2026-10-20). Read only: nothing is run."""

import re
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "install.sh"


def test_the_installer_is_whole_and_linux_ready():
    raw = SCRIPT.read_bytes()
    text = raw.decode("utf-8")
    assert raw.startswith(b"#!/usr/bin/env bash\n")
    # a download cut halfway runs nothing: everything is in main(), called on the last line
    assert text.rstrip().splitlines()[-1] == 'main "$@"'
    for manager in ("apt-get", "dnf", "pacman", "zypper"):
        assert manager in text
    assert "requirements.txt" in text and ".venv" in text and "--ff-only" in text
    assert "libxcb-cursor0" in text           # Qt 6.5+ will not open a window without it


def test_an_old_system_gets_its_own_checked_python_in_the_apps_folder():
    """Owner 2026-12-27: a board that comes with Ubuntu 22.04 (Python 3.10) is tested as it is sold."""
    text = SCRIPT.read_text(encoding="utf-8")
    assert "sha256sum -c" in text and '"$dir/.python/' in text
    assert len(re.findall(r"sum=[0-9a-f]{64} ;;", text)) == 2          # ARM and x86
    assert text.index("sha256sum -c") < text.index("tar -xzf") < text.index('"$python" -m venv --clear')
    ignored = (SCRIPT.parent / ".gitignore").read_text(encoding="utf-8")
    assert ".python/" in ignored
    locked = (SCRIPT.parent / "requirements.txt").read_text(encoding="utf-8")
    assert re.search(r"^pyside6==6\.8\.0\.2 ; python_full_version < '3\.12' and platform_machine == 'aarch64'", locked, re.M)


def test_shell_scripts_keep_lf_endings():
    attributes = (SCRIPT.parent / ".gitattributes").read_text(encoding="utf-8")
    assert "*.sh text eol=lf" in attributes


def test_the_project_has_its_license():
    assert "GNU GENERAL PUBLIC LICENSE" in (SCRIPT.parent / "LICENSE").read_text(encoding="utf-8")[:200]
