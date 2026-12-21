import json

import pytest

from app.games.settings_file import (BACKUP_NAME, INDICES_FILENAME, ForcedSettings, adapter_for, learn_indices,
                                     load_indices)

APP = "1091500"


def sample():
    return {"version": 140, "data": [
        {"group_name": "/graphics/presets", "options": [
            {"name": "DLSS", "type": "string_list", "is_dynamic": True, "value": "Balanced", "index": 3},
            {"name": "DLSSFrameGen", "type": "bool", "value": True, "default_value": False}]},
        {"group_name": "/graphics/raytracing", "options": [
            {"name": "RayTracing", "type": "bool", "value": True, "default_value": False},
            {"name": "RayTracedLighting", "type": "string_list", "is_dynamic": False, "value": "Psycho", "index": 3,
             "values": ["Off", "Medium", "Ultra", "Psycho"]}]},
        {"group_name": "/video/display", "options": [
            {"name": "Resolution", "type": "string_list", "is_dynamic": True, "value": "2560x1440", "index": 0}]}]}


@pytest.fixture
def env(tmp_path):
    local = tmp_path / "local"
    path = local / "CD Projekt Red" / "Cyberpunk 2077" / "UserSettings.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(sample(), indent=4), encoding="utf-8")
    return {"LOCALAPPDATA": str(local)}, path, tmp_path / "data", tmp_path / "run"


def option(path, name):
    for g in json.loads(path.read_text(encoding="utf-8"))["data"]:
        for o in g["options"]:
            if o["name"] == name:
                return o


def test_adapter_only_for_known_games():
    assert adapter_for(1091500) is not None and adapter_for("1091500") is not None
    assert adapter_for("570") is None
    with pytest.raises(ValueError):
        ForcedSettings("570", {}, ".", ".")


def test_apply_writes_backs_up_and_verifies(env):
    e, path, data_dir, run_dir = env
    original = path.read_bytes()
    fs = ForcedSettings(APP, {"dlss_frame_gen": False, "rt_lighting": "Ultra", "path_tracing": False}, run_dir,
                        data_dir, env=e)
    rec = fs.apply()
    assert rec.changed == ["dlss_frame_gen", "rt_lighting"] and rec.refused == {"path_tracing": "not in the settings file"}
    assert rec.mismatch_before_launch == {} and rec.before["rt_lighting"] == "Psycho"
    assert (run_dir / (BACKUP_NAME + ".json")).read_bytes() == original
    assert option(path, "DLSSFrameGen")["value"] is False
    assert option(path, "RayTracedLighting")["value"] == "Ultra" and option(path, "RayTracedLighting")["index"] == 2
    assert not path.with_name(path.name + ".pcbm-tmp").exists()


def test_finish_verifies_after_run_and_restores(env):
    e, path, data_dir, run_dir = env
    original = path.read_bytes()
    fs = ForcedSettings(APP, {"dlss_frame_gen": False}, run_dir, data_dir, env=e)
    fs.apply()
    rec = fs.finish()
    assert rec.mismatch_after_run == {} and rec.restored is True and rec.verified
    assert path.read_bytes() == original
    assert rec.to_dict()["verified"] is True


def test_game_rewrote_a_setting_is_a_mismatch(env):
    e, path, data_dir, run_dir = env
    fs = ForcedSettings(APP, {"dlss_frame_gen": False}, run_dir, data_dir, env=e)
    fs.apply()
    path.write_text(json.dumps(sample()), encoding="utf-8")            # the game put it back on
    rec = fs.finish()
    assert rec.mismatch_after_run == {"dlss_frame_gen": [False, True]} and not rec.verified


def test_unknown_dynamic_value_is_refused_and_not_written(env):
    e, path, data_dir, run_dir = env
    fs = ForcedSettings(APP, {"dlss_mode": "Quality"}, run_dir, data_dir, env=e)
    rec = fs.apply()
    assert "dlss_mode" in rec.refused and rec.changed == []
    assert option(path, "DLSS")["value"] == "Balanced"
    rec = fs.finish()
    assert rec.restored is None and not rec.verified                  # nothing written, nothing to put back


