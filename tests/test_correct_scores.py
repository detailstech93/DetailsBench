"""Typed scores entered later, or corrected (owner 2026-12-25): the first number is never lost."""

from types import SimpleNamespace as NS

import pytest
from PySide6.QtWidgets import QApplication

from app import trust
from app.database import Database
from app.export import build_session_export
from app.library import store
from app.library.package import completes
from app.pro.geekbench_ai import MAIN, SCORES
from app.trust import TWICE
from app.ui import reports_folder, results_page, run_tests
from app.ui.record_dialog import ScoresDialog

PAGE = "https://browser.geekbench.com/ai/v1/{}"
OTHER = next(k for k in SCORES if k != MAIN)
METRICS = tuple((k, label) for k, (_, label) in SCORES.items() if k != MAIN)


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def rig(tmp_path, monkeypatch):
    from app.library import sync
    db = Database(str(tmp_path / "a.db"))
    sid = db.create_session("s")
    ref = NS(typed_score=True, typed_metric=METRICS, typed_main=(MAIN, SCORES[MAIN][1]), benchmark_type="ai", version=lambda: "1")
    entry = NS(id="gb_ai", name="Geekbench AI", ref=ref, waits_for_typed_score=lambda: True)
    r = NS(db=db, sid=sid, sent=[], opened=[], asked=[], entry=entry, window=NS(
        db=db, status_label=NS(setText=lambda t: None),
        tests_page=NS(entries=[entry], offer_report=lambda fn: None)))
    monkeypatch.setattr(sync, "after_run", lambda w, s: r.sent.append(s))
    monkeypatch.setattr(reports_folder, "folder", lambda w: tmp_path)
    for n in (1, 2, 3):
        db.create_result(sid, "gb_ai", "ai", None, "points", status="invalid", run_index=n, note="no score: " + PAGE.format(n))
    return r


def type_first(r, note=TWICE):
    for n, score in enumerate((2210, 2110, 2130), 1):
        i = r.db.create_result(r.sid, "gb_ai", "ai", score, "points", is_manual=True, status="completed", run_index=n,
                               note=f"{note}; typed from {PAGE.format(n)}".lstrip("; "))
        r.db.save_result_metrics(i, {MAIN: (score, "points"), OTHER: (500, "points"), "tel_cpu_other_avg": (1, "%")})
        r.db.save_result_series(i, {"cpu_temp": ("C", [(0, 50), (1, 60)])})


def enter(r, scores, metrics=None, unit="points"):
    def ask(window, name, label, count, links, **k):
        r.asked.append(NS(name=name, count=count, links=links, **k))
        return scores and {"scores": scores, "runs": list(enumerate(scores)), "unit": unit, "note": None, "twice": True,
                           "metrics": metrics or {n: {OTHER: 500} for n in range(len(scores))}}
    return run_tests.enter_scores(r.window, r.sid, "gb_ai", opener=r.opened.append, ask=ask)


def raw(r):
    return r.db._get_connection().execute("SELECT score, note FROM results WHERE is_manual = 1 ORDER BY id").fetchall()


def counted(r):
    return [(x["run_index"], x["score"]) for x in r.db.get_runs(r.sid, "gb_ai") if x["is_manual"]]


def test_scores_never_typed_are_entered_later(rig):
    path = enter(rig, [2120, 2110, 2130])
    assert counted(rig) == [(1, 2120), (2, 2110), (3, 2130)] and rig.asked[0].links == [PAGE.format(n) for n in (1, 2, 3)]
    assert rig.opened == [path] and rig.sent == [rig.sid] and path.is_file()


def test_cancel_changes_nothing(rig):
    assert enter(rig, None) is None and raw(rig) == [] and rig.sent == rig.opened == []


def test_a_corrected_score_counts_and_the_first_one_stays(rig):
    type_first(rig)
    path = enter(rig, [2120, 2110, 2130])
    assert rig.asked[0].checked and rig.asked[0].saved[0, ""] == 2210 and rig.asked[0].saved[0, OTHER] == 500
    assert counted(rig) == [(1, 2120), (2, 2110), (3, 2130)]
    rows = raw(rig)
    assert [s for s, _ in rows] == [2210, 2110, 2130, 2120]             # only the wrong run, as a new row
    assert trust.corrections(rows[0][1]) == [] and f"{SCORES[MAIN][1]} was 2,210" in rows[3][1]
    assert rows[3][1].endswith(f"{TWICE}; typed from {PAGE.format(1)}")
    export = build_session_export(rig.db, rig.sid)
    new = next(x for x in export["runs"] if x["score"] == 2120)
    assert new["metrics"][MAIN]["value"] == 2120 and new["metrics"]["tel_cpu_other_avg"]["value"] == 1
    assert rig.db.get_result_series(new["id"])["cpu_temp"]["points"] == [[0, 50], [1, 60]]
    html = path.read_text(encoding="utf-8")
    assert "Run 1, corrected" in html and "was 2,210" in html and "replaces result" not in html
    # every other reader of the results too
    assert next(s for s in rig.db.search_sessions(include_test=True) if s["id"] == rig.sid)["run_count"] == 6


