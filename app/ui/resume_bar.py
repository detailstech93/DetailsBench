"""The amber bar of the main window: a line of tests was cut short (crash, power cut, forced restart) and can go on."""

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton

BAR = ("QFrame#resumeBar { background: #fef3c7; border: 1px solid #f59e0b; border-radius: 6px; } "
       "QFrame#resumeBar QLabel { color: #78350f; font-weight: bold; }")


class ResumeBar(QFrame):
    def __init__(self, window):
        super().__init__(window)
        self.window_ = window
        self.setObjectName("resumeBar")
        self.setStyleSheet(BAR)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 10, 6)
        self.label = QLabel()
        self.label.setWordWrap(True)
        self.resume_btn = QPushButton("Resume...")
        self.resume_btn.clicked.connect(self._resume)
        row.addWidget(self.label, 1)
        row.addWidget(self.resume_btn)
        self.hide()

    def offer(self, runs: int):
        self.label.setText(f"A line of tests was cut short: {runs} run{'' if runs == 1 else 's'} left. "
                           "Starting other tests gives it up.")
        self.setVisible(runs > 0)

    def _resume(self):
        from app.ui.run_tests import resume_line
        if resume_line(self.window_):
            self.window_.show_page("tests")
