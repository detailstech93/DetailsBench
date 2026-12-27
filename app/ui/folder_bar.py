"""The amber bar of the main window: a picked folder that is not connected is said as soon as the app opens and
leaves by itself once it is back (owner 2026-12-27; the window it replaces came after about 50 seconds, and most
starts were over by then). Nothing is lost meanwhile: results and reports wait on the PC."""

from typing import List, Tuple

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QApplication, QFrame, QHBoxLayout, QLabel, QPushButton

from app.ui import folder_check

BAR = ("QFrame#folderBar { background: #fef3c7; border: 1px solid #f59e0b; border-radius: 6px; } "
       "QFrame#folderBar QLabel { color: #78350f; font-weight: bold; }")


def text(found: List[Tuple[str, str]]) -> str:
    # a gvfs path has no spaces: without a place to break it the window could not be made narrower
    lines = [f"{name} folder not connected: " + folder.replace("/", "/\u200b").replace("\\", "\\\u200b")
             .replace(",", ",\u200b") for name, folder in found]
    return "\n".join(lines + ["New results stay on this PC. Turn on the NAS or connect its share (this leaves by "
                              "itself), or pick another folder in Advanced."])


class FolderBar(QFrame):
    looked = Signal()               # from the look's thread

    def __init__(self, window):
        super().__init__(window)
        self.window_ = window
        self.hidden_for = None      # what was missing when Hide was pressed: said again only when that changes
        self.setObjectName("folderBar")
        self.setStyleSheet(BAR)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 10, 6)
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.hide_btn = QPushButton("Hide")
        self.hide_btn.clicked.connect(self._hide)
        row.addWidget(self.label, 1)
        row.addWidget(self.hide_btn)
        self.looked.connect(self.refresh)
        self.timer = QTimer(self)               # only while a folder is missing: nothing extra on a PC at rest
        self.timer.timeout.connect(self._again)
        self.hide()

    def refresh(self):
        found = list(getattr(self.window_, "folders_missing", []))
        if found != self.hidden_for:
            self.hidden_for = None
        if found:
            self.label.setText(text(found))
            if not self.timer.isActive():
                self.timer.start(int(folder_check.AGAIN * 1000))
        else:
            self.timer.stop()
        self.setVisible(bool(found) and self.hidden_for is None)

    def _hide(self):
        self.hidden_for = list(getattr(self.window_, "folders_missing", []))
        self.hide()

    def _again(self):
        """Never during a run or while a window waits (the battery test runs in one)."""
        w = self.window_
        if not (w.tests_page.busy or w.automation_panel.is_running() or w.frame_panel.is_running()
                or QApplication.activeModalWidget()):
            folder_check.look(w, now=True)
