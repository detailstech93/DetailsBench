"""How a missing test is installed with one click on the Tests screen (app/install), per OS and architecture.

    INSTALLERS = {test id: {"windows": {"winget": package id, "hosts": [...], "arch": [...]},
                            "linux": {"packages": {distro family: package name}}}}

{"arch": [...], "zip": {...}} under an OS: the vendor's own zip or tar.gz, its URL, size and SHA-256 pinned
(app/install/direct.py); optional "then" names what the same button downloads next (app/ui/install_flow.py).

Windows: winget (Microsoft's Windows Package Manager). `winget show` gives the installer URL and its SHA256; the app
shows them and asks, refuses a URL whose host is not the vendor's ("hosts", optional "path_prefix"), and winget
checks the SHA256 before it runs the installer. "arch" lists the machine architectures winget has an installer
for, checked with `winget show --architecture <arch>` on 2026-10-18 (fio has no arm64 installer; PassMark none
for x86). "emulated": {machine arch: installer arch} installs another architecture's build that Windows runs
emulated (fio's x64 build on Windows on ARM). "pinned": {machine arch: file} is downloaded by the app itself from the
vendor instead of through winget, checked by its size and SHA256 (app/install/winget.py). Another architecture gets the official download page instead.

Linux: the distribution's own package manager through pkexec (the system asks for the password), the way MangoHud
is installed (app/frames/linux_install.py). Families: debian (apt-get), fedora (dnf), arch (pacman), suse
(zypper). Package names are the distributions' usual ones, NOT checked on a real Linux machine yet: the dialog
says so. A family missing from "packages" gets the official page.

{"steam": app id} under an OS installs through Steam (3DMark). Steam games are not listed here: a missing Steam game opens Steam's own install dialog (steam://install/<appid>)
on Windows and Linux. A test with no entry for this OS keeps its "Official download page" button.
"""

from typing import Dict

# 7-Zip 26.05 (winget, 2026-10-22): its installers moved to 7-Zip's own GitHub releases (www.7-zip.org/download.html
# links there: github.com/ip7z/7zip/releases/download/26.05/7z2605-arm64.exe); older ones were on 7-zip.org
_SEVENZIP_HOSTS = ["www.7-zip.org", "7-zip.org", "github.com"]
_SEVENZIP_PATHS = {"github.com": "/ip7z/7zip/"}

_PASSMARK_11 = {"name": "PerformanceTest 11", "version": "11.1.1014.0", "publisher": "PassMark Software",
                "installer_type": "inno", "license_url": "https://www.passmark.com/legal/disclaimer.php"}

