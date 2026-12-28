"""Windows on ARM: what LibreHardwareMonitor does not give, from Windows' own performance counters, no admin rights
(owner 2026-12-28: LibreHardwareMonitor first; what it does not give comes from here, each reading by itself).

- cpu_clock_avg     Processor Information, Processor Frequency: the average of all cores
- gpu0_load         GPU Engine, all programs together, the busiest engine type (the number Task Manager shows)
- temperatures      Thermal Zone Information. Windows gives the zones without saying what they measure, so only a chip
                    whose zones were measured under load is read (CHIP_ZONES); any other stays empty, with the reason.
                    "The hottest zone" would be wrong: at rest the Dragon Q8B's hottest is no part of the chip (TZ35).
- board_power       Energy Meter, SYSTEM_TOTAL: only on a board where it was held against a smart plug (METERED_BOARDS)

What this source gives is fixed when it starts: LibreHardwareMonitor closing during a run never mixes two sources.

The zones have their own query and a time limit: on the Dragon Q8B their counter stopped answering in the middle of a
CPU stress (2026-12-28, every other counter still did) and the whole line waited on it. Once silent, they are not asked
again until the app is restarted.
"""

import queue
import threading
import time
from typing import Callable, Dict, Optional, Tuple

Reading = Dict[str, Tuple[float, str]]

# Measured on the Radxa Dragon Q8B (Snapdragon 8cx Gen 3), 2026-12-28: TZ0/TZ1 rose with the four slow cores
# (35 -> 50 C), TZ2/TZ3 with the four fast ones (36 -> 77 C), TZ5 with the graphics (35 -> 46 C). TZ99 is the hottest of
# them all, graphics too, so it is not the CPU's.
CHIP_ZONES = {"8cx gen 3": {"cpu": ("TZ0", "TZ1", "TZ2", "TZ3"), "gpu": ("TZ5",)}}
# the same board, against a smart plug: 4.1 / 11.2 / 25.9 W here, 5.8 / 13.9 / 31.9 W at the wall (its adapter included)
METERED_BOARDS = ("Radxa Dragon Q8B",)
CLOCK = r"\Processor Information(_Total)\Processor Frequency"
ZONES = r"\Thermal Zone Information(*)\High Precision Temperature"        # tenths of a kelvin
METER = r"\Energy Meter(SYSTEM_TOTAL)\Power"                              # milliwatts
ZONES_ANSWER_WITHIN = 5.0       # seconds; the counter normally answers at once
SILENT = "Windows' temperature counter stopped answering (a restart of the PC brings it back)"
_silent = threading.Event()
BIOS_KEY, CPU_KEY = r"HARDWARE\DESCRIPTION\System\BIOS", r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"


def names() -> Tuple[str, str]:
    """(the processor's name, the board's or PC's name), "" when Windows does not say."""
    import winreg
    out = []
    for path, value in ((CPU_KEY, "ProcessorNameString"), (BIOS_KEY, "SystemProductName")):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
                out.append(str(winreg.QueryValueEx(key, value)[0]).strip())
        except OSError:
            out.append("")
    return out[0], out[1]


def card_load(values: Dict[str, float], luid: Tuple[int, int]) -> Optional[float]:
    """The card's load in %: each engine type summed over all programs, the busiest type; None with no engine of it."""
    from app.telemetry.gpu_programs import INSTANCE
    types: Dict[str, float] = {}
    for instance, value in values.items():
        m = INSTANCE.match(instance.split("#")[0])
        if m and (int(m.group(2), 16), int(m.group(3), 16)) == luid:
            types[m.group(4).lower()] = types.get(m.group(4).lower(), 0.0) + max(0.0, value)
    return round(min(100.0, max(types.values())), 1) if types else None


def hottest(values: Dict[str, float], zones) -> Optional[float]:
    r"""The hottest of `zones` in C, from {"\_SB.TZ0": tenths of a kelvin}; a zone out of 0-150 C is no reading."""
    found = [value / 10 - 273.15 for name, value in values.items() if name.rsplit(".", 1)[-1].upper() in zones]
    found = [c for c in found if 0 < c < 150]
    return round(max(found), 1) if found else None