def test_corrected_twice_keeps_every_number(rig):
    type_first(rig)
    enter(rig, [2120, 2110, 2130])
    enter(rig, [2125, 2110, 2130])
    note = raw(rig)[-1][1]
    assert counted(rig)[0] == (1, 2125) and [c.split(" was ")[1][:5] for c in trust.corrections(note)] == ["2,210", "2,120"]
    assert note.count(TWICE) == 1 == note.count("typed from")


def test_the_same_scores_change_nothing(rig):
    type_first(rig)
    assert enter(rig, [2210, 2110, 2130]) is None and len(raw(rig)) == 3


def test_scores_typed_once_and_typed_again(rig):
    type_first(rig, note="")
    assert enter(rig, [2210, 2110, 2130]) and not rig.asked[0].checked
    assert counted(rig) == [(1, 2210), (2, 2110), (3, 2130)] and all(TWICE in n for _, n in raw(rig)[3:])


def test_the_window_shows_checked_scores_and_only_a_changed_one_is_typed_again(qapp):
    saved = {(0, ""): 2210.0, (1, ""): 2110.0, (2, ""): 2130.0}
    d = ScoresDialog("X", "#1", 3, saved=saved, checked=True)
    assert [f.text() for f in d.scores] == ["2210", "2110", "2130"]
    d.scores[0].setText("2120")
    d._try_accept()
    assert d.values is None and "2,210 saved, 2,120 now" in d.error.text() and d.scores[0].text() == ""
    d.scores[0].setText("2120")
    d._try_accept()
    assert d.values["scores"] == [2120, 2110, 2130]
    d = ScoresDialog("X", "#1", 3, saved=saved, checked=True)
    d.scores[1].clear()
    d._try_accept()
    assert d.values is None and "still empty" in d.error.text()          # a saved score cannot vanish
    d = ScoresDialog("X", "#1", 3, saved=saved)
    assert [f.text() for f in d.scores] == ["", "", ""]                  # typed once: typed again blind


def pkg(scores, corrected=()):
    return {"package_id": "u_s1_t", "result": {"scores": scores, **({"corrected": list(corrected)} if corrected else {})}}


def test_the_library_takes_a_correction_and_never_goes_back(tmp_path):
    old, new = pkg([2210, 2110]), pkg([2120, 2110], ["Corrected: a"])
    again = pkg([2125, 2110], ["Corrected: a", "Corrected: b"])
    assert completes(new, old) and completes(again, new) and completes(again, old)
    assert not completes(old, new) and not completes(new, again) and not completes(pkg([1, 2]), old)
    assert not completes(pkg([2120], ["Corrected: a"]), old)             # a run is missing
    assert not completes(pkg([2120, 2110, 2100]), new)                   # more runs, the correction lost


def test_my_runs_offers_what_fits(qapp, rig):
    calls = []

    def card():
        run = next(r for r in results_page.my_runs(rig.db) if r["id"] == rig.sid)
        c = results_page.RunCard(run, lambda i: None, True, lambda *a: calls.append(a), {"gb_ai"})
        shown = []
        c.show_dialog = shown.append
        c.show_result(run["tests"][0])
        return run["tests"][0], next(b for b in shown[0].findChildren(results_page.QPushButton))
    t, btn = card()
    assert t["enter"] and btn.text() == "Enter the scores..."
    type_first(rig)
    t, btn = card()
    assert not t["enter"] and btn.text() == "Correct the scores..."
    btn.click()
    assert calls[0][:2] == (rig.sid, "gb_ai")


def test_a_correction_reaches_the_library_file_and_this_pcs_index(tmp_path):
    from app.library.index import LibraryIndex
    from tests.test_library_failures import packages, tried
    lib, outbox, index = tmp_path / "lib", tmp_path / "out", LibraryIndex(tmp_path / "i.db")
    lib.mkdir()
    store.open_library(lib, create=True)

    def add(*said):
        (p,) = packages([dict(x, is_manual=True) for x in tried("7zip", "cpu", *said)])
        store.to_outbox(outbox, [p])
        return p

    def there():
        sent, problems = store.send(outbox, lib)
        got = index.refresh(lib)
        return problems + got["skipped"], index.results()[0]["result"]
    typed = [("completed", s, TWICE) for s in (2210.0, 2110.0, 2130.0)]
    add(*typed)
    assert there()[1]["scores"] == [2210, 2110, 2130]
    said = "Corrected 2026-12-25: Score was 2,210 (replaces result 1)"
    fixed = [("completed", 2120.0, f"{said}; {TWICE}"), *typed[1:]]
    add(*typed)                                     # one that waits is replaced as well
    add(*fixed)
    problems, result = there()
    assert problems == [] and result["scores"] == [2120, 2110, 2130] and result["corrected"] == [said]
    add(*typed)                                     # the old scores never come back
    assert there()[1]["scores"] == [2120, 2110, 2130]


