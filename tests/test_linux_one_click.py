"""Linux one-click installs: Google Chrome for the web tests (checked against Google's own index) and LM Studio
(its official install.sh) for the AI models. Nothing is downloaded or run here: openers and runs are fakes."""

import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QApplication

from app import catalog
from app.ai import lmstudio, lmstudio_linux
from app.catalog import MISSING, TestEntry
from app.install import chrome_linux, plans, winget
from app.install.plans import Host

LINUX = Host("linux", "x64", "debian")
SHA = "8fbd2ae69cdf7ee98b7513c3396a7b5e06f974f8625fdd590df3091dd0c3e9de"
INDEX = f"""Package: google-chrome-beta
Version: 157.0.8103.6-1
Filename: pool/main/g/google-chrome-beta/google-chrome-beta_157.0.8103.6-1_amd64.deb
Size: 146776016
SHA256: 07591ef850d1d07ef11fefe7615adb8461a7fe13234c51652452ffa4de8901ec

Package: google-chrome-stable
Version: 155.0.8059.84-1
Depends: ca-certificates, fonts-liberation,
 wget
Filename: pool/main/g/google-chrome-stable/google-chrome-stable_155.0.8059.84-1_amd64.deb
Size: 144080360
SHA256: {SHA}
Description: The web browser from Google
"""


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication(sys.argv)


class Response:
    def __init__(self, body: bytes, url: str):
        self.body, self.url = body, url

    def read(self, n=-1):
        return self.body if n < 0 else self.body[:n]

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


# Chrome

def test_google_index_gives_the_stable_package_and_bad_entries_are_refused():
    entry = chrome_linux.parse_index(INDEX)
    assert entry == {"version": "155.0.8059.84-1", "size": 144080360, "sha256": SHA,
                     "filename": "pool/main/g/google-chrome-stable/google-chrome-stable_155.0.8059.84-1_amd64.deb"}
    assert chrome_linux.parse_index(INDEX.replace("pool/main/g/google-chrome-stable", "../x")) is None
    assert chrome_linux.parse_index(INDEX.replace(SHA, "abc")) is None
    assert chrome_linux.parse_index("Package: other\n") is None


def test_chrome_is_downloaded_from_google_with_the_index_size_and_checksum(tmp_path, monkeypatch):
    from app.frames import provision
    seen = {}
    monkeypatch.setattr(provision, "download_verified", lambda url, dest, size, sha, opener, **kw:
                        seen.update(url=url, dest=dest, size=size, sha=sha) or None)
    deb = tmp_path / "downloads" / "chrome.deb"
    opener = lambda req, timeout: Response(INDEX.encode(), req.full_url)
    assert chrome_linux.fetch(deb, opener=opener) is None
    assert seen["url"] == chrome_linux.SERVER + "pool/main/g/google-chrome-stable/google-chrome-stable_155.0.8059.84-1_amd64.deb"
    assert seen["size"] == 144080360 and seen["sha"] == SHA and seen["dest"] == deb
    assert "could not be read" in chrome_linux.fetch(deb, opener=lambda req, timeout: (_ for _ in ()).throw(OSError("offline")))
    assert "no google-chrome-stable" in chrome_linux.fetch(deb, opener=lambda r, timeout: Response(b"", r.full_url))


