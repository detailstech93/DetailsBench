"""Advanced (owner, plan 4.3, the approved mock-up): "Set once, or for experts". A card of the library settings, one
row each (name, what it is now, its action), then Session History, Tools and Updates as cards that open below."""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea,
                               QVBoxLayout, QWidget)

from app.ui import look

SECTIONS = (("Session History", "Export a session (HTML, JSON, CSV) or back up the database."),
            ("Measure any game (FPS)", "The frame rate of any game or program, also games without a built-in "
                                       "benchmark."),
            ("Updates", "This app's version, check for a newer one, what changed."))


OPENCL_CHOICES = (("Automatic", "auto"), ("AMD ROCm", "rocm"), ("Mesa Rusticl", "rusticl"))


def opencl_card_shown(platform: str = None, targets=None) -> bool:
    """Linux with an AMD card the kernel lists (elsewhere the choice does not exist)."""
    import sys
    if not (platform or sys.platform).startswith("linux"):
        return False
    if targets is None:
        from app.pro import opencl
        targets = opencl.amd_targets()
    return bool(targets)


class Section(QFrame):
    """A card that opens: its title and what it holds; a click shows the window's tab for it below."""

    def __init__(self, title: str, sub: str, toggle):
        super().__init__()
        look.mark(self, "card")
        self.setCursor(Qt.PointingHandCursor)
        self.title, self.toggle = title, toggle
        row = QHBoxLayout(self)
        row.setContentsMargins(18, 12, 18, 12)
        col = QVBoxLayout()
        name = QLabel(title)
        name.setStyleSheet("font-weight: bold; font-size: 15px;")
        col.addWidget(name)
        col.addWidget(look.mark(QLabel(sub), "sub"))
        row.addLayout(col, 1)
        self.arrow = look.mark(QLabel("▸"), "sub")
        row.addWidget(self.arrow)

    def mousePressEvent(self, event):
        self.toggle(self.title)
        super().mousePressEvent(event)


