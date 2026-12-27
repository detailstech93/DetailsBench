"""Idle power (owner 2026-12-24): the whole PC's watts while it does nothing, ready for work, its screen on.

After SPEC's Power and Performance Methodology 2.3 (section 3.2): a fixed time to settle first, the same for every
PC, then an average over fixed minutes. Here 4 minutes of rest (the warm-up run, not counted), then three readings
of 4 minutes.

The watts are the smart plug's, or the battery's drain on battery. A CPU's or graphics card's own reading is not
the whole PC: without a plug or a battery there is no result. A battery that charges, or gives a part beside the
charger, makes the plug's watts another PC's: no result either.

The graphics card is not read at all here: nvidia-smi wakes a laptop's sleeping card, and asked every second the test
would measure its own readings.
"""

import sys
import time
from typing import Callable, List, Optional, Tuple

from app.automation.workload import RunContext, Workload, WorkloadResult

TEST_ID, KIND = "idle_power", "idle"
MINUTES = 4
SETTLE = 20                 # seconds before each reading: the app's own work around a run dies down
BATTERY_EVERY = 30          # seconds between looks at the battery
ENOUGH = 0.8                # of the seconds must have a reading
QUIET_EVERY = 5.0           # seconds between the other readings (CPU load, other programs): fewer, less work
# programs that read the graphics card all the time, which can keep it awake
WATCHERS = ("librehardwaremonitor", "openhardwaremonitor", "hwinfo", "msiafterburner", "gpu-z", "hwmonitor", "nvtop",
            "btop", "mangohud")


def quiet_sampler():
    """The readings that leave the graphics card asleep."""
    from app.telemetry import sources as s
    from app.telemetry.other_programs import OtherProgramsSource
    from app.telemetry.sampler import TelemetrySampler

    class Quiet(s.PsutilSource):
        def _linux(self) -> bool:       # its temperatures come from every chip, a graphics card's too
            return False
    found = [Quiet(), OtherProgramsSource()] + s._room_sources()
    if sys.platform.startswith("linux"):
        found += [s.RaplSource(), s.RaspberryPiSource()]
    return TelemetrySampler(found, QUIET_EVERY)


def _on_charger() -> Optional[bool]:
    """None without a battery."""
    import psutil
    from app.telemetry.sources import plugged
    battery = getattr(psutil, "sensors_battery", lambda: None)()
    return plugged(battery) if battery is not None else None


def _watchers() -> List[str]:
    import psutil
    names = {str(p.info.get("name") or "") for p in psutil.process_iter(["name"])}
    return sorted(n.removesuffix(".exe") for n in names if n.lower().startswith(WATCHERS))


def _plugs() -> list:
    from app.telemetry.sources import _plug_sources
    return _plug_sources()


def _brightness() -> Optional[int]:
    from app.battery_test import brightness
    return brightness()


def _battery():
    from app.telemetry.battery import BatterySource
    return BatterySource()


def _flow() -> Optional[str]:
    from app.telemetry.battery import flow
    return flow()


