"""One window for all the PCs that signed library results and were not approved here yet (owner 2026-12-28, picture
approved; before, one window for each PC). It opens at the app's start (owner 2026-12-26: Advanced is easy to forget)
and from Advanced, PCs that sign. Nothing is ticked until it is proven: by the code the owner types, or by the list of a
PC approved here (app/library/approvals.py)."""

import logging
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Callable, List, Mapping

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout)

from app.library import approvals, signing, sync
from app.library.index import LibraryIndex, device_name
from app.ui import look
from app.ui.folder_check import there

logger = logging.getLogger(__name__)


def days(first: str, last: str) -> str:
    """"27 Dec 2026", "2 Nov – 28 Dec 2026"."""
    try:
        a, b = (datetime.fromisoformat(str(t)) for t in (first, last))
    except ValueError:
        return ""
    end = f"{b.day} {b:%b %Y}"
    if a.date() == b.date():
        return end
    return f"{a.day} {a:%b}{f' {a:%Y}' if a.year != b.year else ''} – {end}"


def _name(pc: Mapping, names: Mapping) -> str:
    """The owner's name for it in the library, the one given on that PC (in its results since 2026-12-28), the maker's."""
    return names.get(pc.get("system_key")) or pc.get("name") or device_name(pc)


def _system(pc: Mapping) -> str:
    name = str((pc.get("os") or {}).get("name") or "")
    return "Windows" if "windows" in name.lower() else "Linux" if name else ""


def pc_names(results: List[Mapping], names: Mapping) -> dict:
    """{unit id: its name} of the PCs that signed; two with the same name and system: 4 characters of the unit id
    follow, as on the reports."""
    pcs = {}
    # last wins: the newest result that carries a name
    for r in sorted(results, key=lambda r: (bool((r.get("signed_by") or r["pc"]).get("name")),
                                            r.get("created_at") or "")):
        pc = r.get("signed_by") or r["pc"]
        if str(r.get("signed_code")).startswith("SHA256:") and pc.get("unit_id"):
            pcs[pc["unit_id"]] = (_name(pc, names), _system(pc))
    same = list(pcs.values())
    return {u: f"{who[0]} ({u[:4]})" if same.count(who) > 1 else who[0] for u, who in pcs.items()}


def waiting(data_dir: Path, sleep: Callable = time.sleep, every: bool = False) -> dict:
    """What the window shows, the library's new files read first. every=True (Advanced): also the PCs left without a
    tick before, and those this PC knows of when the library cannot be reached."""
    folder = sync.folder_setting(data_dir)
    index, lists = LibraryIndex(Path(data_dir) / sync.INDEX), {}
    if folder is not None and there(folder.is_dir, folder, sleep):      # folder_check says so when it is not
        index.refresh(folder)
        lists = approvals.read(folder)
        try:
            approvals.publish(folder, data_dir)         # one that could not be written when the owner approved
        except OSError as e:
            logger.info("Results library: this PC's list of approved PCs is not written yet: %s", e)
    elif not every:
        return {"pcs": [], "lists": {}, "names": {}, "codes": {}}
    results = index.results()
    pcs = signing.waiting(results, signing.own_code(data_dir), signing.known(data_dir))
    if not every:
        skipped = approvals.left(data_dir)
        pcs = [p for p in pcs if p["code"] not in skipped]
    codes = {r["signed_code"]: (r.get("signed_by") or r["pc"]).get("unit_id") or "" for r in results
             if str(r.get("signed_code")).startswith("SHA256:")}
    return {"pcs": pcs, "lists": lists, "names": pc_names(results, index.names()), "codes": codes}


