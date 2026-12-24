"""Blender Benchmark workload: parsing the launcher's real --json output and running scenes (no real launcher)."""

import json
from pathlib import Path

from app.automation.process import ProcessOutcome
from app.automation.workload import RunContext
from app.pro import blender_benchmark as bb

DATA = Path(__file__).parent / "data"
# benchmark-launcher-cli 3.3.0, Blender 5.2.0, monster on OPTIX (RTX 5090 Laptop), 2026-10-18
REAL = (DATA / "blender_optix_monster.txt").read_text(encoding="utf-8")


def _cache(tmp_path, version="5.2.0", scenes=bb.SCENES):
    root = tmp_path / "cache" / bb.CACHE_NAME
    for folder, name in [("blender-versions", f"blender-{version}-windows-x64"),
                         ("benchmark-scripts", "blender_benchmark_script-3.1.2")] + [("scenes", s) for s in scenes]:
        d = root / folder / ("h" + name)
        (d / (name + "-windows-x64" if folder == "blender-versions" else name)).mkdir(parents=True)
        (d / "valid.launcher").write_text("", encoding="utf-8")
    return tmp_path / "cache"


def _exe(tmp_path):
    exe = tmp_path / "tool" / "benchmark-launcher-cli.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    return exe


def test_real_output_is_parsed_past_the_progress_bar():
    spm, metrics, record, error = bb.parse_scene(REAL, "monster")
    assert error is None
    assert spm == 3599.945605507102
    assert metrics["samples_per_minute@monster"] == (3599.946, "samples/min")
    assert metrics["render_time_s@monster"] == (34.998, "s")
    assert metrics["peak_memory_mb@monster"] == (1313.0, "MB")
    assert record == {"scene": "monster", "blender": "5.2.0 LTS", "launcher": "3.3.0", "device_type": "OPTIX",
                      "devices": "NVIDIA GeForce RTX 5090 Laptop GPU", "cpu_threads": 24}
    assert bb.run_note([record], bb.SCENES) == ("Blender: 5.2.0 LTS; Launcher: 3.3.0; Device: NVIDIA GeForce RTX "
                                                "5090 Laptop GPU (OPTIX); Scenes: monster, junkshop, classroom")


def test_output_without_a_result_is_an_error_not_a_score():
    for text in ("", "10 / 100 [-----] 10.00%", "[{}]", '[{"stats": {"samples_per_minute": 0}}]', "[ {broken"):
        spm, _, _, error = bb.parse_scene(text, "junkshop")
        assert spm is None and error.startswith("junkshop:")


def test_command_is_the_documented_one_and_never_submits():
    cmd = bb.build_command("x.exe", "OPTIX", "classroom")
    assert cmd == ["x.exe", "benchmark", "--blender-version", "5.2.0", "--device-type", "OPTIX", "--json",
                   "classroom"]
    assert "--submit" not in cmd


def test_unavailable_until_blender_and_every_scene_are_downloaded(tmp_path):
    cache = _cache(tmp_path, scenes=("monster", "junkshop"))
    w = bb.BlenderBenchmarkWorkload("CPU", exe=_exe(tmp_path), cache=cache)
    ok, why = w.availability()
    assert not ok and "classroom" in why and "Blender" not in why.split(":")[-1] and "not installed" in why
    assert bb.missing_downloads(parent=tmp_path / "nothing") == ["Blender 5.2.0", "Blender's test script",
                                                                      *bb.SCENES]
    assert not bb.BlenderBenchmarkWorkload("CPU", exe=None, cache=cache).availability()[0]


