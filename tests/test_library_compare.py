"""Phase 5: parts of the results library side by side, and the comparison as an HTML report."""

import json
from pathlib import Path

import pytest

from app.library import compare


@pytest.fixture(scope="module")
def qapp():
    import sys
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


def pkg(part, test, mean, os="Windows 11", driver=None, date="2026-10-20T10:00:00", unit="points", runs=3,
        kind=None, version="6.4", fingerprint=None, deleted=None, name=None):
    return {"package_id": f"{part}_{test}_{date}_{driver}", "created_at": date, "deleted": deleted,
            "pc": {"unit_id": "u1", "os": {"name": os}},
            "session": {"id": 1, "created_at": date},
            "test": {"id": test, "name": name or test.title(), "unit": unit, "group": "cpu", "version": version,
                     "fingerprint": fingerprint},
            "attribution": {"part": "gpu", "part_key": part, "part_name": part.upper(), "kind": kind,
                            "context": {"driver": driver} if driver else {}},
            "result": {"mean": mean, "runs": runs, "scores": [mean] * runs, "accuracy": f"average of {runs}",
                       "noisy": False}}


def test_newest_driver_difference_and_best():
    results = [pkg("a", "bench", 100, driver="581.8", date="2026-10-22T10:00:00"),
               pkg("a", "bench", 120, driver="617.42", date="2026-10-01T10:00:00"),     # newer driver wins
               pkg("b", "bench", 150, driver="617.42"),
               pkg("b", "bench", 999, driver="617.42", deleted={"reason": "retest"})]   # deleted: left out
    out = compare.compare(results, ["a", "b"])
    assert [p["name"] for p in out["parts"]] == ["A", "B"]
    row, = out["rows"]
    assert [c["mean"] for c in row["cells"]] == [120, 150]
    assert row["cells"][0]["diff"] is None and row["cells"][1]["diff"] == pytest.approx(25.0)
    assert row["best"] == 1 and row["os"] == "Windows" and not row["notes"]


def _spread_pkg(pc, scores, **more):
    p = pkg("cpu" + pc, "bench", 100)
    p["pc"] = {"unit_id": pc, "os": {"name": "Windows 11"}}
    p["result"].update({"scores": scores, "runs": len(scores)}, **more)
    return p


def test_usual_spread_is_the_middle_of_the_pcs():
    """Lab step 3 item 5: runs 100 +- x differ x% (standard deviation of 3); one PC measured often or one bad day
    does not decide."""
    def runs(x):
        return [100 - x, 100, 100 + x]
    good = [_spread_pkg("a", runs(1)) for _ in range(6)] + [_spread_pkg("a", runs(30)),
                                                          _spread_pkg("b", runs(2)), _spread_pkg("c", runs(3))]
    found = compare.usual_spread(good, "bench")
    assert found["percent"] == pytest.approx(2) and (found["low"], found["high"]) == pytest.approx((1, 3))
    assert (found["results"], found["pcs"]) == (9, 3)
    assert found["noisy"]                       # 1.5, 2 and 2.5 without one of the PCs
    calm = good[:7] + [_spread_pkg("b", runs(1.2)), _spread_pkg("c", runs(0.2))]
    assert compare.usual_spread(calm, "bench")["percent"] == pytest.approx(1) and \
        not compare.usual_spread(calm, "bench")["noisy"]
    # a game's key names its settings; the test is the same one. Watts and efficiency have no runs of their own
    assert compare.usual_spread(good, "bench@abc#gpu") == found and compare.usual_spread(good, "bench:energy, CPU") is None
    # too little to say: another test, two PCs, four results
    assert compare.usual_spread(good, "other") is None and compare.usual_spread(good[:8], "bench") is None
    assert compare.usual_spread(good[5:], "bench") is None
    # not the test's own spread
    for bad in (_spread_pkg("d", runs(50), trust="Run again: other programs were using the CPU"),
                _spread_pkg("d", runs(50), power="mixed"), _spread_pkg("d", [90, 110]),
                _spread_pkg("d", runs(0), trust="Use with care: a frame limit held it at 60 FPS"),
                dict(_spread_pkg("d", runs(50)), deleted={"reason": "x"}), dict(_spread_pkg("d", runs(50)), old_session=True)):
        assert compare.usual_spread(good + [bad], "bench") == found


