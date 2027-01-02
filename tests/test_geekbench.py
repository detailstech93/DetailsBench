"""Geekbench 7's free command line, automated (owner allowed its uploads, 2026-10-20). Fakes only: nothing runs."""

import subprocess
import threading
import sys
from types import SimpleNamespace

import pytest

from app.automation.process import ProcessOutcome
from app.automation.workload import RunContext
from app.pro import geekbench as gb

# trimmed from real runs on the owner's PC (2026-10-20)
CPU_OUT = """Geekbench 7.1.0 : https://www.geekbench.com/

Geekbench 7 requires an active internet connection and automatically uploads
benchmark results to the Geekbench Browser.

Single-Core
  Running File Compression

Uploading results to the Geekbench Browser. This could take a minute or two
depending on the speed of your internet connection.

Upload succeeded. Visit the following link and view your results online:

  https://browser.geekbench.com/v7/cpu/675555

Visit the following link and add this result to your profile:

  https://browser.geekbench.com/v7/cpu/675555/claim?key=000000

Benchmark Summary
  Single-Core Score             2545
  Multi-Core Score             22129
"""
GPU_OUT = """OpenCL Information
  Platform Vendor               NVIDIA Corporation
  Device Name                   NVIDIA GeForce RTX 5090 Laptop GPU

Upload succeeded. Visit the following link and view your results online:

  https://browser.geekbench.com/v7/gpu/307520

Visit the following link and add this result to your profile:

  https://browser.geekbench.com/v7/gpu/307520/claim?key=000000

Benchmark Summary
  GPU Score                   248425
"""
GPU_LIST = """CUDA
+-------------+-----------+------------------------------------+
| Platform ID | Device ID | Description                        |
+-------------+-----------+------------------------------------+
| 0           | 0         | NVIDIA GeForce RTX 5090 Laptop GPU |
+-------------+-----------+------------------------------------+

OpenCL
+-------------+-----------+------------------------------------+
| Platform ID | Device ID | Description                        |
+-------------+-----------+------------------------------------+
| 0           | 0         | Intel(R) Graphics                  |
+-------------+-----------+------------------------------------+
| 1           | 0         | NVIDIA GeForce RTX 5090 Laptop GPU |
+-------------+-----------+------------------------------------+

Vulkan
+-------------+-----------+------------------------------------+
| Platform ID | Device ID | Description                        |
+-------------+-----------+------------------------------------+
| 0           | 0         | NVIDIA GeForce RTX 5090 Laptop GPU |
+-------------+-----------+------------------------------------+
| 0           | 1         | Intel(R) Graphics                  |
+-------------+-----------+------------------------------------+
"""


def test_cpu_scores():
    score, metrics, why = gb.parse_scores(CPU_OUT, gpu=False)
    assert score == 22129 and why is None
    assert metrics == {"multi_core_score": (22129.0, "points"), "single_core_score": (2545.0, "points")}


def test_gpu_score():
    assert gb.parse_scores(GPU_OUT, gpu=True)[:2] == (248425.0, {"gpu_score": (248425.0, "points")})


def test_no_upload_is_no_score():
    text = "Uploading results to the Geekbench Browser.\nUpload failed: could not connect\n"
    score, _, why = gb.parse_scores(text, gpu=False)
    assert score is None and "internet" in why and "Upload failed" in why


def test_only_the_result_link_not_the_claim_key():
    assert gb.RESULT_URL.findall(CPU_OUT) == ["https://browser.geekbench.com/v7/cpu/675555"]


def test_gpu_list_and_the_biggest_gpu_is_picked():
    apis = gb.parse_gpu_list(GPU_LIST)
    assert apis["CUDA"] == [(0, 0, "NVIDIA GeForce RTX 5090 Laptop GPU")]
    assert gb.pick_device(apis["OpenCL"], "NVIDIA GeForce RTX 5090 Laptop GPU") == (1, 0, "NVIDIA GeForce RTX 5090 Laptop GPU")
    assert gb.pick_device(apis["Vulkan"], "Radeon RX 9070") == (0, 0, "NVIDIA GeForce RTX 5090 Laptop GPU")
    assert gb.pick_device([], "x") is None


def test_gpu_list_of_geekbench_6_4_without_a_table():
    # Geekbench 6.4.0's own output on the owner's Olares One, 2026-12-26
    apis = gb.parse_gpu_list("Geekbench 6.4.0 : https://www.geekbench.com/\n\nOpenCL\n"
                             "0 0 NVIDIA GeForce RTX 5090 Laptop GPU\n1 0 Intel(R) Graphics\n"
                             "Vulkan\n0 0 NVIDIA GeForce RTX 5090 Laptop GPU\n0 1 Intel(R) Graphics\n")
    nvidia = "NVIDIA GeForce RTX 5090 Laptop GPU"
    assert apis == {"OpenCL": [(0, 0, nvidia), (1, 0, "Intel(R) Graphics")],
                    "Vulkan": [(0, 0, nvidia), (0, 1, "Intel(R) Graphics")]}


def test_program_found_per_system(tmp_path):
    exe = r"C:\PF\Geekbench 7\geekbench7.exe"
    assert gb.program_path("win32", {"ProgramFiles": r"C:\PF"}, isfile=lambda p: p == exe) == exe
    assert gb.program_path("win32", {}, isfile=lambda p: True) is None
    (tmp_path / "Geekbench-7.1.0-Linux").mkdir()
    (tmp_path / "Geekbench-7.1.0-Linux" / "geekbench7").write_text("")
    found = gb.program_path("linux", which=lambda n: None, home=str(tmp_path))
    assert found.endswith("geekbench7")


