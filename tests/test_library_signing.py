"""Each PC signs its library results (app/library/signing.py), with the ssh-keygen of the computer the tests run on."""

import json
import shutil

import pytest

from app.library import package as pk
from app.library import signing, store
from app.library.index import LibraryIndex
from tests.test_library_store import export, qapp  # noqa: F401

needs_tool = pytest.mark.skipif(not shutil.which("ssh-keygen"), reason="no ssh-keygen here")


@pytest.fixture
def sent(tmp_path):
    """A result sent by the PC whose data folder is a/, and a reader's index in b/."""
    lib, a, b = tmp_path / "lib", tmp_path / "a", tmp_path / "b"
    for d in (lib, a, b):
        d.mkdir()
    store.open_library(lib, create=True)
    pkg = pk.build_packages(export())[0][0]
    store.to_outbox(a / "library_outbox", [pkg])
    assert store.send(a / "library_outbox", lib) == (1, [])
    return lib, a, b, pkg, lib / store.relative_path(pkg)


@needs_tool
def test_a_result_is_signed_by_its_pc_and_waits_for_the_owners_yes_elsewhere(sent):
    lib, a, b, pkg, path = sent
    assert json.loads(path.read_text(encoding="utf-8")) == json.loads(json.dumps(pkg))       # the result is untouched
    assert not [p for p in lib.rglob("*") if "PRIVATE" in (p.read_text() if p.is_file() else "")]
    own = LibraryIndex(a / "i.db")
    own.refresh(lib)
    assert own.results()[0]["signed"] == "Signed by this PC"
    other = LibraryIndex(b / "i.db")
    assert other.refresh(lib)["skipped"] == []
    waits = signing.waiting(other.results(), "", {})
    assert [(w["unit"], w["code"], w["results"]) for w in waits] == [(pkg["pc"]["unit_id"], signing.own_code(a), 1)]
    assert "not approved" in other.results()[0]["signed"]
    signing.approve(b, waits[0]["unit"], waits[0]["code"])
    assert "which you approved" in other.results()[0]["signed"]
    assert signing.waiting(other.results(), "", signing.known(b)) == []
    # the same key on another PC's result is not that PC's
    assert "not approved" in signing.said(waits[0]["code"], "another", "", signing.known(b))


@needs_tool
def test_an_edit_with_a_new_hash_is_refused_on_a_pc_that_never_read_the_result(sent):
    lib, a, b, pkg, path = sent
    edited = json.loads(path.read_text(encoding="utf-8"))
    edited["result"]["mean"] = 999.0
    edited["hash"] = pk.content_hash(edited)
    assert pk.check(edited) is None                         # its own hash does not show it
    path.write_text(json.dumps(edited), encoding="utf-8")
    index = LibraryIndex(b / "i.db")
    assert index.refresh(lib)["skipped"] == [f"{path.relative_to(lib).as_posix()}: {signing.WRONG}"]
    assert index.results() == []
    signing.signature_path(path).write_text("junk")
    assert signing.WRONG in index.refresh(lib)["skipped"][0]


@needs_tool
def test_a_completed_result_is_signed_again(sent):
    lib, a, b, pkg, path = sent
    more = json.loads(json.dumps(pkg))
    more["result"]["scores"], more["result"]["runs"] = pkg["result"]["scores"] + [103.0], 3
    more["hash"] = pk.content_hash(more)
    store.to_outbox(a / "library_outbox", [more])
    store.send(a / "library_outbox", lib)
    index = LibraryIndex(b / "i.db")
    assert index.refresh(lib)["skipped"] == [] and index.results()[0]["result"]["runs"] == 3


def test_without_ssh_keygen_nothing_is_held_back(sent, monkeypatch, tmp_path):
    lib, a, b, pkg, path = sent
    monkeypatch.setattr(signing, "tool", lambda: None)
    index = LibraryIndex(b / "i.db")
    signing.write(path, "a signature")
    assert index.refresh(lib)["skipped"] == [] and "could not check" in index.results()[0]["signed"]
    signing.signature_path(path).unlink()
    index.refresh(lib, every=True)
    assert index.results()[0]["signed"] == "Not signed"
    lib2 = tmp_path / "lib2"
    lib2.mkdir()
    store.open_library(lib2, create=True)
    store.to_outbox(b / "library_outbox", [pkg])
    assert store.send(b / "library_outbox", lib2) == (1, []) and not list(lib2.rglob("*.sig"))


def test_the_owner_approves_a_pc_in_advanced(qapp, tmp_path, monkeypatch):  # noqa: F811
    from types import SimpleNamespace
    from app.ui.advanced_page import AdvancedPage
    asked = []
    page = SimpleNamespace(library=SimpleNamespace(data_dir=lambda: tmp_path, all_results=[
        {"signed_code": "SHA256:abc", "pc": {"unit_id": "u1", "device": {"maker": "GMKtec", "model": "G2"}}}]),
        ask=lambda title, text: asked.append(text) or len(asked) > 1)
    page._waiting_pcs = lambda: AdvancedPage._waiting_pcs(page)
    AdvancedPage.approve_pcs(page)                          # No: it waits still
    assert signing.known(tmp_path) == {} and "GMKtec G2 signed 1 result.\n\nIts code:\nSHA256:abc" in asked[0]
    AdvancedPage.approve_pcs(page)
    assert signing.known(tmp_path) == {"u1": ["SHA256:abc"]}
    AdvancedPage.approve_pcs(page)
    assert len(asked) == 2                                  # approved once


@needs_tool
def test_a_new_pc_is_asked_about_when_the_app_opens(sent, qapp, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QWidget
    from app.library import sync
    from app.paths import save_setting
    from app.ui import new_pcs, run_tests
    lib, a, b, pkg, path = sent
    busy = [True]
    monkeypatch.setattr(run_tests, "running", lambda window: busy[0])
    window = QWidget()

    def opened():
        window._new_pc_box = None
        new_pcs.check_later(window, b, start=lambda fn: fn())
        return window._new_pc_box
    assert opened() is None                                 # no library folder chosen
    save_setting(b, sync.FOLDER_KEY, str(lib))
    assert opened() is None                                 # a test runs: no window over it
    busy[0] = False
    press = lambda box, text: next(x for x in box.buttons() if x.text() == text).click()
    box = opened()
    assert not box.isModal() and signing.own_code(a) in box.text()
    press(box, "Later")
    assert signing.known(b) == {}
    press(opened(), "Approve")                              # asked again at the next start
    assert signing.known(b) == {pkg["pc"]["unit_id"]: [signing.own_code(a)]}
    assert opened() is None