def test_rows_of_one_name_keep_their_order_at_every_start():
    """glmark2's scenes share one name; their rows changed places from one start of the app to the next, as Python
    orders a set anew each time (2026-12-22)."""
    ids = [f"glmark2_{i}" for i in range(12)]
    for order in (ids, ids[::-1]):
        rows = compare.compare([pkg(part, i, 100, name="glmark2") for i in order for part in "ab"], ["a", "b"])["rows"]
        assert [r["key"][0] for r in rows] == sorted(ids)


def test_time_is_lower_is_better_and_windows_apart_from_linux():
    results = [pkg("a", "render", 50, unit="s"), pkg("b", "render", 40, unit="s"),
               pkg("a", "render", 45, unit="s", os="Fedora Linux 44")]
    rows = compare.compare(results, ["a", "b"])["rows"]
    assert [(r["os"], r["all"]) for r in rows] == [("Windows", True), ("Linux", False)]   # both parts first
    assert rows[0]["lower_is_better"] and rows[0]["best"] == 1
    assert rows[1]["cells"][1] is None and rows[1]["best"] is None


def test_what_does_not_compare_cleanly_is_said():
    results = [pkg("a", "bench", 100, runs=1, version="6.3"), pkg("b", "bench", 110, version="6.4"),
               pkg("a", "notes", None, kind="info"), pkg("b", "load", 99.0, kind="stress")]
    row, = compare.compare(results, ["a", "b"])["rows"]          # text and load checks are not lined up
    assert "low confidence (one run, or imported): A" in row["notes"]
    assert "another benchmark version: not the same test" in row["notes"]


def test_imported_names_lose_the_os_and_the_report_stands_alone():
    results = [pkg("a", "gb", 900, name="Geekbench 6 - Linux", os="Linux"),
               pkg("b", "gb", 1000, name="Geekbench 6 - Linux", os="Linux")]
    out = compare.compare(results, ["a", "b"], names={"b": "<Pi> 5"})
    assert out["rows"][0]["test"] == "Geekbench 6"
    page = compare.report_html(out, now="2026-10-24 12:00")
    assert "&lt;Pi&gt; 5" in page and "<Pi>" not in page                    # the owner's names are escaped
    assert "Geekbench 6" in page and "+11.1%" in page and "higher is better" in page
    assert "http" not in page                                               # nothing loaded from the web


def test_compare_screen_and_report(qapp, tmp_path):
    from app.ui.library_tab import LibraryTab
    results = [pkg("a", "bench", 100), pkg("b", "bench", 150)]

    class Index:
        def results(self, include_deleted=False):
            return results

        def names(self):
            return {}

        def info(self):
            return {}

        def stamp(self):
            return None
    opened = []
    tab = LibraryTab(lambda: tmp_path, save_as=lambda start: str(tmp_path / "c.html"), opener=opened.append)
    tab._index = lambda: Index()
    tab.refresh()
    gpus = next(tab.tree.topLevelItem(i) for i in range(tab.tree.topLevelItemCount())
                if tab.tree.topLevelItem(i).text(0) == "Graphics cards")
    assert not tab.compare_btn.isEnabled()
    gpus.child(0).setSelected(True)
    assert not tab.compare_btn.isEnabled()                                # two or more
    gpus.child(1).setSelected(True)
    assert tab.compare_btn.isEnabled()
    tab.load()                                                            # a reload keeps the choice
    assert tab.compare_btn.isEnabled()
    tab.compare()
    item = tab.compare_table.topLevelItem(0)
    assert item.text(2) == "100 points" and item.text(3) == "150 points (+50.0% · real)" and item.font(3).bold()
    assert not tab.open_btn.isEnabled()
    tab.save_report()
    assert (tmp_path / "c.html").read_text(encoding="utf-8").startswith("<!doctype html>")
    tab.open_report()
    assert opened == [tmp_path / "c.html"]
    tab.clear_compare()                                                   # owner: empty it when done
    assert tab.compared is None and tab.compare_table.topLevelItemCount() == 0
    assert len(tab._selected_parts()) <= 1 and not tab.compare_btn.isEnabled() and not tab.open_btn.isEnabled()


# ── phase 6: sessions from before the parts record ──