def test_run_sums_the_scenes_and_passes_the_cache_folder(tmp_path, monkeypatch):
    cache, exe, calls = _cache(tmp_path), _exe(tmp_path), []
    rates = {"monster": 100.0, "junkshop": 50.5, "classroom": 20.25}

    def fake(command, out, err, timeout, stop, cwd=None, env=None):
        err.write_text("", encoding="utf-8")
        if command[1] == "devices":
            out.write_text("Intel Core Ultra 9 275HX\tCPU\nIntel(R) Graphics\tONEAPI\nRTX\tOPTIX\n",
                           encoding="utf-8")
            return ProcessOutcome(0, False, False, 1.0)
        calls.append((command, cwd, env["LOCALAPPDATA"]))
        scene = command[-1]
        out.write_text("1 / 1 [--] " + json.dumps([{"scene": {"label": scene},
                                                    "stats": {"samples_per_minute": rates[scene]}}]),
                       encoding="utf-8")
        err.write_text("", encoding="utf-8")
        return ProcessOutcome(0, False, False, 2.0)

    monkeypatch.setattr(bb, "run_process", fake)
    monkeypatch.setattr(bb, "_os_key", lambda: "windows")
    w = bb.BlenderBenchmarkWorkload("GPU", exe=exe, cache=cache)
    result = w.run(RunContext(output_dir=tmp_path / "run", timeout_seconds=100))
    assert result.status == "completed" and result.score == 170.75 and result.unit == "samples/min"
    assert [c[0][-1] for c in calls] == list(bb.SCENES) and all("OPTIX" in c[0] for c in calls)
    assert result.note.endswith("Scenes: monster, junkshop, classroom")
    assert all(c[1] == str(exe.parent) and c[2] == str(cache) for c in calls)
    assert w.id == "blender_benchmark_gpu" and w.benchmark_type == "gpu"
    saved = json.loads((tmp_path / "run" / "blender_run.json").read_text(encoding="utf-8"))
    assert saved["device_type"] == "OPTIX" and len(saved["scenes"]) == 3


def test_a_failed_scene_fails_the_run_without_a_score(tmp_path, monkeypatch):
    cache, exe = _cache(tmp_path), _exe(tmp_path)

    def fake(command, out, err, timeout, stop, cwd=None, env=None):
        out.write_text("Blender not found", encoding="utf-8")
        err.write_text("", encoding="utf-8")
        return ProcessOutcome(1 if command[-1] == "junkshop" else 0, False, False, 1.0)

    monkeypatch.setattr(bb, "run_process", fake)
    result = bb.BlenderBenchmarkWorkload("CPU", exe=exe, cache=cache).run(RunContext(output_dir=tmp_path / "r"))
    assert result.status == "invalid" and result.score is None and "monster" in result.error


def test_launcher_env_keeps_the_rest_of_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH_CHECK", "kept")
    monkeypatch.setattr(bb, "_os_key", lambda: "windows")
    env = bb.launcher_env(tmp_path)
    assert env["LOCALAPPDATA"] == str(tmp_path) and env["PATH_CHECK"] == "kept"
    monkeypatch.setattr(bb, "_os_key", lambda: "linux")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    assert bb.cache_parent() == tmp_path / "xdg"
    assert bb.launcher_env()["XDG_CACHE_HOME"] == str(tmp_path / "xdg")


def test_the_gpu_type_is_chosen_from_the_devices_blender_sees():
    devices = bb.parse_devices("AMD Ryzen 9\tCPU\nRadeon RX 7900 XTX\tHIP\nnoise line\n")
    assert devices == [("AMD Ryzen 9", "CPU"), ("Radeon RX 7900 XTX", "HIP")]
    assert bb.pick_gpu(devices) == ("HIP", "Radeon RX 7900 XTX")
    assert bb.pick_gpu([("i", "ONEAPI"), ("n", "CUDA"), ("n", "OPTIX")]) == ("OPTIX", "n")
    assert bb.pick_gpu([("cpu", "CPU")]) is None


def test_no_gpu_skips_the_run_without_a_score(tmp_path, monkeypatch):
    cache, exe = _cache(tmp_path), _exe(tmp_path)

    def fake(command, out, err, timeout, stop, cwd=None, env=None):
        out.write_text("Some CPU\tCPU\n", encoding="utf-8")
        err.write_text("", encoding="utf-8")
        return ProcessOutcome(0, False, False, 1.0)
    monkeypatch.setattr(bb, "run_process", fake)
    result = bb.BlenderBenchmarkWorkload("GPU", exe=exe, cache=cache).run(RunContext(output_dir=tmp_path / "r"))
    assert result.status == "skipped" and result.score is None and "no GPU" in result.error


def test_download_content_uses_the_documented_commands_then_checks(tmp_path, monkeypatch):
    exe, parent, seen = _exe(tmp_path), tmp_path / "p", []
    assert bb.download_commands("x", "5.2.0") == [["x", "blender", "download", "5.2.0"],
                                                  ["x", "scenes", "download", "--blender-version", "5.2.0",
                                                   "monster", "junkshop", "classroom"]]

    def fake(command, log, env, cwd, timeout, progress):
        seen.append(command[1])
        progress("50 %")
        if seen == ["blender"]:
            return 1, ""                                   # the first try drops; the second gets through
        if command[1] == "scenes":
            _cache(tmp_path, scenes=bb.SCENES)            # what the launcher leaves when it is done
        return 0, ""
    monkeypatch.setattr(bb, "fast_download", lambda *a, **k: "not here")      # the host's OS does not matter
    monkeypatch.setattr(bb, "_run_logged", fake)
    monkeypatch.setattr(bb, "cache_parent", lambda: tmp_path / "cache")
    shown = []
    out = bb.download_content(exe, progress=shown.append)
    assert out.ok and seen == ["blender", "blender", "scenes"] and "Downloading Blender 5.2.0 (try 2 of 3)... 50 %" in shown
    again = bb.download_content(exe, progress=shown.append)
    assert again.ok and "already" in again.message and len(seen) == 3