def _workload(test_id, out_text, monkeypatch, listed=GPU_LIST, exit_code=0):
    seen = {}

    def fake_run_process(command, out, err, timeout, stop, cwd=None, env=None, give_up=None):
        seen["command"], seen["env"] = command, env
        out.write_text(out_text, encoding="utf-8")
        err.write_text("", encoding="utf-8")
        return ProcessOutcome(exit_code, False, False, 360.0)
    monkeypatch.setattr(gb, "run_process", fake_run_process)

    def runner(command, **kw):
        assert command[1:] == ["--gpu-list"]
        return subprocess.CompletedProcess(command, 0, stdout=listed, stderr="")
    wl = gb.GeekbenchWorkload(test_id, exe=r"C:\GB\geekbench7.exe",
                              gpu_name=lambda: "NVIDIA GeForce RTX 5090 Laptop GPU", runner=runner)
    wl._opencl_present = lambda: True       # never the host's own OpenCL drivers (GitHub's Linux has none)
    wl._opencl_plan = lambda: gb.opencl.Plan("system", "")       # nor the host's own graphics card
    return wl, seen


def test_cpu_run(tmp_path, monkeypatch):
    wl, seen = _workload("geekbench7_cpu", CPU_OUT, monkeypatch)
    r = wl.run(RunContext(output_dir=tmp_path, timeout_seconds=1800, stop_event=threading.Event()))
    assert seen["command"] == [r"C:\GB\geekbench7.exe", "--cpu"]
    assert r.status == "completed" and r.score == 22129 and r.unit == "points"
    assert "Single-Core Score: 2545" in r.note and "Result online: https://browser.geekbench.com/v7/cpu/675555" in r.note
    assert "claim" not in r.note and "uploaded" in r.note
    assert wl.verified and wl.benchmark_type == "cpu" and wl.no_warmup and not hasattr(wl, "fixed_counts")


def test_gpu_run_uses_the_biggest_gpu(tmp_path, monkeypatch):
    wl, seen = _workload("geekbench7_gpu_opencl", GPU_OUT, monkeypatch)
    r = wl.run(RunContext(output_dir=tmp_path, timeout_seconds=1200, stop_event=threading.Event()))
    assert seen["command"][1:] == ["--gpu", "OpenCL", "--gpu-platform-id", "1", "--gpu-device-id", "0"]
    assert r.status == "completed" and r.score == 248425
    assert "Device: NVIDIA GeForce RTX 5090 Laptop GPU" in r.note and wl.benchmark_type == "gpu"


TWO_CARDS = "Vulkan\n| 0 | 0 | NVIDIA GeForce RTX 5090 Laptop GPU |\n| 0 | 1 | AMD Radeon(TM) Graphics |\n"


def _cards_run(tmp_path, monkeypatch, opens):
    """opens: the card each device number really starts. Returns the result and the numbers tried."""
    wl, _ = _workload("geekbench7_gpu_vulkan", "", monkeypatch, listed=TWO_CARDS)
    tried = []

    def fake(command, out, err, timeout, stop, cwd=None, env=None, give_up=None):
        tried.append(command[-1])
        name = opens[command[-1]]
        out.write_text(f"Vulkan Information\n  Device Name                   {name}\n", encoding="utf-8")
        err.write_text("", encoding="utf-8")
        if give_up():
            return ProcessOutcome(1, False, False, 5.0, gave_up=True)
        out.write_text(GPU_OUT.replace("NVIDIA GeForce RTX 5090 Laptop GPU", name), encoding="utf-8")
        return ProcessOutcome(0, False, False, 360.0)
    monkeypatch.setattr(gb, "run_process", fake)
    return wl.run(RunContext(output_dir=tmp_path, stop_event=threading.Event())), tried


def test_the_card_the_run_opened_is_checked_not_only_the_list(tmp_path, monkeypatch):
    """ASUS TUF A15, 2026-12-30: Geekbench 7's Vulkan list says 0 is the RTX and 1 the AMD graphics; the run has them
    the other way round."""
    rtx, amd = "NVIDIA GeForce RTX 5090 Laptop GPU", "AMD Radeon(TM) Graphics"
    r, tried = _cards_run(tmp_path, monkeypatch, {"0": amd, "1": rtx})
    assert tried == ["0", "1"] and r.status == "completed" and f"Device: {rtx}" in r.note
    r, tried = _cards_run(tmp_path, monkeypatch, {"0": rtx, "1": amd})
    assert tried == ["0"] and r.status == "completed"
    r, tried = _cards_run(tmp_path, monkeypatch, {"0": amd, "1": amd})
    assert tried == ["0", "1"] and r.status == "invalid" and r.score is None
    assert r.error == f"Geekbench opened {amd}, not {rtx}: not run on another card"
    r, tried = _cards_run(tmp_path, monkeypatch, {"0": "another name", "1": amd})     # a name the list does not have
    assert tried == ["0"] and r.status == "completed"


def test_an_api_with_no_device_is_skipped(tmp_path, monkeypatch):
    wl, _ = _workload("geekbench7_gpu_cuda", GPU_OUT, monkeypatch, listed="OpenCL\n| 0 | 0 | Intel(R) Graphics |\n")
    monkeypatch.setattr(wl, "system_blocks", lambda: None)  # a driver is there; not this computer's (Windows ARM failed)
    r = wl.run(RunContext(output_dir=tmp_path, stop_event=threading.Event()))
    assert r.status == "skipped" and "no CUDA device" in r.error


def test_a_failed_upload_is_invalid_not_a_score(tmp_path, monkeypatch):
    wl, _ = _workload("geekbench7_cpu", "Upload failed.\n", monkeypatch, exit_code=1)
    r = wl.run(RunContext(output_dir=tmp_path, stop_event=threading.Event()))
    assert r.status == "invalid" and r.score is None and "exit code 1" in r.error


def test_a_build_without_vulkan_is_named_and_the_test_stays_offered(tmp_path, monkeypatch):
    """Owner's Raspberry Pi 5, 2026-12-23: 7.1.0 for Linux ARM has no Vulkan, 6.7.1 has; never one rule for all."""
    monkeypatch.setattr(gb, "windows_arm", lambda: False)      # also when the tests run on a Windows ARM PC
    def listed(content):
        (tmp_path / "geekbench_aarch64").write_bytes(content)
        wl = gb.GeekbenchWorkload("geekbench7_gpu_vulkan", exe=str(tmp_path / "geekbench7"), gpu_name=lambda: None,
                                  runner=lambda *a, **k: SimpleNamespace(stdout="", stderr="", returncode=0))
        assert wl.system_blocks() is None
        return wl._device()[1]
    assert "no Vulkan test in it" in listed(b"..libOpenCL.so..libcuda.so..")
    assert listed(b"..libOpenCL.so..libvulkan.so.1..") == "Geekbench lists no Vulkan device on this PC"
    assert listed(b"nothing to read") == "Geekbench lists no Vulkan device on this PC"