def test_the_web_tests_offer_google_chrome_on_debian_and_fedora_x64_and_arm64(tmp_path, monkeypatch):
    plan = plans.plan_for("speedometer", host=LINUX)
    assert plan["kind"] == "linux" and plan["fetch"] == "chrome" and plan["package"].endswith("_amd64.deb")
    assert plans.plan_for("jetstream", host=LINUX) == plan
    assert plans.plan_for("speedometer", host=Host("linux", "arm64", "debian"))["package"].endswith("_arm64.deb")
    # owner, 2026-11-19: Fedora's own Chromium was 30% behind Google Chrome on Speedometer
    fedora = plans.plan_for("speedometer", host=Host("linux", "x64", "fedora"))
    assert fedora["family"] == "fedora" and fedora["fetch"] == "chrome" and fedora["package"].endswith(".x86_64.rpm")
    assert plans.plan_for("speedometer", host=Host("linux", "arm64", "fedora"))["package"].endswith(".aarch64.rpm")
    arch = Host("linux", "x64", "arch")                     # Google's .deb, unpacked by the app
    monkeypatch.setattr(chrome_linux, "sandbox_ok", lambda: True)
    got = plans.plan_for("speedometer", host=arch)
    assert got["fetch"] == "chrome" and got["family"] == "arch" and got["package"].endswith("_amd64.deb")
    monkeypatch.setattr(chrome_linux, "sandbox_ok", lambda: False)      # its sandbox cannot work: Arch's own Chromium
    assert plans.plan_for("speedometer", host=arch) == {"kind": "linux", "family": "arch", "package": "chromium"}
    for family in ("fedora", "arch"):
        host = Host("linux", "x64", family)
        assert plans.plan_for("glmark2", host=host)["package"] == "glmark2"
        assert plans.plan_for("vkmark", host=host)["package"] == "vkmark"
    assert plans.plan_for("speedometer", host=Host("linux", "x64", "suse")) is None
    for arch in ("x64", "arm64"):            # owner, 2027-01-02: Google Chrome on Windows too, never Edge
        for test in ("speedometer", "jetstream"):
            win = plans.plan_for(test, host=Host("windows", arch))
            assert (win["kind"], win["winget"], win["hosts"]) == ("winget", "Google.Chrome", ["dl.google.com"])
    assert "dnf install -y" in chrome_linux.question(Path(fedora["package"]))
    assert "apt-get install -y" in chrome_linux.question(Path(plan["package"]))
    called = []
    assert chrome_linux.prepare({"kind": "linux", "package": "vkmark"}, fetch_fn=lambda *a, **k: called.append(1)) is None
    assert chrome_linux.prepare(plan, fetch_fn=lambda deb, progress: f"got {deb.name}") == f"got {Path(plan['package']).name}"
    assert called == []


def _deb(path, files):
    """A small .deb: {name: (bytes, mode)} in its data.tar.xz."""
    import io
    import tarfile
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:xz") as t:
        for name, (body, mode) in files.items():
            m = tarfile.TarInfo(name)
            m.size, m.mode = len(body), mode
            t.addfile(m, io.BytesIO(body))
        link = tarfile.TarInfo("./usr/bin/google-chrome-stable")
        link.type, link.linkname = tarfile.SYMTYPE, "/opt/google/chrome/google-chrome"
        t.addfile(link)
    out = b"!<arch>\n"
    for name, body in ((b"debian-binary", b"2.0\n"), (b"control.tar.xz", b"odd"), (b"data.tar.xz", data.getvalue())):
        out += name.ljust(48) + str(len(body)).encode().ljust(10) + b"`\n" + body + b"\n" * (len(body) % 2)
    path.write_bytes(out)
    return path


def test_arch_gets_google_chrome_in_the_apps_own_folder(tmp_path, monkeypatch):
    """GEEKOM on CachyOS, 2027-01-02: Chrome was 37% above Arch's Chromium on Speedometer."""
    from app.ui import install_flow
    from app.web import cdp
    monkeypatch.setattr(chrome_linux, "tools_root", lambda data_dir=None: tmp_path / "tools")
    monkeypatch.setattr(chrome_linux, "sandbox_ok", lambda: True)
    plan = plans.plan_for("speedometer", host=Host("linux", "x64", "arch"))

    def fetch(deb, progress=None):
        deb.parent.mkdir(parents=True, exist_ok=True)
        _deb(deb, {"./opt/google/chrome/google-chrome": (b"#!/bin/sh", 0o755), "./etc/cron.daily/x": (b"no", 0o755),
                   "./opt/google/chrome/chrome-sandbox": (b"x", 0o4755)})
    assert chrome_linux.prepare(plan, fetch_fn=fetch) is None
    chrome_linux.cleanup(plan)
    own = tmp_path / "tools" / "google-chrome"
    assert sorted(p.name for p in own.iterdir()) == ["chrome-sandbox", "google-chrome"]     # only Chrome's own folder
    assert not (own / "chrome-sandbox").stat().st_mode & 0o4000 and not Path(plan["package"]).exists()
    only = lambda name: lambda n: "/usr/bin/" + n if n == name else None
    assert cdp.find_browser("linux", {}, which=only("chromium")) == str(own / "google-chrome")
    assert cdp.find_browser("linux", {}, which=only("google-chrome")) == "/usr/bin/google-chrome"
    # only the missing libraries come from pacman; with none missing nothing runs as root and nobody is asked
    which = lambda n: "/usr/bin/" + n if n in ("pacman", "pkexec") else None
    monkeypatch.setattr(chrome_linux, "arch_missing", lambda: ["nss"])
    commands, why = plans.linux_commands("arch", plan["package"], which)
    assert why is None and commands[0][-2:] == ["--needed", "nss"] and "chrome" not in " ".join(commands[0])
    monkeypatch.setattr(chrome_linux, "arch_missing", lambda: [])
    assert plans.linux_commands("arch", plan["package"], which) == ([], None)
    assert install_flow.linux_needs_no_prompt(plan)
    asked = install_flow.linux_question("Speedometer 3.1", plan, [])
    assert "app's own folder" in asked and "password" not in asked and "Commands" not in asked


