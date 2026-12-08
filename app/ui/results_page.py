"""Results (owner, plan 4.3): My runs (this PC's runs, newest first, each with its trust words and its report) and
the results library (devices, compare, rank: app/ui/library_tab.py). Under them one bar with the reports folder."""

import logging
from datetime import datetime
from typing import Callable, List, Optional, Tuple

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTabWidget, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

logger = logging.getLogger(__name__)

LEVEL = {"trusted": "Trusted", "care": "Use with care", "again": "Run again", "none": "No result"}
RUNS_SHOWN = 50


def _when(created: str) -> str:
    try:
        return datetime.fromisoformat(str(created)).strftime("%Y-%m-%d %H:%M")
    except ValueError:
        return str(created)[:16].replace("T", " ")


def _value(mean, unit: str) -> str:
    if mean is None:
        return "-"
    text = f"{mean:,.0f}" if abs(mean) >= 100 else f"{mean:,.2f}".rstrip("0").rstrip(".")
    return f"{text} {unit}".strip()


def my_runs(db, limit: int = RUNS_SHOWN) -> List[dict]:
    """This PC's runs that have results, newest first: {id, when, tests: [(title, value, level)]}."""
    from app.export import build_session_export
    from app.report_set import one_test, tested_names
    from app.test_report import _Test
    try:
        cur = db._get_connection().cursor()
        cur.execute("SELECT s.id FROM sessions s JOIN results r ON r.session_id = s.id "
                    "WHERE COALESCE(s.is_test, 0) = 0 GROUP BY s.id ORDER BY s.id DESC LIMIT ?", (limit,))
        ids = [row[0] for row in cur.fetchall()]
    except Exception:                               # no database (or not one of ours): no runs shown
        return []
    out = []
    for sid in ids:
        try:
            export = build_session_export(db, sid)
            tests = []
            for name in tested_names(export):
                t = _Test(one_test(export, name))
                title = t.title + (f" {t.detail}" if getattr(t, "detail", "") else "")
                tests.append((title, _value(t.mean, t.unit), t.verdict["level"]))
            out.append({"id": sid, "when": _when(export["session"].get("created_at")), "tests": tests})
        except Exception:
            logger.exception("Could not read run %s", sid)
    return out


def counts_text(tests: List[Tuple[str, str, str]]) -> str:
    levels = [level for _, _, level in tests]
    return " · ".join(f"{levels.count(k)} {word}" for k, word in LEVEL.items() if levels.count(k))


class ResultsPage(QWidget):
    report_requested = Signal(int)          # a run's session id: write its report again and open it
    folder_requested = Signal()             # Open reports: the folder itself

    def __init__(self, library: QWidget, db_fn: Callable[[], object], parent=None):
        super().__init__(parent)
        self.db_fn = db_fn
        layout = QVBoxLayout(self)
        head = QLabel("Results")
        font = QFont()
        font.setPointSize(16)
        font.setBold(True)
        head.setFont(font)
        layout.addWidget(head)
        self.tabs = QTabWidget()
        runs = QWidget()
        rl = QVBoxLayout(runs)
        self.runs_note = QLabel("")
        self.runs_note.setStyleSheet("color: palette(placeholder-text);")
        rl.addWidget(self.runs_note)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Run", "When", "Trust", ""])
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.Stretch)
        for col in (1, 2, 3):
            header.setSectionResizeMode(col, QHeaderView.ResizeToContents)
        rl.addWidget(self.tree, 1)
        self.tabs.addTab(runs, "My runs")
        self.tabs.addTab(library, "Devices, compare and rank")
        layout.addWidget(self.tabs, 1)

        bar = QFrame()                      # one bar across the screen, as on This PC (owner, plan 4.3)
        bar.setFrameShape(QFrame.StyledPanel)
        row = QHBoxLayout(bar)
        hint = QLabel("Every report is saved in your reports folder (change it under Advanced).")
        hint.setStyleSheet("color: palette(placeholder-text);")
        row.addWidget(hint, 1)
        self.folder_btn = QPushButton("Open reports folder")
        self.folder_btn.setMinimumHeight(40)
        self.folder_btn.clicked.connect(self.ask_folder)
        row.addWidget(self.folder_btn)
        layout.addWidget(bar)

    # buttons call methods, never a signal's emit directly (that crashed Python on exit, see about_page.py)
    def ask_folder(self):
        self.folder_requested.emit()

    def ask_report(self, session_id: int):
        self.report_requested.emit(session_id)

    def refresh(self):
        db = self.db_fn()
        runs = my_runs(db) if db is not None else []
        self.tree.clear()
        self.runs_note.setText(f"This PC's last {len(runs)} runs, newest first. Open a run for its tests."
                               if runs else "No run on this PC yet.")
        for run in runs:
            tests = run["tests"]
            title = tests[0][0] if len(tests) == 1 else f"{len(tests)} tests"
            top = QTreeWidgetItem([title, run["when"], counts_text(tests), ""])
            f = top.font(0)
            f.setBold(True)
            top.setFont(0, f)
            self.tree.addTopLevelItem(top)
            for name, value, level in tests:
                top.addChild(QTreeWidgetItem([name, value, LEVEL.get(level, level), ""]))
            button = QPushButton("Open report")
            button.clicked.connect(lambda checked=False, sid=run["id"]: self.ask_report(sid))
            self.tree.setItemWidget(top, 3, button)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