def test_positions_are_learned_from_the_file(env):
    e, path, data_dir, run_dir = env
    ForcedSettings(APP, {}, run_dir, data_dir, env=e).apply()
    assert load_indices(data_dir)[APP]["dlss_mode"] == {"Balanced": 3}
    # the user picked Quality once in the game: the next run may force either value
    data = sample()
    data["data"][0]["options"][0].update(value="Quality", index=2)
    path.write_text(json.dumps(data), encoding="utf-8")
    fs = ForcedSettings(APP, {"dlss_mode": "Balanced"}, run_dir, data_dir, env=e)
    rec = fs.apply()
    assert rec.changed == ["dlss_mode"] and option(path, "DLSS")["index"] == 3
    assert load_indices(data_dir)[APP]["dlss_mode"] == {"Balanced": 3, "Quality": 2}


def test_missing_settings_file_changes_nothing(tmp_path):
    fs = ForcedSettings(APP, {"dlss_frame_gen": False}, tmp_path / "run", tmp_path / "data",
                        env={"LOCALAPPDATA": str(tmp_path / "none")})
    with pytest.raises(OSError, match="start the game once"):
        fs.apply()
    assert not (tmp_path / "run" / (BACKUP_NAME + ".json")).exists()


def test_malformed_indices_file_is_ignored(tmp_path):
    (tmp_path / INDICES_FILENAME).write_text("not json", encoding="utf-8")
    assert load_indices(tmp_path) == {}
    adapter = adapter_for(APP)
    assert learn_indices(tmp_path, APP, adapter, sample())["resolution"] == {"2560x1440": 0}


BL3 = ("[ScalabilityGroups]\r\nsg.TextureQuality=3\r\n\r\n[/Script/OakGame.OakGameUserSettings]\r\n"
       "GraphicsQualityMode=Ultra\r\nbUseVSync=False\r\nLastGPUBenchmarkSteps=1.0\r\nLastGPUBenchmarkSteps=2.0\r\n"
       "FullscreenMode=1\r\nLastConfirmedFullscreenMode=1\r\nPreferredFullscreenMode=1\r\n"
       "PreferredGraphicsAPI=DX11\r\nFrameRateLimitMode=Unlimited\r\n\r\n")


def test_borderlands3_ini_in_documents_keeps_every_other_byte(tmp_path):
    docs = tmp_path / "docs"
    path = docs / "My Games" / "Borderlands 3" / "Saved" / "Config" / "WindowsNoEditor" / "GameUserSettings.ini"
    path.parent.mkdir(parents=True)
    path.write_bytes(BL3.encode("utf-8"))
    env = {"PCBM_DOCUMENTS": str(docs)}
    fs = ForcedSettings("397540", {"vsync": True, "window_mode": "Fullscreen", "graphics_api": "DX12"},
                        tmp_path / "run", tmp_path / "data", env=env)
    rec = fs.apply()
    assert rec.refused == {} and rec.mismatch_before_launch == {}
    assert path.read_bytes() == BL3.replace("bUseVSync=False", "bUseVSync=True").replace(
        "Mode=1", "Mode=0").replace("DX11", "DX12").encode("utf-8")
    assert (tmp_path / "run" / (BACKUP_NAME + ".ini")).read_bytes() == BL3.encode("utf-8")
    rec = fs.finish()
    assert rec.verified and path.read_bytes() == BL3.encode("utf-8")


def test_borderlands3_keeps_the_games_own_check_of_a_new_card(tmp_path):
    """Owner's laptop, 2026-12-22: the user's file named the Intel card, so the game measured the PC again and set
    its recommended Ultra over Badass in every session's warm-up."""
    docs = tmp_path / "docs"
    path = docs / "My Games" / "Borderlands 3" / "Saved" / "Config" / "WindowsNoEditor" / "GameUserSettings.ini"
    path.parent.mkdir(parents=True)
    own = BL3.replace("Steps=2.0\r\n", "Steps=2.0\r\nLastBenchmarkResultGPUName=Intel(R) Graphics\r\n")
    checked = own.replace("Steps=1.0\r\nLastGPUBenchmarkSteps=2.0", "Steps=7.0").replace("Intel(R) Graphics", "RTX 5090")
    path.write_bytes(own.encode("utf-8"))
    fs = ForcedSettings("397540", {"vsync": True}, tmp_path / "run", tmp_path / "data",
                        env={"PCBM_DOCUMENTS": str(docs)})
    fs.apply()
    path.write_bytes(checked.replace("bUseVSync=False", "bUseVSync=True").encode("utf-8"))     # the game's own save
    rec = fs.finish()
    assert rec.verified and rec.restored
    assert path.read_bytes() == checked.encode("utf-8")         # the user's V-Sync back, the new card's check kept


