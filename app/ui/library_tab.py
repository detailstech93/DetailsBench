"""Results > Devices, compare and rank (its settings: Advanced > Library settings): where this PC's results go (this PC, a NAS share or a synced cloud folder), and the
library itself by part (phase 4): devices, processors, graphics cards, memory, storage; each part's results with
their driver, accuracy and the PC they ran on; delete with a reason and restore; a name for an unnamed device.
Phase 5: two or more parts side by side (Compare), saved as an HTML report; one part on Windows vs Linux or across
its drivers; every part ranked by one test; filters by OS and kind of device (owner, 2026-10-25)."""

import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QHeaderView,
                               QInputDialog,
                               QLabel, QPushButton, QSplitter, QTabWidget, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from app.library import compare, games, store, sync, view
from app.library.index import LibraryIndex
from app.stats import interval_text

logger = logging.getLogger(__name__)
COMPARE_HINT = ("Choose two or more parts on the left (Ctrl+click), then \"Compare selected parts\"; or one part, "
                "then \"Windows vs Linux\". Each part shows its result on the newest driver it was tested with; "
                "Windows is compared with Windows, Linux with Linux.")
KIND_LABELS = {"laptop": "Laptops", "desktop": "Desktops", "board": "Single-board computers", "mini pc": "Mini PCs",
               "": "Kind not recorded"}
RANK_COLUMNS = ("#", "Part", "Result", "Playable", "vs best", "Accuracy", "Driver / software", "Variant", "Tested on", "Date")
TROUBLE_LINES = 5         # files not as written, listed under the status; the rest is in the log
COLUMNS = ("Test", "Result", "Playable", "Accuracy", "Driver / software", "Variant", "Tested on", "Date", "Notes")


def _word(found: dict) -> str:
    """'Smooth', 'Not playable'... of a game's row or cell; '' for any other result."""
    return found["playable"][0] if found["playable"] else ""


def _ask_text(parent, title: str, label: str, text: str = "") -> Optional[str]:
    value, ok = QInputDialog.getText(parent, title, label, text=text)
    return value if ok else None