OLD_ENV = {"cpu": {"value": "Intel(R) Core(TM) Ultra 9 275HX"},
           "gpu": {"value": ["Intel(R) Graphics", "NVIDIA GeForce RTX 5090 Laptop GPU"]},
           "os_name": {"value": "Windows 11 Professional"}, "os_build": {"value": "26300.9711"},
           "ram_gb": {"value": 95.4}}


def test_an_old_session_of_this_pc_is_filed_under_its_parts_with_the_driver_unknown():
    from app.library import legacy
    from tests.test_library_store import HW
    hw = legacy.hardware({"environment": OLD_ENV, "session": {"created_at": "2026-10-18T13:45:00"}}, HW)
    assert hw["unit_id"] == HW["unit_id"] and hw["gpus"][0]["driver"] is None
    assert hw["gpus"][0]["power_limit_w"] == 175.0                     # owner: always at 175 W
    assert hw["os"]["name"] == "Windows 11 Professional" and HW["gpus"][0]["driver"] == "617.42"   # a copy


def test_an_old_session_of_another_pc_is_a_build_of_its_parts():
    from app.library import legacy
    from tests.test_library_store import HW
    env = dict(OLD_ENV, cpu={"value": "AMD Ryzen 9 9950X"}, gpu={"value": ["NVIDIA GeForce RTX 4090"]})
    hw = legacy.hardware({"environment": env, "session": {"created_at": "2026-10-18T13:45:00"}}, HW)
    assert hw["unit_id"].startswith("older-") and hw["gpus"] == [{"name": "NVIDIA GeForce RTX 4090",
                                                                   "vendor_id": "10de"}]
    assert legacy.hardware({"environment": {}}, HW) is None             # not even the processor: left out


def test_add_earlier_takes_old_sessions_marked_driver_unknown(tmp_path, monkeypatch):
    import app.export
    from app.library import legacy, package as pk, store, sync
    from tests.test_library_store import HW, export, run
    gpu_runs = [run("vkmark", "gpu", 900.0), run("vkmark", "gpu", 910.0)]
    monkeypatch.setattr(app.export, "build_session_export", lambda db, sid: export(hw=None, runs=gpu_runs))

    class Db:
        def get_sessions(self):
            return [{"id": 7}]

        def get_session_manifest(self, sid):
            return {"environment": OLD_ENV, "session": {"created_at": "2026-10-18T13:45:00"}}
    data = tmp_path / "data"
    data.mkdir()
    text = sync.add_earlier(Db(), data, this_pc=HW)
    assert "1 of them from before the parts record (driver unknown)" in text
    path, = store.waiting(data / sync.OUTBOX)
    made = json.loads(Path(path).read_text(encoding="utf-8"))
    assert pk.check(made) is None and made["old_session"]                # the hash is made again
    a = made["attribution"]
    assert a["variant"].endswith("@ 175 W") and a["context"]["driver"] is None
    assert legacy.NOTE in a["guessed"]


def test_compare_takes_an_old_result_only_where_nothing_newer_is_there():
    old = dict(pkg("a", "bench", 90, date="2026-10-18T10:00:00"), old_session=True)
    new = pkg("a", "bench", 100, driver="617.42", date="2026-10-01T10:00:00")
    only_old = dict(pkg("a", "other", 50), old_session=True)
    rows = compare.compare([old, new, only_old, pkg("b", "bench", 120), pkg("b", "other", 60)], ["a", "b"])["rows"]
    bench = next(r for r in rows if r["test"] == "Bench")
    other = next(r for r in rows if r["test"] == "Other")
    assert bench["cells"][0]["mean"] == 100 and not any("driver unknown" in n for n in bench["notes"])
    assert "driver unknown (older session): A" in other["notes"]


def test_windows_against_linux_on_one_device():
    results = [pkg("a", "gb", 1000), pkg("a", "gb", 1100, os="Ubuntu 24.04"), pkg("a", "only_win", 5)]
    out = compare.os_compare(results, "a")
    assert [p["name"] for p in out["parts"]] == ["A (Windows)", "A (Linux)"]
    gb = next(r for r in out["rows"] if r["test"] == "Gb")
    assert gb["os"] == "Windows vs Linux" and gb["cells"][1]["diff"] == pytest.approx(10.0) and gb["best"] == 1
    assert "The same part on Windows and on Linux." in compare.report_html(out)


