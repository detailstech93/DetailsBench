"""Linux, owner 2026-12-11: CPU package power with one password per run (rapl_helper) and the BC-250 governor check."""
import json
import subprocess
import sys
from types import SimpleNamespace

from app.environment import conditions
from app.telemetry import rapl_helper
from app.telemetry.sources import RaplSource


def test_reader_code_refuses_anything_but_rapl_files():
    out = subprocess.run([sys.executable, "-I", "-c", rapl_helper.CODE], input="/etc/shadow\n/sys/class/powercap/"
                         "intel-rapl:0/../../../../etc/shadow\n", capture_output=True, text=True, timeout=30)
    lines = [json.loads(x) for x in out.stdout.splitlines()]
    assert lines[0] == {"ready": True} and lines[1:] == [{"error": "refused"}, {"error": "refused"}]


class FakeProc:
    def __init__(self, replies):
        self.replies = list(replies)
        self.sent = []
        self.stdin = SimpleNamespace(write=self.sent.append, flush=lambda: None, close=lambda: None)
        self.stdout = SimpleNamespace(readline=lambda: self.replies.pop(0) + "\n" if self.replies else "")

    def poll(self):
        return None

    def wait(self, t):
        return 0


def test_helper_session_feeds_rapl_when_root_only(monkeypatch):
    proc = FakeProc(['{"ready": true}', '{"text": "package-0"}', '{"text": "1000"}', '{"text": "package-0"}',
                     '{"text": "1000"}'])
    helper = rapl_helper.RaplHelper(popen=lambda *a, **k: proc, which=lambda n: "/usr/bin/pkexec")
    monkeypatch.setattr(rapl_helper.os.path, "exists", lambda p: True)
    assert rapl_helper.begin(helper) is None and rapl_helper.current() is helper
    try:
        def denied(path):
            if path.endswith("energy_uj"):
                raise PermissionError(path)
            return "package-0\n"
        src = RaplSource(root="/sys/class/powercap", listdir=lambda r: ["intel-rapl:0"], read_text=denied)
        ok, why = src.available()
        assert ok and src.read_text == helper.read_text
        assert proc.sent[-1] == "/sys/class/powercap/intel-rapl:0/energy_uj\n"
    finally:
        rapl_helper.end()
    assert rapl_helper.current() is None
    declined = rapl_helper.RaplHelper(popen=lambda *a, **k: FakeProc([]), which=lambda n: "/usr/bin/pkexec")
    assert rapl_helper.begin(declined) == "the password was not given" and rapl_helper.current() is None
    assert rapl_helper.RaplHelper(which=lambda n: None).start() == "pkexec is not installed"


def test_bc250_governor_item(tmp_path):
    dev = tmp_path / "card1" / "device"
    dev.mkdir(parents=True)
    (dev / "vendor").write_text("0x1002\n")
    (dev / "device").write_text("0x13fe\n")
    off = conditions.bc250_item(str(tmp_path), run=lambda *a, **k: SimpleNamespace(returncode=3))
    assert not off["ok"] and "1500 MHz" in off["value"] and "cyan-skillfish-governor-smu" in off["advice"]
    on = conditions.bc250_item(str(tmp_path), run=lambda *a, **k: SimpleNamespace(returncode=0))
    assert on["ok"] and "running" in on["value"]
    (dev / "device").write_text("0x1681\n")                  # another AMD GPU: no row
    assert conditions.bc250_item(str(tmp_path)) is None


def test_remote_mode_asks_for_the_cpu_power_password_once_as_it_is_switched_on(monkeypatch):
    """Owner 2026-12-13: a run started from the phone asked for the password at the PC 30 s later, nobody there.
    Remote mode asks as it is switched on and keeps the reader past each run; switched off, it ends (or with the run)."""
    asked = []
    stopped = []

    class Helper:
        def stop(self):
            stopped.append(1)
    monkeypatch.setattr(rapl_helper, "wanted", lambda platform=None: True)
    monkeypatch.setattr(rapl_helper, "begin", lambda helper=None: asked.append(helper.allow) or
                        setattr(rapl_helper, "_session", Helper()))
    try:
        rapl_helper.keep(True)
        assert len(asked) == 1 and "glmark2" in asked[0] and rapl_helper.kept() and rapl_helper.current() is not None
        rapl_helper.end()                                   # a run ended: still kept for the next phone run
        assert rapl_helper.current() is not None and stopped == []
        rapl_helper.keep(False, running=True)               # off during a run: the run's end stops it
        assert rapl_helper.current() is not None
        rapl_helper.end()
        assert rapl_helper.current() is None and stopped == [1]
    finally:
        rapl_helper.keep(False)
        rapl_helper.end(force=True)


