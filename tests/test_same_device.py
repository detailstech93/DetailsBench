"""A PC installed again stays one device (owner 2026-12-29)."""

from types import SimpleNamespace

import pytest

from app import device_name
from app.environment.hardware import _device
from app.library import package as pk
from app.library import same_device, store, sync, view
from app.library.index import LibraryIndex
from app.paths import load_settings, save_setting
from tests.test_library_store import HW, export, qapp  # noqa: F401

OLD, NEW, NEWER = "a" * 16, "b" * 16, "c" * 16
NAMED = dict(maker="GMKtec", model="NucBoxG2 Plus", board="GMKtec", board_maker="GMKtec")
NO_NAME = dict(maker="CWL", model="CWL", board="CWL", board_maker="CWL")
BUILD = dict(maker="Default string", model="AMD BC-250", board="AMD BC-250", board_maker="ASRock")


def hw(unit, device, kind="laptop", system="Windows 11", gpu="2c18"):
    d = {**_device(device["maker"], device["model"], kind=kind), **device}
    return {**HW, "unit_id": unit, "device": d, "os": {"name": system}, "gpus": [{**HW["gpus"][0], "device_id": gpu}]}


class Lib:
    def __init__(self, tmp_path):
        self.root, self.path = tmp_path, tmp_path / "nas"
        self.path.mkdir()
        store.open_library(self.path, create=True)
        self.data = self.pc("seen")

    def pc(self, name):
        data = self.root / name
        data.mkdir()
        save_setting(data, sync.FOLDER_KEY, str(self.path))
        return data

    def add(self, parts):
        data = self.pc(parts["unit_id"])
        store.to_outbox(data / sync.OUTBOX, pk.build_packages(export(hw=parts))[0])
        sync.send_waiting(data)

    @property
    def index(self):
        index = LibraryIndex(self.data / sync.INDEX)
        index.refresh(self.path)
        return index

    def devices(self):
        return {p["pc"]["system_key"] for p in self.index.results()}


@pytest.fixture
def lib(tmp_path):
    return Lib(tmp_path)


