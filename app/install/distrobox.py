"""Installing a test's Linux packages on a read-only system (owner 2026-12-11: Bazzite, also Fedora Silverblue /
Kinoite, Aurora, Bluefin: rpm-ostree; `dnf install` does not work on them).

The way these systems recommend: a distrobox, a Fedora container of the same version that shares the user's home,
screen and graphics card (a container, not a virtual machine: the programs run on the same CPU and GPU at full
speed). The app makes its own box once (DetailsBench), installs the packages in it with dnf (passwordless inside
the box) and then, for each package:
- its programs (/usr/bin/...) get a small starter in ~/.local/bin (distrobox-export), so the app finds and runs them
  as if they were installed on the system;
- its libraries (.so files, e.g. ncurses 5 for PassMark, libatomic for LM Studio) are copied to
  ~/.local/lib/detailsbench, which the app adds to LD_LIBRARY_PATH for the programs it starts (scripts/main.py).
No password, nothing changed on the system; removing the box (distrobox rm detailsbench) removes it all but the
starters and the copied libraries.
"""

import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable, List, Optional, Tuple

BOX = "detailsbench"
OSTREE_FLAG = "/run/ostree-booted"
LIB_DIR = Path.home() / ".local" / "lib" / "detailsbench"
BIN_DIR = Path.home() / ".local" / "bin"
# one argument per package (a name, or a downloaded .rpm file); /usr/bin programs exported, libraries copied
EXPORT = ('mkdir -p "$HOME/.local/bin" "$HOME/.local/lib/detailsbench"; '
          'for p in "$@"; do case "$p" in *.rpm) l=$(rpm -qlp "$p");; *) l=$(rpm -ql "$p");; esac; '
          'for f in $l; do case "$f" in '
          '/usr/bin/*) distrobox-export --bin "$f" --export-path "$HOME/.local/bin" >/dev/null || exit 1;; '
          '/usr/lib64/*.so*|/usr/lib/*.so*) cp -P "$f" "$HOME/.local/lib/detailsbench/";; '
          'esac; done; done')


# the box's own graphics libraries: the toolbox image has no EGL / OpenGL loader, so glmark2 there said "Error loading
# EGL library" (owner 2026-12-14, BC-250). Installed in the box only, never exported or copied to the host.
GRAPHICS = ["mesa-libEGL", "mesa-libGL", "mesa-dri-drivers", "mesa-vulkan-drivers"]


def immutable(flag: str = OSTREE_FLAG) -> bool:
    """A read-only rpm-ostree system (Bazzite, Silverblue, Kinoite, Aurora, Bluefin)."""
    return os.path.exists(flag)


def image(os_release: Optional[dict] = None) -> str:
    """The Fedora toolbox image of the system's own Fedora version (Bazzite 44 -> fedora-toolbox:44)."""
    if os_release is None:
        from app.ui.frame_capture_panel import read_os_release
        os_release = read_os_release()
    version = str((os_release or {}).get("VERSION_ID") or "").strip()
    return f"registry.fedoraproject.org/fedora-toolbox:{version if version.isdigit() else 'latest'}"


def box_exists(run: Callable = subprocess.run, which: Callable = shutil.which) -> bool:
    engine = which("podman") or which("docker")
    if not engine:
        return False
    try:
        return run([engine, "container", "exists", BOX], capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def commands(packages: List[str], which: Callable[[str], Optional[str]] = shutil.which,
             exists: Callable[[], bool] = box_exists, os_release: Optional[dict] = None
             ) -> Tuple[List[List[str]], Optional[str]]:
    """(argv lists to run in order, None) or ([], why not)."""
    db = which("distrobox")
    if not db:
        return [], "this is a read-only system and distrobox is not installed"
    out = [] if exists() else [[db, "create", "--yes", "--name", BOX, "--image", image(os_release)]]
    out.append([db, "enter", BOX, "--", "sudo", "dnf", "install", "-y", *packages, *GRAPHICS])
    out.append([db, "enter", BOX, "--", "sh", "-c", EXPORT, "sh", *packages])
    return out, None


def library_path_with_ours(current: Optional[str], lib_dir: Path = LIB_DIR) -> Optional[str]:
    """LD_LIBRARY_PATH with the box's copied libraries first, when there are any; else unchanged."""
    if not lib_dir.is_dir():
        return current
    parts = [p for p in (current or "").split(os.pathsep) if p and p != str(lib_dir)]
    return os.pathsep.join([str(lib_dir)] + parts)
