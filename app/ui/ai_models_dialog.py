""""AI models...": the fixed LM Studio models measured by llama-benchy (app/ai/model_set.py). The three built-in ones
stay; the owner adds any model + quantization (from what LM Studio has on disk, or typed as key@quant to download it
with the test's Install button) and removes their own again."""

from pathlib import Path
from typing import Callable, List, Optional, Tuple

from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QVBoxLayout,
)
from PySide6.QtCore import Qt, QTimer

from app.ai import model_set


class _OpensList(QLineEdit):
    """The model box's text field: a click while it is empty shows the models LM Studio has on this PC."""
    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        box = self.parent()
        if box.count() and not self.text():
            QTimer.singleShot(0, box.showPopup)


class AiModelsDialog(QDialog):
    def __init__(self, parent=None, data_dir: Optional[Path] = None,
                 on_disk: Optional[Callable[[], List[Tuple[str, str, str, str]]]] = None,
                 tell: Optional[Callable[[str], None]] = None):
        super().__init__(parent)
        self.tell = tell or (lambda text: QMessageBox.information(self, "AI models", text))
        self.setWindowTitle("AI models (llama-benchy, fixed settings)")
        self.data_dir = data_dir
        self.changed = False
        self.resize(640, 480)
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        # owner 2026-12-08: moved to Advanced and made simpler: what it is in one line, the list, one way to add
        head = QLabel("AI models")
        head.setStyleSheet("font-weight: bold; font-size: 16px;")
        layout.addWidget(head)
        intro = QLabel("Each model here is its own AI test on the Tests screen, run the same way every time, so its "
                       "results compare between PCs. A model you download in LM Studio is not added by itself: "
                       "add it here.")
        intro.setWordWrap(True)
        intro.setProperty("look", "sub")
        layout.addWidget(intro)
        self.list = QListWidget()
        self.list.currentItemChanged.connect(lambda *_: self._can_remove())
        layout.addWidget(self.list, 1)
        self.remove_btn = QPushButton("Remove")
        self.remove_btn.setProperty("look", "outline")
        self.remove_btn.clicked.connect(self.remove)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.remove_btn)
        layout.addLayout(row)
        add_head = QLabel("Add a model")
        add_head.setStyleSheet("font-weight: bold;")
        layout.addWidget(add_head)
        row = QHBoxLayout()
        self.choice = QComboBox()
        self.choice.setEditable(True)
        self.choice.setLineEdit(_OpensList(self.choice))     # a click in the empty box opens the list (2026-12-14)
        try:
            self.found = on_disk() if on_disk else model_set.on_disk(
                model_set.list_models(model_set.lmstudio.lms_path()))
        except Exception:
            self.found = []
        row.addWidget(self.choice, 1)
        self.add_btn = QPushButton("Add")
        self.add_btn.setProperty("look", "amber")
        self.add_btn.clicked.connect(self.add)
        row.addWidget(self.add_btn)
        layout.addLayout(row)
        hint = QLabel("Pick one LM Studio has on this PC. One that is not here yet: type its key and quantization, "
                      "e.g. qwen/qwen3.5-9b@Q4_K_M; its test then gets an Install button.")
        hint.setWordWrap(True)
        hint.setProperty("look", "sub")
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
        self.refresh()

    def refresh(self):
        self.list.clear()
        own = model_set.custom_models(self.data_dir)
        present = set()
        for test_id, (title, key, quant, size) in model_set.all_models(self.data_dir).items():
            mine = test_id in own and test_id not in model_set.MODELS
            present.add((key, quant))
            item = QListWidgetItem(" · ".join(x for x in (title or key, quant, size) if x)
                                   + ("" if mine else "   (built in)"))
            item.setData(Qt.UserRole, test_id if mine else None)
            self.list.addItem(item)
        self.choice.clear()
        for key, quant, title, size in self.found:
            if (key, quant) not in present:            # only what is not a test yet
                self.choice.addItem(" · ".join(x for x in (title or key, quant, size) if x), (key, quant, title, size))
        self.choice.setCurrentIndex(-1)
        self.choice.lineEdit().setPlaceholderText(
            "Choose a model LM Studio has on this PC" if self.choice.count() else
            "LM Studio has no other model on this PC: type a key@quantization")
        self._can_remove()

    def _can_remove(self):
        item = self.list.currentItem()
        self.remove_btn.setEnabled(bool(item and item.data(Qt.UserRole)))

    def selected_key(self) -> Tuple[str, str, str, str]:
        data = self.choice.currentData() if self.choice.currentIndex() >= 0 and \
            self.choice.currentText() == self.choice.itemText(self.choice.currentIndex()) else None
        if data:
            return data
        text = self.choice.currentText().strip().split()[0] if self.choice.currentText().strip() else ""
        key, _, quant = text.partition("@")
        return key, quant, "", ""

    def add(self) -> bool:
        key, quant, title, size = self.selected_key()
        try:
            model_set.add_model(key, quant, title, size, self.data_dir)
        except ValueError as e:
            self.tell(str(e))
            return False
        self.changed = True
        self.choice.setCurrentIndex(-1)
        self.choice.setEditText("")
        self.refresh()
        return True

    def remove(self) -> bool:
        item = self.list.currentItem()
        test_id = item.data(Qt.UserRole) if item else None
        if not test_id:
            self.tell("Pick one of your own models (the built-in ones stay).")
            return False
        self.changed = model_set.remove_model(test_id, self.data_dir) or self.changed
        self.refresh()
        return True
