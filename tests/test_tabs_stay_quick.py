"""Owner 2026-12-29: moving between the tabs had become very slow, Advanced most of all. What a page needs is read when
it changed, not at each click, and nothing that waits runs in the window's thread."""

import sys
from types import SimpleNamespace

import pytest

from app.library import signing, sync
from app.library.index import LibraryIndex


@pytest.fixture
def qapp(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def test_the_library_is_read_again_only_when_it_changed(qapp, tmp_path, monkeypatch):
    from app.ui.library_tab import LibraryTab
    index, reads = LibraryIndex(tmp_path / sync.INDEX), []
    index.names()                                           # the index is made
    real = LibraryIndex.results
    monkeypatch.setattr(LibraryIndex, "results", lambda self, **kw: reads.append(1) or real(self, **kw))
    tab = LibraryTab(lambda: tmp_path)
    tab.refresh()
    tab.refresh()
    tab.show_deleted.toggle()                               # another view of the same results
    assert len(reads) == 1
    with index._db() as db:
        db.execute("INSERT INTO names VALUES ('names/a.json', 'system:a', 'My PC', '2026-01-01')")
    tab.refresh()
    assert len(reads) == 2 and tab.names == {"system:a": "My PC"}
    signing.approve(tmp_path, "0123456789abcdef", "SHA256:made-up")     # who signed is said with each result
    tab.refresh()
    assert len(reads) == 3


def _page(waiting, **more):
    from app.ui.this_pc_page import ThisPcPage

    class Sampler:
        def __init__(self):
            self.result = SimpleNamespace(samples=[], available={}, unavailable={})
            self.started = self.stopped = 0

        def start(self):
            self.started += 1
            return self

        def stop(self, timeout=None):
            self.stopped += 1
    made = []
    return ThisPcPage({}, sampler_factory=lambda interval: made.append(Sampler()) or made[-1],
                      in_background=waiting.append, **more), made


def test_this_pc_opens_before_its_sensors_answer(qapp):
    waiting = []
    page, made = _page(waiting)
    page.tick()
    page.tick()                                             # a second later, still starting: no second one
    assert len(made) == 1 and made[0].started == 0 and page.sampler is None
    waiting.pop()()
    assert page.sampler is made[0] and made[0].started == 1


def test_sensors_that_answer_after_the_page_was_left_are_stopped(qapp):
    waiting = []
    page, made = _page(waiting)
    page.tick()
    page.stop_live()                                        # another tab, or a test starts
    waiting.pop()()
    assert page.sampler is None and made[0].stopped >= 1


def test_a_sampler_stopped_while_it_starts_asks_no_more_sources():
    from app.telemetry.sampler import TelemetrySampler
    asked = []
    sampler = TelemetrySampler([SimpleNamespace(name="a", available=lambda: (sampler.stop(0), (True, ""))[1]),
                                SimpleNamespace(name="b", available=lambda: (asked.append(1), (True, ""))[1])])
    sampler.start()
    assert not asked and sampler.stop(5).samples == []


def test_the_graphics_card_is_asked_once_and_a_no_is_asked_again(monkeypatch):
    from app.stress import gpu
    answers, asked = [None, SimpleNamespace(info={"device": "Card", "backend_type": "Vulkan"})], []

    def request(**kw):
        asked.append(1)
        return answers[min(len(asked), 2) - 1]
    monkeypatch.setitem(sys.modules, "wgpu", SimpleNamespace(gpu=SimpleNamespace(request_adapter_sync=request)))
    monkeypatch.setitem(sys.modules, "numpy", SimpleNamespace())
    monkeypatch.setattr(gpu, "_found", "", raising=False)
    assert gpu.available() == (False, "no GPU for compute")
    assert [gpu.available() for _ in range(3)] == [(True, "Card (Vulkan)")] * 3
    assert len(asked) == 2
