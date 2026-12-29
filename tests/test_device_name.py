"""The device's name on its reports (owner 2026-12-24)."""

import json
import sqlite3
from types import SimpleNamespace

import pytest

from app import device_name as dn
from app.environment.hardware import _device
from app.report_set import write_report_set


def hw(maker, model, unit="aaaa1111", os_name="Windows 11 Pro", cpu="Intel(R) Core(TM) Ultra 9 275HX",
       gpu="NVIDIA GeForce RTX 5090 Laptop GPU"):
    return {"device": _device(maker, model, kind="laptop"), "unit_id": unit, "cpu": {"name": cpu},
            "gpus": [{"name": gpu, "vendor_id": "10de"}], "os": {"name": os_name}}


def index(tmp_path, names=(), units=()):
    path = tmp_path / "library_index.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE names (path TEXT, part_key TEXT, name TEXT, at TEXT)")
        db.execute("CREATE TABLE same (path TEXT, part_key TEXT, same_as TEXT, at TEXT)")
        db.execute("CREATE TABLE packages (package_id TEXT, unit_id TEXT, json TEXT)")
        db.executemany("INSERT INTO names VALUES (?, ?, ?, '')", names)
        db.executemany("INSERT INTO packages VALUES (?, ?, ?)",
                       [(str(n), u["unit_id"], json.dumps({"pc": u})) for n, u in enumerate(units)])
    db.close()
    return path


@pytest.mark.parametrize("maker, model, name", [
    ("GMKtec", "NucBoxG2 Plus", "GMKtec NucBoxG2 Plus"),
    ("Raspberry", "Raspberry Pi 5 Model B Rev 1.1", "Raspberry Pi 5 Model B"),
    ("Default string", "AMD BC-250", "AMD BC-250"),
    ("Radxa Computer Co., Ltd.", "Radxa Dragon Q8B", "Radxa Dragon Q8B"),
    ("Star Labs", "StarLite", "Star Labs StarLite"),
    ("CWL", "CWL", ""), ("Default string", "Default string", ""), (None, None, "")])
def test_firmware_name(maker, model, name):
    assert dn.firmware_name({"device": {"maker": maker, "model": model}}) == name


def test_which_name_comes_first(tmp_path):
    olares = hw("CWL", "CWL", "c502")
    assert dn.resolve(olares) == "Intel Core Ultra 9 275HX + NVIDIA GeForce RTX 50"[:dn.MAX].strip()
    path = index(tmp_path, [("a", "system:cwl:cwl:c502", "Olares -1"), ("b", "system:cwl:cwl:c502", "Olares One")])
    assert dn.resolve(olares, "", path) == "Olares One"            # the owner's newest name in the library
    assert dn.resolve(olares, "My laptop", path) == "My laptop"


def test_two_units_of_one_name(tmp_path):
    path = index(tmp_path, units=[hw("GEEKOM", "A5", "bbbb2222")])
    assert dn.resolve(hw("GEEKOM", "A5"), "", path) == "GEEKOM A5 (aaaa)"
    assert dn.resolve(hw("GEEKOM", "A5", "bbbb2222"), "", path) == "GEEKOM A5"          # its own results
    # one device with two systems: the report names the system
    assert dn.resolve(hw("GEEKOM", "A5", os_name="Fedora Linux 45"), "", path) == "GEEKOM A5"


def test_a_broken_index_costs_nothing(tmp_path):
    (tmp_path / "x.db").write_text("not a database", encoding="utf-8")
    assert dn.resolve(hw("GEEKOM", "A5"), "", tmp_path / "x.db") == "GEEKOM A5"


def export(names=("a",), kept="Olares One"):
    device = hw("CWL", "CWL")
    if kept:
        device[dn.KEY] = kept
    return {"session": {"id": 5, "created_at": "2026-12-24T12:05:28", "name": "x"},
            "manifest": {"environment": {"hardware": device, "os_name": {"value": "Windows 11 Pro"},
                                         "ram_gb": {"value": 95.4}}, "benchmarks": []},
            "runs": [{"id": n, "benchmark_name": name, "benchmark_type": "cpu", "status": "completed", "score": 10.0,
                      "unit": "pts", "run_index": 1, "is_warmup": False, "metrics": {}}
                     for n, name in enumerate(names)],
            "summaries": {name: {"stats": {"mean": 10.0}} for name in names}, "metric_summaries": {}, "earlier": []}


