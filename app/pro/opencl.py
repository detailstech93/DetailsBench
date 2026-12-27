"""Linux: which OpenCL driver a test uses (AMD: owner 2026-12-15, BC-250; every maker: owner 2026-12-25).

One card is tested, through its maker's own driver, and only that driver's .icd is given to the test:
- NVIDIA's driver loaded -> NVIDIA's OpenCL (a package of its own on most distributions, in the driver's version);
- an AMD card -> ROCm or Rusticl, below;
- an Intel card -> Intel's own (compute runtime), installed by the Install button. GMKtec N150, 2026-12-25: the test
  ran on Mesa's Rusticl instead, 3 workloads failed in it, and still did with Intel's installed beside it, as
  Geekbench takes the first one listed. Rusticl only where the distribution has no Intel package, and marked;
- ARM boards -> the driver there (Mesa's Rusticl).

AMD's ROCm OpenCL can hang a card it does not support until a restart (BC-250, gfx1013: Geekbench's OpenCL test,
"GPU Recovery Failed"; github.com/ublue-os/bazzite/issues/6343), so it is never tried to find out. The card is read
from the kernel instead (/sys/class/kfd: nothing of ROCm runs) and:
- every AMD card on AMD's supported list, and none of them hung here before -> ROCm (its own speed);
- any other AMD card -> Mesa's OpenCL (Rusticl) only; ROCm is never loaded. Rusticl is slower where ROCm works
  (about 2/3 on Strix Halo, phoronix.com/review/rocm-10-opencl-rusticl), so its results carry their own version
  ("7 (Rusticl)") and the library does not compare them with ROCm's;
An old list errs on the safe side: a card newer than it gets Rusticl until the list knows it. A card that hung here
is remembered in settings.json and never gets ROCm again. settings.json "opencl_driver": "rocm" or "rusticl"
overrides the choice (a card that works on ROCm but is not listed).
Read-only Fedora (Bazzite): Rusticl is installed in the app's distrobox and the test runs inside it.
"""

import os
import re
import shutil
import subprocess
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import List, Optional, Tuple

# AMD's supported cards by gfx target, with the first ROCm version whose list, as read, has them (rocm.docs.amd.com:
# compatibility matrix 7.1.0; "ROCm on Radeon and Ryzen" 7.2.1; matrix 10.2.0, read 2026-12-27). Look at it at each
# release. The distributions carry their own version (Ubuntu 26.04 7.1.0, Fedora 45 7.2.2), so it is read here.
ROCM_OK = {**dict.fromkeys(("gfx950", "gfx942", "gfx90a", "gfx908", "gfx1201", "gfx1200", "gfx1101", "gfx1100",
                            "gfx1030"), (0,)),
           **dict.fromkeys(("gfx1150", "gfx1151"), (7, 2, 1)),
           **dict.fromkeys(("gfx1102", "gfx1103", "gfx1152", "gfx1153"), (10, 2))}
KFD_NODES = "/sys/class/kfd/kfd/topology/nodes"
DRM = "/sys/class/drm"
ICD_DIRS = ("/etc/OpenCL/vendors", "/usr/share/OpenCL/vendors")
NAMES = {"rusticl": "Mesa Rusticl", "rocm": "AMD ROCm", "intel": "Intel's own", "nvidia": "NVIDIA's own"}
# Mesa's OpenCL (Rusticl) by distribution family (Fedora 45 on the GEEKOM, 2026-11-19: only the ICD loader was there)
MESA_PACKAGES = {"fedora": "mesa-libOpenCL", "debian": "mesa-opencl-icd", "arch": "opencl-mesa",
                 "suse": "Mesa-libRusticlOpenCL"}
# Intel's own (packages.fedoraproject.org, archlinux.org, packages.debian.org, packages.ubuntu.com, 2026-12-25). Debian
# and Ubuntu keep the cards before Xe in "-legacy"; Debian 13 has neither. openSUSE's name was not confirmed
INTEL_PACKAGES = {"fedora": ("intel-opencl",), "arch": ("intel-compute-runtime",),
                  "debian": ("intel-opencl-icd", "intel-opencl-icd-legacy")}
