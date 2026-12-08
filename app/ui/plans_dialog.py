""""Run a saved plan...": the recent plans by name (owner 2026-12-08: a file picker of plan_<date>.json files said
nothing), one click to run one again; an older or copied plan file still opens from "Open a file..."."""

from pathlib import Path
from typing import List, Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout,
)

from app import experiment


class PlansDialog(QDialog):
    def __init__(self, parent=None, data_dir=None, names: Optional[dict] = None,
                 plans: Optional[List[Tuple[Path, dict]]] = None):
        super().__init__(parent)
        self.setWindowTitle("Run a saved plan")
        self.data_dir = data_dir
        self.path: Optional[Path] = None
        self.resize(640, 420)
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        head = QLabel("Run a saved plan")
        head.setStyleSheet("font-weight: bold; font-size: 16px;")
        layout.addWidget(head)
        intro = QLabel("Every run from the Tests screen is saved here. Pick one to run the same tests with the "
                       "same numbers; you still check them before it starts.")
        intro.setWordWrap(True)
        intro.setProperty("look", "sub")
        layout.addWidget(intro)
        self.list = QListWidget()
        for path, plan in (plans if plans is not None else experiment.recent(data_dir)):
            item = QListWidgetItem(experiment.describe(plan, names))
            item.setData(Qt.UserRole, str(path))
            item.setToolTip("\n".join((names or {}).get(t, t) for t in plan["tests"]))
            self.list.addItem(item)
        self.list.itemDoubleClicked.connect(lambda *_: self.run())
        self.list.currentItemChanged.connect(lambda *_: self.run_btn.setEnabled(self.list.currentItem() is not None))
        layout.addWidget(self.list, 1)
        if not self.list.count():
            empty = QLabel("No saved plans yet: run tests once from the Tests screen.")
            empty.setProperty("look", "sub")
            layout.addWidget(empty)
        row = QHBoxLayout()
        other = QPushButton("Open a file...")
        other.setProperty("look", "link")
        other.clicked.connect(self.open_file)
        row.addWidget(other)
        row.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.setProperty("look", "outline")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        self.run_btn = QPushButton("Run")
        self.run_btn.setProperty("look", "amber")
        self.run_btn.clicked.connect(self.run)
        row.addWidget(self.run_btn)
        layout.addLayout(row)
        if self.list.count():
            self.list.setCurrentRow(0)
        self.run_btn.setEnabled(self.list.count() > 0)

    def run(self):
        item = self.list.currentItem()
        if item is not None:
            self.path = Path(item.data(Qt.UserRole))
            self.accept()

    def open_file(self):
        start = experiment.folder(self.data_dir) if self.data_dir else Path.home()
        path, _ = QFileDialog.getOpenFileName(self, "Run a saved plan", str(start), "Plan files (*.json)")
        if path:
            self.path = Path(path)
            self.accept()