# ── one part across drivers, ranking, filters (owner, 2026-10-25) ──

def test_one_part_across_its_drivers_oldest_first():
    results = [pkg("a", "bench", 100, driver="581.8"), pkg("a", "bench", 90, driver="617.42"),
               dict(pkg("a", "bench", 95, date="2026-10-01T10:00:00"), old_session=True)]
    out = compare.drivers_compare(results, "a")
    assert [p["name"] for p in out["parts"]] == ["driver unknown", "Driver 581.8", "Driver 617.42"]
    row, = out["rows"]
    assert row["cells"][2]["diff"] == pytest.approx((90 - 95) / 95 * 100) and row["best"] == 1   # a drop: minus
    assert out["title"] == "A: driver unknown vs Driver 581.8 vs Driver 617.42"
    assert "oldest first" in compare.report_html(out)


def test_ranking_best_first_and_set_aside_left_out():
    wsl = pkg("d", "render", 1, unit="s")
    wsl["attribution"]["flags"] = ["WSL"]
    results = [pkg("a", "render", 50, unit="s"), pkg("b", "render", 40, unit="s"), pkg("c", "render", 60, unit="s"),
               pkg("a", "render", 30, unit="s", os="Ubuntu 24.04"), wsl]
    keys = dict(compare.tests(results))
    assert keys[("render", "Windows", "s")] == "Render (Windows)"
    out = compare.ranking(results, ("render", "Windows", "s"))
    assert [p["name"] for p in out["parts"]] == ["B", "A", "C"]                 # time: less is better
    assert out["set_aside"] == 1 and out["rows"][0]["cells"][1]["diff"] == pytest.approx(25.0)
    assert out["pcs"] == ["u1", "u1", "u1"]


def test_filters_by_os_and_kind():
    laptop = pkg("a", "x", 1)
    laptop["pc"]["device"] = {"kind": "laptop"}
    board = pkg("b", "x", 2, os="Debian 12")
    results = [laptop, board]
    assert compare.filtered(results, "Linux") == [board]
    assert compare.filtered(results, kind="laptop") == [laptop]
    assert compare.filtered(results, kind="") == [board]                     # kind not recorded
    assert compare.filtered(results) == results


def test_screen_drivers_ranking_and_filters(qapp, tmp_path):
    from app.ui.library_tab import LibraryTab
    laptop = pkg("a", "bench", 100, driver="581.8")
    laptop["pc"]["device"] = {"kind": "laptop"}
    results = [laptop, pkg("a", "bench", 120, driver="617.42"), pkg("b", "bench", 150, os="Fedora Linux 44")]

    class Index:
        def results(self, include_deleted=False):
            return results

        def names(self):
            return {}

        def info(self):
            return {}

        def stamp(self):
            return None
    tab = LibraryTab(lambda: tmp_path, save_as=lambda start: "", opener=lambda p: None)
    tab._index = lambda: Index()
    tab.refresh()
    assert [tab.kind_filter.itemText(i) for i in range(tab.kind_filter.count())] == [
        "All devices", "Laptops", "Kind not recorded"]
    gpus = next(tab.tree.topLevelItem(i) for i in range(tab.tree.topLevelItemCount())
                if tab.tree.topLevelItem(i).text(0) == "Graphics cards")
    gpus.child(0).setSelected(True)
    assert tab.drivers_btn.isEnabled()
    tab.compare_drivers()
    assert tab.compare_table.headerItem().text(2) == "Driver 581.8"
    assert tab.compare_table.topLevelItem(0).text(3) == "120 points (+20.0% · real)"
    tab.rank_test.setCurrentIndex(tab.rank_test.findText("Bench (Windows)"))
    tab.rank()
    first = tab.compare_table.topLevelItem(0)
    assert first.text(0) == "1" and first.text(1) == "A" and first.text(4) == "best"
    tab.os_filter.setCurrentIndex(tab.os_filter.findData("Linux"))           # only Linux: part A is gone
    assert gpus is not None and [tab.rank_test.itemText(i) for i in range(tab.rank_test.count())] == ["Bench (Linux)"]
    tab.kind_filter.setCurrentIndex(tab.kind_filter.findData("laptop"))
    assert tab.rank_test.count() == 0 and not tab.rank_btn.isEnabled()


