"""Each PC signs its library results (app/library/signing.py), with the ssh-keygen of the computer the tests run on."""

import json
import shutil

import pytest
from PySide6.QtCore import Qt

from app.library import package as pk
from app.library import approvals, signing, store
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


@pytest.fixture
def window(qapp, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QWidget
    from app.ui import run_tests
    monkeypatch.setattr(run_tests, "running", lambda w: getattr(w, "busy", False))
    return QWidget()


def opened(window, data_dir, **how):
    from app.ui import new_pcs
    window._new_pc_box = None
    new_pcs.check_later(window, data_dir, start=lambda fn: fn(), **how)
    return window._new_pc_box


def add_pc(tmp_path, lib, letter):
    """One more PC (its own key and unit id) with a result in the library; (its data folder, its unit id)."""
    data = tmp_path / letter
    data.mkdir()
    pkg = json.loads(json.dumps(pk.build_packages(export())[0][0]))
    unit = letter * 16
    pkg = json.loads(json.dumps(pkg).replace(pkg["pc"]["unit_id"], unit))
    pkg["hash"] = pk.content_hash(pkg)
    store.to_outbox(data / "library_outbox", [pkg])
    assert store.send(data / "library_outbox", lib) == (1, [])
    return data, unit


def rows(box):
    return {pc["unit"]: (item.checkState(0) == Qt.Checked, item.text(4)) for pc, item in box.rows}


def tick(box, unit, state=None):
    next(item for pc, item in box.rows if pc["unit"] == unit).setCheckState(0, state or Qt.Checked)


def type_code(box, code):
    box.code.setText(code)
    box.check()
    return box.note.text()


@needs_tool
def test_new_pcs_are_asked_about_in_one_window_when_the_app_opens(sent, window, tmp_path):
    from app.library import sync
    from app.paths import save_setting
    lib, a, b, pkg, path = sent
    c, unit_c = add_pc(tmp_path, lib, "c")
    unit_a = pkg["pc"]["unit_id"]
    window.busy = True
    assert opened(window, b) is None                        # no library folder chosen
    save_setting(b, sync.FOLDER_KEY, str(lib))
    assert opened(window, b) is None                        # a test runs: no window over it
    window.busy = False
    box = opened(window, b)
    assert not box.isModal() and rows(box) == {unit_a: (False, "Nobody yet"), unit_c: (False, "Nobody yet")}
    assert not box.go.isEnabled() and box.go.text() == "Approve selected (0)"
    box.later.click()
    assert signing.known(b) == {} and not (lib / "approved").exists()
    box = opened(window, b)                                 # Later: asked again at the next start
    tick(box, unit_a)
    assert rows(box)[unit_a] == (True, "You, without a code") and box.go.text() == "Approve selected (1)"
    box.go.click()
    assert signing.known(b) == {unit_a: [signing.own_code(a)]}
    assert opened(window, b) is None                        # the one left without a tick is not asked about again
    assert list(rows(opened(window, b, every=True))) == [unit_c]        # but waits in Advanced
    lists = approvals.read(lib)
    assert lists[signing.own_code(b)]["pcs"] == signing.known(b)
    assert lists[signing.own_code(b)]["by_hand"] == [signing.own_code(a)]


@needs_tool
def test_one_code_brings_the_pcs_approved_on_that_pc(sent, window, tmp_path):
    from app.library import sync
    from app.paths import save_setting
    lib, a, b, pkg, path = sent
    unit_a = pkg["pc"]["unit_id"]
    c, unit_c = add_pc(tmp_path, lib, "c")
    d, unit_d = add_pc(tmp_path, lib, "d")
    for data in (a, b):
        save_setting(data, sync.FOLDER_KEY, str(lib))
    box = opened(window, a)                                 # on a: c by its code, d without one
    assert type_code(box, "ABCD-EFGH-IJKL-MNOP") == "No PC in the library has this code" and not box.proof
    assert "this PC" in type_code(box, approvals.short(signing.own_code(a)))
    assert type_code(box, approvals.short(signing.own_code(c)).lower().replace("-", " ")).startswith("Right: this is ")
    assert rows(box) == {unit_c: (True, "You, by its code"), unit_d: (False, "Nobody yet: type its code")}
    tick(box, unit_d)
    box.go.click()
    box = opened(window, b)                                 # on b: a's code is enough
    assert not any(ticked for ticked, _ in rows(box).values())
    type_code(box, approvals.short(signing.own_code(a)))
    name = box.found["names"][unit_a]
    assert rows(box) == {unit_a: (True, "You, by its code"), unit_c: (True, name),
                         unit_d: (True, f"{name}, ticked without a code")}
    box.go.click()
    assert set(signing.known(b)) == {unit_a, unit_c, unit_d}
    assert approvals.by_hand(b) == [signing.own_code(d)]    # d's own list does not count here
    f, unit_f = add_pc(tmp_path, lib, "f")                  # a new PC, approved on a: ready ticked on b, nothing typed
    box = opened(window, a)
    type_code(box, approvals.short(signing.own_code(f)))
    box.go.click()
    assert rows(opened(window, b)) == {unit_f: (True, name)}


@needs_tool
def test_a_list_counts_only_from_a_pc_approved_by_its_code(sent, window, tmp_path):
    from app.library import sync
    from app.paths import save_setting
    lib, a, b, pkg, path = sent
    c, unit_c = add_pc(tmp_path, lib, "c")
    save_setting(b, sync.FOLDER_KEY, str(lib))
    pc = {"unit": unit_c, "code": signing.own_code(c)}
    approvals.approve(a, [pc], [])
    dest = approvals.publish(lib, a)
    assert approvals.publish(lib, a) is None                # already there as it is now
    unit_a = pkg["pc"]["unit_id"]
    assert rows(opened(window, b))[unit_c] == (False, "Nobody yet")        # its writer is a stranger here
    approvals.approve(b, [{"unit": unit_a, "code": signing.own_code(a)}], [signing.own_code(a)])
    assert rows(opened(window, b))[unit_c][0] is False      # ticked here without a code: its list does not count
    box = opened(window, b)
    type_code(box, approvals.short(signing.own_code(a)))    # proven later
    assert rows(box)[unit_c][0] is True and approvals.by_hand(b) == []
    # a newer list goes before the older one, also when the older file is put back
    older_list = dest.read_bytes()
    approvals.approve(a, [{"unit": "e" * 16, "code": "SHA256:" + "A" * 43}], [])
    newer = approvals.publish(lib, a)
    dest.write_bytes(older_list)
    assert newer != dest and "e" * 16 in approvals.read(lib)[signing.own_code(a)]["pcs"]
    # edited, or without its signature: not used
    data = json.loads(newer.read_text(encoding="utf-8"))
    data["pcs"]["f" * 16] = ["SHA256:" + "B" * 43]
    data["hash"] = pk.content_hash(data)
    newer.write_text(json.dumps(data), encoding="utf-8")
    assert approvals.read(lib)[signing.own_code(a)]["number"] == 1
    signing.signature_path(dest).unlink()
    assert signing.own_code(a) not in approvals.read(lib)


@needs_tool
def test_a_changed_key_is_said_so_and_never_ticked(sent, window):
    from app.library import sync
    from app.paths import save_setting
    lib, a, b, pkg, path = sent
    unit = pkg["pc"]["unit_id"]
    save_setting(b, sync.FOLDER_KEY, str(lib))
    signing.approve(b, unit, "SHA256:" + "A" * 43)          # the key it had before
    assert rows(opened(window, b)) == {unit: (False, "Its key changed: type its code")}


def test_the_short_code():
    code = approvals.short("SHA256:" + "A" * 43)
    assert code == "AAAA-AAAA-AAAA-AAAA" and approvals.typed(" aaaaaaaa aaaaaaaa") == code
    assert approvals.typed("0") == "O" and approvals.typed("1") == "I"
    assert approvals.short("") == approvals.short("SHA256:abc") == approvals.short("SHA256:short") == ""


def test_twins_carry_part_of_their_unit_id():
    from app.ui.new_pcs import days, pc_names
    pc = lambda unit, system, **more: {"signed_code": "SHA256:" + unit, **more, "pc": {"unit_id": unit, "os": {"name": system},
                                      "device": {"maker": "GMKtec", "model": "G2"}}}
    assert pc_names([pc("aaaa1", "Ubuntu"), pc("bbbb2", "Fedora"), pc("cccc3", "Windows 11")], {}) == {
        "aaaa1": "GMKtec G2 (aaaa)", "bbbb2": "GMKtec G2 (bbbb)", "cccc3": "GMKtec G2"}
    # an imported device of the same name, signed for by a, is not a second PC; its result has no date
    signer = pc("aaaa1", "Ubuntu", created_at="2026-12-02T10:00:00")
    imported = pc("import", "Linux", signed_by=signer["pc"], signed_code=signer["signed_code"])
    assert pc_names([signer, imported], {}) == {"aaaa1": "GMKtec G2"}
    for results in ([signer, imported], [imported, signer]):
        assert [(w["results"], w["first"], w["last"]) for w in signing.waiting(results, "", {})] == [
            (2, "2026-12-02T10:00:00", "2026-12-02T10:00:00")]
    # the name the owner gave on that PC goes before the maker's, from its newest result that has one
    named = [pc("aaaa1", "Ubuntu", created_at="2026-12-03"), pc("aaaa1", "Ubuntu", created_at="2026-12-01"),
             pc("aaaa1", "Ubuntu", created_at="2026-12-02")]
    named[1]["pc"]["name"], named[2]["pc"]["name"] = "Old name", "Test bench"
    assert pc_names(named, {}) == {"aaaa1": "Test bench"}
    assert days("2026-11-02T10:00:00", "2026-12-28T10:00:00") == "2 Nov – 28 Dec 2026"
    assert days("2025-12-28T10:00:00", "2026-01-02T10:00:00") == "28 Dec 2025 – 2 Jan 2026"
    assert days("2026-12-28T10:00:00", "2026-12-28T20:00:00") == "28 Dec 2026" and days("", "") == ""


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


def test_a_result_says_the_name_given_on_its_pc():
    e = export()
    e["manifest"]["environment"]["hardware"]["report_name"] = "Test bench"
    assert pk.build_packages(e)[0][0]["pc"]["name"] == "Test bench"