INSTALLERS: Dict[str, dict] = {
    "sevenzip_benchmark": {
        # 7-Zip 26.04: https://www.7-zip.org/a/7z2604-x64.msi (arm64: 7z2604-arm64.exe)
        "windows": {"winget": "7zip.7zip", "hosts": _SEVENZIP_HOSTS, "path_prefix": _SEVENZIP_PATHS,
                    "arch": ["x64", "arm64", "x86"]},
        # the tool spec runs 7z or 7za: p7zip-full gives 7z (Debian/Ubuntu); Fedora 43-45 ship 7-Zip 26.04 as "7zip"
        # with /usr/bin/7z (p7zip is gone from Fedora 44, packages.fedoraproject.org 2026-10-22); Arch's 7zip gives
        # 7z and 7za
        "linux": {"packages": {"debian": "p7zip-full", "fedora": "7zip", "arch": "7zip", "suse": "7zip"}},
    },
    "sevenzip_fm_benchmark": {          # 7-Zip's window (7zFM.exe): Windows only
        "windows": {"winget": "7zip.7zip", "hosts": _SEVENZIP_HOSTS, "path_prefix": _SEVENZIP_PATHS,
                    "arch": ["x64", "arm64", "x86"]},
    },
    "diskspd": {
        # DiskSpd 2.3 (Microsoft): one zip with amd64, x86 and arm64 builds
        "windows": {"winget": "Microsoft.DiskSpd", "hosts": ["github.com"], "path_prefix": "/microsoft/diskspd/",
                    "arch": ["x64", "arm64", "x86"]},
    },
    "fio": {
        # fio 3.43: https://github.com/axboe/fio/releases/download/fio-3.43/fio-3.43-x64.msi (x64 only)
        # no arm64 build (fio 3.39-3.43, 2026-10-23): Windows on ARM runs the x64 one emulated (owner: Install there)
        "windows": {"winget": "fio.fio", "hosts": ["github.com"], "path_prefix": "/axboe/fio/", "arch": ["x64"],
                    "emulated": {"arm64": "x64"}},
        "linux": {"packages": {"debian": "fio", "fedora": "fio", "arch": "fio", "suse": "fio"}},
    },
    "passmark_performancetest": {
        # PerformanceTest 11.1: PerformanceTest_Windows_x86-64.exe / PerformanceTest_Windows_ARM.exe
        # December 2026: PassMark put V12 at the x64 address and took the ARM one away, so winget's 11.1.1014.0 gave
        # 404 (Dragon Q8B, 2026-12-28) or a wrong checksum. V11 stays under its own addresses, as on Linux; both files
        # were downloaded on 2026-12-28: SHA-256 the same as in winget's manifest, signed by PassMark.
        "windows": {"winget": "PassMark.PerformanceTest", "hosts": ["www.passmark.com"], "arch": ["x64", "arm64"],
                    "pinned": {
                        "x64": {**_PASSMARK_11, "size_bytes": 86369192,
                                "url": "https://www.passmark.com/downloads/PerformanceTest_Windows_x86-64_V11.exe",
                                "sha256": "963a0cccfa933428ae20c9a08f6a25986d01b57b99c4f26f96c2468f5c6201cd"},
                        "arm64": {**_PASSMARK_11, "size_bytes": 88101256,
                                  "url": "https://www.passmark.com/downloads/PerformanceTest_Windows_ARM_V11.exe",
                                  "sha256": "87943cd58d2dc311ccdd6f9028ef0c43d63786230dbfccc4df70720ec6aeba80"}}},
    },
    "blender_benchmark": {
        # Blender Benchmark Launcher CLI 3.3.0: no winget package; the zip from Blender's download server, size and
        # SHA-256 pinned on 2026-10-18 (benchmark-launcher-cli.exe inside is signed "Blender Foundation", checked
        # with Get-AuthenticodeSignature). Builds exist for Windows x64 and Linux x64 only (the download folder,
        # 2026-10-18; the Linux binary is an x86-64 ELF). app/install/direct.py installs it, then the same button
        # downloads Blender and the scenes with the launcher (app/pro/blender_benchmark.py, "then").
        "windows": {"arch": ["x64"], "zip": {
            "product": "Blender Benchmark Launcher CLI", "version": "3.3.0",
            "url": "https://download.blender.org/release/BlenderBenchmark2.0/launcher/"
                   "benchmark-launcher-cli-3.3.0-windows.zip",
            "hosts": ["download.blender.org"], "size": 7755878,
            "sha256": "3f00bb68915800f14ddad6877083544aa25c56aac252b77b161bf7962ee67dde",
            "folder": "benchmark-launcher-cli-3.3.0", "exe": "benchmark-launcher-cli.exe",
            "then": "blender_content"}},
        "linux": {"arch": ["x64"], "zip": {
            "product": "Blender Benchmark Launcher CLI", "version": "3.3.0",
            "url": "https://download.blender.org/release/BlenderBenchmark2.0/launcher/"
                   "benchmark-launcher-cli-3.3.0-linux.tar.gz",
            "hosts": ["download.blender.org"], "size": 7803498,
            "sha256": "a15e062179e7bf5cd20d58081f3c84cf87d56df3f596ffb0a11383638139324a",
            "folder": "benchmark-launcher-cli-3.3.0", "exe": "benchmark-launcher-cli",
            "then": "blender_content"}},
    },
    "vray_benchmark": {
        # V-Ray 6 Benchmark 6.00.02 (Chaos, 2025-07-02): one program file, no login needed, from Chaos's download
        # page (chaos.com/benchmark-download). Only the "latest" link works without an account (a link to one
        # version asks to sign in), so a newer release is refused by its SHA-256 until it is pinned here. Size
        # and SHA-256 read on 2026-10-18; the Windows file is signed "CHAOS SOFTWARE EOOD" (checked with
        # Get-AuthenticodeSignature), the Linux one is an x86-64 ELF. No ARM build.
        "windows": {"arch": ["x64"], "zip": {
            "product": "V-Ray 6 Benchmark (command line)", "version": "6.00.02",
            "url": "https://download.chaos.com/api/v3/builds/latest/download?product=V-Ray+Benchmark"
                   "&build-type=official&tags=windows-x64-cli",
            "hosts": ["download.chaos.com"], "size": 653056928,
            "sha256": "5b4b1d14a315682f6c5a1c3689a9fc372f06d56dd8e5ad06b4807d1d6ca6468f",
            "folder": "vray-benchmark-6.00.02", "exe": "vray-benchmark-6.00.02-cli.exe", "single": True,
            "note": "Before its first run the app shows Chaos's license agreement and asks you to accept it."}},
        "linux": {"arch": ["x64"], "zip": {
            "product": "V-Ray 6 Benchmark", "version": "6.00.02",
            "url": "https://download.chaos.com/api/v3/builds/latest/download?product=V-Ray+Benchmark"
                   "&build-type=official&tags=linux-x64",
            "hosts": ["download.chaos.com"], "size": 755338045,
            "sha256": "27a3bd029b9af851676740fb607869845ea4ca69e6dcb3e475accd634a95df6d",
            "folder": "vray-benchmark-6.00.02", "exe": "vray-benchmark-6.00.02", "single": True,
            "note": "Before its first run the app shows Chaos's license agreement and asks you to accept it."}},
    },
    "cinebench_2026": {
        # Cinebench 2026 (Maxon, free): the zips linked from maxon.net/en/downloads/cinebench-downloads, read on
        # 2026-10-19. Maxon publishes no SHA-256; its download server sends Content-MD5, pinned here with the size
        # (a newer upload under the same address is refused until it is pinned again). Cinebench.exe is at the
        # zip's root (the zip's own listing, read with range requests: x64 29,410 files / 4.1 GB unpacked,
        # ARM64 29,358 files / 1.8 GB). Pinned again on 2026-12-28: Maxon replaced both files on 2026-12-17 (2026.1.6;
        # 2026.1.3 before), and each download's MD5 is the one its server sends. Windows x64 and ARM64 only: Maxon has no Linux build (macOS is a dmg).
        "windows": {"arch": ["x64", "arm64"], "zip_by_arch": {
            "x64": {
                "product": "Cinebench 2026 (Windows x64)", "version": "2026",
                "url": "https://mx-app-blob-prod.maxon.net/mx-package-production/website/windows/maxon/cinebench/"
                       "Cinebench2026_win_x86_64.zip",
                "hosts": ["mx-app-blob-prod.maxon.net"], "size": 2727640361,
                "md5": "dcfc259175bd35e36d2cc497d998cb0c",
                "folder": "cinebench-2026-x64", "exe": "Cinebench.exe",
                "max_files": 30000, "max_unpacked": 4500 * 1024 ** 2,
                "note": "About 4.1 GB once extracted. Cinebench may show Maxon's license agreement on its first "
                        "run; accept it there once."},
            "arm64": {
                "product": "Cinebench 2026 (Windows ARM64)", "version": "2026",
                "url": "https://mx-app-blob-prod.maxon.net/mx-package-production/website/windows/maxon/cinebench/"
                       "Cinebench2026_win_arm64.zip",
                "hosts": ["mx-app-blob-prod.maxon.net"], "size": 799662909,
                "md5": "6bdbfcbb8c286778e0f532a8590d83cd",
                "folder": "cinebench-2026-arm64", "exe": "Cinebench.exe",
                "max_files": 30000, "max_unpacked": 2000 * 1024 ** 2,
                "note": "About 1.8 GB once extracted. Cinebench may show Maxon's license agreement on its first "
                        "run; accept it there once."},
        }},
    },
    "ycruncher_pi_1b": {
        # y-cruncher 0.8.7 (Alexander J. Yee, free for non-commercial use and technology reviews): the files linked
        # from numberworld.org/y-cruncher on its CDN, read on 2026-10-19. Size and SHA-256 equal the ones GitHub
        # lists for the same files in the author's release (github.com/Mysticial/y-cruncher), and were checked on a
        # download here. Windows: the zip of 0.8.7.9547b (the "b" build is Windows only); Linux: the static build
        # (works on most distributions). x64 only: no ARM build.
        "windows": {"arch": ["x64"], "zip": {
            "product": "y-cruncher (Windows x64)", "version": "0.8.7.9547b",
            "url": "https://cdn.numberworld.org/y-cruncher-downloads/y-cruncher%20v0.8.7.9547b.zip",
            "hosts": ["cdn.numberworld.org"], "size": 47198240,
            "sha256": "3be696c1cc44907f2ea73aac35de4a5d45048255308f34ed4410a743163a4f87",
            "folder": "y-cruncher-0.8.7.9547b", "exe": "y-cruncher v0.8.7.9547b/y-cruncher.exe",
            "note": "About 160 MB once extracted. Before its first run the app shows y-cruncher's license and asks "
                    "you to accept it.", "then": "vcredist"}},
        "linux": {"arch": ["x64"], "zip": {
            "product": "y-cruncher (Linux x64, static)", "version": "0.8.7.9547",
            "url": "https://cdn.numberworld.org/y-cruncher-downloads/y-cruncher%20v0.8.7.9547-static.tar.xz",
            "hosts": ["cdn.numberworld.org"], "size": 35954568,
            "sha256": "e22ff344f42763520d2331f19ed6177f3a7c78ac5bd462e9c060c38267181490",
            "folder": "y-cruncher-0.8.7.9547-static", "exe": "y-cruncher v0.8.7.9547-static/y-cruncher",
            "note": "About 175 MB once extracted. Before its first run the app shows y-cruncher's license and asks "
                    "you to accept it."}},
    },
    "handbrake_x264_1080p": {
        # HandBrake's test clip (Blender's own server, read on 2026-10-19: Blender publishes no checksum, so size
        # and SHA-256 come from a download here); the Install button then gets HandBrakeCLI (HANDBRAKE_CLI below)
        "windows": {"arch": ["x64", "arm64"], "zip": {
            "product": "Big Buck Bunny 1080p 30 fps, test clip for HandBrake (Blender Foundation, CC BY 3.0)",
            "version": "2013", "url": "https://download.blender.org/demo/movies/BBB/bbb_sunflower_1080p_30fps_normal.mp4.zip",
            "hosts": ["download.blender.org"], "size": 275524128,
            "sha256": "e320fef389ec749117d0c1583945039266a40f25483881c2ff0d33207e62b362",
            "folder": "bbb-sunflower-1080p30", "exe": "bbb_sunflower_1080p_30fps_normal.mp4", "then": "handbrake_cli",
            "note": "The clip is 263 MB once extracted; it is only read (encoded), never changed."}},
        "linux": {"arch": ["x64", "arm64"], "zip": {
            "product": "Big Buck Bunny 1080p 30 fps, test clip for HandBrake (Blender Foundation, CC BY 3.0)",
            "version": "2013", "url": "https://download.blender.org/demo/movies/BBB/bbb_sunflower_1080p_30fps_normal.mp4.zip",
            "hosts": ["download.blender.org"], "size": 275524128,
            "sha256": "e320fef389ec749117d0c1583945039266a40f25483881c2ff0d33207e62b362",
            "folder": "bbb-sunflower-1080p30", "exe": "bbb_sunflower_1080p_30fps_normal.mp4", "then": "handbrake_cli",
            "note": "The clip is 263 MB once extracted; it is only read (encoded), never changed."}},
    },
    # 3DMark is on Steam; Windows only. The free "3DMark Demo" (231350): the paid 3DMark (223850, EUR 24.99) gave
    # the owner an error in Steam when it is not owned (2026-10-20). Steam store API, 2026-10-20: 231350 is a
    # free demo of 223850.
    "d3dmark": {"windows": {"steam": 231350}},
    # Geekbench 6.4.0 (owner, 2026-10-20: bring it back): winget's PrimateLabs.Geekbench.6 installs Primate Labs' own
    # https://cdn.geekbench.com/Geekbench-6.4.0-WindowsSetup.exe (SHA-256 4e46a831...67654, winget show 2026-10-20);
    # winget lists only that x64 installer, but since Geekbench 6.2 it holds the native Windows on ARM build too
    # (Primate Labs' 6.2 notes), and winget on an ARM PC falls back to the x64 installer when there is no ARM64 one
    # (owner, 2026-10-22: before the Windows ARM test)
    "geekbench_6": {"windows": {"winget": "PrimateLabs.Geekbench.6",
                                "hosts": ["cdn.geekbench.com", "geekbench-cdn.b-cdn.net"],
                                "arch": ["x64", "arm64"]}},
}

