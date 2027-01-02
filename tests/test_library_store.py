"""Results library: packages, outbox, library folder, index, delete and restore (app/library), in tmp folders."""

import json
from datetime import datetime

import pytest

from app.library import package as pk
from app.library import store, sync
from app.library.index import LibraryIndex

@pytest.fixture(scope="module")
def qapp():
    import sys
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


HW = {"unit_id": "0123456789abcdef",
      "device": {"maker": "Dell Inc.", "model": "XPS 15", "kind": "laptop", "placeholder": False, "bios": "1.2"},
      "cpu": {"name": "Intel(R) Core(TM) Ultra 9 275HX", "cores": 24, "threads": 24},
      "gpus": [{"name": "NVIDIA GeForce RTX 5090 Laptop GPU", "vendor_id": "10de", "device_id": "2c18",
                "vram_mb": 24463, "driver": "617.42", "power_limit_w": 175.0}],
      "ram": {"total_gb": 96.0, "modules": []},
      "drives": [{"model": "FORESEE", "size_gb": 2048, "firmware": "X", "holds_app_data": True}],
      "os": {"name": "Windows 11", "build": "26300"}}


def run(name, kind, score, warm=False, status="completed", unit="points", note=None):
    return {"benchmark_name": name, "benchmark_type": kind, "score": score, "is_warmup": warm, "status": status,
            "is_test": False, "unit": unit, "benchmark_version": "5.2.0", "timestamp": "2026-10-24 12:00", "note": note}


def export(hw=HW, runs=None, is_test=False, summaries=None):
    runs = runs if runs is not None else [run("blender_benchmark", "cpu", 99.0, warm=True),
                                          run("blender_benchmark", "cpu", 100.0), run("blender_benchmark", "cpu", 102.0),
                                          run("stress_cpu", "stress", 1.0), run("cyberpunk2077_builtin_benchmark", "game", 90.0),
                                          run("vray_benchmark", "cpu", None, status="failed")]
    from app.stats import summarize_runs
    names = {r["benchmark_name"] for r in runs}
    return {"app": {"version": "0.1.3"}, "session": {"id": 7, "name": "Automated", "created_at": "2026-10-24T12:00:00", "is_test": is_test},
            "manifest": {"environment": {"hardware": hw, "is_wsl": {"value": False}},
                         "benchmarks": [{"name": "blender_benchmark", "version": "5.2.0"}], "run_settings": {}},
            "runs": runs,
            "summaries": summaries or {n: summarize_runs([r for r in runs if r["benchmark_name"] == n]) for n in names},
            "metric_summaries": {"blender_benchmark": {"monster": {"mean": 50.0}}}}


def test_one_package_per_finished_test():
    pkgs, left = pk.build_packages(export(), now="2026-10-24T12:00:00")
    assert [p["test"]["id"] for p in pkgs] == ["blender_benchmark", "stress_cpu"]
    assert pkgs[1]["attribution"]["kind"] == "stress" and not pkgs[1]["attribution"]["ranked"]
    p = pkgs[0]
    assert p["package_id"] == "0123456789abcdef_s7_blender_benchmark"
    assert p["result"]["scores"] == [100.0, 102.0] and p["result"]["mean"] == 101.0          # warm-up left out
    assert p["result"]["runs"] == 2 and p["result"]["accuracy"].startswith("average of 2 (+/-1.4%)")
    assert p["attribution"]["part"] == "cpu" and p["result"]["metrics"] == {"monster": {"mean": 50.0}}
    assert pk.check(p) is None
    why = dict(left)
    assert "before its numbers were checked" in why["cyberpunk2077_builtin_benchmark"] and "stress_cpu" not in why
    assert why["vray_benchmark"] == "no measured run"            # a failure is never a score


def test_no_package_without_the_parts_or_for_a_test_session():
    assert pk.build_packages(export(hw={}))[0] == []
    assert "before 0.1.3" in pk.build_packages(export(hw={}))[1][0][1]
    assert pk.build_packages(export(is_test=True))[0] == []


def test_accuracy_labels():
    assert pk.accuracy(1, None) == "1 run (low confidence)" and pk.accuracy(5, 0.42) == "average of 5 (+/-0.4%)"


def test_a_changed_or_newer_package_is_refused():
    p = pk.build_packages(export())[0][0]
    assert "changed" in pk.check(dict(p, result=dict(p["result"], mean=1)))
    added = dict(p, format_version=pk.FORMAT_VERSION + 1, a_new_field={"x": 1})     # a newer app added fields
    added["hash"] = pk.content_hash(added)
    assert pk.check(added) is None                                                  # still read here
    changed = dict(p, readable_by=pk.READABLE_BY + 1)                               # a field changed its meaning
    changed["hash"] = pk.content_hash(changed)
    assert "newer app" in pk.check(changed)


def test_library_folder(tmp_path):
    with pytest.raises(store.LibraryError, match="not a results library"):
        store.open_library(tmp_path)
    assert store.open_library(tmp_path, create=True) == tmp_path
    assert json.loads((tmp_path / "library.json").read_text())["format_version"] == store.LIBRARY_VERSION
    with pytest.raises(store.LibraryError, match="cannot be reached"):
        store.open_library(tmp_path / "nas-offline")
    (tmp_path / "library.json").write_text(json.dumps({"format": store.LIBRARY_FORMAT, "format_version": 99}))
    with pytest.raises(store.LibraryError, match="newer"):
        store.open_library(tmp_path)


def test_a_share_that_refuses_a_rename_for_a_moment(tmp_path, monkeypatch):
    """GNOME's share mount says "File exists" while another PC reads the old file (GMKtec s17, 2026-12-26)."""
    from app.library import files
    real, refused = files.os.replace, []

    def replace(tmp, path):
        if len(refused) < 2 and "lib" in str(path):
            refused.append(FileExistsError(17, "File exists") if refused else PermissionError(13, "Access is denied"))
            raise refused[-1]
        real(tmp, path)
    lib = tmp_path / "lib"
    lib.mkdir()
    store.open_library(lib, create=True)
    store.to_outbox(tmp_path / "outbox", pk.build_packages(export())[0][:1])
    monkeypatch.setattr(files.os, "replace", replace)
    monkeypatch.setattr(files.time, "sleep", lambda s: None)
    assert store.send(tmp_path / "outbox", lib) == (1, []) and len(refused) == 2
    assert not list(lib.rglob("*.part"))
    monkeypatch.setattr(files, "TRIES", 1)                     # it keeps refusing: said, never lost
    refused.clear()
    with pytest.raises(PermissionError):
        files.put(tmp_path / "a", lib / "b")


