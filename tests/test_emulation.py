"""Emulated tests are told apart (owner, 2026-10-23): their own colour on the Tests screen, "(emulated)" in the report."""

from types import SimpleNamespace

from app import emulation
from app.catalog import INSTALLED, MISSING, TestEntry, mark_emulated
from app.report_set import display_names
from app.ui.automation_panel import _arch_fields

ARM = {"native_arch": {"value": "arm64"}}
X64 = {"native_arch": {"value": "x64"}}


def _entry(test_id, ref, state=INSTALLED, source="workload"):
    return TestEntry(test_id, test_id, "cpu", "automatic", state, "", True, "", True, source=source, ref=ref)


class Wl:
    def __init__(self, path):
        self.path = path

    def executable(self):
        return self.path, "known folders"


def test_an_x64_or_x86_program_on_arm_is_emulated():
    assert emulation.is_emulated("arm64", "x64") and emulation.is_emulated("arm64", "x86")
    assert not emulation.is_emulated("arm64", "arm64") and not emulation.is_emulated("arm64", "unknown")
    assert not emulation.is_emulated("x64", "x86")         # x86 on x64 is not emulated (WOW64 runs it natively)


def test_program_arch_prefers_what_the_scan_read_then_the_workloads_executable():
    assert emulation.program_arch(SimpleNamespace(architecture="x64", executable_path="a.exe")) == "x64"
    read = {"fio.exe": "x64"}.get
    assert emulation.program_arch(Wl("fio.exe"), read) == "x64"
    assert emulation.program_arch(Wl(None), read) == "unknown"


def test_installed_tests_are_marked_on_arm_only():
    arches = {"fio.exe": "x64", "7z.exe": "arm64", "missing.exe": "x64"}
    entries = [_entry("fio", Wl("fio.exe")), _entry("sevenzip", Wl("7z.exe")),
               _entry("gone", Wl("missing.exe"), state=MISSING),
               _entry("cinebench", SimpleNamespace(architecture="x64", executable_path="c.exe"), source="library")]
    mark_emulated(entries, ARM, arches.get)
    assert [e.id for e in entries if e.emulated] == ["fio", "cinebench"]
    for e in entries:
        e.emulated = False
    mark_emulated(entries, X64, arches.get)
    assert not any(e.emulated for e in entries)
    mark_emulated(entries, None, arches.get)
    assert not any(e.emulated for e in entries)


def test_the_report_writes_emulated_next_to_the_name():
    manifest = {"benchmarks": [
        {"name": "fio", "display_name": "fio (storage, 4 tests)", **_arch_fields("arm64", "x64")},
        {"name": "sevenzip", "display_name": "7-Zip", **_arch_fields("arm64", "arm64")},
        {"name": "old", "display_name": "Old run"}]}          # a manifest from before: nothing added
    for b in manifest["benchmarks"]:                           # as app/manifest.py stores them
        b["comparable_to_native"] = (b.get("compatibility") or {}).get("comparable_to_native", True)
    names = display_names({"manifest": manifest})
    assert names == {"fio": "fio (storage, 4 tests) (emulated)", "sevenzip": "7-Zip", "old": "Old run"}


def test_the_manifest_keeps_the_architecture_and_the_emulation():
    from app.manifest import build_manifest
    m = build_manifest({"id": 1, "name": "s"}, benchmarks_used=[
        {"name": "fio", "display_name": "fio", **_arch_fields("arm64", "x64")}])
    b = m["benchmarks"][0]
    assert b["architecture"] == "x64" and b["comparable_to_native"] is False
    assert m["comparability"]["any_emulated"] is True


def test_inside_the_report_the_name_says_emulated():
    """Owner, 2026-10-23: not only the file name; the title, the summary card and the runs table too."""
    from app.report import render_session_report
    export = {"session": {"id": 4, "name": "Automated", "created_at": "2026-10-23 09:15"},
              "manifest": {"benchmarks": [{"name": "fio", "comparable_to_native": False},
                                          {"name": "diskspd", "comparable_to_native": True}]},
              "runs": [{"benchmark_name": "fio", "run_index": 1, "status": "completed", "score": 3109.36,
                        "unit": "MiB/s", "is_warmup": False},
                       {"benchmark_name": "diskspd", "run_index": 1, "status": "completed", "score": 3000.0,
                        "unit": "MiB/s", "is_warmup": False}],
              "summaries": {"fio": {"stats": {"median": 3109.36}, "unit": "MiB/s"}}}
    page = render_session_report(export)
    assert 'class="tested">fio (emulated) · diskspd<' in page
    assert "<td>fio (emulated)</td>" in page and "<td>diskspd</td>" in page
    assert "diskspd (emulated)" not in page


def test_an_emulated_test_in_the_same_line_does_not_stop_a_native_ones_comparison():
    """Radxa Dragon Q8B, 2026-12-28: 7-Zip ran native, fio in the same session did not."""
    from app.compare import compare_sessions
    from app.manifest import build_manifest
    seven = {"name": "sevenzip", "display_name": "7-Zip", **_arch_fields("arm64", "arm64")}
    fio = {"name": "fio", "display_name": "fio", **_arch_fields("arm64", "x64")}
    alone, line = (build_manifest({"id": i, "name": "s"}, benchmarks_used=used) for i, used in ((1, [seven]), (2, [seven, fio])))

    def runs(*names):
        return [{"benchmark_name": n, "run_index": i, "status": "completed", "score": 100.0 + i, "is_warmup": 0}
                for n in names for i in (1, 2, 3)]
    rows = {r["benchmark"]: {i["code"] for i in r["issues"]}
            for r in compare_sessions(runs("sevenzip", "fio"), runs("sevenzip", "fio"), alone, line)}
    assert "emulated" not in rows["sevenzip"] and "emulated" in rows["fio"]
