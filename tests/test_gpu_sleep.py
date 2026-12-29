"""A sleeping graphics card is left asleep (2026-12-29): reading it each second loaded the PC, and the app's own rest
check then failed because of the app. Made-up devices only."""
from types import SimpleNamespace

import pytest

from app.environment import conditions
from app.telemetry import gpu_sleep, sources
from app.telemetry.sampler import TelemetrySampler
from app.telemetry.sources import AmdGpuSource, IntelGpuSource, NvidiaSmiSource

LINE = "0, NVIDIA Test GPU, 43, 240, 405, 10.50, 0\n"


class Smi:
    def __init__(self):
        self.calls = 0

    def __call__(self, argv, **kw):
        self.calls += 1
        return SimpleNamespace(returncode=0, stdout=LINE, stderr="")


class Processor:
    """The processor's own graphics, read before the card under the same keys."""
    name = "own graphics"

    def available(self):
        return True, ""

    def read(self):
        return {"gpu0_load": (9.0, "%"), "gpu0_temperature": (51.0, "C"), "gpu0_power": (7.0, "W")}


def sampler_of(*found):
    s = TelemetrySampler(list(found))
    s._active = list(found)
    return s


def test_a_sleeping_nvidia_card_is_never_asked():
    smi, state = Smi(), [1]
    card = NvidiaSmiSource("nvidia-smi", smi, sleeping=lambda: state[0])
    assert card.available() == (True, "1 NVIDIA GPU(s)")
    s = sampler_of(Processor(), card)
    s.sample_once()
    assert smi.calls == 0
    assert s.result.samples[-1][1] == {"gpu0_load": (0.0, "%")}         # not the processor's graphics as the card's
    assert s.result.left_out["gpu0_power"] == gpu_sleep.NOTE
    state[0] = 0                                                         # a test starts to use it
    s.sample_once()
    assert smi.calls == 1 and s.result.samples[-1][1]["gpu0_power"] == (10.5, "W")
    assert "gpu0_power" not in s.result.left_out


def test_the_real_reader_asks_the_system_first(monkeypatch):
    monkeypatch.setattr(gpu_sleep, "sleeping", lambda *a: 1)
    monkeypatch.setattr(sources.subprocess, "run", lambda *a, **k: pytest.fail("the card was woken"))
    card = NvidiaSmiSource("nvidia-smi", sources.subprocess.run)
    assert card.available()[0] and card.read()["gpu0_load"] == (0.0, "%")


def test_power_at_rest_and_temperatures_do_without_the_sleeping_card(monkeypatch):
    smi = Smi()
    card = NvidiaSmiSource("nvidia-smi", smi, sleeping=lambda: 1)
    watch = conditions.PowerWatch([card], interval=0.01).start()
    import time
    time.sleep(0.1)
    assert watch.stop() == {} and smi.calls == 0
    monkeypatch.setattr(sources, "default_sources", lambda *a, **k: [Processor(), card])
    read = conditions._read_temperatures()
    assert read == {"gpu0_load": (0.0, "%")}
    assert conditions._hot_parts(read) == {} and conditions.temperature_item(lambda: read) is None


def pci(root, name, vendor, kind, status):
    d = root / name
    (d / "power").mkdir(parents=True)
    (d / "vendor").write_text(vendor + "\n")
    (d / "class").write_text(kind + "\n")
    if status:
        (d / "power" / "runtime_status").write_text(status + "\n")


def test_linux_says_which_cards_sleep(tmp_path):
    pci(tmp_path, "a", "0x10de", "0x030000", "suspended")
    pci(tmp_path, "b", "0x10de", "0x040300", "active")          # its sound part is no display
    pci(tmp_path, "c", "0x1002", "0x030000", "active")
    pci(tmp_path, "d", "0x8086", "0x030000", None)              # not said: not taken for asleep
    states = lambda vendor: gpu_sleep._linux_states(vendor, str(tmp_path))      # noqa: E731
    assert states(gpu_sleep.NVIDIA) == [True] and states(gpu_sleep.AMD) == [False] and states(0x8086) == [False]


def test_all_the_cards_must_sleep_and_a_failure_means_read_them(monkeypatch):
    monkeypatch.setattr(gpu_sleep.sys, "platform", "win32")
    for states, count in (([], 0), ([True], 1), ([True, False], 0), ([True, True], 2)):
        monkeypatch.setattr(gpu_sleep, "_windows_states", lambda vendor, states=states: states)
        assert gpu_sleep.sleeping() == count
    monkeypatch.setattr(gpu_sleep, "_windows_states", lambda vendor: 1 / 0)
    assert gpu_sleep.sleeping() == 0


def amd_laptop(asked):
    """card0: a sleeping AMD card, whose driver refuses readings; card1: the processor's own graphics."""
    files = {"/drm/card0/device/power/runtime_status": "suspended", "/drm/card0/device/vendor": "0x1002",
             "/drm/card1/device/power/runtime_status": "active", "/drm/card1/device/vendor": "0x1002",
             "/drm/card1/device/gpu_busy_percent": "9"}

    def read(path):
        if path.startswith("/drm/card0") and not path.endswith(("runtime_status", "vendor")):
            asked.append(path)
            raise PermissionError(1, "Operation not permitted")
        if path not in files:
            raise FileNotFoundError(path)
        return files[path]

    def listdir(path):
        if path == "/drm":
            return ["card0", "card1"]
        raise FileNotFoundError(path)

    def read_bytes(path):
        if path.startswith("/drm/card0"):
            asked.append(path)
        return bytes([0, 0, 2, 0])
    return dict(root="/drm", listdir=listdir, read_text=read, read_bytes=read_bytes)


def test_a_sleeping_amd_card_on_linux_is_found_and_left_asleep():
    asked = []
    card = AmdGpuSource(**amd_laptop(asked))
    assert card.available() == (True, "AMD graphics card: load, clock, temperature, power")
    assert card.read() == gpu_sleep.reading() and asked == []


def test_a_sleeping_intel_card_is_left_asleep_the_processors_own_graphics_are_read():
    def source(pdev):
        def read(path):
            if path.endswith("runtime_status"):
                return "suspended"
            if path.endswith("gt_act_freq_mhz"):
                return "300"
            raise FileNotFoundError(path)
        s = IntelGpuSource("/drm", "/rapl", listdir=lambda p: ["card0"] if p == "/drm" else [], read_text=read,
                           driver_of=lambda c: "i915", clients=lambda: {})
        s.pdev_of = lambda card: pdev
        s.available()
        return s.read()
    assert source("0000:03:00.0") == gpu_sleep.reading()
    assert source("0000:00:02.0") == {"gpu0_sm_clock": (300.0, "MHz")}


def test_this_pc_says_the_card_is_asleep():
    from app.ui.this_pc_page import live_texts, missing_notes
    s = sampler_of(Processor(), NvidiaSmiSource("nvidia-smi", Smi(), sleeping=lambda: 1))
    s.sample_once()
    reading = {**s.result.samples[-1][1], "gpumem0_dedicated": (0.4, "GiB")}        # the processor's own graphics'
    shown = {label: (value, note) for label, value, note in live_texts(reading, missing_notes(s.result))}
    assert shown["GPU load"][0].startswith("0")
    for label in ("GPU temperature", "GPU power", "VRAM in use"):
        assert shown[label] == ("—", gpu_sleep.NOTE)