# AMD's ROCm OpenCL (same sites, 2026-12-25; Ubuntu 26.04 has it in its own archive), for the cards on AMD's list
ROCM_PACKAGES = {"fedora": ("rocm-opencl",), "arch": ("rocm-opencl-runtime",), "debian": ("rocm-opencl-icd",)}
HUNG_KEY = "rocm_hung_gfx"          # settings.json: {gfx: date it hung here}
CHOICE_KEY = "opencl_driver"        # settings.json: "auto" (default), "rocm", "rusticl"
RUSTICL_LIB = "libRusticlOpenCL.so.1"
# the box: the driver file by name (OCL_ICD_FILENAMES); OCL_ICD_VENDORS is a folder for the Khronos loader
# (Fedora 45 box, 2026-12-15: "Failed to open path .../rusticl.icd", no OpenCL device)


def gfx_name(version: int) -> str:
    """ROCm's gfx_target_version (100103) as its gfx name (gfx1013)."""
    return f"gfx{version // 10000}{(version // 100) % 100:x}{version % 100:x}"


def amd_targets(nodes: str = KFD_NODES) -> List[str]:
    """The gfx names of the AMD cards the kernel lists (CPU nodes have 0)."""
    found = []
    for props in sorted(Path(nodes).glob("*/properties")):
        try:
            for line in props.read_text().splitlines():
                key, _, value = line.partition(" ")
                if key == "gfx_target_version" and value.strip().isdigit() and int(value):
                    found.append(gfx_name(int(value)))
        except OSError:
            continue
    return sorted(set(found))


def icd_files(dirs=ICD_DIRS) -> List[Path]:
    return [f for d in dirs if Path(d).is_dir() for f in sorted(Path(d).glob("*.icd"))]


def card_maker(drm: str = DRM, nvidia: str = "/proc/driver/nvidia") -> Optional[str]:
    """"nvidia" (its own driver is loaded), "amd", "intel" or None (ARM boards, WSL): the card the test is for.
    shortcut: an Intel Arc card beside an AMD processor's graphics counts as AMD; read the cards' memory when one is met."""
    if os.path.exists(nvidia):
        return "nvidia"
    found = set()
    for f in Path(drm).glob("card*/device/vendor"):
        try:
            found.add(f.read_text().strip().lower())
        except OSError:
            continue
    return "amd" if "0x1002" in found else "intel" if "0x8086" in found else None


@lru_cache(maxsize=None)
def in_apt(package: str) -> bool:
    """Debian and Ubuntu: does this release have the package? One name apt does not know fails the whole install."""
    try:
        return subprocess.run(["apt-cache", "show", package], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _ask(command: List[str]) -> str:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=30,
                              env={**os.environ, "LC_ALL": "C"}).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def nvidia_version(path: str = "/sys/module/nvidia/version") -> Optional[str]:
    try:
        return Path(path).read_text().strip() or None
    except OSError:
        return None


def nvidia_packages(family: Optional[str], version: Optional[str], ask=_ask) -> List[str]:
    """NVIDIA's OpenCL package, only in the version of the driver that runs (its libraries work with no other):
    Arch opencl-nvidia, Debian nvidia-opencl-icd, Ubuntu libnvidia-compute-<branch>, RPM Fusion ...-cuda-libs
    (archlinux.org, packages.debian.org, apt on Ubuntu 26.04, RPM Fusion's spec file, 2026-12-25)."""
    if not version:
        return []
    fits = lambda label, text: re.search(rf"^\s*{label}\s*:\s*(?:\d+:)?{re.escape(version)}(?![\d.])", text, re.M)
    if family == "arch":
        return ["opencl-nvidia"] if fits("Version", ask(["pacman", "-Si", "opencl-nvidia"])) else []
    if family == "debian":
        return [p for p in ("nvidia-opencl-icd", f"libnvidia-compute-{version.split('.')[0]}")
                if fits("Candidate", ask(["apt-cache", "policy", p]))][:1]
    if family == "fedora" and ask(["rpm", "-q", "--qf", "%{version}", "xorg-x11-drv-nvidia"]).strip() == version:
        return [f"xorg-x11-drv-nvidia-cuda-libs-{version}"]
    return []


