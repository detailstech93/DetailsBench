"""Telemetry sources with fakes only: no nvidia-smi run, no network, no real sensors."""

import io
import json
from types import SimpleNamespace

from app.telemetry.sources import (
    LhmSource, NvidiaSmiSource, PsutilSource, default_sources, is_loopback_url, lhm_cpu_reading,
)
from app.telemetry.lhm import parse_lhm_data

REAL_LINE = "0, NVIDIA GeForce RTX 5090 Laptop GPU, 43, 240, 405, 10.50, 0\n"


def smi_runner(stdout, code=0, calls=None):
    def run(argv, **kw):
        if calls is not None:
            calls.append(argv)
        return SimpleNamespace(returncode=code, stdout=stdout, stderr="")
    return run


def test_nvidia_smi_reading():
    calls = []
    src = NvidiaSmiSource("nvidia-smi.exe", smi_runner(REAL_LINE, calls=calls))
    assert src.available() == (True, "1 NVIDIA GPU(s)")
    assert src.read() == {"gpu0_temperature": (43.0, "C"), "gpu0_sm_clock": (240.0, "MHz"),
                          "gpu0_mem_clock": (405.0, "MHz"), "gpu0_power": (10.5, "W"), "gpu0_load": (0.0, "%")}
    assert calls[0][0] == "nvidia-smi.exe" and calls[0][1].startswith("--query-gpu=")


def test_nvidia_smi_missing_values_are_absent_not_zero():
    src = NvidiaSmiSource("x", smi_runner("0, GPU, 50, [N/A], 405, [N/A], 3\n"))
    reading = src.read()
    assert "gpu0_power" not in reading and "gpu0_sm_clock" not in reading and reading["gpu0_temperature"] == (50.0, "C")


def test_nvidia_smi_unavailable_reasons():
    assert NvidiaSmiSource("", smi_runner("")).available() == (False, "nvidia-smi not found (no NVIDIA driver)")
    failed = "NVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver.\n"
    ok, reason = NvidiaSmiSource("x", smi_runner(failed, code=9)).available()
    assert not ok and "NVIDIA-SMI has failed" in reason

    def boom(argv, **kw):
        raise OSError("not a valid application")
    assert NvidiaSmiSource("x", boom).available() == (False, "nvidia-smi failed: not a valid application")


def sensor(sid, typ, name, value):
    return {"id": 0, "Text": name, "SensorId": sid, "Type": typ, "Value": "", "RawValue": value}


TREE = {"id": 0, "Text": "Sensor", "Children": [{"id": 1, "Text": "PC", "Children": [
    {"id": 2, "Text": "AMD Ryzen 9", "HardwareId": "/amdcpu/0", "Children": [
        {"id": 3, "Text": "Temperatures", "Children": [
            sensor("/amdcpu/0/temperature/2", "Temperature", "Core (Tctl/Tdie)", 71.5),
            sensor("/amdcpu/0/temperature/3", "Temperature", "CCD1 (Tdie)", 66.0)]},
        {"id": 4, "Text": "Powers", "Children": [sensor("/amdcpu/0/power/0", "Power", "Package", 88.0)]},
        {"id": 5, "Text": "Clocks", "Children": [
            sensor("/amdcpu/0/clock/0", "Clock", "Bus Speed", 100.0),
            sensor("/amdcpu/0/clock/1", "Clock", "Core #1", 5000.0),
            sensor("/amdcpu/0/clock/2", "Clock", "Core #2", 4800.0)]}]},
    {"id": 6, "Text": "RTX", "HardwareId": "/gpu-nvidia/0", "Children": [
        sensor("/gpu-nvidia/0/temperature/0", "Temperature", "GPU Core", 90.0)]}]}]}


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def lhm_opener(data, seen=None):
    def opener(url, timeout=None):
        if seen is not None:
            seen.append(getattr(url, "full_url", url))
        if isinstance(data, Exception):
            raise data
        return Resp(json.dumps(data).encode("utf-8"))
    return opener


