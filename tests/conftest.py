"""Shared test setup."""

import gc

import pytest


@pytest.fixture(autouse=True)
def _collect_garbage_on_main_thread():
    """Free each test's leftover objects here, on the main thread.

    Test widgets without a parent can sit in reference cycles (for example a panel whose
    replaced `confirm` lambda refers back to it). Left alone, Python's cyclic GC may run
    later inside a QThread worker and delete those QWidgets there, which crashes Qt
    (access violation). Collecting after every test keeps widget deletion on this thread.
    """
    yield
    gc.collect()


@pytest.fixture(autouse=True)
def _closing_the_window_does_not_end_qt(monkeypatch):
    """The main window ends the app when it closes. After a real QApplication.exit every later window of the same
    process returns at once, and a test that opens one fails or checks nothing (2026-12-27)."""
    from PySide6.QtWidgets import QApplication
    monkeypatch.setattr(QApplication, "exit", lambda code=0: None)


@pytest.fixture(autouse=True)
def _no_real_presentmon_search(monkeypatch):
    """The frame panel looks for PresentMon when it is built (Program Files plus a PowerShell
    signature check). Tests must not depend on this computer, so that search finds nothing here;
    tests of the search itself call it with their own folders and a fake signature check."""
    from app.frames import provision
    monkeypatch.setattr(provision, "find_local",
                        lambda *a, **k: provision.Found(error="not searched in tests"))



@pytest.fixture(autouse=True)
def _llama_benchy_book_there(monkeypatch):
    """llama-benchy's prompt book counts as downloaded; never this computer's ~/.cache (tests of it pass a home)."""
    from app.ai import llama_benchy
    monkeypatch.setattr(llama_benchy, "book_missing", lambda home=None: None)
    monkeypatch.setattr(llama_benchy, "fetch_book", lambda home=None, opener=None: None)


@pytest.fixture(autouse=True)
def _no_real_nvidia_app(monkeypatch):
    """Before a game the NVIDIA App's own switch is read; never this computer's (tests of it pass their folders)."""
    from app.environment import nvidia_app
    monkeypatch.setattr(nvidia_app, "optimizes_games", lambda: False)


@pytest.fixture(autouse=True)
def _no_real_steam_log(monkeypatch):
    """A game that does not start is explained from Steam's own log; tests never read this computer's log."""
    from app.steam import launch
    monkeypatch.setattr(launch, "read_steam_log", lambda: None)

@pytest.fixture(autouse=True)
def _screen_never_locked(monkeypatch, request):
    """The runner does not start a screen test on a locked screen (app/automation/awake.py). Tests must not depend
    on this computer being locked: here the screen is never locked, and the run asks the system for nothing.
    tests/test_awake.py checks the real functions with fakes."""
    if request.module.__name__.endswith("test_awake"):
        return
    from contextlib import nullcontext
    from app.automation import awake
    monkeypatch.setattr(awake, "screen_locked", lambda platform=None: False)
    monkeypatch.setattr(awake, "keep_awake", lambda *a, **k: nullcontext(False))


@pytest.fixture(autouse=True)
def _no_real_scene_shot(monkeypatch, request):
    """A game run with no benchmark of its own keeps one screenshot of its scene. Tests must not take one of this
    computer's screen: none is taken, except in tests about it (named scene_shot), which pass a fake desktop."""
    if "scene_shot" in request.node.name:
        return
    from app.frames.game_benchmark import GameBenchmark
    monkeypatch.setattr(GameBenchmark, "_keep_scene_shot", lambda self: setattr(self, "scene_shot", ""))


@pytest.fixture(autouse=True)
def _no_real_conditions_check(monkeypatch):
    """A plan reads the PC's power and background load before it asks to start. Tests must not depend on this
    computer: nothing is read here; app/environment/conditions.py is tested with fakes."""
    from app.environment import conditions
    monkeypatch.setattr(conditions, "timed_check", lambda **kw: {"read_at": "test", "items": []})


@pytest.fixture(autouse=True)
def _screen_modes_unknown(monkeypatch, request):
    """A forced game resolution is checked against this PC's screens (app/games/screen_modes.py). Tests must not
    depend on this computer's screen: here the modes are unknown (nothing refused); tests/test_screen_modes.py
    passes its own."""
    if request.module.__name__.endswith("test_screen_modes"):
        return
    from app.games import screen_modes
    monkeypatch.setattr(screen_modes, "resolutions", lambda: None)
    monkeypatch.setattr(screen_modes, "refresh_rates", lambda: None)
    monkeypatch.setattr(screen_modes, "current_mode", lambda: None)
    monkeypatch.setattr(screen_modes, "xrandr_query", lambda: None)     # CI's Linux: no real screen read
    monkeypatch.setattr(screen_modes, "main_screen", lambda: None)      # nor this PC's EDID
    # nor read this computer's screen for a game's results screen (tests pass a screen_reader when they need one)
    from app.frames import screen_text
    monkeypatch.setattr(screen_text, "read_screen", lambda desktop, path, run=None: ([], "no screen in tests"))
    # nor this computer's game reports (Far Cry 6 writes its own result; tests pass own_result when they need one)
    from app.frames import game_benchmark
    monkeypatch.setattr(game_benchmark, "_own_result", lambda app_id, since: None)


