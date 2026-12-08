"""Plan 3.2: score per watt and energy per run (app/efficiency.py), in the library's compare and the report."""
import pytest

from app import efficiency as eff
from app.library import compare
from tests.test_library_compare import pkg


def run(score, cpu=None, gpu=None, plug=None, seconds=60, unit="pts"):
    m = {k: {"value": v} for k, v in ((eff.CPU, cpu), (eff.GPU, gpu), (eff.PLUG, plug)) if v is not None}
    return {"score": score, "unit": unit, "duration_seconds": seconds, "metrics": m}


def value(r, key):
    return ((r.get("metrics") or {}).get(key) or {}).get("value")


def test_run_value_rules():
    assert eff.run_value(1000, "pts", 50, 60) == 20
    assert eff.run_value(100, "s", 36, None) == pytest.approx(1.0)          # 36 W x 100 s = 1 Wh
    assert eff.run_value(1000, "pts", 50, 5) is None                        # under 10 s
    assert eff.run_value(5, "s", 50) is None
    assert eff.run_value(1000, "pts", 0.5, 60) is None                      # under 1 W
    assert eff.run_value(None, "pts", 50, 60) is None and eff.run_value(1000, "pts", None, 60) is None


def test_median_parts_and_half_runs():
    runs = [run(1000, cpu=50, plug=100), run(1100, cpu=50, plug=None), run(900, cpu=50, plug=None)]
    found = eff.efficiency("cpu", "pts", runs, value)
    assert [e["part"] for e in found] == ["CPU"]                            # plug in 1 of 3 runs: no number
    assert found[0]["value"] == 20 and found[0]["unit"] == "pts/W" and not found[0]["lower"]
    assert eff.efficiency("stress", "pts", runs, value) == []
    ai = [run(30, cpu=40, gpu=10, unit="tok/s")] * 2
    assert eff.efficiency("ai", "tok/s", ai, value)[0]["part"] == "graphics card"
    assert eff.efficiency("ai", "tok/s", ai, value, gpu_idle=True)[0]["part"] == "CPU"
    t = eff.efficiency("cpu", "s", [run(200, cpu=36)] * 3, value)[0]
    assert t["unit"] == "Wh" and t["lower"] and t["value"] == pytest.approx(2.0)


def test_text_three_digits():
    assert eff.text({"value": 12345.6, "unit": "pts/W"}) == "12,300 pts/W"
    assert eff.text({"value": 0.52934, "unit": "FPS/W"}) == "0.529 FPS/W"


def test_compare_rows_and_energy_lower_is_better():
    a, b = pkg("a", "bench", 100), pkg("b", "bench", 100)
    a["result"]["efficiency"] = [{"part": "CPU", "value": 2.0, "unit": "Wh", "lower": True, "watts": 36, "runs": 3}]
    b["result"]["efficiency"] = [{"part": "CPU", "value": 3.0, "unit": "Wh", "lower": True, "watts": 54, "runs": 3}]
    rows = compare.compare([a, b], ["a", "b"])["rows"]
    row = next(r for r in rows if "energy, CPU" in r["test"])
    assert [c["mean"] for c in row["cells"]] == [2.0, 3.0] and row["best"] == 0


def test_report_section():
    from types import SimpleNamespace
    from app.test_report import _efficiency
    t = SimpleNamespace(kind="cpu", unit="pts", done=[run(1000, cpu=50)] * 3, idle=lambda part: False)
    html = _efficiency(t)
    assert "Efficiency" in html and "20 pts/W" in html and "more is better" in html
    assert _efficiency(SimpleNamespace(kind="cpu", unit="pts", done=[run(1000)] * 3, idle=lambda p: False)) == ""
