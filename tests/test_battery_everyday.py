"""The battery test's everyday round (owner 2026-12-12): the same fixed work on every PC, all offline."""
import threading

from app import battery_everyday as ed
from app import battery_test as bt


def test_the_round_is_the_same_on_every_pc_and_offline(tmp_path):
    assert ed.writing_text() == ed.writing_text() and len(ed.writing_text()) == 6
    page = ed.page_html(0)
    assert page == ed.page_html(0) and page != ed.page_html(1)
    assert "http" not in page and "src=" not in page                # nothing from the internet
    assert ed.CLIP.is_file() and ed.CLIP.stat().st_size > 1_000_000  # our own 1080p clip is in the app
    assert ed.compress(times=1, base=tmp_path) >= 0 and list(tmp_path.iterdir()) == []   # zipped, then removed
    assert ed.make_folder(tmp_path / "f") > 30_000_000 and len(list((tmp_path / "f").iterdir())) == 72
    call = ed.call_html()
    assert "RTCPeerConnection" in call and "captureStream" in call and "http" not in call


def test_gui_round_runs_on_the_screen_and_then_builds():
    ran = []

    class Window:
        def run(self, done):
            ran.append(threading.current_thread().name)
            done({"writing": 1.0, "web": 2.0, "video": 3.0})
    work = ed.GuiRound(Window(), post=lambda fn: fn(), build_part=lambda: 0.5)
    out = work()
    assert out["writing"] == 1.0 and out["compress"] == 0.5 and out["seconds"] >= 0 and ran


def test_whole_rounds_and_the_drain_added_up(tmp_path):
    """The count runs from the first round at 95 % or less to a round's edge; energy from the drain read every 5 s."""
    lines = [{"kind": "start", "mode": bt.QUICK, "work": bt.EVERYDAY, "started": "2026-12-12T15:00:00",
              "full_mwh": 40000, "brightness": 40}]
    for i in range(0, 2400 // 5 + 1):
        t = i * 5
        lines.append({"kind": "sample", "t": t, "percent": 96 - t / 100, "mwh": 40000 * (96 - t / 100) / 100,
                      "rate_mw": 12000 if (t % 600) < 300 else 6000})       # busy half, idle half
    lines += [{"kind": "round", "t": t, "seconds": 300, "parts": {"writing": 100}} for t in (0, 600, 1200, 1800)]
    lines.append({"kind": "end", "t": 2400, "reason": bt.REACHED})
    r = bt.summarize(lines)
    assert r["done"] and r["measured_hours"] == 1800 / 3600                # 600 -> 2400: three whole rounds
    assert abs(r["watts"] - 9.0) < 0.1                                     # (12 + 6) / 2, not the charge's rate
    assert r["gauge_wh"] and r["parts"] == {"writing": 100} and r["slower_percent"] == 0
    assert abs(r["hours"] - 40 / r["watts"]) < 1e-9


def test_the_round_window_has_its_own_stop(tmp_path):
    """Owner 2026-12-12: the round window covered the test's Stop button; it has its own, Ctrl+Shift+X, and closing."""
    import pytest
    from PySide6.QtWidgets import QApplication
    try:
        from PySide6 import QtMultimediaWidgets, QtWebEngineWidgets  # noqa: F401
    except ImportError as e:            # GitHub's Linux has no libva: the dialog then says the round cannot run
        pytest.skip(f"no video or web engine here: {e}")
    QApplication.instance() or QApplication([])
    w = ed.make_window()
    asked = []
    w.stop_wanted.connect(lambda: asked.append(1))
    assert "Stop" in w.stop_btn.text() and "Ctrl+Shift+X" in w.stop_btn.text()
    w.stop_btn.click()
    w.show()
    w.close()
    assert len(asked) == 2
    w.zipping_since = 0.0                               # the zip part: its seconds count up
    w._tick()
    assert "zipping a folder" in w.label.text()
    w.zip_done()                                        # then idle: the time to the next round counts down
    assert "next round starts in" in w.label.text()
    w.halt()
    # owner 2026-12-12 (StarLite): the battery window is modal (exec) and blocked a window without it as parent:
    # the round window is its child, still a window of its own
    from PySide6.QtWidgets import QDialog
    box = QDialog()
    box.setModal(True)
    child = ed.make_window(box)
    assert child.isWindow() and child.parent() is box
    child.halt()
