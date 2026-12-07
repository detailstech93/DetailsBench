"""About: the channel behind the app and how the app keeps its results accurate (plan 4.3, owner 2026-12-08)."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from app import __version__
from app.update.updater import REPO

YOUTUBE = "https://www.youtube.com/@Detailstech93"
GITHUB = f"https://github.com/{REPO}"
CHANNEL = ("<b>An Arabic tech channel about what is new in technology and hardware.</b>",
           "News and analysis, reviews and hands-on tests.",
           "PCs and builds, graphics cards and processors, mini PCs and SBCs, phones, networks, home servers and AI.",
           "Clear, practical tech: to understand it, then choose and try the right product, without the complexity.",
           "DetailsBench is the app we test with. It is free and open source.")
HOW_WE_TEST = (
    ("The PC is checked first.", "Other programs, start temperature, power plan. A busy PC is told, not hidden."),
    ("A warm-up run, not counted.", "Then 3 runs; the result is their average."),
    ("Every result gets a trust word.", "Trusted: runs within a few %, nothing else busy. Use with care: something "
                                        "to know. Run again: something got in the way."),
    ("Compared only like with like.", "Same test version, same system; a different one is said, not mixed."),
    ("Stress tests are judged by their work.", "Stable: every 30 seconds at 97 % or more of the best, "
                                               "no wrong answer."),
    ("What is measured is shown.", "Power, heat, clocks over time; the whole PC from a smart plug when there is one."),
    ("Nothing leaves this PC", "unless you send it to your own library."),
)


def _card(title: str) -> tuple:
    card = QFrame()
    card.setFrameShape(QFrame.StyledPanel)
    box = QVBoxLayout(card)
    head = QLabel(title.upper())
    head.setStyleSheet("color: palette(placeholder-text); font-weight: bold; letter-spacing: 1px;")
    box.addWidget(head)
    return card, box


def _text(html: str) -> QLabel:
    label = QLabel(html)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextSelectableByMouse)
    return label


class AboutPage(QWidget):
    problem_requested = Signal()

    def __init__(self, open_link=None, parent=None):
        super().__init__(parent)
        if open_link is None:
            from app.ui.links import open_link
        self.open_link = open_link
        layout = QVBoxLayout(self)
        head = QLabel("About")
        font = QFont()
        font.setPointSize(16)
        font.setBold(True)
        head.setFont(font)
        layout.addWidget(head)
        row = QHBoxLayout()
        channel, box = _card("Details Tech")
        for line in CHANNEL:
            box.addWidget(_text(line))
        links = QHBoxLayout()
        self.youtube_btn = QPushButton("YouTube: @Detailstech93")
        self.youtube_btn.clicked.connect(self.open_youtube)
        self.github_btn = QPushButton("GitHub")
        self.github_btn.clicked.connect(self.open_github)
        self.problem_btn = QPushButton("Report a problem")
        self.problem_btn.clicked.connect(self.ask_problem)
        for b in (self.youtube_btn, self.github_btn, self.problem_btn):
            links.addWidget(b)
        links.addStretch(1)
        box.addLayout(links)
        version = QLabel(f"Version {__version__}-beta")
        version.setStyleSheet("color: palette(placeholder-text);")
        box.addWidget(version)
        box.addStretch(1)
        how, hbox = _card("How we test")
        for n, (bold, rest) in enumerate(HOW_WE_TEST, 1):
            hbox.addWidget(_text(f"{n}. <b>{bold}</b> {rest}"))
        hbox.addStretch(1)
        row.addWidget(channel, 1)
        row.addWidget(how, 1)
        layout.addLayout(row)
        layout.addStretch(1)

    def ask_problem(self):
        self.problem_requested.emit()

    def open_youtube(self):
        self.open_link(YOUTUBE)

    def open_github(self):
        self.open_link(GITHUB)
