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
    monkeypatch.setattr(rapl_helper, "needed", lambda platform=None: True)
    monkeypatch.setattr(rapl_helper, "begin", lambda helper=None: asked.append(1) or
                        setattr(rapl_helper, "_session", Helper()))
    try:
        rapl_helper.keep(True)
        assert asked == [1] and rapl_helper.kept() and rapl_helper.current() is not None
        rapl_helper.end()                                   # a run ended: still kept for the next phone run
        assert rapl_helper.current() is not None and stopped == []
        rapl_helper.keep(False, running=True)               # off during a run: the run's end stops it
        assert rapl_helper.current() is not None
        rapl_helper.end()
        assert rapl_helper.current() is None and stopped == [1]
    finally:
        rapl_helper.keep(False)
        rapl_helper.end(force=True)
