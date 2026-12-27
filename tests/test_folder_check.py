"""Owner 2026-12-12: each start, a picked library or reports folder that cannot be reached is said, with the fix."""

from types import SimpleNamespace

import pytest

from app.paths import save_setting
from app.ui import folder_check


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(folder_check, "PAUSE", 0)


def test_a_share_that_answers_a_little_later_is_not_said(tmp_path):
    """Owner 2026-12-26 (Olares One, just started): "cannot be reached" though the library opened a moment later."""
    save_setting(tmp_path, "library_folder", str(tmp_path / "lib"))
    waited = []

    def sleep(seconds):
        waited.append(seconds)
        if len(waited) == 2:
            (tmp_path / "lib").mkdir()
    assert folder_check.unreachable(tmp_path, sleep) == [] and len(waited) == 2


def test_a_folder_that_cannot_be_reached_is_named_with_its_fix(tmp_path):
    assert folder_check.unreachable(tmp_path) == []                                  # nothing picked: nothing said
    (tmp_path / "lib").mkdir()
    save_setting(tmp_path, "library_folder", str(tmp_path / "lib"))
    save_setting(tmp_path, "reports_folder", str(tmp_path / "new reports"))          # not made yet, its place is there
    assert folder_check.unreachable(tmp_path) == []
    save_setting(tmp_path, "library_folder", str(tmp_path / "share" / "Database"))
    save_setting(tmp_path, "reports_folder", str(tmp_path / "share" / "Reports"))
    found = folder_check.unreachable(tmp_path)
    assert [name for name, _ in found] == ["Results library", "Reports"]
    text = folder_check.message(found)
    assert "Advanced > Library folder" in text and "Advanced > Reports folder" in text and "Database" in text


def test_the_check_runs_away_from_the_window_and_says_it(tmp_path):
    from PySide6.QtWidgets import QApplication, QLabel, QWidget
    QApplication.instance() or QApplication([])
    save_setting(tmp_path, "library_folder", str(tmp_path / "share" / "Database"))
    window = QWidget()
    window.status_label = QLabel()
    window.frame_panel = SimpleNamespace(data_dir=tmp_path)
    folder_check.check_later(window, start=lambda fn: fn())
    assert window._folder_box.isVisible() and not window._folder_box.isModal()
    assert "cannot be reached" in window.status_label.text()
    box = window._folder_box
    (tmp_path / "share" / "Database").mkdir(parents=True)
    folder_check.check_later(window, start=lambda fn: fn())             # back: its window goes too
    assert not box.isVisible() and window.folders_missing == []


def test_a_missing_folder_reaches_the_phone_and_leaves_once_it_is_back(tmp_path, monkeypatch):
    """Owner 2026-12-27 (G2 Plus): its reports share was gone after a restart; the PC said so, the phone did not."""
    monkeypatch.setattr(folder_check, "_thread", lambda fn: fn())
    window = SimpleNamespace(frame_panel=SimpleNamespace(data_dir=tmp_path))
    assert folder_check.missing(window, idle=True) == []               # not looked yet
    save_setting(tmp_path, "reports_folder", str(tmp_path / "share" / "Reports"))
    folder_check.look(window)
    [said] = folder_check.missing(window, idle=True)
    assert said["name"] == "Reports" and said["folder"].endswith("Reports") and "saved on the PC" in said["until"]
    (tmp_path / "share").mkdir()
    window._folder_looked -= folder_check.AGAIN
    assert folder_check.missing(window, idle=False)                    # a run goes on: not looked for
    folder_check.missing(window, idle=True)
    assert folder_check.missing(window, idle=True) == []


