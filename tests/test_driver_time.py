"""Driver time (2026-12-03): the CPU share spent in interrupts + DPCs (Windows) or irq + softirq (Linux), at rest
and in each run, read without administrator rights; limits 1% of the whole CPU, 10% of the busiest core."""

from collections import namedtuple

from app.environment import conditions
from app.report_set import busy_runs
from app.telemetry.other_programs import _driver_share

Win = namedtuple("Win", "user system idle interrupt dpc")
Lin = namedtuple("Lin", "user nice system idle iowait irq softirq steal guest guest_nice")


def test_driver_share_on_windows_and_linux():
    before = [Win(0, 0, 0, 0, 0), Win(0, 0, 0, 0, 0)]
    after = [Win(10, 5, 80, 4, 1), Win(10, 5, 85, 0, 0)]          # core 0: 5 of 100 s in drivers, core 1: none
    whole, core = _driver_share(before, after)
    assert round(whole, 2) == 2.5 and round(core, 1) == 5.0
    lin0 = [Lin(*[0] * 10)]
    lin1 = [Lin(50, 0, 10, 38, 0, 1, 1, 0, 0, 0)]
    assert [round(x, 1) for x in _driver_share(lin0, lin1)] == [2.0, 2.0]
    Mac = namedtuple("Mac", "user nice system idle")
    assert _driver_share([Mac(0, 0, 0, 0)], [Mac(1, 0, 1, 8)]) is None      # no driver fields: nothing said


def test_rest_check_keeps_the_drivers_middle_and_its_row():
    class Src:
        def __init__(self):
            self.n = 0

        def available(self):
            return True, ""

        def read(self):
            self.n += 1
            return {"cpu_other": (1.0, "%"), "cpu_driver": ([0.2, 3.0, 0.4][self.n - 1], "%"),
                    "cpu_driver_core": ([2.0, 30.0, 4.0][self.n - 1], "%")}
    driver = {}
    conditions.other_rest(Src(), reads=3, sleep=lambda s: None, driver=driver)
    assert driver == {"whole": 0.4, "core": 4.0}
    assert conditions.driver_item(driver)["ok"]
    bad = conditions.driver_item({"whole": 1.5, "core": 4.0})
    assert not bad["ok"] and "Drivers keep the CPU busy" in bad["advice"]
    assert not conditions.driver_item({"whole": 0.3, "core": 12.0})["ok"]


def run(kind, index, whole, core):
    return {"benchmark_name": "t", "benchmark_type": kind, "run_index": index, "is_warmup": False,
            "metrics": {"tel_cpu_driver_avg": {"value": whole}, "tel_cpu_driver_core_avg": {"value": core}}}


def test_run_again_for_drivers_only_in_cpu_tests():
    export = {"manifest": {"conditions": {"driver_cpu_idle": 0.3}},
              "runs": [run("cpu", 1, 0.4, 3.0), run("cpu", 2, 1.6, 3.0), run("cpu", 3, 0.5, 14.0)]}
    flagged = busy_runs(export, "t")
    assert len(flagged) == 2 and flagged[0].startswith("run 2: drivers 1.6%") and "0.5% the other runs" in flagged[0]
    assert flagged[1].startswith("run 3:") and "busiest core 14%" in flagged[1]
    for kind in ("gpu", "storage", "game"):              # there the graphics / drive drivers are the work itself
        export["runs"] = [run(kind, 1, 5.0, 40.0)]
        assert busy_runs(export, "t") == []
    export["runs"] = [run("stress", 1, 5.0, 40.0)]
    assert busy_runs(export, "t") == []


def test_windows_features_read_only_and_their_row():
    """Phase 2 (2026-12-03): Game Mode, GPU scheduling, memory integrity, the graphics makers' programs; no admin."""
    regs = {"AutoGameModeEnabled": None, "HwSchMode": 1}
    f = conditions.windows_features("win32", reg=lambda root, path, name: regs[name], integrity=lambda: True,
                                    names={"nvcontainer.exe", "radeonsoftware.exe", "explorer.exe"})
    assert f == {"game_mode": True, "gpu_scheduling": False, "memory_integrity": True,
                 "gpu_software": ["AMD Software", "NVIDIA app / control panel"]}
    row = conditions.features_item(f)
    assert row["ok"] and row["value"].startswith("Game Mode on; GPU scheduling off; memory integrity on")
    regs.update(AutoGameModeEnabled=0, HwSchMode=None)
    f = conditions.windows_features("win32", reg=lambda root, path, name: regs[name], integrity=lambda: None, names=set())
    assert conditions.features_item(f)["value"] == ("Game Mode off; GPU scheduling unknown (driver default); "
                                                    "memory integrity unknown; graphics software running: none")
    assert conditions.windows_features("linux", names={"gamemoded"}) == {"gamemode_running": True}
    assert conditions.windows_features("darwin", names=set()) is None


