"""Linux: one password for a whole line of installs (owner 2026-12-23, Raspberry Pi 5: every app asked at its turn),
and the Raspberry Pi's own readings. Nothing runs as root here."""

import hashlib
import json
import os
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest

from app.catalog import MISSING, TestEntry
from app.install import chrome_linux, one_password, winget
from app.telemetry import rapl_helper

real_checksums = chrome_linux.checksums
APT = ["/usr/bin/pkexec", "/usr/bin/apt-get"]


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


class Helper:
    """The root helper's app side: what it was asked to install."""

    def __init__(self, why=None):
        self.why, self.starts, self.ran, self.stops, self.files = why, 0, [], 0, None

    def start(self):
        self.starts += 1
        return self.why

    def run_root(self, rest):
        self.ran.append(rest)
        return subprocess.CompletedProcess(rest, 0, "", "")

    def give_up(self):
        pass

    def stop(self):
        self.stops += 1


@pytest.fixture
def helper(monkeypatch):
    fake = Helper()
    monkeypatch.setattr(one_password, "new_helper", lambda files=None: setattr(fake, "files", files) or fake)
    yield fake
    one_password.end()


def commands(family, package):
    names = [package] if isinstance(package, str) else list(package)
    return [APT + ["update"], APT + ["install", "-y"] + names], None


def entry(i):
    return TestEntry(id=i, name=i, group="x", mode="automatic", state=MISSING, state_reason="", compatible=True,
                     compatibility_reason="", verified=False)


def pi_line(monkeypatch):
    """glmark2, HandBrake (clip, then its package) and Chrome on a Raspberry Pi, as the owner pressed it."""
    from app.pro import handbrake
    from app.ui import frame_capture_panel, run_all
    monkeypatch.setattr(handbrake, "user_flathub", lambda arch=None: False)
    monkeypatch.setattr(handbrake, "cli_path", lambda *a, **k: None)
    fetched = []
    monkeypatch.setattr(chrome_linux, "prepare", lambda plan, **k: plan.get("fetch") and fetched.append(plan["package"]))
    monkeypatch.setattr(chrome_linux, "checksums", lambda plan: {plan["package"]: "ab"})
    chrome = {"kind": "linux", "family": "debian", "package": "/d/chrome.deb", "fetch": "chrome"}
    items = [run_all.Item(entry("glmark2"), {"kind": "linux", "family": "debian", "package": "glmark2-x11"}),
             run_all.Item(entry("handbrake"), {"kind": "zip", "then": "handbrake_cli", "folder": "clip"}),
             run_all.Item(entry("jetstream"), chrome)]
    items[0].commands, items[2].commands = commands("debian", "glmark2-x11")[0], commands("debian", "/d/chrome.deb")[0]
    flow = run_all.RunAllFlow.__new__(run_all.RunAllFlow)
    flow.stop_event, flow.state, flow.pending, flow.line_lock = threading.Event(), None, items, threading.Lock()
    flow.installed_ids, flow.linux_commands = [], commands
    flow.run_commands = frame_capture_panel.run_commands
    flow.install_zip = lambda item: winget.Outcome(True, "clip ready")
    # any prompt of its own is a failure of this test
    monkeypatch.setattr(subprocess, "run", lambda argv, **k: pytest.fail(f"asked again: {argv}"))
    return flow, items, fetched


def test_a_line_of_installs_asks_one_password_at_its_start(qapp, helper, monkeypatch):
    flow, items, fetched = pi_line(monkeypatch)
    lines = flow._install(items)
    assert helper.starts == 1 and helper.stops == 1 and not one_password.helping()
    assert helper.files == {"/d/chrome.deb": "ab"}
    assert helper.ran == [["/usr/bin/apt-get", "update"],
                          ["/usr/bin/apt-get", "install", "-y", "glmark2-x11", "handbrake-cli"],
                          ["/usr/bin/apt-get", "update"], ["/usr/bin/apt-get", "install", "-y", "/d/chrome.deb"]]
    assert "/d/chrome.deb installed." in lines and fetched == ["/d/chrome.deb"]