def test_lhm_cpu_reading_ignores_gpu_and_bus_clock():
    reading = lhm_cpu_reading(parse_lhm_data(TREE).sensors)
    assert reading == {"cpu_temperature_hottest": (71.5, "C"), "cpu_package_power": (88.0, "W"),
                       "cpu_core_clock_avg": (4900.0, "MHz")}


def test_lhm_source_reads_local_server():
    seen = []
    src = LhmSource(opener=lhm_opener(TREE, seen))
    ok, reason = src.available()
    assert ok and "cpu_package_power" in reason
    assert src.read()["cpu_temperature_hottest"] == (71.5, "C")
    assert seen[0] == "http://127.0.0.1:8085/data.json"


def test_lhm_not_running_is_explained():
    ok, reason = LhmSource(opener=lhm_opener(ConnectionRefusedError("refused"))).available()
    assert not ok and "not reachable" in reason and "Remote Web Server" in reason
    gpu_only = {"id": 0, "Text": "S", "Children": [TREE["Children"][0]["Children"][1]]}
    assert LhmSource(opener=lhm_opener(gpu_only)).available() == (
        False, "LibreHardwareMonitor shows no CPU sensors (its driver may be missing)")


def _sensor(sid, text, kind, raw):
    return {"id": 0, "Text": text, "SensorId": sid, "Type": kind, "RawValue": raw, "Children": []}


# Shape and values as LibreHardwareMonitor v0.9.6 served them on 2026-10-17 (Core Ultra 9 275HX):
# RawValue is text "<number> <unit>", Intel adds "Distance to TjMax" temperatures, a load can be "NaN %".
REAL_TREE = {"id": 0, "Text": "Sensor", "Children": [{"id": 1, "Text": "HOST", "Children": [
    {"id": 3, "Text": "Intel Core Ultra 9 275HX", "HardwareId": "/intelcpu/0", "Children": [
        _sensor("/intelcpu/0/power/0", "CPU Package", "Power", "17.3 W"),
        _sensor("/intelcpu/0/power/1", "CPU Cores", "Power", "8.0 W"),
        _sensor("/intelcpu/0/clock/0", "Bus Speed", "Clock", "99.1 MHz"),
        _sensor("/intelcpu/0/clock/1", "P-Core #1", "Clock", "4063.0 MHz"),
        _sensor("/intelcpu/0/clock/3", "E-Core #1", "Clock", "4558.5 MHz"),
        _sensor("/intelcpu/0/temperature/0", "Core Max", "Temperature", "52.0 \u00b0C"),
        _sensor("/intelcpu/0/temperature/26", "CPU Package", "Temperature", "51.0 \u00b0C"),
        _sensor("/intelcpu/0/temperature/27", "P-Core #1 Distance to TjMax", "Temperature", "57.0 \u00b0C"),
        _sensor("/intelcpu/0/load/20", "CPU Core #19", "Load", "NaN %"),
    ]},
]}]}


def test_lhm_real_v096_format():
    parsed = parse_lhm_data(REAL_TREE)
    assert parsed.error is None and parsed.skipped == 1                     # only the "NaN %" load
    reading = lhm_cpu_reading(parsed.sensors)
    assert reading.pop("cpu_tjmax_distance") == (57.0, "C") and reading.pop("cpu_at_heat_limit") == (0.0, "share")
    assert reading == {"cpu_temperature_hottest": (52.0, "C"),              # not the 57 "Distance to TjMax"
                       "cpu_package_power": (17.3, "W"),
                       "cpu_core_clock_avg": ((4063.0 + 4558.5) / 2, "MHz")}


