

def test_linux_specs_without_powershell():
    """First real Linux run (WSL2, 2026-10-20): the specs came from PowerShell only, so Linux showed none."""
    import subprocess
    from app import system_info as si
    files = {"/proc/cpuinfo": "processor\t: 0\nmodel name\t: Intel(R) Core(TM) Ultra 9 275HX\n",
             "/etc/os-release": 'PRETTY_NAME="Ubuntu 24.04.5 LTS"\n',
             "/proc/version": "Linux version 6.6.87.2-microsoft-standard-WSL2"}

    def run(command, **kw):
        if command[0] == "nvidia-smi":
            return subprocess.CompletedProcess(command, 0, stdout="NVIDIA GeForce RTX 5090 Laptop GPU\n")
        raise FileNotFoundError(command[0])            # no lspci (WSL)
    s = si.linux_summary(read=lambda p: files.get(p, ""), run=run)
    assert s["cpu_brand"] == "Intel(R) Core(TM) Ultra 9 275HX"
    assert s["gpu_name"] == "NVIDIA GeForce RTX 5090 Laptop GPU"
    assert s["operating_system"].startswith("Ubuntu 24.04.5 LTS")
    assert si.parse_lspci_gpus("01:00.0 VGA compatible controller: NVIDIA Corporation AD103 [GeForce RTX 4080]\n"
                               "00:02.0 Display controller: Intel Corporation Arc\n") == [
        "NVIDIA Corporation AD103 [GeForce RTX 4080]", "Intel Corporation Arc"]


def test_processor_name_without_powershell_comes_from_cpuinfo(monkeypatch, caplog):
    """The owner's WSL log (2026-10-20): "PowerShell CPU brand detection failed" for the environment check."""
    from app import system_info as si

    def no_powershell(*a, **k):
        raise FileNotFoundError(2, "No such file or directory", "powershell")
    monkeypatch.setattr(si.subprocess, "run", no_powershell)
    monkeypatch.setattr(si, "_read", lambda p: "model name\t: AMD Ryzen 9 9950X\n" if p == "/proc/cpuinfo" else "")
    assert si.get_cpu_brand() == "AMD Ryzen 9 9950X" and "failed" not in caplog.text


def _asked(monkeypatch, stdout, code=0):
    from types import SimpleNamespace
    from app import system_info as si
    asked = []

    def run(command, **k):
        asked.append(" ".join(command))
        return SimpleNamespace(returncode=code, stdout=stdout if "Win32_Processor" in asked[-1] else "", stderr="")
    monkeypatch.setattr(si.subprocess, "run", run)
    monkeypatch.setattr(si, "get_gpu_names", lambda: ["GPU"])
    return si, asked


def test_windows_summary_asks_for_the_processor_once_and_never_for_its_load(monkeypatch):
    """The whole Win32_Processor measures the load (1 s): asked four times, the window came 5 s late."""
    si, asked = _asked(monkeypatch, "Intel(R) Core(TM) Ultra 9 275HX|24|24\n")
    info = si.get_system_summary("win32")
    assert (info["cpu_brand"], info["cpu_model"], info["core_count"], info["thread_count"]) == (
        "Intel(R) Core(TM) Ultra 9 275HX", "Intel(R) Core(TM) Ultra 9 275HX", 24, 24)
    cpu = [c for c in asked if "Win32_Processor" in c]
    assert len(cpu) == 1 and "-Property Name,NumberOfCores,NumberOfLogicalProcessors" in cpu[0]


def test_windows_summary_without_an_answer_keeps_the_fallbacks(monkeypatch):
    si, _ = _asked(monkeypatch, "", code=1)
    monkeypatch.setattr(si.platform, "processor", lambda: "Intel64 Family 6")
    monkeypatch.setattr(si.os, "cpu_count", lambda: 8)
    info = si.get_system_summary("win32")
    assert (info["cpu_brand"], info["core_count"], info["thread_count"]) == ("Intel64 Family 6", 8, 8)