# the GPU run of Blender Benchmark uses the same launcher
INSTALLERS["blender_benchmark_gpu"] = INSTALLERS["blender_benchmark"]
# the V-Ray GPU runs use the same program
INSTALLERS["vray_benchmark_gpu"] = INSTALLERS["vray_benchmark_rtx"] = INSTALLERS["vray_benchmark"]
# the single-thread run of Cinebench 2026 uses the same program
INSTALLERS["cinebench_2026_single"] = INSTALLERS["cinebench_2026"]
# the automated Geekbench 6 tests use the same program
for _id in ("geekbench6_cpu", "geekbench6_gpu_opencl", "geekbench6_gpu_vulkan"):
    INSTALLERS[_id] = INSTALLERS["geekbench_6"]
# Geekbench on Linux: Primate Labs ships a tar.gz (geekbench.com/download/linux links geekbench-cdn.b-cdn.net; 6.7.1
# from /download/legacy), read on 2026-10-20. No checksum is published: size and SHA-256 pinned from the downloads
# here (owner said yes). Each holds Geekbench-<version>-Linux/geekbench<major> (x86-64).
# ARM64: Primate Labs' "Linux ARM Preview" builds, same versions, from cdn.geekbench.com (owner said yes, 2026-10-21,
# for the Radxa Dragon Q8B). Size and SHA-256 pinned from the downloads here; each holds
# Geekbench-<version>-LinuxARMPreview/geekbench<major> plus geekbench_aarch64 (tar listings: 6.7.1 unpacks
# 396,014,581 bytes in 4 files, 7.1.0 826,968,228 bytes in 5 files).
_GEEKBENCH_LINUX = {
    6: {"product": "Geekbench 6 for Linux (x86-64)", "version": "6.7.1",
        "url": "https://geekbench-cdn.b-cdn.net/Geekbench-6.7.1-Linux.tar.gz",
        "hosts": ["geekbench-cdn.b-cdn.net"], "size": 228093838,
        "sha256": "0ddca977deb6d9db4bd866485f9408e72e2869d0dea0737b18d4bfe472858ace",
        "folder": "geekbench-6.7.1-linux", "exe": "Geekbench-6.7.1-Linux/geekbench6",
        "max_unpacked": 600 * 1024 ** 2},           # 5 files, 500,109,413 bytes unpacked (its tar's listing)
    7: {"product": "Geekbench 7 for Linux (x86-64)", "version": "7.1.0",
        "url": "https://geekbench-cdn.b-cdn.net/Geekbench-7.1.0-Linux.tar.gz",
        "hosts": ["geekbench-cdn.b-cdn.net"], "size": 484515924,
        "sha256": "411b72a9c851b69e6f91d390649d419e2e625f475e3983880169651ca27a8672",
        "folder": "geekbench-7.1.0-linux", "exe": "Geekbench-7.1.0-Linux/geekbench7",
        "max_unpacked": 1100 * 1024 ** 2},          # 6 files, 1,009,518,416 bytes unpacked (owner hit the 500 MB limit)
}
_GEEKBENCH_LINUX_ARM = {
    6: {"product": "Geekbench 6 for Linux (ARM64 preview)", "version": "6.7.1",
        "url": "https://cdn.geekbench.com/Geekbench-6.7.1-LinuxARMPreview.tar.gz",
        "hosts": ["cdn.geekbench.com"], "size": 192088662,
        "sha256": "6e59acb83e6dea3671e2e295365fc37c40fdd280cdbddd50acf248910e14a0e3",
        "folder": "geekbench-6.7.1-linux-arm", "exe": "Geekbench-6.7.1-LinuxARMPreview/geekbench6",
        "max_unpacked": 600 * 1024 ** 2},
    7: {"product": "Geekbench 7 for Linux (ARM64 preview)", "version": "7.1.0",
        "url": "https://cdn.geekbench.com/Geekbench-7.1.0-LinuxARMPreview.tar.gz",
        "hosts": ["cdn.geekbench.com"], "size": 419635785,
        "sha256": "bb6abc61a68a9b33fecf1f3c0b800050dd76e93666a13eaabfa52cbd26ad3319",
        "folder": "geekbench-7.1.0-linux-arm", "exe": "Geekbench-7.1.0-LinuxARMPreview/geekbench7",
        "max_unpacked": 1100 * 1024 ** 2},
}
INSTALLERS["geekbench_6"]["linux"] = {"arch": ["x64", "arm64"], "zip_by_arch": {    # the Geekbench 6 tests share it
    "x64": _GEEKBENCH_LINUX[6], "arm64": _GEEKBENCH_LINUX_ARM[6]}}