@lru_cache(maxsize=None)
def _nvidia_here(family: Optional[str]) -> tuple:
    return tuple(nvidia_packages(family, nvidia_version()))


def rocm_version(family: Optional[str], ask=_ask) -> tuple:
    """The version of the distribution's ROCm OpenCL, installed or offered: (7, 1, 0); () when it cannot be read.
    shortcut: AMD's own repository beside the distribution's is not looked at; Advanced can still choose ROCm."""
    name = ROCM_PACKAGES.get(family or "", ("",))[0]
    asks = {"debian": (["apt-cache", "policy", name],),
            "arch": (["pacman", "-Q", name], ["pacman", "-Si", name]),
            "fedora": (["rpm", "-q", "--qf", "Version: %{version}", name],
                       ["dnf", "-q", "-C", "repoquery", "--qf", "Version: %{version}", name])}
    found = {"debian": r"^\s*(?:Installed|Candidate): (?:\d+:)?(\d+(?:\.\d+)+)",
             "arch": rf"^(?:{re.escape(name)}|Version\s*:) (?:\d+:)?(\d+(?:\.\d+)+)",
             "fedora": r"^Version: (\d+(?:\.\d+)+)"}
    for command in asks.get(family or "", ()):
        m = re.search(found[family], ask(command), re.M)
        if m:
            return tuple(int(n) for n in m.group(1).split("."))
    return ()


@lru_cache(maxsize=None)
def _rocm_here() -> tuple:
    from app.install.plans import this_host
    return rocm_version(this_host().family)


def _chosen_for_amd() -> str:
    from app.paths import get_data_dir, load_settings
    return decide(load_settings(get_data_dir())[0], amd_targets())[0]


def packages(family: Optional[str], maker=None, boxed: Optional[bool] = None, has=in_apt,
             amd=_chosen_for_amd, nvidia=_nvidia_here) -> List[str]:
    """The packages that give this PC's card its OpenCL driver; [] when the app knows none."""
    family = family or ""
    mesa = [MESA_PACKAGES[family]] if family in MESA_PACKAGES else []
    maker = card_maker() if maker is None else maker
    if maker == "nvidia":
        return list(nvidia(family))
    own = INTEL_PACKAGES if maker == "intel" else ROCM_PACKAGES if maker == "amd" and amd() == "rocm" else {}
    if not own:
        return mesa
    if boxed is None:
        from app.install import distrobox
        boxed = family == "fedora" and distrobox.immutable()
    if boxed:                           # the box holds Mesa's only (these systems ship the makers' themselves)
        return mesa
    return [p for p in own.get(family, ()) if family != "debian" or has(p)] or mesa


def decide(settings: dict, targets: List[str], version=_rocm_here) -> Tuple[str, str]:
    """("rocm" | "rusticl" | "system", why) for these AMD cards."""
    if not targets:
        return "system", ""
    forced = settings.get(CHOICE_KEY)
    if forced in ("rocm", "rusticl"):
        return forced, f"set in settings.json ({CHOICE_KEY})"
    hung = settings.get(HUNG_KEY) or {}
    for t in targets:
        if t in hung:
            return "rusticl", f"ROCm's OpenCL hung this card ({t}) here on {hung[t]}"
    unlisted = [t for t in targets if t not in ROCM_OK]
    if unlisted:
        return "rusticl", f"{', '.join(unlisted)} is not on AMD's ROCm supported list"
    first = max(ROCM_OK[t] for t in targets)
    if first > (0,) and version() < first:
        needs = ", ".join(t for t in targets if ROCM_OK[t] == first)
        has = ".".join(map(str, version()))
        return "rusticl", (f"AMD lists {needs} from ROCm {'.'.join(map(str, first))}; this system has "
                           f"{has or 'a version the app could not read'}")
    return "rocm", "on AMD's ROCm supported list"


class Plan:
    """How an OpenCL test runs here: env to add, a prefix (the distrobox), or why it cannot."""

    def __init__(self, driver: str, why: str, env: Optional[dict] = None, prefix: Optional[List[str]] = None,
                 blocked: Optional[str] = None):
        self.driver, self.why, self.env, self.prefix, self.blocked = driver, why, env or {}, prefix or [], blocked

    @property
    def version_tag(self) -> str:
        return " (Rusticl)" if self.driver == "rusticl" else ""