def test_outbox_then_library_then_index(tmp_path):
    outbox, lib = tmp_path / "outbox", tmp_path / "lib"
    lib.mkdir()
    pkgs = pk.build_packages(export())[0][:1]       # the Blender package
    assert store.to_outbox(outbox, pkgs) == 1 and store.to_outbox(outbox, pkgs) == 0      # written once
    with pytest.raises(store.LibraryError):                    # no library there yet: everything stays waiting
        store.send(outbox, lib)
    assert len(store.waiting(outbox)) == 1
    store.open_library(lib, create=True)
    assert store.send(outbox, lib) == (1, []) and store.waiting(outbox) == []
    path = lib / "packages" / "0123456789abcdef" / "s7" / "blender_benchmark.json"
    assert pk.check(json.loads(path.read_text(encoding="utf-8"))) is None
    assert not list(lib.rglob("*.part"))
    index = LibraryIndex(tmp_path / "index.db")
    assert index.refresh(lib)["added"] == 1 and index.refresh(lib)["added"] == 0         # only new files
    assert [r["package_id"] for r in index.results(part="cpu")] == [pkgs[0]["package_id"]]


def test_a_test_already_in_the_library_stays_as_it_is_there(tmp_path):
    (tmp_path / "lib").mkdir()
    outbox, lib = tmp_path / "outbox", store.open_library(tmp_path / "lib", create=True)
    pkgs = pk.build_packages(export())[0][:1]       # the Blender package
    store.to_outbox(outbox, pkgs)
    same = dict(pkgs[0], created_at="earlier")      # the same test of the same session, packaged before
    same["hash"] = pk.content_hash(same)
    dest = lib / store.relative_path(same)
    dest.parent.mkdir(parents=True)
    dest.write_text(json.dumps(same), encoding="utf-8")
    assert store.send(outbox, lib) == (0, []) and store.waiting(outbox) == []
    assert json.loads(dest.read_text(encoding="utf-8"))["created_at"] == "earlier"


def test_a_different_file_of_the_same_name_is_not_overwritten(tmp_path):
    (tmp_path / "lib").mkdir()
    outbox, lib = tmp_path / "outbox", store.open_library(tmp_path / "lib", create=True)
    pkgs = pk.build_packages(export())[0][:1]
    store.to_outbox(outbox, pkgs)
    other = dict(pkgs[0], package_id="someone-else", created_at="another")
    other["hash"] = pk.content_hash(other)
    dest = lib / store.relative_path(other)
    dest.parent.mkdir(parents=True)
    dest.write_text(json.dumps(other), encoding="utf-8")
    sent, problems = store.send(outbox, lib)
    assert sent == 0 and "another file" in problems[0] and len(store.waiting(outbox)) == 1
    assert json.loads(dest.read_text(encoding="utf-8"))["created_at"] == "another"


def test_delete_and_restore_never_erase(tmp_path):
    lib = tmp_path / "lib"
    lib.mkdir()
    store.open_library(lib, create=True)
    pkgs = pk.build_packages(export())[0][:1]       # the Blender package
    store.to_outbox(tmp_path / "o", pkgs)
    store.send(tmp_path / "o", lib)
    index = LibraryIndex(tmp_path / "i.db")
    pid = pkgs[0]["package_id"]
    store.write_event(lib, pid, "delete", "c502", "retest after a driver update", now=datetime(2026, 10, 24, 12))
    index.refresh(lib)
    assert index.results() == [] and index.results(include_deleted=True)[0]["deleted"]["reason"].startswith("retest")
    store.write_event(lib, pid, "restore", "c502", now=datetime(2026, 10, 24, 13))
    index.refresh(lib)
    assert [r["package_id"] for r in index.results()] == [pid]
    assert len(list((lib / "packages").rglob("*.json"))) == 1                 # the package itself never went
    assert index.rebuild(lib)["added"] == 1 and index.results()[0]["deleted"] is None


def test_add_session_waits_without_a_folder_then_goes(tmp_path, monkeypatch):
    import app.export
    monkeypatch.setattr(app.export, "build_session_export", lambda db, sid: export())
    data = tmp_path / "data"
    data.mkdir()
    text = sync.add_session(None, 7, data)
    assert "no results library folder" in text and len(store.waiting(data / sync.OUTBOX)) == 2   # Blender, stress
    from app.paths import save_setting
    lib = tmp_path / "nas"
    lib.mkdir()
    store.open_library(lib, create=True)
    save_setting(data, sync.FOLDER_KEY, str(lib))
    assert sync.send_waiting(data) == "2 result(s) added to the library."
    assert len(LibraryIndex(data / sync.INDEX).results()) == 2


def test_ai_run_read_from_the_session_folder(tmp_path):
    run_dir = tmp_path / "session_7_20261024" / "llama_benchy_r1"
    run_dir.mkdir(parents=True)
    (run_dir / "ai_run.json").write_text(json.dumps({"backend": "cuda12"}))
    read = sync.ai_run_reader(tmp_path, 7)
    assert read("llama_benchy") == {"backend": "cuda12"} and read("mlperf_client") is None
    assert sync.ai_run_reader(None, 7)("llama_benchy") is None


def test_library_tab(qapp, tmp_path):
    from app.ui.library_tab import LibraryTab
    lib = tmp_path / "nas"
    lib.mkdir()
    tab = LibraryTab(lambda: tmp_path, pick=lambda start: str(lib), in_background=lambda fn: fn())
    tab.refresh()
    assert "none chosen" in tab.folder_label.text() and tab.auto.isChecked()
    tab.choose_folder()
    assert str(lib) in tab.folder_label.text() and (lib / "library.json").is_file()
    tab.auto.setChecked(False)
    assert sync.auto_setting(tmp_path) is False


