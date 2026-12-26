"""Every question before an install, a download or a run. What matters for the answer is seen first, the rest is
behind "Show details" (app/short_text.py, owner 2026-12-24); the text scrolls and the buttons stay visible (a
QMessageBox grows with its text and pushes its buttons off a laptop screen)."""

import dataclasses
import webbrowser
from typing import Dict, List, Optional, Sequence, Set, Tuple

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton,
                               QScrollArea, QVBoxLayout, QWidget)

from app.short_text import split
from app.ui.look import mark

SCREEN_SHARE = 0.85
WIDTH = 640
TITLE_LENGTH = 70                   # a longer first line stays normal text


def screen_room(widget: Optional[QWidget]) -> int:
    """Height a dialog may take on the screen of `widget` (or the primary screen)."""
    screen = (widget.screen() if widget is not None else None) or QApplication.primaryScreen()
    return int(screen.availableGeometry().height() * SCREEN_SHARE) if screen is not None else 800


@dataclasses.dataclass
class Card:
    """Something the owner decides on its own inside a question: nothing in it is ticked for them."""
    title: str
    lines: List[str] = dataclasses.field(default_factory=list)
    ticks: List[Tuple[str, str, str]] = dataclasses.field(default_factory=list)      # (key, label, note on the right)
    link: str = ""
    link_text: str = ""
    ticked: Set[str] = dataclasses.field(default_factory=set)       # the answer: the keys left ticked


def _text(words: str, look: str = "") -> QLabel:
    label = QLabel(words)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return mark(label, look) if look else label


class LongQuestion(QDialog):
    def __init__(self, parent, title: str, text: str, buttons: Sequence[Tuple[str, object]], default: int = 0,
                 cards: Optional[Sequence[Card]] = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.value = None
        self.boxes: Dict[str, QCheckBox] = {}
        self.cards = list(cards or [])
        short, details = split(text)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 20, 22, 18)
        outer.setSpacing(12)
        body = QWidget()
        self.column = QVBoxLayout(body)
        self.column.setContentsMargins(0, 0, 10, 0)        # room for the scroll bar
        self.column.setSpacing(12)
        head, _, rest = short.partition("\n\n")
        if rest and "\n" not in head and len(head) <= TITLE_LENGTH:
            self.column.addWidget(_text(head, "big"))
            short = rest
        self.label = _text(short)
        self.column.addWidget(self.label)
        for card in self.cards:
            self.column.addWidget(self._card(card))
        self.details = mark(QFrame(), "card")
        inside = QVBoxLayout(self.details)
        inside.setContentsMargins(16, 12, 16, 12)
        inside.addWidget(_text(details))
        self.details.setVisible(False)
        self.column.addWidget(self.details)
        self.column.addStretch(1)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setWidget(body)
        outer.addWidget(self.scroll)
        row = QHBoxLayout()
        self.more = mark(QPushButton("Show details"), "link")
        self.more.setAutoDefault(False)
        self.more.clicked.connect(self._toggle)
        self.more.setVisible(bool(details))
        row.addWidget(self.more)
        row.addStretch(1)
        self.buttons: List[QPushButton] = []
        for i, (label, value) in enumerate(buttons):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, v=value: self._pick(v))
            b.setDefault(i == default)
            b.setAutoDefault(i == default)
            if cards is not None and i == default:     # an install: the button is the brand's
                mark(b, "amber")
            row.addWidget(b)
            self.buttons.append(b)
        outer.addLayout(row)
        self._fit()

    def _card(self, card: Card) -> QFrame:
        frame = mark(QFrame(), "card")
        inside = QVBoxLayout(frame)
        inside.setContentsMargins(16, 12, 16, 12)
        inside.setSpacing(8)
        inside.addWidget(_text(card.title))
        for line in card.lines:
            inside.addWidget(_text(line, "sub"))
        rows = [(QCheckBox(label), key, note) for key, label, note in card.ticks] or [(None, "", "")]
        for box, key, note in rows:
            row = QHBoxLayout()
            if box is not None:
                self.boxes[key] = box
                row.addWidget(box)
            row.addStretch(1)
            if note:
                row.addWidget(mark(QLabel(note), "sub"))
            if card.link and box is rows[-1][0]:
                link = mark(QPushButton(card.link_text or "Open"), "link")
                link.setAutoDefault(False)
                link.clicked.connect(lambda _=False, url=card.link: webbrowser.open(url))
                row.addWidget(link)
            if row.count() > 1:
                inside.addLayout(row)
        return frame

    def _toggle(self):
        show = self.details.isHidden()
        self.details.setVisible(show)
        self.more.setText("Hide details" if show else "Show details")
        self._fit()
        if show:                            # below the cards: brought into view, or the click seems to do nothing
            QTimer.singleShot(0, lambda: self.scroll.verticalScrollBar().setValue(self.details.y()))

    def _fit(self):
        width = WIDTH - 54
        want = self.column.heightForWidth(width) if self.column.hasHeightForWidth() else self.column.sizeHint().height()
        height = min(want + 100, screen_room(self.parentWidget()))
        self.scroll.setMinimumHeight(min(120, max(40, want)))
        self.resize(WIDTH, height)

    def _pick(self, value):
        self.value = value
        for card in self.cards:
            card.ticked = {key for key, *_ in card.ticks if self.boxes[key].isChecked()}
        self.accept()


def ask_buttons(parent, title: str, text: str, buttons: Sequence[Tuple[str, object]], default: int = 0,
                cards: Optional[Sequence[Card]] = None):
    """The value of the button pressed; None when the dialog is closed. Each card's `ticked` holds its answer."""
    # over the window that is open now, and modal before it is shown: it opened under the Remote window, which kept
    # every click (Olares, 2026-12-26)
    dialog = LongQuestion(QApplication.activeModalWidget() or parent, title, text, buttons, default, cards)
    dialog.setModal(True)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()          # in front even when another program had the front (LibreHardwareMonitor)
    dialog.exec()
    return dialog.value


def ask_yes_no(parent, title: str, text: str) -> bool:
    """Yes / No; No is the default, as QMessageBox.question(..., QMessageBox.No) was."""
    return ask_buttons(parent, title, text, [("Yes", True), ("No", False)], default=1) is True
