"""Linux: which OpenCL driver a test uses on an AMD card (owner 2026-12-15, BC-250).

AMD's ROCm OpenCL can hang a card it does not support until a restart (BC-250, gfx1013: Geekbench's OpenCL test,
"GPU Recovery Failed"; github.com/ublue-os/bazzite/issues/6343), so it is never tried to find out. The card is read
from the kernel instead (/sys/class/kfd: nothing of ROCm runs) and:
- every AMD card on AMD's supported list, and none of them hung here before -> ROCm (its own speed);
- any other AMD card -> Mesa's OpenCL (Rusticl) only; ROCm is never loaded. Rusticl is slower where ROCm works
  (about 2/3 on Strix Halo, phoronix.com/review/rocm-10-opencl-rusticl), so its results carry their own version
  ("7 (Rusticl)") and the library does not compare them with ROCm's;
- no AMD card (NVIDIA, Intel, ARM) -> nothing changes.
An old list errs on the safe side: a card newer than it gets Rusticl until the list knows it. A card that hung here
is remembered in settings.json and never gets ROCm again. settings.json "opencl_driver": "rocm" or "rusticl"
overrides the choice (a card that works on ROCm but is not listed).
Read-only Fedora (Bazzite): Rusticl is installed in the app's distrobox and the test runs inside it.
"""

import os
import shutil
from datetime import date
from pathlib import Path
from typing import List, Optional, Tuple

# AMD's supported list (rocm.docs.amd.com system requirements, ROCm 7.14, read 2026-12-15) by gfx target, plus
# gfx1151 (Ryzen AI Max, "ROCm on Radeon and Ryzen"). Update at each release.
ROCM_OK = {"gfx950", "gfx942", "gfx90a", "gfx908", "gfx1201", "gfx1200", "gfx1101", "gfx1100", "gfx1030",
           "gfx1151"}
KFD_NODES = "/sys/class/kfd/kfd/topology/nodes"
ICD_DIRS = ("/etc/OpenCL/vendors", "/usr/share/OpenCL/vendors")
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


def decide(settings: dict, targets: List[str]) -> Tuple[str, str]:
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
    for old in folder.glob("*.icd"):
        old.unlink()
    for f in icds:
        if keep(f.name):
            shutil.copyfile(f, folder / f.name)
    return folder


def plan(settings: Optional[dict] = None, targets=None, icds=None, data_dir: Optional[Path] = None,
         immutable=None, in_box=box_has_rusticl, which=shutil.which) -> Plan:
    if settings is None or data_dir is None:
        from app.paths import get_data_dir, load_settings
        data_dir = data_dir or get_data_dir()
        settings = settings if settings is not None else load_settings(data_dir)[0]
    targets = amd_targets() if targets is None else targets
    icds = icd_files() if icds is None else icds
    driver, why = decide(settings, targets)
    if driver == "system":
        return Plan(driver, why)
    rusticl = any("rusticl" in f.name for f in icds)
    if driver == "rocm":
        if not any("amdocl" in f.name for f in icds):
            return Plan(driver, why, blocked="AMD's ROCm OpenCL driver is not installed")
        folder = vendors_dir(icds, lambda n: "rusticl" not in n, data_dir)    # the card once, through ROCm
        return Plan(driver, why, env={"OCL_ICD_VENDORS": str(folder)})
    if rusticl:
        folder = vendors_dir(icds, lambda n: "amdocl" not in n, data_dir)
        return Plan(driver, why, env={"OCL_ICD_VENDORS": str(folder), "RUSTICL_ENABLE": "radeonsi"})
    if immutable is None:
        from app.install import distrobox
        immutable = distrobox.immutable()
    if immutable and in_box() and which("distrobox"):
        from app.install import distrobox
        return Plan(driver, why, prefix=[which("distrobox"), "enter", distrobox.BOX, "--", "env", "-u",
                                         "LD_LIBRARY_PATH", "RUSTICL_ENABLE=radeonsi", f"OCL_ICD_FILENAMES={RUSTICL_LIB}"])
    return Plan(driver, why, blocked=f"ROCm's OpenCL is not used on this card ({why}); Mesa's OpenCL (Rusticl) is "
                                     "not installed: the Install button installs it")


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
    import subprocess
    run = run or subprocess.run
    pattern = f"[{name[0]}]{name[1:]}"         # never matches the shell that runs pkill itself
    try:
        run(prefix[:4] + ["pkill", "-f", pattern], capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        pass