def test_the_library_is_read_away_from_the_window(qapp, tmp_path):
    """Owner 2026-12-12 (Fedora, NAS over SMB): choosing the folder froze the window for 30 s ("Not responding")."""
    from app.ui.library_tab import LibraryTab
    lib, later = tmp_path / "nas", []
    lib.mkdir()
    tab = LibraryTab(lambda: tmp_path, pick=lambda start: str(lib), in_background=later.append)
    tab.refresh()
    tab.choose_folder()
    assert "Reading the results library" in tab.status.text() and not tab.choose.isEnabled()
    tab.send()                              # a second press while it reads starts nothing
    assert len(later) == 1
    later[0]()                              # the read finishes
    assert "added to the library" in tab.status.text() and tab.choose.isEnabled() and tab.reload.isEnabled()


def _library(tmp_path):
    """A data folder with a chosen library holding the Blender and CPU stress packages of session 7."""
    from app.paths import save_setting
    data, lib = tmp_path / "data", tmp_path / "nas"
    data.mkdir()
    lib.mkdir()
    store.open_library(lib, create=True)
    save_setting(data, sync.FOLDER_KEY, str(lib))
    store.to_outbox(data / sync.OUTBOX, pk.build_packages(export())[0])
    sync.send_waiting(data)
    return data, lib


def test_names_newest_wins_and_empty_takes_it_back(tmp_path):
    data, lib = _library(tmp_path)
    index = LibraryIndex(data / sync.INDEX)
    store.write_name(lib, "system:x", "Living room mini PC", "u1", now=datetime(2026, 10, 24, 12))
    store.write_name(lib, "system:x", "Office mini PC", "u2", now=datetime(2026, 10, 24, 13))
    index.refresh(lib)
    assert index.names() == {"system:x": "Office mini PC"}
    store.write_name(lib, "system:x", "  ", "u1", now=datetime(2026, 10, 24, 14))
    index.refresh(lib)
    assert index.names() == {}


def test_view_parts_and_rows(tmp_path):
    from app.library import view
    data, _ = _library(tmp_path)
    results = LibraryIndex(data / sync.INDEX).results()
    grouped = view.parts(results, {})
    assert [p["name"] for p in grouped["cpu"]] == ["Intel Core Ultra 9 275HX"]
    assert grouped["cpu"][0]["results"] == 2 and grouped["gpu"] == []
    # the PC they ran on has a card too, though no device test ran on it (owner 2026-12-15, BC-250)
    assert [p["results"] for p in grouped["system"]] == [2]
    rows = view.rows(results, grouped["cpu"][0]["key"])
    blender = next(r for r in rows if not r["stress"])
    assert blender["result"] == "101 points" and blender["pc"] == "Dell Inc. XPS 15"
    assert "BIOS 1.2" in blender["software"]
    stress = next(r for r in rows if r["stress"])
    assert stress["result"].endswith("no load numbers")       # the made-up run has no telemetry
    named = view.parts(results, {grouped["cpu"][0]["key"]: "My CPU"})
    assert named["cpu"][0]["name"] == "My CPU"


def test_stress_text_reads_the_load_numbers():
    from app.library import view
    pkg = {"attribution": {"part": "system"}, "test": {"settings": {"stress_minutes": 5}},
           "result": {"metrics": {"cpu_stability": {"mean": 98.8}, "tel_cpu_package_power_avg": {"mean": 63.2},
                                  "tel_cpu_package_power_max": {"mean": 149.0},
                                  "tel_cpu_temperature_hottest_max": {"mean": 102.0},
                                  "gpu_stability": {"mean": 99.5}, "gpu_errors": {"mean": 2},
                                  "tel_gpu0_temperature_max": {"mean": 80.0}}}}
    assert view.stress_text(pkg) == ("5 min: CPU steadiness 98.8%, 63 W avg / 149 W max, 102 C max; "
                                     "GPU steadiness 99.5%, 2 errors, 80 C max")


def test_add_earlier_only_sessions_with_the_parts(tmp_path, monkeypatch):
    import app.export
    monkeypatch.setattr(app.export, "build_session_export", lambda db, sid: export())

    class Db:
        def get_sessions(self):
            return [{"id": 6}, {"id": 7}]

        def get_session_manifest(self, sid):
            return {"environment": {"hardware": HW}} if sid == 7 else {"environment": {}}
    data = tmp_path / "data"
    data.mkdir()
    text = sync.add_earlier(Db(), data)
    assert text.startswith("1 session(s) read.") and len(store.waiting(data / sync.OUTBOX)) == 2

    class Old(Db):
        def get_session_manifest(self, sid):
            return {}
    assert sync.add_earlier(Old(), tmp_path) == "No earlier session to add."


def _line(tab, pick):
    from PySide6.QtCore import Qt
    return next(tab.table.topLevelItem(i) for i in range(tab.table.topLevelItemCount())
                if tab.table.topLevelItem(i).data(0, Qt.UserRole) and pick(tab.table.topLevelItem(i).data(0, Qt.UserRole)))


def test_library_screen_delete_restore_and_name(qapp, tmp_path):
    from types import SimpleNamespace
    from app.ui.library_tab import LibraryTab
    data, lib = _library(tmp_path)
    answers = []
    window = SimpleNamespace(environment_profile=SimpleNamespace(hardware={"unit_id": "0123456789abcdef"}))
    tab = LibraryTab(lambda: data, window=window, ask_text=lambda *a: answers.pop(0))
    tab.refresh()
    cpu = tab.tree.topLevelItem(1)
    assert cpu.text(0) == "Processors" and cpu.text(1) == "2" and cpu.childCount() == 1
    tab.tree.setCurrentItem(cpu.child(0))
    assert tab.table.topLevelItemCount() == 2 and not tab.name_btn.isEnabled() and not tab.delete_btn.isEnabled()
    tab.table.setCurrentItem(_line(tab, lambda r: not r["stress"]))
    assert tab.delete_btn.isEnabled() and not tab.restore_btn.isEnabled()
    answers.append("retest after a driver update")
    tab.delete()
    assert tab.table.topLevelItemCount() == 1 and tab.tree.topLevelItem(1).child(0).text(1) == "1"
    assert "1 deleted result(s) hidden" in tab.part_title.text()
    assert len(list((lib / "events").glob("*.json"))) == 1 and len(list((lib / "packages").rglob("*.json"))) == 2
    tab.show_deleted.setChecked(True)
    assert tab.table.topLevelItemCount() == 2 and "(+1 deleted)" in tab.tree.topLevelItem(1).child(0).text(1)
    gone = _line(tab, lambda r: r["deleted"])
    assert "retest" in gone.text(8)
    tab.table.setCurrentItem(gone)
    tab.restore()
    tab.show_deleted.setChecked(False)
    assert tab.table.topLevelItemCount() == 2
    answers.append(None)                            # cancelled: nothing written
    tab.table.setCurrentItem(tab.table.topLevelItem(0))
    tab.delete()
    assert len(list((lib / "events").glob("*.json"))) == 2