@pytest.fixture(autouse=True)
def _no_real_admin_prompt(monkeypatch, request):
    """A line of games asks Windows once for the administrator helper. Tests never show that prompt: here it is
    never started; tests/test_admin_helper.py checks the helper with fakes."""
    if request.module.__name__.endswith("test_admin_helper"):
        return
    from app.frames import admin_helper
    monkeypatch.setattr(admin_helper, "begin", lambda helper=None: "not in tests")


@pytest.fixture(autouse=True)
def _no_real_password_prompt(monkeypatch):
    """Installs on Linux ask for one password at their start (app/install/one_password.py) and read Google's list
    for Chrome. Tests never show that prompt nor use the network; tests of them pass their own fakes."""
    from types import SimpleNamespace
    from app.install import chrome_linux, one_password
    monkeypatch.setattr(one_password, "new_helper", lambda files=None: SimpleNamespace(
        start=lambda: "not in tests", give_up=lambda: None, stop=lambda: None))
    monkeypatch.setattr(chrome_linux, "checksums", lambda plan: {})


@pytest.fixture(autouse=True)
def _no_real_plan_files(monkeypatch, tmp_path):
    """Every run from the Tests screen saves its plan file (app/experiment.py) in the data folder: in tests it goes
    to the test's own temporary folder, never this PC's data."""
    from app import experiment
    monkeypatch.setattr(experiment, "folder", lambda data_dir: tmp_path / "plans")


@pytest.fixture(autouse=True)
def _no_reports_folder_window(monkeypatch):
    """The first run asks where the reports go (a folder window). In tests nothing may wait for a click: the window
    is answered with Cancel (the reports stay in the default folder); tests of the question pass their own answer."""
    from app.ui import reports_folder
    monkeypatch.setattr(reports_folder, "pick", lambda *a, **k: "")


@pytest.fixture(autouse=True)
def _not_elevated(monkeypatch):
    """Whether pytest runs as administrator must not change any answer: the app is taken as not elevated;
    tests of the elevated case say so themselves."""
    from app import elevation
    monkeypatch.setattr(elevation, "is_elevated", lambda platform=None: False)


@pytest.fixture(autouse=True)
def _no_real_card_check(monkeypatch):
    """After a hang the runner lets this computer's graphics card draw and compute: never in tests."""
    from app.automation import gpu_alive
    monkeypatch.setattr(gpu_alive, "card_works", lambda *a, **k: (False, "not checked in tests"))


@pytest.fixture(autouse=True)
def _no_real_kernel_log(monkeypatch):
    """A model that does not load asks this computer's kernel log on Linux: never in tests."""
    from app.ai import model_set
    monkeypatch.setattr(model_set, "kernel_refused_memory", lambda since: False)


@pytest.fixture(autouse=True)
def _no_real_telemetry(monkeypatch):
    """Runs started from the panels record telemetry by default (nvidia-smi, psutil, a local
    LibreHardwareMonitor server). Tests must not depend on this computer, so no source is used
    here; the sources are tested with fakes in test_telemetry_sources.py."""
    from app.telemetry import gpu_programs, sources
    monkeypatch.setattr(sources, "default_sources", lambda platform_name=None: [])
    # an AI test adds the model program's memory itself (runner._start_telemetry): not this computer's
    monkeypatch.setattr(gpu_programs.ModelMemorySource, "available", lambda self: (False, "not read in tests"))


@pytest.fixture(autouse=True)
def _no_real_lms_load(monkeypatch):
    """The free llama-benchy test loads its model with this computer's lms: never in tests."""
    from app.ai.llama_benchy import LlamaBenchyWorkload
    monkeypatch.setattr(LlamaBenchyWorkload, "_lms_path", staticmethod(lambda: "lms"))
    monkeypatch.setattr(LlamaBenchyWorkload, "_lms_load", staticmethod(lambda argv, timeout: (0, "")))
    monkeypatch.setattr(LlamaBenchyWorkload, "_sizes", staticmethod(lambda lms: {}))


@pytest.fixture(autouse=True)
def _no_real_tool_setup(request, monkeypatch):
    """Starting a run checks for PresentMon and LibreHardwareMonitor and offers downloads. In tests
    LibreHardwareMonitor counts as already running (nothing asked, nothing started) and no release
    list is read from GitHub; tests of those steps pass their own fakes. The tests of these
    functions themselves (test_lhm_provision.py) get the real ones, which they call with fakes."""
    if request.node.module.__name__.endswith("test_lhm_provision"):
        return
    from app.frames import provision
    from app.telemetry import lhm_provision
    monkeypatch.setattr(lhm_provision, "is_running", lambda *a, **k: True)
    monkeypatch.setattr(lhm_provision, "plan_download",
                        lambda *a, **k: lhm_provision.LhmAsset(error="no network in tests"))
    monkeypatch.setattr(provision, "plan_download",
                        lambda *a, **k: provision.AssetChoice(error="no network in tests"))