def _install_ok(allow, fake_os):
    """The helper's own check, run from its fixed code with a stand-in os (the host here is not that Linux)."""
    ns = {}
    import json as _json
    code = rapl_helper.CODE.split('print(json.dumps({"ready"')[0]
    saved = sys.argv
    sys.argv = ["-c", _json.dumps(sorted(allow))]
    try:
        exec(code, ns)
    finally:
        sys.argv = saved
    ns["os"] = fake_os
    return ns["install_ok"]


def test_the_remote_helper_installs_only_the_apps_own_packages_with_the_system_package_manager():
    """Owner 2026-12-13: one password as Remote turns on also covers installs from the phone; nothing else runs."""
    import os as real_os
    import stat

    class FakeOs:
        path = SimpleNamespace(isabs=lambda p: p.startswith("/"), realpath=lambda p: p,
                               dirname=lambda p: p.rsplit("/", 1)[0], basename=lambda p: p.rsplit("/", 1)[-1])
        owner, mode = 0, 0o755

        def stat(self, p):
            return SimpleNamespace(st_uid=self.owner, st_mode=stat.S_IFREG | self.mode)
    fake = FakeOs()
    ok = _install_ok({"glmark2", "vkmark"}, fake)
    assert ok(["/usr/bin/dnf", "install", "-y", "glmark2", "vkmark"])
    assert ok(["/usr/bin/apt-get", "update"])
    assert not ok(["/usr/bin/dnf", "install", "-y", "glmark2", "evil"])             # not the app's package
    assert not ok(["/usr/bin/dnf", "install", "-y", "/home/u/x.rpm"])                # a file, not a name
    assert not ok(["/usr/bin/dnf", "remove", "-y", "glmark2"])                       # not an install form
    assert not ok(["/usr/bin/dnf", "install", "-y", "--setopt=x", "glmark2"])
    assert not ok(["/usr/bin/flatpak", "install", "glmark2"])                         # not a package manager
    assert not ok(["/home/u/dnf", "install", "-y", "glmark2"])                       # not the system's
    assert not ok(["dnf", "install", "-y", "glmark2"])
    fake.mode = 0o777                                                                 # anyone could change it
    assert not ok(["/usr/bin/dnf", "install", "-y", "glmark2"])
    fake.mode, fake.owner = 0o755, 1000
    assert not ok(["/usr/bin/dnf", "install", "-y", "glmark2"])
    assert {"glmark2", "vkmark", "chromium", "ncurses-compat-libs", "mangohud"} <= rapl_helper.allowed_packages()
    assert real_os.sep                                                                # (the real os is untouched)


def test_installs_go_to_the_remote_helper_and_a_refusal_asks_as_before(monkeypatch):
    from app.ui.frame_capture_panel import run_commands
    ran = []

    class Helper:
        def __init__(self, answer):
            self.answer = answer

        def run_root(self, argv):
            ran.append(("helper", argv))
            return self.answer
    runner = lambda argv, **k: ran.append(("pkexec", argv)) or subprocess.CompletedProcess(argv, 0, "", "")
    monkeypatch.setattr(rapl_helper, "current", lambda: Helper(subprocess.CompletedProcess([], 0, "", "")))
    assert run_commands([["/usr/bin/pkexec", "/usr/bin/dnf", "install", "-y", "glmark2"]], runner) == "done"
    assert ran == [("helper", ["/usr/bin/dnf", "install", "-y", "glmark2"])]
    ran.clear()
    monkeypatch.setattr(rapl_helper, "current", lambda: Helper(None))               # refused: the prompt as before
    assert run_commands([["/usr/bin/pkexec", "/usr/bin/dnf", "install", "-y", "x"]], runner) == "done"
    assert [w for w, _ in ran] == ["helper", "pkexec"]


def test_the_install_texts_say_no_password_when_the_remote_helper_installs(monkeypatch):
    from app.ui import install_flow
    cmd = [["/usr/bin/pkexec", "/usr/bin/dnf", "install", "-y", "glmark2"]]
    plan = {"package": "glmark2", "family": "fedora"}
    assert "asks for your password" in install_flow.linux_question("glmark2", plan, cmd)
    monkeypatch.setattr(rapl_helper, "_session", SimpleNamespace(allow=["glmark2"]))
    assert rapl_helper.no_password(cmd)
    assert "no password: Remote mode's helper installs it" in install_flow.linux_question("glmark2", plan, cmd)
    assert not rapl_helper.no_password([["/usr/bin/pkexec", "/usr/bin/dnf", "install", "-y", "other"]])
    assert not rapl_helper.no_password([["/usr/bin/pkexec", "/usr/bin/flatpak", "install", "glmark2"]])


def test_responsive_runs_the_call_and_passes_errors():
    from app.telemetry import rapl_helper
    assert rapl_helper.responsive(lambda: "why") == "why"
    import pytest

    def bad():
        raise ValueError("x")
    with pytest.raises(ValueError):
        rapl_helper.responsive(bad)
