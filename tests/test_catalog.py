"""Test catalog for the Tests screen: fake workloads, scan entries and games (never the host)."""

from types import SimpleNamespace

from app.benchmark_manager import BenchmarkInfo, BenchmarkStatus, BenchmarkType
from app.catalog import (ASSISTED, AUTOMATIC, INSTALLED, MANUAL, MISSING, UNUSABLE, build_catalog,
                         check_platform, counts, steam_entries)

WIN_X64 = {"os_family": {"value": "windows", "status": "detected"},
           "native_arch": {"value": "x64", "status": "detected"}}
WIN_ARM = {"os_family": {"value": "windows"}, "native_arch": {"value": "arm64"}}
LINUX = {"os_family": {"value": "linux"}, "native_arch": {"value": "x64"}}


class FakeWorkload:
    def __init__(self, id, available=True, reason="found", benchmark_type="cpu", verified=True,
                 script=None, is_test=False, broken=False):
        self.id, self.display_name, self.benchmark_type = id, id.replace("_", " "), benchmark_type
        self._avail, self.is_test, self.broken = (available, reason), is_test, broken
        if script is None:
            self.spec = SimpleNamespace(verified=verified)
        else:
            self.script = script

    def availability(self):
        if self.broken:
            raise OSError("registry unreadable")
        return self._avail


def by_id(entries):
    return {e.id: e for e in entries}


def test_workloads_states_modes_and_links():
    wls = [FakeWorkload("sevenzip_benchmark"),
           FakeWorkload("diskspd", False, "not found (PCBM_DISKSPD or PATH)", "storage"),
           FakeWorkload("llama_benchy", False, "needs Python, which the packaged app does not include", "ai"),
           FakeWorkload("selftest_python", is_test=True),
           FakeWorkload("cyberpunk2077_builtin_benchmark", benchmark_type="game",
                        script={"verified": False, "steam_app": 1091500, "steps": [{"do": "launch_steam"}]}),
           FakeWorkload("sevenzip_fm_benchmark", script={"verified": True, "steps": [{"do": "keys"}]}),
           FakeWorkload("broken_tool", broken=True)]
    e = by_id(build_catalog(wls, [], [], WIN_X64))
    assert "selftest_python" not in e                       # self-tests are not offered
    assert e["sevenzip_benchmark"].state == INSTALLED and e["sevenzip_benchmark"].can_run()
    assert e["sevenzip_benchmark"].official_url == "https://www.7-zip.org/download.html"
    assert e["diskspd"].state == MISSING and e["diskspd"].group == "storage" and not e["diskspd"].can_run()
    assert e["llama_benchy"].state == UNUSABLE and "needs Python" in e["llama_benchy"].state_reason
    assert e["cyberpunk2077_builtin_benchmark"].mode == ASSISTED       # no keys: the owner starts it
    assert e["cyberpunk2077_builtin_benchmark"].verified is False
    assert e["sevenzip_fm_benchmark"].mode == AUTOMATIC
    assert e["broken_tool"].state == UNUSABLE and "registry unreadable" in e["broken_tool"].state_reason
    assert e["broken_tool"].group == "cpu" and e["broken_tool"].official_url is None


def test_platform_filter():
    assert check_platform({"supported_os": ["windows"]}, LINUX) == (False, "runs on windows only")
    assert check_platform({"supported_architectures": {"arm64": "unsupported"}}, WIN_ARM) == (False, "no arm64 build")
    assert check_platform({"supported_architectures": {"x64": "native"}}, WIN_ARM) == (True, "not checked on arm64")
    assert check_platform({"supported_architectures": {"arm64": "emulated"}}, WIN_ARM)[1] == "runs emulated on arm64"
    assert check_platform({"supported_os": ["windows"]}, None) == (True, "")      # unknown never hides a test
    assert check_platform({}, WIN_X64) == (True, "")
    e = by_id(build_catalog([FakeWorkload("diskspd", benchmark_type="storage")], [], [], LINUX))
    assert e["diskspd"].compatible is False and counts(list(e.values()))["incompatible"] == 1