def test_a_password_not_given_is_not_asked_again_in_the_line(qapp, helper, monkeypatch):
    helper.why = rapl_helper.NOT_GIVEN
    flow, items, fetched = pi_line(monkeypatch)
    lines = flow._install(items)
    assert helper.starts == 1 and helper.ran == [] and fetched == []         # Chrome is not downloaded for nothing
    assert "clip ready" in lines and sum("password prompt declined" in line for line in lines) == 3
    assert not one_password.declined()                                      # the next line asks


def test_one_name_that_fails_does_not_stop_the_others(qapp, helper, monkeypatch):
    flow, items, _ = pi_line(monkeypatch)

    def run_root(rest):
        helper.ran.append(rest)
        return subprocess.CompletedProcess(rest, 100 if "handbrake-cli" in rest else 0, "", "E: no package")
    helper.run_root = run_root
    lines = flow._install(items)
    assert helper.starts == 1 and "glmark2-x11 installed." in lines and "/d/chrome.deb installed." in lines
    assert items[1].plan["then"] == "handbrake_cli"                         # tried again after its clip


def test_a_single_install_of_several_commands_asks_once(helper, monkeypatch):
    from app.ui.frame_capture_panel import run_commands
    asked = []
    monkeypatch.setattr(subprocess, "run", lambda argv, **k: asked.append(argv) or
                        subprocess.CompletedProcess(argv, 0, "", ""))
    assert run_commands(commands("debian", "glmark2")[0]) == "done"
    assert helper.starts == 1 and helper.stops == 1 and asked == [] and len(helper.ran) == 2
    assert run_commands([APT + ["install", "-y", "glmark2"]]) == "done"      # one command: its own prompt
    assert run_commands(commands("debian", "not-the-apps")[0]) == "done"     # nor a name the helper would refuse
    assert helper.starts == 1 and len(asked) == 3


def test_remote_modes_helper_covers_the_line(helper, monkeypatch):
    monkeypatch.setattr(rapl_helper, "_session", SimpleNamespace(allow=["glmark2"]))
    assert one_password.begin(commands("debian", "glmark2")[0]) is None and helper.starts == 0
    one_password.begin(commands("debian", "/d/chrome.deb")[0], {"/d/chrome.deb": "ab"})
    assert helper.starts == 1                                               # Chrome's file it cannot install
    one_password.end()
    assert one_password.begin([["distrobox", "enter"]]) is None and helper.starts == 1      # no root, no question


def test_sudo_where_there_is_no_pkexec_also_asks_once(monkeypatch):
    from app.install import linux_admin
    assert linux_admin.as_root(["/usr/bin/env", "SUDO_ASKPASS=/x", "/usr/bin/sudo", "-A", "apt-get", "update"]) == [
        "apt-get", "update"]
    assert linux_admin.as_root(["distrobox", "enter"]) is None
    monkeypatch.setattr(linux_admin, "admin_prefix", lambda which: (["env", "sudo", "-A"], None))
    monkeypatch.setattr(rapl_helper.os.path, "exists", lambda p: True)
    seen = []

    def popen(argv, **k):
        seen.append(argv)
        return SimpleNamespace(stdout=SimpleNamespace(readline=lambda: '{"ready": true}\n'))
    assert rapl_helper.RaplHelper(popen, lambda n: None, allow=["x"], files={"/a": "b"}).start() is None
    assert seen[0][:4] == ["env", "sudo", "-A", rapl_helper.PYTHON] and json.loads(seen[0][-2]) == {"/a": "b"}


def test_every_package_of_the_line_is_one_the_helper_may_install():
    assert {"handbrake-cli", "flatpak", "fr.handbrake.ghb", "mesa-opencl-icd"} <= rapl_helper.allowed_packages()