def test_lhm_raw_value_in_other_windows_cultures():
    tree = {"id": 0, "Text": "S", "Children": [{"id": 1, "Text": "CPU", "HardwareId": "/amdcpu/0", "Children": [
        _sensor("/amdcpu/0/power/0", "Package", "Power", "17,3 W"),
        _sensor("/amdcpu/0/temperature/0", "Core (Tctl/Tdie)", "Temperature",
                "\u0666\u0665\u066b\u0665 \u00b0C"),
        _sensor("/amdcpu/0/temperature/1", "CCD1", "Temperature", "1.234.5 \u00b0C"),
    ]}]}
    parsed = parse_lhm_data(tree)
    assert parsed.skipped == 1
    assert lhm_cpu_reading(parsed.sensors) == {"cpu_temperature_hottest": (65.5, "C"), "cpu_package_power": (17.3, "W")}


def test_lhm_answering_without_sensors_is_not_called_unreachable():
    ok, reason = LhmSource(opener=lhm_opener({"id": 0, "Text": "Sensor", "Children": []})).available()
    assert not ok and "answered" in reason and "no sensors in data.json" in reason and "not reachable" not in reason


def test_lhm_refuses_non_local_address():
    seen = []
    ok, reason = LhmSource("http://192.168.1.5:8085/data.json", opener=lhm_opener(TREE, seen)).available()
    assert not ok and "only a local" in reason and seen == []
    assert is_loopback_url("http://localhost:8085/data.json") and not is_loopback_url("https://127.0.0.1/x")


class Times(tuple):
    """Like psutil's scputimes: a tuple of (user, system, idle) with an .idle field."""
    @property
    def idle(self):
        return self[2]


def fake_psutil(temps=None, freq=3600.0):
    ticks = iter([Times((0.0, 0.0, 0.0))] + [Times((37.5 * i, 0.0, 62.5 * i)) for i in range(1, 100)])
    return SimpleNamespace(
        cpu_times=lambda: next(ticks),
        cpu_percent=lambda interval=None: 0.0,          # must not be used (shared window, see sources.py)
        virtual_memory=lambda: SimpleNamespace(percent=52.0),
        sensors_temperatures=lambda: temps or {},
        cpu_freq=lambda: SimpleNamespace(current=freq))


def test_psutil_windows_has_no_clock_or_temperature():
    now = [0.0]
    src = PsutilSource(fake_psutil(), platform_name="win32", clock=lambda: now[0])
    assert src.available() == (True, "CPU load and memory")
    now[0] = 1.0
    assert src.read() == {"cpu_load": (37.5, "%"), "ram_used": (52.0, "%")}


def test_psutil_load_needs_a_measurement_window():
    now = [0.0]
    src = PsutilSource(fake_psutil(), platform_name="win32", clock=lambda: now[0])
    src.available()
    now[0] = 0.05                    # too soon after priming: no load value rather than a noisy 0
    assert "cpu_load" not in src.read()
    now[0] = 0.6
    assert src.read()["cpu_load"] == (37.5, "%")
    assert "cpu_load" not in PsutilSource(fake_psutil(), platform_name="win32").read()   # never primed


def test_psutil_load_ignores_idle_only_or_frozen_counters():
    flat = SimpleNamespace(cpu_times=lambda: Times((1.0, 1.0, 1.0)),
                           virtual_memory=lambda: SimpleNamespace(percent=10.0))
    now = [0.0]
    src = PsutilSource(flat, platform_name="win32", clock=lambda: now[0])
    src.available()
    now[0] = 2.0
    assert src.read() == {"ram_used": (10.0, "%")}          # no time passed in the counters: no value


def test_psutil_linux_temperature_and_clock():
    temps = {"k10temp": [SimpleNamespace(current=63.0), SimpleNamespace(current=70.25)],
             "nvme": [SimpleNamespace(current=99.0)]}
    reading = PsutilSource(fake_psutil(temps), platform_name="linux").read()
    assert reading["cpu_temperature_hottest"] == (70.25, "C") and reading["cpu_clock_avg"] == (3600.0, "MHz")
    bare = PsutilSource(fake_psutil({}, freq=0.0), platform_name="linux").read()
    assert "cpu_temperature_hottest" not in bare and "cpu_clock_avg" not in bare