class AdvancedPage(QScrollArea):
    def __init__(self, window, tabs, library):
        super().__init__()
        self.window_, self.tabs, self.library = window, tabs, library
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        body = QWidget()
        col = QVBoxLayout(body)
        col.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(look.mark(QLabel("Advanced"), "h1"))
        head.addSpacing(10)
        head.addWidget(look.mark(QLabel("Set once, or for experts"), "sub"), 1)
        col.addLayout(head)

        card = look.mark(QFrame(), "card")
        box = QVBoxLayout(card)
        box.setContentsMargins(18, 14, 18, 14)
        title = QLabel("Library settings")
        title.setStyleSheet("font-weight: bold; font-size: 15px;")
        box.addWidget(title)
        intro = look.mark(QLabel("Every PC you test can add its results to one results library: a folder on this "
                                 "PC, on the NAS, or in a synced cloud folder. Results first wait on this PC, so "
                                 "nothing is lost when the folder is offline."), "sub")
        intro.setWordWrap(True)
        box.addWidget(intro)
        grid = QGridLayout()
        grid.setColumnMinimumWidth(0, 170)
        grid.setColumnStretch(1, 1)
        grid.setVerticalSpacing(4)
        self.values = {}
        library.auto.setText("")                 # the switch itself; the row says what it does
        rows = (("Name on reports", window.edit_device_name, "Change..."),
                ("Reports folder", window.choose_reports_folder, "Change..."),
                ("Library folder", library.choose_folder, "Change..."),
                ("After each run", None, library.auto),
                ("Failed to send", self._send_again, "Try again"),
                ("Sessions", library.add_earlier, "Add..."),
                ("Check the library", lambda: library.send(every=True), "Check now"),
                ("PCs that sign", self.approve_pcs, "Approve..."),
                ("Deleted results", self.open_library, "Show and restore..."),
                ("Devices", self.open_library, "Name..."),
                ("Same device", self.answer_again, "Answer again..."))      # last: hidden until it was answered
        self.buttons = {}
        self.waiting_row = []           # shown only while something waits (owner 2027-01-01: beside Sessions it was a repeat)
        for n, (name, slot, action) in enumerate(rows):
            if n:
                line = look.mark(QFrame(), "line")
                grid.addWidget(line, 2 * n - 1, 0, 1, 3)
            label = look.mark(QLabel(name), "sub")
            grid.addWidget(label, 2 * n, 0)
            value = QLabel("")
            value.setStyleSheet("font-weight: bold;")
            grid.addWidget(value, 2 * n, 1)
            self.values[name] = value
            if isinstance(action, str):
                b = look.mark(QPushButton(action), "link")
                b.clicked.connect(lambda checked=False, s=slot: self._do(s))
                self.buttons[name] = b
                grid.addWidget(b, 2 * n, 2, Qt.AlignRight)
            else:
                grid.addWidget(action, 2 * n, 2, Qt.AlignRight)
            if name == "Failed to send":
                self.waiting_row = [line, label, value, b]
        self.same_row = (line, label, value, b)
        box.addLayout(grid)
        library.status.setProperty("look", "sub")
        box.addWidget(library.status)          # what the last send or add did
        library.counted.connect(self._say_library)
        library.sent.connect(self._say_library)
        col.addWidget(card)

        # owner 2026-12-08: the AI models are set once, so here and not on the Tests screen
        ai = look.mark(QFrame(), "card")
        row = QHBoxLayout(ai)
        row.setContentsMargins(18, 14, 18, 14)
        words = QVBoxLayout()
        name = QLabel("AI models")
        name.setStyleSheet("font-weight: bold; font-size: 15px;")
        words.addWidget(name)
        self.ai_text = look.mark(QLabel(""), "sub")
        words.addWidget(self.ai_text)
        row.addLayout(words, 1)
        change = look.mark(QPushButton("Change..."), "link")
        change.clicked.connect(lambda: self._do(window.edit_ai_models))
        row.addWidget(change, 0, Qt.AlignRight)
        col.addWidget(ai)

        card3 = look.mark(QFrame(), "card")
        row = QHBoxLayout(card3)
        row.setContentsMargins(18, 14, 18, 14)
        words = QVBoxLayout()
        name = QLabel("Phone notifications")
        name.setStyleSheet("font-weight: bold; font-size: 15px;")
        words.addWidget(name)
        self.notify_text = look.mark(QLabel(""), "sub")
        words.addWidget(self.notify_text)
        row.addLayout(words, 1)
        change = look.mark(QPushButton("Change..."), "link")
        change.clicked.connect(lambda: self._do(window.edit_notifications))
        row.addWidget(change, 0, Qt.AlignRight)
        col.addWidget(card3)

        self.opencl_box = None
        if opencl_card_shown():         # owner 2026-12-15: the OpenCL driver of an AMD card, chosen by hand too
            card2 = look.mark(QFrame(), "card")
            row = QHBoxLayout(card2)
            row.setContentsMargins(18, 14, 18, 14)
            words = QVBoxLayout()
            name = QLabel("OpenCL driver (AMD card)")
            name.setStyleSheet("font-weight: bold; font-size: 15px;")
            words.addWidget(name)
            self.opencl_text = look.mark(QLabel(""), "sub")
            self.opencl_text.setWordWrap(True)
            words.addWidget(self.opencl_text)
            row.addLayout(words, 1)
            self.opencl_box = QComboBox()
            for label, value in OPENCL_CHOICES:
                self.opencl_box.addItem(label, value)
            self.opencl_box.activated.connect(lambda i: self._set_opencl(self.opencl_box.itemData(i)))
            row.addWidget(self.opencl_box, 0, Qt.AlignRight)
            col.addWidget(card2)

        self.sections = {}
        for name, sub in SECTIONS:
            section = Section(name, sub, self.toggle)
            col.addWidget(section)
            self.sections[name] = section
        tabs.tabBar().hide()                    # the cards above choose the tab
        tabs.setVisible(False)
        tabs.setMinimumHeight(560)
        col.addWidget(tabs)
        col.addStretch(1)
        self.setWidget(body)

    def _do(self, slot):
        slot()
        self.fill()

    def toggle(self, title: str):
        index = next(i for i in range(self.tabs.count()) if self.tabs.tabText(i) == title)
        shown = self.tabs.isVisible() and self.tabs.currentIndex() == index
        self.show_tab(None if shown else self.tabs.widget(index))

    def show_tab(self, tab):
        """Open one section (None: close them all)."""
        if tab is not None:
            self.tabs.setCurrentWidget(tab)
            col = self.widget().layout()            # it opens right under its card
            col.removeWidget(self.tabs)
            col.insertWidget(col.indexOf(self.sections[self.tabs.tabText(self.tabs.currentIndex())]) + 1, self.tabs)
            # as tall as this section needs, not the tallest one (the frame capture is short)
            if tab is getattr(self.window_, "run_tab", None):
                self.tabs.setFixedHeight(tab.sizeHint().height() + 12)
            else:
                self.tabs.setMinimumHeight(560)
                self.tabs.setMaximumHeight(16777215)
        self.tabs.setVisible(tab is not None)
        for name, section in self.sections.items():
            section.arrow.setText("▾" if tab is not None and self.tabs.tabText(self.tabs.currentIndex()) == name
                                  else "▸")
            section.setProperty("picked", tab is not None and self.tabs.tabText(self.tabs.currentIndex()) == name)
            look.restyle(section)

    def fill(self):
        """What each row is now."""
        from app.library import approvals, signing, store, sync
        from app.ui import reports_folder
        try:
            self.library.refresh()
        except Exception:
            pass
        data = Path(self.library.data_dir())
        saved = reports_folder.saved_folder(self.window_)
        from app.device_name import KEY
        hw = getattr(getattr(self.window_, "environment_profile", None), "hardware", None) or {}
        self.values["Name on reports"].setText(hw.get(KEY) or "Not read yet")
        self.values["Reports folder"].setText(str(saved) if saved else "The folder you pick at the first run")
        folder = sync.folder_setting(data)
        self.values["Library folder"].setText(str(folder) if folder else "None chosen yet")
        self.values["After each run"].setText("Add the results to the library")
        self._say_library()
        self.values["Check the library"].setText("Is each result still as it was written?")
        waits = self._waiting_pcs()
        code = signing.own_code(data)
        self.values["PCs that sign"].setText(
            (f"{len(waits)} {'PC waits' if len(waits) == 1 else 'PCs wait'} for your yes" if waits else "No PC waits")
            + (f"\nThis PC's code: {approvals.short(code)}" if code else "\nThis PC's code is made with its next result"))
        self.values["PCs that sign"].setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.buttons["PCs that sign"].setEnabled(bool(waits))
        self.values["Deleted results"].setText("Hidden, never erased")
        self.values["Devices"].setText("Give a device a name")
        from app.ui import same_device_box
        said = same_device_box.answer(self.window_)
        self.values["Same device"].setText(said)
        for widget in self.same_row:
            widget.setVisible(bool(said))
        for name in ("Sessions", "Check the library", "Same device"):
            self.buttons[name].setEnabled(folder is not None)
        self._fill_opencl(data)
        from app import notify
        way = {"ha": "Home Assistant", "ntfy": "ntfy"}.get(notify.settings().get("way"))
        self.notify_text.setText(f"On, through {way}: when a test fails and when the run ends." if way else
                                 "Off. A note when a test fails and when the run ends.")
        try:
            from app.ai import model_set
            total, own = len(model_set.all_models(data)), len(model_set.custom_models(data))
            self.ai_text.setText(f"The models measured as their own AI tests: {total - own} built in, "
                                 f"{own} of yours.")
        except Exception:
            self.ai_text.setText("The models measured as their own AI tests.")

    def _say_library(self, _found=None):
        """What waits to be sent, and what was never made for the library (owner 2027-01-01: with "After each run" off
        the page said "Nothing waiting" while a session was missing)."""
        from app.library import store, sync
        data = Path(self.library.data_dir())
        waiting = len(store.waiting(data / sync.OUTBOX))
        results = f"{waiting} {'result' if waiting == 1 else 'results'}"
        folder = sync.folder_setting(data)
        # owner 2027-01-01: it failed, so it says so, with the reason and the button that solves it
        self.values["Failed to send"].setText(f"{results} did not reach the library" if folder else
                                              f"{results}: no library folder")
        self.buttons["Failed to send"].setText("Try again" if folder else "Choose folder...")
        for widget in self.waiting_row:
            widget.setVisible(waiting > 0 and not sync.sending())       # on its way now: not failed
        missing = self.library.missing
        n = len(missing or [])
        self.values["Sessions"].setText(
            "Add this PC's sessions" if missing is None else "Every session is in the library" if not n else
            f"{n} {'session is' if n == 1 else 'sessions are'} not in the library")

    def _send_again(self):
        from app.library import sync
        if sync.folder_setting(Path(self.library.data_dir())) is None:
            self.library.choose_folder()                # it sends what waited there too
        else:
            self.library.send()

    def _set_opencl(self, value: str):
        from app.paths import save_setting
        from app.pro import opencl
        save_setting(Path(self.library.data_dir()), opencl.CHOICE_KEY, value)
        self.fill()

    def _fill_opencl(self, data: Path):
        if self.opencl_box is None:
            return
        from app.paths import load_settings
        from app.pro import opencl
        settings = load_settings(data)[0]
        value = settings.get(opencl.CHOICE_KEY) if settings.get(opencl.CHOICE_KEY) in ("rocm", "rusticl") else "auto"
        self.opencl_box.setCurrentIndex(max(0, self.opencl_box.findData(value)))
        driver, why = opencl.decide(settings, opencl.amd_targets())
        self.opencl_text.setText(f"Now: {'Mesa Rusticl' if driver == 'rusticl' else 'AMD ROCm'} ({why}). "
                                 "Automatic: ROCm only on cards on AMD's list that never hung here.")

    def _waiting_pcs(self) -> list:
        from app.library import signing
        data = Path(self.library.data_dir())
        return signing.waiting(getattr(self.library, "all_results", []), signing.own_code(data), signing.known(data))

    def answer_again(self):
        """After "Yes, the same" or "Another device" pressed by mistake: the question comes again."""
        from app.ui import same_device_box
        same_device_box.again(self.window_)

    def approve_pcs(self):
        """One window for all the PCs that sign and were not approved here yet."""
        from app.ui import new_pcs
        new_pcs.check_later(self.window_, Path(self.library.data_dir()), every=True, done=self.fill)

    def showEvent(self, event):
        super().showEvent(event)
        self.fill()
        self.library.count_missing()

    def open_library(self):
        """The library's own screen (delete, restore, name a device, readings chart) in a window of its own."""
        dialog = QDialog(self)
        dialog.setWindowTitle("Results library")
        dialog.resize(1200, 760)
        layout = QVBoxLayout(dialog)
        layout.addWidget(self.library)
        self.library.show()
        self.library.refresh()
        dialog.exec()
        self.library.setParent(None)            # kept for Results (it reads the index) once the window closes
        self.fill()
