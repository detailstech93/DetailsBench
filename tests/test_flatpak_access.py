"""Owner 2026-12-15 (BC-250): Dolphin opens a report in Flatpak Firefox with its links working."""
import json
import subprocess
from pathlib import PurePosixPath

from app import flatpak_access


def fake_run(readable=False, flatpak=True, calls=None):
    def run(args, **kw):
        (calls if calls is not None else []).append(args)
        out, rc = "", 0
        if args[:2] == ["xdg-mime", "query"]:
            out = "org.mozilla.firefox.desktop\n"
        elif args[:2] == ["flatpak", "info"]:
            rc = 0 if flatpak else 1
        elif args[:2] == ["flatpak", "run"]:
            rc = 0 if readable else 1
        return subprocess.CompletedProcess(args, rc, out, "")
    return run


def setup(tmp_path):
    root = PurePosixPath("/var/mnt/nas/Reports/AMD BC250")       # a Linux path on every host
    report = root / "run1" / "Summary_x.html"
    (tmp_path / "settings.json").write_text(json.dumps({"reports_folder": str(root)}), encoding="utf-8")
    return root, report


def test_asked_once_then_the_reports_folder_is_given_read_only(tmp_path):
    root, report = setup(tmp_path)
    calls, asked = [], []
    ask = lambda app, folder: asked.append((app, folder)) or True
    assert flatpak_access.offer(report, tmp_path, ask, run=fake_run(calls=calls), platform="linux") is True
    assert asked == [("org.mozilla.firefox", root)]
    assert ["flatpak", "override", "--user", f"--filesystem={root}:ro", "org.mozilla.firefox"] in calls
    assert flatpak_access.offer(report, tmp_path, ask, run=fake_run(), platform="linux") is None   # once
    assert len(asked) == 1


def test_not_asked_when_not_needed(tmp_path):
    _, report = setup(tmp_path)
    never = lambda *a: (_ for _ in ()).throw(AssertionError("asked"))
    assert flatpak_access.offer(report, tmp_path, never, run=fake_run(readable=True), platform="linux") is None
    assert flatpak_access.offer(report, tmp_path, never, run=fake_run(flatpak=False), platform="linux") is None
    assert flatpak_access.offer(report, tmp_path, never, run=fake_run(), platform="win32") is None


def test_a_no_is_kept_and_nothing_is_changed(tmp_path):
    _, report = setup(tmp_path)
    calls = []
    assert flatpak_access.offer(report, tmp_path, lambda *a: False, run=fake_run(calls=calls), platform="linux") is False
    assert not any(c[:2] == ["flatpak", "override"] for c in calls)
    assert flatpak_access.offer(report, tmp_path, lambda *a: True, run=fake_run(), platform="linux") is None