def test_default_sources_per_platform():
    assert [s.name for s in default_sources("win32", "arm64")][1:4] == ["LibreHardwareMonitor", "Windows counters",
                                                                        "nvidia-smi"]
    assert [s.name for s in default_sources("win32", "x64")] == ["psutil", "LibreHardwareMonitor", "nvidia-smi",
                                                          "GPU memory", "other programs", "GPU other programs"]
    assert [s.name for s in default_sources("linux")] == ["thermal zones", "Raspberry Pi", "psutil", "Intel graphics", "amdgpu", "nvidia-smi",
                                                          "GPU memory", "other programs", "GPU other programs", "RAPL",
                                                          "CPU heat limit", "NVMe drives", "Intel NPU"]


def _heat_source(tmp_path, chips=None):
    from app.telemetry.sources import CpuHeatSource
    return CpuHeatSource(str(tmp_path / "cpu"), str(tmp_path / "thermal"),
                         SimpleNamespace(sensors_temperatures=lambda: chips or {}))


def test_an_intel_processor_that_lowers_its_power_for_heat_is_seen(tmp_path):
    # GMKtec G2 Plus, 2026-12-24: 94 C, 11 of its 15 W, its counter rose every second and the report said "no limit"
    count = tmp_path / "cpu/cpu0/thermal_throttle/package_throttle_count"
    count.parent.mkdir(parents=True)
    count.write_text("24892\n")
    src = _heat_source(tmp_path)
    assert src.available()[0] and src.read() == {"cpu_at_heat_limit": (0.0, "share")}   # counted before the run
    said = []
    for value in (24900, 24900, 24980, 25050, 25120, 25120):
        count.write_text(f"{value}\n")
        said.append(src.read()["cpu_at_heat_limit"][0])
    assert said == [0.0, 0.0, 0.0, 1.0, 1.0, 0.0]               # one lone spike is not a slow processor


def test_amd_and_arm_processors_say_their_heat_limit_another_way(tmp_path):
    def chip(now, critical):
        return {"k10temp": [SimpleNamespace(current=now, critical=critical)]}
    assert _heat_source(tmp_path, chip(80.0, 95.0)).read() == {"cpu_at_heat_limit": (0.0, "share")}
    assert _heat_source(tmp_path, chip(95.0, 95.0)).read() == {"cpu_at_heat_limit": (1.0, "share")}
    none = _heat_source(tmp_path, chip(95.0, None))             # the board did not switch it on: nothing is said
    assert not none.available()[0] and none.read() == {}
    for i, kind in enumerate(("cpufreq-cpu0", "pwm-fan")):
        folder = tmp_path / f"thermal/cooling_device{i}"
        folder.mkdir(parents=True)
        (folder / "type").write_text(kind + "\n")
        (folder / "cur_state").write_text("3\n" if i else "0\n")
    arm = _heat_source(tmp_path)
    assert arm.available()[0] and arm.read() == {"cpu_at_heat_limit": (0.0, "share")}   # its fan is no limit
    (tmp_path / "thermal/cooling_device0/cur_state").write_text("2\n")
    assert arm.read() == {"cpu_at_heat_limit": (1.0, "share")}


