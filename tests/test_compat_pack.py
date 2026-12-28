"""Microsoft's compatibility pack for Geekbench's Vulkan tests on Windows ARM (2026-12-28)."""

import subprocess
import threading
from types import SimpleNamespace

import pytest

from app.install import compat_pack, winget
from app.pro import geekbench as gb
from data.installers import INSTALLERS

NO_CARD = "OpenCL\n\nVulkan\n"
ONLY_WARP = "OpenCL\n| 0 | 0 | Microsoft Basic Render Driver |\nVulkan\n"
CARD = "OpenCL\n| 0 | 0 | Adreno 690 |\nVulkan\n| 0 | 0 | Adreno 690 |\n"


@pytest.fixture
def arm(monkeypatch):
    state = {"there": False, "list": NO_CARD, "calls": []}

    def run(args, **kw):
        state["calls"].append(args)
        if "--gpu-list" in args:
            return subprocess.CompletedProcess(args, 0, state["list"], "")
        if compat_pack.STORE_ID in args:
            state["there"] = state.get("store", True)
        return subprocess.CompletedProcess(args, 0, "done", "")
    monkeypatch.setattr(gb, "windows_arm", lambda: True)
    monkeypatch.setattr(gb, "_LISTS", {})
    monkeypatch.setattr(gb, "program_path", lambda major=7: "gb.exe")
    monkeypatch.setattr(compat_pack, "present", lambda names=None: state["there"])
    monkeypatch.setattr(compat_pack.install, "__defaults__", (subprocess.run, lambda: state["there"]))
    state["run"] = run
    return state


def _state(arm, test_id="geekbench6_gpu_vulkan"):
    return gb.GeekbenchWorkload(test_id, exe="gb.exe", runner=arm["run"]).availability()


@pytest.mark.parametrize("listed", [NO_CARD, ONLY_WARP])
def test_without_the_pack_the_vulkan_tests_offer_install(arm, listed):
    from app.catalog import MISSING, _workload_state
    arm["list"] = listed
    ok, why = _state(arm, "geekbench7_gpu_vulkan")
    assert not ok and _workload_state(ok, why)[0] == MISSING and "Vulkan" in why
    assert _state(arm, "geekbench6_cpu")[0]                     # the processor test needs none
    arm["there"] = True
    assert _state(arm)[0]


@pytest.mark.parametrize("pack", [False, True])
def test_opencl_says_why_geekbench_does_not_use_microsofts_and_stays_not_supported(arm, pack):
    """The Radxa Dragon Q8B, 2026-12-28: the pack was there and Geekbench still listed no card."""
    from app.library.failures import NOT_SUPPORTED
    arm["there"] = pack
    wl = gb.GeekbenchWorkload("geekbench7_gpu_opencl", exe="gb.exe", runner=arm["run"])
    wl._opencl_linux = False                                    # a Windows PC, also when the tests run on Linux
    assert wl.availability()[0]                                 # no pack is asked for: it would not help
    device, why = wl._device()
    assert device is None and "OpenCLOn12" in why and any(x in why for x in NOT_SUPPORTED)
    arm["list"] = CARD                                          # a driver of the card's own
    assert wl._device() == ((0, 0, "Adreno 690"), "")


def test_geekbench_7_refusing_microsofts_vulkan_is_not_supported_and_6_runs(arm):
    """The Radxa Dragon Q8B's desktop, 2026-12-28: 7.1.2 listed no Vulkan card with the pack there, 6.4.0 listed it."""
    from app.library.failures import NOT_SUPPORTED
    arm["there"] = True
    device, why = gb.GeekbenchWorkload("geekbench7_gpu_vulkan", exe="gb.exe", runner=arm["run"])._device()
    assert device is None and "Geekbench 7 does not list" in why and any(x in why for x in NOT_SUPPORTED)
    arm["list"] = ("Vulkan\n0 0 Microsoft Direct3D12 (Qualcomm(R) Adreno(TM) 8cx Gen 3)\n"
                   "0 1 Microsoft Direct3D12 (Microsoft Basic Render Driver)\n")
    device, why = gb.GeekbenchWorkload("geekbench6_gpu_vulkan", exe="gb.exe", runner=arm["run"],
                                       gpu_name=lambda: None)._device()
    assert device[:2] == (0, 0) and "Adreno" in device[2] and not why


