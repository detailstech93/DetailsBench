"""install.sh: the one-command Linux install (owner, 2026-10-20). Read only: nothing is run."""

import re
import subprocess
import sys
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
    # Ubuntu 26.04 and Fedora 45 without a desktop, 2026-12-31: Qt's Wayland part had no libwayland-cursor.so.0
    assert text.count("libwayland-cursor") == 3


def test_an_old_system_gets_its_own_checked_python_in_the_apps_folder():
    """Owner 2026-12-27: a board that comes with Ubuntu 22.04 (Python 3.10) is tested as it is sold."""
    text = SCRIPT.read_text(encoding="utf-8")
    assert "sha256sum -c" in text and '"$dir/.python/' in text
    assert len(re.findall(r"sum=[0-9a-f]{64} ;;", text)) == 1          # x86; ARM: the next test
    assert text.index("sha256sum -c") < text.index("tar -xzf") < text.index('"$python" -m venv --clear')
    ignored = (SCRIPT.parent / ".gitignore").read_text(encoding="utf-8")
    assert ".python/" in ignored


def test_an_old_arm_system_gets_the_same_qt_with_every_file_checked():
    """PyPI's last Qt for ARM with glibc under 2.39 is 6.8.0, which crashed in the tests: conda-forge's is used there."""
    text = SCRIPT.read_text(encoding="utf-8")
    assert text.index("micromamba\" | sha256sum -c") < text.index('chmod +x "$tmp/micromamba"')
    lines = (SCRIPT.parent / "requirements-old-arm.txt").read_text(encoding="utf-8").splitlines()
    files = lines[lines.index("@EXPLICIT") + 1:]
    assert len(files) > 50
    for line in files:
        assert re.fullmatch(r"https://conda\.anaconda\.org/conda-forge/(linux-aarch64|noarch)/[^/#]+#sha256:[0-9a-f]{64}", line), line
    locked = (SCRIPT.parent / "requirements.txt").read_text(encoding="utf-8")
    versions = re.findall(r"^pyside6-essentials==(\S+) ; (.+?) \\", locked, re.M)
    assert len(versions) == 1                                          # one Qt for every system
    assert "python_full_version >= '3.12' or platform_machine != 'aarch64'" in versions[0][1]
    assert any(f"/pyside6-{versions[0][0]}-py311" in line for line in files)


def test_shell_scripts_keep_lf_endings():
    attributes = (SCRIPT.parent / ".gitattributes").read_text(encoding="utf-8")
    assert "*.sh text eol=lf" in attributes


def test_the_project_has_its_license():
    assert "GNU GENERAL PUBLIC LICENSE" in (SCRIPT.parent / "LICENSE").read_text(encoding="utf-8")[:200]


def test_the_windows_installers_library_check_is_silent():
    """An error line there ended install.ps1 before its repair (owner's GEEKOM, 2026-12-29)."""
    text = (SCRIPT.parent / "install.ps1").read_text(encoding="utf-8")
    code = re.search(r'& \$venv -c "(import sys, importlib[^"]+)"', text).group(1)
    for name, exit_code in (("json", 0), ("no_such_module_here", 3)):
        res = subprocess.run([sys.executable, "-c", code.replace("PySide6", name)], capture_output=True, timeout=60)
        assert (res.returncode, res.stderr) == (exit_code, b"")


def test_a_new_linux_is_tried_on_github_as_a_user_has_it():
    root = SCRIPT.parent
    text = (root / "tests" / "fresh_linux.sh").read_text(encoding="utf-8")
    assert text.count("bash source/install.sh --no-start") == 2 and "ldd" in text and "Window shown" in text
    jobs = (root / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
    assert "bash /src/tests/fresh_linux.sh" in jobs
    for image in ("ubuntu:26.04", "fedora:45", "archlinux:latest", "cachyos/cachyos:latest"):
        assert f'"{image}"' in jobs
