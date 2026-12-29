"""The question "Is this the same device?" (owner 2026-12-29), asked on a PC the library does not know when it has a
device just like it: after Windows or Linux was installed again (app/library/same_device.py). It looks once when the app
opens and once when a library folder is chosen, away from the window (the NAS can be slow), and never blocks the app."""

import logging
import threading
from pathlib import Path
from typing import Callable, List, Mapping

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QRadioButton, QVBoxLayout

from app.library import same_device, sync
from app.library.index import SAME_UNIT, LibraryIndex
from app.paths import load_settings, save_setting
from app.ui import look
from app.ui.folder_check import there
from app.ui.new_pcs import _name, days

logger = logging.getLogger(__name__)


def _hw(window) -> dict:
    return getattr(getattr(window, "environment_profile", None), "hardware", None) or {}


def _others(data_dir: Path) -> List[str]:
    value = load_settings(data_dir)[0].get(same_device.OTHER)
    return [u for u in value if isinstance(u, str)] if isinstance(value, list) else []


class SameDevice(QDialog):
    def __init__(self, parent, found: List[Mapping], names: Mapping, yes: Callable, no: Callable):
        super().__init__(parent)
        self.yes_, self.no_ = yes, no
        self.setWindowTitle("Is this the same device?")
        self.setFixedWidth(560)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 20, 22, 18)
        box.setSpacing(14)
        box.addWidget(look.mark(QLabel("Is this the same device?"), "big"))
        text = look.mark(QLabel("The library has results of a device like this one. After Windows or Linux is installed "
                                "again, a PC looks new to the app."), "sub")
        text.setWordWrap(True)
        box.addWidget(text)
        self.choices = []
        for device in found:
            n = device["results"]
            choice = QRadioButton(" · ".join(x for x in (
                _name(device["pc"], names), str((device["pc"].get("os") or {}).get("name") or ""),
                f"{n} result{'' if n == 1 else 's'}", days(device["first"], device["last"])) if x).replace("&", "&&"))
            choice.setChecked(len(found) == 1)
            choice.toggled.connect(self.ready)
            box.addWidget(choice)
            self.choices.append((device, choice))
        note = look.mark(QLabel("Yes: its old and new results stand together, under one name. "
                                "Another device: they stay apart. You can answer again in Advanced."), "sub")
        note.setWordWrap(True)
        box.addWidget(note)
        buttons = QHBoxLayout()
        self.later = QPushButton("Later")
        self.later.clicked.connect(self.reject)
        self.no = QPushButton("Another device")
        self.no.clicked.connect(lambda: (self.accept(), self.no_([d["unit"] for d, _ in self.choices])))
        self.yes = look.mark(QPushButton("Yes, the same"), "amber")
        self.yes.clicked.connect(lambda: (self.accept(), self.yes_(self.chosen())))
        buttons.addWidget(self.later)
        buttons.addStretch(1)
        for b in (self.no, self.yes):
            buttons.addWidget(b)
        for b in (self.later, self.no, self.yes):
            b.setAutoDefault(False)
        box.addLayout(buttons)
        self.ready()

    def chosen(self):
        return next((d for d, choice in self.choices if choice.isChecked()), None)

    def ready(self, *_):
        self.yes.setEnabled(self.chosen() is not None)


def _folder(data_dir: Path):
    chosen = sync.folder_setting(data_dir)
    return chosen if chosen is not None and there(chosen.is_dir, chosen) else None


def _show_new(window, hw: dict) -> None:
    from app.ui import device_name_dialog
    device_name_dialog._put(window, hw)         # the reports' name, with or without the 4 characters
    window.results_library_tab.refresh()
    page = getattr(window, "advanced_page", None)
    if page is not None:
        page.fill()


def answer(window) -> str:
    """What Advanced shows of the answer given on this PC, "" when there is none."""
    data_dir, hw = Path(window.frame_panel.data_dir), _hw(window)
    if LibraryIndex(data_dir / sync.INDEX).same().get(f"{SAME_UNIT}{hw.get('unit_id')}"):
        return "Yes: its older results in the library are this device's"
    return "No: the device like it in the library is another one" if _others(data_dir) else ""


