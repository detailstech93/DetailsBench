"""Advanced, Sessions: which of this PC's sessions that are not in the library go there (owner 2027-01-01: the page said
"Nothing waiting" while a session was missing, and its button added every session at once)."""

from typing import Callable, List, Mapping

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout

from app.ui import look
from app.ui.new_pcs import days


class AddSessions(QDialog):
    def __init__(self, parent, sessions: List[Mapping], add: Callable):
        """sessions: as app/library/sync.missing gives them; add(ids) gets the ticked ones."""
        super().__init__(parent)
        self.add = add
        self.setWindowTitle("Add sessions to the library")
        self.setFixedWidth(720)
        n = len(sessions)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 20, 22, 18)
        box.setSpacing(14)
        box.addWidget(look.mark(QLabel("Add sessions to the library"), "big"))
        box.addWidget(look.mark(QLabel(f"{n} {'session is' if n == 1 else 'sessions are'} not in the library. Tick "
                                       "the ones to add."), "sub"))
        t = look.tokens()
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QTreeWidget.NoSelection)
        self.tree.setHeaderLabels(["Session", "Date", "Not in the library"])
        self.tree.setStyleSheet(f"QTreeView::indicator {{ width: 14px; height: 14px; border: 1.5px solid {t['m']}; "
                                "border-radius: 4px; background: transparent; }"
                                f"QTreeView::indicator:checked {{ background: {t['a']}; border-color: {t['a']}; }}")
        self.rows = []
        for s in sessions:
            when = str(s["created_at"])
            tests = ", ".join(s["tests"])
            item = QTreeWidgetItem([f"#{s['id']}", f"{days(when, when)} {when[11:16]}", tests])
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            item.setToolTip(2, "\n".join(s["tests"]))
            item.setCheckState(0, Qt.Unchecked)
            self.tree.addTopLevelItem(item)
            self.rows.append((s["id"], item))
        self.tree.setColumnWidth(0, 90)
        self.tree.setColumnWidth(1, 150)
        self.tree.setFixedHeight(40 + 31 * min(max(n, 2), 12))
        box.addWidget(self.tree)
        buttons = QHBoxLayout()
        self.all = QPushButton("Tick all")
        self.all.clicked.connect(self.tick_all)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.reject)
        self.go = look.mark(QPushButton(), "amber")
        self.go.clicked.connect(self.accept_ticked)
        for b in (self.all, self.cancel, self.go):
            b.setAutoDefault(False)
        buttons.addWidget(self.all)
        buttons.addStretch(1)
        buttons.addWidget(self.cancel)
        buttons.addWidget(self.go)
        box.addLayout(buttons)
        self.tree.itemChanged.connect(lambda *_: self.count())
        self.count()

    def ticked(self) -> list:
        return [sid for sid, item in self.rows if item.checkState(0) == Qt.Checked]

    def tick_all(self):
        for _, item in self.rows:
            item.setCheckState(0, Qt.Checked)

    def count(self):
        n = len(self.ticked())
        self.go.setText(f"Add selected ({n})")
        self.go.setEnabled(n > 0)

    def accept_ticked(self):
        ids = self.ticked()
        self.accept()
        self.add(ids)