def test_geekbench_ai_is_not_offered_on_linux_arm():
    """Raspberry Pi 5, 2026-12-26: four tests "not installed" with only a page's button, and that page has no such build."""
    from data.test_catalog import TEST_INFO
    info = TEST_INFO["geekbench_ai_cpu_onnx"]
    assert check_platform(info, {**LINUX, **{k: v for k, v in WIN_ARM.items() if "arch" in k}}) == (False, "no arm64 build")
    assert check_platform(info, WIN_ARM)[0] is True and check_platform(info, LINUX) == (True, "")


def test_library_entries():
    bms = [BenchmarkInfo("cinebench", "Cinebench", BenchmarkType.CPU, BenchmarkStatus.READY_MANUAL,
                         executable_path="C:/x/Cinebench.exe", official_url="https://www.maxon.net/en/cinebench"),
           BenchmarkInfo("d3dmark", "3DMark", BenchmarkType.GPU, BenchmarkStatus.NOT_INSTALLED,
                         reason="not found", official_url="https://www.3dmark.com/"),
           BenchmarkInfo("glmark2", "glmark2", BenchmarkType.GPU, BenchmarkStatus.UNSUPPORTED,
                         reason="Linux only"),
           BenchmarkInfo("speedometer", "Speedometer", BenchmarkType.WEB, BenchmarkStatus.READY_MANUAL),
           BenchmarkInfo("geekbench", "Geekbench", BenchmarkType.CPU, BenchmarkStatus.COMPATIBILITY_UNVERIFIED,
                         reason="arm64 not checked")]
    e = by_id(build_catalog([], bms, [], WIN_X64))
    assert e["cinebench"].state == INSTALLED and e["cinebench"].mode == MANUAL
    assert e["d3dmark"].state == MISSING and e["d3dmark"].official_url == "https://www.3dmark.com/"
    assert e["glmark2"].compatible is False and e["glmark2"].compatibility_reason == "Linux only"
    assert e["speedometer"].group == "web" and e["speedometer"].state == INSTALLED
    assert e["geekbench"].state == MISSING and e["geekbench"].compatibility_reason == "arm64 not checked"


def test_steam_games_installed_missing_and_covered_by_a_script():
    games = [{"store": "steam", "app_id": "750920", "name": "SotTR", "installed": True},
             {"store": "steam", "app_id": "397540", "name": "BL3", "installed": False},
             {"store": "steam", "app_id": "1091500", "name": "Cyberpunk", "installed": True}]
    script = FakeWorkload("cyberpunk2077_builtin_benchmark", benchmark_type="game",
                          script={"steam_app": 1091500, "steps": []})
    entries = build_catalog([script], [], games, WIN_X64)
    e = by_id(entries)
    assert e["steam_750920"].state == INSTALLED and e["steam_750920"].mode == AUTOMATIC   # menu steps
    assert e["steam_750920"].verified is True              # watched on real runs with the owner
    assert e["steam_397540"].state == MISSING
    assert e["steam_397540"].official_url == "https://store.steampowered.com/app/397540/"
    assert "steam_1091500" not in e                         # the script covers it
    assert "steam_223850" not in e                          # 3DMark on Steam is a tool, not a game
    assert len({x.id for x in entries}) == len(entries)


def test_a_script_can_say_it_is_automatic():
    started = FakeWorkload("cyberpunk2077_builtin_benchmark", benchmark_type="game",
                           script={"mode": "automatic", "steam_app": 1091500, "steps": [{"do": "launch_steam"}]})
    odd = FakeWorkload("odd_script", script={"mode": "sometimes", "steps": [{"do": "keys"}]})
    e = by_id(build_catalog([started, odd], [], [], WIN_X64))
    assert e["cyberpunk2077_builtin_benchmark"].mode == AUTOMATIC     # starts its benchmark by itself
    assert e["odd_script"].mode == AUTOMATIC                          # unknown mode: decided by its steps


def test_games_without_a_built_in_benchmark_are_hidden_for_now():
    games = [{"store": "steam", "app_id": "1593500", "name": "God of War", "installed": True, "kind": "game"},
             {"store": "steam", "app_id": "2369390", "name": "Far Cry 6", "installed": True, "kind": "game"}]
    e = by_id(build_catalog([], [], games, WIN_X64))
    assert "steam_1593500" not in e
    assert e["steam_2369390"].name == "Far Cry® 6 (built-in benchmark)" and e["steam_2369390"].state == INSTALLED