def test_thermal_zones_give_cpu_and_gpu_temperature_and_the_gpu_clock():
    # Radxa Dragon Q8B, 2026-10-22: the stress report had no GPU chart and no CPU temperature
    from app.telemetry.sources import ThermalZoneSource
    files = {"/t/thermal_zone0/type": "cpu0-0-thermal\n", "/t/thermal_zone0/temp": "39200\n",
             "/t/thermal_zone1/type": "gpuss-0-thermal\n", "/t/thermal_zone1/temp": "41600\n",
             "/t/thermal_zone2/type": "gpuss-2-thermal\n", "/t/thermal_zone2/temp": "45300\n",
             "/t/thermal_zone3/type": "cluster1-thermal\n", "/t/thermal_zone3/temp": "40300\n",
             "/t/thermal_zone4/type": "pmc8280c-thermal\n", "/t/thermal_zone4/temp": "88000\n",
             "/t/thermal_zone5/type": "cpu7-1-thermal\n", "/t/thermal_zone5/temp": "-40960\n",
             "/d/3d00000.gpu/cur_freq": "690000000\n"}
    dirs = {"/t": ["thermal_zone0", "thermal_zone1", "thermal_zone2", "thermal_zone3", "thermal_zone4",
                   "thermal_zone5", "cooling_device0"], "/d": ["1d84000.ufshc", "3d00000.gpu"]}

    def read(path):
        if path not in files:
            raise OSError(path)
        return files[path]
    src = ThermalZoneSource("/t", "/d", listdir=lambda p: dirs[p], read_text=read)
    assert src.available() == (True, "CPU temperature, GPU temperature, GPU clock")
    assert src.read() == {"cpu_temperature_hottest": (40.3, "C"), "gpu0_temperature": (45.3, "C"),
                          "gpu0_sm_clock": (690.0, "MHz")}
    nothing = ThermalZoneSource("/t", "/d", listdir=lambda p: (_ for _ in ()).throw(OSError(p)), read_text=read)
    assert nothing.available()[0] is False and nothing.read() == {}


def _amd_files(metrics_rev):
    files = {"/drm/card1/device/gpu_busy_percent": "87\n", "/drm/card1/device/hwmon/hwmon5/freq1_input": "1800000000\n",
             "/drm/card1/device/hwmon/hwmon5/temp1_input": "66000\n",
             "/drm/card1/device/hwmon/hwmon5/power1_input": "20125000\n"}
    dirs = {"/drm": ["card0", "card1", "card1-eDP-1", "renderD128"], "/drm/card1/device/hwmon": ["hwmon5"]}

    def read(path):
        if path not in files:
            raise OSError(path)
        return files[path]

    def read_bytes(path):
        if path != "/drm/card1/device/gpu_metrics" or metrics_rev is None:
            raise OSError(path)
        return bytes([0x60, 0x00, metrics_rev, 0x01])
    return dict(root="/drm", listdir=lambda p: dirs[p] if p in dirs else (_ for _ in ()).throw(OSError(p)),
                read_text=read, read_bytes=read_bytes)


def test_amdgpu_integrated_gives_load_clock_temperature_and_chip_power_as_cpu_power():
    from app.telemetry.sources import AmdGpuSource
    src = AmdGpuSource(**_amd_files(2))           # gpu_metrics v2: an APU (GEEKOM A5, Ryzen 7 7730U)
    assert src.available()[0] is True and "integrated" in src.available()[1]
    assert src.read() == {"gpu0_load": (87.0, "%"), "gpu0_sm_clock": (1800.0, "MHz"),
                          "gpu0_temperature": (66.0, "C"), "cpu_package_power": (20.125, "W")}


def test_amdgpu_card_power_is_the_gpu_power_and_no_amdgpu_is_unavailable():
    from app.telemetry.sources import AmdGpuSource
    assert AmdGpuSource(**_amd_files(1)).read()["gpu0_power"] == (20.125, "W")
    assert "cpu_package_power" not in AmdGpuSource(**_amd_files(None)).read()     # unknown: not called the CPU's
    none = AmdGpuSource("/drm", listdir=lambda p: ["card0"], read_text=lambda p: (_ for _ in ()).throw(OSError(p)))
    assert none.available()[0] is False and none.read() == {}


def test_lhm_amd_gpu_reading():
    from app.telemetry.sources import lhm_amd_gpu_reading
    from app.telemetry.lhm import LhmSensor

    def s(hw, kind, name, v):
        return LhmSensor(f"{hw}/{kind}/{name}", hw, "AMD Radeon(TM) Graphics", name, kind, v, "")
    sensors = [s("/gpu-amd/0", "Load", "GPU Core", 95.0), s("/gpu-amd/0", "Clock", "GPU Core", 2000.0),
               s("/gpu-amd/0", "Clock", "GPU Memory", 3200.0), s("/gpu-amd/0", "Temperature", "GPU Core", 64.0),
               s("/gpu-amd/0", "Power", "GPU Core", 9.0), s("/gpu-amd/0", "Power", "GPU Package", 12.0),
               s("/gpu-amd/1", "Load", "GPU Core", 5.0), s("/amdcpu/0", "Power", "Package", 20.0)]
    assert lhm_amd_gpu_reading(sensors) == {"gpu0_load": (95.0, "%"), "gpu0_sm_clock": (2000.0, "MHz"),
                                            "gpu0_temperature": (64.0, "C"), "gpu0_power": (12.0, "W")}
    assert lhm_amd_gpu_reading(sensors[-1:]) == {}