def test_a_broken_chrome_package_leaves_nothing(tmp_path):
    bad = tmp_path / "x.deb"
    bad.write_bytes(b"<html>")
    assert "could not be unpacked" in chrome_linux.unpack(bad, tmp_path / "google-chrome")
    _deb(bad, {"./opt/google/chrome/../../../../out": (b"x", 0o644), "./opt/google/chrome/google-chrome": (b"x", 0o755)})
    assert "unsafe path" in chrome_linux.unpack(bad, tmp_path / "google-chrome")
    assert [p.name for p in tmp_path.iterdir()] == ["x.deb"]


def test_what_chrome_needs_on_arch(tmp_path):
    from types import SimpleNamespace
    run = lambda *a, **k: SimpleNamespace(stdout="nss\nlibxss\n")
    assert chrome_linux.arch_missing(run) == ["libxss", "nss"]
    assert chrome_linux.sandbox_ok(tmp_path)                        # a kernel without these switches
    (tmp_path / "kernel").mkdir()
    (tmp_path / "kernel" / "unprivileged_userns_clone").write_text("0\n")          # linux-hardened
    assert not chrome_linux.sandbox_ok(tmp_path)


RPM_SHA = "996e7bea59498a03bd987dec61d5dbcc56e7f86360f22f8ff791a3c969405629"
PRIMARY = f"""<?xml version="1.0" encoding="UTF-8"?>
<metadata xmlns="http://linux.duke.edu/metadata/common" xmlns:rpm="http://linux.duke.edu/metadata/rpm" packages="2">
<package type="rpm"><name>google-chrome-beta</name><arch>x86_64</arch><version epoch="0" ver="159.0" rel="1"/>
  <checksum type="sha256" pkgid="YES">{"1" * 64}</checksum><size package="150000000"/>
  <location href="google-chrome-beta-159.0-1.x86_64.rpm"/></package>
<package type="rpm"><name>google-chrome-stable</name><arch>x86_64</arch>
  <version epoch="0" ver="158.0.8127.36" rel="1"/><checksum type="sha256" pkgid="YES">{RPM_SHA}</checksum>
  <size package="155802639" installed="480586363" archive="0"/>
  <location href="google-chrome-stable-158.0.8127.36-1.x86_64.rpm"/></package>
</metadata>"""


def _repomd(packed: bytes) -> str:
    import hashlib
    return ('<?xml version="1.0" encoding="UTF-8"?><repomd xmlns="http://linux.duke.edu/metadata/repo">'
            f'<data type="primary"><checksum type="sha256">{hashlib.sha256(packed).hexdigest()}</checksum>'
            '<location href="repodata/primary.xml.gz"/></data></repomd>')


def test_google_rpm_list_gives_the_stable_package_and_bad_entries_are_refused():
    entry = chrome_linux.parse_primary(PRIMARY)
    assert entry == {"version": "158.0.8127.36-1", "size": 155802639, "sha256": RPM_SHA,
                     "filename": "google-chrome-stable-158.0.8127.36-1.x86_64.rpm"}
    assert chrome_linux.parse_primary(PRIMARY.replace('href="google-chrome-stable', 'href="../x')) is None
    assert chrome_linux.parse_primary(PRIMARY.replace(RPM_SHA, "abc")) is None
    assert chrome_linux.parse_primary('<!DOCTYPE x [<!ENTITY a "b">]>' + PRIMARY.split("?>", 1)[1]) is None
    assert chrome_linux.parse_repomd(_repomd(b"x"))["href"] == "repodata/primary.xml.gz"
    assert chrome_linux.parse_repomd(_repomd(b"x").replace("repodata/primary", "../primary")) is None