def test_stress_is_compared_by_power_with_no_best():
    def stress(part, cpu, gpu):
        p = pkg(part, "stress_cpu_gpu", 90.0, unit="%", kind="stress", name="Stress CPU+GPU")
        p["result"]["metrics"] = {"tel_cpu_package_power_avg": {"mean": cpu}, "tel_cpu_package_power_max": {"mean": cpu + 50},
                                  "tel_gpu0_power_avg": {"mean": gpu}}
        return p
    results = [stress("a", 60.0, 150.0), stress("b", 80.0, 120.0)]
    rows = compare.compare(results, ["a", "b"])["rows"]
    assert [r["test"] for r in rows] == ["Stress CPU+GPU: CPU + GPU power, average", "Stress CPU+GPU: CPU power, average",
                                         "Stress CPU+GPU: CPU power, peak", "Stress CPU+GPU: GPU power, average"]
    assert [c["mean"] for c in rows[0]["cells"]] == [210.0, 200.0]
    assert all(r["best"] is None and r["no_best"] for r in rows)
    assert "power drawn: no best" in compare.report_html({"title": "t", "parts": [], "rows": rows})
    key = ("stress_cpu_gpu:CPU + GPU power, average", "Windows", "W")
    assert key in dict(compare.tests(results))
    assert [p["name"] for p in compare.ranking(results, key)["parts"]] == ["A", "B"]


def test_other_settings_reads_only_real_settings_not_fields_added_later():
    """Owner, 2026-11-17: architecture, comparable_to_native: true and the drive split a test into 'other settings'
    (32 tests in the library); only the model, the AI model, the stress length and emulated are settings."""
    def with_settings(part, settings):
        p = pkg(part, "bench", 100)
        p["test"].update(settings=settings, fingerprint="saved-" + part)      # older packages hashed every field
        return p
    old = with_settings("a", {"version": "6.4"})
    new = with_settings("b", {"version": "6.4", "architecture": "x64", "comparable_to_native": True,
                              "drive": {"model": "Lexar SSD NM7A1 512GB"}})
    row, = compare.compare([old, new], ["a", "b"])["rows"]
    assert "other settings: not the same test" not in row["notes"]
    for settings in ({"stress_minutes": 10.0}, {"model": "qwen/qwen3.5-4b"}, {"comparable_to_native": False}):
        row, = compare.compare([old, with_settings("b", {"version": "6.4", **settings})], ["a", "b"])["rows"]
        assert "other settings: not the same test" in row["notes"]
    edge = with_settings("b", {"version": "6.4"})           # one browser since 2027-01-02: an older Edge result is
    edge["attribution"]["context"] = {"browser": "Edg/157.0"}                         # not like a Google Chrome one
    row, = compare.compare([old, edge], ["a", "b"])["rows"]
    assert "other settings: not the same test" in row["notes"]


def test_the_power_mode_stands_beside_each_ranked_result():
    """Owner 2026-12-24: Balanced and Best performance share a ranking, so each result says its own mode."""
    results = [pkg("a", "render", 50), pkg("b", "render", 40), pkg("c", "render", 30)]
    results[0]["result"]["power_mode"], results[1]["result"]["power_mode"] = "Best performance", "Balanced"
    row, = compare.ranking(results, ("render", "Windows", "points"))["rows"]
    assert [c["power_mode"] for c in row["cells"]] == ["Power mode: Best performance", "Power mode: Balanced", ""]
    assert row["cells"][1]["variant"] == "Power mode: Balanced"             # the Advanced table and the report
    assert "another power mode: Balanced / Best performance" in row["notes"]
    results[0]["result"]["power_mode"] = "Balanced"
    row, = compare.ranking(results, ("render", "Windows", "points"))["rows"]
    assert not [n for n in row["notes"] if "power mode" in n]