@pytest.mark.parametrize("typed", [True, False])
def test_nothing_is_queued_while_a_test_whose_score_is_typed_runs(qapp, monkeypatch, typed):
    """Owner 2026-12-25: such a test runs alone; the next one starts after it. Other runs still take tests."""
    from app.ui.automation_panel import AutomationPanel
    from app.ui.main_window import MainWindow
    from tests.test_tests_screen_ui import entry
    told, asked = [], []
    monkeypatch.setattr(run_tests.QMessageBox, "information", lambda *a: told.append(a[2]))
    monkeypatch.setattr(run_tests, "prepare_one", lambda w, e, ask: asked.append(e.id))
    panel = NS(is_running=lambda: True, plan_workloads=[NS(typed_score=typed)], plan_profile=object(),
               worker=NS(stop_event=NS(is_set=lambda: False)), skip_test=None,
               queue_workloads=lambda wls: ([wl.id for wl in wls], {}))
    panel.typed_runs = lambda: AutomationPanel.typed_runs(panel)
    panel.can_queue = lambda: AutomationPanel.can_queue(panel)       # what the phone asks
    window = NS(automation_panel=panel, frame_panel=NS(is_running=lambda: False), status_label=NS(setText=lambda t: None),
                run_line=[], line_sessions=None,
                tests_page=NS(refresh_progress=lambda: None, allow_skip=lambda fn: None))
    entries = [entry("tool", ref=NS(id="tool")), entry("game", mode="assisted", group="game", source="steam", ref={})]
    queued = run_tests.queue_tests(window, entries, licenses=lambda w, e: e)
    assert panel.can_queue() is not typed and MainWindow.takes_queued(window) is not typed
    assert (queued, asked, bool(told)) == (([], [], True) if typed else (["tool"], ["game"], False))


def test_a_verdict_is_never_changed_in_the_file():
    old = pkg([10, 11])
    old["result"].update(trust="Use with care: CPU slowed by heat", mean=10.5)
    new = {**old, "hash": "new", "result": {**old["result"], "trust": "Trusted", "trust_reasons": [], "rejudged": ["was care"]}}
    assert not completes(new, old)


def test_todays_verdict_comes_from_the_numbers_and_the_file_keeps_its_own():
    from app.library.view import then_said
    from app.trust import verdict_today

    def result(scores=(100, 99, 98), group="gpu", unit="points", **over):
        r = {"trust": "Use with care: CPU slowed by heat", "scores": list(scores), "runs": len(scores),
             "metrics": {"tel_gpu0_limit_heat_avg": {"count": len(scores), "max": 0.0}}, **over}
        return {"test": {"id": "vkmark", "group": group, "unit": unit}, "result": r}
    assert verdict_today(result()) == "Trusted"
    kept = [result((100, 99, 96)), result((100, 102, 104), unit="s"), result((100, 99)), result(group="cpu"),
            result(trust="Run again: other programs were using the CPU; CPU slowed by heat"), result(trust="Trusted"),
            result(metrics={}), result(metrics={"tel_gpu0_limit_heat_avg": {"count": 2, "max": 0.0}}),
            result(metrics={"tel_gpu0_limit_heat_avg": {"count": 3, "max": 0.2}}), result(each={"a": [1, 2, 3]}), result(runs=4)]
    assert [verdict_today(p) for p in kept] == [""] * len(kept)
    assert then_said({}) == "" and "CPU heat limit" in then_said({"trust_then": "Use with care: CPU slowed by heat"})


