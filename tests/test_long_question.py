import sys
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from app.catalog import INSTALLED, TestEntry
from app.ui.long_question import LongQuestion, screen_room
from app.ui.run_tests import RunTestsDialog


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


def test_a_long_question_fits_the_screen_and_its_buttons_answer(qapp):
    text = "\n".join(f"line {i}" for i in range(400))
    q = LongQuestion(None, "Run", text, [("Yes", True), ("No", False)], default=1)
    assert q.height() <= screen_room(None) and q.buttons[1].isDefault()
    q.buttons[0].click()
    assert q.value is True
    short = LongQuestion(None, "Run", "one line", [("Install", "install"), ("Cancel", None)])
    assert short.height() < 300
    short.buttons[1].click()
    assert short.value is None


def test_a_question_asked_while_a_window_is_open_comes_over_it(qapp):
    # Olares, 2026-12-26: the sensors' question opened under the Remote window and could not be clicked
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QDialog, QWidget
    from app.ui.long_question import ask_yes_no
    main = QWidget()
    main.show()
    remote = QDialog(main)
    seen, answers = [], []

    def look():
        question = next(w for w in qapp.topLevelWidgets() if isinstance(w, LongQuestion) and w.isVisible())
        seen.append((question.parentWidget() is remote, qapp.activeModalWidget() is question))
        question._pick(True)

    def ask():
        QTimer.singleShot(50, look)
        answers.append(ask_yes_no(main, "Start it?", "Start it?"))
        remote.accept()
    QTimer.singleShot(0, ask)
    remote.exec()
    main.close()
    assert seen == [(True, True)] and answers == [True]


def test_the_run_dialog_is_short_and_the_list_opens_on_a_click(qapp):
    """Owner 2026-12-24 (GMKtec): 26 names and a long time line stood before the settings."""
    entries = [TestEntry(id=f"t{i}", name=f"Test {i}", group="cpu" if i < 2 else "gpu", mode="automatic",
                         state=INSTALLED, state_reason="", compatible=True, compatibility_reason="", verified=True,
                         expected_minutes=1 if i else None, time_source="this PC") for i in range(5)]
    d = RunTestsDialog(entries, SimpleNamespace(repetitions=3, warmup_runs=1, cooldown_seconds=0), [])
    assert d.time.text() == "About 18 min 30 s, plus 1 test with no known time"      # with the 2 min of rest
    assert d.details.isHidden() and "cooling waits" in d.expected.text()
    from PySide6.QtWidgets import QLabel
    seen = [w.text() for w in d.findChildren(QLabel) if w.isVisibleTo(d)]
    assert "5 tests" in seen and "CPU 2 · GPU 3" in seen and not any("Test 3" in t for t in seen)
    d.more.click()
    assert any("• Test 3" in w.text() for w in d.findChildren(QLabel) if w.isVisibleTo(d))
    d.more.click()
    assert d.details.isHidden()


def test_the_start_question_lists_what_to_know_and_counts_the_unverified(qapp):
    from app.ui.automation_panel import AutomationPanel
    tools = [SimpleNamespace(display_name=n, spec=SimpleNamespace(verified=v)) for n, v in (("A", True), ("B", False))]
    info = {"total_runs": 8, "short_time": "about 5 min", "skipped": [], "text": "x"}
    text = AutomationPanel.short_question(info, tools, ["Uploads the result (there). More.", "Uploads the result."])
    assert text.startswith("Run 2 tests\n\n8 runs, about 5 min.\n") and "WARNING" not in text
    assert text.endswith("Before you start:\n• Uploads the result.\n"
                         "• 1 test is not verified on a real computer yet.")


def test_the_run_dialog_scrolls_instead_of_hiding_its_buttons(qapp):
    entries = [TestEntry(id=f"t{i}", name=f"Test {i}", group="cpu", mode="automatic", state=INSTALLED,
                         state_reason="", compatible=True, compatibility_reason="", verified=True)
               for i in range(60)]
    profile = SimpleNamespace(repetitions=1, warmup_runs=0, cooldown_seconds=0)
    d = RunTestsDialog(entries, profile, entries[:30])
    assert d.height() <= screen_room(None) and d.scroll.widget() is not None
