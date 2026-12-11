"""Plan B2 (owner 2026-12-11): a game's own NVIDIA profile goes with that game's result only."""
from app.environment import driver_settings as d
from app.library.package import run_context

FOUND = {"NVIDIA": [{"name": "Vulkan/OpenGL present method", "id": "0x20d690f8", "value": "1"}], "Intel": [],
         d.PROFILES: d.profile_entries("Borderlands 3", ["Borderlands3.exe"],
                                       [{"name": "Vertical Sync", "id": "0x00a879cf", "value": "0"}])
         + d.profile_entries("Adobe After Effects", ["afterfx.exe", "C:" + chr(92) + "x" + chr(92) + "aerender.exe"],
                             [{"name": "Enable FXAA", "id": "0x1074c972", "value": "0"}])}


def test_profile_rows_keep_the_programs():
    row = FOUND[d.PROFILES][0]
    assert row["profile"] == "Borderlands 3" and row["apps"] == ["borderlands3.exe"]


def test_a_game_gets_only_its_own_profile():
    mine = d.for_test(FOUND, "frames_borderlands3")
    assert mine["NVIDIA"] == FOUND["NVIDIA"]
    assert [s["profile"] for s in mine[d.PROFILES]] == ["Borderlands 3"]


def test_other_tests_get_no_game_profile():
    assert d.PROFILES not in d.for_test(FOUND, "cinebench_multi")
    assert d.for_test(FOUND, "frames_aerender")[d.PROFILES][0]["profile"] == "Adobe After Effects"
    assert d.for_test(None, "x") is None


def test_the_row_counts_game_profiles_shortly():
    value = d.item(FOUND)["value"]
    assert value == "NVIDIA: Vulkan/OpenGL present method = 1; Intel: none; NVIDIA: 2 game profiles changed"


def test_the_library_keeps_the_games_own_profile():
    manifest = {"conditions": {"driver_settings": FOUND}}
    run = run_context(manifest, {}, None, test_id="frames_borderlands3")
    assert [s["profile"] for s in run["driver_settings"][d.PROFILES]] == ["Borderlands 3"]
    assert d.PROFILES not in run_context(manifest, {}, None, test_id="gpu_x")["driver_settings"]


def test_changed_passes_the_profile_list_to_nvidia_only():
    def nvidia(profiles=None):
        profiles.extend(FOUND[d.PROFILES][:1])
        return []
    d_nv = d.nvidia_changed
    try:
        d.nvidia_changed = nvidia
        out = d.changed("win32", nvidia=nvidia, intel=lambda: None, amd=lambda: None)
    finally:
        d.nvidia_changed = d_nv
    assert out == {"NVIDIA": [], d.PROFILES: FOUND[d.PROFILES][:1]}