def test_library_screen_names_a_device(qapp, tmp_path):
    from app.ui.library_tab import LibraryTab
    data, lib = _library(tmp_path)
    store.to_outbox(data / sync.OUTBOX, pk.build_packages(export(runs=[run("stress_cpu_gpu", "stress", 1.0)]))[0])
    sync.send_waiting(data)
    tab = LibraryTab(lambda: data, ask_text=lambda *a: "Test bench")
    tab.refresh()
    devices = tab.tree.topLevelItem(0)
    assert devices.text(0) == "Devices" and devices.child(0).text(0) == "Dell Inc. XPS 15"
    tab.tree.setCurrentItem(devices.child(0))
    assert tab.name_btn.isEnabled()
    tab.name_part()
    assert tab.tree.topLevelItem(0).child(0).text(0) == "Test bench" and tab.part_title.text() == "Test bench"


def test_a_run_cut_short_is_added_at_the_next_app_start(tmp_path, monkeypatch):
    """Owner, 2026-10-24: nothing lost when a run is cut short; packages built only from the whole run
    (a test packaged mid-run kept 2 of llama-benchy's 3 runs)."""
    from types import SimpleNamespace
    import threading
    import app.export
    monkeypatch.setattr(app.export, "build_session_export", lambda db, sid: export())
    monkeypatch.setattr(threading, "Thread", lambda target, **kw: SimpleNamespace(start=target))
    data, lib = _library(tmp_path)
    for f in (lib / "packages").rglob("*.json"):
        f.unlink()                                  # scratch library of this test only
    LibraryIndex(data / sync.INDEX).rebuild(lib)
    sync.mark_running(data, 7)
    sync.mark_running(data, 7)
    assert sync.cut_short(data) == [7] and store.waiting(data / sync.OUTBOX) == []      # nothing packaged yet
    window = SimpleNamespace(frame_panel=SimpleNamespace(data_dir=data), db=None,
                             automation_panel=SimpleNamespace(output_root=None))
    sync.send_at_start(window)                      # the app opens again
    assert sync.cut_short(data) == [] and len(LibraryIndex(data / sync.INDEX).results()) == 2
    sync.after_run(SimpleNamespace(frame_panel=window.frame_panel, automation_panel=window.automation_panel,
                                   db=None), 7)
    assert sync.cut_short(data) == []                # a run that ends removes its own marker too
    from app.paths import save_setting
    save_setting(data, sync.AUTO_KEY, False)        # the owner adds by hand: no marker
    sync.mark_running(data, 8)
    assert sync.cut_short(data) == []