def test_linux_opencl_without_a_driver_shows_missing_and_turns_rusticl_on(tmp_path, monkeypatch):
    # Fedora 45 on the GEEKOM, 2026-11-19: only the ICD loader was there; Geekbench listed no OpenCL device
    monkeypatch.setattr(gb.sys, "platform", "linux")
    monkeypatch.setattr(gb, "_family", lambda: "fedora")
    wl, seen = _workload("geekbench7_gpu_opencl", GPU_OUT, monkeypatch)
    monkeypatch.setattr(gb.opencl, "card_maker", lambda: "amd")
    wl._opencl_present = lambda: False
    ok, why = wl.availability()
    assert not ok and "not installed" in why and "mesa-libOpenCL" in why      # MISSING: the Install button
    wl._opencl_present = lambda: True
    assert wl.run(RunContext(output_dir=tmp_path, stop_event=threading.Event())).status == "completed"
    assert seen["env"]["RUSTICL_ENABLE"].startswith("radeonsi")
    assert "v3d" in seen["env"]["RUSTICL_ENABLE"].split(",")            # Raspberry Pi 5, 2026-12-23
    assert gb.GeekbenchWorkload("geekbench7_gpu_vulkan", exe="/gb/geekbench7")._env is None     # only OpenCL
    assert gb.opencl_env({"RUSTICL_ENABLE": "iris"})["RUSTICL_ENABLE"] == "iris"           # the owner's own wins
    (tmp_path / "v").mkdir()
    assert not gb.opencl_driver_present([str(tmp_path / "v")])
    (tmp_path / "v" / "rusticl.icd").write_text("libRusticlOpenCL.so.1")
    assert gb.opencl_driver_present([str(tmp_path / "v")])


def test_a_run_says_its_opencl_driver_and_never_passes_mesas_as_the_cards_own(tmp_path, monkeypatch):
    from app.pro import opencl
    ctx = RunContext(output_dir=tmp_path, stop_event=threading.Event())
    out = GPU_OUT.replace("  Device Name", "  Platform Name                 {}\n  Device Driver Version         26.05\n"
                          "  Device Name")
    for platform, status in (("Intel(R) OpenCL Graphics", "completed"), ("rusticl", "invalid")):
        wl, _ = _workload("geekbench7_gpu_opencl", out.format(platform), monkeypatch)
        wl._opencl_linux = True
        wl._opencl_present = lambda: True
        wl._opencl_plan = lambda **kw: opencl.Plan("intel", "the card's own driver")
        result = wl.run(ctx)
        assert result.status == status
    assert "ran on Mesa's OpenCL, not on Intel's own driver" in result.error
    wl, _ = _workload("geekbench7_gpu_opencl", out.format("Intel(R) OpenCL Graphics"), monkeypatch)
    wl._opencl_linux = False                                                                    # Windows: said too
    assert "OpenCL driver: Intel(R) OpenCL Graphics 26.05;" in wl.run(ctx).note


def test_a_card_intels_driver_no_longer_lists_falls_back_to_mesas(monkeypatch):
    from app.pro import opencl
    wl, _ = _workload("geekbench7_gpu_opencl", GPU_OUT, monkeypatch)
    wl._plan = opencl.Plan("intel", "")
    wl._opencl_plan = lambda unseen=False: opencl.Plan("rusticl", "Intel's own driver does not list this card")
    wl._listed = lambda: [(0, 0, "Mesa Intel(R) HD Graphics 630")] if wl._plan.driver == "rusticl" else []
    assert wl._device()[0][2] == "Mesa Intel(R) HD Graphics 630" and wl.version().endswith("(Rusticl)")


def test_opencl_install_after_the_zip_and_in_the_one_password_call(monkeypatch):
    monkeypatch.setattr(gb.opencl, "card_maker", lambda: "amd")
    from app.catalog import MISSING, TestEntry
    from app.install.plans import Host, plan_for
    from app.ui import run_all
    plan = plan_for("geekbench7_gpu_opencl", host=Host("linux", "x64", "fedora"))
    six = [plan_for("geekbench6_gpu_opencl", host=Host("linux", a, "fedora")) for a in ("x64", "arm64")]    # 2026-12-27
    assert all(p["then"] == "opencl" and p["version"].startswith("6.") for p in six)
    assert plan_for("geekbench6_gpu_vulkan", host=Host("linux", "x64", "fedora")).get("then") is None
    assert plan["then"] == "opencl" and plan_for("geekbench7_cpu", host=Host("linux", "x64", "fedora")).get("then") is None
    ran = []
    out = gb.install_opencl(present=lambda: False, family=lambda: "fedora",
                            commands=lambda fam, names: ([["pkexec", "dnf", "install", "-y", *names]], None),
                            run=lambda argv: ran.append(argv) or "done")
    assert out.ok and ran == [[["pkexec", "dnf", "install", "-y", "mesa-libOpenCL"]]]
    assert gb.install_opencl(present=lambda: True).ok and "already" in gb.opencl_install_text(present=lambda: True)
    item = run_all.Item(TestEntry(id="geekbench7_gpu_opencl", name="GB", group="x", mode="automatic", state=MISSING,
                                  state_reason="", compatible=True, compatibility_reason="", verified=False), plan)
    assert run_all.root_packages([item], "fedora", opencl_present=lambda: False) == [(item, "mesa-libOpenCL")]
    assert run_all.root_packages([item], "fedora", opencl_present=lambda: True) == []