def test_battery_results_rank_only_with_battery_results_in_the_same_power_mode():
    """Owner 2026-12-13 (replaces 'never on battery', 2026-10-21): battery has its own ranking, by power mode."""
    def on(part, mean, power=None, mode=None, flags=()):
        p = pkg(part, "render", mean, unit="s")
        p["result"].update({"power": power, "power_mode": mode})
        p["attribution"]["flags"] = list(flags)
        return p
    results = [on("a", 50, "charger"), on("b", 40), on("c", 90, "battery", "Balanced", ["on battery"]),
               on("d", 70, "battery", "Balanced", ["on battery"]), on("e", 60, "battery", "Best performance"),
               on("f", 10, "mixed"), on("g", 80, flags=["on battery"])]            # g: an older battery result
    keys = dict(compare.tests(results))
    assert keys[("render", "Windows", "s", "battery · Balanced")] == "Render (Windows, on battery · Balanced)"
    plugged = compare.ranking(results, ("render", "Windows", "s"))
    assert [p["name"] for p in plugged["parts"]] == ["B", "A"] and plugged["set_aside"] == 1      # f changed
    balanced = compare.ranking(results, ("render", "Windows", "s", "battery · Balanced"))
    assert [p["name"] for p in balanced["parts"]] == ["D", "C"] and balanced["title"].endswith("on battery · Balanced)")
    assert [p["name"] for p in compare.ranking(results, ("render", "Windows", "s", "battery · mode unknown"))["parts"]] \
        == ["G"]


def test_an_ai_model_split_between_card_and_memory_is_ranked_apart():
    """Owner 2026-12-14: a model that did not fit on the card (or ran with LM Studio's saved settings) never shares a
    ranking with one all on the card; a result without these keys keeps its old fingerprint."""
    from app.library.package import fingerprint_of
    base = {"model": "pcbm-llama_benchy_qwen38_27b"}
    plain = fingerprint_of("llama_benchy_qwen38_27b", base)
    split = fingerprint_of("llama_benchy_qwen38_27b", {**base, "model_placement": "split: graphics card + PC memory"})
    saved = fingerprint_of("llama_benchy_qwen38_27b", {**base, "lmstudio_saved": "numCpuExpertLayersRatio = 1"})
    assert len({plain, split, saved}) == 3


def _bc250(mean, date, usable, graphics, kernel, used=None):
    p = pkg("cpu:bc250", "sevenzip", mean, os="Bazzite", date=date)
    p["pc"].update(unit_id="f84e", memory={"installed_gb": None, "usable_gb": usable, "graphics_mb": [graphics]},
                   os={"name": "Bazzite", "version": "45", "kernel": kernel})
    p["used"] = used
    return p


def test_a_pc_with_two_setups_shows_both_the_change_and_which_one_is_compared():
    # owner 2026-12-16: the BC-250 with 512 MB of graphics memory (14.8 GB RAM) and with 6 GB (9.4 GB RAM)
    from app.library import view
    old = _bc250(48680, "2026-12-15T00:52:27", 14.8, 512, "7.3.6")
    new = _bc250(46034, "2026-12-16T14:38:12", 9.4, 6144, "7.3.8")
    rows = {r["date"][:10]: r for r in view.rows([old, new], "cpu:bc250")}
    assert rows["2026-12-16"]["in_comparisons"] is True and rows["2026-12-15"]["in_comparisons"] is False
    assert rows["2026-12-16"]["notes"].startswith("USED to compare with other PCs")
    assert "another setup: NOT used" in rows["2026-12-15"]["notes"]
    assert ("setup changed since 2026-12-15: RAM usable 14.8 GB -> 9.4 GB, graphics memory 512 MB -> 6144 MB, "
            "kernel 7.3.6 -> 7.3.8; -5.4% vs then") in rows["2026-12-16"]["notes"]
    assert compare.ranking([old, new], ("sevenzip", "Linux", "points"))["rows"][0]["cells"][0]["mean"] == 46034
    old["used"] = "2026-12-16T15:00:00"             # "Use to compare" on the older setup
    rows = {r["date"][:10]: r for r in view.rows([old, new], "cpu:bc250")}
    assert rows["2026-12-15"]["in_comparisons"] is True and rows["2026-12-16"]["in_comparisons"] is False
    assert compare.ranking([old, new], ("sevenzip", "Linux", "points"))["rows"][0]["cells"][0]["mean"] == 48680
    same = _bc250(46100, "2026-12-16T16:00:00", 9.4, 6144, "7.3.8")      # same setup again: no mark
    rows = view.rows([new, same], "cpu:bc250")
    assert all(r["in_comparisons"] is None and "setup changed" not in r["notes"] for r in rows)


def _runs(part, scores, **kw):
    p = pkg(part, "bench", sum(scores) / len(scores), runs=len(scores), **kw)
    p["result"]["scores"] = scores
    return p


