"""Each score of a test that gives several is its own line in the library, with its own verdict (owner 2026-12-25)."""

import statistics

import pytest

from app.library import compare, view
from app.library.scores import split


@pytest.fixture(scope="module")
def qapp():
    import sys
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication(sys.argv)


def metric(values, unit):
    return {"count": len(values), "mean": statistics.mean(values), "min": min(values), "max": max(values),
            "unit": unit, "mixed_units": False}


def disk(trust="Trusted", main=(6750, 6752, 6754), read4k=(182843, 207951, 207105), unit="u1", part="ssd"):
    """A DiskSpd result as the library keeps it: only the main score's runs, of the others the lowest, average and
    highest."""
    return {"package_id": f"{unit}_diskspd", "created_at": "2026-12-03T10:00:00", "deleted": None,
            "pc": {"unit_id": unit, "os": {"name": "Windows 11"}}, "session": {"id": 1, "created_at": "2026-12-03T10:00:00"},
            "test": {"id": "diskspd", "name": "DiskSpd (storage, 4 tests)", "unit": "MiB/s", "group": "storage"},
            "attribution": {"part": "storage", "part_key": part, "part_name": part, "kind": None, "context": {}},
            "result": {"mean": statistics.mean(main), "runs": len(main), "scores": list(main), "trust": trust,
                       "cv_percent": 100 * statistics.stdev(main) / statistics.mean(main), "noisy": False,
                       "accuracy": "average of 3",
                       "metrics": {"seq1m_q8t1_write_mib_s": metric([6200, 6207, 6214], "MiB/s"),
                                   "rnd4k_q32t1_read_iops": metric(read4k, "IOPS"),
                                   "rnd4k_q32t1_write_iops": metric([150000, 150100, 150200], "IOPS")}}}


def trust_of(results):
    return {p["test"]["name"].rpartition(": ")[2]: p["result"]["trust"] for p in results}


def test_only_the_score_whose_runs_differ_is_used_with_care():
    kept = disk()
    lines = split([kept])
    assert trust_of(lines) == {"Sequential read": "Trusted", "Sequential write": "Trusted",
                               "4K read": "Use with care: runs differ 7.2%", "4K write": "Trusted"}
    read = lines[2]
    assert read["result"]["scores"] == pytest.approx([182843, 207105, 207951])       # three runs follow exactly
    assert read["test"]["unit"] == "IOPS" and kept["result"]["trust"] == "Trusted"   # what is kept stays as it was
    assert len({p["package_id"] for p in lines}) == 4


def test_a_reason_about_the_whole_run_stays_on_every_score():
    lines = split([disk("Run again: other programs were using the CPU; runs differ 4.0%; and 1 more")])
    assert set(trust_of(lines).values()) == {
        "Run again: other programs were using the CPU; and 1 more",
        "Run again: other programs were using the CPU; runs differ 7.2%; and 1 more"}


def test_the_main_scores_spread_stays_off_the_others():
    lines = split([disk("Use with care: runs differ 10.0%; 1 run(s) failed", main=(90, 100, 110), read4k=(100, 100, 101))])
    assert trust_of(lines) == {"Sequential read": "Use with care: runs differ 10.0%; 1 run(s) failed",
                               "Sequential write": "Use with care: 1 run(s) failed",
                               "4K read": "Use with care: 1 run(s) failed", "4K write": "Use with care: 1 run(s) failed"}


def test_a_newer_result_names_the_score_and_keeps_every_run():
    p = disk("Use with care: 4K read: runs differ 7.2%; typed score; ran emulated; and 1 more")
    p["result"].update(trust_reasons=["4K read: runs differ 7.2%", "typed score", "ran emulated", "power mode changed"],
                       each={"4K read": [182843, 207951, 207105]})
    said = trust_of(split([p]))
    assert said["Sequential read"] == "Use with care: typed score; ran emulated; power mode changed"
    assert said["4K read"].startswith("Use with care: runs differ 7.2%; typed score")
    assert split([p])[2]["result"]["scores"] == [182843, 207951, 207105]


@pytest.mark.parametrize("values, said", [([100, 100, 100.5, 101, 101], "Trusted"),
                                          ([90, 90, 100, 110, 110], "Use with care: runs differ 7.1% or more"),
                                          ([100, 103, 104, 104, 107], "Use with care: runs may differ up to 3.4%")])
def test_five_runs_kept_without_each_run_say_only_what_is_known(values, said):
    line = split([disk(read4k=values)])[2]
    assert line["result"]["trust"] == said and line["result"]["scores"] == []
    assert line["result"]["cv_percent"] is None


def test_other_results_stay_one_line():
    one = disk()
    one["test"] = dict(one["test"], id="ycruncher", name="y-cruncher")
    imported = disk(unit="imported-x")
    imported["result"].update(metrics={}, scores=[], runs=None)
    assert split([one]) == [one] and split([imported]) == [imported]
    no_verdict = disk()
    del no_verdict["result"]["trust"]                        # an old result kept none: none is made up
    assert trust_of(split([no_verdict]))["Sequential write"] == ""


