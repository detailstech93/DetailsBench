"""Plan 3.1: power at rest, read in the same seconds as the rest check (no hardware: fake sources and files)."""
from app.environment import conditions as c
from app.telemetry.battery import BatterySource, _linux_watts


def test_linux_battery_watts_only_while_discharging():
    files = {"/p/BAT0/status": "Discharging", "/p/BAT0/power_now": "7500000",
             "/p/BAT1/status": "Discharging", "/p/BAT1/current_now": "500000", "/p/BAT1/voltage_now": "12000000"}

    def read(path):
        path = path.replace("\\", "/")
        if path not in files:
            raise OSError(path)
        return files[path]
    import glob
    real = glob.glob
    glob.glob = lambda pattern: ["/p/BAT0", "/p/BAT1"]
    try:
        assert _linux_watts("/p", read) == 13.5          # 7.5 W + 0.5 A x 12 V
        files["/p/BAT0/status"] = files["/p/BAT1/status"] = "Charging"
        assert _linux_watts("/p", read) is None          # on the charger: nothing
    finally:
        glob.glob = real


def test_battery_source_gives_nothing_without_a_reading():
    assert BatterySource(reader=lambda: None).read() == {}
    assert BatterySource(reader=lambda: 9.876).read() == {"battery_power": (9.88, "W")}
    assert BatterySource(reader=lambda: 1 / 0).read() == {}


class Fake:
    def __init__(self, reads, ok=True):
        self.reads, self.ok, self.name = list(reads), ok, "fake"

    def available(self):
        return self.ok, ""

    def read(self):
        return self.reads.pop(0) if self.reads else {}


def test_watch_keeps_the_middle_of_each_part_read_three_times():
    plug = Fake([{"plug_power": (v, "W")} for v in (20, 18, 19, 40)])
    gpu = Fake([{"gpu0_power": (9.0, "W"), "gpu0_load": (1, "%")}, {"gpu0_power": (11.0, "W")}])   # twice only
    off = Fake([{"cpu_package_power": (5.0, "W")}] * 5, ok=False)
    w = c.PowerWatch([plug, gpu, off], interval=0.01).start()
    import time
    time.sleep(0.3)
    power = w.stop()
    assert power == {"plug_power": 19.5}
    assert c.power_item({"plug_power": 18.0, "gpu0_power": 9.04}) == \
        {"name": "Power at rest", "value": "whole PC 18.0 W · GPU 9.0 W", "ok": True, "advice": ""}


def test_library_line_says_power_at_rest():
    from app.library.view import ran_with
    lines = ran_with({"run": {"power_at_rest": {"cpu_package_power": 4.0, "plug_power": 18.25}}})
    assert "at rest whole PC 18.2 W, CPU 4.0 W" in lines