# Windows ARM: the Vulkan tests' Install brings Microsoft's compatibility pack where the graphics driver has
# neither (app/install/compat_pack.py, 2026-12-28)
INSTALLERS["geekbench6_gpu_vulkan"] = {**INSTALLERS["geekbench_6"], "windows": {
    **INSTALLERS["geekbench_6"]["windows"], "compat_pack": ["arm64"]}}
# Linux: its OpenCL test's Install brings the card's OpenCL driver too, as Geekbench 7's below (2026-12-27)
INSTALLERS["geekbench6_gpu_opencl"] = {**INSTALLERS["geekbench_6"], "linux": {"arch": ["x64", "arm64"], "zip_by_arch": {
    "x64": {**_GEEKBENCH_LINUX[6], "then": "opencl"}, "arm64": {**_GEEKBENCH_LINUX_ARM[6], "then": "opencl"}}}}
INSTALLERS["geekbench_7"] = {"linux": {"arch": ["x64", "arm64"], "zip_by_arch": {
    "x64": _GEEKBENCH_LINUX[7], "arm64": _GEEKBENCH_LINUX_ARM[7]}}}
# Windows: winget's PrimateLabs.Geekbench.7 (7.1.0, cdn.geekbench.com, read 2026-11-17); it had no Windows install, so
# Geekbench 7 showed "not installed" with no Install (owner's GEEKOM, 2026-11-17)
# 7.1.2 (2026-12-15) names geekbench-cdn.b-cdn.net: cdn.geekbench.com is another name of it (its DNS record), and the
# installer from both is one file, signed by Primate Labs (read 2026-12-28); it downloads the program itself
INSTALLERS["geekbench_7"]["windows"] = {"winget": "PrimateLabs.Geekbench.7",
                                        "hosts": ["cdn.geekbench.com", "geekbench-cdn.b-cdn.net"],
                                        "arch": ["x64", "arm64"]}