class ApprovePCs(QDialog):
    def __init__(self, parent, data_dir: Path, found: Mapping, done: Callable = None):
        super().__init__(parent)
        self.data_dir, self.found, self.done_ = Path(data_dir), found, done
        self.typed = set()              # the codes the owner typed in this window
        self.known = signing.known(self.data_dir)
        self.setWindowTitle("Approve PCs")
        self.setFixedWidth(820)
        n = len(found["pcs"])
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 20, 22, 18)
        box.setSpacing(14)
        box.addWidget(look.mark(QLabel("Approve PCs"), "big"))
        box.addWidget(look.mark(QLabel(f"{n} {'PC' if n == 1 else 'PCs'} signed results in the library. Tick the ones "
                                       "that are yours."), "sub"))
        card = look.mark(QFrame(), "card")
        inside = QVBoxLayout(card)
        inside.setContentsMargins(16, 12, 16, 12)
        inside.addWidget(QLabel("Each PC has its own code. Type one: its PC is ticked, and the PCs approved on it."))
        row = QHBoxLayout()
        self.code = QLineEdit()
        self.code.setPlaceholderText("XXXX-XXXX-XXXX-XXXX")
        self.code.setFixedWidth(230)
        self.code.returnPressed.connect(self.check)
        self.check_btn = QPushButton("Check")
        self.check_btn.setAutoDefault(False)
        self.check_btn.clicked.connect(self.check)
        self.note = look.mark(QLabel("Shown on that PC: Advanced, PCs that sign"), "sub")
        self.note.setTextFormat(Qt.PlainText)       # names come from the library: shown as written, never as HTML
        row.addWidget(self.code)
        row.addWidget(self.check_btn)
        row.addWidget(self.note, 1)
        inside.addLayout(row)
        box.addWidget(card)

        t = look.tokens()
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setSelectionMode(QTreeWidget.NoSelection)
        self.tree.setHeaderLabels(["PC", "System", "Results", "First and last", "Checked by"])
        self.tree.setStyleSheet(f"QTreeView::indicator {{ width: 14px; height: 14px; border: 1.5px solid {t['m']}; "
                                "border-radius: 4px; background: transparent; }"
                                f"QTreeView::indicator:checked {{ background: {t['a']}; border-color: {t['a']}; }}")
        self.rows = []
        for pc in found["pcs"]:
            item = QTreeWidgetItem([found["names"].get(pc["unit"]) or _name(pc["pc"], {}), _system(pc["pc"]),
                                    str(pc["results"]), days(pc["first"], pc["last"]), ""])
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
            item.setToolTip(0, item.text(0))
            item.setCheckState(0, Qt.Unchecked)
            self.tree.addTopLevelItem(item)
            self.rows.append((pc, item))
        for column, width in enumerate((228, 76, 60, 168)):
            self.tree.setColumnWidth(column, width)
        self.tree.setFixedHeight(40 + 31 * min(max(n, 2), 12))
        box.addWidget(self.tree)
        box.addWidget(look.mark(QLabel("A PC left without a tick is not asked about again. It stays in Advanced, PCs "
                                       "that sign."), "sub"))
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.later = QPushButton("Later")
        self.later.clicked.connect(self.reject)
        self.go = look.mark(QPushButton(), "amber")
        self.go.clicked.connect(self.approve)
        for b in (self.later, self.go):
            b.setAutoDefault(False)
            buttons.addWidget(b)
        box.addLayout(buttons)
        self.proof = {}
        self.prove()
        self.tree.itemChanged.connect(lambda item, column: column == 0 and self.show_rows())

    def prove(self):
        """Ticks each PC that is proven now and was not before; a tick the owner took away stays away."""
        approved = {c for codes in self.known.values() for c in codes} - set(approvals.by_hand(self.data_dir))
        for pc, item in self.rows:
            how = ("typed",) if pc["code"] in self.typed else approvals.voucher(pc, self.found["lists"],
                                                                                 approved | self.typed)
            if how and pc["code"] not in self.proof:
                item.setCheckState(0, Qt.Checked)
            if how:
                self.proof[pc["code"]] = how
        self.show_rows()

    def show_rows(self):
        t = look.tokens()
        self.tree.blockSignals(True)
        for pc, item in self.rows:
            how, ticked = self.proof.get(pc["code"]), item.checkState(0) == Qt.Checked
            if how == ("typed",):
                text, tone = "You, by its code", "ok"
            elif how:
                by = self.found["names"].get(self.found["codes"].get(how[0])) or "A PC you approved"
                text, tone = (f"{by}, ticked without a code", "m") if how[1] else (by, "ok")
            elif ticked:
                text, tone = "You, without a code", "m"
            elif self.known.get(pc["unit"]):
                text, tone = "Its key changed: type its code", "r"
            elif self.proof:
                text, tone = "Nobody yet: type its code", "r"
            else:
                text, tone = "Nobody yet", "m"
            item.setText(4, text)
            item.setToolTip(4, text)
            item.setForeground(4, QBrush(QColor(t[tone])))
        self.tree.blockSignals(False)
        n = len(self.ticked())
        self.go.setText(f"Approve selected ({n})")
        self.go.setEnabled(n > 0)

    def ticked(self) -> list:
        return [pc for pc, item in self.rows if item.checkState(0) == Qt.Checked]

    def check(self):
        text = approvals.typed(self.code.text())
        codes = {approvals.short(c): c for c in self.found["codes"]}
        code, own = codes.get(text), signing.own_code(self.data_dir)
        if own and text == approvals.short(own):
            said, tone = "This is the code of this PC: type another one's", "bad"
        elif not code:
            said, tone = "No PC in the library has this code", "bad"
        else:
            said = f"Right: this is {self.found['names'].get(self.found['codes'][code]) or 'a PC of the library'}"
            tone = "installed"
            if code in approvals.by_hand(self.data_dir):
                approvals.proven(self.data_dir, code)
            self.typed.add(code)
            self.prove()
        self.note.setText(said)
        self.note.setProperty("look", "")
        self.note.setProperty("tone", tone)
        look.restyle(self.note)

    def approve(self):
        pcs = self.ticked()
        if not pcs:
            return
        hand = [pc["code"] for pc in pcs if self.proof.get(pc["code"], (None, True))[-1] is True]
        approvals.approve(self.data_dir, pcs, hand, [pc["code"] for pc, _ in self.rows if pc not in pcs])
        self.accept()
        if self.done_:
            self.done_()


def check_later(window, data_dir: Path, start: Callable = None, every: bool = False, done: Callable = None) -> None:
    """In the background (the NAS can be slow), then one window that does not block the app; none while a test runs."""
    start = start or (lambda fn: threading.Thread(target=fn, name="new-pcs", daemon=True).start())

    class Post(QObject):
        found = Signal(object)
    post = Post(window)
    window._new_pcs = post                  # kept alive until it answers

    def write():
        try:
            folder = sync.folder_setting(data_dir)
            if folder is not None and folder.is_dir():
                approvals.publish(folder, data_dir)
        except OSError as e:                # tried again at the next start
            logger.info("Results library: this PC's list of approved PCs is not written yet: %s", e)

    def approved():
        start(write)
        if done:
            done()

    def say(found):
        from app.ui.run_tests import running
        if not found["pcs"] or running(window):
            return
        old = getattr(window, "_new_pc_box", None)
        if old is not None and old.isVisible():
            old.raise_()
            return
        from app.ui.same_device_box import one_at_a_time
        if one_at_a_time(window, ("_same_device_box",), lambda: say(found)):
            return
        window._new_pc_box = ApprovePCs(window, data_dir, found, approved)
        window._new_pc_box.show()
    post.found.connect(say)

    def work():
        try:
            post.found.emit(waiting(data_dir, every=every))
        except Exception as e:              # the library is not right: its own page says so
            logger.info("Results library: new PCs not looked for: %s", e)
    start(work)