@pytest.fixture(autouse=True)
def _no_real_tools_folder(monkeypatch):
    """The scan also looks in the app's own tools folder (tools installed from a vendor zip). Tests must not depend
    on what this computer has installed there, so that folder is not scanned in tests."""
    from app import benchmark_manager
    monkeypatch.setattr(benchmark_manager, "app_tools_roots", lambda: [])


@pytest.fixture(autouse=True)
def _not_a_remote_session(monkeypatch):
    """Game captures in a Remote Desktop session are stored as invalid. Tests must not depend on how this computer
    is reached, so it is never a remote session here; the test of that case passes its own check."""
    from app.frames import game_benchmark
    monkeypatch.setattr(game_benchmark, "is_remote_session", lambda: False)


@pytest.fixture(autouse=True)
def _no_real_memory_readings(monkeypatch, request):
    """An AI test records RAM and GPU memory even with telemetry off (app/automation/runner.py). Tests must not
    depend on this computer: that sampler reads nothing here; tests/test_gpu_memory.py checks it with fakes."""
    if request.module.__name__.endswith("test_gpu_memory"):
        return
    from app.telemetry import sources
    from app.telemetry.sampler import TelemetrySampler
    monkeypatch.setattr(sources, "new_memory_sampler", lambda interval_seconds=1.0: TelemetrySampler([]))


@pytest.fixture(autouse=True)
def _no_real_data_folder(monkeypatch, tmp_path):
    """The app's data folder (settings.json, reports, tools) comes from LOCALAPPDATA or XDG_DATA_HOME. Tests must not
    read or write this computer's: a reports folder the owner picked once took two tests' reports into it (WSL,
    2026-10-20). Here the data folder is the test's own; tests of the folder rules pass their own env."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))


@pytest.fixture(autouse=True)
def _no_real_plug(monkeypatch):
    """A smart plug picked on this computer (app/telemetry/home_assistant.py) is never read in tests."""
    from app.telemetry import sources
    monkeypatch.setattr(sources, "_plug_sources", lambda: [])


@pytest.fixture(autouse=True)
def _no_real_note(monkeypatch):
    """No test sends a note to a phone (app/notify.py); a test of it puts in its own fake."""
    from app import notify

    def refuse(*_a, **_k):
        raise OSError("no notes in tests")
    monkeypatch.setattr(notify, "_open", refuse)
    notify._tests.clear()
    monkeypatch.setattr(notify, "_held", None)
    monkeypatch.setattr(notify, "device", "")


@pytest.fixture(autouse=True)
def _no_real_open(monkeypatch):
    """No test opens a real file or page (2026-12-03: a game-line test opened its Summary.html in the default
    browser; on GitHub's Windows the Edge it started kept the job's output open and the job hung to its 30 min
    limit). A test that checks these calls puts in its own fake over this one."""
    import os
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", lambda *a, **k: False)
    if hasattr(os, "startfile"):
        monkeypatch.setattr(os, "startfile", lambda *a, **k: None)


def pytest_sessionfinish(session, exitstatus):
    session.config._exit_status = int(exitstatus)


def pytest_unconfigure(config):
    """Qt's own teardown at Python's exit crashed after every test had passed: on GitHub's Ubuntu (segmentation
    fault) and on GitHub's Windows (access violation, 2026-11-16). Leave at once with pytest's result once
    everything is printed."""
    import os
    import sys
    if hasattr(config, "_exit_status"):
        import faulthandler
        faulthandler.disable()      # Qt's threads hit at the exit itself would print a crash that is not one
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(config._exit_status)


@pytest.fixture(autouse=True)
def _no_lmstudio_saved_settings(monkeypatch, request):
    """LM Studio's saved model settings are read from this computer's LM Studio (app/ai/model_set.py). Tests must not
    depend on it: none here; tests/test_model_set.py reads its own files."""
    from app.ai import model_set
    monkeypatch.setattr(model_set, "real_saved_settings", model_set.saved_settings, raising=False)
    monkeypatch.setattr(model_set, "saved_settings", lambda key, lms=None: "")


@pytest.fixture(autouse=True)
def _no_real_signing(monkeypatch, request):
    """Results are signed with this computer's ssh-keygen. Tests do not use it, except tests/test_library_signing.py."""
    if not request.module.__name__.endswith("test_library_signing"):
        from app.library import signing
        monkeypatch.setattr(signing, "tool", lambda: None)


@pytest.fixture(autouse=True)
def _compat_pack_there(monkeypatch, request):
    """Microsoft's compatibility pack (Windows ARM) counts as installed; tests of it say otherwise themselves."""
    from app.install import compat_pack
    if not request.module.__name__.endswith("test_compat_pack"):
        monkeypatch.setattr(compat_pack, "present", lambda names=None: True)