for _id in ("geekbench7_cpu", "geekbench7_gpu_opencl", "geekbench7_gpu_vulkan", "geekbench7_gpu_cuda"):
    INSTALLERS[_id] = INSTALLERS["geekbench_7"]
INSTALLERS["geekbench7_gpu_vulkan"] = {**INSTALLERS["geekbench_7"], "windows": {
    **INSTALLERS["geekbench_7"]["windows"], "compat_pack": ["arm64"]}}
# Linux: the OpenCL test's Install also puts in Mesa's OpenCL driver when none is there (owner, 2026-11-19)
INSTALLERS["geekbench7_gpu_opencl"] = {**INSTALLERS["geekbench_7"], "linux": {"arch": ["x64", "arm64"], "zip_by_arch": {
    "x64": {**_GEEKBENCH_LINUX[7], "then": "opencl"}, "arm64": {**_GEEKBENCH_LINUX_ARM[7], "then": "opencl"}}}}
# Geekbench AI 1.8.0 for Linux x64 (linked on geekbench.com/ai/download, 2026-12-24). No checksum is published: size and
# SHA-256 pinned from the download here (owner said yes); 1,225,556,375 bytes unpacked. Windows: winget has only 1.5.0
# (2026-12-26), so the app downloads Primate Labs' own installer (its page's link, x64 and ARM; its signature was valid on
# 2026-12-26) and runs it silently behind Windows' administrator question ("then": app/pro/geekbench_ai.py)
_GEEKBENCH_AI = {"windows": {"arch": ["x64", "arm64"], "zip": {
    "product": "Geekbench AI for Windows", "version": "1.8.0",
    "url": "https://cdn.geekbench.com/GeekbenchAI-1.8.0-WindowsSetup.exe",
    "hosts": ["cdn.geekbench.com"], "size": 664814856,
    "sha256": "ce00c86503bc9321de333d3abdab3dc4611f4fbce8be2c21978c038e1e81de13",
    "folder": "geekbench-ai-1.8.0-windows-setup", "exe": "GeekbenchAI-1.8.0-WindowsSetup.exe",
    "single": True, "admin": True, "then": "geekbench_ai_setup"}}, "linux": {"arch": ["x64"], "zip_by_arch": {"x64": {
    "product": "Geekbench AI for Linux (x86-64)", "version": "1.8.0",
    "url": "https://cdn.geekbench.com/GeekbenchAI-1.8.0-Linux.tar.gz",
    "hosts": ["cdn.geekbench.com"], "size": 1001500472,
    "sha256": "9777c9b5b82ce2568cdbd6287b87de986f49ffb4cdde121697e493ec238911d4",
    "folder": "geekbench-ai-1.8.0-linux", "exe": "GeekbenchAI-1.8.0-Linux/banff",
    "max_unpacked": 1400 * 1024 ** 2}}}}