def test_send_at_start_only_with_a_folder_and_something_waiting(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import threading
    data, lib = _library(tmp_path)
    calls, started = [], []
    monkeypatch.setattr(sync, "send_waiting", lambda d: calls.append(d) or "")
    monkeypatch.setattr(threading, "Thread", lambda target, **kw: SimpleNamespace(start=lambda: started.append(target())))
    window = SimpleNamespace(frame_panel=SimpleNamespace(data_dir=data), db=None,
                             automation_panel=SimpleNamespace(output_root=None))
    sync.send_at_start(window)                       # nothing waits: no thread
    assert started == []
    store.to_outbox(data / sync.OUTBOX, pk.build_packages(export(runs=[run("stress_gpu", "stress", 1.0)]))[0])
    sync.send_at_start(window)
    assert calls == [data] and len(started) == 1


def test_tested_on_shows_the_name_the_owner_gave_the_device(tmp_path):
    from app.library import view
    data, lib = _library(tmp_path)
    results = LibraryIndex(data / sync.INDEX).results()
    key = results[0]["pc"]["system_key"]
    assert key == "system:dell-inc-xps-15" or key.startswith("system:")
    cpu = results[0]["attribution"]["part_key"]
    assert {r["pc"] for r in view.rows(results, cpu, {key: "Olares -1"})} == {"Olares -1"}
    old = [dict(p, pc={k: v for k, v in p["pc"].items() if k != "system_key"}) for p in results]   # before 0.1.3's
    device = dict(old[0], attribution=dict(old[0]["attribution"], part="system", part_key=key))   # system_key
    assert {r["pc"] for r in view.rows(old + [device], cpu, {key: "Olares -1"})} == {"Olares -1"}
    assert {r["pc"] for r in view.rows(results, cpu, {})} == {"Dell Inc. XPS 15"}


def test_a_package_with_more_runs_replaces_the_one_that_missed_some(tmp_path):
    (tmp_path / "lib").mkdir()
    outbox, lib = tmp_path / "outbox", store.open_library(tmp_path / "lib", create=True)
    pkgs = pk.build_packages(export())[0][:1]               # Blender: 2 measured runs
    short = pk.build_packages(export(runs=[run("blender_benchmark", "cpu", 100.0)]))[0][0]
    store.to_outbox(outbox, [short])
    store.send(outbox, lib)
    index = LibraryIndex(tmp_path / "i.db")
    index.refresh(lib)
    assert index.results()[0]["result"]["runs"] == 1
    store.to_outbox(outbox, pkgs)
    assert store.send(outbox, lib) == (1, [])
    index.refresh(lib)
    assert [r["result"]["runs"] for r in index.results()] == [2]
    store.to_outbox(outbox, [short])                        # fewer runs never replace more
    assert store.send(outbox, lib) == (0, []) and store.waiting(outbox) == []


def test_a_test_run_in_several_sessions_is_one_line_that_opens_newest_first(qapp, tmp_path):
    """Owner, 2026-10-24: the same test in one line; open it to see every result by date."""
    from PySide6.QtCore import Qt
    from app.ui.library_tab import LibraryTab
    data, lib = _library(tmp_path)
    for sid, day in ((8, "2026-10-25 10:00"), (9, "2026-10-26 10:00")):
        e = export()
        e["session"] = dict(e["session"], id=sid, created_at=day)
        store.to_outbox(data / sync.OUTBOX, pk.build_packages(e)[0][:1])
    sync.send_waiting(data)
    tab = LibraryTab(lambda: data)
    tab.refresh()
    tab.tree.setCurrentItem(tab.tree.topLevelItem(1).child(0))
    lines = [tab.table.topLevelItem(i) for i in range(tab.table.topLevelItemCount())]
    blender = next(x for x in lines if x.childCount())
    assert len(lines) == 2 and blender.childCount() == 3 and "(3 results)" in blender.text(0)
    assert [blender.child(i).text(7) for i in range(3)] == ["2026-10-26 10:00", "2026-10-25 10:00", "2026-10-24 12:00"]
    assert blender.data(0, Qt.UserRole) is None and blender.child(0).data(0, Qt.UserRole)["result"] == "101 points"
    tab.table.setCurrentItem(blender)
    assert not tab.delete_btn.isEnabled()               # the test's line is not one result
    tab.table.setCurrentItem(blender.child(0))
    assert tab.delete_btn.isEnabled()


def test_an_info_row_shows_its_text():
    """Imported device notes (power, temperature, parts) have no number: their text is the result."""
    from app.library import view
    pkg = {"package_id": "x", "pc": {"unit_id": "imported-a", "device": {"maker": None, "model": "Orion O6"}},
           "session": {"id": "xlsx", "created_at": None}, "created_at": None,
           "test": {"id": "device_info", "name": "Device notes (imported)"},
           "attribution": {"part": "system", "part_key": "system:imported:orion-o6", "kind": "info", "flags": []},
           "result": {"mean": None, "text": "Power: 33.6 W max; Temperature: 68 C max"}}
    row = view.rows([pkg], "system:imported:orion-o6")[0]
    assert row["result"] == "Power: 33.6 W max; Temperature: 68 C max" and row["date"] == "" and row["pc"] == "Orion O6"


def test_an_imported_device_with_a_measured_devices_name_is_that_device():
    """Owner, 2026-11-15: the K10 was listed twice in the library, once with the video imports."""
    from app.library.index import same_devices
    systems = [("system:gmktec:nucbox-k10", "GMKtec NucBox K10"),
               ("system:imported:gmktec-nucbox-k10", "GMKtec NucBox K10"),
               ("system:imported:raspberry-pi5", "Raspberry Pi5"),
               ("system:a:x1", "Twin"), ("system:b:x2", "Twin"), ("system:imported:twin", "Twin")]
    # two measured devices of one name: which one is not known, so the imported one stays apart
    assert same_devices(systems) == {"system:imported:gmktec-nucbox-k10": "system:gmktec:nucbox-k10"}


def test_a_devices_page_holds_all_it_ran_marked_measured_or_imported():
    """Owner, 2026-11-17: the K10's measured results sat on its CPU and GPU pages, apart from its imported ones;
    one device, each result marked measured or imported."""
    from app.library import view

    def p(unit, part, key, test, flags=()):
        return {"package_id": f"{unit}_{test}", "created_at": "2026-11-01T10:00:00",
                "pc": {"unit_id": unit, "system_key": "system:gmktec:nucbox-k10"},
                "session": {"created_at": "2026-11-01T10:00:00"},
                "test": {"id": test, "name": test, "unit": "points"},
                "attribution": {"part": part, "part_key": key, "part_name": key, "flags": list(flags)},
                "result": {"mean": 1.0}}
    results = [p("bdf9", "cpu", "cpu:i9", "cinebench"), p("bdf9", "system", "system:gmktec:nucbox-k10", "stress"),
               p("imported-gmktec-nucbox-k10", "system", "system:gmktec:nucbox-k10", "geekbench", ["imported"])]
    rows = view.rows(results, "system:gmktec:nucbox-k10")
    assert sorted((r["test"], r["notes"]) for r in rows) == [
        ("cinebench", "measured"), ("geekbench", "imported"), ("stress", "measured")]
    assert [r["notes"] for r in view.rows(results, "cpu:i9")] == [""]          # a part's page as before
    listed = {x["key"]: x["results"] for kind in view.parts(results, {}).values() for x in kind}
    assert listed == {"system:gmktec:nucbox-k10": 3, "cpu:i9": 1}


def test_a_same_device_record_in_the_library_joins_an_imported_device_to_a_measured_one(tmp_path):
    """Owner, 2026-11-17: the K10 was one device only inside the app (by name); other programs reading the library
    saw two. A record in the library's same/ folder says it; the packages are not changed; empty takes it back."""
    import copy
    (tmp_path / "lib").mkdir()
    lib = store.open_library(tmp_path / "lib", create=True)
    measured = pk.build_packages(export())[0][0]
    imported = copy.deepcopy(measured)
    imported["package_id"] = "imported-k10_svideo_geekbench"
    imported["pc"].update(unit_id="imported-k10", system_key="system:imported:k10-sheet")
    imported["attribution"].update(part="system", part_key="system:imported:k10-sheet", part_name="K10 (sheet)")
    imported["hash"] = pk.content_hash(imported)
    for p in (measured, imported):                  # as the sheets' import writes them: straight into the library
        (lib / store.relative_path(p)).parent.mkdir(parents=True)
        (lib / store.relative_path(p)).write_text(json.dumps(p), encoding="utf-8")
    key = measured["pc"]["system_key"]
    index = LibraryIndex(tmp_path / "i.db")
    assert index.refresh(lib)["skipped"] == []
    one = lambda: {r["attribution"]["part_key"] for r in index.results() if r["pc"]["unit_id"] == "imported-k10"}
    assert one() == {"system:imported:k10-sheet"}                # other names: two devices
    store.write_same(lib, "system:imported:k10-sheet", key, "u1", now=datetime(2026, 11, 17, 12))
    index.refresh(lib)
    assert one() == {key}
    store.write_same(lib, "system:imported:k10-sheet", "", "u1", now=datetime(2026, 11, 17, 13))
    index.refresh(lib)
    assert one() == {"system:imported:k10-sheet"}
    record = json.loads(next((lib / "same").glob("*T12*.json")).read_text(encoding="utf-8"))
    assert record["part_key"] == "system:imported:k10-sheet" and record["same_as"] == key
    assert len(list((lib / "packages").rglob("*.json"))) == 2               # the packages as they were


def test_a_chromium_web_run_never_groups_with_google_chrome():
    # owner, 2026-11-19: Fedora's Chromium 157 was 30% behind Google Chrome 158 on Speedometer on the same PC
    from app.web.benchmarks import CHROMIUM_NOTE
    chrome = "Browser: Chrome/158.0.8127.36 (google-chrome); Page: x"
    chromium = "Browser: Chrome/157.0.8103.78 (chromium-browser); Page: x; " + CHROMIUM_NOTE
    a = pk.build_packages(export(runs=[run("speedometer", "web", 26.5, note=chrome)]))[0][0]
    b = pk.build_packages(export(runs=[run("speedometer", "web", 19.2, note=chromium)]))[0][0]
    old = pk.build_packages(export(runs=[run("speedometer", "web", 27.5, note="Browser: Chrome/157; Page: x")]))[0][0]
    assert "browser" not in a["test"]["settings"] and b["test"]["settings"]["browser"] == "Chromium"
    assert a["test"]["fingerprint"] == old["test"]["fingerprint"] != b["test"]["fingerprint"]
    # owner, 2027-01-02: one browser; an Edge result saved before that is told apart, its file as it was
    edge = pk.build_packages(export(runs=[run("speedometer", "web", 27.5,
                                              note="Browser: Edg/157.0.4341.60; Page: x")]))[0][0]
    assert "browser" not in edge["test"]["settings"] and pk.browser_settings(edge)["browser"] == "Edge"
    assert pk.browser_settings(a) == a["test"]["settings"] and pk.browser_settings(b)["browser"] == "Chromium"


def test_a_device_with_only_processor_and_card_results_gets_its_card_and_joins_its_imports():
    """Owner 2026-12-15 (BC-250): its 7-Zip and glmark2 results were in the library but under no device."""
    from app.library.index import device_name, same_devices
    from app.library.view import parts
    pc = {"unit_id": "f84e", "system_key": "system:build:f84e",
          "device": {"maker": "Default string", "model": "AMD BC-250", "placeholder": True}}
    assert device_name(pc) == "AMD BC-250"
    pkg = lambda part, key: {"attribution": {"part": part, "part_key": key, "part_name": "x"}, "pc": pc,
                             "created_at": "2026-12-14"}
    cards = parts([pkg("cpu", "cpu:bc250"), pkg("gpu", "gpu:bc250")], {})["system"]
    assert [(c["key"], c["name"], c["results"]) for c in cards] == [("system:build:f84e", "AMD BC-250", 2)]
    systems = [("system:imported:amd-bc-250", "AMD Bc -250"), ("system:build:f84e", "AMD BC-250"),
               ("system:build:f84e", "AMD BC-250")]
    assert same_devices(systems) == {"system:imported:amd-bc-250": "system:build:f84e"}
    from app.library.view import part_name
    joined = {"attribution": {"part_key": "system:build:f84e", "part_name": "AMD Bc -250",
                              "joined_from": "system:imported:amd-bc-250"}, "created_at": "2026-11-13"}
    assert part_name([joined], {"system:imported:amd-bc-250": "AMD BC-250"}) == "AMD BC-250"


def test_use_marks_the_result_compared_with_other_pcs_and_never_deletes(tmp_path):
    # owner 2026-12-16: a PC with two setups (RAM, graphics memory) keeps both; one is chosen for comparisons
    lib = tmp_path / "lib"
    lib.mkdir()
    store.open_library(lib, create=True)
    pkgs = pk.build_packages(export())[0][:1]
    store.to_outbox(tmp_path / "o", pkgs)
    store.send(tmp_path / "o", lib)
    index = LibraryIndex(tmp_path / "i.db")
    pid = pkgs[0]["package_id"]
    store.write_event(lib, pid, "delete", "c502", "x", now=datetime(2026, 12, 16, 12))
    store.write_event(lib, pid, "use", "c502", now=datetime(2026, 12, 16, 13))     # a use is not a restore
    index.refresh(lib)
    assert index.results() == [] and index.results(include_deleted=True)[0]["used"] == "2026-12-16T13:00:00"
    with pytest.raises(ValueError):
        store.write_event(lib, pid, "erase", "c502")


def test_adding_by_itself_off_adds_nothing_even_with_no_folder_picked(tmp_path, monkeypatch):
    """Owner 2026-12-21: with no library folder picked by hand (the default one used) and adding by itself off,
    sessions 196-197 still went to the library."""
    from types import SimpleNamespace
    import threading
    from app.paths import save_setting
    save_setting(tmp_path, sync.AUTO_KEY, False)
    monkeypatch.setattr(threading, "Thread", lambda *a, **kw: (_ for _ in ()).throw(AssertionError("added")))
    sync.after_run(SimpleNamespace(frame_panel=SimpleNamespace(data_dir=tmp_path), db=None,
                                   automation_panel=SimpleNamespace(output_root=None)), 196)


def test_one_board_with_another_graphics_memory_setting_is_one_device(tmp_path):
    """Owner 2026-12-23: the BC-250 was listed three times: 512 MB and 6 GB of graphics memory (a BIOS setting), and
    its imported results, which joined neither while there were two."""
    from app.library import view
    from app.library.index import one_build
    key = "system:build:f84e:cpu:amd-bc-250:8c16t:gpu:1002:13fe:00001022"
    lib = tmp_path / "lib"
    lib.mkdir()
    store.open_library(lib, create=True)
    pkgs = []
    for n, (part, part_key, system) in enumerate((
            ("cpu", "cpu:bc250", key + ":?"), ("system", key + ":6gb", key + ":6gb"),
            ("system", "system:imported:amd-bc-250", "system:imported:amd-bc-250"))):
        p = json.loads(json.dumps(pk.build_packages(export())[0][0]))
        p["package_id"], p["test"]["id"] = f"p{n}", f"t{n}"
        p["attribution"].update(part=part, part_key=part_key, part_name="AMD Bc -250" if n == 2 else "x")
        p["pc"].update(system_key=system, device={"maker": "Default string", "model": "AMD BC-250"})
        pkgs.append(p)
    index = LibraryIndex(tmp_path / "i.db")
    index.refresh(lib)
    with index._db() as db:
        for p in pkgs:
            db.execute("INSERT INTO packages (package_id, path, part, part_key, part_name, created_at, json) VALUES "
                       "(?, ?, ?, ?, ?, ?, ?)", (p["package_id"], p["package_id"], p["attribution"]["part"],
                                                 p["attribution"]["part_key"], p["attribution"]["part_name"],
                                                 "2026", json.dumps(p)))
    cards = view.parts(index.results(), {"system:imported:amd-bc-250": "AMD BC-250"})["system"]
    assert [(c["key"], c["name"], c["results"]) for c in cards] == [(key, "AMD BC-250", 3)]
    other = key.replace("13fe", "744c")
    assert one_build(other + ":24gb") != one_build(key + ":6gb")            # another card is another build
    assert one_build("system:geekom:a5") == "system:geekom:a5" and one_build(None) is None


def _edited(path, rehash=False, same_time=False):
    """The result's average changed by hand in the library's file."""
    import os
    st, data = path.stat(), json.loads(path.read_text(encoding="utf-8"))
    data["result"]["mean"] = 901.0
    if rehash:
        data["hash"] = pk.content_hash(data)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    later = 0 if same_time else 9
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + later * 10**9))


