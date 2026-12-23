"""Plan "GPU per program" step 4 (owner 2026-12-11, plan B9): per-program GPU use on Linux from DRM fdinfo."""
from app.telemetry import gpu_linux as g
from app.telemetry.gpu_programs import GpuProgramsSource, ModelMemorySource

CARD = "0000:03:00.0"
REAL_AVAILABLE = ModelMemorySource.available        # taken at import: conftest stubs it for every test


def fdinfo(client, gfx_ns, vram_kib=0, pdev=CARD):
    return "\n".join([f"pos:\t0", "drm-driver:\tamdgpu", f"drm-pdev:\t{pdev}", f"drm-client-id:\t{client}",
                      f"drm-engine-gfx:\t{gfx_ns} ns", "drm-engine-compute:\t0 ns",
                      f"drm-memory-vram:\t{vram_kib} KiB", f"drm-resident-vram:\t{vram_kib} KiB",
                      "drm-resident-gtt:\t999 KiB"])


def proc_tree(root, programs):
    """programs: {pid: [fdinfo text, ...]}; pid None in a list = an unreadable program."""
    for pid, files in programs.items():
        (root / str(pid) / "fd").mkdir(parents=True, exist_ok=True)
        (root / str(pid) / "fdinfo").mkdir(exist_ok=True)
        for n, text in enumerate(files):
            (root / str(pid) / "fd" / str(n)).write_text("")
            (root / str(pid) / "fdinfo" / str(n)).write_text(text)
    return root


def test_parse_amd_lines():
    c = g.parse_fdinfo(fdinfo(7, 5_000, vram_kib=1024))
    assert c["id"] == (CARD, "7") and c["engines"] == {"gfx": 5000, "compute": 0}
    assert c["memory"] == 1024 * 1024                       # resident vram only, not gtt, not twice
    assert g.parse_fdinfo("pos: 0\nflags: 02\n") is None    # not a graphics file


def test_two_programs_two_reads_and_one_client_once(tmp_path):
    first = g.read_clients(proc_tree(tmp_path / "a", {100: [fdinfo(1, 0), fdinfo(1, 0)], 200: [fdinfo(2, 0)]}),
                           is_gpu=lambda fd: True)
    second = g.read_clients(proc_tree(tmp_path / "b", {100: [fdinfo(1, 800_000_000), fdinfo(1, 800_000_000)],
                                                       200: [fdinfo(2, 100_000_000)]}), is_gpu=lambda fd: True)
    assert len(second) == 2                                  # client 1 through two files: once
    assert g.busy(first, second, 1.0) == {CARD: {100: 80.0, 200: 10.0}}


def test_intel_capacity_and_xe_cycles():
    a = g.parse_fdinfo("drm-client-id: 3\ndrm-pdev: x\ndrm-engine-render: 0 ns\ndrm-engine-capacity-render: 2\n"
                       "drm-cycles-ccs: 0\ndrm-total-cycles-ccs: 1000\n")
    b = g.parse_fdinfo("drm-client-id: 3\ndrm-pdev: x\ndrm-engine-render: 1000000000 ns\ndrm-engine-capacity-render: 2\n"
                       "drm-cycles-ccs: 300\ndrm-total-cycles-ccs: 2000\n")
    assert g.busy({b["id"]: (9, a)}, {b["id"]: (9, b)}, 1.0) == {"x": {9: 50.0}}      # render 50 %, ccs 30 %


def test_unreadable_program_is_skipped(tmp_path):
    root = proc_tree(tmp_path, {100: [fdinfo(1, 0)]})
    (root / "300").mkdir()                                   # no fd folder: another user's program
    (root / "self").mkdir()
    assert [pid for pid, _ in g.read_clients(root, is_gpu=lambda fd: True).values()] == [100]


class Other:
    _test = {100}

    def times(self):
        return {100: ("game", 0), 200: ("obs", 0), 300: ("kwin_wayland", 0)}


def test_the_source_gives_the_same_keys_as_windows():
    t = [0.0]
    reads = iter([{(CARD, "1"): (100, g.parse_fdinfo(fdinfo(1, 0))), (CARD, "2"): (200, g.parse_fdinfo(fdinfo(2, 0))),
                   (CARD, "3"): (300, g.parse_fdinfo(fdinfo(3, 0)))},
                  {(CARD, "1"): (100, g.parse_fdinfo(fdinfo(1, 900_000_000))),
                   (CARD, "2"): (200, g.parse_fdinfo(fdinfo(2, 60_000_000))),
                   (CARD, "3"): (300, g.parse_fdinfo(fdinfo(3, 10_000_000)))}])
    src = GpuProgramsSource(Other(), platform_name="linux", clients=lambda: next(reads), clock=lambda: t[0])
    assert src.available()[0]
    t[0] = 1.0
    assert src.read() == {"gpu_other": (6.0, "%"), "gpu_windows": (1.0, "%"), "gpu_other_obs": (6.0, "%")}


def test_the_pis_desktop_is_not_another_program():
    """Raspberry Pi OS draws its desktop with labwc: vkmark said "Run again" over it (owner's Pi 5, 2026-12-24)."""
    other = Other()
    other.times = lambda: {100: ("vkmark", 0), 200: ("labwc", 0)}
    t = [0.0]
    reads = iter([{(CARD, "2"): (200, g.parse_fdinfo(fdinfo(2, 0)))},
                  {(CARD, "2"): (200, g.parse_fdinfo(fdinfo(2, 110_000_000)))}])
    src = GpuProgramsSource(other, platform_name="linux", clients=lambda: next(reads), clock=lambda: t[0])
    assert src.available()[0]
    t[0] = 1.0
    assert src.read() == {"gpu_other": (0.0, "%"), "gpu_windows": (11.0, "%")}


def test_nvidia_driver_gives_none(monkeypatch):
    monkeypatch.setattr(ModelMemorySource, "available", REAL_AVAILABLE)
    nvidia = {}                                              # no drm-engine lines from NVIDIA's own driver
    ok, why = GpuProgramsSource(Other(), platform_name="linux", clients=lambda: nvidia).available()
    assert not ok and "NVIDIA" in why
    assert not ModelMemorySource(platform_name="linux", clients=lambda: nvidia).available()[0]


def test_model_memory_on_linux(monkeypatch):
    monkeypatch.setattr(ModelMemorySource, "available", REAL_AVAILABLE)
    clients = {(CARD, "1"): (100, g.parse_fdinfo(fdinfo(1, 0, vram_kib=4 * 2 ** 20))),
               (CARD, "2"): (200, g.parse_fdinfo(fdinfo(2, 0, vram_kib=2 ** 20)))}

    class Ps:
        class Process:
            def __init__(self, pid):
                self.pid = pid

            def children(self, recursive=True):
                return [Ps.Process(100)]

            def name(self):
                return "x"
    src = ModelMemorySource(platform_name="linux", clients=lambda: clients, psutil_module=Ps, own_pid=1)
    assert src.available()[0]
    assert src.read() == {"gpu_model_dedicated": (4.0, "GiB")}