for _id in ("geekbench_ai_cpu_onnx", "geekbench_ai_gpu_directml", "geekbench_ai_cpu_openvino", "geekbench_ai_npu_openvino",
            "geekbench_ai_cpu_tflite"):
    INSTALLERS[_id] = _GEEKBENCH_AI
# its Intel GPU test runs through Intel's own OpenCL driver: the same Install puts it in (owner, 2026-12-25)
INSTALLERS["geekbench_ai_gpu_openvino"] = {"windows": _GEEKBENCH_AI["windows"], "linux": {"arch": ["x64"], "zip_by_arch": {
    "x64": {**_GEEKBENCH_AI["linux"]["zip_by_arch"]["x64"], "then": "opencl"}}}}
# GravityMark 1.89 (Tellusim), x64, from tellusim.com/download as linked on gravitymark.tellusim.com, read on
# 2026-10-20. No checksum is published: size and SHA-256 pinned from the downloads here (owner asked for it). Its
# server refuses curl's default User-Agent. Windows: the .msi, unpacked as an administrative image (no
# administrator, nothing registered; app/install/direct.py), GravityMark\bin\GravityMark.exe from its Directory
# table. Linux: the makeself .run, its tar.gz unpacked without running the script (bin/GravityMark.x64). The ARM
# builds are not pinned. Its license is evaluation only (app/pro/gravitymark.py asks before the first run).
_GRAVITYMARK = {
    "windows": {"arch": ["x64"], "zip": {
        "product": "GravityMark (Windows x64)", "version": "1.89",
        "url": "https://tellusim.com/download/GravityMark_1.89.msi", "hosts": ["tellusim.com"], "size": 220901376,
        "sha256": "38e32b475cf93eca2085334f7421fc738fb605c5b37f35e90e06d73a54169c8f",
        "folder": "gravitymark-1.89", "exe": "GravityMark/bin/GravityMark.exe"}},
    "linux": {"arch": ["x64"], "zip": {
        "product": "GravityMark (Linux x64)", "version": "1.89",
        "url": "https://tellusim.com/download/GravityMark_1.89.run", "hosts": ["tellusim.com"], "size": 193327384,
        "sha256": "de090c7b9e40f10f225d9393f2cf73a660ad4edc21f6b333eea3190a8722e005",
        "folder": "gravitymark-1.89", "exe": "bin/GravityMark.x64"}},
}
for _id in ("gravitymark_vulkan", "gravitymark_opengl", "gravitymark_d3d12"):
    INSTALLERS[_id] = _GRAVITYMARK