def test_a_failed_download_says_so_and_where_the_output_is(tmp_path, monkeypatch):
    exe, tries = _exe(tmp_path), []

    def dropped(command, log, *a):
        tries.append(command[1])
        log.write_text("47.63% 231 p/sERROR: There was an error while downloading the requested files.\n"
                       "ERROR: download error: read tcp: wsarecv: timed out\n", encoding="utf-8")
        return 1, ""
    monkeypatch.setattr(bb, "fast_download", lambda *a, **k: "not here")      # the host's OS does not matter
    monkeypatch.setattr(bb, "_run_logged", dropped)
    out = bb.download_content(exe, parent=tmp_path / "p")
    assert not out.ok and tries == ["blender"] * bb.DOWNLOAD_TRIES and "after 3 tries" in out.message
    assert "download error: read tcp" in out.message and "download_blender.txt" in out.message
    monkeypatch.setattr(bb, "_run_logged", lambda *a: (0, ""))
    out = bb.download_content(exe, parent=tmp_path / "p")
    assert not out.ok and "still missing" in out.message


def test_last_percent_reads_the_progress_bar(tmp_path):
    log = tmp_path / "l.txt"
    log.write_text("10 / 100 [--] 10.00% 3 p/s 57 / 100 [-----] 57.40%", encoding="utf-8")
    assert bb._last_percent(log) == "57 %" and bb._last_percent(tmp_path / "none") is None


def test_skip_during_the_launcher_download_ends_the_launcher(tmp_path):
    """Owner 2026-12-14 (BC-250): Skip this download did nothing while the launcher downloaded Blender."""
    import sys
    import time
    import pytest
    from app.pro import blender_benchmark as bb

    class Skipped(Exception):
        pass

    def progress(_):
        raise Skipped()
    started = time.monotonic()
    with pytest.raises(Skipped):
        bb._run_logged([sys.executable, "-c", "import time; time.sleep(60)"], tmp_path / "log.txt", None,
                       str(tmp_path), 120, progress)
    assert time.monotonic() - started < 30


def test_closing_the_app_stops_the_download_and_ends_our_children():
    """Owner 2026-12-14 (BC-250): after the app closed, Blender's launcher kept downloading."""
    import subprocess
    import sys
    from app.ui.main_window import end_downloads

    class Flow:
        stopped = False

        def busy(self):
            return True

        def _stop(self):
            Flow.stopped = True

    class Window:
        install_flow = Flow()
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        end_downloads(Window(), wait=0.5)
        assert Flow.stopped and child.wait(timeout=15) is not None
    finally:
        if child.poll() is None:
            child.kill()


