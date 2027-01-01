"""Advanced: the OpenCL driver of an AMD card, chosen by hand too (owner 2026-12-15)."""

from types import SimpleNamespace

from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QTabWidget

from app.paths import load_settings
from app.pro import opencl
from app.ui import advanced_page


def test_only_linux_with_an_amd_card_shows_it():
    assert not advanced_page.opencl_card_shown("win32", ["gfx1013"])
    assert not advanced_page.opencl_card_shown("linux", [])
    assert advanced_page.opencl_card_shown("linux", ["gfx1013"])


def test_the_choice_is_saved_and_shown(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(advanced_page, "opencl_card_shown", lambda: True)
    monkeypatch.setattr(opencl, "amd_targets", lambda nodes=None: ["gfx1013"])
    library = SimpleNamespace(auto=QCheckBox(), status=QLabel(), choose_folder=lambda: None, send=lambda: None,
                              counted=SimpleNamespace(connect=lambda slot: None),
                              sent=SimpleNamespace(connect=lambda slot: None), missing=None, count_missing=lambda: None,
                              add_earlier=lambda: None, refresh=lambda: None, data_dir=lambda: str(tmp_path))
    window = SimpleNamespace(edit_device_name=lambda: None, choose_reports_folder=lambda: None, edit_ai_models=lambda: None)
    monkeypatch.setattr(advanced_page.AdvancedPage, "fill", lambda self: self._fill_opencl(tmp_path))
    page = advanced_page.AdvancedPage(window, QTabWidget(), library)
    page.fill()
    assert page.opencl_box.currentData() == "auto" and "Now: Mesa Rusticl (gfx1013 is not on" in page.opencl_text.text()
    page._set_opencl("rocm")
    assert load_settings(tmp_path)[0][opencl.CHOICE_KEY] == "rocm"
    assert page.opencl_box.currentData() == "rocm" and page.opencl_text.text().startswith("Now: AMD ROCm (set in")