def box_has_rusticl(lib_dir: Optional[Path] = None) -> bool:
    """Installed in the box: its libraries are copied out to ~/.local/lib/detailsbench (app/install/distrobox.py)."""
    from app.install import distrobox
    return ((lib_dir or distrobox.LIB_DIR) / RUSTICL_LIB).exists()


def vendors_dir(icds: List[Path], keep, data_dir: Path) -> Path:
    """A folder with only the wanted .icd files, for OCL_ICD_VENDORS (the others' drivers are never loaded)."""
    folder = data_dir / "opencl_vendors"
    folder.mkdir(parents=True, exist_ok=True)
    wanted = {f.name: f.read_bytes() for f in icds if keep(f.name)}
    if {f.name: f.read_bytes() for f in folder.glob("*.icd")} == wanted:
        return folder                   # asked again during a run: its files stay in place
    for old in folder.glob("*.icd"):
        old.unlink()
    for name, data in wanted.items():
        (folder / name).write_bytes(data)
    return folder


def plan(settings: Optional[dict] = None, targets=None, icds=None, data_dir: Optional[Path] = None,
         immutable=None, in_box=box_has_rusticl, which=shutil.which, maker=None, family=None,
         wanted=packages, unseen: bool = False) -> Plan:
    """`unseen`: the maker's own driver is there but does not list this card (one it does not cover)."""
    if settings is None or data_dir is None:
        from app.paths import get_data_dir, load_settings
        data_dir = data_dir or get_data_dir()
        settings = settings if settings is not None else load_settings(data_dir)[0]
    if maker is None:
        maker = card_maker() if targets is None else "amd" if targets else None
    targets = amd_targets() if targets is None else targets
    icds = icd_files() if icds is None else icds
    rusticl = any("rusticl" in f.name for f in icds)
    if maker in ("nvidia", "intel") and not unseen and any(maker in f.name for f in icds):
        folder = vendors_dir(icds, lambda n: maker in n, data_dir)
        return Plan(maker, "the card's own driver", env={"OCL_ICD_VENDORS": str(folder)})
    if family is None:
        from app.install.plans import this_host
        family = this_host().family
    if maker == "nvidia":
        own = wanted(family)
        return Plan(maker, "", blocked="NVIDIA's own OpenCL driver is not installed: " + (
            f"the Install button installs {own[0]}" if own else "this system has no package that matches the running "
            "NVIDIA driver; update the system, restart, then check again"))
    if maker == "intel":
        own = [p for p in wanted(family) if p in INTEL_PACKAGES.get(family or "", ())]
        if own and not unseen:
            return Plan("intel", "", blocked=f"Intel's own OpenCL driver is not installed: the Install button installs "
                                             f"{own[0]}")
        why = ("Intel's own driver does not list this card" if unseen else
               "this distribution has no package of Intel's own driver")
        if rusticl:
            folder = vendors_dir(icds, lambda n: "rusticl" in n, data_dir)
            return Plan("rusticl", why, env={"OCL_ICD_VENDORS": str(folder), "RUSTICL_ENABLE": "iris"})
        return _boxed_rusticl(why, "iris", immutable, in_box, which) or Plan(
            "rusticl", why, blocked="no OpenCL driver for this Intel card is installed: the Install button installs one")
    driver, why = decide(settings, targets)
    if driver == "system":
        return Plan(driver, why)
    has_rocm = any("amdocl" in f.name for f in icds)
    if driver == "rocm" and settings.get(CHOICE_KEY) != "rocm" and (unseen or not has_rocm):
        own = [p for p in wanted(family) if p in ROCM_PACKAGES.get(family or "", ())]
        if own and not unseen:
            return Plan(driver, why, blocked=f"AMD's ROCm OpenCL driver is not installed: the Install button installs "
                                             f"{own[0]}")
        driver, why = "rusticl", ("AMD's ROCm does not list this card" if unseen else
                                  "this distribution has no package of AMD's ROCm")
    if driver == "rocm":
        if not has_rocm:
            return Plan(driver, why, blocked="AMD's ROCm OpenCL driver is not installed")
        folder = vendors_dir(icds, lambda n: "amdocl" in n, data_dir)    # the card once, through ROCm
        return Plan(driver, why, env={"OCL_ICD_VENDORS": str(folder)})
    if rusticl:
        folder = vendors_dir(icds, lambda n: "rusticl" in n, data_dir)
        return Plan(driver, why, env={"OCL_ICD_VENDORS": str(folder), "RUSTICL_ENABLE": "radeonsi"})
    return _boxed_rusticl(why, "radeonsi", immutable, in_box, which) or Plan(driver, why, blocked=f"ROCm's OpenCL is not used on this card ({why}); Mesa's OpenCL (Rusticl) is "
                                     "not installed: the Install button installs it")