def test_fedora_chrome_is_downloaded_from_googles_rpm_list(tmp_path, monkeypatch):
    import gzip
    from app.frames import provision
    seen = {}
    monkeypatch.setattr(provision, "download_verified", lambda url, dest, size, sha, opener, **kw:
                        seen.update(url=url, size=size, sha=sha) or None)
    packed = gzip.compress(PRIMARY.encode())
    folder = chrome_linux.RPM_SERVER + "x86_64/"
    files = {folder + "repodata/repomd.xml": _repomd(packed).encode(), folder + "repodata/primary.xml.gz": packed}
    rpm = chrome_linux.package_path("fedora", "x64", tmp_path)
    assert chrome_linux.fetch(rpm, opener=lambda req, timeout: Response(files[req.full_url], req.full_url)) is None
    assert seen == {"url": folder + "google-chrome-stable-158.0.8127.36-1.x86_64.rpm", "size": 155802639,
                    "sha": RPM_SHA}
    files[folder + "repodata/primary.xml.gz"] = gzip.compress(b"<metadata/>")      # not what repomd.xml says
    assert "did not match" in chrome_linux.fetch(rpm, opener=lambda req, timeout: Response(files[req.full_url], req.full_url))


def test_a_web_test_without_a_browser_is_not_installed_rather_than_broken():
    from app.web.benchmarks import SPEEDOMETER, WebBenchmarkWorkload
    w = WebBenchmarkWorkload(SPEEDOMETER, finder=lambda: None)
    entry = catalog.workload_entries([w], {"os_family": "linux", "native_arch": "x64"})[0]
    assert entry.state == MISSING


# LM Studio

def test_libatomic_is_found_in_the_linker_cache():
    have = lambda *a, **k: SimpleNamespace(stdout="\tlibatomic.so.1 (libc6,x86-64) => /lib/x86_64-linux-gnu/libatomic.so.1\n")
    none = lambda *a, **k: SimpleNamespace(stdout="\tlibc.so.6 (libc6,x86-64) => /lib/libc.so.6\n")
    assert not lmstudio_linux.libatomic_missing(have) and lmstudio_linux.libatomic_missing(none)


def test_lmstudio_runs_its_own_install_script_without_changing_the_shell_profile(tmp_path):
    unpack = []             # where the script unpacks: the app's folder on the drive, not /tmp (Pi, 2026-12-23)
    script = b"#!/bin/sh\nARTIFACT_DOWNLOAD_URL=\"llmster.lmstudio.ai/download\"\n"
    opener = lambda req, timeout: Response(script, lmstudio_linux.SCRIPT_URL)
    ran = []

    def run(command, **kw):
        ran.append(command)
        assert Path(command[1]).read_bytes() == script and kw["timeout"] == lmstudio_linux.TIMEOUT
        unpack.append(Path(kw["env"]["TMPDIR"]))
        (unpack[-1] / "input.tar.gz").write_bytes(b"left behind")
        return subprocess.CompletedProcess(command, 0, "Installing llmster...\n", "")
    out = lmstudio_linux.install(opener=opener, run=run, data_dir=tmp_path, lms=lambda: Path("/home/o/.lmstudio/bin/lms"),
                                 windows=False)
    assert out.ok and "/home/o/.lmstudio/bin/lms" in out.message.replace("\\", "/")
    assert ran[0][0] == "sh" and ran[0][2] == "--no-modify-path"
    assert not Path(ran[0][1]).exists()                     # the script is not kept
    assert tmp_path in unpack[0].parents and not unpack[0].exists()
    bad = lmstudio_linux.install(windows=False, opener=lambda req, timeout: Response(b"<html>", lmstudio_linux.SCRIPT_URL),
                                 run=run, data_dir=tmp_path, lms=lambda: None)
    assert not bad.ok and "not LM Studio's install script" in bad.message
    failed = lmstudio_linux.install(windows=False, opener=opener, data_dir=tmp_path, lms=lambda: None, run=lambda c, **kw:
                                    subprocess.CompletedProcess(c, 1, "", "ERROR: Missing required dependency\n"))
    assert not failed.ok and "Missing required dependency" in failed.message


def test_lms_is_found_where_lmstudio_points_its_home(tmp_path):
    home = tmp_path / "home"
    other = tmp_path / "elsewhere"
    (other / "bin").mkdir(parents=True)
    (other / "bin" / "lms").write_bytes(b"")
    home.mkdir()
    assert lmstudio.lms_path({"HOME": str(home)}) is None
    (home / ".lmstudio-home-pointer").write_text(str(other) + "\n", encoding="utf-8")
    assert lmstudio.lms_path({"HOME": str(home)}) == other / "bin" / "lms"