def again(window, start: Callable = None) -> None:
    """Advanced: the answer is taken back and the question comes again. The results never changed."""
    from app.ui.run_tests import running
    if running(window):
        window.status_label.setText("A test is running: answer again when it is over.")
        return
    begin = start or (lambda fn: threading.Thread(target=fn, name="same-device", daemon=True).start())
    data_dir, hw = Path(window.frame_panel.data_dir), _hw(window)

    class Post(QObject):
        done = Signal(str)
    post = window._same_device_back = Post(window)

    def work():
        try:
            library = _folder(data_dir)
            if library is None:
                raise OSError("the library folder cannot be reached")
            index = LibraryIndex(data_dir / sync.INDEX)
            index.refresh(library)
            same_device.take_back(library, hw, index.same())
            index.refresh(library)
            post.done.emit("")
        except Exception as e:
            logger.exception("Results library: the same-device answer was not taken back")
            post.done.emit(f"Not changed: {e}")

    def done(problem):
        if problem:
            window.status_label.setText(problem)
            return
        save_setting(data_dir, same_device.OTHER, [])
        _show_new(window, hw)
        window.status_label.setText("The answer was taken back.")
        check_later(window, start=start)
    post.done.connect(done)
    begin(work)


def one_at_a_time(window, names, then: Callable) -> bool:
    """Whether another question of the start is open; then() comes when it closes, never one window over another."""
    for name in names:
        box = getattr(window, name, None)
        if box is not None and box.isVisible():
            box.finished.connect(lambda _=0: then(), Qt.SingleShotConnection)
            return True
    return False


def check_later(window, start_only: bool = False, start: Callable = None) -> None:
    """start_only: the PC's parts were read, which happens again at each rescan: only the first one asks."""
    if start_only and getattr(window, "_same_device", None) is not None:
        return
    start = start or (lambda fn: threading.Thread(target=fn, name="same-device", daemon=True).start())
    data_dir, hw = Path(window.frame_panel.data_dir), _hw(window)
    folder = lambda: _folder(data_dir)

    class Post(QObject):
        found = Signal(object)
        joined = Signal(str)
    post = Post(window)
    window._same_device = post                  # kept alive until it answers

    def work():
        try:
            library = folder()
            if library is None or not hw.get("unit_id"):
                return
            index = LibraryIndex(data_dir / sync.INDEX)
            index.refresh(library)
            found = same_device.alike(hw, index, _others(data_dir))
            if found:
                post.found.emit((found, index.names()))
        except Exception as e:                  # the library is not right: its own page says so
            logger.info("Results library: a device like this one not looked for: %s", e)

    def yes(device):
        def write():
            try:
                library = folder()
                if library is None:
                    raise OSError("the library folder cannot be reached")
                same_device.join(library, hw, device)
                LibraryIndex(data_dir / sync.INDEX).refresh(library)
                post.joined.emit("")
            except Exception as e:
                logger.exception("Results library: the same device was not written")
                post.joined.emit(f"Not saved, asked again at the next start: {e}")
        start(write)

    def no(units):
        save_setting(data_dir, same_device.OTHER, sorted({*_others(data_dir), *units}))

    def say(what):
        from app.ui.run_tests import running
        old = getattr(window, "_same_device_box", None)
        if running(window) or old is not None and old.isVisible():
            return
        if one_at_a_time(window, ("_device_name_box", "_new_pc_box"), lambda: say(what)):
            return
        window._same_device_box = SameDevice(window, *what, yes, no)
        window._same_device_box.show()

    def joined(problem):
        if problem:
            window.status_label.setText(problem)
            return
        _show_new(window, hw)
        window.status_label.setText("Saved: its old and new results stand together in the library.")
    post.found.connect(say)
    post.joined.connect(joined)
    start(work)
