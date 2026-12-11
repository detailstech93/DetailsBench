"""Plan B1 (owner 2026-12-11): on Linux the variables that force vsync or a frame cap are recorded."""
from app.environment import driver_settings as d


def test_set_variables_are_kept(tmp_path):
    env = {"vblank_mode": "0", "DXVK_FRAME_RATE": "60", "HOME": "/x", "__GL_SYNC_TO_VBLANK": ""}
    assert d.linux_changed(env, tmp_path) == [{"name": "vblank_mode", "id": "env", "value": "0"},
                                               {"name": "DXVK_FRAME_RATE", "id": "env", "value": "60"}]


def test_mangohud_limit_and_vsync(tmp_path):
    conf = tmp_path / ".config" / "MangoHud"
    conf.mkdir(parents=True)
    (conf / "MangoHud.conf").write_text(chr(10).join(["# fps_limit=30", "fps_limit=60,120", "vsync=1", "position=top-left"]))
    names = [(s["name"], s["value"]) for s in d.linux_changed({}, tmp_path)]
    assert names == [("MangoHud fps_limit", "60,120"), ("MangoHud vsync", "1")]


def test_nothing_set_says_none(tmp_path):
    found = d.changed("linux", linux=lambda: [])
    assert found == {"Linux": []} and d.item(found)["value"] == "Linux: none"


def test_windows_readers_are_not_used_on_linux():
    def boom(**kw):
        raise AssertionError("a Windows reader ran on Linux")
    assert d.changed("linux", nvidia=boom, intel=boom, amd=boom, linux=lambda: [])["Linux"] == []
    assert d.changed("darwin") is None