def test_driver_settings_changed_row_and_no_driver():
    """Phase 2.2 (2026-12-03): every setting changed from the driver's defaults, maker by maker; read only."""
    from app.environment import driver_settings as d
    found = d.changed("win32", nvidia=lambda: [{"name": "Vulkan/OpenGL present method", "id": "0x20d690f8",
                                                "value": "1"}], intel=lambda: None)
    assert found == {"NVIDIA": [{"name": "Vulkan/OpenGL present method", "id": "0x20d690f8", "value": "1"}]}
    assert d.item(found)["value"] == "NVIDIA: Vulkan/OpenGL present method = 1"
    assert d.item({"NVIDIA": []})["value"] == "NVIDIA: none"
    assert d.changed("win32", nvidia=lambda: None, intel=lambda: None) is None      # no library: nothing said
    both = d.changed("win32", nvidia=lambda: [], intel=lambda: [{"name": "Frame limit", "id": "2", "value": "60",
                                                                 "default": "off"}])
    assert d.item(both)["value"] == "NVIDIA: none; Intel: Frame limit = 60"
    assert d.changed("linux", nvidia=lambda: [], linux=lambda: []) == {"Linux": []}      # plan B1: Linux variables

    def missing():
        raise OSError("nvapi64.dll not found")
    assert d.nvidia_changed(dll=missing) is None and d.intel_changed(dll=missing) is None


def test_intel_value_against_its_default():
    from app.environment import driver_settings as d
    _, _, getset, _ = d._intel_types()
    details = d._intel_types()[0]()
    g = getset()
    g.value.I.enable, g.value.I.value = True, 60
    details.info.I.enable, details.info.I.range.default = False, 60
    assert d._intel_value(d.INT32, g.value, details.info) == ("60", "off")      # a frame limit turned on
    g.value.E.value, details.info.E.default = 4, 1
    assert d._intel_value(d.ENUM, g.value, details.info) == ("4", "1")          # VSync forced on
    g.value.B.enable, details.info.B.default = False, False
    assert d._intel_value(d.BOOL, g.value, details.info) == ("off", "off")


def test_amd_reader_through_fake_adlx_objects():
    """AMD is untried on a real PC: the vtable slots from AMD's headers are walked here with fake objects."""
    import ctypes
    from types import SimpleNamespace
    from app.environment import driver_settings as d
    keep = []
    W, vp, u8p, ip = d.FN, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint8), ctypes.POINTER(ctypes.c_int)

    def obj(slots):
        table = (vp * 20)()
        for i, f in slots.items():
            keep.append(f)
            table[i] = ctypes.cast(f, vp).value
        head = vp(ctypes.addressof(table))
        keep.extend([table, head])
        return ctypes.addressof(head)
    released = []
    rel = W(ctypes.c_long, vp)(lambda this: released.append(this) or 0)

    def flag(v):
        return W(ctypes.c_int, vp, u8p)(lambda this, p: (p.__setitem__(0, v), 0)[1])

    def number(v):
        return W(ctypes.c_int, vp, ip)(lambda this, p: (p.__setitem__(0, v), 0)[1])

    def feature(supported, enabled, extra=None):
        slots = {1: rel, 3: flag(supported), 4: flag(enabled)}
        if extra:
            slots[extra[0]] = number(extra[1])
        return obj(slots)
    feats = {3: feature(1, 0), 4: feature(1, 1, (7, 60)), 5: feature(0, 1), 7: feature(1, 0),
             9: feature(1, 1, (6, 144)), 8: feature(1, 0, (5, 3)), 14: feature(1, 0)}

    def give(addr):
        return lambda *a: (a[-1].__setitem__(0, addr), 0)[1]
    services = obj({1: rel, **{s: W(ctypes.c_int, vp, vp, ctypes.POINTER(vp))(give(a)) for s, a in feats.items()
                               if s != 14}, 14: W(ctypes.c_int, vp, ctypes.POINTER(vp))(give(feats[14]))})
    gpu = obj({1: rel})
    gpus = obj({1: rel, 3: W(ctypes.c_uint, vp)(lambda this: 2),
                11: W(ctypes.c_int, vp, ctypes.c_uint, ctypes.POINTER(vp))(lambda this, i, p: (p.__setitem__(0, gpu), 0)[1])})
    system = obj({1: W(ctypes.c_int, vp, ctypes.POINTER(vp))(give(gpus)),
                  7: W(ctypes.c_int, vp, ctypes.POINTER(vp))(give(services))})

    def init(version, ref):
        ref._obj.value = system
        return 0
    lib = SimpleNamespace(ADLXInitialize=init, ADLXTerminate=lambda: 0)
    assert d._amd_read(lib) == [
        {"name": "Radeon Chill", "id": "4", "value": "on (60 max fps)", "default": "off"},
        {"name": "Frame Rate Target Control", "id": "9", "value": "on (144 fps)", "default": "off"},
        {"name": "VSync", "id": "8", "value": "always on", "default": "off, unless the application specifies"}]
    assert released                                          # every object handed out is released
    assert d.amd_changed(dll=lambda: None, child=lambda: []) == []
    assert d.changed("win32", nvidia=lambda: None, intel=lambda: None, amd=lambda: [{"name": "Radeon Anti-Lag",
                     "id": "3", "value": "on", "default": "off"}]) == {"AMD": [{"name": "Radeon Anti-Lag", "id": "3",
                                                                                 "value": "on", "default": "off"}]}


