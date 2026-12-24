"""Questions in two parts (owner 2026-12-24): what matters first, the rest behind "Show details", nothing left out."""

import sys

import pytest
from PySide6.QtWidgets import QApplication

from app import short_text
from app.ui.long_question import Card, LongQuestion


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


def test_the_two_parts_of_a_question():
    text = short_text.with_details("Install it?", "https://example.org/a.zip")
    assert short_text.split(text) == ("Install it?", "https://example.org/a.zip")
    assert short_text.split("one part") == ("one part", "")
    assert short_text.split(short_text.add_note(text, " Note.")) == ("Install it? Note.", "https://example.org/a.zip")
    assert short_text.add_note("one part", " Note.") == "one part Note."
    assert short_text.first_sentences(["Slow (very). More.", "Slow. Other.", "Hot."]) == ["Slow.", "Hot."]


def test_details_are_hidden_until_asked_and_ticks_start_empty(qapp):
    card = Card("License", ["Free for evaluation."], [("a", "I read it", ""), ("b", "Run it", "needs 9 GB")])
    q = LongQuestion(None, "Install", short_text.with_details("Install 2 programs\n\n5 MB.", "SHA-256 abc"),
                     [("Cancel", None), ("Install", True)], 1, [card])
    assert q.details.isHidden() and not q.more.isHidden() and "abc" not in q.label.text()
    assert not any(box.isChecked() for box in q.boxes.values())
    q.more.click()
    assert not q.details.isHidden() and q.more.text() == "Hide details"
    q.boxes["b"].setChecked(True)
    q.buttons[1].click()
    assert q.value is True and card.ticked == {"b"}


def test_a_question_without_details_has_no_link(qapp):
    q = LongQuestion(None, "Run", "one line", [("OK", True)])
    assert q.more.isHidden() and q.details.isHidden()


def test_an_address_and_checksum_are_details_but_the_license_is_seen_first():
    from app.install import winget
    pkg = winget.Package("t", "a.b", name="Tool", version="1", publisher="P", url="https://example.org/t.exe",
                         sha256="ab" * 32, size_bytes=5_000_000)
    short, details = short_text.split(winget.confirm_text(pkg))
    assert "accept the program's license" in short and "administrator rights" in short and "example.org" in short
    assert pkg.sha256 in details and pkg.url in details and pkg.sha256 not in short