def test_each_reading_says_battery_or_charger_where_there_is_a_battery():
    from types import SimpleNamespace
    from app.telemetry.sources import PsutilSource
    mem = SimpleNamespace(percent=10.0, total=8 * 2**30, available=4 * 2**30)

    def ps(battery):
        return SimpleNamespace(virtual_memory=lambda: mem, sensors_battery=lambda: battery,
                               cpu_times=lambda: None)
    read = lambda b: PsutilSource(ps(b), platform_name="win32", clock=lambda: 0.0,
                                  mode_of=lambda on_battery, _: 1.0 if on_battery else 3.0).read()
    assert read(SimpleNamespace(power_plugged=False))["on_battery"] == (100.0, "%")
    assert read(SimpleNamespace(power_plugged=False))["power_mode"] == (1.0, "")      # the battery's own mode
    assert read(SimpleNamespace(power_plugged=True))["on_battery"] == (0.0, "%")
    assert "on_battery" not in read(None)                                   # a desktop


def test_the_power_mode_is_read_on_windows_and_linux():
    from app.telemetry.sources import power_mode
    assert power_mode(False, "win32", windows="DED574B5-45A0-4F42-8737-46345C09C238") == 3.0
    assert power_mode(True, "win32", windows="00000000-0000-0000-0000-000000000000") == 2.0
    assert power_mode(True, "win32", windows="961cc777-2547-4f9d-8174-7d86181b8a7a") == 1.0
    assert power_mode(False, "linux", read=lambda p: "balanced-performance\n") == 2.5

    def none(p):
        raise OSError(p)
    assert power_mode(False, "linux", read=none, profile_of=lambda: "power-saver") == 1.0
    assert power_mode(False, "linux", read=none, profile_of=lambda: "custom") is None
    assert power_mode(False, "darwin") is None


def test_intel_graphics_on_linux_load_clock_and_power():
    """Owner 2026-12-13: glmark2 on the StarLite (i915) had no graphics readings."""
    from app.telemetry.sources import IntelGpuSource
    files = {"/drm/card1/gt_act_freq_mhz": "1350\n", "/rapl/intel-rapl:0:1/name": "uncore\n",
             "/rapl/intel-rapl:0:0/name": "core\n", "/rapl/intel-rapl:0:1/energy_uj": "1000000"}
    dirs = {"/drm": ["card1", "card1-eDP-1", "renderD128"], "/rapl": ["intel-rapl:0", "intel-rapl:0:0", "intel-rapl:0:1"]}

    def read(path):
        if path not in files:
            raise OSError(path)
        return files[path]
    t = [0.0]
    engine = [0]

    def clients():
        return {("0000:00:02.0", 1): (42, {"pdev": "0000:00:02.0", "engines": {"render": engine[0]},
                                          "capacity": {}, "cycles": {}, "memory": 0})}
    src = IntelGpuSource(root="/drm", rapl_root="/rapl", clock=lambda: t[0], listdir=lambda d: dirs[d],
                         read_text=read, driver_of=lambda card: "i915", clients=clients)
    src.pdev_of = lambda card: "0000:00:02.0"
    assert src.available() == (True, "Intel graphics: load, clock, power, in the processor")
    assert src.read() == {"gpu0_sm_clock": (1350.0, "MHz")}           # the first read starts the window
    t[0], engine[0] = 1.0, 600_000_000
    files["/rapl/intel-rapl:0:1/energy_uj"] = "4000000"
    out = src.read()
    assert out["gpu0_load"] == (60.0, "%") and out["gpu0_power"] == (3.0, "W")
    assert "gpu0_limit_power" not in out                              # no throttle files: nothing said
    # owner 2026-12-14: the driver's throttle reasons say what held the clock down (i915; xe has its own path)
    for reason in ("pl1", "pl2", "pl4", "vr_tdc", "thermal", "prochot", "ratl", "vr_thermalert"):
        files[f"/drm/card1/gt/gt0/throttle_reason_{reason}"] = "1\n" if reason == "pl1" else "0\n"
    out = src.read()
    assert out["gpu0_limit_power"] == (1.0, "share") and out["gpu0_limit_heat"] == (0.0, "share")
    files["/drm/card1/gt/gt0/throttle_reason_pl1"] = "0\n"
    files["/drm/card1/gt/gt0/throttle_reason_prochot"] = "1\n"
    out = src.read()
    assert out["gpu0_limit_power"] == (0.0, "share") and out["gpu0_limit_heat"] == (1.0, "share")
    none = IntelGpuSource(root="/drm", listdir=lambda d: ["card0"], driver_of=lambda card: "amdgpu")
    assert none.available()[0] is False