@pytest.mark.parametrize("how, every, why", [
    ({}, False, "changed or cut"), ({"rehash": True}, False, "changed after this PC first read it"),
    ({"same_time": True}, True, "changed or cut")])
def test_an_edited_result_keeps_the_numbers_first_read_and_is_listed_until_right(tmp_path, how, every, why):
    data, lib = _library(tmp_path)
    index = LibraryIndex(data / sync.INDEX)
    file = next(lib.glob("packages/*/*/blender_benchmark.json"))
    written = file.read_text(encoding="utf-8")
    assert index.trouble() == []
    _edited(file, **how)
    for _ in range(2):                                      # listed at every look, not only the first
        index.refresh(lib, every=every)
        assert [r["result"]["mean"] for r in index.results() if r["test"]["id"] == "blender_benchmark"] == [101.0]
        (line,) = index.trouble()
        assert why in line and "first are shown" in line and "session 7" in line
    file.write_text(written, encoding="utf-8")
    index.refresh(lib)
    assert index.trouble() == []


def test_a_result_whose_file_is_gone_is_kept_and_listed(tmp_path):
    data, lib = _library(tmp_path)
    index = LibraryIndex(data / sync.INDEX)
    next(lib.glob("packages/*/*/blender_benchmark.json")).unlink()
    index.refresh(lib)
    assert len(index.results()) == 2 and "gone from the library" in index.trouble()[0]
    other = tmp_path / "other"
    other.mkdir()
    index.refresh(store.open_library(other, create=True))   # another folder chosen: its results only, nothing is lost
    assert index.results() == [] and index.trouble() == []