def test_chromes_checksum_comes_from_googles_list(tmp_path):
    index = (f"Package: google-chrome-stable\nVersion: 1\nFilename: pool/main/g/c.deb\nSize: 5\n"
             f"SHA256: {'a' * 64}\n").encode()

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def read(self, limit):
            return index
    plan = {"fetch": "chrome", "package": str(chrome_linux.package_path("debian", "arm64", tmp_path))}
    assert real_checksums(plan, lambda req, timeout: Response()) == {plan["package"]: "a" * 64}

    def offline(req, timeout):
        raise OSError("offline")
    assert real_checksums(plan, offline) == {}


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the helper's file copy is Linux only")
def test_the_helper_installs_only_a_file_with_the_checksum_it_was_started_with(tmp_path):
    good, bad, link = tmp_path / "good.deb", tmp_path / "bad.deb", tmp_path / "link.deb"
    good.write_bytes(b"chrome")
    bad.write_bytes(b"something else")
    link.symlink_to(good)
    sha = hashlib.sha256(b"chrome").hexdigest()
    ns, saved = {}, sys.argv
    sys.argv = ["-c", "[]", json.dumps({str(p): sha for p in (good, bad, link)})]
    try:
        exec(rapl_helper.CODE.split('print(json.dumps({"ready"')[0], ns)
    finally:
        sys.argv = saved
    out = tmp_path / "root"
    out.mkdir()
    copy = ns["own_copy"](str(good), str(out))
    assert copy == str(out / "good.deb") and (out / "good.deb").read_bytes() == b"chrome"
    assert ns["own_copy"](str(bad), str(out)) is None
    with pytest.raises(OSError):
        ns["own_copy"](str(link), str(out))
    apt = os.path.realpath("/usr/bin/apt-get")
    if os.path.exists(apt):
        assert ns["install_ok"](["/usr/bin/apt-get", "install", "-y", str(good)])
        assert not ns["install_ok"](["/usr/bin/apt-get", "install", "-y", "/tmp/other.deb"])


# ---- the Raspberry Pi's readings ------------------------------------------------------------------------------
HEAD = "queue\ttimestamp\tjobs\truntime\n"
PMIC = "  VDD_CORE_A current(7)=1.50000000A\n  VDD_CORE_V volt(15)=0.90000000V\n"      # as the owner's Pi 5 prints it


def pi_source(stats, out=PMIC, tool="/usr/bin/vcgencmd"):
    from app.telemetry.sources import RaspberryPiSource

    def read_text(path):
        if "card0" not in path:
            raise OSError("no such file")
        return stats[0] if len(stats) == 1 else stats.pop(0)
    return RaspberryPiSource(listdir=lambda p: ["card0", "card1", "renderD128"], read_text=read_text,
                             which=lambda n: tool, run=lambda argv, **k: subprocess.CompletedProcess(argv, 0, out, ""))


def test_raspberry_pi_gpu_load_is_the_busiest_queue_and_power_the_whole_chip():
    s = pi_source([HEAD + "bin\t0\t0\t0\n", HEAD + "bin\t1000\t1\t100\nrender\t1000\t1\t500\n",
                   HEAD + "bin\t2000\t2\t300\nrender\t2000\t2\t1250\n"])
    ok, what = s.available()
    assert ok and "GPU load" in what and "power" in what
    first = s.read()
    assert "gpu0_load" not in first and first["cpu_package_power"] == (pytest.approx(1.35), "W")
    assert s.read()["gpu0_load"] == (75.0, "%")


def test_other_computers_have_no_raspberry_pi_readings():
    assert pi_source(["another layout\n"], tool=None).available()[0] is False
    older = pi_source([HEAD + "bin\t1\t0\t0\n"], out="")                  # a Pi 4: the load, no power chip
    ok, what = older.available()
    assert ok and "power" not in what and "cpu_package_power" not in older.read()


def test_the_tiles_say_why_a_raspberry_pi_has_no_value():
    from app.ui.this_pc_page import live_texts, missing_notes
    result = SimpleNamespace(available={"Raspberry Pi": "GPU load, the whole chip's power as CPU package power"},
                             unavailable={"NVMe drives": "none"})
    tiles = {label: (value, note) for label, value, note in
             live_texts({"cpu_package_power": (1.35, "W"), "gpu0_load": (12.0, "%")}, missing_notes(result))}
    assert tiles["CPU power"] == ("1 W", "whole chip, with the GPU") and tiles["GPU load"][0] == "12 %"
    assert tiles["GPU power"] == ("—", "in the CPU power")
    assert tiles["GPU temperature"] == ("—", "same chip as the CPU") and tiles["VRAM in use"] == ("—", "uses the RAM")
    assert tiles["Drive temperature"] == ("—", "this drive reports none")