def test_installed_games_without_a_benchmark_are_gameplay_captures():
    games = [{"store": "steam", "app_id": "1593500", "name": "God of War", "installed": True, "kind": "game"},
             {"store": "steam", "app_id": "292030", "name": "The Witcher 3", "installed": False, "kind": "game"},
             {"store": "steam", "app_id": "1493710", "name": "Proton Experimental", "installed": True,
              "kind": "tool"},
             {"store": "steam", "app_id": "750920", "name": "SotTR", "installed": True, "kind": "game"},
             {"store": "steam", "app_id": "1091500", "name": "Cyberpunk", "installed": True, "kind": "game"}]
    script = FakeWorkload("cyberpunk2077_builtin_benchmark", benchmark_type="game",
                          script={"steam_app": 1091500, "steps": []})
    entries = [x for x in build_catalog([script], [], games, WIN_X64) if x.source != "steam"]
    entries += steam_entries(games, WIN_X64, [1091500], gameplay_captures=True)
    e = by_id(entries)
    gow = e["steam_1593500"]
    assert gow.name == "God of War (gameplay capture)" and gow.group == "game" and gow.mode == ASSISTED
    assert gow.state == INSTALLED and gow.verified is False and gow.source == "steam" and gow.ref is games[0]
    assert "steam_292030" not in e                          # not installed: nothing to capture
    assert "steam_1493710" not in e                         # a Steam tool, never launched
    assert e["steam_750920"].name.endswith("(built-in benchmark)")
    assert "steam_1091500" not in e
    assert len({x.id for x in entries}) == len(entries)


def test_order_is_by_group_then_name():
    wls = [FakeWorkload("fio", benchmark_type="storage"), FakeWorkload("b_cpu"), FakeWorkload("a_cpu"),
           FakeWorkload("mlperf_client", benchmark_type="ai")]
    ids = [x.id for x in build_catalog(wls, [], [], WIN_X64) if x.source == "workload"]
    assert ids == ["a_cpu", "b_cpu", "fio", "mlperf_client"]


def test_a_program_the_app_already_runs_is_not_listed_again_as_typed():
    bms = [BenchmarkInfo("geekbench_7", "Geekbench 7", BenchmarkType.CPU, BenchmarkStatus.READY_MANUAL,
                         executable_path="C:/gb7.exe"),
           BenchmarkInfo("cinebench", "Cinebench", BenchmarkType.CPU, BenchmarkStatus.READY_MANUAL,
                         executable_path="C:/cb.exe", version="2026.1.3.0"),
           BenchmarkInfo("geekbench_6", "Geekbench 6", BenchmarkType.CPU, BenchmarkStatus.READY_MANUAL,
                         executable_path="C:/gb6.exe")]
    wls = [FakeWorkload("geekbench7_cpu"), FakeWorkload("cinebench_2026", available=False, reason="not installed")]
    ids = set(by_id(build_catalog(wls, bms, [], WIN_X64)))
    assert "geekbench_7" not in ids and "cinebench" not in ids and "geekbench_6" in ids
    # without the automated test, or another Cinebench (R23), the typed one stays
    bms[1].version = "23.2.0"
    assert "cinebench" in by_id(build_catalog(wls, bms, [], WIN_X64))
    assert "geekbench_7" in by_id(build_catalog([], bms, [], WIN_X64))


def test_a_workload_this_system_cannot_run_is_hidden_like_another_os():
    """Owner, 2026-10-20: what this system or processor cannot run, Install or not, is not shown."""
    blocked = FakeWorkload("passmark_cpu", False, "needs ncurses 5")
    blocked.system_blocks = lambda: "this Linux release no longer ships ncurses 5"
    fine = FakeWorkload("sevenzip_benchmark")
    fine.system_blocks = lambda: None
    broken = FakeWorkload("ycruncher")
    broken.system_blocks = lambda: 1 / 0
    e = by_id(build_catalog([blocked, fine, broken], [], [], LINUX))
    assert e["passmark_cpu"].compatible is False and "no longer ships" in e["passmark_cpu"].compatibility_reason
    assert e["sevenzip_benchmark"].compatible and e["ycruncher"].compatible


