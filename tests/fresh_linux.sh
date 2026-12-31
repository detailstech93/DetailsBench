#!/usr/bin/env bash
# A new Linux, as a user has it: install.sh twice, the window's libraries, the app's start, then the tests.
# Run by GitHub (.github/workflows/tests.yml) as root in a clean container, the project read-only in /src:
#   docker run --rm -v "$PWD:/src:ro" ubuntu:26.04 bash /src/tests/fresh_linux.sh
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
    # only what a container lacks and an installed system has: sudo and a user. The rest is install.sh's work
    if command -v apt-get >/dev/null; then apt-get update -q && apt-get install -yq sudo
    elif command -v dnf >/dev/null; then dnf install -yq sudo util-linux
    else pacman -Syu --noconfirm --needed sudo; fi
    useradd -m tester
    echo "tester ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/tester
    cp -r /src /home/tester/source
    chown -R tester: /home/tester/source
    exec runuser -u tester -- env HOME=/home/tester USER=tester bash /home/tester/source/tests/fresh_linux.sh
fi

cd "$HOME"
export PCBM_REPO="file://$HOME/source" PYTHONUNBUFFERED=1
grep PRETTY_NAME /etc/os-release
bash source/install.sh --no-start
bash source/install.sh --no-start           # again, as an update
test -f .local/share/applications/detailsbench.desktop

cd detailsbench
.venv/bin/python -c "import sys, PySide6; print(sys.version, PySide6.__version__)"
# what a window needs and a run without a screen would not miss
platforms="$(.venv/bin/python -c 'import PySide6, pathlib; print(pathlib.Path(PySide6.__file__).parent / "Qt/plugins/platforms")')"
ls "$platforms"/libqxcb.so "$platforms"/libqwayland*.so
missing="$(ldd "$platforms"/libqxcb.so "$platforms"/libqwayland*.so | grep "not found" || true)"
[ -z "$missing" ] || { echo "install.sh leaves out libraries of the window:"; echo "$missing"; exit 1; }

# the app stays open until it is stopped (124); it ends by itself with 0 also after an error
export QT_QPA_PLATFORM=offscreen
code=0
timeout 40 "$HOME/.local/bin/detailsbench" || code=$?
cat "$HOME"/.local/share/PCBenchmarkManager/logs/detailsbench.log || true
[ "$code" -eq 124 ] || { echo "The app did not stay open (exit code $code)."; exit 1; }
grep -q "Window shown" "$HOME/.local/share/PCBenchmarkManager/logs/detailsbench.log"

.venv/bin/python -m pip install --only-binary :all: -r requirements-dev.txt
.venv/bin/python -X faulthandler -m pytest -v -p no:cacheprovider --capture=sys