class Window:
    def __init__(self, page):
        self.tests_page, self.scans = page, 0

    def start_scan(self):
        self.scans += 1


def test_the_models_offer_install_lmstudio_on_linux_and_it_installs_libatomic_first(qapp, tmp_path, monkeypatch):
    from app.ui import tests_page as tp
    from app.ui.install_flow import InstallFlow
    model = next(iter(__import__("app.ai.model_set", fromlist=["all_models"]).all_models()))
    page = tp.TestsPage(open_url=lambda url: None)
    page.host = LINUX
    monkeypatch.setattr(tp, "needs_lmstudio", lambda e, host=None, lms=None: True)
    e = TestEntry(id=model, name="model", group="ai", mode="automatic", state=MISSING, state_reason="",
                  compatible=True, compatibility_reason="", verified=False)
    page.set_entries([e])
    button = page.tree.itemWidget(page.items[model], 5)
    assert button.text() == "Install LM Studio"
    assert tp.lmstudio_one_click(LINUX) and tp.lmstudio_one_click(Host("windows", "arm64"))
    assert not tp.lmstudio_one_click(Host("windows", "x86")) and not tp.lmstudio_one_click(Host("darwin", "arm64"))
    asked, ran = [], []
    flow = InstallFlow(None, ask=lambda parent, title, text: asked.append(text) or True,
                       linux_commands=lambda family, package: ([["sudo", "-A", "apt-get", "install", "-y", package]], None),
                       run_commands=lambda commands: ran.append(commands) or "done", start_thread=lambda fn: fn())
    flow.window = Window(page)
    assert flow.start_lmstudio(missing=lambda: True, install=lambda: winget.Outcome(True, "LM Studio installed."))
    assert "libatomic1" in asked[0] and ran == [[["sudo", "-A", "apt-get", "install", "-y", "libatomic1"]]]
    assert flow.window.scans == 1 and flow.state.text.startswith("LM Studio installed.")


def test_a_models_install_installs_lmstudio_first_then_the_model(qapp, monkeypatch):
    # Radxa board, 2026-10-21: the model's Install only said "lms was not found in ~/.lmstudio/bin"
    from app.ai import lmstudio_linux, model_set
    from app.ui import tests_page as tp
    from app.ui.install_flow import InstallFlow
    model = next(iter(model_set.all_models()))
    page = tp.TestsPage(open_url=lambda url: None)
    page.host = LINUX
    have = []
    monkeypatch.setattr(tp, "needs_lmstudio", lambda e, host=None, lms=None: not have)
    monkeypatch.setattr(lmstudio_linux, "libatomic_missing", lambda: False)
    monkeypatch.setattr(lmstudio_linux, "install", lambda: have.append(1) or winget.Outcome(True, "LM Studio installed."))
    got = []
    monkeypatch.setattr(model_set, "install", lambda tid, progress=None, stop=None: got.append(tid) or
                        winget.Outcome(True, "ok"))
    e = TestEntry(id=model, name="model", group="ai", mode="automatic", state=MISSING, state_reason="",
                  compatible=True, compatibility_reason="", verified=False)
    asked = []
    flow = InstallFlow(None, ask=lambda parent, title, text: asked.append(text) or True, start_thread=lambda fn: fn())
    flow.window = Window(page)
    assert flow.start(e)
    assert "Install LM Studio" in asked[0] and len(asked) == 2 and got == [model] and have
    assert flow.window.scans == 1 and flow.after_lmstudio is None
    have.clear()                                    # from the phone: nothing is installed without the PC
    warned = []
    monkeypatch.setattr(flow, "_warn", warned.append)
    assert not flow.start(e, confirmed=True) and "at the PC" in warned[0] and not have


def test_lms_server_start_is_lmstudios_own_command(tmp_path):
    seen = []
    ok = lambda c, **kw: seen.append(c) or subprocess.CompletedProcess(c, 0, b"", b"")
    assert lmstudio.start_server(tmp_path / "lms", run=ok) is None and seen[0][1:] == ["server", "start"]
    bad = lambda c, **kw: subprocess.CompletedProcess(c, 1, b"", b"Error: port 1234 in use\n")
    assert lmstudio.start_server(tmp_path / "lms", run=bad) == "Error: port 1234 in use"