def test_a_typed_score_test_for_another_system_is_hidden_even_when_not_installed():
    """Owner's WSL, 2026-10-20: Cinebench, 3DMark and PugetBench (Windows only) were listed as "not installed"."""
    puget = BenchmarkInfo("pugetbench_creators", "PugetBench", BenchmarkType.CPU, BenchmarkStatus.NOT_INSTALLED,
                          reason="not found")
    puget.compatibility = {"status": "incompatible", "reasons": ["supported OS: windows; this system: linux"]}
    blender = BenchmarkInfo("cinebench", "Cinebench", BenchmarkType.CPU, BenchmarkStatus.NOT_INSTALLED)
    blender.compatibility = {"status": "compatible", "reasons": []}
    e = by_id(build_catalog([], [puget, blender], [], LINUX))
    assert e["pugetbench_creators"].compatible is False and "supported OS: windows" in e["pugetbench_creators"].compatibility_reason
    assert e["cinebench"].compatible


def test_the_scan_finds_the_definition_by_its_full_id():
    from app.benchmark_manager import BenchmarkManager
    from app.environment.compatibility import INCOMPATIBLE
    m = BenchmarkManager.__new__(BenchmarkManager)
    m.benchmarks = [BenchmarkInfo("pugetbench_creators", "PugetBench", BenchmarkType.CPU, BenchmarkStatus.NOT_INSTALLED)]
    from unittest.mock import patch
    with patch("app.environment.compatibility.check_compatibility",
               return_value=SimpleNamespace(status=INCOMPATIBLE, reasons=["windows only"],
                                            to_dict=lambda: {"status": "incompatible", "reasons": ["windows only"]})) as check:
        m.apply_compatibility(object())
    assert check.call_args[0][0].id == "pugetbench_creators"
    assert m.benchmarks[0].compatibility["status"] == "incompatible"
    assert m.benchmarks[0].status == BenchmarkStatus.NOT_INSTALLED        # not installed stays not installed


def test_a_missing_typed_copy_is_left_out_when_the_app_installs_and_runs_it():
    # owner, 2026-10-22: "Cinebench" (typed score, Official download page) showed beside Cinebench 2026's Install
    from types import SimpleNamespace
    from app.catalog import INSTALLED, MISSING, automated_copy
    missing = SimpleNamespace(id="cinebench", state=MISSING, ref=SimpleNamespace(version=None))
    r23 = SimpleNamespace(id="cinebench", state=INSTALLED, ref=SimpleNamespace(version="23.200"))
    store = SimpleNamespace(id="cinebench", state=INSTALLED, ref=SimpleNamespace(version="2026.1"))
    assert automated_copy(missing, {"cinebench_2026"}) and automated_copy(store, {"cinebench_2026"})
    assert not automated_copy(r23, {"cinebench_2026"})           # an older Cinebench here is still typed in
    assert not automated_copy(missing, set())                     # no automatic Cinebench here: the page stays


def test_a_dropped_game_is_not_offered_even_when_installed():
    """Rise of the Tomb Raider: too old for the tests (owner, 2026-10-23). Metro 2033 Redux: its update removed
    its benchmark (owner, 2026-11-04)."""
    games = [{"store": "steam", "app_id": "391220", "name": "ROTTR", "installed": True, "kind": "game"},
             {"store": "steam", "app_id": "286690", "name": "Metro 2033 Redux", "installed": True, "kind": "game"},
             {"store": "steam", "app_id": "750920", "name": "SotTR", "installed": True, "kind": "game"}]
    ids = {e.id for e in steam_entries(games, WIN_X64, [], gameplay_captures=True)}
    assert "steam_391220" not in ids and "steam_286690" not in ids and "steam_750920" in ids


def test_passmark_has_its_own_linux_time_so_its_runs_are_not_skipped():
    # Fedora on the GEEKOM, 2026-11-19: CPU took 6 min and Memory 7 min against a usual 3, so their runs were skipped
    from data.test_catalog import expected_minutes
    assert expected_minutes("passmark_cpu", "win32") == 3 and expected_minutes("passmark_cpu", "linux") == 7
    assert expected_minutes("passmark_memory", "linux") == 7 and expected_minutes("sevenzip_benchmark", "linux") == 1