def test_not_installed_is_skipped(tmp_path):
    wl = gb.GeekbenchWorkload("geekbench7_cpu", finder=lambda: None)
    assert not wl.availability()[0] and wl.run(RunContext(output_dir=tmp_path)).status == "skipped"


def test_the_warning_says_it_uploads():
    assert "uploads every result" in gb.WARNING


def test_the_report_has_its_own_sections():
    from app import report
    assert [t[0] for t in report.GEEKBENCH_TESTS + report.GEEKBENCH6_TESTS] == list(gb.MODES)
    assert [t[0] for t in report.WEB_TESTS] == ["speedometer", "jetstream"]


def test_the_chosen_runs_and_no_warm_up():
    """Owner, 2026-10-20: one run is not enough (22129 then 19963 on the same PC the same day); no warm-up."""
    from types import SimpleNamespace as NS
    from app.ui.automation_panel import AutomationPanel
    wl = gb.GeekbenchWorkload("geekbench7_cpu", exe=r"C:\GB\geekbench7.exe")
    other = NS(id="sevenzip_benchmark", timeout_seconds=600)
    plan = AutomationPanel.build_plan(None, [wl, other], NS(warmup_runs=1, repetitions=3), extra_runs=2)
    assert [(p.warmup_runs, p.repetitions, p.max_extra_runs) for p in plan] == [(0, 3, 2), (1, 3, 2)]


def test_the_report_shows_single_core_next_to_multi_core(tmp_path):
    """Owner, 2026-10-20: the report showed only the Multi-Core tile."""
    from app.database import Database
    from app.export import build_session_export
    from app.report import render_session_report
    db = Database(str(tmp_path / "r.db"))
    sid = db.create_session("Automated")
    for i, (multi, single) in enumerate(((19963.0, 2033.0), (20500.0, 2051.0)), 1):
        rid = db.create_result(sid, "geekbench7_cpu", "cpu", multi, unit="points", run_index=i)
        db.save_result_metrics(rid, {"multi_core_score": (multi, "points"), "single_core_score": (single, "points")})
    html = render_session_report(build_session_export(db, sid))
    assert "CPU, Multi-Core</div><div class=\"value\">20,232 <span>points" in html
    assert "CPU, Single-Core</div><div class=\"value\">2,042 <span>points" in html
    assert html.index("CPU, Single-Core</div>") < html.index("CPU, Multi-Core</div>")     # as on Geekbench's page


@pytest.mark.parametrize("version", ["6", "7"])
def test_the_report_shows_every_score_and_every_run_of_it(tmp_path, version):
    """Owner, 2026-12-25: one number at the top "though the test gives two", and three runs for the first only."""
    from app.database import Database
    from app.export import build_session_export
    from app.report_set import one_test
    from app.test_report import _before, _header, _Test, run_tiles
    name = f"geekbench{version}_cpu"
    db = Database(str(tmp_path / "r.db"))
    for off in (50.0, 0.0):
        sid = db.create_session("Automated")
        for i, (multi, single) in enumerate(((2665.0, 1100.0), (2704.0, 1150.0), (2730.0, 1200.0)), 1):
            rid = db.create_result(sid, name, "cpu", multi - off, unit="points", run_index=i)
            db.save_result_metrics(rid, {"single_core_score": (single - off, "points")})   # a typed one has no other
            db.create_result(sid, "sevenzip_benchmark", "cpu", multi, unit="MIPS", run_index=i)
    export = build_session_export(db, sid)
    export["earlier"] = [{"benchmark": name, "compare": {"status": "ok"}, "left_out": [], "earlier": [
        {"mean": 2649.7, "created_at": "2026-12-01T10:00:00", "scores": {"Multi-Core": [2649.7], "Single-Core": [1100.0]}}]}]
    t = _Test(one_test(export, name))
    top = _header(t)
    single, multi = top.split('<div class="lab">')[1:]        # as on Geekbench's page (owner 2026-12-28)
    assert multi.startswith("Multi-Core<") and "2,700<small> points" in multi and "Last session 2,650, 1.9% slower" in multi
    assert single.startswith("Single-Core<") and "1,150<small> points" in single and "Last session 1,100, 4.3% slower" in single
    assert "Runs differ <b>1.2%" in multi and "Runs differ <b class=warn>4.3%" in single
    assert t.verdict["reasons"] == ["Single-Core: runs differ 4.3%"] and "Use with care" in top
    before = _before(t)
    assert 'Single-Core<br>points</th><th class="n">Multi-Core<br>points</th>' in before
    assert '1,150</td><td class="n">2,700</td>' in before and '1,100</td><td class="n">2,650</td>' in before
    single, multi = run_tiles(t).split("Multi-Core, average ")
    assert single.startswith('<p class="line">Single-Core, average <b class="mono">1,150 points</b>')
    assert multi.startswith('<b class="mono">2,700 points</b>')
    for part, values in ((multi, ("2,665", "2,704", "2,730")), (single, ("1,100", "1,150", "1,200"))):
        assert [f">{v}<" in part for v in values] == [True] * 3
        assert [part.count(f"Run {i}<") for i in (1, 2, 3)] == [1, 1, 1] and part.count("Runs differ") == 1
    assert "over 3%" in single and "OK up to 3%" in multi              # each score's own spread
    export["earlier"][0]["compare"]["status"] = "not_comparable"
    assert "Last session" not in _header(_Test(one_test(export, name)))
    alone = _Test(one_test(export, "sevenzip_benchmark"))              # one result: as before
    assert '<p class="line">Average <b' in run_tiles(alone) and '<div class="score">2,700' in _header(alone)
    assert 'class="lab"' not in _header(alone) and alone.verdict["level"] == "trusted"


def test_an_earlier_session_keeps_every_score(tmp_path):
    from app.database import Database
    from app.history import _score_values
    db = Database(str(tmp_path / "r.db"))
    sid = db.create_session("Automated")
    for i in (1, 2):
        rid = db.create_result(sid, "mlperf_client", "ai", 200.0 + i, unit="tok/s", run_index=i)
        db.save_result_metrics(rid, {"ttft_s": (0.06 + i / 100, "s")})
    runs = db.get_runs(sid, include_test=True)
    assert _score_values(db, "mlperf_client", runs) == {"Token generation": [201.0, 202.0],
                                                        "Time to first token": pytest.approx([70.0, 80.0])}
    assert _score_values(db, "sevenzip_benchmark", runs) == {}