def test_another_session_with_the_same_number_never_replaces_a_result(tmp_path):
    (tmp_path / "lib").mkdir()
    outbox, lib = tmp_path / "outbox", store.open_library(tmp_path / "lib", create=True)
    first = pk.build_packages(export())[0][0]
    store.to_outbox(outbox, [first])
    store.send(outbox, lib)
    store.to_outbox(outbox, pk.build_packages(export(runs=[run("blender_benchmark", "cpu", s) for s in (7.0, 8.0, 9.0)]))[0])
    store.send(outbox, lib)
    assert json.loads((lib / store.relative_path(first)).read_text(encoding="utf-8"))["hash"] == first["hash"]


def test_the_library_screen_lists_files_not_as_written(qapp, tmp_path):
    from app.ui.library_tab import LibraryTab
    data, lib = _library(tmp_path)
    tab = LibraryTab(lambda: data, in_background=lambda fn: fn())
    _edited(next(lib.glob("packages/*/*/blender_benchmark.json")), same_time=True)
    tab.reload.click()
    assert "Not taken from the library (1):" in tab.status.text() and "changed or cut" in tab.status.text()


def test_the_library_is_checked_from_the_advanced_page(qapp, tmp_path):
    """Owner 2026-12-23: "no Refresh" (that button's block is hidden in the app; its rows are on Advanced)."""
    from types import SimpleNamespace
    from PySide6.QtWidgets import QTabWidget
    from app.ui.advanced_page import AdvancedPage
    from app.ui.library_tab import LibraryTab
    data, lib = _library(tmp_path)
    later = []
    tab = LibraryTab(lambda: data, in_background=later.append)
    page = AdvancedPage(SimpleNamespace(edit_device_name=lambda: None, choose_reports_folder=None), QTabWidget(), tab)
    page.buttons["Check the library"].click()
    assert "Reading the results library" in tab.status.text()
    later.pop()()
    assert "2 checked, all as they were written" in tab.status.text()
    _edited(next(lib.glob("packages/*/*/blender_benchmark.json")), same_time=True)
    page.buttons["Check the library"].click()
    later.pop()()
    assert "2 checked, 1 not taken" in tab.status.text() and "changed or cut" in tab.status.text()


