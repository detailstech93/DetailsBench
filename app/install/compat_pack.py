"""Microsoft's OpenCL, OpenGL and Vulkan Compatibility Pack, for Geekbench's Vulkan tests on Windows ARM.

Many Windows ARM graphics drivers bring Direct3D 12 only: the Radxa Dragon Q8B's pack does, and Radxa's guide names this
pack for OpenCL and Vulkan (docs.radxa.com/en/dragon/q8b/other-system/windows-11, read 2026-12-28). It runs them through
Direct3D 12. It is free, from the Microsoft Store (9NQPSL29BFFF; the Store's catalog, 2026-12-28: package
Microsoft.D3DMappingLayers, own ARM64 build, 136 MB). Beside a card's own OpenCL driver it comes last (Microsoft's DirectX
blog), so it is installed only where Geekbench lists no card for Vulkan. Its OpenCL is of no use to Geekbench, which turned
it off in 6.3.0 (app/pro/geekbench.py NO_OPENCL).
"""

import subprocess
from typing import Callable

STORE_ID = "9NQPSL29BFFF"
PACKAGE = "Microsoft.D3DMappingLayers_"
NAME = "Microsoft's OpenCL, OpenGL and Vulkan Compatibility Pack"
PACKAGES_KEY = (r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository"
                r"\Packages")
BY_HAND = ("Open the Microsoft Store, search for \"OpenCL, OpenGL, and Vulkan Compatibility Pack\" (by Microsoft), "
           "press Get, then Refresh")
TEXT = (f"If the graphics driver has no Vulkan of its own, {NAME} comes too (136 MB, free, from the Microsoft "
        "Store). Yes also accepts the Store's terms; winget tells the Store this PC's region.")


def packages() -> list:
    """The full names of the Store packages of this Windows user (reads the registry only)."""
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PACKAGES_KEY) as key:
        return [winreg.EnumKey(key, n) for n in range(winreg.QueryInfoKey(key)[0])]


def present(names: Callable[[], list] = packages) -> bool:
    try:
        return any(n.startswith(PACKAGE) for n in names())
    except (ImportError, OSError):
        return False


def install(run: Callable = subprocess.run, there: Callable[[], bool] = present):
    """(ok, one sentence) after winget installed it from the Store. The owner said yes to TEXT first."""
    from app.install.winget import INSTALL_TIMEOUT_SECONDS, NO_WINDOW
    if there():
        return True, f"{NAME} is installed."
    try:
        done = run(["winget", "install", "--id", STORE_ID, "--source", "msstore", "--accept-package-agreements",
                    "--accept-source-agreements", "--disable-interactivity"], capture_output=True, text=True,
                   encoding="utf-8", errors="replace", timeout=INSTALL_TIMEOUT_SECONDS, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, f"{NAME} was not installed ({type(e).__name__}). {BY_HAND}."
    if there():
        return True, f"{NAME} is installed."
    last = ([ln.strip() for ln in (done.stdout or "").splitlines() if ln.strip()] or [""])[-1]
    return False, f"{NAME} was not installed (winget code {done.returncode}: {last[:200]}). {BY_HAND}."