def test_linux_fetches_blender_and_scenes_from_download_blender_org(tmp_path):
    """Owner 2026-12-15 (BC-250): the launcher's opendata.blender.org/cdn gave 285 KB/s, download.blender.org 57 MB/s."""
    import hashlib
    import io
    import json
    import tarfile

    def tar(name, link=None):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            data = b"x"
            info = tarfile.TarInfo(f"{name}/file")
            info.size = 1
            t.addfile(info, io.BytesIO(data))
            if link:
                ln = tarfile.TarInfo(f"{name}/link")
                ln.type, ln.linkname = tarfile.SYMTYPE, link
                t.addfile(ln)
        return buf.getvalue()
    files = {"Blender5.2/blender-5.2.0-linux-x64.tar.xz": tar("blender-5.2.0-linux-x64", "file"),
             "BlenderBenchmark2.0/scenes/monster.tar.bz2": tar("monster"),
             "BlenderBenchmark2.0/script/blender-benchmark-script-3.1.2.tar.gz": tar("blender_benchmark_script-3.1.2")}
    script = "BlenderBenchmark2.0/script/blender-benchmark-script-3.1.2.tar.gz"
    sha = {k: hashlib.sha256(v).hexdigest() for k, v in files.items()}
    meta = {"message": {"blender_versions": [{
        "label": "5.2.0", "operating_system": "linux", "architecture": "x64",
        "url": bb.SLOW_CDN + "Blender5.2/blender-5.2.0-linux-x64.tar.xz",
        "checksum": sha["Blender5.2/blender-5.2.0-linux-x64.tar.xz"], "size": len(files["Blender5.2/blender-5.2.0-linux-x64.tar.xz"]),
        "benchmark_script": {"label": "3.1.2", "url": bb.FAST + script, "checksum": sha[script],
                             "size": len(files[script])},
        "available_scenes": [{"label": "monster", "url": bb.SLOW_CDN + "BlenderBenchmark2.0/scenes/monster.tar.bz2",
                              "checksum": sha["BlenderBenchmark2.0/scenes/monster.tar.bz2"],
                              "size": len(files["BlenderBenchmark2.0/scenes/monster.tar.bz2"])}]}]}}
    asked = []

    def opener(req, timeout=0):
        url = req.full_url
        asked.append(url)
        body = json.dumps(meta).encode() if url == bb.METADATA_URL else files[url[len(bb.FAST):]]
        return io.BytesIO(body)
    shown = []
    why = bb.fast_download("5.2.0", ["monster"], tmp_path, shown.append, opener=opener, os_key="linux", arch="x64")
    assert why is None and all(u.startswith(bb.FAST) for u in asked[1:]) and len(asked) == 4
    # GMKtec G2 Plus, 2026-12-24: without the script the launcher refused every run ("missing valid flag file")
    kept = tmp_path / bb.CACHE_NAME / "benchmark-scripts" / sha[script]
    assert (kept / "valid.launcher").is_file() and (kept / "blender_benchmark_script-3.1.2" / "file").is_file()
    assert bb.missing_downloads("5.2.0", ["monster"], tmp_path) == []
    assert any("100 %" in t for t in shown)
    (kept / "valid.launcher").unlink()          # a PC set up before the fix: only the script is fetched
    assert bb.missing_downloads("5.2.0", ["monster"], tmp_path) == ["Blender's test script"]
    asked.clear()
    assert bb.fast_download("5.2.0", ["monster"], tmp_path, shown.append, opener=opener, os_key="linux", arch="x64") is None
    assert asked == [bb.METADATA_URL, bb.FAST + script]

    def stop(text):
        raise KeyboardInterrupt
    for d in (tmp_path / bb.CACHE_NAME).rglob("valid.launcher"):
        d.unlink()
    try:
        bb.fast_download("5.2.0", ["monster"], tmp_path, stop, opener=opener, os_key="linux", arch="x64")
        assert False, "Stop must go through"
    except KeyboardInterrupt:
        pass
    assert bb.fast_download("5.2.0", [], tmp_path, shown.append, opener=opener, os_key="windows") == "only on Linux"


def test_unpack_refuses_a_link_out_of_the_folder(tmp_path):
    import io
    import tarfile
    buf = tmp_path / "bad.tar"
    with tarfile.open(buf, "w") as t:
        ln = tarfile.TarInfo("b/link")
        ln.type, ln.linkname = tarfile.SYMTYPE, "../../etc/passwd"
        t.addfile(ln)
    try:
        bb.unpack(buf, tmp_path / "out")
        assert False
    except ValueError:
        pass


def test_closing_the_app_leaves_the_steam_it_started():
    """Owner 2026-12-15 (BC-250): closing the app waited for Steam and then ended it."""
    from types import SimpleNamespace
    from app.ui import main_window
    steam = SimpleNamespace(name=lambda: "steam", pid=1)
    installer = SimpleNamespace(name=lambda: "blender-launcher", pid=2)
    assert main_window.kept_at_close(steam)
    import os
    if hasattr(os, "getsid"):           # Linux: a child in its own session (started detached) is kept too
        assert not main_window.kept_at_close(SimpleNamespace(name=lambda: "x", pid=os.getpid()))
    else:
        assert not main_window.kept_at_close(installer)


def test_closing_with_no_download_ends_our_children_at_once():
    """Owner 2026-12-21: closing waited 5 s for LibreHardwareMonitor, which never ends by itself."""
    import subprocess
    import sys
    import time
    from types import SimpleNamespace
    from app.ui.main_window import end_downloads
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        started = time.monotonic()
        end_downloads(SimpleNamespace(), wait=20)
        assert time.monotonic() - started < 10 and child.wait(timeout=15) is not None
    finally:
        if child.poll() is None:
            child.kill()
