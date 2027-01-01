"""Sessions that are not in the library are said, and only the picked ones are added (owner 2027-01-01)."""

from types import SimpleNamespace

import pytest

from app.library import store, sync
from tests.test_library_store import HW, _library, export, run


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


class Db:
    """Session 7 is in the library; 8 and 9 never went there; 10 has no result to add."""
    def search_sessions(self, **_):
        return [{"id": n, "created_at": f"2026-10-{n + 14}T13:45:00"} for n in (10, 9, 8, 7)]

    get_sessions = search_sessions

    def get_session_manifest(self, sid):
        return {"environment": {"hardware": HW}}


def _export(db, sid, listed=None):
    runs = {9: [run("vkmark", "gpu", 900.0)], 10: [run("vray_benchmark", "cpu", None, status="failed")]}.get(sid)
    e = export(runs=runs)
    e["session"] = dict(e["session"], id=sid)
    return e


@pytest.fixture
def library(tmp_path, monkeypatch):
    import app.export
    monkeypatch.setattr(app.export, "build_session_export", _export)
    return _library(tmp_path)


def _sessions(lib):
    return sorted({p.parent.name for p in lib.glob("packages/*/*/*.json")})


def test_only_sessions_not_in_the_library_are_missing(library):
    data, lib = library
    assert [s["id"] for s in sync.missing(Db(), data)] == [9, 8]
    assert sync.missing(Db(), data)[0]["tests"] == ["vkmark"]
    sync.add_earlier(Db(), data, only=[9])
    assert _sessions(lib) == ["s7", "s9"] and [s["id"] for s in sync.missing(Db(), data)] == [8]


def test_one_that_waits_for_the_share_or_is_hidden_is_not_missing(library):
    from app.library.index import LibraryIndex
    data, lib = library
    away = lib.with_name("away")
    lib.rename(away)
    sync.add_earlier(Db(), data, only=[9])
    assert len(store.waiting(data / sync.OUTBOX)) == 1 and [s["id"] for s in sync.missing(Db(), data)] == [8]
    away.rename(lib)
    index = LibraryIndex(data / sync.INDEX)
    for pid in index.ids():
        store.write_event(lib, pid, "delete", "u", "x")
    index.refresh(lib)
    assert index.deleted() and [s["id"] for s in sync.missing(Db(), data)] == [8]


def test_advanced_says_how_many_are_missing_and_adds_the_ticked_ones(qapp, library):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QTabWidget
    from app.ui.advanced_page import AdvancedPage
    from app.ui.library_tab import LibraryTab
    data, lib = library
    idle = SimpleNamespace(is_running=lambda: False, data_dir=str(data))
    window = SimpleNamespace(db=Db(), automation_panel=idle, frame_panel=idle, edit_device_name=None,
                             choose_reports_folder=None)
    tab = LibraryTab(lambda: data, window=window, in_background=lambda fn: fn())
    page = AdvancedPage(window, QTabWidget(), tab)
    tab.count_missing()
    assert page.buttons["Failed to send"].isHidden()            # nothing waits: only Sessions is there
    assert page.values["Sessions"].text() == "2 sessions are not in the library"
    lib.rename(lib.with_name("away"))                               # the list opens without reading the share
    page.buttons["Sessions"].click()
    lib.with_name("away").rename(lib)
    box = tab.sessions_box
    assert [item.text(0) for _, item in box.rows] == ["#9", "#8"]   # as My runs writes it
    assert box.ticked() == [] and not box.go.isEnabled()            # nothing is added unless it is picked
    assert _sessions(lib) == ["s7"]
    box.rows[1][1].setCheckState(0, Qt.Checked)
    assert box.go.text() == "Add selected (1)"
    box.go.click()
    assert _sessions(lib) == ["s7", "s8"] and "added to the library" in tab.status.text()
    assert page.values["Sessions"].text() == "1 session is not in the library"
    page.buttons["Sessions"].click()
    tab.sessions_box.all.click()
    tab.sessions_box.go.click()
    assert page.values["Sessions"].text() == "Every session is in the library"
    later = []
    tab.in_background = later.append                # as in the app: the page is filled before the reading ends
    page.buttons["Sessions"].click()
    later.pop()()
    assert "Every session of this PC is in the library." in tab.status.text()


