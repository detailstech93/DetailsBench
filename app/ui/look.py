"""The approved look of the app (owner, plan 4.3, mockup_app_full.html): the mock-up's colours and shapes as one Qt
style sheet for the main window. Widgets ask for a look with a property, e.g. w.setProperty("look", "card").

Dark is the mock-up itself (Details Tech brand tokens); light uses the same shapes with light surfaces."""

from PySide6.QtWidgets import QApplication
from pathlib import Path

ARROW = (Path(__file__).with_name("arrow_down.svg")).as_posix()   # list boxes showed no arrow (2026-12-14)
ARROW_UP = (Path(__file__).with_name("arrow_up.svg")).as_posix()

DARK = {"g": "#0F1114", "c": "#1A1D22", "l": "#2A2F36", "p": "#F2F0EB", "m": "#9BA1A9", "a": "#FFA51F",
        "s": "#7FA7C9", "r": "#E5484D", "b": "#22262C", "ok": "#5BB974"}
LIGHT = {"g": "#F3F4F6", "c": "#FFFFFF", "l": "#D8DCE1", "p": "#1F2328", "m": "#6E7781", "a": "#FFA51F",
         "s": "#3E6E99", "r": "#C62828", "b": "#F6F8FA", "ok": "#2E7D32"}


def tokens() -> dict:
    """The colours of the look now showing (dark or light, from the app's palette)."""
    app = QApplication.instance()
    dark = app is None or app.palette().window().color().lightness() < 128
    return DARK if dark else LIGHT