def test_one_report_and_its_file(tmp_path):
    path = write_report_set(export(), tmp_path)
    page = path.read_text(encoding="utf-8")
    assert path.name == "Olares One - a_2026-12-24_12-05-28.html"
    assert '<p class="devname">Olares One</p>' in page and "<title>Olares One - a - Session #5" in page
    assert "Intel Core Ultra 9 275HX · NVIDIA GeForce RTX 5090 Laptop GPU · 95 GB RAM · Windows 11 Pro" in page


def test_a_run_of_several(tmp_path):
    path = write_report_set(export(("a", "b")), tmp_path)
    assert path.parent.name == "2026-12-24_12-05-28 Olares One"
    assert sorted(p.name for p in path.parent.iterdir()) == [
        f"Olares One - {n}_2026-12-24_12-05-28.html" for n in ("Summary", "a", "b")]
    page = path.read_text(encoding="utf-8")
    assert '<p class="devname">Olares One</p>' in page and 'Olares One - a_2026-12-24_12-05-28.html"' in page


def test_the_phone_can_read_the_files():
    from app.report_set import file_name, run_folder
    from app.ui.remote_control import REPORT_NAME
    e = export(kept="W" * dn.MAX)
    assert REPORT_NAME.match(f"{run_folder(e, '.').name}/{file_name(e, 't' * 200, '2026-12-24_12-05-28')}")


def test_an_older_session_keeps_its_file_names(tmp_path):
    path = write_report_set(export(kept=None), tmp_path)
    assert path.name == "a_2026-12-24_12-05-28.html"
    assert "devname" in path.read_text(encoding="utf-8")


def test_a_name_is_escaped():
    e = export(kept="<b>x</b>")
    assert "<b>x" not in dn.header(e["manifest"]["environment"])


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def window(tmp_path):
    from PySide6.QtWidgets import QLabel, QWidget
    w = QWidget()
    w.frame_panel = SimpleNamespace(data_dir=tmp_path)
    w.status_label = QLabel()
    w.environment_profile = SimpleNamespace(hardware=hw("CWL", "CWL"))
    return w


def test_asked_once_and_kept(qapp, tmp_path):
    from app.paths import load_settings
    from app.ui import device_name_dialog as d
    w = window(tmp_path)
    d.at_start(w, w.environment_profile)
    assert w._device_name_box.isVisible() and not w._device_name_box.isModal()
    w._device_name_box.edit.setText("  Olares   One ")
    w._device_name_box.accept()
    assert load_settings(tmp_path)[0] == {dn.SETTING: "Olares One"}
    assert w.environment_profile.hardware[dn.KEY] == "Olares One"
    again = window(tmp_path)
    d.at_start(again, again.environment_profile)
    assert not hasattr(again, "_device_name_box") and again.environment_profile.hardware[dn.KEY] == "Olares One"


def test_closed_without_a_name_is_not_asked_again(qapp, tmp_path):
    from app.paths import load_settings
    from app.ui import device_name_dialog as d
    w = window(tmp_path)
    d.at_start(w, w.environment_profile)
    w._device_name_box.edit.setText("typed, then closed")
    w._device_name_box.close()
    assert load_settings(tmp_path)[0] == {dn.SETTING: ""}
    assert w.environment_profile.hardware[dn.KEY].startswith("Intel Core Ultra 9 275HX")


def test_closing_the_change_keeps_the_name(qapp, tmp_path):
    from app.paths import load_settings, save_setting
    from app.ui import device_name_dialog as d
    save_setting(tmp_path, dn.SETTING, "Olares One")
    w = window(tmp_path)
    d.ask(w)
    w._device_name_box.edit.setText("other")
    w._device_name_box.close()
    assert load_settings(tmp_path)[0] == {dn.SETTING: "Olares One"}


def test_battery_reports_name_the_laptop():
    from app import battery_report
    env = export()["manifest"]["environment"]
    page = battery_report.render_three([{"hours": 5.0, "started": "2026-12-24T10:00:00", "drain_per_hour": 20.0,
                                         "watts": None, "mode": "quick", "brightness": 50}] * 3, "Trusted",
                                       environment=env)
    assert '<p class="devname">Olares One</p>' in page and "<title>Olares One - Battery life" in page