def test_geekbench_6_runs_the_same_way(tmp_path, monkeypatch):
    """Owner, 2026-10-20: "yes, I allow it" (Geekbench 6 automated, its uploads too)."""
    exe = r"C:\PF\Geekbench 6\geekbench6.exe"
    assert gb.program_path("win32", {"ProgramFiles": r"C:\PF"}, isfile=lambda p: p == exe, major=6) == exe
    assert gb.program_path("linux", which=lambda n: n == "geekbench6" and "/usr/bin/geekbench6" or None,
                           major=6) == "/usr/bin/geekbench6"
    wl, seen = _workload("geekbench6_cpu", CPU_OUT.replace("7.1.0", "6.4.0"), monkeypatch)
    r = wl.run(RunContext(output_dir=tmp_path, timeout_seconds=1800, stop_event=threading.Event()))
    assert seen["command"][1:] == ["--cpu"] and r.status == "completed" and r.score == 22129
    assert r.note.startswith("Geekbench 6; test: CPU") and "single_core_score" in r.metrics
    assert wl.display_name == "Geekbench 6 (CPU)" and wl.verified and "Geekbench 6's free version" in wl.warning
    assert gb.GeekbenchWorkload("geekbench6_cpu", finder=lambda: None).availability()[1].startswith("Geekbench 6 is")
    assert "geekbench6_gpu_cuda" not in gb.MODES      # Geekbench 6 has no CUDA test
    from data.installers import INSTALLERS
    assert INSTALLERS["geekbench6_cpu"] is INSTALLERS["geekbench_6"]


def test_linux_install_is_the_pinned_tar_gz_and_the_program_is_found_there(tmp_path):
    """Owner, 2026-10-20: Geekbench 6 and 7 had no Install on Linux."""
    from app.install import direct
    from app.install.plans import Host, plan_for
    linux = Host("linux", "x64", "debian")
    for test_id, major, version in (("geekbench7_cpu", 7, "7.1.0"), ("geekbench7_gpu_cuda", 7, "7.1.0"),
                                    ("geekbench6_cpu", 6, "6.7.1"), ("geekbench_6", 6, "6.7.1")):
        plan = plan_for(test_id, host=linux)
        assert plan["kind"] == "zip" and plan["version"] == version and len(plan["sha256"]) == 64
        assert plan["hosts"] == ["geekbench-cdn.b-cdn.net"] and plan["url"].endswith("-Linux.tar.gz")
        assert direct.problem(plan) is None
        assert plan["exe"] == f"Geekbench-{version}-Linux/geekbench{major}"
    arm = Host("linux", "arm64", "debian")
    for test_id, major, version in (("geekbench7_cpu", 7, "7.1.0"), ("geekbench6_cpu", 6, "6.7.1")):
        plan = plan_for(test_id, host=arm)              # Primate Labs' ARM preview build (Radxa board, 2026-10-21)
        assert plan["kind"] == "zip" and plan["version"] == version and direct.problem(plan) is None
        assert plan["url"] == f"https://cdn.geekbench.com/Geekbench-{version}-LinuxARMPreview.tar.gz"
        assert plan["exe"] == f"Geekbench-{version}-LinuxARMPreview/geekbench{major}"
    assert plan_for("geekbench7_cpu", host=Host("linux", "x86", "debian")) is None
    assert plan_for("geekbench6_cpu", host=Host("windows", "x64"))["kind"] == "winget"         # Windows unchanged
    exe = tmp_path / "tools" / "geekbench-7.1.0-linux" / "Geekbench-7.1.0-Linux" / "geekbench7"
    assert gb.installed_path(7, data_dir=tmp_path, arch="x64") is None
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    assert gb.installed_path(7, data_dir=tmp_path, arch="x64") == str(exe)
    assert gb.installed_path(7, data_dir=tmp_path, arch="arm64") is None     # an x86-64 build is not run on ARM
    arm = tmp_path / "tools" / "geekbench-7.1.0-linux-arm" / "Geekbench-7.1.0-LinuxARMPreview" / "geekbench7"
    arm.parent.mkdir(parents=True)
    arm.write_text("")
    assert gb.installed_path(7, data_dir=tmp_path, arch="arm64") == str(arm)


def test_the_linux_archives_may_unpack_to_their_real_size():
    from data.installers import INSTALLERS
    # their tar listings: Geekbench 7.1.0 unpacks 1,009,518,416 bytes (owner hit the 500 MB limit), 6.7.1 500,109,413
    assert INSTALLERS["geekbench7_cpu"]["linux"]["zip_by_arch"]["x64"]["max_unpacked"] > 1_009_518_416
    assert INSTALLERS["geekbench_6"]["linux"]["zip_by_arch"]["x64"]["max_unpacked"] > 500_109_413
    assert INSTALLERS["geekbench7_cpu"]["linux"]["zip_by_arch"]["arm64"]["max_unpacked"] > 826_968_228
    assert INSTALLERS["geekbench_6"]["linux"]["zip_by_arch"]["arm64"]["max_unpacked"] > 396_014_581


GB6_LINUX_OUT = ("Single-Core\n  Running Clang\n\nMulti-Core\n  Running Clang\n\n"
                 "Upload succeeded. Visit the following link and view your results online:\n\n"
                 "  https://browser.geekbench.com/v6/cpu/19370277\n\n"
                 "Visit the following link and add this result to your profile:\n\n"
                 "  https://browser.geekbench.com/v6/cpu/19370277/claim?key=000000\n")