def test_the_tiles_say_why_intel_graphics_and_rootonly_power_have_no_value():
    """Owner 2026-12-24, GMKtec (Intel N150, Ubuntu): four tiles said "not read on this PC" for values its tests do
    read, or that its one chip does not have."""
    from app.telemetry.sources import IntelGpuSource
    from app.ui.this_pc_page import WITH_PASSWORD, missing_notes

    def refused(path):
        if path.endswith("/name"):
            return "uncore"
        raise PermissionError(path)
    dirs = {"/drm": ["card0"], "/rapl": ["intel-rapl:0:1"]}

    def source(pdev):
        src = IntelGpuSource(root="/drm", rapl_root="/rapl", listdir=lambda d: dirs[d], read_text=refused,
                             driver_of=lambda card: "i915", clients=dict)
        src.pdev_of = lambda card: pdev
        return src.available()[1]
    rapl = {"RAPL": "RAPL energy counters are readable by root only on this kernel (CVE-2020-8694 fix)"}
    notes = missing_notes(SimpleNamespace(available={"Intel graphics": source("0000:00:02.0")}, unavailable=rapl))
    assert notes["CPU power"] == notes["GPU power"] == WITH_PASSWORD
    assert notes["GPU temperature"] == "same chip as the CPU" and notes["VRAM in use"] == "uses the RAM"
    card = missing_notes(SimpleNamespace(available={"Intel graphics": source("0000:03:00.0")}, unavailable={}))
    assert "GPU temperature" not in card and "VRAM in use" not in card and "CPU power" not in card


# ---- the installs' password also reads the run that follows (owner 2026-12-24) ----------------------------------
def test_a_locked_helper_installs_nothing_any_more():
    """Its real root code, without root: after "lock" the names it was started with are refused."""
    ns = {}
    code = rapl_helper.CODE
    assert "allow.clear()" in code and "files.clear()" in code
    saved = sys.argv
    sys.argv = ["-c", json.dumps(["fio"]), "{}"]
    try:
        exec(code.split('print(json.dumps({"ready"')[0], ns)
    finally:
        sys.argv = saved
    apt = os.path.realpath("/usr/bin/apt-get")
    if os.path.exists(apt):
        assert ns["install_ok"](["/usr/bin/apt-get", "install", "-y", "fio"])
    ns["allow"].clear()
    assert not ns["install_ok"](["/usr/bin/apt-get", "install", "-y", "fio"])


def test_the_installs_helper_stays_for_the_run_only_when_one_follows(helper, monkeypatch):
    monkeypatch.setattr(rapl_helper, "_session", None)
    monkeypatch.setattr(rapl_helper, "needed", lambda: True)
    locked = []
    helper.lock_down = lambda: locked.append(1) or True
    one_password.begin(commands("debian", "glmark2")[0])
    one_password.end(run_follows=True)
    assert rapl_helper.current() is helper and locked and helper.stops == 0 and not one_password.helping()
    rapl_helper.end()
    assert helper.stops == 1 and rapl_helper.current() is None
    one_password.begin(commands("debian", "glmark2")[0])
    helper.lock_down = lambda: False                    # not locked: it never stays
    one_password.end(run_follows=True)
    assert helper.stops == 2 and rapl_helper.current() is None
    one_password.begin(commands("debian", "glmark2")[0])
    one_password.end()                                  # no run follows
    assert helper.stops == 3


# ---- This PC > Read power: the password before any test (owner 2026-12-24) --------------------------------------
class Reader:
    def __init__(self, allow=(), why=None):
        self.allow, self.why, self.stopped, self.starts = set(allow), why, False, 0

    def start(self):
        self.starts += 1
        return self.why

    def lock_down(self):
        self.allow = set()
        return True

    def stop(self):
        self.stopped = True


