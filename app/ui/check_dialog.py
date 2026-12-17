"""The PC is not ready for the run (owner 2026-12-14): after the 30 s rest check, only when something reads CHECK, a
simple window: a card per problem (what it is, what to do), the checks that were fine folded into one line, and
three buttons. The same question shows on the phone page (app/ui/remote_control.py)."""
from typing import Callable, List, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

AGAIN, RUN, CANCEL = "Check again", "Run anyway", "Cancel"
CHOICES = (AGAIN, RUN, CANCEL)
AMBER = "#d97706"
# owner 2026-12-17: nobody answers -> after 4 min it checks again; still CHECK and no answer 4 min later -> it runs
# (8 min in all), so a line never waits all night for someone at the PC
AUTO_SECONDS = 240


def auto_choice(timed_out_before: bool) -> str:
    """What the window answers by itself: Check again, or Run anyway when the last window was not answered too."""
    return RUN if timed_out_before else AGAIN


def problems(items: List[dict]) -> List[dict]:
    """The rest check's items that read CHECK: {name, what, fix}."""
    return [{"name": str(i.get("name") or ""), "what": str(i.get("value") or ""), "fix": str(i.get("advice") or "")}
            for i in items or [] if not i.get("ok", True)]


def title(found: List[dict]) -> str:
    return "1 thing to check before the run" if len(found) == 1 else f"{len(found)} things to check before the run"


def phone_text(found: List[dict], fine: int) -> str:
    """The phone's question: one short block per problem."""
    lines = []
    for p in found:
        lines.append(f"⚠ {p['name']}: {p['what']}" + (f"\n→ {p['fix']}" if p["fix"] else ""))
    lines.append(f"✓ {fine} other checks OK")
    return "\n\n".join(lines)


class CheckDialog(QDialog):
    """exec() -> its choice via .choice (AGAIN / RUN / CANCEL); answer(choice) closes it from the phone too."""

    def __init__(self, items: List[dict], parent=None, auto: Optional[str] = None, after: int = AUTO_SECONDS):
        super().__init__(parent)
        self.choice = CANCEL
        self.timed_out = False
        self.auto, self.left = auto, after
        self.items = list(items or [])
        found = problems(items)
        fine = len(items or []) - len(found)
        self.setWindowTitle("Before the run")
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        head = QLabel(title(found))
        head.setStyleSheet("font-size: 18px; font-weight: bold;")
        layout.addWidget(head)
        layout.addWidget(QLabel("The PC was measured at rest for 30 seconds. This can change the scores:"))
        for p in found:
            card = QFrame()
            card.setStyleSheet(f"QFrame {{ border-left: 4px solid {AMBER}; border-radius: 6px; "
                               "background: rgba(217,119,6,0.10); }} QLabel { border: none; background: none; }")
            box = QVBoxLayout(card)
            box.setContentsMargins(12, 8, 12, 8)
            name = QLabel(f'<span style="color:{AMBER}; font-size:16px">⚠</span> <b>{p["name"]}</b>')
            name.setTextFormat(Qt.RichText)
            box.addWidget(name)
            what = QLabel(p["what"])
            what.setWordWrap(True)
            box.addWidget(what)
            if p["fix"]:
                fix = QLabel(f"→ {p['fix']}")
                fix.setWordWrap(True)
                box.addWidget(fix)
            layout.addWidget(card)
        ok = QLabel(f'<span style="color:#16a34a">✓</span> {fine} other checks OK')
        ok.setTextFormat(Qt.RichText)
        layout.addWidget(ok)
        row = QHBoxLayout()
        row.addStretch(1)
        self.buttons = {}
        for text, tip in ((AGAIN, "Measure the PC at rest again (30 s), e.g. after closing a program"),
                          (RUN, "Start now; the report says what was found"), (CANCEL, "Nothing is run")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(lambda _=False, t=text: self.answer(t))
            row.addWidget(b)
            self.buttons[text] = b
        self.buttons[AGAIN].setDefault(True)
        self.auto_note = QLabel("")
        self.auto_note.setStyleSheet("color: gray;")
        layout.addWidget(self.auto_note)
        layout.addLayout(row)
        self.setMinimumWidth(520)
        self.timer = QTimer(self)
        if auto in (AGAIN, RUN):
            self.timer.timeout.connect(self.tick)
            self.timer.start(1000)
            self._show_left()

    def _show_left(self) -> None:
        self.auto_note.setText(f"No answer: {self.auto.lower()} in {self.left // 60}:{self.left % 60:02d}")

    def tick(self) -> None:
        self.left -= 1
        if self.left > 0:
            self._show_left()
            return
        self.timer.stop()
        self.timed_out = True
        self.answer(self.auto)

    def answer(self, choice: str) -> bool:
        if choice not in CHOICES:
            return False
        self.choice = choice
        self.timer.stop()
        self.done(1)
        return True


def ask(parent, items: List[dict], on_open: Optional[Callable[[CheckDialog], None]] = None,
        timed_out_before: bool = False):
    """Shows the window and waits: (choice, answered by itself). on_open(dialog): the panel keeps it, so the phone
    can answer."""
    dialog = CheckDialog(items, parent, auto=auto_choice(timed_out_before))
    if on_open is not None:
        on_open(dialog)
    dialog.exec()
    return dialog.choice, dialog.timed_out