def test_geekbench6_on_linux_prints_no_score_and_the_claim_key_is_not_kept(tmp_path, monkeypatch):
    # Geekbench 6.7.1, full run on Linux (WSL) 2026-10-21: only the result links, no score lines
    wl, _ = _workload("geekbench6_cpu", GB6_LINUX_OUT, monkeypatch)
    r = wl.run(RunContext(output_dir=tmp_path, stop_event=threading.Event()))
    assert r.status == "invalid" and r.score is None
    assert "https://browser.geekbench.com/v6/cpu/19370277" in r.error and "claim" not in r.error
    assert gb.RESULT_URL.findall("https://browser.geekbench.com/v6/compute/6945159\n") == [
        "https://browser.geekbench.com/v6/compute/6945159"]


def test_a_software_renderer_is_never_a_gpu_score(tmp_path, monkeypatch):
    # WSL, 2026-10-21: Vulkan listed only Mesa's llvmpipe, and its "GPU Score" was the CPU's
    listed = "Vulkan\n| Platform ID | Device ID | Description |\n| 0 | 0 | llvmpipe (LLVM 20.1.2, 256 bits) |\n"
    wl, seen = _workload("geekbench7_gpu_vulkan", GPU_OUT, monkeypatch, listed=listed)
    r = wl.run(RunContext(output_dir=tmp_path, stop_event=threading.Event()))
    assert r.status == "skipped" and "llvmpipe" in r.error and "software renderer" in r.error and not seen
    out = GPU_OUT + "  Device Name                   llvmpipe (LLVM 20.1.2, 256 bits)\n"
    wl, _ = _workload("geekbench7_gpu_opencl", out, monkeypatch)
    r = wl.run(RunContext(output_dir=tmp_path, stop_event=threading.Event()))
    assert r.status == "invalid" and r.score is None and "llvmpipe" in r.error


def test_geekbench_6_on_linux_waits_for_a_typed_score_and_runs_alone(monkeypatch):
    """Owner, 2026-10-21: Geekbench 6 on Linux prints no score, even in a terminal; its page sits behind a browser
    check. It joins the tests whose score is typed (each runs alone)."""
    from app.catalog import TestEntry
    from app.ui.run_tests import leave_out_typed
    monkeypatch.setattr(gb, "windows_arm", lambda: False)      # also when the tests run on a Windows ARM PC
    monkeypatch.setattr(sys, "platform", "linux")
    gb6, gb7 = gb.GeekbenchWorkload("geekbench6_cpu", exe="gb6"), gb.GeekbenchWorkload("geekbench7_cpu", exe="gb7")
    assert gb6.typed_score and not gb7.typed_score
    assert gb6.typed_metric == ("single_core_score", "Single-Core")     # its page shows Single- and Multi-Core
    assert gb.GeekbenchWorkload("geekbench6_gpu_vulkan", exe="gb6").typed_metric is None
    # Windows too: 6.4.0 on the Windows ARM board printed only the result link (owner, 2026-10-22)
    monkeypatch.setattr(sys, "platform", "win32")
    assert gb.GeekbenchWorkload("geekbench6_cpu", exe="gb6").typed_score
    assert not gb.GeekbenchWorkload("geekbench7_cpu", exe="gb7").typed_score

    def entry(w):
        return TestEntry(id=w.id, name=w.display_name, group="cpu", mode="automatic", state="installed",
                         state_reason="", compatible=True, compatibility_reason="", verified=False, source="workload",
                         ref=w)
    assert entry(gb6).waits_for_typed_score() and not entry(gb7).waits_for_typed_score()
    assert leave_out_typed([entry(gb6), entry(gb7)]) == ([entry(gb7)], [entry(gb6)])


def test_after_the_runs_their_pages_open_and_one_typed_score_per_run_is_stored(tmp_path, monkeypatch):
    """Owner, 2026-10-21: runs chosen first; one field per run; the report averages them."""
    from app.catalog import TestEntry
    from app.ui import reports_folder, run_tests
    urls = ["https://browser.geekbench.com/v6/cpu/19371314", "https://browser.geekbench.com/v6/cpu/19371320"]
    stored, opened, offered, reports, asked = [], [], [], [], []

    class Db:
        def get_runs(self, sid, name=None, include_test=False):
            return [{"id": n, "benchmark_name": name, "status": "invalid", "is_warmup": 0,
                     "note": f"Geekbench finished and uploaded, but printed no 'Multi-Core Score' line: {u}"}
                    for n, u in enumerate(urls)]

        def create_result(self, *a, **k):
            stored.append((a, k))
            return 41

        def save_result_metrics(self, result_id, metrics):
            stored.append((result_id, metrics))
    label = SimpleNamespace(value="", text=lambda: label.value)
    label.setText = lambda t: setattr(label, "value", t)
    page = SimpleNamespace(open_url=opened.append, offer_record=lambda text, fn, *after: offered.append((text, fn)),
                           offer_report=lambda fn: None)
    window = SimpleNamespace(db=Db(), status_label=label, tests_page=page)
    monkeypatch.setattr(sys, "platform", "linux")
    w = gb.GeekbenchWorkload("geekbench6_cpu", exe="gb6")
    monkeypatch.undo()
    e = TestEntry(id=w.id, name=w.display_name, group="cpu", mode="automatic", state="installed", state_reason="",
                  compatible=True, compatibility_reason="", verified=False, source="workload", ref=w)
    monkeypatch.setattr(reports_folder, "folder", lambda win: tmp_path)
    monkeypatch.setattr(run_tests, "write_report", lambda db, sid, folder, only=None, at=None, again=False:
                        reports.append((only, again)) or tmp_path / "r.html")

    def ask(window, name, label, count, links, metric=None):
        asked.append((count, list(links), metric))
        return {"scores": [21500.0], "runs": [(1, 21500.0)], "unit": "points", "note": None,
                "metrics": {1: {"single_core_score": 2900.0}}}
    assert run_tests.typed_followup(window, e, 7, opener=lambda p: None, ask=ask) == urls
    assert opened == urls and "2 page(s)" in offered[0][0]
    offered[0][1]()                                     # "Enter the scores..."
    assert asked == [(2, urls, ("single_core_score", "Single-Core"))]   # Multi-Core and Single-Core per run
    (args, kw), single = stored                         # the first run's fields were left empty
    assert single == (41, {"single_core_score": (2900.0, "points")})
    assert args[:5] == (7, "geekbench6_cpu", "cpu", 21500.0, "points") and kw["is_manual"] and kw["run_index"] == 2
    assert kw["note"] == f"typed from {urls[1]}" and not kw["is_warmup"] and reports == [("geekbench6_cpu", True)]
    stored.clear()
    run_tests.typed_followup(window, e, 7, ask=lambda *a, **k: None)
    offered[-1][1]()
    assert stored == []                                 # cancelled: nothing stored