def test_blender_scenes_do_not_stand_among_the_public_totals():
    from app import blender_public
    p = disk()
    p["test"] = dict(p["test"], id="blender_benchmark", name="Blender")
    p["result"]["public"] = {"low": 1, "high": 2}
    p["result"]["metrics"] = {f"samples_per_minute@{s}": metric([10, 10, 10], "spm")
                              for s in ("monster", "junkshop", "classroom")}
    lines = split([p])
    assert [x["test"]["name"] for x in lines][1:] == ["Blender: Classroom", "Blender: Junkshop", "Blender: Monster"]
    assert all(blender_public.of(x) is None for x in lines[1:])


def test_each_score_ranks_by_itself():
    lines = split([disk(), disk(unit="u2", part="other", read4k=(300000, 300000, 300000))])
    found = compare.ranking(lines, ("diskspd/4K read", "Windows", "IOPS"))
    assert [p["key"] for p in found["parts"]] == ["other", "ssd"]
    assert len(view.by_test(view.rows(lines, "ssd"))) == 4


def test_results_page_shows_each_score_and_counts_the_test_once(qapp):
    from types import SimpleNamespace
    from app.ui.results_page import ResultsPage
    page = ResultsPage.__new__(ResultsPage)
    page.library = SimpleNamespace(results=[disk()], names={})
    assert len(ResultsPage._results(page)) == 4
    assert ResultsPage._parts(page)["storage"][0]["results"] == 1
    page.library.results = [disk(), disk(unit="u2")]
    assert len(ResultsPage._results(page)) == 8


def test_the_window_of_a_rebuilt_score_does_not_number_its_runs(qapp):
    from PySide6.QtWidgets import QLabel
    from app.ui.results_page import ResultDialog
    lines = [x["result"] for x in split([disk(read4k=(100, 101, 103)), disk(read4k=(90, 90, 100, 110, 110))])]
    shown = [{"value": "1", "scores": r["scores"], "tiles": r["tiles"], "runs": r["runs"], "cv": r["cv_percent"]}
             for r in (lines[2], lines[6])]
    dialog = ResultDialog("x", shown)
    texts = [w.text() for w in dialog.findChildren(QLabel)]
    assert not [t for t in texts if t.startswith("Run ")] and texts.count("Lowest") == 2 and texts.count("Middle") == 1
    assert dialog.cards[1] == "It ran 5 times. Only the lowest and the highest run were kept."


def test_a_new_package_keeps_the_runs_of_every_score(tmp_path):
    from app.database import Database
    from app.export import build_session_export
    from app.library import package
    from tests.test_library_attribution import LAPTOP
    db = Database(str(tmp_path / "r.db"))
    sid = db.create_session("Automated")
    for i, single in enumerate((2000.0, 2300.0, 2010.0), 1):
        rid = db.create_result(sid, "geekbench7_cpu", "cpu", 20000.0 + i, unit="points", run_index=i)
        db.save_result_metrics(rid, {"single_core_score": (single, "points")})
    export = build_session_export(db, sid)
    export["manifest"] = {"environment": {"hardware": LAPTOP},
                          "benchmarks": [{"name": "geekbench7_cpu", "display_name": "Geekbench 7 (CPU)"}]}
    (pkg,), _ = package.build_packages(export, now="2026-12-25T10:00:00")
    assert pkg["result"]["each"] == {"Single-Core": [2000.0, 2300.0, 2010.0]} and package.check(pkg) is None
    said = trust_of(split([pkg]))
    assert "runs differ" not in said["Multi-Core"] and "runs differ 8.1%" in said["Single-Core"]


def test_a_geekbench_ai_score_is_not_judged_by_the_other_two(tmp_path):
    from app import trust
    from app.library.package import _each_score
    from tests.test_geekbench_ai import _session
    export = _session(tmp_path, "geekbench_ai_cpu_onnx", "cpu", {})
    for r, half in zip(export["runs"], (1000.0, 2000.0)):
        r["metrics"]["half_precision_score"]["value"] = half
    whole, _ = _each_score(export)
    text = {k: trust.verdict(whole, f"geekbench_ai_cpu_onnx_{k}")["text"] for k in ("quantized", "half")}
    assert "runs differ" not in text["quantized"] and "runs differ 47.1%" in text["half"]


def test_a_result_judged_by_its_average_keeps_that_rule_on_every_line():
    p = disk("Use with care: 4K read: average known only to ±17.7%; typed score", main=(100, 102, 105))
    p["result"].update(trust_rule="average", each={"Sequential write": [100, 100, 101], "4K write": [100, 102, 105],
                                                   "4K read": [182843, 207951, 207105]},
                       trust_reasons=["4K read: average known only to ±17.7%", "typed score"])
    assert trust_of(split([p])) == {
        "Sequential read": "Use with care: average known only to ±6.1%; typed score",      # they differ 2.5 % only
        "Sequential write": "Use with care: typed score",
        "4K read": "Use with care: average known only to ±17.8%; typed score",
        "4K write": "Use with care: average known only to ±6.1%; typed score"}


def test_single_core_is_listed_before_multi_core():
    """As on Geekbench's own page (owner 2026-12-28); everything else stays by name."""
    rows = [{"test": t, "date": ""} for t in ("Geekbench 7 (CPU): Multi-Core", "Speedometer", "7-Zip",
                                              "Geekbench 7 (CPU): Single-Core")]
    assert [t for t, _ in view.by_test(rows)] == ["7-Zip", "Geekbench 7 (CPU): Single-Core",
                                                  "Geekbench 7 (CPU): Multi-Core", "Speedometer"]
