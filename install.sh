#!/usr/bin/env bash
# DetailsBench: install or update on Linux with one command.
#
#   curl -fsSL https://raw.githubusercontent.com/detailstech93/DetailsBench/master/install.sh | bash
#
# or, from a copy of the project:  bash install.sh
#
# What it does (nothing else):
#   1. installs the system packages the app needs (git, Python, the Qt window libraries) with the distribution's
#      package manager: apt (Debian/Ubuntu), dnf (Fedora), pacman (Arch), zypper (openSUSE). It asks for your
#      password once (sudo). On a read-only system (Bazzite, Fedora Silverblue/Kinoite, Aurora, Bluefin: rpm-ostree)
#      nothing is installed on the system: it already has Python and the window libraries; git comes from Homebrew
#      when it is missing, and the tests that need a package are installed later in a distrobox by the app.
#   2. downloads the app into ~/detailsbench (PCBM_DIR=... for another folder), or updates it there.
#   3. makes its own Python environment (.venv in that folder) and installs the Python libraries in it. When the
#      system is too old for them (Python under 3.11; ARM with glibc under 2.39: Ubuntu 22.04, Debian 12), it downloads
#      a Python (on ARM with Qt, from conda-forge) into .python in that folder first, checks its SHA-256 and uses it for
#      the app only; the system's own Python stays as it is.
#   4. adds "DetailsBench" to the applications menu and the command detailsbench, then starts it
#      (--no-start: do not start it).
# It changes no system setting. Remove everything: delete the folder, ~/.local/bin/detailsbench and
# ~/.local/share/applications/detailsbench.desktop.
#
# Everything is in main(), so a download cut halfway runs nothing.

main() {
    set -euo pipefail
    local repo="${PCBM_REPO:-https://github.com/detailstech93/DetailsBench.git}"
    local dir="${PCBM_DIR:-$HOME/detailsbench}"
    local start=1
    for arg in "$@"; do
        case "$arg" in
            --no-start) start=0 ;;
            -h|--help) sed -n '2,20p' "$0" 2>/dev/null || true; return 0 ;;
            *) echo "Unknown option: $arg" >&2; return 2 ;;
        esac
    done

    say() { printf '\n\033[1;32m==> %s\033[0m\n' "$*"; }
    fail() { printf '\n\033[1;31mError: %s\033[0m\n' "$*" >&2; exit 1; }

    [ "$(uname -s)" = "Linux" ] || fail "this installer is for Linux. On Windows see the README."
    [ "$(id -u)" -ne 0 ] || fail "run it as your own user, not as root (it asks for the password when needed)."

    # ---- 1. system packages ------------------------------------------------------------------------------------
    local id="" like=""
    if [ -r /etc/os-release ]; then
        # shellcheck disable=SC1091
        id="$(. /etc/os-release && echo "${ID:-}")"
        like="$(. /etc/os-release && echo "${ID_LIKE:-}")"
    fi
    local family=""
    for name in $id $like; do
        case "$name" in
            debian|ubuntu) family=apt; break ;;
            fedora|rhel|centos) family=dnf; break ;;
            arch) family=pacman; break ;;
            opensuse*|suse|sles) family=zypper; break ;;
        esac
    done
    if [ -e /run/ostree-booted ]; then
        say "System: ${id:-unknown} ($(uname -m)), read-only (rpm-ostree): nothing is installed on the system"
        family=ostree
        if ! command -v git >/dev/null; then
            local brew
            brew="$(command -v brew || true)"
            [ -n "$brew" ] || [ ! -x /home/linuxbrew/.linuxbrew/bin/brew ] || brew=/home/linuxbrew/.linuxbrew/bin/brew
            [ -n "$brew" ] || fail "git is missing and Homebrew was not found: install git (brew install git), then run this again."
            say "Installing git with Homebrew (no password)"
            "$brew" install git
            export PATH="$(dirname "$brew"):$PATH"
        fi
    else
        say "System: ${id:-unknown} ($(uname -m)); package manager: ${family:-none found}"
    fi
    case "$family" in
        ostree) ;;
        apt)
            sudo apt-get update
            sudo apt-get install -y git python3 python3-venv python3-pip \
                libgl1 libegl1 libglib2.0-bin libfontconfig1 libdbus-1-3 libxkbcommon0 libxkbcommon-x11-0 libxcb-cursor0 \
                libxcb-icccm4 libxcb-image0 libxcb-keysyms1 libxcb-randr0 libxcb-render-util0 libxcb-shape0 \
                libxcb-xinerama0 libxcb-xkb1 libwayland-cursor0 ;;
        dnf)
            sudo dnf install -y git python3 python3-pip mesa-libGL mesa-libEGL fontconfig dbus-libs \
                libxkbcommon libxkbcommon-x11 xcb-util-cursor xcb-util-wm xcb-util-image xcb-util-keysyms \
                xcb-util-renderutil libwayland-cursor ;;
        pacman)
            sudo pacman -S --needed --noconfirm git python python-pip mesa fontconfig dbus libxkbcommon \
                libxkbcommon-x11 xcb-util-cursor xcb-util-wm xcb-util-image xcb-util-keysyms xcb-util-renderutil ;;
        zypper)
            sudo zypper --non-interactive install git python3 python3-pip Mesa-libGL1 Mesa-libEGL1 fontconfig \
                libdbus-1-3 libxkbcommon0 libxkbcommon-x11-0 libxcb-cursor0 libxcb-icccm4 libxcb-image0 \
                libxcb-keysyms1 libxcb-render-util0 libwayland-cursor0 ;;
        *)
            echo "Unknown distribution: install git, Python 3.11+ (with venv and pip) and the Qt 6 xcb libraries"
            echo "yourself, then run this again. Going on with what is there."
            ;;
    esac

    command -v git >/dev/null || fail "git is missing."
    command -v python3 >/dev/null || fail "python3 is missing."

    # ---- 2. the app ---------------------------------------------------------------------------------------------
    if [ -d "$dir/.git" ]; then
        say "Updating the app in $dir"
        git -C "$dir" pull --ff-only || fail "could not update $dir (changed files in it?). Nothing was removed."
    elif [ -e "$dir" ] && [ -n "$(ls -A "$dir" 2>/dev/null)" ]; then
        fail "$dir exists and is not this app: set PCBM_DIR to another folder."
    else
        say "Downloading the app into $dir"
        git clone --depth 1 "$repo" "$dir" || fail "could not download $repo."
    fi

    # ---- 3. Python environment -------------------------------------------------------------------------------------
    local python=python3 share="" qt="" new_enough='import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'
    if [ "$(uname -m)" = aarch64 ] && ! python3 -c 'import os, sys