class LibraryTab(QWidget):
    sent = Signal(str)          # the library was read in the background: what happened
    counted = Signal(object)    # this PC's sessions that are not in the library (None: could not be told)
    found = Signal(object)      # the same, to pick from

    def __init__(self, data_dir: Callable[[], Path], pick=None, window=None, ask_text=None, save_as=None, opener=None,
                 in_background: Optional[Callable] = None):
        super().__init__()
        self.data_dir = data_dir
        # reading a library on the NAS is slow (Fedora over SMB, 1100 files: 30 s, owner 2026-12-12 "Not responding"):
        # it is read away from the window
        self.in_background = in_background or (lambda fn: threading.Thread(target=fn, name="results-library-read",
                                                                           daemon=True).start())
        self._reading = False
        self.sent.connect(self._sent)
        self.missing = None         # not counted yet
        self.counted.connect(self._counted)
        self.found.connect(self._pick_sessions)
        self.window = window
        self.pick = pick or (lambda start: QFileDialog.getExistingDirectory(self, "Results library folder", start))
        self.ask_text = ask_text or (lambda title, label, text="": _ask_text(self, title, label, text))
        self.save_as = save_as or (lambda start: QFileDialog.getSaveFileName(
            self, "Save the comparison", start, "HTML report (*.html)")[0])
        self.opener = opener
        self.show_dialog = lambda dialog: dialog.exec()
        self.compared = None
        self.report_path = None
        self.results = []
        self.all_results = []
        self.names = {}
        self._loaded = None             # the index as it was when its results were last read (LibraryIndex.stamp)
        self._fitted = False
        layout = QVBoxLayout(self)
        outer = layout
        # the library's settings in one block: the window shows it under Advanced (owner, plan 4.3)
        self.settings_box = QWidget()
        layout = QVBoxLayout(self.settings_box)
        layout.setContentsMargins(0, 0, 0, 0)
        intro = QLabel("Every PC you test can add its results to one results library: a folder on this PC, on the "
                       "NAS, or in a synced cloud folder (Google Drive, OneDrive). Each finished test is one small "
                       "file, written once. Results first wait on this PC, so nothing is lost when the folder is "
                       "offline. Game results are not added until the Games section is ready.")
        intro.setWordWrap(True)
        layout.addWidget(intro)
        self.folder_label = QLabel()
        self.folder_label.setWordWrap(True)
        layout.addWidget(self.folder_label)
        row = QHBoxLayout()
        self.choose = QPushButton("Choose folder...")
        self.choose.clicked.connect(self.choose_folder)
        self.send_now = QPushButton("Send waiting results now")
        self.send_now.clicked.connect(lambda: self.send())
        self.earlier = QPushButton("Add sessions...")
        self.earlier.setToolTip("This PC's sessions that are not in the library: pick the ones to add. Sessions from "
                                "before 0.1.3 kept only the names of its parts: their results say \"driver unknown\".")
        self.earlier.clicked.connect(self.add_earlier)
        self.reload = QPushButton("Refresh")
        self.reload.setToolTip("Reads the whole library again: what other PCs added, and whether each result is still "
                               "as it was written.")
        self.reload.clicked.connect(lambda: self.send(every=True))
        for b in (self.choose, self.send_now, self.earlier, self.reload):
            row.addWidget(b)
        row.addStretch()
        layout.addLayout(row)
        self.auto = QCheckBox("Add the results after each run")
        self.auto.toggled.connect(self._save_auto)
        layout.addWidget(self.auto)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        outer.addWidget(self.settings_box)
        layout = outer

        filters = QHBoxLayout()
        filters.addWidget(QLabel("Show:"))
        self.os_filter = QComboBox()
        for text, value in (("All systems", ""), ("Windows", "Windows"), ("Linux", "Linux")):
            self.os_filter.addItem(text, value)
        self.os_filter.currentIndexChanged.connect(lambda _: self.load())
        self.kind_filter = QComboBox()
        self.kind_filter.addItem("All devices", None)
        self.kind_filter.currentIndexChanged.connect(lambda _: self.load())
        self.rt_filter, self.up_filter = QComboBox(), QComboBox()       # games (owner, 2026-11-12)
        for box, choices in ((self.rt_filter, (("Games: any ray tracing", ""), ("Ray tracing on", "on"),
                                               ("Ray tracing off", "off"))),
                             (self.up_filter, (("Games: any upscaling", ""), ("Upscaler or frame gen on", "on"),
                                               ("Native (no upscaler, no frame gen)", "off")))):
            for text, value in choices:
                box.addItem(text, value)
            box.currentIndexChanged.connect(lambda _: self.load())
        for w in (self.os_filter, self.kind_filter, self.rt_filter, self.up_filter):
            filters.addWidget(w)
        filters.addStretch()
        layout.addLayout(filters)

        split = QSplitter(Qt.Horizontal)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Part", "Results"])
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(QHeaderView.Interactive)
        self.tree.setColumnWidth(0, 250)
        self.tree.setMinimumWidth(260)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)      # Ctrl+click: parts to compare
        self.tree.currentItemChanged.connect(lambda *_: self.show_part())
        self.tree.itemSelectionChanged.connect(self._buttons)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.tree)
        self.compare_btn = QPushButton("Compare selected parts")
        self.compare_btn.setToolTip("Choose two or more parts with Ctrl+click (two devices, two graphics cards...).")
        self.compare_btn.clicked.connect(self.compare)
        ll.addWidget(self.compare_btn)
        self.os_btn = QPushButton("Windows vs Linux")
        self.os_btn.setToolTip("The chosen part's (or device's) Windows results against its Linux ones.")
        self.os_btn.clicked.connect(self.compare_os)
        ll.addWidget(self.os_btn)
        self.drivers_btn = QPushButton("Across drivers")
        self.drivers_btn.setToolTip("The chosen part on each driver it was tested with, oldest first: a drop after "
                                    "an update shows as a minus.")
        self.drivers_btn.clicked.connect(self.compare_drivers)
        ll.addWidget(self.drivers_btn)
        split.addWidget(left)
        self.pages = QTabWidget()
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.part_title = QLabel("Choose a part on the left.")
        self.part_title.setWordWrap(True)
        self.part_title.setStyleSheet("font-weight: bold; font-size: 14px;")
        rl.addWidget(self.part_title)
        # owner, 2026-10-24: one line per test; a test run more than once opens to its results, newest first
        self.table = QTreeWidget()
        self.table.setColumnCount(len(COLUMNS))
        self.table.setHeaderLabels(COLUMNS)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.header().setSectionResizeMode(QHeaderView.Interactive)                # drag to resize
        self.table.header().setStretchLastSection(True)
        self.table.itemSelectionChanged.connect(self._buttons)
        rl.addWidget(self.table)
        bar = QHBoxLayout()
        self.name_btn = QPushButton("Name this device...")
        self.name_btn.clicked.connect(self.name_part)
        self.delete_btn = QPushButton("Delete result...")
        self.delete_btn.setToolTip("Hides the result from the library and its comparisons, with your reason (for "
                                   "a retest). Nothing is erased: it can be restored.")
        self.delete_btn.clicked.connect(self.delete)
        self.use_btn = QPushButton("Use to compare")
        self.use_btn.setToolTip("This PC had more than one setup for this test (RAM, graphics memory, driver...): "
                                "compare this result with other PCs instead of the one marked USED.")
        self.use_btn.clicked.connect(lambda: self._event("use", "chosen to compare with other PCs"))
        self.restore_btn = QPushButton("Restore")
        self.restore_btn.setToolTip("Tick \"Show deleted results\", then choose the grey result.")
        self.restore_btn.clicked.connect(self.restore)
        self.show_deleted = QCheckBox("Show deleted results")
        self.show_deleted.toggled.connect(lambda _: self.load())
        self.readings_btn = QPushButton("Readings chart...")
        self.readings_btn.setToolTip("The chosen result's readings over the test (temperature, power, clock, load) "
                                     "as a chart; pick the reading from a list.")
        self.readings_btn.clicked.connect(self.readings_chart)
        for w in (self.readings_btn, self.name_btn, self.delete_btn, self.use_btn, self.restore_btn, self.show_deleted):
            bar.addWidget(w)
        bar.addStretch()
        rl.addLayout(bar)
        self.pages.addTab(right, "Part results")
        self.pages.addTab(self._compare_page(), "Compare")
        split.addWidget(self.pages)
        split.setStretchFactor(1, 3)
        split.setSizes([340, 1000])
        layout.addWidget(split, 1)
        self._buttons()

    def _compare_page(self) -> QWidget:
        page = QWidget()
        cl = QVBoxLayout(page)
        cl.setContentsMargins(0, 0, 0, 0)
        rank = QHBoxLayout()
        rank.addWidget(QLabel("Rank every part by:"))
        self.rank_test = QComboBox()
        self.rank_test.setMinimumContentsLength(40)
        self.rank_test.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        rank.addWidget(self.rank_test, 1)
        self.rank_btn = QPushButton("Rank")
        self.rank_btn.clicked.connect(self.rank)
        rank.addWidget(self.rank_btn)
        cl.addLayout(rank)
        self.compare_title = QLabel(COMPARE_HINT)
        self.compare_title.setWordWrap(True)
        cl.addWidget(self.compare_title)
        self.compare_table = QTreeWidget()
        self.compare_table.setRootIsDecorated(False)
        self.compare_table.header().setSectionResizeMode(QHeaderView.Interactive)
        self.compare_table.header().setStretchLastSection(True)
        cl.addWidget(self.compare_table)
        cbar = QHBoxLayout()
        self.save_btn = QPushButton("Save HTML report...")
        self.save_btn.clicked.connect(self.save_report)
        self.open_btn = QPushButton("Open the report")
        self.open_btn.clicked.connect(self.open_report)
        self.clear_btn = QPushButton("Clear")
        self.clear_btn.setToolTip("Empties the comparison and unticks the parts chosen on the left.")
        self.clear_btn.clicked.connect(self.clear_compare)
        for b in (self.save_btn, self.open_btn, self.clear_btn):
            cbar.addWidget(b)
        cbar.addStretch()
        cl.addLayout(cbar)
        return page

    # ── settings and sending ──
    def showEvent(self, event):
        self.refresh()
        super().showEvent(event)

    def _data(self) -> Path:
        return Path(self.data_dir())

    def _index(self) -> LibraryIndex:
        return LibraryIndex(self._data() / sync.INDEX)

    def refresh(self, text: str = "") -> None:
        text = text or ("Reading the results library..." if self._reading else "")
        data = self._data()
        folder = sync.folder_setting(data)
        self.folder_label.setText(f"Library folder: {folder}" if folder else "Library folder: none chosen yet")
        for b in (self.earlier, self.reload):
            b.setEnabled(folder is not None)
        self.auto.blockSignals(True)
        self.auto.setChecked(sync.auto_setting(data))
        self.auto.blockSignals(False)
        waiting = len(store.waiting(data / sync.OUTBOX))
        try:
            when, trouble = self._index().info().get("refreshed_at"), self._index().trouble()
        except Exception:
            when, trouble = None, []
        line = f"Waiting on this PC: {waiting}." + (f" Library last read: {when.replace('T', ' ')}." if when else "")
        if trouble:
            line += (f"\nNot taken from the library ({len(trouble)}):\n" + "\n".join(trouble[:TROUBLE_LINES])
                     + (f"\nand {len(trouble) - TROUBLE_LINES} more, see the log" if len(trouble) > TROUBLE_LINES else ""))
        self.status.setText((text + "\n" if text else "") + line)
        if self._loaded is None or self._index().stamp() != self._loaded:
            self.load()     # only when it changed: each click in Advanced read the whole library (owner 2026-12-29)

    def _save_auto(self, on: bool) -> None:
        from app.paths import save_setting
        save_setting(self._data(), sync.AUTO_KEY, bool(on))

    def choose_folder(self) -> None:
        data = self._data()
        chosen = self.pick(str(sync.folder_setting(data) or Path.home()))
        if not chosen:
            return
        try:
            store.open_library(Path(chosen), create=True)
        except store.LibraryError as e:
            self.refresh(str(e))
            return
        from app.paths import save_setting
        save_setting(data, sync.FOLDER_KEY, str(Path(chosen)))
        logger.info("Results library folder: %s", chosen)
        self._new_folder = True
        self.refresh()                  # the new folder shows at once; the library itself is read in the background
        self.send()

    def send(self, every: bool = False) -> None:
        if self._reading:
            return
        self._reading = True
        for b in (self.choose, self.send_now, self.earlier, self.reload):
            b.setEnabled(False)
        self.status.setText("Reading the results library...")
        data = self._data()

        def work():
            try:
                text = sync.send_waiting(data, every=every)
            except Exception as e:
                logger.exception("Results library: send failed")
                text = f"Not sent: {e}"
            self.sent.emit(text)
        self.in_background(work)

    def _sent(self, text: str) -> None:
        self._reading = False
        for b in (self.choose, self.send_now):
            b.setEnabled(True)
        if getattr(self, "_new_folder", False):
            self._new_folder = False
            if self.window is not None:
                from app.ui import same_device_box
                same_device_box.check_later(self.window)
        self.refresh(text)              # also turns Refresh and Add sessions back on when a folder is chosen
        self.count_missing()

    def _sessions_of(self) -> tuple:
        """(database, data folder, run folders, this PC's parts)."""
        w = self.window
        return (w.db, self._data(), getattr(w.automation_panel, "output_root", None),
                getattr(getattr(w, "environment_profile", None), "hardware", None))

    def _counted(self, found: Optional[list]) -> None:
        self.missing = found

    def count_missing(self) -> None:
        """How many sessions are not in the library, in the background; not while a test runs (it reads every session)."""
        from app.ui.run_tests import running
        if getattr(self.window, "db", None) is None or sync.folder_setting(self._data()) is None or running(self.window):
            return
        db, data, runs, hw = self._sessions_of()

        def work():
            try:
                found = sync.missing(db, data, runs, hw)
            except Exception:
                logger.exception("Results library: missing sessions not counted")
                found = None
            self.counted.emit(found)
        self.in_background(work)

    def add_earlier(self) -> None:
        """Which sessions are not in the library (read again first), then the user picks."""
        if self._reading:
            return
        db, data, runs, hw = self._sessions_of()
        self._reading = True
        for b in (self.choose, self.send_now, self.earlier, self.reload):
            b.setEnabled(False)
        self.status.setText("Reading the results library...")

        def work():                     # owner 2026-12-12: the NAS share can be slow: away from the window
            try:
                try:
                    LibraryIndex(data / sync.INDEX).refresh(sync.folder_setting(data))
                except (store.LibraryError, OSError) as e:      # the share is away: as it was last read
                    logger.info("Results library: not read before picking sessions: %s", e)
                found = sync.missing(db, data, runs, hw)
            except Exception:
                logger.exception("Results library: missing sessions not read")
                found = None
            self.found.emit(found)
        self.in_background(work)

    def _pick_sessions(self, found: Optional[list]) -> None:
        self._reading = False
        for b in (self.choose, self.send_now):
            b.setEnabled(True)
        self.counted.emit(found)
        self.refresh("This PC's sessions could not be read, see the log." if found is None else
                     "" if found else "Every session of this PC is in the library.")
        if found:
            from app.ui.add_sessions import AddSessions
            self.sessions_box = AddSessions(self.window if isinstance(self.window, QWidget) else None, found,
                                            self.add_sessions)
            self.sessions_box.setModal(True)
            self.sessions_box.show()

    def add_sessions(self, ids: list) -> None:
        if self._reading or not ids:
            return
        db, data, runs, hw = self._sessions_of()
        self._reading = True
        for b in (self.choose, self.send_now, self.earlier, self.reload):
            b.setEnabled(False)
        self.status.setText("Adding the sessions to the results library...")

        def work():
            try:
                text = sync.add_earlier(db, data, runs, hw, only=ids)
            except Exception as e:
                logger.exception("Results library: sessions not added")
                text = f"Not added: {e}"
            self.sent.emit(text)
        self.in_background(work)

    # ── the library by part ──
    def load(self) -> None:
        try:
            index = self._index()
            stamp = index.stamp()               # before the reading: a change during it is read next time
            if stamp is None or stamp != self._loaded:
                self._loaded = None
                self.all_results = index.results(include_deleted=True)
                self.names = index.names()
                self._loaded = stamp
        except Exception:
            logger.exception("Results library: index not read")
            self.all_results, self.names = [], {}
        self._kinds()
        self.results = compare.filtered(games.with_cpu(self.all_results), self.os_filter.currentData() or "",
                                        self.kind_filter.currentData(), self.rt_filter.currentData() or "",
                                        self.up_filter.currentData() or "")
        self._rank_tests()
        current = self._current_key()
        selected = {p["key"] for p in self._selected_parts()}
        shown = self.results if self.show_deleted.isChecked() else [p for p in self.results if not p.get("deleted")]
        grouped = view.parts(shown, self.names)
        self.tree.blockSignals(True)
        self.tree.clear()
        pick, again = None, []
        for kind, title in view.KINDS:
            top = QTreeWidgetItem([title, str(sum(p["results"] for p in grouped[kind]))])
            self.tree.addTopLevelItem(top)
            for part in grouped[kind]:
                count = str(part["results"]) + (f" (+{part['deleted']} deleted)" if part["deleted"] else "")
                item = QTreeWidgetItem([part["name"], count])
                item.setData(0, Qt.UserRole, part)
                top.addChild(item)
                if part["key"] == current:
                    pick = item
                if part["key"] in selected:
                    again.append(item)
            top.setExpanded(True)
        self.tree.blockSignals(False)
        if pick is not None:
            self.tree.setCurrentItem(pick)
        for item in again:                              # the parts chosen to compare stay chosen
            item.setSelected(True)
        self.show_part()

    def _kinds(self) -> None:
        """The kinds of device the library has, as filter choices; the one chosen stays chosen."""
        chosen = self.kind_filter.currentData()
        kinds = sorted({compare.device_kind(p) for p in self.all_results}, key=lambda k: (k == "", k))
        self.kind_filter.blockSignals(True)
        self.kind_filter.clear()
        self.kind_filter.addItem("All devices", None)
        for k in kinds:
            self.kind_filter.addItem(KIND_LABELS.get(k.lower(), k[:1].upper() + k[1:]), k)
        i = self.kind_filter.findData(chosen) if chosen is not None else 0
        self.kind_filter.setCurrentIndex(max(i, 0))
        self.kind_filter.blockSignals(False)

    def _rank_tests(self) -> None:
        chosen = self.rank_test.currentData()
        self.rank_test.clear()
        for key, label in compare.tests(self.results):
            self.rank_test.addItem(label, key)
        i = self.rank_test.findData(chosen) if chosen is not None else -1
        if i >= 0:
            self.rank_test.setCurrentIndex(i)

    def _selected_parts(self) -> list:
        return [d for d in (i.data(0, Qt.UserRole) for i in self.tree.selectedItems()) if d]

    def compare(self) -> None:
        parts = self._selected_parts()
        if len(parts) < 2:
            return
        self._show_compared(compare.compare(self.results, [p["key"] for p in parts], self.names))

    def compare_os(self) -> None:
        parts = self._selected_parts()
        if len(parts) != 1:
            return
        self._show_compared(compare.os_compare(self.results, parts[0]["key"], self.names))

    def compare_drivers(self) -> None:
        parts = self._selected_parts()
        if len(parts) != 1:
            return
        self._show_compared(compare.drivers_compare(self.results, parts[0]["key"], self.names))

    def rank(self) -> None:
        key = self.rank_test.currentData()
        if key is None:
            return
        self._show_compared(compare.ranking(self.results, tuple(key), self.names))

    def _show_compared(self, result: dict) -> None:
        self.compared = result
        self.report_path = None
        names = [p["name"] for p in self.compared["parts"]]
        t = self.compare_table
        t.clear()
        if result.get("mode") == "ranking":
            self._show_ranking(result)
            return
        if not names:
            self.compare_title.setText("Nothing to compare.")
            self._buttons()
            return
        self.compare_title.setText(result.get("title", " vs ".join(names)) + f": {len(self.compared['rows'])} "
                                   f"test(s). The difference is against {names[0]}; the best result is bold when its lead is real.")
        t.setColumnCount(len(names) + 3)
        t.setHeaderLabels(["Test", "OS"] + names + ["Notes"])
        bold = QFont()
        bold.setBold(True)
        for row in self.compared["rows"]:
            texts = [row["test"] + (" (lower is better)" if row["lower_is_better"] else ""), row["os"] or "-"]
            for cell, dead in zip(row["cells"], row["dead"]):
                texts.append(dead or "-" if cell is None else f"{cell['text']} {row['unit']}".strip()
                             + ("" if cell["diff"] is None else " (" + compare.with_word(
                                 f"{cell['diff']:+.1f}%", cell["difference"]) + ")")
                             + (f" · {_word(cell)}" if cell["playable"] else ""))
            item = QTreeWidgetItem(texts + ["; ".join(row["notes"])])
            for i, cell in enumerate(row["cells"]):
                if cell:
                    between = interval_text(cell["difference"])
                    item.setToolTip(i + 2, "\n".join(x for x in (between and f"95% interval {between}", cell["accuracy"], cell["software"], cell["variant"],
                                                                 cell["date"]) if x and x != "-"))
                if row["best"] == i:
                    item.setFont(i + 2, bold)
            item.setToolTip(len(texts), item.text(len(texts)))
            t.addTopLevelItem(item)
        for c in range(t.columnCount()):
            t.resizeColumnToContents(c)
            t.setColumnWidth(c, min(t.columnWidth(c), 360))
        self.pages.setCurrentIndex(1)
        self._buttons()

    def _show_ranking(self, result: dict) -> None:
        """One line per part, best first."""
        t = self.compare_table
        row = result["rows"][0] if result["rows"] else None
        aside = result.get("set_aside") or 0
        self.compare_title.setText(result["title"] + f": {len(result['parts'])} part(s)"
                                   + (" (lower is better)" if row and row["lower_is_better"] else "")
                                   + (f"; {aside} result(s) set aside (WSL, virtual machine, emulated or on "
                                      f"battery)" if aside else "") + "."
                                   + ("\n" + "; ".join(row["notes"]) if row and row["notes"] else ""))
        t.setColumnCount(len(RANK_COLUMNS))
        t.setHeaderLabels(RANK_COLUMNS)
        if row:
            for n, (part, cell, pc, place) in enumerate(zip(result["parts"], row["cells"], result["pcs"],
                                                            result["places"]), 1):
                item = QTreeWidgetItem([place, part["name"], f"{cell['text']} {row['unit']}".strip(), _word(cell),
                                        ("best" if row["best"] == 0 or len(result["parts"]) == 1 and
                                         not row.get("no_best") else "-") if n == 1 else
                                        (compare.with_word(f"{cell['diff']:+.1f}%", cell["difference"])
                                         if cell["diff"] is not None else "-"),
                                        cell["accuracy"], cell["software"], cell["variant"], pc, cell["date"]])
                for c in range(len(RANK_COLUMNS)):
                    item.setToolTip(c, item.text(c))
                if cell["playable"]:
                    item.setToolTip(3, ": ".join(cell["playable"][::2]))
                t.addTopLevelItem(item)
            for d in result.get("does_not_run") or ():
                t.addTopLevelItem(QTreeWidgetItem(["-", d["name"], d["text"]]))
        for c in range(t.columnCount()):
            t.resizeColumnToContents(c)
            t.setColumnWidth(c, min(t.columnWidth(c), 360))
        self.pages.setCurrentIndex(1)
        self._buttons()

    def clear_compare(self) -> None:
        """Owner, 2026-10-24: a way to empty the comparison when done."""
        self.compared, self.report_path = None, None
        self.compare_table.clear()
        self.compare_table.setHeaderLabels([])
        self.compare_title.setText(COMPARE_HINT)
        current = self.tree.currentItem()
        self.tree.clearSelection()
        if current is not None:
            current.setSelected(True)                   # the part shown stays shown
        self._buttons()

    def save_report(self) -> None:
        if not self.compared:
            return
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
        start = Path.home() / "Desktop"
        start = (start if start.is_dir() else Path.home()) / f"DetailsBench compare {stamp}.html"
        path = self.save_as(str(start))
        if not path:
            return
        try:
            Path(path).write_text(compare.report_html(self.compared), encoding="utf-8")
        except OSError as e:
            self.compare_title.setText(f"Not saved: {e}")
            return
        self.report_path = Path(path)
        logger.info("Results library: comparison saved to %s", path)
        self.compare_title.setText(self.compare_title.text().split("\nSaved:")[0] + f"\nSaved: {path}")
        self._buttons()

    def open_report(self) -> None:
        if self.report_path is None:
            return
        if self.opener is not None:
            self.opener(self.report_path)
            return
        from app.ui.links import open_link
        open_link(self.report_path.resolve().as_uri())

    def _current_part(self) -> Optional[dict]:
        item = self.tree.currentItem()
        return item.data(0, Qt.UserRole) if item is not None else None

    def _current_key(self) -> Optional[str]:
        part = self._current_part()
        return part["key"] if part else None

    def show_part(self) -> None:
        part = self._current_part()
        if not part:
            self.table.clear()
            self.part_title.setText("Choose a part on the left." if self.results else
                                    "The library has no results yet (or this PC has not read it: Refresh).")
            self._buttons()
            return
        if part["key"] != getattr(self, "_shown_key", None):
            self.table.clear()                          # another part: its tests start closed
        self._shown_key = part["key"]
        hidden = 0 if self.show_deleted.isChecked() else sum(
            1 for p in self.results if p.get("deleted") and p["attribution"]["part_key"] == part["key"])
        self.part_title.setText(part["name"] + (f"   ({hidden} deleted result(s) hidden: tick \"Show deleted "
                                                f"results\" to see or restore them)" if hidden else ""))
        self.rows = view.rows(self.results, part["key"], self.names)
        if not self.show_deleted.isChecked():
            self.rows = [r for r in self.rows if not r["deleted"]]
        open_tests = {self.table.topLevelItem(i).text(0) for i in range(self.table.topLevelItemCount())
                      if self.table.topLevelItem(i).isExpanded()}
        self.table.clear()
        for test, results in view.by_test(self.rows):
            if len(results) == 1:
                self.table.addTopLevelItem(self._item(results[0]))
                continue
            newest = results[0]
            top = QTreeWidgetItem([f"{test} ({len(results)} results)", newest["result"], _word(newest), "latest result", "",
                                   "", "", newest["date"], ""])
            top.setToolTip(0, "Open to see every result of this test, newest first.")
            self.table.addTopLevelItem(top)
            for r in results:
                top.addChild(self._item(r, child=True))
            top.setExpanded(top.text(0) in open_tests or any(r["deleted"] for r in results))   # deleted: in view
        if self.rows and not self._fitted:              # fitted to the text once; then the owner's widths stay
            for c in range(len(COLUMNS)):
                self.table.resizeColumnToContents(c)
                self.table.setColumnWidth(c, min(self.table.columnWidth(c), 360))     # long text: on hover
            self._fitted = True
        self._buttons()

    def _item(self, r: dict, child: bool = False) -> QTreeWidgetItem:
        notes = r["notes"]
        if r["deleted"]:
            notes = f"DELETED {r['deleted'].get('at', '')[:10]}: {r['deleted'].get('reason') or ''}" + (
                f"; {notes}" if notes else "")
        item = QTreeWidgetItem([r["date"] if child else r["test"], r["result"], _word(r), r["accuracy"], r["software"],
                                r["variant"], r["pc"], r["date"], notes])
        item.setData(0, Qt.UserRole, r)
        for c in range(len(COLUMNS)):
            item.setToolTip(c, item.text(c))
        if r["playable"]:
            item.setToolTip(2, ": ".join(r["playable"][::2]))
        if r["deleted"]:
            for c in range(len(COLUMNS)):
                item.setForeground(c, Qt.gray)
        elif r.get("in_comparisons") is False:     # another setup of this PC (owner 2026-12-16): clearly apart
            font = item.font(0)
            font.setItalic(True)
            for c in range(len(COLUMNS)):
                item.setFont(c, font)
        return item

    def _selected_row(self) -> Optional[dict]:
        item = self.table.currentItem() if self.table.selectedItems() else None
        return item.data(0, Qt.UserRole) if item is not None else None     # a test's line is not a result

    def _buttons(self) -> None:
        part, row = self._current_part(), self._selected_row()
        has_folder = sync.folder_setting(self._data()) is not None
        self.name_btn.setEnabled(bool(part and part["kind"] == "system" and has_folder))
        self.delete_btn.setEnabled(bool(row and not row["deleted"] and has_folder))
        self.readings_btn.setEnabled(bool(row))
        self.restore_btn.setEnabled(bool(row and row["deleted"] and has_folder))
        self.use_btn.setEnabled(bool(row and not row["deleted"] and row.get("in_comparisons") is False and has_folder))
        self.compare_btn.setEnabled(len(self._selected_parts()) >= 2)
        self.os_btn.setEnabled(len(self._selected_parts()) == 1)
        self.drivers_btn.setEnabled(len(self._selected_parts()) == 1)
        self.rank_btn.setEnabled(self.rank_test.count() > 0)
        self.save_btn.setEnabled(bool(self.compared and self.compared["rows"]))
        self.open_btn.setEnabled(self.report_path is not None)
        self.clear_btn.setEnabled(bool(self.compared) or len(self._selected_parts()) > 1)

    def readings_chart(self) -> None:
        row = self._selected_row()
        pkg = next((p for p in self.all_results if row and p["package_id"] == row["package_id"]), None)
        if pkg is None:
            return
        from app.library import readings
        data = readings.load([sync.folder_setting(self._data()), self._data() / sync.OUTBOX], pkg)
        if data is None or not readings.choices(data):
            if data and data.get("wrong"):
                self.part_title.setText(self.part_title.text().split("\n")[0] + "\n" + data["wrong"])
                return
            self.part_title.setText(self.part_title.text().split("\n")[0] + "\nNo readings over the test were kept "
                                    "for this result (imported, run before this version, or its run folder is on "
                                    "another PC).")
            return
        from app.ui.readings_dialog import ReadingsDialog
        self.show_dialog(ReadingsDialog(data, f"{row['pc']} - {row['test']}", self, save_as=self.save_as))

    def _unit(self) -> str:
        hw = getattr(getattr(self.window, "environment_profile", None), "hardware", None) or {}
        return hw.get("unit_id") or "unknown-pc"

    def _event(self, action: str, reason: str = "") -> None:
        row = self._selected_row()
        folder = sync.folder_setting(self._data())
        if row is None or folder is None:
            return
        try:
            store.write_event(folder, row["package_id"], action, self._unit(), reason)
            self._index().refresh(folder)
            logger.info("Results library: %s %s (%s)", action, row["package_id"], reason)
        except (store.LibraryError, OSError) as e:
            self.refresh(f"Not done: {e}")
            return
        self.load()

    def delete(self) -> None:
        row = self._selected_row()
        if row is None:
            return
        reason = self.ask_text("Delete result", f"Why is \"{row['test']}\" ({row['result']}) deleted? "
                                                "(e.g. retest after a driver update)")
        if reason is None:
            return
        self._event("delete", reason.strip())

    def restore(self) -> None:
        self._event("restore")

    def name_part(self) -> None:
        part = self._current_part()
        folder = sync.folder_setting(self._data())
        if not part or folder is None:
            return
        name = self.ask_text("Name this device", "Its name in the library (all PCs that read it see it). Leave it "
                                                 "empty to go back to the name read from the device.",
                             self.names.get(part["key"], ""))
        if name is None:
            return
        try:
            store.write_name(folder, part["key"], name, self._unit())
            self._index().refresh(folder)
        except (store.LibraryError, OSError) as e:
            self.refresh(f"Not named: {e}")
            return
        self.load()