def test_cuda_is_hidden_without_an_nvidia_driver():
    """Radxa Dragon Q8B (Adreno 690), 2026-10-21: Geekbench 7 CUDA was listed with no NVIDIA GPU."""
    cuda = gb.GeekbenchWorkload("geekbench7_gpu_cuda", exe="gb7")
    none = dict(which=lambda name: None, exists=lambda path: False)
    assert "NVIDIA" in cuda.system_blocks(**none)
    assert cuda.system_blocks(which=lambda name: "/usr/bin/nvidia-smi", exists=lambda path: False) is None
    assert cuda.system_blocks(which=lambda name: None, exists=lambda p: p == "/usr/lib/wsl/lib/libcuda.so.1") is None
    assert gb.GeekbenchWorkload("geekbench7_gpu_vulkan", exe="gb7").system_blocks(**none) is None


def test_geekbench_7_reads_its_scores_on_windows_arm_too(monkeypatch):
    """7.0.0 printed only the link on the Radxa Dragon Q8B (2026-10-23); 7.1.2 prints the scores (2026-12-28)."""
    monkeypatch.setattr(gb, "windows_arm", lambda: True)
    assert not gb.GeekbenchWorkload("geekbench7_cpu", exe="gb7").typed_score
    assert gb.GeekbenchWorkload("geekbench6_cpu", exe="gb6").typed_score



def test_rusticl_in_the_box_on_bazzite(tmp_path, monkeypatch):
    """Owner 2026-12-15 (BC-250): ROCm's OpenCL hung gfx1013; Rusticl lives in the app's distrobox there."""
    monkeypatch.setattr(gb.sys, "platform", "linux")
    wl, seen = _workload("geekbench7_gpu_opencl", GPU_OUT, monkeypatch)
    box = ["/usr/bin/distrobox", "enter", "detailsbench", "--", "env", "RUSTICL_ENABLE=radeonsi"]
    wl._opencl_plan = lambda: gb.opencl.Plan("rusticl", "gfx1013 is not on AMD's ROCm supported list", prefix=box)
    wl._run = lambda command, **kw: subprocess.CompletedProcess(command, 0, stdout=(
        "OpenCL\n| 1 | 0 | NVIDIA GeForce RTX 5090 Laptop GPU |\n"), stderr="")
    stopped = []
    monkeypatch.setattr(gb.opencl, "stop_in_box", lambda prefix, name: stopped.append(name))
    r = wl.run(RunContext(output_dir=tmp_path, stop_event=threading.Event()))
    assert r.status == "completed" and seen["command"][:6] == box and stopped == ["geekbench"]
    assert wl.version() == "7 (Rusticl)" and "OpenCL driver: Mesa Rusticl (gfx1013" in r.note


def test_bazzite_install_text_says_the_box_not_a_password():
    t = gb.opencl_install_text(present=lambda: False, family=lambda: "fedora", boxed=lambda: True)
    assert "in its distrobox" in t and "password" in t and "no password" in t
    assert "asks for your password" in gb.opencl_install_text(present=lambda: False, family=lambda: "fedora",
                                                             boxed=lambda: False)


def test_a_score_with_failed_gpu_workloads_is_no_result(tmp_path, monkeypatch):
    """BC-250 on Rusticl (2026-12-15): 3 workloads failed to compile, Geekbench still printed GPU Score 3238."""
    wl, seen = _workload("geekbench7_gpu_opencl", GPU_OUT, monkeypatch)
    real = gb.run_process

    def with_errors(command, out, err, *a, **kw):
        outcome = real(command, out, err, *a, **kw)
        err.write_text("[1215/095012:ERROR:workload_driver.cpp(90)] clBuildProgram() failed: Internal compilation "
                       "error: nir_shader not fully linked\n" * 3, encoding="utf-8")
        return outcome
    monkeypatch.setattr(gb, "run_process", with_errors)
    r = wl.run(RunContext(output_dir=tmp_path, stop_event=threading.Event()))
    assert r.status == "invalid" and r.score is None and r.error.startswith("3 of Geekbench's GPU workloads failed")


def test_a_score_with_a_workload_the_card_got_wrong_is_no_result(tmp_path, monkeypatch):
    """GEEKOM A5, 2027-01-02: Geekbench ends well and prints a score in which that workload counts as 0."""
    wl, _ = _workload("geekbench7_gpu_opencl", GPU_OUT, monkeypatch)
    real = gb.run_process

    def with_errors(command, out, err, *a, **kw):
        outcome = real(command, out, err, *a, **kw)
        err.write_text("[0102/000000:ERROR:orb_gpu_workload.cpp(182)] GPU:9, CPU:5: difference is > 10%\n"
                       "[0102/000000:ERROR:gpu_workload.cpp(190)] workload 503 failed validation\n", encoding="utf-8")
        return outcome
    monkeypatch.setattr(gb, "run_process", with_errors)
    r = wl.run(RunContext(output_dir=tmp_path, stop_event=threading.Event()))
    assert r.status == "invalid" and r.score is None and "wrong in 1 of Geekbench's GPU workloads" in r.error


def _step_error(code):
    return ("[1223/231546:ERROR:gpu_workload.cpp(195)] clEnqueueNDRangeKernel(queue, kernel_, dimensions_, nullptr, "
            f"(const size_t*)global_size.data(), 0, nullptr, &event) returned {code}\n")