def test_power_now_says_source_and_mode_and_waits_between_reads():
    from types import SimpleNamespace
    from app.telemetry import sources
    sources._NOW.update(at=None, text="")
    t = [100.0]
    batt = SimpleNamespace(sensors_battery=lambda: SimpleNamespace(power_plugged=False))
    asked = []
    mode = lambda on_battery: asked.append(on_battery) or 3.0
    assert sources.power_now(batt, mode, clock=lambda: t[0]) == "On battery · Best performance"
    assert asked == [True]
    plugged = SimpleNamespace(sensors_battery=lambda: SimpleNamespace(power_plugged=True))
    t[0] = 105.0                                   # within 10 s: the last line, nothing read
    assert sources.power_now(plugged, mode, clock=lambda: t[0]) == "On battery · Best performance"
    t[0] = 111.0
    assert sources.power_now(plugged, lambda b: 2.0, clock=lambda: t[0]) == "On charger · Balanced"
    desk = SimpleNamespace(sensors_battery=lambda: None)
    t[0] = 130.0
    assert sources.power_now(desk, lambda b: 2.0, clock=lambda: t[0]) == "Balanced"
    t[0] = 150.0
    assert sources.power_now(desk, lambda b: None, clock=lambda: t[0]) == ""
    t[0] = 170.0                                   # Windows: the Control Panel plan beside the mode
    assert sources.power_now(desk, lambda b: 3.0, clock=lambda: t[0], plan_of=lambda: "High performance") \
        == "High performance plan · Best performance"
    sources._NOW.update(at=None, text="")


def test_power_parts_colors_each_part():
    from app.telemetry.sources import power_parts
    assert power_parts("On battery · Power saving") == [["On battery", "#dc2626"], ["Power saving", "#d97706"]]
    assert power_parts("On charger · Best performance")[0] == ["On charger", "#16a34a"]
    assert power_parts("Balanced") == [["Balanced", "#2563eb"]]
    assert power_parts("") == []
    assert power_parts("Balanced plan · Best performance") == [["Balanced plan", "#2563eb"], ["Best performance", "#7c3aed"]]
    assert power_parts("Power saver plan")[0][1] == "#d97706"


def test_plugged_reads_any_mains_supply_name(tmp_path):
    # StarLite 2026-12-14: ADP1 online while the full battery said "Discharging": on the charger
    from types import SimpleNamespace
    from app.telemetry.sources import plugged
    for name, kind, online in (("ADP1", "Mains", "1"), ("BAT0", "Battery", "")):
        d = tmp_path / name
        d.mkdir()
        (d / "type").write_text(kind + "\n")
        if online:
            (d / "online").write_text(online + "\n")
    full = SimpleNamespace(power_plugged=False)
    assert plugged(full, "linux", str(tmp_path)) is True
    (tmp_path / "ADP1" / "online").write_text("0\n")
    assert plugged(SimpleNamespace(power_plugged=True), "linux", str(tmp_path)) is False
    assert plugged(full, "win32", str(tmp_path)) is False          # Windows: psutil's answer
    assert plugged(full, "linux", str(tmp_path / "none")) is False  # no sysfs: psutil's answer
    assert plugged(None, "linux", str(tmp_path)) is None