def test_fedora_and_arch_on_arm_get_the_same_packages():
    # owner, 2026-10-22: Fedora and Arch, x86 and ARM; Arch Linux ARM says ID=archarm, ID_LIKE=arch
    from app.frames.linux_install import distro_family
    assert distro_family({"ID": "archarm", "ID_LIKE": "arch"}) == "arch"
    assert distro_family({"ID": "fedora"}) == "fedora"
    for family in ("fedora", "arch"):
        for test_id in ("sevenzip_benchmark", "fio", "glmark2", "vkmark"):
            on_arm = plans.plan_for(test_id, host=Host("linux", "arm64", family))
            assert on_arm is not None and on_arm == plans.plan_for(test_id, host=Host("linux", "x64", family))
    assert plans.plan_for("sevenzip_benchmark", host=Host("linux", "arm64", "fedora"))["package"] == "7zip"


def test_windows_installs_lmstudio_with_its_own_powershell_script(tmp_path):
    # owner, 2026-10-22 (Windows ARM): the models only said "Get LM Studio first"
    script = b"$ARTIFACT_DOWNLOAD_URL = 'llmster.lmstudio.ai/download'\r\nfunction Install-Llmster {}\r\n"
    opener = lambda req, timeout: Response(script, lmstudio_linux.WINDOWS_SCRIPT_URL)
    ran = []

    def run(command, **kw):
        ran.append((command, kw["env"].get("LMS_NO_MODIFY_PATH")))
        assert Path(command[-1]).read_bytes() == script and command[-1].endswith(".ps1")
        return subprocess.CompletedProcess(command, 0, "Installing llmster...\n", "")
    out = lmstudio_linux.install(opener=opener, run=run, data_dir=tmp_path, lms=lambda: Path("C:/u/.lmstudio/bin/lms.exe"),
                                 windows=True)
    assert out.ok and ran[0][1] == "1"                      # PATH is left alone
    assert ran[0][0][:6] == ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File"]
    linux_script = Response(b"#!/bin/sh\nlmstudio.ai\n", lmstudio_linux.WINDOWS_SCRIPT_URL)
    assert not lmstudio_linux.install(opener=lambda req, timeout: linux_script, run=run, data_dir=tmp_path,
                                      lms=lambda: None, windows=True).ok


def test_windows_lmstudio_install_asks_no_libatomic(qapp):
    from app.ui import tests_page as tp
    from app.ui.install_flow import InstallFlow
    page = tp.TestsPage(open_url=lambda url: None)
    page.host = Host("windows", "arm64")
    asked = []
    flow = InstallFlow(None, ask=lambda parent, title, text: asked.append(text) or True,
                       run_commands=lambda commands: pytest.fail("no system package on Windows"),
                       start_thread=lambda fn: fn())
    flow.window = Window(page)
    assert flow.start_lmstudio(missing=lambda: True, install=lambda: winget.Outcome(True, "LM Studio installed."))
    assert "install.ps1" in asked[0] and "libatomic" not in asked[0] and "PATH is not changed" in asked[0]


def test_install_selected_installs_lmstudio_before_the_models(qapp, monkeypatch):
    # owner, 2026-10-22 (Windows ARM): "Select all not installed" should install everything, the AI models too
    from app.ai import lmstudio, lmstudio_linux, model_set
    from app.ui import run_all
    models = list(model_set.all_models())[:2]
    entries = [TestEntry(id=m, name=m, group="ai", mode="automatic", state=MISSING, state_reason="",
                         compatible=True, compatibility_reason="", verified=False) for m in models]
    win = Host("windows", "arm64")
    monkeypatch.setattr(run_all, "install_plan", lambda e, host=None: {"kind": "lmstudio", "test_id": e.id})
    items, _ = run_all.collect(entries, win, lms=lambda: None)
    assert [i.plan["kind"] for i in items] == ["lmstudio_app", "lmstudio", "lmstudio"] and items[0].plan["windows"]
    assert run_all.collect(entries, win, lms=lambda: "lms.exe")[0][0].plan["kind"] == "lmstudio"   # already there
    assert run_all.collect(entries, Host("windows", "x86"), lms=lambda: None)[0][0].plan["kind"] == "lmstudio"
    monkeypatch.setattr(lmstudio, "lms_path", lambda env=None: None)
    monkeypatch.setattr(model_set, "fit_warning", lambda tid: "")
    run_all.check_items(items)
    assert not any(i.problem for i in items) and "install.ps1" in items[0].line()
    done = []
    monkeypatch.setattr(lmstudio_linux, "install", lambda windows=None: done.append(("lmstudio", windows))
                        or winget.Outcome(True, "LM Studio installed."))
    monkeypatch.setattr(model_set, "install", lambda tid, progress=None, stop=None: done.append(tid)
                        or winget.Outcome(True, f"{tid} downloaded."))
    flow = run_all.RunAllFlow.__new__(run_all.RunAllFlow)
    flow.stop_event, flow.state, flow.pending, flow.line_lock = threading.Event(), None, items, threading.Lock()
    lines = run_all.RunAllFlow._install(flow, items)
    assert done == [("lmstudio", True)] + models and lines[0] == "LM Studio installed."