@pytest.mark.parametrize("code, same", [("-54", True), ("-5", False)])
def test_a_geekbench_that_stands_still_after_an_error_is_closed(tmp_path, monkeypatch, code, same):
    """Owner's Pi 5, 2026-12-23: Face Tracking failed with -54 and each of 4 runs waited out its 20 minutes."""
    from app.automation.process import run_process as real
    from app.automation.runner import SAME_EVERY_RUN, should_retry
    wl, seen = _workload("geekbench7_gpu_opencl", GPU_OUT, monkeypatch)
    script = ("import sys, time; print('  Running Background Blur\\n  Running Face Tracking', flush=True); "
              f"sys.stderr.write({_step_error(code)!r}); sys.stderr.flush(); time.sleep(60)")
    monkeypatch.setattr(gb, "STEP_ERROR_WAIT", 0.5)
    monkeypatch.setattr(gb, "run_process", lambda command, out, err, timeout, stop, cwd=None, env=None, give_up=None:
                        real([sys.executable, "-c", script], out, err, 30, stop, give_up=give_up))
    r = wl.run(RunContext(output_dir=tmp_path, stop_event=threading.Event()))
    assert r.status == "invalid" and r.score is None and r.duration_seconds < 20
    assert f"in Face Tracking (clEnqueueNDRangeKernel: error {code}" in r.error and r.error.endswith("was closed")
    assert r.error.startswith(SAME_EVERY_RUN) == same and not should_retry(r)     # -54 is the same in every run


def test_a_slow_card_gets_its_time_and_a_stand_still_ends(tmp_path, monkeypatch):
    """Owner's Pi 5, 2026-12-26: 12 min for the first two parts, and 20 minutes ended every run."""
    from app.automation.process import run_process as real
    from app.automation.runner import SAME_EVERY_RUN, should_retry
    monkeypatch.setattr(gb, "PART_WAIT", 3.0)

    def run(name, script):
        wl, seen = _workload("geekbench6_gpu_opencl", GPU_OUT, monkeypatch)
        monkeypatch.setattr(gb, "run_process", lambda command, out, err, timeout, stop, cwd=None, env=None, give_up=None:
                            real([sys.executable, "-c", script], out, err, 40, stop, give_up=give_up))
        assert wl.timeout_seconds >= 3 * 3600
        return wl.run(RunContext(output_dir=tmp_path / name, stop_event=threading.Event()))
    slow = run("slow", "import time\nfor i in range(5): print('  Running Part', i, flush=True); time.sleep(1.2)")
    assert slow.status == "invalid" and slow.duration_seconds > 5           # it ended by itself (no score printed)
    still = run("still", "import time; print('  Running Horizon Detection', flush=True); time.sleep(60)")
    assert still.status == "timed_out" and still.duration_seconds < 20
    assert still.error.endswith("after Horizon Detection began") and still.error.startswith(SAME_EVERY_RUN)


def test_a_score_after_a_failed_step_is_no_result(tmp_path, monkeypatch):
    wl, seen = _workload("geekbench7_gpu_opencl", GPU_OUT, monkeypatch)
    real = gb.run_process

    def with_error(command, out, err, *a, **kw):
        outcome = real(command, out, err, *a, **kw)
        err.write_text(_step_error("-54"), encoding="utf-8")
        return outcome
    monkeypatch.setattr(gb, "run_process", with_error)
    r = wl.run(RunContext(output_dir=tmp_path, stop_event=threading.Event()))
    assert r.status == "invalid" and r.score is None and "closed" not in r.error


def test_a_card_reset_on_rusticl_is_remembered_for_this_test(tmp_path, monkeypatch):
    monkeypatch.setattr(gb.sys, "platform", "linux")
    wl, seen = _workload("geekbench7_gpu_opencl", GPU_OUT, monkeypatch)
    wl._opencl_plan = lambda: gb.opencl.Plan("rusticl", "gfx1013 is not on AMD's ROCm supported list")
    real = gb.run_process

    def reset(command, out, err, *a, **kw):
        outcome = real(command, out, err, *a, **kw)
        err.write_text("amdgpu: The CS has cancelled because the context is lost. This context is guilty of a hard "
                       "recovery.\n", encoding="utf-8")
        return outcome
    monkeypatch.setattr(gb, "run_process", reset)
    r = wl.run(RunContext(output_dir=tmp_path, stop_event=threading.Event()))
    assert r.status == "failed" and "hung" in r.error and "ROCm" not in r.error


@pytest.mark.parametrize("said, meaning", [
    ("failed to find suitable memory type", "does not offer the kind of memory it asks for"),
    ("Optimizer: No local sizes available for build_patches_padding", "could not run this step at any size")])
def test_an_internal_error_is_the_reason_and_no_other_run_starts(tmp_path, monkeypatch, said, meaning):
    """Owner's Pi 5, Vulkan, 2026-12-26: the library said "it needs the internet". The second: the Radxa Dragon Q8B
    through Microsoft's Vulkan, 2026-12-28, the same in both runs."""
    from app.library.failures import NOT_SUPPORTED
    from app.automation.runner import SAME_EVERY_RUN
    wl, seen = _workload("geekbench6_gpu_vulkan", "Geekbench 6.7.1 Preview\n  Running Background Blur\n", monkeypatch,
                         exit_code=255)
    real = gb.run_process

    def ended(command, out, err, *a, **kw):
        outcome = real(command, out, err, *a, **kw)
        err.write_text("[1226/132320:ERROR:consolemain.cpp(1010)] Geekbench encountered an internal error and cannot "
                       "continue. Please contact support@primatelabs.com for assistance.\n\nInternal error message: "
                       f"{said}.\n", encoding="utf-8")
        return outcome
    monkeypatch.setattr(gb, "run_process", ended)
    r = wl.run(RunContext(output_dir=tmp_path, stop_event=threading.Event()))
    assert r.status == "invalid" and r.score is None and r.error.startswith(SAME_EVERY_RUN)
    assert r.error == f"Geekbench stopped with an internal error: {said} (the graphics driver {meaning})"
    assert any(x in r.error for x in NOT_SUPPORTED)