def test_a_look_now_answers_at_once_beside_the_start_check(tmp_path, monkeypatch):
    """Owner 2026-12-27 (G2 Plus): Remote was switched on during the start's check, which took 52 s to say it."""
    save_setting(tmp_path, "library_folder", str(tmp_path / "share" / "Database"))
    window = SimpleNamespace(frame_panel=SimpleNamespace(data_dir=tmp_path))
    waiting = []
    folder_check.look(window, start=waiting.append)                      # the patient one, still going on
    monkeypatch.setattr(folder_check.time, "sleep", lambda s: pytest.fail("waited"))
    folder_check.look(window, start=lambda fn: fn(), now=True)
    assert [f["name"] for f in folder_check.missing(window, idle=True)] == ["Results library"] and len(waiting) == 1


def test_the_remote_window_says_it_itself_at_once(tmp_path):
    """Owner 2026-12-27: the folders' window waited behind the Remote window until that was closed."""
    from PySide6.QtWidgets import QApplication, QLabel, QWidget
    from app.ui.remote_control import RemoteDialog
    qapp = QApplication.instance() or QApplication([])
    save_setting(tmp_path, "library_folder", str(tmp_path / "share" / "Database"))
    window = QWidget()
    window.status_label = QLabel()
    window.frame_panel = SimpleNamespace(data_dir=tmp_path)
    window.automation_panel = SimpleNamespace(output_root=str(tmp_path / 'runs'))
    control = SimpleNamespace(window=window, running=lambda: False, server=None,
                              settings=lambda: {"port": 8765, "local_only": True, "phone": ""})
    d = RemoteDialog(control, window)
    d.setModal(True)
    d.show()
    qapp.processEvents()
    folder_check.check_later(window, start=lambda fn: fn())
    d._show_folders()
    assert getattr(window, "_folder_box", None) is None
    assert d.folders.isVisible() and "Results library folder cannot be reached" in d.folders.text()
    window.folders_missing = []
    d._show_folders()
    assert not d.folders.isVisible()
    d.close()


def test_every_run_looks_for_the_folders(monkeypatch):
    from app.ui import run_tests

    class Looked(Exception):
        pass

    def look(window):
        raise Looked()
    monkeypatch.setattr(folder_check, "look", look)
    idle = SimpleNamespace(is_running=lambda: False)
    window = SimpleNamespace(automation_panel=idle, frame_panel=idle)
    with pytest.raises(Looked):
        run_tests.launch(window, [], None)
    with pytest.raises(Looked):
        run_tests.start_other(window, None)


def test_as_administrator_the_folders_network_drive_is_connected_again(monkeypatch):
    """Olares One, 2026-12-26: restarted as administrator, the library on Z: could not be reached."""
    from app import elevation
    monkeypatch.setattr(elevation.os.path, "exists", lambda p: False)
    done = []

    def reach(folder, elevated=True, share="\\\\nas\\data", error=0):
        return elevation.connect_own_drive(folder, elevated, lambda letter: share,
                                           lambda letter, s: done.append((letter, s)) or error)
    assert "connected" in reach("z:\\Database") and done == [("Z", "\\\\nas\\data")]
    assert "error 86" in reach("Z:/Database", error=86)
    done.clear()
    assert reach("Z:\\Database", elevated=False) is None                 # a normal start sees the drive already
    assert reach("Z:\\Database", share=None) is None                     # not a network drive
    assert reach("/mnt/nas/Database") is None and reach("\\\\nas\\data") is None
    monkeypatch.setattr(elevation.os.path, "exists", lambda p: True)
    assert reach("Z:\\Database") is None and done == []


def test_the_check_connects_the_picked_folders_drives_first(tmp_path, monkeypatch):
    from app import elevation
    asked = []
    monkeypatch.setattr(elevation, "connect_own_drive", lambda folder: asked.append(str(folder)))
    for key, name in (("library_folder", "lib"), ("reports_folder", "rep")):
        (tmp_path / name).mkdir()
        save_setting(tmp_path, key, str(tmp_path / name))
    assert folder_check.unreachable(tmp_path) == []
    assert asked == [str(tmp_path / "lib"), str(tmp_path / "rep")]