# vkmark and glmark2 (Linux): the distribution's packages. Debian/Ubuntu names read with apt-cache on Ubuntu 24.04
# (2026-10-20): vkmark 2017.08+git20220909; glmark2 2023.01 is split by window system there, glmark2-x11 gives the
# "glmark2" program (it also runs on Wayland desktops through XWayland). Fedora (packages.fedoraproject.org, Fedora
# 43-45, 2026-10-22: glmark2 gives /usr/bin/glmark2 and glmark2-wayland; vkmark 2025.01) and Arch (archlinux.org,
# extra: glmark2, vkmark) ship them under their own names; openSUSE is not offered. Arch Linux ARM (aarch64) has
# glmark2, vkmark, chromium, fio and 7zip too (archlinuxarm.org, 2026-10-22); it says ID_LIKE=arch.
# the web tests on Linux: Google Chrome's current stable .deb (Debian/Ubuntu) or .rpm (Fedora) from dl.google.com,
# x64 or arm64, its size and SHA-256 read from Google's own list at install time (app/install/chrome_linux.py),
# installed by apt or dnf (owner, 2026-11-19: Fedora's own Chromium was 30% behind Google Chrome on Speedometer).
# Arch: Google's .deb unpacked into the app's own folder (owner, 2027-01-02); Arch's own Chromium only where Chrome's
# sandbox cannot work (chrome_linux.sandbox_ok), and such a run says it is not comparable with Google Chrome.
# Windows (owner, 2027-01-02: one browser everywhere, no more Edge): winget's Google.Chrome, x64 and arm64, whose
# installers are on dl.google.com/dl/chrome/install (winget show, 2027-01-02).
INSTALLERS["speedometer"] = INSTALLERS["jetstream"] = {
    "windows": {"winget": "Google.Chrome", "hosts": ["dl.google.com"], "path_prefix": "/dl/chrome/install/",
                "arch": ["x64", "arm64"]},
    "linux": {"google_chrome": True, "arch": ["x64", "arm64"], "packages": {"arch": "chromium"}}}
INSTALLERS["vkmark"] = {"linux": {"packages": {"debian": "vkmark", "fedora": "vkmark", "arch": "vkmark"}}}
INSTALLERS["glmark2"] = {"linux": {"packages": {"debian": "glmark2-x11", "fedora": "glmark2", "arch": "glmark2"}}}
# MLPerf Client 2.0.1 (owner, 2026-10-22: every test installs with one click): MLCommons' own GitHub release zip
# (mlperf-windows.exe at its root, read from the zip's list); size and SHA-256 as GitHub lists them (2026-10-22). x64
# only: the ARM64 build's configs are Qualcomm's, which app/ai/mlperf_client.py does not run yet.
_MLPERF = {"windows": {"arch": ["x64"], "zip": {
    "product": "MLPerf Client (Windows x64)", "version": "2.0.1",
    "url": "https://github.com/mlcommons/mlperf_client/releases/download/v2.0.1/"
           "mlperf-client-2.0.1-f0dbab3-windows-x64.zip",
    "hosts": ["github.com"], "size": 118950866,
    "sha256": "61a15974da2de21816fbe6682b868ad695d0e7f32b868d527a45de15be53dd11",
    "folder": "mlperf-client-2.0.1-x64", "exe": "mlperf-windows.exe",
    "note": "Its license and EULA (MLCommons) are in the EULA folder inside; each scenario downloads its model on "
            "its first run."}}}
for _id in ("mlperf_client", "mlperf_client_llama31", "mlperf_client_phi4reason", "mlperf_client_qwen3"):
    INSTALLERS[_id] = _MLPERF
INSTALLERS["ycruncher_pi_2_5b"] = INSTALLERS["ycruncher_pi_1b"]
# Microsoft's Visual C++ runtime, installed after y-cruncher when System32's MSVCP140.dll is too old (app/pro/
# ycruncher.py): winget's Microsoft.VCRedist.2015+.x64, from download.visualstudio.microsoft.com (read 2026-11-17)
INSTALLERS["vcredist_x64"] = {"windows": {"winget": "Microsoft.VCRedist.2015+.x64",
                                          "hosts": ["download.visualstudio.microsoft.com"], "arch": ["x64"]}}
INSTALLERS["handbrake_x265_1080p"] = INSTALLERS["handbrake_x264_1080p"]