def test_the_index_shows_both_verdicts_and_takes_an_original_back(tmp_path):
    import json
    from app.library import store
    from app.library.index import LibraryIndex
    from app.library.package import content_hash
    lib = tmp_path / "lib"
    lib.mkdir()
    store.open_library(lib, create=True)
    first = {"format": "detailsbench.library.package", "readable_by": 1, "package_id": "u_s1_vkmark", "created_at": "2026",
             "pc": {"unit_id": "u"}, "session": {"id": 1}, "attribution": {"part": "gpu", "part_key": "g"},
             "test": {"id": "vkmark", "group": "gpu", "unit": "points"},
             "result": {"trust": "Use with care: CPU slowed by heat", "scores": [100, 99, 98], "runs": 3, "mean": 99,
                        "metrics": {"tel_gpu0_limit_heat_avg": {"count": 3, "max": 0.0}}}}
    path = lib / "packages" / "u" / "s1" / "vkmark.json"
    path.parent.mkdir(parents=True)

    def write(p):
        path.write_text(json.dumps({**p, "hash": content_hash(p)}), encoding="utf-8")
    write({**first, "result": {**first["result"], "trust": "Trusted", "rejudged": ["was care"]}})      # the evening's file
    index = LibraryIndex(tmp_path / "i.db")
    index.refresh(lib)
    write(first)
    assert index.refresh(lib)["skipped"] == []
    r = index.results()[0]["result"]
    assert (r["trust"], r["trust_then"]) == ("Trusted", "Use with care: CPU slowed by heat") and "rejudged" not in r
    write({**first, "result": {**first["result"], "trust": "Trusted"}})
    assert "changed" in index.refresh(lib)["skipped"][0]


def library(tmp_path):
    from app.library.index import LibraryIndex
    from tests.test_library_store import export, run
    lib, outbox, index = tmp_path / "lib", tmp_path / "out", LibraryIndex(tmp_path / "i.db")
    lib.mkdir()
    store.open_library(lib, create=True)

    def add(test_id, *notes, score=5000.0):
        from app.library import package as pk
        runs = [dict(run(test_id, "gpu", score, note=n), is_manual=True) for n in notes]
        store.to_outbox(outbox, pk.build_packages(export(runs=runs))[0])
        assert store.send(outbox, lib)[1] == []
        index.refresh(lib)
        return sorted(p["test"]["id"] for p in index.results())
    return NS(lib=lib, index=index, add=add)


FIRST = "Corrected 2026-12-30: the test was not named (replaces result 1)"


def test_a_result_whose_test_was_corrected_leaves_the_library(tmp_path):
    """Owner 2026-12-31: 3DMark's runs corrected to Solar Bay stood in the library twice."""
    r = library(tmp_path)
    assert r.add("d3dmark", TWICE) == ["d3dmark"]
    assert r.add("d3dmark_steel_nomad", TWICE) == ["d3dmark", "d3dmark_steel_nomad"]        # another test: both stay
    old = next(r.lib.rglob("d3dmark.json"))
    as_written = old.read_bytes()
    assert r.add("d3dmark_solar_bay", f"{FIRST}; {TWICE}") == ["d3dmark_solar_bay", "d3dmark_steel_nomad"]
    assert old.read_bytes() == as_written
    gone = next(p for p in r.index.results(include_deleted=True) if p["test"]["id"] == "d3dmark")
    assert gone["deleted"]["at"] == "2026-12-30" and "solar_bay" in gone["deleted"]["reason"]
    store.write_event(r.lib, gone["package_id"], "restore", "fedcba9876543210")              # the way back
    r.index.refresh(r.lib)
    assert "d3dmark" in [p["test"]["id"] for p in r.index.results()]


def test_a_test_corrected_there_and_back_shows_the_last_one(tmp_path):
    r = library(tmp_path)
    second = "Corrected 2026-12-31: Score was 4, the test was Solar Bay (replaces result 2)"
    third = "Corrected 2026-12-31: the test was Steel Nomad, the unit was pts (replaces result 3)"
    r.add("d3dmark_solar_bay", f"{FIRST}; {TWICE}")
    assert r.add("d3dmark_steel_nomad", f"{FIRST}; {second}; {TWICE}") == ["d3dmark_steel_nomad"]
    assert r.add("d3dmark_solar_bay", f"{FIRST}; {second}; {third}; {TWICE}") == ["d3dmark_solar_bay"]


def test_with_automatic_adding_off_a_corrected_test_is_offered_too(tmp_path, monkeypatch):
    from app.library import sync
    from tests.test_library_store import export, run
    r = library(tmp_path)
    r.add("d3dmark", TWICE)
    now = export(runs=[dict(run("d3dmark_solar_bay", "gpu", 5000.0, note=f"{FIRST}; {TWICE}"), is_manual=True)])
    monkeypatch.setattr("app.export.build_session_export", lambda db, sid: now)
    monkeypatch.setattr(sync, "auto_setting", lambda d: False)
    monkeypatch.setattr(sync, "folder_setting", lambda d: r.lib)
    monkeypatch.setattr(sync, "INDEX", "i.db")
    assert sync.behind(None, 7, "d3dmark", tmp_path) == "d3dmark_solar_bay"
    assert sync.behind(None, 7, "d3dmark_time_spy", tmp_path) is None