def test_learned_value_is_refused_until_seen(tmp_path):
    docs = tmp_path / "docs"
    path = docs / "My Games" / "Borderlands 3" / "Saved" / "Config" / "WindowsNoEditor" / "GameUserSettings.ini"
    path.parent.mkdir(parents=True)
    path.write_bytes(BL3.encode("utf-8"))
    fs = ForcedSettings("397540", {"fps_limit": "60"}, tmp_path / "run", tmp_path / "data",
                        env={"PCBM_DOCUMENTS": str(docs)})
    rec = fs.apply()
    assert "not seen in this game yet" in rec.refused["fps_limit"] and path.read_bytes() == BL3.encode("utf-8")


def test_a_cut_off_run_is_put_back_by_the_next_run(env):
    from app.games.settings_file import PENDING_FILE, recover_pending
    e, path, data_dir, run_dir = env
    original = path.read_bytes()
    ForcedSettings(APP, {"dlss_frame_gen": False}, run_dir, data_dir, env=e).apply()     # app closed: no finish()
    assert option(path, "DLSSFrameGen")["value"] is False and (data_dir / PENDING_FILE).is_file()
    nxt = ForcedSettings(APP, {"rt_lighting": "Ultra"}, tmp := run_dir.parent / "run2", data_dir, env=e)
    rec = nxt.apply()
    assert rec.before["dlss_frame_gen"] is True                              # the user's own value, not the forced one
    assert any("cut off" in n for n in rec.notes)
    assert (tmp / (BACKUP_NAME + ".json")).read_bytes() == original       # the new backup is the user's file
    nxt.finish()
    assert path.read_bytes() == original and not (data_dir / PENDING_FILE).exists()
    assert recover_pending(data_dir, env=e) == []


def test_recover_at_start_waits_while_the_game_is_open(env):
    from app.games.settings_file import PENDING_FILE, recover_pending
    e, path, data_dir, run_dir = env
    original = path.read_bytes()
    ForcedSettings(APP, {"dlss_frame_gen": False}, run_dir, data_dir, env=e).apply()
    assert "still open" in recover_pending(data_dir, env=e, running=lambda a: True)[0]
    assert path.read_bytes() != original and (data_dir / PENDING_FILE).is_file()
    assert "back now" in recover_pending(data_dir, env=e)[0]
    assert path.read_bytes() == original and not (data_dir / PENDING_FILE).exists()


def test_a_stopped_run_is_checked_again_later(env):
    """RDR2, 2026-10-29: stopped while its launcher started it; the game wrote the forced values back after they
    were put back, and the next run kept them as the user's."""
    from app.games.settings_file import PENDING_FILE, recover_pending
    e, path, data_dir, run_dir = env
    original = path.read_bytes()
    fs = ForcedSettings(APP, {"dlss_frame_gen": False}, run_dir, data_dir, env=e)
    fs.apply()
    forced = path.read_bytes()
    fs.finish(stopped=True)
    assert path.read_bytes() == original and (data_dir / PENDING_FILE).is_file()
    path.write_bytes(forced)                                    # the game, quitting late, writes the forced values
    assert "back now" in recover_pending(data_dir, env=e)[0]
    assert path.read_bytes() == original and not (data_dir / PENDING_FILE).exists()


def test_a_value_the_user_changed_since_is_not_put_back(env):
    from app.games.settings_file import PENDING_FILE, recover_pending
    e, path, data_dir, run_dir = env
    fs = ForcedSettings(APP, {"dlss_frame_gen": False}, run_dir, data_dir, env=e)
    fs.apply()
    fs.finish(stopped=True)
    mine = path.read_bytes().replace(b'"Balanced"', b'"Quality"')      # the user's own change, frame gen still on
    path.write_bytes(mine)
    assert "left as they are" in recover_pending(data_dir, env=e)[0]
    assert path.read_bytes() == mine and not (data_dir / PENDING_FILE).exists()


def test_nothing_written_leaves_no_marker(env):
    from app.games.settings_file import PENDING_FILE
    e, path, data_dir, run_dir = env
    ForcedSettings(APP, {"dlss_frame_gen": True}, run_dir, data_dir, env=e).apply()     # already on: no change
    assert not (data_dir / PENDING_FILE).exists()
