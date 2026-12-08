"""The battery test window (plan 3.3): pick quick or full, see what is not ready, start, watch, the past results."""

import threading
from typing import Optional

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QHBoxLayout, QLabel, QListWidget, QMessageBox, QPushButton, QRadioButton, QVBoxLayout,
)

from app import battery_test as bt


def result_line(r: dict) -> str:
    when = (r.get("started") or "").replace("T", " ")[:16]
    if not r["done"]:
        return f"{when} · {r['mode']} · not finished: {r['why']}"
    life = ("about " if r["mode"] == bt.QUICK else "") + bt.hours_text(r["hours"])
    parts = [when, r["mode"], life]
    if r.get("watts"):
        parts.append(f"{r['watts']:.1f} W average")
    parts.append(f"{r['drain_per_hour']:.1f} % an hour")
    if r.get("brightness") is not None:
        parts.append(f"brightness {r['brightness']} %")
    return " · ".join(parts)


class BatteryDialog(QDialog):
    def __init__(self, parent=None, data_dir=None, make=bt.BatteryTest):
        super().__init__(parent)
        self.setWindowTitle("Battery test")
        self.data_dir, self.make = data_dir, make
        self.test: Optional[bt.BatteryTest] = None
        self.thread: Optional[threading.Thread] = None
        self.resize(700, 560)
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        head = QLabel("Battery test")
        head.setStyleSheet("font-weight: bold; font-size: 16px;")
        layout.addWidget(head)
        intro = QLabel(f"How long this laptop lasts on its battery: a fixed round of work every "
                       f"{bt.ROUND_SECONDS // 60} minutes, idle in between; the battery is read every "
                       f"{bt.SAMPLE_SECONDS} s.")
        intro.setWordWrap(True)
        intro.setProperty("look", "sub")
        layout.addWidget(intro)
        self.quick = QRadioButton("Quick: from 95 % down to 75 %")
        self.full = QRadioButton("Full: until the laptop shuts down")
        self.quick.setChecked(True)
        group = QButtonGroup(self)
        for i, (button, note) in enumerate((
                (self.quick, "Unplug at 100 % if you like: the count starts at 95 %. The full time is worked "
                             "out from the energy used (Microsoft's way). Run it 3 times for a trusted result."),
                (self.full, "One run. Every reading is saved at once: after the restart the result is here."))):
            group.addButton(button)
            layout.addWidget(button)
            line = QLabel(note)
            line.setWordWrap(True)
            line.setProperty("look", "sub")
            line.setContentsMargins(24, 0, 0, 0)
            layout.addWidget(line)
        before = QLabel("Before you start: set the screen brightness you test at, turn off adaptive brightness "
                        "and battery saver, close other programs, keep Wi-Fi on. The app keeps the screen on.")
        before.setWordWrap(True)
        before.setProperty("look", "sub")
        layout.addWidget(before)
        self.state = QLabel("")
        self.state.setWordWrap(True)
        layout.addWidget(self.state)
        row = QHBoxLayout()
        row.addStretch(1)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.setProperty("look", "outline")
        self.stop_btn.clicked.connect(self.stop)
        self.stop_btn.setVisible(False)
        row.addWidget(self.stop_btn)
        self.start_btn = QPushButton("Start")
        self.start_btn.setProperty("look", "amber")
        self.start_btn.clicked.connect(self.start)
        row.addWidget(self.start_btn)
        layout.addLayout(row)
        results_head = QLabel("Results on this PC")
        results_head.setStyleSheet("font-weight: bold;")
        layout.addWidget(results_head)
        self.trust = QLabel("")
        self.trust.setWordWrap(True)
        layout.addWidget(self.trust)
        self.list = QListWidget()
        layout.addWidget(self.list, 1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.show_results()
        self.show_ready()

    def mode(self) -> str:
        return bt.QUICK if self.quick.isChecked() else bt.FULL

    def show_ready(self):
        problems = self.make(self.data_dir, self.mode()).problems()
        self.state.setText("Ready." if not problems else "\n".join(problems))
        self.start_btn.setEnabled(not problems)

    def show_results(self):
        found = bt.results(self.data_dir, skip=self.test.path if self.running() else None)
        self.list.clear()
        for r in found:
            self.list.addItem(result_line(r))
        self.trust.setText(bt.trust(found) or "No quick run yet.")

    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def start(self):
        self.test = self.make(self.data_dir, self.mode())
        problems = self.test.problems()
        if problems:
            self.state.setText("\n".join(problems))
            return
        self.thread = threading.Thread(target=self.test.run, name="battery-test", daemon=True)
        self.thread.start()
        for w in (self.start_btn, self.quick, self.full):
            w.setEnabled(False)
        self.stop_btn.setVisible(True)
        self.timer.start(2000)
        self.tick()

    def tick(self):
        s = self.test.status
        if s.get("ended") is not None or (self.thread is not None and not self.thread.is_alive()):
            self.timer.stop()
            self.stop_btn.setVisible(False)
            for w in (self.start_btn, self.quick, self.full):
                w.setEnabled(True)
            self.state.setText(f"Ended: {s.get('ended') or 'stopped'}.")
            self.show_results()
            return
        parts = [f"Battery {s['percent']:.0f} %" if s.get("percent") is not None else "Battery ?",
                 bt.hours_text(s["seconds"] / 3600.0), f"{s['rounds']} rounds"]
        if s.get("watts"):
            parts.append(f"{s['watts']:.1f} W now")
        if self.test.mode == bt.QUICK and s.get("percent") is not None and s["percent"] > bt.START_AT:
            parts.append(f"waiting for {bt.START_AT:.0f} %: the count starts there")
        self.state.setText(" · ".join(parts))

    def stop(self):
        if self.test is not None:
            self.test.stop()

    def reject(self):
        if self.running():
            if QMessageBox.question(self, "Battery test", "Stop the battery test?") != QMessageBox.Yes:
                return
            self.test.stop()
            self.thread.join(10)
        super().reject()