def _boxed_rusticl(why: str, enable: str, immutable, in_box, which) -> Optional[Plan]:
    """Read-only Fedora with Mesa's OpenCL in the app's distrobox: the test runs there."""
    from app.install import distrobox
    if immutable is None:
        immutable = distrobox.immutable()
    if immutable and in_box() and which("distrobox"):
        return Plan("rusticl", why, prefix=[which("distrobox"), "enter", distrobox.BOX, "--", "env", "-u",
                                            "LD_LIBRARY_PATH", f"RUSTICL_ENABLE={enable}",
                                            f"OCL_ICD_FILENAMES={RUSTICL_LIB}"])
    return None


def ready(**kw) -> bool:
    """An OpenCL driver this PC's tests can use (the Install button installs one when not)."""
    p = plan(**kw)
    if p.driver == "system":
        return bool(icd_files() if kw.get("icds") is None else kw["icds"])
    return p.blocked is None


def remember_hang(data_dir: Optional[Path] = None, targets=None, today: Optional[str] = None) -> List[str]:
    """ROCm's OpenCL hung a card here: it never gets ROCm again on this PC."""
    from app.paths import get_data_dir, load_settings, save_setting
    data_dir = data_dir or get_data_dir()
    targets = amd_targets() if targets is None else targets
    if not targets:
        return []
    hung = dict(load_settings(data_dir)[0].get(HUNG_KEY) or {})
    for t in targets:
        hung.setdefault(t, today or date.today().isoformat())
    save_setting(data_dir, HUNG_KEY, hung)
    return targets


TEST_HUNG_KEY = "opencl_test_hung"     # settings.json: {test id: {gfx: "date, driver"}}


def remember_test_hang(test_id: str, driver: str, data_dir: Optional[Path] = None, targets=None,
                       today: Optional[str] = None) -> List[str]:
    """One test hung the card on this driver (BC-250, Rusticl, 2026-12-15: Geekbench 7's Path Tracer page fault): that
    test is not run on this card again here; the other tests still are."""
    from app.paths import get_data_dir, load_settings, save_setting
    data_dir = data_dir or get_data_dir()
    targets = amd_targets() if targets is None else targets
    if not targets:
        return []
    hung = dict(load_settings(data_dir)[0].get(TEST_HUNG_KEY) or {})
    cards = dict(hung.get(test_id) or {})
    for t in targets:
        cards.setdefault(t, f"{today or date.today().isoformat()}, {driver}")
    hung[test_id] = cards
    save_setting(data_dir, TEST_HUNG_KEY, hung)
    return targets


def test_hung(test_id: str, settings: dict, targets: List[str]) -> Optional[str]:
    """Why this test is not run on these cards, or None."""
    cards = (settings.get(TEST_HUNG_KEY) or {}).get(test_id) or {}
    for t in targets:
        if t in cards:
            return (f"it hung this graphics card ({t}) here on {cards[t]}; it is not run on this card again "
                    f"(settings.json {TEST_HUNG_KEY})")
    return None


def stop_in_box(prefix: List[str], name: str, run=None) -> None:
    """A stopped test in the box: its program inside is ended too (ending `distrobox enter` does not reach it)."""
    run = run or subprocess.run
    pattern = f"[{name[0]}]{name[1:]}"         # never matches the shell that runs pkill itself
    try:
        run(prefix[:4] + ["pkill", "-f", pattern], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        pass