glibc = tuple(int(n) for n in os.confstr("CS_GNU_LIBC_VERSION").split()[1].split(".")[:2])
sys.exit(0 if glibc >= (2, 39) and sys.version_info >= (3, 12) else 1)'; then
        # Python 3.11 and today's Qt from conda-forge (why: requirements.in), one folder per list
        qt="$dir/.python/qt-$(sha256sum "$dir/requirements-old-arm.txt" | cut -c1-12)"
        python="$qt/bin/python3.11"
        share=--system-site-packages
        if ! "$python" -c "import PySide6.QtWidgets" 2>/dev/null; then
            say "This ARM system is too old for the usual Qt: downloading Python and Qt for the app only (270 MB; 1.2 GB in $dir/.python)"
            local tmp
            tmp="$(mktemp -d)"
            curl -fsSL --retry 3 -o "$tmp/micromamba" \
                "https://github.com/mamba-org/micromamba-releases/releases/download/2.10.0-0/micromamba-linux-aarch64" \
                || fail "could not download micromamba. Run this again to retry."
            echo "5a4b89f59e08f077d2110b791b803ee0984478e2768fe3274d9300ee6bff603d  $tmp/micromamba" | sha256sum -c --quiet - \
                || fail "the downloaded micromamba is not the expected file; it was not used."
            chmod +x "$tmp/micromamba"
            rm -rf "$qt"
            "$tmp/micromamba" create -y -q --no-rc -r "$dir/.python/cache" -p "$qt" -f "$dir/requirements-old-arm.txt" \
                || fail "could not install Python and Qt. Run this again to retry."
            rm -rf "$tmp" "$dir/.python/cache"
        fi
    elif ! python3 -c "$new_enough"; then
        # python-build-standalone (the builds uv uses): needs only glibc 2.17; the version is renewed with the libraries
        local py=3.11.18 build=20261215 sum=""
        case "$(uname -m)" in
            x86_64) sum=5f30d27b1b62ad31d6a229d8da25a8d331fecde5ee64f8aef0ed53be0dadd0a3 ;;
            *) fail "Python 3.11 or newer is needed; this one is $(python3 -V 2>&1)." ;;
        esac
        python="$dir/.python/$py-$build/python/bin/python3.11"
        if [ ! -x "$python" ]; then
            say "This system has $(python3 -V 2>&1): downloading Python $py for the app only (28 MB, in $dir/.python)"
            local tmp name="cpython-$py+$build-$(uname -m)-unknown-linux-gnu-install_only_stripped.tar.gz"
            tmp="$(mktemp -d)"
            curl -fsSL --retry 3 -o "$tmp/python.tar.gz" \
                "https://github.com/astral-sh/python-build-standalone/releases/download/$build/${name/+/%2B}" \
                || fail "could not download Python $py. Run this again to retry."
            echo "$sum  $tmp/python.tar.gz" | sha256sum -c --quiet - || fail "the downloaded Python is not the expected file; it was not used."
            mkdir -p "$dir/.python/$py-$build"
            tar -xzf "$tmp/python.tar.gz" -C "$dir/.python/$py-$build"
            rm -r "$tmp"
        fi
    fi

    say "Installing the Python libraries (in $dir/.venv, nothing system-wide)"
    # none yet, or one of a Python older than the libraries need: made (anew; it holds only those libraries)
    # or, on an old ARM system, one that does not stand on the Qt above
    if [ ! -x "$dir/.venv/bin/python" ] || "$dir/.venv/bin/python" -c 'import sys; sys.exit(0 if sys.version_info < (3, 11) else 1)' \
            || { [ -n "$qt" ] && [[ "$(readlink -f "$dir/.venv/bin/python")" != "$(readlink -f "$qt")"/* ]]; }; then
        "$python" -m venv --clear $share "$dir/.venv"
    fi
    if [ -n "$qt" ]; then                      # the Qt of an earlier list: 1.2 GB no longer used
        find "$dir/.python" -mindepth 1 -maxdepth 1 -name 'qt-*' ! -name "${qt##*/}" -exec rm -rf {} +
    fi
    # the system's Python moved on (Fedora 44 -> 45: 3.14 -> 3.15, owner 2026-12-12): the old .venv lost its libraries
    # and its pip; it is moved to the new Python in place (nothing deleted) and pip comes back from Python itself
    "$dir/.venv/bin/python" -m pip -V >/dev/null 2>&1 || { "$python" -m venv --upgrade $share "$dir/.venv" && "$dir/.venv/bin/python" -m ensurepip -q; }
    "$dir/.venv/bin/python" -m pip install --upgrade pip
    "$dir/.venv/bin/python" -m pip install -r "$dir/requirements.txt"
    # an update cut off, or Qt's own to 6.12.1, left it without this file
    "$dir/.venv/bin/python" -c "from PySide6 import __version__" 2>/dev/null \
        || "$dir/.venv/bin/python" -m pip install --force-reinstall --no-deps -r "$dir/requirements.txt"

    # ---- 4. menu entry and command -------------------------------------------------------------------------------
    mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications"
    cat > "$HOME/.local/bin/detailsbench" <<EOF
#!/usr/bin/env bash
export PATH="\$HOME/.local/bin:\$PATH:/home/linuxbrew/.linuxbrew/bin"     # distrobox starters; Homebrew git (Bazzite)
# after a system update that changed Python (Fedora 45: 3.14 -> 3.15) the app's libraries are put back first
if ! "$dir/.venv/bin/python" -c "from PySide6 import __version__; import psutil" 2>/dev/null; then
    command -v notify-send >/dev/null && notify-send "DetailsBench" "Reinstalling the app's libraries: Python changed with a system update, or files are missing (a few minutes)"
    "$dir/.venv/bin/python" -m pip -V >/dev/null 2>&1 || { "$python" -m venv --upgrade $share "$dir/.venv" && "$dir/.venv/bin/python" -m ensurepip -q; }
    "$dir/.venv/bin/python" -m pip install -q --force-reinstall --no-deps -r "$dir/requirements.txt"
fi
exec "$dir/.venv/bin/python" "$dir/scripts/main.py" "\$@"
EOF
    chmod +x "$HOME/.local/bin/detailsbench"
    cat > "$HOME/.local/share/applications/detailsbench.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=DetailsBench
Comment=Find, install, run and record PC benchmarks
Exec=$HOME/.local/bin/detailsbench
Terminal=false
Categories=System;Utility;
EOF

    say "Done. Start it from the applications menu or with: detailsbench"
    case ":$PATH:" in
        *":$HOME/.local/bin:"*) ;;
        *) echo "(~/.local/bin is not on your PATH yet: open a new terminal, or run $HOME/.local/bin/detailsbench)" ;;
    esac
    if [ "$start" -eq 1 ]; then
        if [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; then
            say "Starting DetailsBench"
            nohup "$HOME/.local/bin/detailsbench" >/dev/null 2>&1 &
        else
            echo "No desktop session here (no DISPLAY): start it later from a desktop."
        fi
    fi
}

main "$@"
