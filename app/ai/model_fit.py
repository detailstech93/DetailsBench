"""Will an AI model fit before it is downloaded? (owner, 2026-10-21: "if the tool thinks the model won't fit on any
system or architecture it should tell me when I try to download, and I decide").

The fixed tests load the model with every layer on the graphics card (`lms load ... --gpu max`, app/ai/model_set.py)
and a 4096-token context, so the model needs about its file size plus room for the context and LM Studio's runtime;
1.2 x the size is used here (an estimate, said so in the warning). Where it has to fit:

- a graphics card with its own memory (2 GB or more: Windows DXGI's dedicated memory, nvidia-smi's memory.total, or
  amdgpu's mem_info_vram_total on Linux): that memory;
- otherwise (integrated graphics, ARM boards such as the Radxa Dragon Q8B, unified memory): the computer's memory,
  shared with the system and the desktop, so about three quarters of it.

Only a warning: the owner decides whether to download anyway. Nothing is measured here, and an unknown size or
memory gives no warning.
"""

import re
import shutil
import subprocess
import sys
from typing import Callable, Mapping, Optional

NEEDS = 1.2                 # model file x this = memory it needs loaded with a 4096-token context (estimate)
SHARED_SHARE = 0.75         # of the computer's memory a model may use when the graphics share it
MIN_CARD_GB = 2.0           # less dedicated memory than this is an integrated GPU's carve-out, not a card
SIZE = re.compile(r"([0-9]+(?:\.[0-9]+)?)\s*(GB|GiB|MB|MiB)\b", re.I)


def size_gb(text: str) -> Optional[float]:
    """'17.7 GB' -> 17.7 (as LM Studio lists it); None when no size is given."""
    found = SIZE.search(text or "")
    if not found:
        return None
    value = float(found.group(1))
    return value / 1024 if found.group(2).upper().startswith("M") else value


def _windows_card_gb() -> Optional[float]:
    from app.telemetry.gpu_memory import dxgi_adapters
    sizes = [a.dedicated_total / 1024 ** 3 for a in dxgi_adapters()]
    return max(sizes) if sizes else None


