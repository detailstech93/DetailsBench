"""Pick the smart plug this PC is on (owner, 2026-10-27) and the thermometer of its room (2026-12-23), through Home
Assistant. Both are then read with every test's other readings (app/telemetry/home_assistant.py)."""

from pathlib import Path
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QVBoxLayout)

from app.paths import save_setting
from app.telemetry import home_assistant as ha

HELP = ("The power of the whole PC from a smart plug, and the temperature of the room, read through Home Assistant with "
        "every test. Pick one or both; any brand it shows works. In Home Assistant open your profile > Security > Long-lived access tokens > Create token, "
        "and paste it here. The app only reads; it never switches anything. The token stays on this PC only.")


class PlugDialog(QDialog):
    def __init__(self, data_dir: Path, parent=None, fetch: Callable = ha.sensors):
        super().__init__(parent)
        self.data_dir, self.fetch = Path(data_dir), fetch
        self.setWindowTitle("Home Assistant: smart plug and room temperature")
        url, token, self.entity = ha.settings(self.data_dir)
        self.room_entity = ha.settings(self.data_dir, ha.ROOM_KEY)[2]
        layout = QVBoxLayout(self)
        help_label = QLabel(HELP)
        help_label.setWordWrap(True)
        layout.addWidget(help_label)
        form = QFormLayout()
        self.url = QLineEdit(url)
        self.url.setPlaceholderText("http://homeassistant.local:8123")
        self.token = QLineEdit(token)
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("long-lived access token")
        self.plug, self.room = QComboBox(), QComboBox()
        form.addRow("Home Assistant address:", self.url)
        form.addRow("Token:", self.token)
        form.addRow("Plug this PC is on:", self.plug)
        form.addRow("Thermometer near this PC:", self.room)
        layout.addLayout(form)
        self.status = QLabel(f"Plug: {self.entity or 'not read'}\nRoom temperature: {self.room_entity or 'not read'}")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        row = QHBoxLayout()
        self.connect_btn = QPushButton("Connect / refresh readings")
        self.connect_btn.clicked.connect(self.load)
        self.save_btn = QPushButton("Save")
        self.save_btn.clicked.connect(self.save)
        self.off_btn = QPushButton("Read neither")
        self.off_btn.clicked.connect(self.turn_off)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        for b in (self.connect_btn, self.save_btn, self.off_btn):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(close)
        layout.addLayout(row)
        self.save_btn.setEnabled(False)

    def load(self) -> None:
        # shortcut: the read blocks this window for up to ha.TIMEOUT seconds; move to a thread if that annoys
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            plugs, rooms = self.fetch(self.url.text().strip(), self.token.text().strip())
        except Exception as e:
            self.status.setText(f"Home Assistant could not be read: {e}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        for box, saved, found, text in ((self.plug, self.entity, plugs, "{:.0f} W"),
                                        (self.room, self.room_entity, rooms, "{:.1f} °C")):
            chosen = box.currentData() if box.count() else saved
            box.clear()
            box.addItem("Not read", "")
            for entity, name, value in found:
                box.addItem(f"{name}: {'-' if value is None else text.format(value)}  ({entity})", entity)
            box.setCurrentIndex(max(0, box.findData(chosen)))
        self.status.setText(f"{len(plugs)} power and {len(rooms)} temperature sensors found.\n"
                            "The right plug draws about what this PC draws now; refresh under load to be sure.\n"
                            "The right thermometer is in this room, near the PC but not in its warm air.")
        self.save_btn.setEnabled(bool(plugs or rooms))

    def save(self) -> None:
        for key, value in ((ha.URL_KEY, self.url.text().strip()), (ha.TOKEN_KEY, self.token.text().strip()),
                           (ha.ENTITY_KEY, self.plug.currentData() or ""),
                           (ha.ROOM_KEY, self.room.currentData() or "")):
            save_setting(self.data_dir, key, value)
        self.accept()

    def turn_off(self) -> None:
        save_setting(self.data_dir, ha.ENTITY_KEY, "")
        save_setting(self.data_dir, ha.ROOM_KEY, "")
        self.accept()
