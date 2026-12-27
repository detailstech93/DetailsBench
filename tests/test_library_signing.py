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


@pytest.fixture
def older(sent):
    """The same result as an older app wrote it: without a signature."""
    signing.signature_path(sent[4]).unlink()
    return sent


def later(lib, data, pkg, write=True):
    from app.library import signed_later
    return signed_later.sign_older(lib, data, pkg["pc"]["unit_id"], write)


@needs_tool
def test_older_results_are_signed_by_one_list_and_said_so(older):
    from app.library.sync import INDEX
    lib, a, b, pkg, path = older
    was = path.read_bytes()
    assert later(lib, a, pkg, write=False) == {"results": 1, "readings": 0, "problems": [], "file": None}
    assert not (lib / "signed").exists()
    assert later(lib, a, pkg)["file"]
    assert path.read_bytes() == was and not signing.signature_path(path).exists()
    own = LibraryIndex(a / INDEX)
    assert own.refresh(lib)["skipped"] == []
    assert own.results()[0]["signed"].startswith("Signed later (2") and own.results()[0]["signed"].endswith("by this PC")
    assert later(lib, a, pkg)["results"] == 0                       # nothing left to sign
    other = LibraryIndex(b / "i.db")
    assert other.refresh(lib)["skipped"] == []
    assert "not approved" in other.results()[0]["signed"]
    waits = signing.waiting(other.results(), "", {})
    assert [(w["code"], w["results"]) for w in waits] == [(signing.own_code(a), 1)]
    signing.approve(b, waits[0]["unit"], waits[0]["code"])
    assert other.results()[0]["signed"].endswith("which you approved")
    assert signing.waiting(other.results(), "", signing.known(b)) == []


@needs_tool
def test_an_older_result_edited_after_the_list_is_refused(older):
    lib, a, b, pkg, path = older
    late = LibraryIndex(b / "late.db")
    later(lib, a, pkg)
    edited = json.loads(path.read_text(encoding="utf-8"))
    edited["result"]["mean"] = 999.0
    edited["hash"] = pk.content_hash(edited)
    path.write_text(json.dumps(edited), encoding="utf-8")
    assert "changed after it was signed" in late.refresh(lib)["skipped"][0] and late.results() == []
    # its own PC adds runs and signs it itself: taken
    signing.write(path, signing.sign(a, edited["hash"]))
    assert late.refresh(lib)["skipped"] == [] and late.results()[0]["signed_code"] == signing.own_code(a)


@needs_tool
def test_an_edited_list_is_not_used_and_an_edit_before_it_is_found(older):
    lib, a, b, pkg, path = older
    early = LibraryIndex(b / "early.db")
    edited = json.loads(path.read_text(encoding="utf-8"))
    edited["result"]["mean"] = 999.0
    edited["hash"] = pk.content_hash(edited)
    right = path.read_bytes()
    from app.library.sync import INDEX
    LibraryIndex(a / INDEX).refresh(lib)                             # the signing PC read the right one
    path.write_text(json.dumps(edited), encoding="utf-8")
    early.refresh(lib)
    assert early.results()[0]["result"]["mean"] == 999.0
    assert later(lib, a, pkg)["problems"] and not (lib / "signed").exists()     # not signed as it is now
    path.write_bytes(right)
    out = later(lib, a, pkg)
    path.write_text(json.dumps(edited), encoding="utf-8")
    assert "changed after it was signed" in early.refresh(lib)["skipped"][0]    # read before the list, seen now
    path.write_bytes(right)
    from pathlib import Path
    sheet = Path(out["file"])
    data = json.loads(sheet.read_text(encoding="utf-8"))
    data["results"] = {k: edited["hash"] for k in data["results"]}
    data["hash"] = pk.content_hash(data)
    sheet.write_text(json.dumps(data), encoding="utf-8")
    fresh = LibraryIndex(b / "fresh.db")
    assert [s for s in fresh.refresh(lib)["skipped"]] == [f"signed/{sheet.name}: {signing.WRONG}"]
    assert fresh.results()[0]["signed"] == "Not signed" and fresh.results()[0]["result"]["mean"] == pkg["result"]["mean"]


@needs_tool
def test_older_readings_are_signed_by_the_list_too(sent):
    from app.library import readings
    lib, a, b, pkg, path = sent
    chart = lib / readings.relative_path(pkg)
    run = {"run": 1, "seconds": [0.0, 1.0], "series": {"t": {"unit": "C", "values": [50.0, 60.0]}}}
    readings._write_once(chart, readings.build(pkg, [run]))
    assert later(lib, a, pkg, write=False) == {"results": 0, "readings": 1, "problems": [], "file": None}
    assert later(lib, a, pkg)["file"] and later(lib, a, pkg)["readings"] == 0
    index = LibraryIndex(b / "i.db")
    assert index.refresh(lib)["skipped"] == []
    there, = index.results()
    assert there["signed_code"] == signing.own_code(a) and "not signed" not in readings.load([lib], there)["note"]
    chart.write_text(chart.read_text(encoding="utf-8").replace("60.0", "40.0"), encoding="utf-8")
    assert "changed after they were written" in readings.load([lib], there)["wrong"]


@needs_tool
@pytest.mark.parametrize("signature", [None, "another PC's"])
def test_a_signed_result_cannot_be_completed_without_its_own_pcs_signature(sent, tmp_path, signature):
    """Security check 2026-12-27: with its signature file deleted, a changed result passed as one with more runs."""
    lib, a, b, pkg, path = sent
    index = LibraryIndex(b / "i.db")
    index.refresh(lib)
    more = json.loads(json.dumps(pkg))
    more["result"]["scores"], more["result"]["mean"] = pkg["result"]["scores"] + [999.0], 999.0
    more["hash"] = pk.content_hash(more)
    path.write_text(json.dumps(more), encoding="utf-8")
    signing.signature_path(path).unlink()
    if signature:
        other = tmp_path / "c"
        other.mkdir()
        signing.write(path, signing.sign(other, more["hash"]))
    for _ in range(2):                                      # and it stays refused at the next look
        assert "changed without the signature of the PC that wrote it" in index.refresh(lib)["skipped"][0]
        assert index.results()[0]["result"]["mean"] == pkg["result"]["mean"]