class IdlePowerWorkload(Workload):
    id, display_name, benchmark_type = TEST_ID, "Idle power", KIND
    fixed_counts = (1, 3)                           # the 4 minutes of rest, then three readings
    timeout_seconds = MINUTES * 60 + SETTLE + 120
    verified = True

    def __init__(self, plugs: Callable = _plugs, battery: Callable = _battery, on_charger: Callable = _on_charger,
                 flow: Callable = _flow, brightness: Callable = _brightness, watchers: Callable = _watchers,
                 clock: Callable = time.monotonic):
        self.plugs, self.battery, self.on_charger, self.flow = plugs, battery, on_charger, flow
        self.brightness, self.watchers, self.clock = brightness, watchers, clock
        self.progress = None

    new_sampler = staticmethod(quiet_sampler)

    def minutes(self) -> float:
        return MINUTES + SETTLE / 60

    # owner 2026-12-25: said on the Tests screen instead of "cannot run": the test works, this PC only lacks the plug
    lacks = "needs a smart plug"

    def availability(self) -> Tuple[bool, str]:
        if self.plugs() or self.on_charger() is not None:
            return True, "built in"
        return False, "needs a smart plug (set it on This PC) or a battery: the whole PC's watts are measured"

    def describe_command(self) -> Optional[str]:
        return "Idle power: 4 minutes of rest, then 3 readings of 4 minutes (built in). Leave the PC alone meanwhile"

    def _battery_problem(self) -> Optional[str]:
        found = self.flow()
        if found == "charging":
            return "the battery is charging: the plug reads more than the PC uses. Run it when the battery is full"
        if found == "discharging":
            return ("the battery gives a part of the power beside the charger: the plug reads less than the PC uses. "
                    "Unplug the charger to measure on battery")
        return None

    def _source(self):
        """(source, its reading's name, words, None) or (None, "", "", why not)."""
        charger = self.on_charger()
        if charger is False:
            return self.battery(), "battery_power", "the battery", None
        plugs = self.plugs()
        if not plugs:
            why = "no smart plug is set on This PC" + (". Set one, or unplug the charger" if charger else "")
            return None, "", "", why
        problem = self._battery_problem() if charger is not None else None
        ok, why = (False, problem) if problem else plugs[0].available()
        return (plugs[0], "plug_power", "the smart plug", None) if ok else (None, "", "", why)

    def run(self, ctx: RunContext) -> WorkloadResult:
        started = self.clock()

        def ended(status, error):
            return WorkloadResult(status, error=error, duration_seconds=round(self.clock() - started, 3))
        source, key, words, why = self._source()
        if source is None:
            return ended("skipped", why)            # its other runs would say the same
        notes = [f"Measured from: {words}"]
        bright = self.brightness()
        if bright is not None:
            notes.append(f"Built-in screen: on, {bright}% bright, its watts are in the result")
        watchers = self.watchers()
        if watchers:
            notes.append("Reads the graphics card: " + ", ".join(watchers) + " was running and can keep the card awake")
        if ctx.stop_event.wait(SETTLE):
            return ended("cancelled", "stopped by user")
        begin, points, tries, looked = self.clock(), [], 0, self.clock()
        while (now := self.clock()) - begin < MINUTES * 60:
            self.progress = ((now - begin) / (MINUTES * 60), MINUTES * 60 - (now - begin))
            tries += 1
            try:
                value = (source.read() or {}).get(key)
            except Exception:
                value = None                        # one lost answer; too many of them fail the run below
            if value:
                points.append((round(now - started, 1), float(value[0])))
            if now - looked >= BATTERY_EVERY:
                looked = now
                changed = self.on_charger()
                if key == "battery_power" and changed or key == "plug_power" and changed is False:
                    return ended("failed", "the charger was plugged in or out during the reading")
                problem = self._battery_problem() if key == "plug_power" and changed else None
                if problem:
                    return ended("failed", problem)
            if ctx.stop_event.wait(max(0.0, 1.0 - (self.clock() - now))):
                return ended("cancelled", "stopped by user")
        end = self.clock()
        watts = [w for _, w in points]
        if len(watts) < max(1, ENOUGH * tries):
            return ended("failed", f"{words} answered only {len(watts)} of {tries} times")
        after = self.brightness() if bright is not None else None
        if after is not None and after != bright:       # automatic brightness, or changed by hand
            notes = [n.replace(f"{bright}% bright", f"{bright}% to {after}% bright") for n in notes]
        mean = sum(watts) / len(watts)
        if mean <= 0:
            return ended("failed", f"{words} read 0 W: is this PC on that plug?")
        if len(set(watts)) == 1:
            notes.append("Steady reading: the same number all the time, so it may be rounded or old")
        name = f"tel_{key}"
        return WorkloadResult(
            "completed", score=round(mean, 2), unit="W", note="; ".join(notes),
            metrics={f"{name}_avg": (mean, "W"), f"{name}_max": (max(watts), "W"), f"{name}_min": (min(watts), "W")},
            series={name: ("W", points)}, duration_seconds=round(end - started, 3),
            measured_window=(begin - started, end - started))