def sheet(t: dict = None) -> str:
    t = t or tokens()
    return f"""
QMainWindow, QDialog, QWidget#central, QStackedWidget, QScrollArea, QScrollArea > QWidget > QWidget {{ background: {t['g']}; }}
QWidget {{ color: {t['p']}; font-size: 14px; }}
QDialog#shade {{ background: transparent; }}
QFrame#popup {{ border: 1px solid {t['m']}; }}
QFrame#popup QLabel {{ font-size: 15px; }}
QToolTip {{ background: {t['c']}; color: {t['p']}; border: 1px solid {t['l']}; }}
QFrame[look="card"], QWidget[look="card"] {{ background: {t['c']}; border: 1px solid {t['l']}; border-radius: 10px; }}
QFrame[look="card"] QLabel, QFrame[look="card"] QCheckBox {{ background: transparent; border: none; }}
QGroupBox[look="card"] {{ background: {t['c']}; border: 1px solid {t['l']}; border-radius: 10px; margin-top: 0;
                          padding: 14px 18px; }}
QFrame[look="card"][picked="true"] {{ border: 1px solid {t['p']}; }}
QFrame[look="tab"] {{ background: {t['c']}; border: 1px solid {t['l']}; border-radius: 10px; }}
QFrame[look="tab"][picked="true"] {{ border: 1px solid {t['a']}; border-bottom: 3px solid {t['a']}; }}
QFrame[look="tab"] QLabel {{ background: transparent; border: none; }}
QFrame[look="bar"] {{ background: {t['b']}; border: 1px solid {t['a']}; border-radius: 12px; }}
QFrame[look="bar"] QLabel {{ background: transparent; border: none; }}
QFrame[look="tile"] {{ background: {t['g']}; border: 1px solid {t['l']}; border-radius: 8px; }}
QFrame[look="tile"] QLabel {{ background: transparent; border: none; }}
QFrame[look="line"] {{ background: {t['l']}; border: none; max-height: 1px; min-height: 1px; }}
QLabel[look="sub"] {{ color: {t['m']}; }}
QLabel[look="h1"] {{ font-size: 24px; font-weight: bold; }}
QLabel[look="h2"] {{ color: {t['m']}; font-size: 13px; font-weight: bold; letter-spacing: 1px; }}
QLabel[look="big"] {{ font-size: 20px; font-weight: bold; }}
QLabel[look="chip"] {{ color: {t['m']}; border: 1px solid {t['l']}; border-radius: 10px; padding: 1px 9px;
                      font-size: 12px; }}
QFrame[look="card"] QLabel[look="chip"] {{ border: 1px solid {t['l']}; }}
QLabel[look="mono"] {{ font-family: 'IBM Plex Mono', Consolas, monospace; }}
QLabel[tone="ok"] {{ color: {t['s']}; }}
QLabel[tone="care"] {{ color: {t['a']}; }}
QLabel[tone="bad"] {{ color: {t['r']}; }}
QLabel[tone="me"] {{ color: {t['a']}; font-weight: bold; }}
QLabel[tone="installed"] {{ color: {t['ok']}; }}
QPushButton {{ background: {t['b']}; color: {t['p']}; border: 1px solid {t['l']}; border-radius: 6px;
               padding: 5px 12px; }}
QPushButton:hover {{ border-color: {t['m']}; }}
QPushButton:disabled {{ color: {t['m']}; }}
QPushButton[look="nav"] {{ background: transparent; border: none; color: {t['m']}; padding: 6px 16px; }}
QPushButton[look="nav"]:checked {{ background: {t['a']}; color: #111111; }}
QPushButton[look="nav"]:hover:!checked {{ color: {t['p']}; }}
QPushButton[look="amber"] {{ background: {t['a']}; color: #111111; border: none; font-size: 18px; font-weight: bold;
                             padding: 8px 22px; border-radius: 6px; }}
QPushButton[look="amber"]:disabled {{ background: {t['b']}; color: {t['m']}; }}
QPushButton[look="outline"] {{ background: transparent; color: {t['a']}; border: 1px solid {t['a']}; }}
QPushButton[look="link"] {{ background: transparent; color: {t['s']}; border: none; padding: 2px 4px; }}
QPushButton[look="link"]:hover {{ text-decoration: underline; }}
QPushButton[look="pill"] {{ background: {t['c']}; color: {t['p']}; border: 1px solid {t['l']}; border-radius: 13px;
                            padding: 4px 12px; }}
QPushButton[look="pill"]:checked {{ border-color: {t['p']}; background: {t['l']}; }}
QPushButton[look="seg"] {{ background: transparent; border: 1px solid {t['l']}; color: {t['m']};
                           padding: 3px 10px; font-size: 12px; border-radius: 11px; }}
QPushButton[look="seg"]:checked {{ background: {t['l']}; color: {t['p']}; }}
QPushButton[look="choice"] {{ background: transparent; border: 1px solid {t['l']}; color: {t['m']};
                              padding: 3px 10px; font-size: 12px; border-radius: 11px; }}
QPushButton[look="choice"]:checked {{ border-color: {t['a']}; color: {t['p']}; }}
QPushButton[look="small"] {{ padding: 2px 10px; font-size: 12px; }}
QCheckBox::indicator {{ width: 14px; height: 14px; border: 1.5px solid {t['m']}; border-radius: 4px;
                        background: transparent; }}
QCheckBox::indicator:checked {{ background: {t['a']}; border-color: {t['a']}; }}
QCheckBox::indicator:disabled {{ border-color: {t['l']}; }}
QComboBox, QLineEdit, QSpinBox {{ background: {t['b']}; color: {t['p']}; border: 1px solid {t['l']};
                                  border-radius: 6px; padding: 4px 10px; }}
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{ image: url("{ARROW}"); width: 10px; height: 6px; }}
QSpinBox::up-button, QSpinBox::down-button {{ border: none; width: 22px; }}
QSpinBox::up-button {{ subcontrol-origin: border; subcontrol-position: top right; }}
QSpinBox::down-button {{ subcontrol-origin: border; subcontrol-position: bottom right; }}
QSpinBox::up-arrow {{ image: url("{ARROW_UP}"); width: 10px; height: 6px; }}
QSpinBox::down-arrow {{ image: url("{ARROW}"); width: 10px; height: 6px; }}
QComboBox QAbstractItemView {{ background: {t['c']}; color: {t['p']}; border: 1px solid {t['l']};
                               selection-background-color: {t['l']}; }}
QTreeWidget, QTableWidget, QListWidget, QTextEdit {{ background: {t['c']}; border: 1px solid {t['l']};
                                                     border-radius: 8px; }}
QHeaderView::section {{ background: {t['b']}; color: {t['m']}; border: none; border-bottom: 1px solid {t['l']};
                        padding: 5px 8px; font-size: 12px; }}
QTreeView::item {{ padding: 4px 0; }}
QTreeView::item:selected {{ background: {t['l']}; color: {t['p']}; }}
QProgressBar {{ background: {t['g']}; border: none; border-radius: 5px; max-height: 10px; color: transparent; }}
QProgressBar::chunk {{ background: #2E9E4F; border-radius: 5px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: {t['l']}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; width: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; }}
QScrollBar::handle:horizontal {{ background: {t['l']}; border-radius: 5px; min-width: 30px; }}
"""


def mark(widget, look: str, **extra) -> object:
    """widget with its look (and other style properties) set; returned, for one-line building."""
    widget.setProperty("look", look)
    for key, value in extra.items():
        widget.setProperty(key, value)
    return widget


def restyle(widget) -> None:
    """A property changed (picked, tone): the style sheet is read again for it."""
    widget.style().unpolish(widget)
    widget.style().polish(widget)
