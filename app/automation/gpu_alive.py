"""Does the graphics card work again after a hang? (owner 2027-01-02, GEEKOM: one hung OpenCL test stopped 11 others.)

A driver often brings a hung card back by itself, and sometimes not until a restart (BC-250, 2026-12-15: both happened
on one day). So each graphics card draws a picture and computes numbers whose answer is known. This is done in a
program of its own: on a card that did not come back it never ends, and may not even be killed (Linux, state D), so
nobody waits for it past its time.
"""

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional, Tuple

SETTLE_SECONDS = 10         # the driver's own reset goes first
TRY_SECONDS = 60
TRIES = 2
ITEMS, LOOPS = 65536, 2000
COMPUTE = """
@group(0) @binding(0) var<storage, read_write> dst: array<u32>;
@compute @workgroup_size(256)
fn main(@builtin(global_invocation_id) id: vec3<u32>) {
    var v = id.x;
    for (var k = 0u; k < %du; k = k + 1u) { v = v * 1664525u + 1013904223u; }
    dst[id.x] = v;
}
""" % LOOPS
DRAW = """
@vertex fn vs(@builtin(vertex_index) i: u32) -> @builtin(position) vec4<f32> {
    return vec4<f32>(f32(i & 1u) * 4.0 - 1.0, f32(i >> 1u) * 4.0 - 1.0, 0.0, 1.0);
}
@fragment fn fs() -> @location(0) vec4<f32> { return vec4<f32>(0.2, 0.6, 1.0, 1.0); }
"""
PIXEL = bytes((51, 153, 255, 255))
SIDE = 256


def answer(i: int) -> int:
    for _ in range(LOOPS):
        i = (i * 1664525 + 1013904223) & 0xFFFFFFFF
    return i


def _computes(wgpu, device) -> bool:
    use = wgpu.BufferUsage
    dst = device.create_buffer(size=ITEMS * 4, usage=use.STORAGE | use.COPY_SRC)
    pipeline = device.create_compute_pipeline(layout="auto", compute={
        "module": device.create_shader_module(code=COMPUTE), "entry_point": "main"})
    group = device.create_bind_group(layout=pipeline.get_bind_group_layout(0),
                                     entries=[{"binding": 0, "resource": {"buffer": dst}}])
    encoder = device.create_command_encoder()
    work = encoder.begin_compute_pass()
    work.set_pipeline(pipeline)
    work.set_bind_group(0, group)
    work.dispatch_workgroups(ITEMS // 256)
    work.end()
    device.queue.submit([encoder.finish()])
    got = memoryview(bytes(device.queue.read_buffer(dst))).cast("I")
    return all(got[i] == answer(i) for i in range(0, ITEMS, 4099))


def _draws(wgpu, device) -> bool:
    use = wgpu.TextureUsage
    picture = device.create_texture(size=(SIDE, SIDE, 1), format="rgba8unorm",
                                    usage=use.RENDER_ATTACHMENT | use.COPY_SRC)
    module = device.create_shader_module(code=DRAW)
    pipeline = device.create_render_pipeline(
        layout="auto", vertex={"module": module, "entry_point": "vs"}, primitive={"topology": "triangle-list"},
        fragment={"module": module, "entry_point": "fs", "targets": [{"format": "rgba8unorm"}]})
    encoder = device.create_command_encoder()
    work = encoder.begin_render_pass(color_attachments=[{
        "view": picture.create_view(), "clear_value": (0, 0, 0, 1), "load_op": "clear", "store_op": "store"}])
    work.set_pipeline(pipeline)
    work.draw(3)
    work.end()
    device.queue.submit([encoder.finish()])
    got = device.queue.read_texture({"texture": picture}, {"bytes_per_row": SIDE * 4}, (SIDE, SIDE, 1))
    return bytes(got) == PIXEL * (SIDE * SIDE)


def real_cards(adapters) -> list:
    """Each graphics card once (a card is listed for Vulkan and for DirectX), none that is drawn by the processor."""
    cards = {}
    for backend in ("Vulkan", "D3D12"):
        for a in adapters:
            info = a.info
            if info.get("backend_type") == backend and info.get("adapter_type") != "CPU":
                cards.setdefault((info.get("vendor_id"), info.get("device_id")), a)
    return list(cards.values())


def check() -> dict:
    """{"ok": True, False or None (could not be checked), "text"}: in the program of its own."""
    try:
        import wgpu
        cards = real_cards(wgpu.gpu.enumerate_adapters_sync())
    except Exception as e:
        return {"ok": None, "text": f"{type(e).__name__}: {e}"}
    if not cards:
        return {"ok": None, "text": "no graphics card was found for the check"}
    for card in cards:
        name = card.info.get("device") or "the graphics card"
        try:
            device = card.request_device_sync()
            if not _computes(wgpu, device):
                return {"ok": False, "text": f"{name} computed wrong numbers"}
            if not _draws(wgpu, device):
                return {"ok": False, "text": f"{name} drew a wrong picture"}
        except Exception as e:
            return {"ok": False, "text": f"{name}: {type(e).__name__}: {e}"}
    return {"ok": True, "text": ", ".join(str(c.info.get("device")) for c in cards)}


def _once(seconds: float, stop: threading.Event, command=None) -> dict:
    try:
        child = subprocess.Popen(command or [sys.executable, "-m", "app.automation.gpu_alive"],
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                                 cwd=str(Path(__file__).resolve().parents[2]),
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError as e:
        return {"ok": None, "text": str(e)}
    end = time.monotonic() + seconds            # its one short line fits the pipe: reading after it ended is enough
    while child.poll() is None:
        if stop.wait(0.2) or time.monotonic() > end:
            child.kill()                        # never waited for: a program stuck in the driver does not end
            return {"ok": False, "text": f"no answer in {seconds:g} s"}
    with child.stdout as out:
        said = out.read().decode("utf-8", errors="replace").strip().splitlines()
    try:
        return json.loads(said[-1])
    except (IndexError, ValueError):            # the driver took the program down with it
        return {"ok": False, "text": f"the check ended with exit code {child.returncode}"}


def card_works(stop: Optional[threading.Event] = None, once: Callable = _once,
               settle: float = SETTLE_SECONDS) -> Tuple[Optional[bool], str]:
    """(True: the card works again, False: it does not, None: could not be checked; what was seen)."""
    stop = stop or threading.Event()
    said = {"ok": None, "text": "stopped before the check"}
    for _ in range(TRIES):
        if stop.wait(settle):
            break
        said = once(TRY_SECONDS, stop)
        if said.get("ok") is not False:
            break
    return said.get("ok"), str(said.get("text") or "")


if __name__ == "__main__":
    print(json.dumps(check()), flush=True)
