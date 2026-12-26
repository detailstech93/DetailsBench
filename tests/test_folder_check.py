"""Owner 2026-12-12: each start, a picked library or reports folder that cannot be reached is said, with the fix."""

import pytest

from app.paths import save_setting
from app.ui import folder_check


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(folder_check, "PAUSE", 0)


def test_a_share_that_answers_a_little_later_is_not_said(tmp_path):
    """Owner 2026-12-26 (Olares One, just started): "cannot be reached" though the library opened a moment later."""
    save_setting(tmp_path, "library_folder", str(tmp_path / "lib"))
    waited = []

    def sleep(seconds):
        waited.append(seconds)
        if len(waited) == 2:
            (tmp_path / "lib").mkdir()
    assert folder_check.unreachable(tmp_path, sleep) == [] and len(waited) == 2


def test_a_folder_that_cannot_be_reached_is_named_with_its_fix(tmp_path):
    assert folder_check.unreachable(tmp_path) == []                                  # nothing picked: nothing said
    (tmp_path / "lib").mkdir()
    save_setting(tmp_path, "library_folder", str(tmp_path / "lib"))
    save_setting(tmp_path, "reports_folder", str(tmp_path / "new reports"))          # not made yet, its place is there
    assert folder_check.unreachable(tmp_path) == []
    save_setting(tmp_path, "library_folder", str(tmp_path / "share" / "Database"))
    save_setting(tmp_path, "reports_folder", str(tmp_path / "share" / "Reports"))
    found = folder_check.unreachable(tmp_path)
    assert [name for name, _ in found] == ["Results library", "Reports"]
    text = folder_check.message(found)
    assert "Advanced > Library folder" in text and "Advanced > Reports folder" in text and "Database" in text


def test_the_check_runs_away_from_the_window_and_says_it(tmp_path):
    from PySide6.QtWidgets import QApplication, QLabel, QWidget
    QApplication.instance() or QApplication([])
    save_setting(tmp_path, "library_folder", str(tmp_path / "share" / "Database"))
    window = QWidget()
    window.status_label = QLabel()
    folder_check.check_later(window, tmp_path, start=lambda fn: fn())
    assert window._folder_box.isVisible() and not window._folder_box.isModal()
    assert "cannot be reached" in window.status_label.text()
    window._folder_box.close()
