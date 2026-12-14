"""The warning before an AI model download that most likely does not fit (owner, 2026-10-21)."""

from types import SimpleNamespace

from app.ai import model_fit, model_set


def test_sizes_are_read_as_lm_studio_lists_them():
    assert model_fit.size_gb("17.7 GB") == 17.7 and model_fit.size_gb("3.75 GB") == 3.75
    assert model_fit.size_gb("512 MB") == 0.5 and model_fit.size_gb("") is None and model_fit.size_gb("big") is None


def test_a_card_must_hold_the_whole_model():
    # RTX 5090 Laptop GPU (24 GB): the 27B (17.7 GB, about 21 GB loaded) fits; a 12 GB card does not
    assert model_fit.warning("17.7 GB", ram=64, card=24) == ""
    text = model_fit.warning("17.7 GB", ram=64, card=12)
    assert text.startswith("Warning") and "12 GB" in text and "about 21 GB" in text and "anyway?" in text
    assert model_fit.warning("7.2 GB", ram=16, card=12) == ""


def test_shared_memory_keeps_room_for_the_system():
    # Radxa Dragon Q8B: 16 GB shared by the system and the Adreno GPU, no card memory of its own
    assert model_fit.warning("3.75 GB", ram=15.4, card=None) == ""
    assert model_fit.warning("7.2 GB", ram=15.4, card=None) == ""
    text = model_fit.warning("17.7 GB", ram=15.4, card=None)
    assert text.startswith("Warning") and "15 GB of memory" in text and "shared" in text


def test_nothing_known_gives_no_warning():
    assert model_fit.warning("", ram=4, card=None) == ""
    assert model_fit.warning("17.7 GB", ram=None, card=None) == ""


def test_an_integrated_gpu_carve_out_is_not_a_card(monkeypatch):
    monkeypatch.setattr(model_fit, "_windows_card_gb", lambda: 0.5)
    assert model_fit.card_gb("win32") is None
    monkeypatch.setattr(model_fit, "_windows_card_gb", lambda: 24.0)
    assert model_fit.card_gb("win32") == 24.0
    run = lambda args, **k: SimpleNamespace(stdout="24463\n")
    assert model_fit._linux_card_gb(which=lambda n: "/usr/bin/nvidia-smi", run=run) == 24463 / 1024


def test_the_download_question_warns_first_and_leaves_the_choice():
    big = "llama_benchy_qwen38_27b"
    text = model_set.install_text(big, fit=lambda size: model_fit.warning(size, ram=15.4, card=None))
    assert text.startswith("Warning: this model most likely does not fit") and "lms get qwen/qwen3.8-27b" in text
    plain = model_set.install_text(big, fit=lambda size: "")
    assert plain.startswith("Download Qwen3.8 27B")


def test_a_model_bigger_than_the_card_is_split_not_refused():
    """Owner 2026-12-14: Qwen4 35B (34 GiB) on the 24 GB card: LM Studio kept 10.5 GiB in the PC's memory."""
    text = model_fit.warning("34.4 GB", ram=95, card=24)
    assert "PC's memory" in text and "compares only with PCs where it was split too" in text
    m = lambda d, s: {"tel_gpu_model_dedicated_max": {"mean": d}, "tel_gpu_model_shared_max": {"mean": s}}
    assert model_fit.split(m(11.42, 10.48)) is True and model_fit.split(m(16.65, 0.79)) is False
    assert model_fit.split(m(0.5, 6.0)) is None and model_fit.split({}) is None      # no card of its own / unknown


def test_lm_studio_saved_settings_are_read_and_warned(tmp_path, monkeypatch):
    """`lms load` uses the model settings saved in LM Studio (Remember settings): numCpuExpertLayersRatio 1 moved
    8.6 GiB off the card on the owner's laptop (2026-12-14)."""
    import json
    from app.ai import model_set
    lms = tmp_path / "bin" / "lms.exe"
    lms.parent.mkdir()
    lms.write_text("")
    cfg = tmp_path / ".internal" / "user-concrete-model-default-config" / "qwen" / "qwen4-35b-a3b.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"preset": "", "operation": {"fields": []},
                               "load": {"fields": [{"key": "llm.load.numCpuExpertLayersRatio", "value": 1}]}}))
    read = model_set.real_saved_settings
    assert read("qwen/qwen4-35b-a3b", lms) == "numCpuExpertLayersRatio = 1"
    assert read("qwen/qwen3.8-27b", lms) == ""
    cfg.write_text(json.dumps({"load": {"fields": [{"key": "llm.load.numCpuExpertLayersRatio", "value": 0}]}}))
    assert read("qwen/qwen4-35b-a3b", lms) == ""            # back at LM Studio's default: nothing changed
    cfg.write_text(json.dumps({"load": {"fields": [{"key": "llm.load.numCpuExpertLayersRatio", "value": 1}]}}))
    monkeypatch.setattr(model_set, "saved_settings", read)
    monkeypatch.setattr(model_set, "all_models", lambda data_dir=None: {"t": ("Qwen4 35B", "qwen/qwen4-35b-a3b", "Q4_K_M", "34 GB")})
    assert "numCpuExpertLayersRatio = 1" in model_set.saved_warning("t", lms)
