"""The battery test window (plan 3.3): pick quick or full, see what is not ready, start, watch, the past results."""

import threading
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QTreeWidget, QTreeWidgetItem,
    QButtonGroup, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton, QRadioButton,
    QVBoxLayout,
)

from app import battery_test as bt


THREE = "three"                         # the item data of the 3 runs' row


def three_line(runs: list, trust_text: str) -> str:
    """Owner 2026-12-12: the 3 runs in one row, their average; it opens to show the three."""
    import statistics
    hours = statistics.mean(r["hours"] for r in runs)
    watts = [r["watts"] for r in runs if r.get("watts")]
    parts = [f"Average of {len(runs)} quick runs", "about " + bt.hours_text(hours)]
    if watts:
        parts.append(f"{statistics.mean(watts):.1f} W average")
    parts.append("trusted" if trust_text.startswith("Trusted") else "not trusted")
    return " · ".join(parts)


def result_line(r: dict) -> str:
    when = (r.get("started") or "").replace("T", " ")[:16]
    if not r["done"]:
        return f"{when} · {r['mode']} · not finished: {r['why']}"
    life = ("about " if r["mode"] == bt.QUICK else "") + bt.hours_text(r["hours"])
    parts = [when, r["mode"] if r.get("work") == bt.EVERYDAY else f"{r['mode']} (idle, old)", life]
    if r.get("watts"):
        parts.append(f"{r['watts']:.1f} W average")
    parts.append(f"{r['drain_per_hour']:.1f} % an hour")
    if r.get("brightness") is not None:
        parts.append(f"brightness {r['brightness']} %")
    if r.get("power_mode"):
        parts.append(r["power_mode"])
    return " · ".join(parts)


