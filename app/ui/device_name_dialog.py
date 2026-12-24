"""The window that asks once, on every device, for its name on the reports (owner 2026-12-24), and again from Advanced.
It never blocks the app: a test can start, here or from the phone, while it is open."""

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QLineEdit, QVBoxLayout

from app import device_name, notify
from app.library import sync
from app.paths import load_settings, save_setting

logger = logging.getLogger(__name__)


def _own(window):
    """The owner's name on this device, "" when the found one is used, None when never asked."""
    value = load_settings(window.frame_panel.data_dir)[0].get(device_name.SETTING)
    return value if isinstance(value, str) else None


def _put(window, hw: dict) -> None:
    index = window.frame_panel.data_dir / sync.INDEX
    hw[device_name.KEY] = device_name.resolve(hw, _own(window) or "", index)
    notify.device = hw[device_name.KEY]


def at_start(window, profile) -> None:
    """The PC's parts were read: its name goes with them into every session; asked when it never was."""
    hw = getattr(profile, "hardware", None)
    if not isinstance(hw, dict):
        return
    try:
        _put(window, hw)
        if _own(window) is None:
            ask(window, hw)
    except Exception:                   # a name is never worth a failed start
        logger.exception("The device's name was not set")


def ask(window, hw=None) -> None:
    hw = hw or getattr(getattr(window, "environment_profile", None), "hardware", None)
    if not isinstance(hw, dict):
        window.status_label.setText("This device's parts are still being read: try again in a moment.")
        return
    open_now = getattr(window, "_device_name_box", None)
    if open_now is not None and open_now.isVisible():
        open_now.raise_()
        return
    window._device_name_box = box = NameDialog(window, hw)
    box.show()


class NameDialog(QDialog):
    def __init__(self, window, hw: dict):
        super().__init__(window)
        self.window_, self.hw = window, hw
        self.setWindowTitle("Device name on reports")
        self.setModal(False)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.found = device_name.found(hw, window.frame_panel.data_dir / sync.INDEX)
        col = QVBoxLayout(self)
        text = QLabel("This name goes on top of every report and in its file name. Change it if it is not right.")
        text.setWordWrap(True)
        col.addWidget(text)
        self.edit = QLineEdit(_own(window) or self.found)
        self.edit.setMaxLength(device_name.MAX)
        self.edit.selectAll()
        col.addWidget(self.edit)
        note = QLabel("You can change it later in Advanced. Reports already written stay as they are.")
        note.setWordWrap(True)
        col.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        col.addWidget(buttons)
        self.setMinimumWidth(440)

    def done(self, result: int) -> None:
        """Save keeps the name; closed without one, the found name is used and it is not asked again."""
        name = device_name.tidy(self.edit.text()) if result == QDialog.Accepted else None
        if name is not None or _own(self.window_) is None:
            try:
                save_setting(self.window_.frame_panel.data_dir, device_name.SETTING,
                             "" if name in (None, self.found) else name)
                _put(self.window_, self.hw)
            except (OSError, ValueError) as e:
                logger.exception("Could not keep the device's name")
                self.window_.status_label.setText(f"The device's name was not saved: {e}")
        page = getattr(self.window_, "advanced_page", None)
        if page is not None:
            page.fill()
        super().done(result)