def test_the_best_mark_and_the_places_need_a_real_lead():
    a, b, c, d = (_runs("a", [100.0, 100.4, 99.6]), _runs("b", [101.0, 101.4, 100.6]), _runs("c", [90.0, 90.3, 89.7]),
                  _runs("d", [80.0]))
    row, = compare.compare([a, b], ["a", "b"])["rows"]
    assert row["best"] is None and row["cells"][1]["difference"]["word"] == "too close to call"
    row, = compare.compare([a, c], ["a", "c"])["rows"]
    assert row["best"] == 0 and row["lead"]["word"] == "real" and row["lead"]["percent"] > 0
    out = compare.ranking([a, b, c, d], ("bench", "Windows", "points"))
    assert [p["name"] for p in out["parts"]] == ["B", "A", "C", "D"] and out["places"] == ["1=", "1=", "3", "4"]
    row, = compare.compare([a, d], ["a", "d"])["rows"]
    assert row["best"] is None and "-20.0% · not known (1 run)" in compare.report_html(
        compare.compare([a, d], ["a", "d"]))
    page = compare.report_html(compare.compare([a, c], ["a", "c"]))
    assert "-10.0% · real" in page and "95% interval -10." in page


def test_a_lead_in_time_is_counted_as_speed():
    from app.ui.results_page import faster_text
    row, = compare.compare([_runs("a", [50.0, 50.1, 49.9], unit="s"), _runs("b", [40.0, 40.1, 39.9], unit="s")],
                           ["a", "b"])["rows"]
    assert row["best"] == 1 and round(row["lead"]["percent"]) == 25
    assert faster_text(row, ["A", "B"]) == "B <b>25% faster</b> · real"


def test_llama_benchy_with_other_settings_is_another_test():
    """Owner 2026-12-27: five requests at once (187.0) and one (167.0) had one line in the library."""
    from app.library import view

    def ai(part, mean, pp, tg, at, date, model="qwen/qwen3.5-4b"):
        p = pkg(part, "llama_benchy", mean, date=date, unit="tok/s", name="llama-benchy (LM Studio)", fingerprint="f")
        p["run"] = {"ai": {"model": model, "pp": pp, "tg": tg, "speculative": "MTP off"}} if pp else {}
        p["test"]["settings"] = {"model": model}
        p["result"]["metrics"] = {f"tg_tok_s@{at}": {"mean": mean}}
        return p
    one = ai("a", 167.0, 512, 128, "d0_c1", "2026-12-14T17:14:00")
    five = ai("a", 187.0, 1024, 512, "d2048_c5", "2026-12-27T00:42:00")
    other = ai("b", 80.0, 512, 128, "d0_c1", "2026-12-20T10:00:00")
    old = ai("a", 147.5, None, None, "d5_c10", "2026-10-24T13:34:00")
    out = compare.compare([one, five, other, old], ["a", "b"])["rows"]
    both, = [r for r in out if all(r["cells"])]
    assert [c["mean"] for c in both["cells"]] == [167.0, 80.0]
    assert both["test"] == "llama-benchy (LM Studio): qwen/qwen3.5-4b, 512 + 128 tokens, depth 0, 1 at once, MTP off"
    assert len(out) == 3
    names = {r["test"] for r in view.rows([one, five, old], "a")}
    assert len(names) == 3 and any("tokens not recorded, depth 5, 10 at once" in n for n in names)
    assert view.ai_settings(pkg("a", "llama_benchy_qwen35_4b", 1.0)) == ""      # a fixed test: always the same


def test_remote_desktop_is_no_other_setup():
    """Owner 2026-12-27: Windows lists Remote Desktop's adapter as a card; its driver marked the result "another setup"."""
    from app.library import view
    a, b = _bc250(100, "2026-12-15T00:52:27", 14.8, 512, "7"), _bc250(101, "2026-12-16T14:38:12", 14.8, 512, "7")
    a["run"] = {"gpu_drivers": ["NVIDIA RTX 621.47"]}
    b["run"] = {"gpu_drivers": ["Microsoft Remote Display Adapter 10.0.26100.10068", "NVIDIA RTX 621.47"]}
    assert all(r["in_comparisons"] is None and "setup changed" not in r["notes"] for r in view.rows([a, b], "cpu:bc250"))