@pytest.fixture
def readers(monkeypatch):
    made = []
    monkeypatch.setattr(rapl_helper, "_session", None)
    monkeypatch.setattr(rapl_helper, "_kept", False)
    monkeypatch.setattr(rapl_helper, "_held", False)
    monkeypatch.setattr(rapl_helper, "_older", [])
    monkeypatch.setattr(rapl_helper, "wanted", lambda: True)
    monkeypatch.setattr(rapl_helper, "allowed_packages", lambda: {"mangohud"})
    monkeypatch.setattr(rapl_helper, "RaplHelper", lambda allow=(), files=None: made.append(Reader(allow)) or made[-1])
    return made


def test_the_power_reader_stays_past_each_run_until_the_app_closes(readers):
    assert rapl_helper.hold() is None
    rapl_helper.end()                                       # a run is over
    assert rapl_helper.hold() is None and len(readers) == 1  # nothing asks again
    assert rapl_helper.current() is readers[0] and not readers[0].stopped
    rapl_helper.end(force=True)
    assert readers[0].stopped and rapl_helper.current() is None


def test_remote_mode_gets_its_own_helper_and_leaves_only_a_reader(readers):
    rapl_helper.hold()
    assert rapl_helper.keep(True) is None
    assert len(readers) == 2 and rapl_helper.current().allow == {"mangohud"} and not readers[0].stopped
    rapl_helper.keep(False)
    assert rapl_helper.current() is readers[1] and not readers[1].allow     # it may install nothing any more
    rapl_helper.end(force=True)
    assert readers[0].stopped and readers[1].stopped


def test_a_reader_that_ended_by_itself_is_asked_for_again(readers):
    rapl_helper.hold()
    readers[0].proc = SimpleNamespace(poll=lambda: 1)
    assert rapl_helper.current() is None
    assert rapl_helper.hold() is None and len(readers) == 2


def test_this_pc_offers_read_power_only_where_root_alone_reads_it(qapp, monkeypatch):
    from app.ui.this_pc_page import ThisPcPage
    unavailable = {"RAPL": "RAPL energy counters are readable by root only on this kernel"}
    made, busy, answers = [], [False], [rapl_helper.NOT_GIVEN, None]

    class Sampler:
        def __init__(self):
            self.result = SimpleNamespace(samples=[], available={}, unavailable=dict(unavailable))

        def start(self):
            return self

        def stop(self, timeout=None):
            pass
    page = ThisPcPage({}, sampler_factory=lambda interval: made.append(Sampler()) or made[-1], busy=lambda: busy[0],
                      in_background=lambda work: work())
    monkeypatch.setattr(rapl_helper, "hold", lambda: answers.pop(0))
    page.tick()
    assert not page.power_btn.isHidden()
    page.power_btn.click()                                  # the password window was closed
    assert "not given" in page.live_note.text() and not page.power_btn.isHidden() and page.power_btn.isEnabled()
    page.power_btn.click()
    unavailable.clear()
    page.tick()
    assert page.power_btn.isHidden() and len(made) == 2     # a new sampler, that reads it
    unavailable["RAPL"] = "no RAPL package energy counters"
    page.stop_live()
    page.tick()
    assert page.power_btn.isHidden()                        # nothing a password would open


def test_the_password_window_shows_words_not_code(monkeypatch):
    """Owner, 2027-01-02 (CachyOS, KDE): the window said "python3 -I -c import hashlib ... flush=True) [] {}".
    polkit shows a command's first 38 and last 37 characters (pkexec.c, cmdline_short)."""
    from app.telemetry import rapl_helper as rh
    monkeypatch.setattr(rh.os.path, "exists", lambda p: True)
    for allow, words in (((), rh.READS), (("fio",), rh.INSTALLS)):
        seen = []

        def popen(argv, **kw):
            seen.extend(argv)
            raise OSError("not run here")
        rh.RaplHelper(popen=popen, which=lambda n: "/usr/bin/" + n, allow=allow).start()
        line = " ".join(seen[1:])
        assert line[:38] == "/usr/bin/python3 -I -c # DetailsBench\n" and line[-37:] == words