def test_memory_is_named_as_ram_and_unread_modules_stay_with_their_device(tmp_path):
    """Owner 2026-12-23: "15 GB" in the list of devices said nothing, and stood for the RAM of two different PCs."""
    lib = tmp_path / "lib"
    lib.mkdir()
    store.open_library(lib, create=True)
    two = [{"size_gb": 8.0, "configured_mts": 3200}] * 2
    for n, (model, unit, modules) in enumerate((("One", "u1", []), ("Two", "u2", []), ("Three", "u3", two),
                                                ("Four", "u4", two))):
        hw = dict(HW, unit_id=unit, device=dict(HW["device"], model=model),
                  ram={"total_gb": 16.0 if modules else 15.4, "modules": modules})
        pkgs = pk.build_packages(dict(export(hw=hw, runs=[run("passmark_memory", "cpu", 100.0 + n)])))[0]
        store.to_outbox(tmp_path / "o", pkgs)
    store.send(tmp_path / "o", lib)
    index = LibraryIndex(tmp_path / "i.db")
    index.refresh(lib)
    from app.library import view
    names = [p["name"] for p in view.parts(index.results(), {})["memory"]]
    assert names == ["RAM 15 GB usable (Dell Inc. One)", "RAM 15 GB usable (Dell Inc. Two)",
                     "RAM 16 GB 3200 MT/s (2 x 8 GB)"]          # the same modules in two PCs are one part


def test_an_idle_package_keeps_the_screen_brightness():
    note = "Measured from: the battery; Built-in screen: on, 44% bright, its watts are in the result"
    p, = pk.build_packages(export(runs=[run("idle_power", "idle", 5.08, unit="W", note=note)]))[0]
    assert p["run"]["screen_brightness"] == "44%"
    p, = pk.build_packages(export(runs=[run("idle_power", "idle", 5.08, unit="W", note="Measured from: the plug")]))[0]
    assert "screen_brightness" not in p["run"]


def test_many_new_files_do_not_lock_the_index_for_the_window(tmp_path):
    """Olares, 2026-12-29: Approve stood still while the NAS was read ("database is locked")."""
    import sqlite3
    from app.library.index import LibraryIndex
    index = LibraryIndex(tmp_path / "index.db")
    with index._db() as db:
        db.executemany("INSERT INTO names VALUES (?, ?, ?, ?)", ((str(n), "k", "x" * 5000, "") for n in range(2000)))
        other = sqlite3.connect(index.path, timeout=0)
        assert other.execute("SELECT COUNT(*) FROM names").fetchone() == (0,)
        other.close()


def test_a_mini_pc_once_called_a_laptop_is_a_mini_pc_in_all_its_results(tmp_path):
    """The GEEKOM A5 (owner, 2026-12-29). The files stay as written; another device is not touched."""
    lib, index = store.open_library(_made(tmp_path / "lib"), create=True), LibraryIndex(tmp_path / "index.db")

    def add(session, **device):
        later = export(hw={**HW, "device": {**HW["device"], **device}})
        later["session"]["id"] = session
        store.to_outbox(tmp_path / "outbox", pk.build_packages(later)[0][:1])
        store.send(tmp_path / "outbox", lib)
        index.refresh(lib)
        return sorted((p["pc"]["device"]["model"], p["pc"]["device"]["kind"]) for p in index.results())
    assert add(7, model="A5") == [("A5", "laptop")]
    before = {p: p.read_bytes() for p in lib.rglob("s7/*.json")}
    assert add(8, model="Other") == [("A5", "laptop"), ("Other", "laptop")]
    assert add(9, model="A5", kind="mini PC") == [("A5", "mini PC")] * 2 + [("Other", "laptop")]
    assert before == {p: p.read_bytes() for p in lib.rglob("s7/*.json")}


def _made(folder):
    folder.mkdir()
    return folder


@pytest.mark.parametrize("before", [True, False])
def test_a_3dmark_score_that_counts_the_processor_ranks_no_graphics_card(tmp_path, monkeypatch, before):
    """Owner 2026-12-31. before: stored under the graphics card by an earlier version; its file is not changed."""
    from data.test_catalog import TEST_PARTS
    (tmp_path / "lib").mkdir()
    outbox, lib = tmp_path / "outbox", store.open_library(tmp_path / "lib", create=True)
    e = export(runs=[run("d3dmark_time_spy", "gpu", 5000.0), run("d3dmark_steel_nomad", "gpu", 900.0)])
    with monkeypatch.context() as m:
        if before:
            m.delitem(TEST_PARTS, "d3dmark_time_spy")
        pkgs = pk.build_packages(e)[0]
    stored = {p["test"]["id"]: p["attribution"]["part"] for p in pkgs}
    assert stored == {"d3dmark_time_spy": "gpu" if before else "system", "d3dmark_steel_nomad": "gpu"}
    store.to_outbox(outbox, pkgs)
    store.send(outbox, lib)
    files = {f: f.read_bytes() for f in lib.rglob("d3dmark*.json")}
    index = LibraryIndex(tmp_path / "i.db")
    index.refresh(lib)
    got = {p["test"]["id"]: p["attribution"] for p in index.results()}
    whole, card = got["d3dmark_time_spy"], got["d3dmark_steel_nomad"]
    assert (whole["part"], whole["part_name"]) == ("system", "Dell Inc. XPS 15") and card["part"] == "gpu"
    assert whole["part_key"] == index.results()[0]["pc"]["system_key"]
    assert whole["linked"][0]["part_key"] == card["part_key"]            # the card is still shown next to it
    assert files and all(f.read_bytes() == was for f, was in files.items())


def test_a_device_stands_under_the_name_given_on_it():
    """Owner 2026-12-31: the Devices list showed the firmware's name, not the one typed on the laptop."""
    from app.library import view
    def one(day, name, part="system", unit="u1"):
        return {"pc": {"unit_id": unit, "system_key": "system:acme:x1", "name": name, "device": {"maker": "Acme Inc.", "model": "X1_X1"}},
                "attribution": {"part": part, "part_key": "system:acme:x1" if part == "system" else "cpu:c",
                                "part_name": "Acme Inc. X1_X1" if part == "system" else "Chip C"},
                "created_at": f"2026-12-{day}T10:00:00"}
    pkgs = [one("01", "Old name"), one("02", "My Laptop"), one("03", None), one("04", "Listed", unit="imported-x1")]
    assert view.part_name(pkgs, {}) == "My Laptop"                                   # newest that has one
    assert view.part_name(pkgs, {"system:acme:x1": "Renamed"}) == "Renamed"          # the library's name wins
    assert view.part_name([one("03", None)], {}) == "Acme Inc. X1_X1"
    assert view.part_name([one("02", "My Laptop", "cpu")], {}) == "Chip C"           # only the device itself
    assert view.parts([one("02", "My Laptop", "cpu")], {})["system"][0]["name"] == "My Laptop"
