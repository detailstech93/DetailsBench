"""Where the notes about a run go: the owner's phone through Home Assistant or ntfy, or nowhere (app/notify.py)."""

import secrets
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QRadioButton, QVBoxLayout, QWidget)

from app import notify
from app.paths import save_setting
from app.telemetry import home_assistant as ha

HELP = ("A note on your phone when a test fails or is skipped, and when the run ends. It holds this device's name, the "
        "test's name and its score or the reason.")
HA_HELP = ("For phones with the Home Assistant app. Token: your profile in Home Assistant > Security > Long-lived access "
           "tokens. The address and token are the same as the smart plug's.")
NTFY_HELP = ("Install the ntfy app and subscribe to this topic. On ntfy.sh, anyone who knows the topic can read the notes: "
             "keep it hard to guess.")


def _label(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    return label


class NotifyDialog(QDialog):
    def __init__(self, data_dir: Path, parent=None):
        super().__init__(parent)
        self.data_dir = Path(data_dir)
        self.setWindowTitle("Phone notifications")
        self.setMinimumWidth(520)
        now = notify.settings()
        layout = QVBoxLayout(self)
        layout.addWidget(_label(HELP))
        self.off = QRadioButton("Off")
        self.by_ha = QRadioButton("Home Assistant")
        self.by_ntfy = QRadioButton("ntfy")
        for b in (self.off, self.by_ha, self.by_ntfy):
            layout.addWidget(b)
            b.toggled.connect(self._show)

        self.ha_box = QWidget()
        form = QFormLayout(self.ha_box)
        form.addRow(_label(HA_HELP))
        self.url = QLineEdit(now["ha_url"])
        self.url.setPlaceholderText("http://homeassistant.local:8123")
        self.token = QLineEdit(now["ha_token"])
        self.token.setEchoMode(QLineEdit.Password)
        self.token.setPlaceholderText("long-lived access token")
        self.phone = QComboBox()
        if now.get("phone"):
            self._add_phone(now["phone"])
        self.find_btn = QPushButton("Find phones")
        self.find_btn.clicked.connect(self.find)
        row = QHBoxLayout()
        row.addWidget(self.phone, 1)
        row.addWidget(self.find_btn)
        form.addRow("Address:", self.url)
        form.addRow("Token:", self.token)
        form.addRow("Phone:", row)
        layout.addWidget(self.ha_box)

        self.ntfy_box = QWidget()
        form = QFormLayout(self.ntfy_box)
        form.addRow(_label(NTFY_HELP))
        self.server = QLineEdit(now.get("server") or notify.NTFY)
        self.topic = QLineEdit(now.get("topic") or f"detailsbench-{secrets.token_hex(8)}")
        self.ntfy_token = QLineEdit(now.get("token") or "")
        self.ntfy_token.setEchoMode(QLineEdit.Password)
        self.ntfy_token.setPlaceholderText("only when your server asks for one")
        form.addRow("Server:", self.server)
        form.addRow("Topic:", self.topic)
        form.addRow("Token:", self.ntfy_token)
        layout.addWidget(self.ntfy_box)

        self.every = QCheckBox("A note for every test, with its score")
        self.every.setChecked(bool(now.get("every")))
        layout.addWidget(self.every)
        self.status = _label(f"The last note was not sent: {notify.last_problem}" if notify.last_problem else "")
        layout.addWidget(self.status)
        row = QHBoxLayout()
        self.try_btn = QPushButton("Send a test note")
        self.try_btn.clicked.connect(self.try_it)
        self.save_btn = QPushButton("Save")
        self.save_btn.clicked.connect(self.save)
        close = QPushButton("Close")
        close.clicked.connect(self.reject)
        row.addWidget(self.try_btn)
        row.addStretch(1)
        row.addWidget(self.save_btn)
        row.addWidget(close)
        layout.addLayout(row)
        {"ha": self.by_ha, "ntfy": self.by_ntfy}.get(now.get("way"), self.off).setChecked(True)
        self._show()

    def _add_phone(self, service: str) -> None:
        self.phone.addItem(service[len("mobile_app_"):].replace("_", " "), service)

    def _show(self) -> None:
        self.ha_box.setVisible(self.by_ha.isChecked())
        self.ntfy_box.setVisible(self.by_ntfy.isChecked())
        self.every.setVisible(not self.off.isChecked())
        self.try_btn.setVisible(not self.off.isChecked())
        self.adjustSize()

    def chosen(self) -> dict:
        return {"way": "ha" if self.by_ha.isChecked() else "ntfy" if self.by_ntfy.isChecked() else "",
                "phone": self.phone.currentData() or "", "server": self.server.text().strip(),
                "topic": self.topic.text().strip(), "token": self.ntfy_token.text().strip(),
                "every": self.every.isChecked()}

    def _asked(self, work, done) -> None:
        # shortcut: the request blocks this window for up to notify.TIMEOUT seconds; move to a thread if that annoys
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            text = done(work())
        except Exception as e:
            text = f"It did not work: {e}"
        finally:
            QApplication.restoreOverrideCursor()
        self.status.setText(text)

    def find(self) -> None:
        def show(found):
            before = self.phone.currentData()
            self.phone.clear()
            for service in found:
                self._add_phone(service)
            self.phone.setCurrentIndex(max(0, self.phone.findData(before)) if found else -1)
            return "Pick your phone, then send a test note." if found else "No phone with the Home Assistant app found."
        self._asked(lambda: notify.phones(self.url.text(), self.token.text()), show)

    def try_it(self) -> None:
        to = {**self.chosen(), "ha_url": self.url.text().strip(), "ha_token": self.token.text().strip()}
        self._asked(lambda: notify.send(to, f"{notify.device or 'DetailsBench'}: test note", "Notifications work."),
                    lambda _: "Sent. Look at your phone.")

    def save(self) -> None:
        own = self.chosen()
        url, token = self.url.text().strip(), self.token.text().strip()
        why = notify.missing({**own, "ha_url": url, "ha_token": token}) if own["way"] else None
        if why:
            self.status.setText(why)
            return
        save_setting(self.data_dir, notify.KEY, own)
        if own["way"] == "ha":
            save_setting(self.data_dir, ha.URL_KEY, url)
            save_setting(self.data_dir, ha.TOKEN_KEY, token)
        self.accept()
