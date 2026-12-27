"""When the app opens: the library is read, and a PC whose signature was not approved here yet is asked about at once
(owner 2026-12-26: Advanced is easy to forget; its button stays too). "Later" asks again at the next start."""

import logging
import threading
import time
from pathlib import Path
from typing import Callable, Mapping

from app.library import signing, sync
from app.library.index import LibraryIndex, device_name
from app.ui.folder_check import there

logger = logging.getLogger(__name__)


def question(pc: Mapping, names: Mapping) -> str:
    return (f"{names.get(pc['pc'].get('system_key')) or device_name(pc['pc'])} signed {pc['results']} "
            f"result{'s' if pc['results'] != 1 else ''}.\n\nIts code:\n{pc['code']}\n\n"
            "Is it the same code on that PC (Advanced, PCs that sign)?")


def waiting(data_dir: Path, sleep: Callable = time.sleep) -> tuple:
    """(the PCs that wait, the owner's names of the devices), the library's new files read first."""
    folder = sync.folder_setting(data_dir)
    if folder is None:
        return [], {}
    if not there(folder.is_dir, folder, sleep):         # folder_check says so
        return [], {}
    index = LibraryIndex(Path(data_dir) / sync.INDEX)
    index.refresh(folder)
    return signing.waiting(index.results(), signing.own_code(data_dir), signing.known(data_dir)), index.names()


def check_later(window, data_dir: Path, start: Callable = None) -> None:
    """In the background (the NAS can be slow), then one window for each PC that does not block the app; none while
    a test runs."""
    from PySide6.QtCore import QObject, Qt, Signal

    class Post(QObject):
        found = Signal(object, object)
    post = Post(window)
    window._new_pcs = post                  # kept alive until it answers

    def say(pcs, names):
        from app.ui.run_tests import running
        if not pcs or running(window):
            return
        from PySide6.QtWidgets import QMessageBox
        pc = pcs[0]
        box = QMessageBox(QMessageBox.Question, "Approve this PC?", question(pc, names), QMessageBox.NoButton, window)
        box.setTextFormat(Qt.PlainText)         # the names come from the library: shown as written, never as HTML
        yes = box.addButton("Approve", QMessageBox.AcceptRole)
        box.setDefaultButton(box.addButton("Later", QMessageBox.RejectRole))
        box.setModal(False)

        def answered(_):
            if box.clickedButton() is yes:
                signing.approve(data_dir, pc["unit"], pc["code"])
            say(pcs[1:], names)
        box.finished.connect(answered)
        box.show()
        window._new_pc_box = box
    post.found.connect(say)

    def work():
        try:
            post.found.emit(*waiting(data_dir))
        except Exception as e:              # the library is not right: its own page says so
            logger.info("Results library: new PCs not looked for: %s", e)
    (start or (lambda fn: threading.Thread(target=fn, name="new-pcs", daemon=True).start()))(work)