class BatteryDialog(QDialog):
    on_screen = Signal(object)          # the round's steps, run on the screen's thread from the test's thread

    def __init__(self, parent=None, data_dir=None, make=bt.BatteryTest, save_as=None, opener=None):
        super().__init__(parent)
        self.setWindowTitle("Battery test")
        self.data_dir, self.make = data_dir, make
        self.test: Optional[bt.BatteryTest] = None
        self.thread: Optional[threading.Thread] = None
        self.round_window = None
        self.on_screen.connect(lambda fn: fn())
        self.resize(700, 560)
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        head = QLabel("Battery test")
        head.setStyleSheet("font-weight: bold; font-size: 16px;")
        layout.addWidget(head)
        intro = QLabel(f"How long this laptop lasts in everyday use: every {bt.ROUND_SECONDS // 60} minutes the "
                       "same round of work in the app's own window (typing a document, reading web pages, a 1080p "
                       "video, compressing files, all offline), then idle until the next round. A faster laptop "
                       f"finishes its round sooner. The battery is read every {bt.SAMPLE_SECONDS} s.")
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
        # owner 2026-12-12: something that shows it is running: the bar to the run's end and a clock every second
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setVisible(False)
        layout.addWidget(self.bar)
        self.clock = time.monotonic
        self.t0 = None
        self.first = None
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
        self.list = QTreeWidget()
        self.list.setHeaderHidden(True)
        self.list.setRootIsDecorated(True)
        self.list.itemDoubleClicked.connect(lambda item, *_: item.data(0, Qt.UserRole) != THREE and self.open_report())
        layout.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        # owner 2026-12-12: one run's report only when asked; the 3 runs' report is saved by itself
        self.save_as = save_as or (lambda start: QFileDialog.getSaveFileName(
            self, "Save the battery report", start, "HTML report (*.html)")[0])
        self.opener = opener
        self.report_btn = QPushButton("Save report...")
        self.report_btn.setProperty("look", "outline")
        self.report_btn.clicked.connect(self.open_report)
        row.addWidget(self.report_btn)
        self.library_btn = QPushButton("Add to library...")
        self.library_btn.setProperty("look", "outline")
        self.library_btn.setToolTip("The trusted quick result (3 runs within 5 %) or the newest full run, as a "
                                    "result of this laptop in the results library. Asks first.")
        self.library_btn.clicked.connect(self.add_to_library)
        row.addWidget(self.library_btn)
        layout.addLayout(row)
        self.found = []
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
        self.found = found
        self.list.clear()
        three = bt.trusted_runs(found)
        three = three if len(three) == bt.TRUSTED_RUNS else []
        group = None
        for n, r in enumerate(found):
            item = QTreeWidgetItem([result_line(r)])
            item.setData(0, Qt.UserRole, n)
            if any(r is t for t in three):
                if group is None:           # the 3 runs' row stands where the newest of them was
                    group = QTreeWidgetItem([three_line(three, bt.trust(found) or "")])
                    group.setData(0, Qt.UserRole, THREE)
                    self.list.addTopLevelItem(group)
                group.addChild(item)
            else:
                self.list.addTopLevelItem(item)
        self.trust.setText(bt.trust(found) or "No quick run yet.")
        if found:
            self.list.setCurrentItem(self.list.topLevelItem(0))
        self.report_btn.setEnabled(bool(found))
        self.library_btn.setEnabled(bool(found))

    def _reports(self) -> Path:
        try:
            from app.ui import reports_folder
            out = reports_folder.folder(self.parent()) if self.parent() is not None else None
        except Exception:
            out = None
        here = bt.folder(self.data_dir)
        out = Path(out) if out else here
        try:
            out.mkdir(parents=True, exist_ok=True)
        except OSError:                 # owner 2026-12-12: the reports folder on a NAS share that was not mounted
            out = here
            out.mkdir(parents=True, exist_ok=True)
        return out

    def _file(self, stem: str) -> str:
        from app import device_name
        name = device_name.for_files({"manifest": {"environment": self._environment()}})
        return f"{name} - {stem}.html" if name else f"{stem}.html"

    def _environment(self) -> dict:
        profile = getattr(self.parent(), "environment_profile", None)
        return profile.to_dict() if profile is not None else {}

    def save_three(self) -> Optional[Path]:
        """After a quick run ends: with 3 finished at one brightness, their one report, trusted or not."""
        runs = bt.trusted_runs(self.found)
        if len(runs) < bt.TRUSTED_RUNS:
            return None
        from app import battery_report
        name = self._file("battery_3runs_" + Path(runs[0]["file"]).stem.replace("battery_", ""))
        page = battery_report.render_three(runs, bt.trust(self.found), environment=self._environment())
        path = self._reports() / name
        try:
            path.write_text(page, encoding="utf-8")
        except OSError:                 # the chosen folder went away while writing: keep it with the app's data
            path = bt.folder(self.data_dir) / name
            path.write_text(page, encoding="utf-8")
        self._open(path)                # owner 2026-12-12: it is saved and opened, not only saved
        return path

    def report_path(self, path: Optional[Path] = None) -> Optional[Path]:
        """Write the chosen run's report (plan 3.4); its path (asked where when not given)."""
        item = self.list.currentItem()
        if item is None:
            return None
        from app import battery_report
        row = item.data(0, Qt.UserRole)
        if row == THREE:                    # the average's own report, saved where the owner says
            runs = bt.trusted_runs(self.found)
            if path is None:
                name = self._file("battery_3runs_" + Path(runs[0]["file"]).stem.replace("battery_", ""))
                chosen = self.save_as(str(self._reports() / name))
                if not chosen:
                    return None
                path = Path(chosen)
            path.write_text(battery_report.render_three(runs, bt.trust(self.found), environment=self._environment()),
                            encoding="utf-8")
            return path
        if not isinstance(row, int) or not 0 <= row < len(self.found):
            return None
        r = self.found[row]
        if path is None:
            chosen = self.save_as(str(self._reports() / self._file(Path(r["file"]).stem)))
            if not chosen:
                return None
            path = Path(chosen)
        path.write_text(battery_report.render(r, bt.read_log(bt.folder(self.data_dir) / r["file"]),
                                              bt.trust(self.found), others=self.found), encoding="utf-8")
        return path

    def _about(self) -> dict:
        """The PC and its conditions for the report (plan 3.4); the charger check is left out: on battery is the test."""
        from app.environment import conditions
        return {"environment": self._environment(),
                "items": conditions.check(battery=lambda: None, kde=lambda: None)}

    def add_to_library(self, ask=None, capture=None, in_background=None) -> str:
        """Plan 3.4: asks every time (owner 2026-11-17: never write to the library without a yes)."""
        from app import device_name
        from app.library import package as pk, store, sync
        from app.paths import load_settings
        ask = ask or (lambda text: QMessageBox.question(self, "Battery test", text) == QMessageBox.Yes)
        if sync.folder_setting(self.data_dir) is None:
            return self._say("No results library folder is chosen (Advanced, Library folder).")
        if capture is None:
            from app.environment.hardware import capture
        item = self.list.currentItem()
        row = item.data(0, Qt.UserRole) if item is not None else None
        pick = self.found[row]["mode"] if isinstance(row, int) and 0 <= row < len(self.found) else None
        hw = dict(capture())
        hw[device_name.KEY] = device_name.resolve(hw, load_settings(self.data_dir)[0].get(device_name.SETTING) or "",
                                                  self.data_dir / sync.INDEX)      # the name on its reports
        pkg, why = pk.battery_package(self.found, hw, {"name": "DetailsBench"}, pick=pick)
        if pkg is None:
            return self._say(f"Nothing to add: {why}.")
        text = (f"Add {pkg['test']['name']}: {bt.hours_text(pkg['result']['mean'])} "
                f"({pkg['result']['runs']} run{'s' if pkg['result']['runs'] > 1 else ''}) to the results library, "
                f"as a result of {pkg['attribution'].get('part_name') or 'this laptop'}?")
        if not ask(text):
            return ""
        store.to_outbox(Path(self.data_dir) / sync.OUTBOX, [pkg])
        data = Path(self.data_dir)
        self._say("Adding to the results library...")

        def work():                     # owner 2026-12-12: a NAS share can be slow: never on the window's thread
            try:
                text = sync.send_waiting(data)
            except Exception as e:
                text = f"Not sent: {e}"
            self.on_screen.emit(lambda: self._say(text))
        (in_background or (lambda fn: threading.Thread(target=fn, name="battery-library", daemon=True).start()))(work)
        return self.state.text()

    def _say(self, text: str) -> str:
        self.state.setText(text)
        return text

    def _open(self, path: Path):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        (self.opener or (lambda p: QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))))(path)

    def open_report(self):
        path = self.report_path()
        if path is not None:
            self._open(path)

    def running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def _everyday(self):
        """The round's window and its work for the test's thread (the real test only; tests give their own work)."""
        from app import battery_everyday as ed
        if not ed.CLIP.is_file():
            raise RuntimeError("the round's video clip is missing (app/assets/everyday/clip.mp4)")
        if self.round_window is None:
            self.round_window = ed.make_window(self)
            self.round_window.stop_wanted.connect(self._stop_from_round)
        self.round_window.showMaximized()
        return ed.GuiRound(self.round_window, self.on_screen.emit)

    def _round_ended(self):
        if self.round_window is not None:
            self.round_window.halt()
            self.round_window.hide()

    def _stop_from_round(self):
        """The round window's Stop button, Ctrl+Shift+X or closing it: the test stops and this window comes back."""
        if self.running():
            self.stop()
        self._round_ended()
        self.raise_()
        self.activateWindow()

    def start(self):
        self.test = self.make(self.data_dir, self.mode())
        self.test.about = self._about
        problems = self.test.problems()
        if problems:
            self.state.setText("\n".join(problems))
            return
        if self.make is bt.BatteryTest:
            try:
                self.test.work = self._everyday()
            except Exception as e:          # no web engine or video on this system: say so, never a half test
                self.state.setText(f"The everyday round cannot run here: {e}")
                return
        self.thread = threading.Thread(target=self.test.run, name="battery-test", daemon=True)
        self.thread.start()
        for w in (self.start_btn, self.quick, self.full):
            w.setEnabled(False)
        self.stop_btn.setVisible(True)
        self.t0, self.first = self.clock(), None
        self.bar.setValue(0)
        self.bar.setVisible(True)
        self.timer.start(1000)
        self.tick()

    def tick(self):
        s = self.test.status
        if s.get("ended") is not None or (self.thread is not None and not self.thread.is_alive()):
            self.timer.stop()
            self.stop_btn.setVisible(False)
            for w in (self.start_btn, self.quick, self.full):
                w.setEnabled(True)
            self.state.setText(f"Ended: {s.get('ended') or 'stopped'}.")
            self.bar.setVisible(False)
            self._round_ended()
            self.show_results()
            if s.get("ended") == bt.REACHED and self.test.mode == bt.QUICK:
                saved = self.save_three()
                if saved is not None:
                    self.state.setText(f"Ended: {s['ended']}. The 3 runs' report is saved: {saved}")
            return
        seconds = int(self.clock() - self.t0) if self.t0 is not None else int(s["seconds"])
        running = f"Running {seconds // 3600}:{seconds // 60 % 60:02d}:{seconds % 60:02d}"
        parts = [running, f"Battery {s['percent']:.0f} %" if s.get("percent") is not None else "Battery ?",
                 f"{s['rounds']} rounds"]
        self._progress(s.get("percent"), seconds, parts)
        if s.get("watts"):
            parts.append(f"{s['watts']:.1f} W now")
        if self.test.mode == bt.QUICK and s.get("percent") is not None and s["percent"] > bt.START_AT:
            parts.append(f"waiting for {bt.START_AT:.0f} %: the count starts there")
        self.state.setText(" · ".join(parts))

    def _progress(self, percent, seconds: int, parts: list) -> None:
        """The bar: quick 95 -> 75 %; full from the first reading down to 0 %. The time left once 5 % of it is done."""
        if percent is None:
            return
        if self.test.mode == bt.QUICK:
            top, bottom = bt.START_AT, bt.QUICK_END
        else:
            self.first = self.first if self.first is not None else percent
            top, bottom = self.first, 0.0
        done = max(0.0, min(1.0, (top - percent) / (top - bottom))) if top > bottom else 0.0
        if self.test.mode == bt.QUICK and percent > bt.START_AT:
            done = 0.0
        self.bar.setValue(int(done * 1000))
        self.bar.setFormat(f"{done * 100:.0f} % of the run ({top:.0f} -> {bottom:.0f} %)")
        if 0.05 <= done < 1.0:
            left = seconds * (1 - done) / done
            parts.append(f"about {bt.hours_text(left / 3600.0)} left")

    def stop(self):
        if self.test is not None:
            self.test.stop()

    def reject(self):
        if self.running():
            if QMessageBox.question(self, "Battery test", "Stop the battery test?") != QMessageBox.Yes:
                return
            self.test.stop()
            self.thread.join(10)
            self._round_ended()
        super().reject()