def test_power_bar_links_and_settings_places():
    from app.ui.tests_page import open_power_setting, power_bar_html, power_kind
    assert [power_kind(p) for p in ("On battery", "Balanced plan", "Best performance")] == ["source", "plan", "mode"]
    html = power_bar_html([["On charger", "#16a34a"], ["Balanced plan", "#2563eb"], ["Best performance", "#7c3aed"]])
    assert 'href="power:source" style="color:#16a34a' in html and 'href="power:plan"' in html
    assert 'href="power:mode" style="color:#7c3aed' in html and html.count(" · ") == 2
    ran, urls = [], []
    assert open_power_setting("plan", "win32", popen=ran.append, open_url=urls.append)
    assert open_power_setting("mode", "win32", popen=ran.append, open_url=urls.append)
    assert ran == [["control.exe", "powercfg.cpl"]] and urls == ["ms-settings:powersleep"]
    assert open_power_setting("mode", "linux", "KDE", popen=ran.append)
    assert open_power_setting("mode", "linux", "ubuntu:GNOME", popen=ran.append)
    assert ran[-2:] == [["systemsettings", "kcm_powerdevilprofilesconfig"], ["gnome-control-center", "power"]]
    assert open_power_setting("mode", "linux", "XFCE", popen=ran.append) is False


def test_amdgpu_without_a_load_file_reads_load_from_fdinfo():
    """Owner 2026-12-14: the AMD BC-250 refuses gpu_busy_percent ("Operation not supported"): it was taken for no AMD
    graphics, so This PC had no GPU load, temperature or power."""
    import errno
    from app.telemetry.sources import AmdGpuSource
    files = _amd_files(2)
    plain = files["read_text"]

    def read(path):
        if path == "/drm/card1/device/gpu_busy_percent":
            raise OSError(errno.EOPNOTSUPP, "Operation not supported")
        return plain(path)
    times = iter([10.0, 12.0])
    reads = iter([{("p", 1): (1, {"pdev": "0000:01:00.0", "engines": {"gfx": 0}, "capacity": {}, "cycles": {}})},
                  {("p", 1): (1, {"pdev": "0000:01:00.0", "engines": {"gfx": 1_000_000_000}, "capacity": {}, "cycles": {}})}])
    src = AmdGpuSource(root="/drm", listdir=files["listdir"], read_text=read, read_bytes=files["read_bytes"],
                       clients=lambda: next(reads), clock=lambda: next(times), pdev_of=lambda d: "0000:01:00.0")
    assert src.available()[0] is True
    first = src.read()
    assert "gpu0_load" not in first and first["gpu0_temperature"] == (66.0, "C")
    assert src.read()["gpu0_load"] == (50.0, "%")       # 1 s busy in 2 s


def test_this_pc_vram_tile_reads_amd_memory_on_linux():
    """Owner 2026-12-14 (BC-250): VRAM in use said 'not read' though amdgpu gives mem_info_vram_used."""
    from app.ui.this_pc_page import live_texts
    tiles = {t[0]: t for t in live_texts({"gpumem0_dedicated": (0.4, "GiB"), "gpumem0_dedicated_total": (0.5, "GiB")})}
    assert tiles["VRAM in use"][1:] == ("0.4 GB", "of 0.5 GB")
    tiles = {t[0]: t for t in live_texts({"gpu0_vram_used": (11.4, "GiB"), "gpu0_vram_total": (23.6, "GiB")})}
    assert tiles["VRAM in use"][1:] == ("11.4 GB", "of 23.6 GB")