def test_a_driver_with_its_own_opencl_and_vulkan_needs_no_pack(arm):
    arm["list"] = CARD
    assert _state(arm)[0] and not gb.pack_missing("geekbench6_gpu_vulkan", arm["run"])


def test_other_computers_are_not_asked(arm, monkeypatch):
    monkeypatch.setattr(gb, "windows_arm", lambda: False)
    assert _state(arm)[0] and arm["calls"] == []


def test_geekbench_that_does_not_answer_blocks_nothing(arm):
    def broken(args, **kw):
        raise subprocess.TimeoutExpired(args, 60)
    assert not gb.lists_none("gb.exe", "Vulkan", broken)


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


def _package(test_id="geekbench6_gpu_vulkan"):
    return winget.Package(test_id, "PrimateLabs.Geekbench.6", name="Geekbench 6", version="6.7.1", compat_pack=True)


def test_install_brings_the_pack_after_geekbench(arm):
    out = winget.install(_package(), run=arm["run"])
    assert out.ok and "Compatibility Pack is installed" in out.message
    assert [a[:2] for a in arm["calls"]] == [["winget", "install"], ["gb.exe", "--gpu-list"], ["winget", "install"]]
    assert "msstore" in arm["calls"][-1]


def test_a_card_with_its_own_drivers_gets_no_pack(arm):
    arm["list"] = CARD
    assert winget.install(_package(), run=arm["run"]).ok
    assert not any(compat_pack.STORE_ID in a for a in arm["calls"])


def test_a_store_that_refuses_is_said_with_the_way_by_hand(arm):
    arm["store"] = False
    out = winget.install(_package(), run=arm["run"])
    assert not out.ok and "Microsoft Store" in out.message and "Geekbench 6" in out.message


def test_only_the_vulkan_tests_on_arm_ask_for_it():
    for major in ("6", "7"):
        assert INSTALLERS[f"geekbench{major}_gpu_vulkan"]["windows"]["compat_pack"] == ["arm64"]
        for test in ("cpu", "gpu_opencl"):
            assert "compat_pack" not in INSTALLERS[f"geekbench{major}_{test}"]["windows"]
    assert "compat_pack" not in INSTALLERS["geekbench7_gpu_cuda"]["windows"]
    assert compat_pack.TEXT in winget.confirm_text(_package())


def test_present_reads_the_windows_users_packages():
    assert compat_pack.present(lambda: ["Other_1", "Microsoft.D3DMappingLayers_1.2608.3.0_arm64__8wekyb3d8bbwe"])
    assert not compat_pack.present(lambda: ["Other_1"])

    def none():
        raise OSError
    assert not compat_pack.present(none)


def test_install_selected_brings_the_pack_when_the_cpu_test_comes_first(qapp, monkeypatch):
    """Geekbench's CPU and GPU tests share one install: the GPU test's pack must not be lost with the second one."""
    from app.ui import run_all
    plan = {"kind": "winget", "winget": "PrimateLabs.Geekbench.6"}
    items = []
    for test_id, pack in (("geekbench6_cpu", False), ("geekbench6_gpu_vulkan", True)):
        item = run_all.Item(SimpleNamespace(id=test_id, name=test_id), plan)
        item.package = winget.Package(test_id, plan["winget"], compat_pack=pack)
        items.append(item)
    got = []
    flow = run_all.RunAllFlow.__new__(run_all.RunAllFlow)
    super(run_all.RunAllFlow, flow).__init__()
    flow.line_lock, flow.stop_event, flow.installed_ids = threading.Lock(), threading.Event(), []
    flow.install_fn = lambda pkg: got.append(pkg.test_id) or winget.Outcome(True, "ok")
    monkeypatch.setattr(flow, "_root_packages_first", lambda items: [], raising=False)
    flow._install_line(items)
    assert got == ["geekbench6_gpu_vulkan"] and flow.installed_ids == ["geekbench6_cpu", "geekbench6_gpu_vulkan"]