def _linux_card_gb(which: Callable = shutil.which, run: Callable = subprocess.run) -> Optional[float]:
    if which("nvidia-smi"):
        try:
            done = run(["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                       capture_output=True, text=True, timeout=15)
            values = [float(v) for v in (done.stdout or "").split() if v.replace(".", "", 1).isdigit()]
            if values:
                return max(values) / 1024          # MiB
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    from app.telemetry.gpu_memory import linux_reading
    totals = [v[0] for k, v in linux_reading().items() if k.endswith("_dedicated_total")]
    return max(totals) if totals else None


def card_gb(platform: Optional[str] = None) -> Optional[float]:
    """The largest graphics card memory in GB, or None (no card with its own memory, or it cannot be read)."""
    platform = platform or sys.platform
    try:
        found = _windows_card_gb() if platform == "win32" else _linux_card_gb() if platform.startswith("linux") else None
    except Exception:
        return None
    return found if found is not None and found >= MIN_CARD_GB else None


def ram_gb() -> Optional[float]:
    from app.system_info import get_ram_size
    ram = get_ram_size()
    return float(ram[0]) if ram else None


def warning(size: str, ram: Optional[float] = None, card: Optional[float] = None) -> str:
    """'' when the model fits (or its size or the memory is unknown), else why it most likely does not."""
    model = size_gb(size)
    if model is None:
        return ""
    need = model * NEEDS
    if card is not None:
        if need <= card:
            return ""
        # owner 2026-12-14 (Qwen4 35B, 34 GiB on a 24 GB card): LM Studio does not refuse it, it splits it
        return (f"Warning: this model most likely does not fit on the graphics card, which has {card:.0f} GB; the "
                f"model is {model:g} GB and needs about {need:.0f} GB with its context (an estimate). LM Studio then "
                "keeps part of it in the PC's memory, where the processor does that part: it runs slower, its runs "
                "vary more, and it compares only with PCs where it was split too. Download it anyway?")
    if ram is None:
        return ""
    usable = ram * SHARED_SHARE
    if need <= usable:
        return ""
    return (f"Warning: this model most likely does not fit. This computer has {ram:.0f} GB of memory, shared by the "
            f"system and the graphics (about {usable:.0f} GB left for a model); the model is {model:g} GB and needs "
            f"about {need:.0f} GB with its context (an estimate). It would most likely fail to load or be very slow. "
            f"Download it anyway?")


def room_text() -> str:
    """What is free here for a model, and what happens to one that needs more; '' when it cannot be read."""
    card, ram = card_gb(), ram_gb()
    if card is not None:
        return (f"The graphics card has {card:.0f} GB. LM Studio keeps the rest of a bigger model in the PC's memory: "
                "slower, and its runs vary more.")
    return (f"About {ram * SHARED_SHARE:.1f} GB is free for a model here. A bigger one most likely fails to load or is "
            "very slow." if ram is not None else "")


def need_text(size: str) -> str:
    model = size_gb(size)
    return f"needs about {model * NEEDS:.1f} GB" if model is not None else ""


def warning_here(size: str) -> str:
    """warning() with this computer's memory."""
    if size_gb(size) is None:
        return ""
    return warning(size, ram_gb(), card_gb())


SPLIT_GIB = 2.0             # more of the model's own memory than this in the PC's memory: it did not fit on the card
# less than that is said only when the card was full too (owner 2026-12-30, Llama 3.1 8B on a 4 GB card: 1.35 GiB in the
# PC's memory, nothing said). Every result in the library then: models that fit keep up to 1.6 GiB there on a card with
# room, and 0.1 on a card nearly full. The two limits lie between, an estimate
SPILL_GIB, CARD_FULL = 0.5, 0.95
PARTLY = 0.7                # the graphics held less than this share of the model's file: the processor did the rest


def _reading(metrics: Mapping, name: str) -> Optional[float]:
    v = ((metrics or {}).get(name) or {}).get("mean")
    return v if isinstance(v, (int, float)) else None


def on_graphics(metrics: Mapping) -> Optional[tuple]:
    """(GiB the graphics held, GiB of the model's file), or None when not known. What the graphics held: the model's
    own program (Windows), else everything on the only card (Linux: a program's shared part is not read), which is
    never less than the model's."""
    size = _reading(metrics, "model_file")
    for name in ("tel_gpu_model", "tel_gpumem0"):
        parts = [_reading(metrics, f"{name}_{kind}_max") for kind in ("dedicated", "shared")]
        if None not in parts and not (name == "tel_gpumem0" and "tel_gpumem1_dedicated_max" in metrics):
            return (sum(parts), size) if size else None
    return None


def split(metrics: Mapping) -> Optional[bool]:
    """From a run's readings: True when the model did not fit on the graphics card (LM Studio kept part of it in the
    PC's memory) or LM Studio put only part of it on the graphics, False when it was all on the card, None when not
    known or there is no card of its own."""
    held = on_graphics(metrics)
    if held and held[0] < PARTLY * held[1]:
        return True
    dedicated, shared = (_reading(metrics, f"tel_gpu_model_{kind}_max") for kind in ("dedicated", "shared"))
    if dedicated is None or shared is None or dedicated < MIN_CARD_GB:
        return None
    used, total = _reading(metrics, "tel_gpumem0_dedicated_max"), _reading(metrics, "tel_gpumem0_dedicated_total_max")
    full = bool(used and total) and used >= CARD_FULL * total
    return shared >= (SPILL_GIB if full else SPLIT_GIB)


def split_text(metrics: Mapping) -> str:
    """The report's line for a split model, '' when it was not."""
    if not split(metrics):
        return ""
    held = on_graphics(metrics)
    if held and held[0] < PARTLY * held[1]:      # GEEKOM 2026-12-23: 4.7 tok/s so, 10.6 with every layer there
        return (f"No: the graphics held about {held[0]:.1f} of the model's {held[1]:.1f} GiB, as LM Studio chose; the "
                "processor did the rest. Slower; compare only with PCs where it was split too")
    shared = _reading(metrics, "tel_gpu_model_shared_max")
    return (f"No: it did not fit. {shared:.1f} GiB of it was in the PC's own memory (RAM): slower, the runs vary more; "
            "compare only with PCs where it was split too")