# HandBrakeCLI 1.11.2 (2026-06-07), installed after the clip (app/pro/handbrake.py). Windows: the zips of HandBrake's
# own GitHub release (handbrake.fr links there); size and SHA-256 as GitHub lists them, equal on a download here
# (2026-10-19); HandBrakeCLI.exe at the zip's root. Linux: HandBrake ships only the GUI as a Flatpak, so the CLI
# is the distribution's package: Debian/Ubuntu "handbrake-cli" (universe), Arch "handbrake-cli" (extra); Fedora and
# openSUSE have it only in RPM Fusion / Packman, which the app does not add. Names not checked on a real system.
HANDBRAKE_CLI = {
    "windows": {
        "x64": {"product": "HandBrakeCLI (Windows x64)", "version": "1.11.2",
                "url": "https://github.com/HandBrake/HandBrake/releases/download/1.11.2/"
                       "HandBrakeCLI-1.11.2-win-x86_64.zip",
                "hosts": ["github.com"], "size": 25721458,
                "sha256": "80bfe8d5f5d11cc3ef76b834add3ed4e82dee6523ffeb435c283f88b1a21f09d",
                "folder": "handbrakecli-1.11.2-x64", "exe": "HandBrakeCLI.exe"},
        "arm64": {"product": "HandBrakeCLI (Windows ARM64)", "version": "1.11.2",
                  "url": "https://github.com/HandBrake/HandBrake/releases/download/1.11.2/"
                         "HandBrakeCLI-1.11.2-win-aarch64.zip",
                  "hosts": ["github.com"], "size": 19316730,
                  "sha256": "708ac040bf1ca41d46dbe5f355b588863d60366a67072a974e6829c314ac060d",
                  "folder": "handbrakecli-1.11.2-arm64", "exe": "HandBrakeCLI.exe"},
    },
    "linux": {"debian": "handbrake-cli", "arch": "handbrake-cli"},
    # Linux x86-64: HandBrake from Flathub per user (app/pro/handbrake.py; owner, 2026-12-16: the latest version)
}
# PassMark's automatic tests (app/pro/passmark.py) use the same program. On Linux, PassMark's own command-line
# program (CPU and Memory tests only): the V11 zips listed under Older Versions on
# passmark.com/products/pt_linux/download.php, 11.0 Build 1006, read on 2026-12-14 (the 1004 addresses gave 404: the
# current V12 is a 207 MB .deb for x86-64 only; V11 stays, as the results kept so far). PassMark publishes no checksum: size and SHA-256 pinned from the
# downloaded zips (a newer upload under the same address is refused until it is pinned again). Each zip holds
# PerformanceTest/PerformanceTest_Linux_<arch> (an ELF, x86-64 / AArch64) and readme.txt. Its server refuses
# curl's default User-Agent but answers the app's. It needs ncurses 5 ("then": installed after the zip).
# ARM 32-bit has a zip too; the app does not tell ARM 32-bit machines apart, so it is not offered.
_PASSMARK_LINUX = {"arch": ["x64", "arm64"], "zip_by_arch": {
    "x64": {
        "product": "PassMark PerformanceTest Linux (x86-64)", "version": "11.0.1006",
        "url": "https://www.passmark.com/downloads/PerformanceTest_Linux_x86-64_V11.zip",
        "hosts": ["www.passmark.com"], "size": 5415378,
        "sha256": "9165f0d5d7183a9287c6be48855e0678ee768f9e282063226a2d9528eeea46dc",
        "folder": "passmark-performancetest-linux-11.0.1006",
        "exe": "PerformanceTest/PerformanceTest_Linux_x86-64", "then": "ncurses5"},
    "arm64": {
        "product": "PassMark PerformanceTest Linux (ARM64)", "version": "11.0.1006",
        "url": "https://www.passmark.com/downloads/PerformanceTest_Linux_ARM64_V11.zip",
        "hosts": ["www.passmark.com"], "size": 2267909,
        "sha256": "25aadbb1afbb093863b41da4148e3a1c8eaaff6655f034542012237bbfefea4f",
        "folder": "passmark-performancetest-linux-11.0.1006",
        "exe": "PerformanceTest/PerformanceTest_Linux_ARM64", "then": "ncurses5"},
}}
for _id in ("passmark_cpu", "passmark_memory"):
    INSTALLERS[_id] = {**INSTALLERS["passmark_performancetest"], "linux": _PASSMARK_LINUX}
for _id in ("passmark_2d", "passmark_3d"):            # graphics tests: Windows only
    INSTALLERS[_id] = INSTALLERS["passmark_performancetest"]
# PerformanceTest 12 (app/pro/passmark12.py), beside 11: both files downloaded and hashed on 2026-12-28, signed by
# PassMark. winget has no version 12 yet; the name under "winget" only tells it apart from version 11 here. The ARM64
# program is untried. A newer upload under the same address is refused until it is pinned again.
_PASSMARK_12 = {**_PASSMARK_11, "name": "PerformanceTest 12", "version": "12.0.17696.0"}
_PASSMARK_12_WINDOWS = {
    "winget": "PassMark.PerformanceTest.12", "hosts": ["www.passmark.com"], "arch": ["x64", "arm64"],
    "pinned": {
        "x64": {**_PASSMARK_12, "size_bytes": 158414336,
                "url": "https://www.passmark.com/downloads/PerformanceTest_Windows_x86-64.exe",
                "sha256": "b925a90d7ba6083a0d99195d169216ef1281e312f9e354036e2a53411e84da96"},
        "arm64": {**_PASSMARK_12, "size_bytes": 142769984,
                  "url": "https://www.passmark.com/downloads/PerformanceTest_Windows_ARM64.exe",
                  "sha256": "2340c72555c754d7a81db2a2201dba3918b2628a45d3607596db98574eb863a7"}}}
for _id in ("cpu", "cpu_single", "2d", "3d", "memory", "disk", "npu"):
    INSTALLERS[f"passmark12_{_id}"] = {"windows": _PASSMARK_12_WINDOWS}
