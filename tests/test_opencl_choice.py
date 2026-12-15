"""Linux OpenCL driver per AMD card (owner 2026-12-15, BC-250 gfx1013: ROCm's OpenCL hung the card)."""

from pathlib import Path

from app.pro import opencl


def _icds(tmp_path, *names):
    d = tmp_path / "vendors"
    d.mkdir(exist_ok=True)
    for n in names:
        (d / n).write_text(f"{n}.so\n")
    return [d / n for n in names]


def test_the_card_is_read_from_the_kernel(tmp_path):
    for i, v in enumerate(("0", "100103", "110000")):
        (tmp_path / str(i)).mkdir()
        (tmp_path / str(i) / "properties").write_text(f"cpu_cores_count 0\ngfx_target_version {v}\n")
    assert opencl.amd_targets(str(tmp_path)) == ["gfx1013", "gfx1100"]
    assert opencl.gfx_name(90010) == "gfx90a"


def test_listed_cards_get_rocm_others_rusticl_a_hang_or_the_owner_decides():
    assert opencl.decide({}, []) == ("system", "")
    assert opencl.decide({}, ["gfx1100"])[0] == "rocm"
    assert opencl.decide({}, ["gfx1013"]) == ("rusticl", "gfx1013 is not on AMD's ROCm supported list")
    hung = {opencl.HUNG_KEY: {"gfx1100": "2026-12-15"}}
    assert opencl.decide(hung, ["gfx1100"]) == ("rusticl", "ROCm's OpenCL hung this card (gfx1100) here on 2026-12-15")
    assert opencl.decide({opencl.CHOICE_KEY: "rocm"}, ["gfx1013"])[0] == "rocm"


def test_rusticl_on_the_system_hides_rocm(tmp_path):
    icds = _icds(tmp_path, "amdocl64.icd", "rusticl.icd", "intel.icd")
    p = opencl.plan({}, ["gfx1013"], icds, tmp_path / "data", immutable=False)
    assert p.blocked is None and p.version_tag == " (Rusticl)" and p.env["RUSTICL_ENABLE"] == "radeonsi"
    assert sorted(f.name for f in Path(p.env["OCL_ICD_VENDORS"]).iterdir()) == ["intel.icd", "rusticl.icd"]
    p = opencl.plan({}, ["gfx1100"], icds, tmp_path / "data", immutable=False)
    assert p.driver == "rocm" and "rusticl.icd" not in [f.name for f in Path(p.env["OCL_ICD_VENDORS"]).iterdir()]


def test_bazzite_runs_it_in_the_box_or_says_install(tmp_path):
    icds = _icds(tmp_path, "amdocl64.icd")
    p = opencl.plan({}, ["gfx1013"], icds, tmp_path, immutable=True, in_box=lambda: True,
                    which=lambda n: "/usr/bin/" + n)
    assert p.prefix[:4] == ["/usr/bin/distrobox", "enter", "detailsbench", "--"] and p.blocked is None
    assert "OCL_ICD_FILENAMES=libRusticlOpenCL.so.1" in p.prefix
    p = opencl.plan({}, ["gfx1013"], icds, tmp_path, immutable=True, in_box=lambda: False,
                    which=lambda n: "/usr/bin/" + n)
    assert "Install button installs it" in p.blocked
    assert not opencl.ready(settings={}, targets=["gfx1013"], icds=icds, data_dir=tmp_path, immutable=False)


def test_a_hang_is_remembered(tmp_path):
    assert opencl.remember_hang(tmp_path, ["gfx1100"], today="2026-12-15") == ["gfx1100"]
    from app.paths import load_settings
    assert load_settings(tmp_path)[0][opencl.HUNG_KEY] == {"gfx1100": "2026-12-15"}


def test_stop_in_box_never_matches_its_own_shell():
    seen = []
    opencl.stop_in_box(["db", "enter", "box", "--", "env"], "geekbench", run=lambda a, **k: seen.append(a))
    assert seen == [["db", "enter", "box", "--", "pkill", "-f", "[g]eekbench"]]


def test_a_test_that_hung_the_card_on_rusticl_is_not_run_there_again(tmp_path):
    """BC-250, Rusticl, 2026-12-15: Geekbench 7's Path Tracer made the card page fault and reset."""
    from app.paths import load_settings
    opencl.remember_test_hang("geekbench7_gpu_opencl", "Mesa Rusticl", tmp_path, ["gfx1013"], today="2026-12-15")
    settings = load_settings(tmp_path)[0]
    why = opencl.test_hung("geekbench7_gpu_opencl", settings, ["gfx1013"])
    assert "hung this graphics card (gfx1013) here on 2026-12-15, Mesa Rusticl" in why
    assert opencl.test_hung("geekbench7_gpu_opencl", settings, ["gfx1100"]) is None
    assert opencl.test_hung("geekbench6_gpu_opencl", settings, ["gfx1013"]) is None