def within(seconds: float, work: Callable):
    """work()'s answer, or TimeoutError after `seconds`: its thread is left behind, a call Windows never answers cannot
    be ended."""
    answer: queue.Queue = queue.Queue()

    def run():
        try:
            answer.put((work(), None))
        except Exception as e:
            answer.put((None, e))
    threading.Thread(target=run, name="temperature counter", daemon=True).start()
    try:
        value, error = answer.get(timeout=seconds)
    except queue.Empty:
        raise TimeoutError(f"no answer in {seconds:g} s") from None
    if error is not None:
        raise error
    return value


class WindowsArmSource:
    name = "Windows counters"

    def __init__(self, lhm=None, adapters: Optional[Callable] = None, counters: Optional[Callable] = None,
                 names_of: Callable = names):
        self.lhm = lhm                         # asked before this one: what it gives is left to it
        self._adapters_fn, self._counters_fn, self._names_of = adapters, counters, names_of
        self._counters, self.luid, self.zones, self.skip = None, None, {}, set()
        self._zone_counters, self._began = None, time.monotonic()
        self.lost = ""                         # the run's note: what stopped being read, and when

    def available(self) -> Tuple[bool, str]:
        from app.telemetry import gpu_memory as gm
        from app.telemetry.gpu_programs import ENGINE
        chip, board = self._names_of()
        self.zones = next((z for part, z in CHIP_ZONES.items() if part in chip.lower()), {})
        paths = {"clock": CLOCK, **ENGINE}
        if board in METERED_BOARDS:
            paths["meter"] = METER
        self.skip = set(getattr(self.lhm, "gives", ()))
        if "cpu_core_clock_avg" in self.skip:
            self.skip.add("cpu_clock_avg")
        try:
            cards = [a for a in (self._adapters_fn or gm.dxgi_adapters)() if a.vendor_id != gm.MICROSOFT_VENDOR]
            self.luid = max(cards, key=lambda a: a.dedicated_total).luid if cards else None
            open_counters = self._counters_fn or gm.PdhCounters
            self._counters = open_counters(paths)
            self._counters.read()              # the load is a rate: the first read only starts it
        except Exception as e:
            return False, f"Windows' counters could not be read: {e}"
        self._began, self.lost = time.monotonic(), ""
        if self.zones:
            self._zone_counters = lambda: open_counters({"zones": ZONES})
            self._read_zones()
        if self.lost:
            return True, f"CPU clock and GPU load; no temperature: {SILENT}"
        return True, "CPU clock and GPU load" + (", CPU and GPU temperature" if self.zones else
                                                 f"; no temperature: which sensor is the CPU's is not known for "
                                                 f"{chip or 'this processor'}")

    def _read_zones(self) -> Dict[str, float]:
        """{} when they cannot be read; the other readings go on."""
        def ask():
            if callable(self._zone_counters):
                self._zone_counters = self._zone_counters()     # opened in the thread too
            return self._zone_counters.read().get("zones") or {}
        if self.lost or not self.zones:
            return {}
        if not _silent.is_set():
            try:
                return within(ZONES_ANSWER_WITHIN, ask)
            except TimeoutError:
                _silent.set()
            except Exception:
                return {}
        after = time.monotonic() - self._began - ZONES_ANSWER_WITHIN
        self.lost = f"Temperature: not read{f' after the first {after:.0f} s' if after >= 1 else ''}, {SILENT}"
        return {}

    def read(self) -> Reading:
        values = self._counters.read()
        zones, clock = self._read_zones(), (values.get("clock") or {}).get("_Total")
        meter = (values.get("meter") or {}).get("SYSTEM_TOTAL")
        found = {"cpu_clock_avg": (clock or None, "MHz"),
                 "gpu0_load": (card_load(values.get("engine") or {}, self.luid), "%"),
                 "cpu_temperature_hottest": (hottest(zones, self.zones.get("cpu", ())), "C"),
                 "gpu0_temperature": (hottest(zones, self.zones.get("gpu", ())), "C"),
                 "board_power": (round(meter / 1000, 2) if meter else None, "W")}
        return {k: (float(v), unit) for k, (v, unit) in found.items() if v is not None and k not in self.skip}
