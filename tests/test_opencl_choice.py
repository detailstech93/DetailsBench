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
    assert sorted(f.name for f in Path(p.env["OCL_ICD_VENDORS"]).iterdir()) == ["rusticl.icd"]       # one card, its driver
    p = opencl.plan({}, ["gfx1100"], icds, tmp_path / "data", immutable=False)
    assert p.driver == "rocm" and [f.name for f in Path(p.env["OCL_ICD_VENDORS"]).iterdir()] == ["amdocl64.icd"]


def test_the_card_maker_is_read_from_the_system(tmp_path):
    def card(n, vendor):
        (tmp_path / f"card{n}" / "device").mkdir(parents=True)
        (tmp_path / f"card{n}" / "device" / "vendor").write_text(vendor + "\n")
    none = str(tmp_path / "none")
    assert opencl.card_maker(str(tmp_path), none) is None                   # an ARM board: no PCI card
    card(1, "0x8086")
    assert opencl.card_maker(str(tmp_path), none) == "intel"
    card(0, "0x1002")
    assert opencl.card_maker(str(tmp_path), none) == "amd"
    assert opencl.card_maker(str(tmp_path), str(tmp_path)) == "nvidia"      # its own driver is loaded


def test_an_intel_card_runs_on_intels_own_driver_only(tmp_path):
    """GMKtec N150, 2026-12-25: Geekbench took Rusticl with Intel's driver installed beside it."""
    icds = _icds(tmp_path, "intel.icd", "intel_legacy1.icd", "rusticl.icd")
    def plan(files, **kw):
        return opencl.plan({}, [], files, tmp_path / "data", immutable=False, maker="intel", **kw)
    def given(p):
        return sorted(f.name for f in Path(p.env["OCL_ICD_VENDORS"]).iterdir())
    p = plan(icds, family="debian")
    assert (p.driver, p.version_tag, p.blocked) == ("intel", "", None) and given(p) == ["intel.icd", "intel_legacy1.icd"]
    p = plan(icds[2:], family="debian", wanted=lambda f: ["intel-opencl-icd"])          # Mesa's alone is not it
    assert "Install button installs intel-opencl-icd" in p.blocked
    p = plan(icds[2:], family="debian", wanted=lambda f: ["mesa-opencl-icd"])           # Debian 13 has no Intel package
    assert given(p) == ["rusticl.icd"] and p.version_tag == " (Rusticl)" and p.env["RUSTICL_ENABLE"] == "iris"
    p = plan(icds, family="fedora", unseen=True)                                        # Intel's no longer covers it
    assert given(p) == ["rusticl.icd"] and "does not list this card" in p.why


def test_nvidia_uses_its_own_driver_or_says_why(tmp_path):
    icds = _icds(tmp_path, "intel.icd", "nvidia.icd", "rusticl.icd")
    p = opencl.plan({}, [], icds, tmp_path / "data", maker="nvidia")
    assert [f.name for f in Path(p.env["OCL_ICD_VENDORS"]).iterdir()] == ["nvidia.icd"]
    blocked = lambda packages: opencl.plan({}, [], icds[2:], tmp_path, maker="nvidia", family="arch",
                                           wanted=lambda f: packages).blocked
    assert "Install button installs opencl-nvidia" in blocked(["opencl-nvidia"])
    assert "no package that matches the running NVIDIA driver" in blocked([])


def test_nvidias_opencl_is_installed_only_in_the_running_drivers_version():
    """A separate package on Arch, Debian and Fedora (2026-12-25); another version does not work with the driver."""
    asked = []
    def ask(answers):
        def run(command):
            asked.append(command)
            return answers.get(command[-1], "")
        return run
    def names(family, answers, version="620.85.02"):
        return opencl.nvidia_packages(family, version, ask(answers))
    assert names("arch", {"opencl-nvidia": "Name : opencl-nvidia\nVersion : 620.85.02-1\n"}) == ["opencl-nvidia"]
    assert names("arch", {"opencl-nvidia": "Version : 625.10-1\n"}) == []                   # the driver is older
    assert names("debian", {"nvidia-opencl-icd": "  Installed: (none)\n  Candidate: 620.85.02-1\n"}) == ["nvidia-opencl-icd"]
    assert names("debian", {"libnvidia-compute-620": "  Candidate: 620.85.02-0ubuntu0.26.04.1\n"}) == ["libnvidia-compute-620"]
    assert names("debian", {"libnvidia-compute-620": "  Candidate: 620.99-0ubuntu1\n     620.85.02-0ubuntu1 500\n"}) == []
    assert names("fedora", {"xorg-x11-drv-nvidia": "620.85.02"}) == ["xorg-x11-drv-nvidia-cuda-libs-620.85.02"]
    assert names("fedora", {}) == [] and names("suse", {}) == []
    assert opencl.nvidia_packages("arch", None, ask({"opencl-nvidia": "Version : 1"})) == []
    assert all(c[0] in ("pacman", "apt-cache", "rpm") for c in asked)                        # only questions