def test_nothing_is_counted_while_a_test_runs(qapp, library):
    from app.ui.library_tab import LibraryTab
    data, _ = library
    window = SimpleNamespace(db=Db(), automation_panel=SimpleNamespace(is_running=lambda: True))
    work = []
    LibraryTab(lambda: data, window=window, in_background=work.append).count_missing()
    assert work == []


def test_an_old_session_waits_until_this_pcs_parts_are_read(library, monkeypatch):
    """StarLite 2027-01-01: one that is in the library was counted as missing before the parts were read."""
    from tests.test_library_compare import OLD_ENV
    data, lib = library
    monkeypatch.setattr(Db, "get_session_manifest", lambda self, sid: {"environment": OLD_ENV})
    assert sync.missing(Db(), data) == []
    assert [s["id"] for s in sync.missing(Db(), data, this_pc=HW)] == [9, 8]


def test_the_list_opens_without_reading_the_library_and_what_waits_has_its_row(qapp, library, monkeypatch):
    """StarLite 2027-01-01: "I pressed Add, nothing opened": the library was read first, over half a minute."""
    from PySide6.QtWidgets import QTabWidget
    from app.library.index import LibraryIndex
    from app.ui.advanced_page import AdvancedPage
    from app.ui.library_tab import LibraryTab
    data, lib = library
    idle = SimpleNamespace(is_running=lambda: False, data_dir=str(data))
    window = SimpleNamespace(db=Db(), automation_panel=idle, frame_panel=idle, edit_device_name=None,
                             choose_reports_folder=None)
    tab = LibraryTab(lambda: data, window=window, in_background=lambda fn: fn())
    page = AdvancedPage(window, QTabWidget(), tab)
    read = []
    refresh = LibraryIndex.refresh
    monkeypatch.setattr(LibraryIndex, "refresh", lambda self, *a, **k: read.append(1) or refresh(self, *a, **k))
    page.buttons["Sessions"].click()
    assert len(tab.sessions_box.rows) == 2 and read == []
    tab.sessions_box.close()        # a window left open holds the folder bar back in the tests after this one
    lib.rename(lib.with_name("away"))
    tab.add_sessions([9])
    assert not page.buttons["Failed to send"].isHidden()
    assert page.values["Failed to send"].text() == "1 result did not reach the library"
    lib.with_name("away").rename(lib)
    page.buttons["Failed to send"].click()
    assert _sessions(lib) == ["s7", "s9"] and page.buttons["Failed to send"].isHidden()


def test_without_a_library_folder_the_row_says_so_and_its_button_chooses_one(qapp, library, monkeypatch):
    from PySide6.QtWidgets import QTabWidget
    from app.paths import save_setting
    from app.ui.advanced_page import AdvancedPage
    from app.ui.library_tab import LibraryTab
    data, lib = library
    save_setting(data, sync.FOLDER_KEY, "")
    sync.add_session(Db(), 9, data)
    idle = SimpleNamespace(is_running=lambda: False, data_dir=str(data))
    window = SimpleNamespace(db=Db(), automation_panel=idle, frame_panel=idle, edit_device_name=None,
                             choose_reports_folder=None)
    tab = LibraryTab(lambda: data, window=window, in_background=lambda fn: fn())
    tab.pick = lambda start: str(lib)
    page = AdvancedPage(window, QTabWidget(), tab)
    page.fill()
    button = page.buttons["Failed to send"]
    assert page.values["Failed to send"].text() == "1 result: no library folder"
    assert button.text() == "Choose folder..." and button.isEnabled() and not button.isHidden()
    with sync._sending:                                             # on its way now: nothing failed
        page.fill()
        assert button.isHidden()
    page.fill()
    from app.ui import same_device_box
    monkeypatch.setattr(same_device_box, "check_later", lambda window: None)
    button.click()
    assert _sessions(lib) == ["s7", "s9"] and button.isHidden()