def test_compare_says_when_conditions_differ():
    """Phase 2.3 (2026-12-03): Windows features, driver settings changed and drivers busy at rest, told in compares."""
    from app.library.compare import run_notes

    def pkg(group, **run):
        return {"test": {"group": group}, "run": run}
    on = {"game_mode": True, "gpu_scheduling": True, "memory_integrity": True, "gpu_software": ["NVIDIA app"]}
    off = dict(on, memory_integrity=False, gpu_software=[])
    nv = {"NVIDIA": [{"name": "Vulkan/OpenGL present method", "id": "1", "value": "1"}], "Intel": []}
    plain = {"NVIDIA": [], "Intel": []}
    a = pkg("gpu", features=on, driver_settings=nv, driver_cpu_idle=0.2, driver_core_idle=1.0)
    b = pkg("gpu", features=off, driver_settings=plain, driver_cpu_idle=0.3, driver_core_idle=14.0)
    assert run_notes([a, b]) == [
        "another Windows features: Game Mode on, GPU scheduling on, memory integrity off / "
        "Game Mode on, GPU scheduling on, memory integrity on",
        "another driver time at rest: busy / normal",
        "another driver settings: NVIDIA Vulkan/OpenGL present method = 1 / none changed"]
    assert run_notes([a, dict(a)]) == []                                # the same: nothing said
    assert run_notes([pkg("cpu", driver_settings=nv), pkg("cpu", driver_settings=plain)]) == []   # CPU: not graphics
    assert run_notes([pkg("game", driver_settings={"AMD": []}), pkg("game", driver_settings={"NVIDIA": []})]) == []
    assert run_notes([a, pkg("gpu")]) == ["Windows features not recorded for some (older results)",
                                          "driver time at rest not recorded for some (older results)",
                                          "driver settings not recorded for some (older results)"]


def test_the_drivers_baseline_is_the_same_test_under_the_same_load():
    """Owner 2026-12-13 (StarLite N350, Fedora, 1000 ticks a second): y-cruncher 1.2 % in every run against 0.1 % at
    rest was flagged; the kernel's share rises with the load itself, so the baseline is the same test on this PC."""
    rest = {"manifest": {"conditions": {"driver_cpu_idle": 0.1}}}
    steady = dict(rest, runs=[run("cpu", i, 1.2, 2.0) for i in (1, 2, 3)])
    assert busy_runs(steady, "t") == []                                 # the other runs: 1.2
    earlier = [{"benchmark": "t", "earlier": [{"driver": [1.25, 1.2, 1.3]}]}]
    one = dict(rest, runs=[run("cpu", 1, 1.2, 2.0)], earlier=earlier)
    assert busy_runs(one, "t") == []                                    # this test's earlier runs here: 1.25
    odd = dict(rest, runs=[run("cpu", 1, 1.2, 2.0), run("cpu", 2, 2.6, 2.0), run("cpu", 3, 1.2, 2.0)],
               earlier=earlier)
    assert busy_runs(odd, "t") == ["run 2: drivers 2.6% of the CPU, busiest core 2%, 1.2% this test's earlier runs here"]
    alone = dict(rest, runs=[run("cpu", 1, 1.2, 2.0)])                  # nothing to compare but the rest
    assert busy_runs(alone, "t")[0].endswith("0.1% at rest")
