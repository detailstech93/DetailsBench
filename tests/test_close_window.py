"""Closing the app: the window goes at once, the scan and the helpers end behind it (owner 2026-12-26)."""

import sys
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from app.ui import main_window
from app.ui.main_window import BenchmarkWorker, MainWindow


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


def _close(monkeypatch, waits=False, fails=False):
    log = []

    def end_work():
        log.append("work ended")
        if fails:
            raise RuntimeError("a helper did not stop")
    window = SimpleNamespace(_waits_for_run=lambda: waits, hide=lambda: log.append("window gone"), _end_work=end_work)
    event = SimpleNamespace(accept=lambda: log.append("accepted"), ignore=lambda: log.append("ignored"))
    monkeypatch.setattr(main_window.QApplication, "exit", lambda code=0: log.append("exit"))
    try:
        MainWindow.closeEvent(window, event)
    except RuntimeError:
        log.append("error")
    return log


def test_the_window_goes_before_the_work_ends(qapp, monkeypatch):
    assert _close(monkeypatch) == ["window gone", "work ended", "accepted", "exit"]


def test_the_app_ends_also_when_a_step_fails(qapp, monkeypatch):
    assert _close(monkeypatch, fails=True) == ["window gone", "work ended", "accepted", "exit", "error"]


def test_a_running_test_is_stopped_first_with_the_window_still_there(qapp, monkeypatch):
    assert _close(monkeypatch, waits=True) == ["ignored"]


def test_the_scan_starts_no_further_step_when_the_app_closes(qapp, monkeypatch):
    steps = []
    monkeypatch.setattr(main_window, "select_adapter",
                        lambda: SimpleNamespace(build_profile=lambda: steps.append("profile")))
    monkeypatch.setattr(main_window, "discover_installed", lambda: steps.append("programs"))
    worker = BenchmarkWorker(SimpleNamespace(scan=lambda profile: steps.append("scan")))
    worker.isInterruptionRequested = lambda: True
    worker.run()
    assert steps == ["profile"]