def test_the_packages_are_the_cards_own():
    def names(family, maker, has=lambda p: True, boxed=False):
        return opencl.packages(family, maker, boxed, has)
    assert names("debian", "intel") == ["intel-opencl-icd", "intel-opencl-icd-legacy"]
    assert names("debian", "intel", has=lambda p: p == "intel-opencl-icd") == ["intel-opencl-icd"]
    assert names("debian", "intel", has=lambda p: False) == ["mesa-opencl-icd"]
    assert names("fedora", "intel") == ["intel-opencl"] and names("arch", "intel") == ["intel-compute-runtime"]
    assert names("fedora", "intel", boxed=True) == ["mesa-libOpenCL"]
    assert opencl.packages("arch", "nvidia", nvidia=lambda family: ["opencl-nvidia"]) == ["opencl-nvidia"]
    amd = lambda family, driver, has=lambda p: True: opencl.packages(family, "amd", False, has, lambda: driver)
    assert amd("fedora", "rusticl") == ["mesa-libOpenCL"] and amd("fedora", "rocm") == ["rocm-opencl"]
    assert amd("debian", "rocm", lambda p: False) == ["mesa-opencl-icd"]


def test_a_listed_amd_card_waits_for_rocm_only_where_it_can_be_installed(tmp_path):
    icds = _icds(tmp_path, "rusticl.icd")
    def plan(files, packages, **kw):
        return opencl.plan({}, ["gfx1100"], files, tmp_path / "data", immutable=False, family="debian",
                           wanted=lambda f: packages, **kw)
    assert "Install button installs rocm-opencl-icd" in plan(icds, ["rocm-opencl-icd"]).blocked
    p = plan(icds, ["mesa-opencl-icd"])
    assert p.driver == "rusticl" and p.blocked is None and "no package of AMD's ROCm" in p.why
    p = plan(_icds(tmp_path, "amdocl64.icd", "rusticl.icd"), ["rocm-opencl-icd"], unseen=True)
    assert p.driver == "rusticl" and "does not list this card" in p.why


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


def test_a_newer_card_gets_rocm_only_from_the_version_whose_list_has_it():
    """Ubuntu 26.04 installs ROCm 7.1.0; AMD lists gfx1151 from 7.2.1 and gfx1103 from 10.2 (2026-12-27)."""
    assert opencl.decide({}, ["gfx1103"], lambda: (7, 1, 0)) == (
        "rusticl", "AMD lists gfx1103 from ROCm 10.2; this system has 7.1.0")
    assert opencl.decide({}, ["gfx1151"], lambda: (7, 1, 0))[0] == "rusticl"
    assert opencl.decide({}, ["gfx1151"], lambda: (7, 2, 2))[0] == "rocm"
    assert opencl.decide({}, ["gfx1103"], lambda: (10, 2, 0))[0] == "rocm"
    assert "could not read" in opencl.decide({}, ["gfx1100", "gfx1103"], lambda: ())[1]
    assert opencl.decide({}, ["gfx1100"], lambda: 1 / 0)[0] == "rocm"       # listed in every version: nothing is asked


def test_rocm_version_is_read_from_each_family():
    apt = "rocm-opencl-icd:\n  Installed: (none)\n  Candidate: 7.1.0-0ubuntu2\n  Version table:\n"
    assert opencl.rocm_version("debian", lambda c: apt) == (7, 1, 0)
    assert opencl.rocm_version("fedora", lambda c: "Version: 7.2.2" if c[0] == "dnf" else
                               "package rocm-opencl is not installed") == (7, 2, 2)
    assert opencl.rocm_version("arch", lambda c: "rocm-opencl-runtime 7.2.0-1\n" if c[1] == "-Q" else "") == (7, 2, 0)
    assert opencl.rocm_version("arch", lambda c: "Name            : x\nVersion         : 10.2.0-1\n"
                               if c[1] == "-Si" else "") == (10, 2, 0)
    assert opencl.rocm_version("suse", lambda c: 1 / 0) == () == opencl.rocm_version("debian", lambda c: "")