def test_the_install_line_asks_the_password_once_for_every_system_package(qapp):
    # owner, 2026-11-19 (Fedora): glmark2, vkmark, ncurses and Chromium each asked on their own; nobody answered,
    # and each waited 15 minutes and failed
    from app.ui import run_all

    def entry(i):
        return TestEntry(id=i, name=i, group="x", mode="automatic", state=MISSING, state_reason="", compatible=True,
                         compatibility_reason="", verified=False)

    def line():
        items = [run_all.Item(entry("glmark2"), {"kind": "linux", "family": "fedora", "package": "glmark2"}),
                 run_all.Item(entry("vkmark"), {"kind": "linux", "family": "fedora", "package": "vkmark"}),
                 run_all.Item(entry("passmark_cpu"), {"kind": "zip", "then": "ncurses5"}),
                 run_all.Item(entry("lmstudio"), {"kind": "lmstudio_app", "windows": False, "family": "fedora"}),
                 run_all.Item(entry("chrome"), {"kind": "linux", "family": "fedora", "package": "/tmp/c.rpm",
                                                "fetch": "chrome"})]
        items[0].commands = items[1].commands = items[3].commands = items[4].commands = [["pkexec", "dnf"]]
        return items

    asked, ran = [], []
    flow = run_all.RunAllFlow.__new__(run_all.RunAllFlow)
    flow.stop_event, flow.state = threading.Event(), None
    flow.linux_commands = lambda family, pkgs: (asked.append((family, pkgs)) or [["pkexec", "dnf", "install"] + pkgs],
                                                None)
    flow.run_commands = lambda commands: ran.append(commands) or "done"
    import app.pro.passmark as passmark
    items = line()
    real = passmark.ncurses5_present
    passmark.ncurses5_present = lambda: False
    try:
        lines = run_all.RunAllFlow._root_packages_first(flow, items)
        assert asked == [("fedora", ["glmark2", "libatomic", "ncurses-compat-libs", "vkmark"])] and len(ran) == 1
        assert lines == ["System packages installed: glmark2, libatomic, ncurses-compat-libs, vkmark."]
        assert [i.commands for i in items[:4]] == [[], [], [], []] and items[4].commands    # Chrome's file asks itself
        flow.run_commands = lambda commands: "cancelled (password prompt declined)"
        items = line()
        lines = run_all.RunAllFlow._root_packages_first(flow, items)
        assert "not installed" in lines[0] and all(i.root_result for i in items[:4]) and items[4].root_result is None
        assert items[2].plan["then"] is None            # PassMark unpacked without asking for ncurses again
    finally:
        passmark.ncurses5_present = real


def test_flatpak_joins_the_one_password_call_when_handbrakes_file_needs_it(monkeypatch):
    from app.pro import handbrake
    from app.ui import run_all
    item = run_all.Item(TestEntry(id="handbrake_x264_1080p", name="HandBrake", group="x", mode="automatic",
                                  state=MISSING, state_reason="", compatible=True, compatibility_reason="",
                                  verified=False), {"kind": "zip", "then": "handbrake_cli"})
    monkeypatch.setattr(handbrake, "user_flathub", lambda arch=None: True)
    monkeypatch.setattr(handbrake, "cli_path", lambda *a, **k: None)
    assert run_all.root_packages([item], "fedora", which=lambda n: None) == [(item, "flatpak")]
    assert run_all.root_packages([item], "fedora", which=lambda n: "/usr/bin/flatpak") == []
    monkeypatch.setattr(handbrake, "user_flathub", lambda arch=None: False)            # ARM: not this way
    assert run_all.root_packages([item], "fedora", which=lambda n: None) == []