@pytest.mark.parametrize("device, kind, before", [(NAMED, "mini PC", 1), (NO_NAME, "laptop", 2), (BUILD, "desktop", 2)])
def test_one_device_after_the_answer_and_no_file_changed(lib, device, kind, before):
    old, new = hw(OLD, device, kind), hw(NEW, device, kind)
    lib.add(old)
    first = lib.devices()
    lib.add(new)
    assert len(lib.devices()) == before
    files = {f: f.read_bytes() for f in lib.path.glob("packages/*/*/*.json")}
    found = same_device.alike(new, lib.index)
    assert [(d["unit"], d["results"]) for d in found] == [(OLD, len(files) // 2)]
    same_device.join(lib.path, new, found[0])
    results = lib.index.results()
    assert lib.devices() == first and {view.unit_of(p) for p in results} == {OLD}
    assert {p["pc"]["unit_id"] for p in results} == {OLD, NEW}          # as written: the signature is that unit's
    assert files == {f: f.read_bytes() for f in lib.path.glob("packages/*/*/*.json")}
    assert same_device.alike(new, lib.index) == []                        # not asked again
    lib.add(hw(NEWER, device, kind))                                    # installed again once more
    found = same_device.alike(hw(NEWER, device, kind), lib.index)
    assert [d["unit"] for d in found] == [OLD]
    same_device.join(lib.path, hw(NEWER, device, kind), found[0])
    assert lib.devices() == first and {view.unit_of(p) for p in lib.index.results()} == {OLD}


def test_asked_before_the_first_result_too(lib):
    lib.add(hw(OLD, NO_NAME))
    assert [d["unit"] for d in same_device.alike(hw(NEW, NO_NAME), lib.index)] == [OLD]


@pytest.mark.parametrize("new, asked", [
    (hw(NEW, NO_NAME), True),
    (hw(NEW, NO_NAME, system="Ubuntu 26.04 LTS"), True),                # a device of its own there until it is joined
    (hw(NEW, {**NO_NAME, "board": "Other"}), False),
    (hw(NEW, NAMED), False), (hw(OLD, NO_NAME), False), (hw(None, NO_NAME), False)])
def test_which_pc_is_asked(lib, new, asked):
    lib.add(hw(OLD, NO_NAME))
    assert bool(same_device.alike(new, lib.index)) == asked
    assert same_device.alike(new, lib.index, [OLD]) == []     # the owner said it is another one


def test_a_build_with_another_card_and_a_named_device_on_linux_are_not_asked_about(lib):
    lib.add(hw(OLD, BUILD, "desktop"))
    assert same_device.alike(hw(NEW, BUILD, "desktop"), lib.index)
    assert not same_device.alike(hw(NEW, BUILD, "desktop", gpu="2684"), lib.index)
    lib.add(hw(NEWER, NAMED))
    assert not same_device.alike(hw(NEW, NAMED, system="Fedora Linux 45"), lib.index)


def test_the_name_on_the_reports(lib):
    for first, device, name in (("a", NAMED, "GMKtec NucBoxG2 Plus"), ("b", NO_NAME, "Olares One")):
        old, new = hw(first * 16, device), hw(first * 15 + "f", device)
        lib.add(old)
        if device is NO_NAME:
            store.write_name(lib.path, "system:cwl:cwl:" + old["unit_id"], name, "x")
        index = lib.index
        assert device_name.resolve(new, "", index.path) != name
        same_device.join(lib.path, new, same_device.alike(new, index)[0])
        assert device_name.resolve(new, "", lib.index.path) == name


def test_a_record_taken_back_parts_them_again(lib):
    lib.add(hw(OLD, NO_NAME))
    lib.add(hw(NEW, NO_NAME))
    same_device.join(lib.path, hw(NEW, NO_NAME), same_device.alike(hw(NEW, NO_NAME), lib.index)[0])
    assert len(lib.devices()) == 1
    same_device.take_back(lib.path, hw(NEW, NO_NAME), lib.index.same())
    assert len(lib.devices()) == 2 and not any(lib.index.same().values())
    assert [d["unit"] for d in same_device.alike(hw(NEW, NO_NAME), lib.index)] == [OLD]     # asked again


@pytest.fixture
def window(qapp, monkeypatch, lib):     # noqa: F811
    from PySide6.QtWidgets import QLabel, QWidget
    from app.ui import run_tests
    monkeypatch.setattr(run_tests, "running", lambda w: w.busy)
    lib.add(hw(OLD, NO_NAME))
    w = QWidget()
    w.busy, w.status_label, w.refreshed = False, QLabel(), []
    w.frame_panel = SimpleNamespace(data_dir=lib.pc("new"))
    w.environment_profile = SimpleNamespace(hardware=hw(NEW, NO_NAME))
    w.results_library_tab = SimpleNamespace(refresh=lambda: w.refreshed.append(1))
    return w


def opened(window, **how):
    from app.ui import same_device_box
    window._same_device_box = None
    same_device_box.check_later(window, start=lambda fn: fn(), **how)
    return window._same_device_box


def test_the_question(window, lib):
    window.busy = True
    assert opened(window) is None                                       # never over a running test
    window.busy = False
    box = opened(window)
    assert not box.isModal() and box.yes.isEnabled() and "24 Oct 2026" in box.choices[0][1].text()
    box.later.click()
    assert not list(lib.path.glob("same/*"))
    assert opened(window, start_only=True) is None                      # a rescan does not ask again
    opened(window).yes.click()
    assert len(list(lib.path.glob("same/*.json"))) == 2 and window.refreshed == [1]
    assert opened(window) is None
    lib.add(hw(NEW, NO_NAME))
    assert len(lib.devices()) == 1


def test_another_device_is_kept_on_this_pc_only(window, lib):
    opened(window).no.click()
    assert load_settings(window.frame_panel.data_dir)[0][same_device.OTHER] == [OLD]
    assert opened(window) is None and not list(lib.path.glob("same/*"))


def test_two_like_it_none_chosen_and_a_library_gone_says_so(window, lib):
    lib.add(hw(NEWER, NO_NAME))
    box = opened(window)
    assert len(box.choices) == 2 and not box.yes.isEnabled()
    box.choices[1][1].setChecked(True)
    assert box.yes.isEnabled()
    lib.path.rename(lib.root / "away")
    box.yes.click()
    assert window.status_label.text().startswith("Not saved") and not window.refreshed


@pytest.mark.parametrize("button, said", [("yes", "Yes"), ("no", "No")])
def test_an_answer_pressed_by_mistake_is_given_again(window, lib, button, said):
    from app.ui import same_device_box
    lib.add(hw(NEW, NO_NAME))
    assert same_device_box.answer(window) == ""                         # nothing to take back: no row in Advanced
    getattr(opened(window), button).click()
    assert same_device_box.answer(window).startswith(said + ":")
    assert len(lib.devices()) == (1 if button == "yes" else 2)
    now = lambda fn: fn()
    window.busy, window._same_device_box = True, None
    same_device_box.again(window, start=now)
    assert same_device_box.answer(window) and window._same_device_box is None       # not during a test
    window.busy = False
    same_device_box.again(window, start=now)
    assert same_device_box.answer(window) == "" and len(lib.devices()) == 2
    box = window._same_device_box
    assert box.isVisible()
    (box.no if button == "yes" else box.yes).click()                    # the right one this time
    assert len(lib.devices()) == (2 if button == "yes" else 1)


def test_an_answer_stays_when_the_library_cannot_be_reached(window, lib):
    from app.ui import same_device_box
    opened(window).yes.click()
    lib.path.rename(lib.root / "away")
    same_device_box.again(window, start=lambda fn: fn())
    assert window.status_label.text().startswith("Not changed") and same_device_box.answer(window)


def test_one_question_after_the_other(window):
    from PySide6.QtWidgets import QDialog
    window._new_pc_box = other = QDialog(window)
    window.show()
    other.show()
    assert opened(window) is None
    other.close()
    assert window._same_device_box.isVisible()
    window.close()


def test_a_library_folder_just_chosen_is_looked_at_and_a_plain_refresh_is_not(qapp, tmp_path, monkeypatch):  # noqa: F811
    from app.ui import same_device_box
    from app.ui.library_tab import LibraryTab
    asked = []
    monkeypatch.setattr(same_device_box, "check_later", asked.append)
    nas = tmp_path / "nas"
    nas.mkdir()
    main = SimpleNamespace()
    tab = LibraryTab(lambda: tmp_path, window=main, pick=lambda start: str(nas), in_background=lambda fn: fn())
    tab.choose_folder()
    tab.send()
    assert asked == [main]


def test_advanced_shows_the_answer_only_when_there_is_one(qapp, tmp_path, monkeypatch):     # noqa: F811
    from unittest.mock import patch
    from app.database import Database
    from app.ui import same_device_box
    from app.ui.main_window import MainWindow
    with patch.object(MainWindow, "start_scan", lambda self: None):
        w = MainWindow(Database(str(tmp_path / "w.db")), {})
    page, said, pressed = w.advanced_page, [""], []
    monkeypatch.setattr(same_device_box, "answer", lambda window: said[0])
    monkeypatch.setattr(same_device_box, "again", pressed.append)
    page.fill()
    assert all(x.isHidden() for x in page.same_row) and not page.values["Devices"].isHidden()
    said[0] = "No: another"
    page.fill()
    assert not any(x.isHidden() for x in page.same_row) and page.values["Same device"].text() == "No: another"
    page.same_row[-1].setEnabled(True)
    page.same_row[-1].click()
    assert pressed == [w]
    w.close()
