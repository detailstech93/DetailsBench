# DetailsBench: install or update on Windows with one command (PowerShell):
#
#   irm https://raw.githubusercontent.com/detailstech93/DetailsBench/master/install.ps1 | iex
#
# or double-click DetailsBench-Setup.bat (the same command), or from a copy of the project:
#   powershell -ExecutionPolicy Bypass -File install.ps1
#
# What it does (nothing else):
#   1. installs Python 3.12 when it is missing, with winget (Windows' own package manager; it takes it from its
#      official installer). It asks once first.
#   2. downloads the newest release's zip from the project's GitHub, checks its size and SHA-256 against GitHub's,
#      and puts it in %USERPROFILE%\DetailsBench (PCBM_DIR=... for another folder), or updates it there. What it
#      replaces is kept in .previous there. Git is used only for a copy made with git, or when a release has no zip.
#   3. makes its own Python environment (.venv in that folder) and installs the Python libraries in it.
#   4. adds DetailsBench to the Start menu and the desktop, then starts it (PCBM_NO_START=1: do not start it).
# It changes no system setting. Remove everything: delete the folder and the two DetailsBench shortcuts.
#
# Everything is in Install-DetailsBench, so a download cut halfway runs nothing.

function Install-DetailsBench {
    $ErrorActionPreference = "Stop"
    $repo = "https://github.com/detailstech93/DetailsBench.git"
    $dir = if ($env:PCBM_DIR) { $env:PCBM_DIR } else { Join-Path $env:USERPROFILE "DetailsBench" }

    function Say($text) { Write-Host "==> $text" -ForegroundColor Cyan }
    function Fail($text) { Write-Host "DetailsBench install stopped: $text" -ForegroundColor Red; throw $text }
    function Refresh-Path {     # winget installs change PATH for new windows only: read it again for this one
        $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" +
                    [Environment]::GetEnvironmentVariable("Path", "User")
    }
    function Find-Python {     # a real Python 3.11+, never the Microsoft Store stub in WindowsApps
        $candidates = @()
        if (Get-Command py -ErrorAction SilentlyContinue) {
            try { $candidates += (& py -3 -c "import sys; print(sys.executable)" 2>$null) } catch {}
        }
        $candidates += Get-Command python -All -ErrorAction SilentlyContinue |
                       Where-Object { $_.Source -notlike "*\WindowsApps\*" } | ForEach-Object { $_.Source }
        $candidates += Get-ChildItem "$env:LOCALAPPDATA\Programs\Python\Python3*\python.exe",
                                     "$env:ProgramFiles\Python3*\python.exe" -ErrorAction SilentlyContinue |
                       ForEach-Object { $_.FullName }
        foreach ($exe in $candidates) {
            if (-not $exe -or -not (Test-Path $exe)) { continue }
            & $exe -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" 2>$null
            if ($LASTEXITCODE -eq 0) { return $exe }
        }
        return $null
    }

    function Find-ReleaseZip {     # the newest release's own zip, with GitHub's size and SHA-256; $null when it has none
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor 3072   # TLS 1.2
            $all = Invoke-RestMethod "https://api.github.com/repos/detailstech93/DetailsBench/releases?per_page=5" -UseBasicParsing
            $newest = @($all | Where-Object { -not $_.draft })[0]
            return $newest.assets | Where-Object {
                $_.name -eq ("DetailsBench-" + $newest.tag_name.TrimStart("v") + ".zip") -and
                $_.digest -like "sha256:*" -and
                $_.browser_download_url -like "https://github.com/detailstech93/DetailsBench/releases/download/*"
            } | Select-Object -First 1
        } catch { return $null }
    }
    function Test-GitRuns {     # Smart App Control can block Git's libraries: then it is there and does not run
        if (-not (Get-Command git -ErrorAction SilentlyContinue)) { return $false }
        try { & git --version *> $null; return ($LASTEXITCODE -eq 0) } catch { return $false }
    }

    # ---- 1. Python, and Git only when it is needed --------------------------------------------------------------
    $gitRuns = Test-GitRuns
    $gitCopy = Test-Path (Join-Path $dir ".git")
    $zip = if ($gitCopy -and $gitRuns) { $null } else { Find-ReleaseZip }
    $needGit = -not $zip -and -not $gitRuns
    $python = Find-Python
    if ($needGit -or -not $python) {
        $names = @(); if ($needGit) { $names += "Git" }; if (-not $python) { $names += "Python 3.12" }
        if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
            Fail ("missing: " + ($names -join ", ") + ". winget (App Installer) is not on this PC: install " +
                  "them from https://git-scm.com/download/win and https://www.python.org/downloads/windows/, then run this again.")
        }
        $answer = Read-Host ("Missing: " + ($names -join " and ") + ". Install with winget from the official source? [Y/n]")
        if ($answer -and $answer -notmatch '^(y|yes)$') { Fail "nothing was installed (answered no)." }
        $common = @("-e", "--source", "winget", "--accept-package-agreements", "--accept-source-agreements")
        if ($needGit) {
            Say "Installing Git"
            winget install --id Git.Git @common
            Refresh-Path
            if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Fail "Git did not install (see winget's message above)." }
        }
        if (-not $python) {
            Say "Installing Python 3.12"
            # without the shared "py" launcher: an older Python for all users on the PC made its update ask for an
            # administrator, and the install waited there with no word (2026-12-27); nothing here needs it
            winget install --id Python.Python.3.12 --scope user --custom "Include_launcher=0 InstallLauncherAllUsers=0" @common
            Refresh-Path
            $python = Find-Python
            if (-not $python) { Fail "Python did not install (see winget's message above)." }
        }
    }

    # ---- 2. the app ---------------------------------------------------------------------------------------------
    $ours = $gitCopy -or (Test-Path (Join-Path $dir "build_info.json"))
    if (-not $ours -and (Test-Path $dir) -and (Get-ChildItem $dir -Force | Select-Object -First 1)) {
        Fail "$dir exists and is not this app: set PCBM_DIR to another folder."
    }
    if ($zip) {
        Say "Downloading $($zip.name) into $dir"
        $tmp = Join-Path ([IO.Path]::GetTempPath()) ("detailsbench-" + [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory $tmp | Out-Null
        try {
            $file = Join-Path $tmp "app.zip"
            $ProgressPreference = "SilentlyContinue"
            Invoke-WebRequest $zip.browser_download_url -OutFile $file -UseBasicParsing
            $sum = "sha256:" + (Get-FileHash $file -Algorithm SHA256).Hash.ToLower()
            if ((Get-Item $file).Length -ne $zip.size -or $sum -ne $zip.digest.ToLower()) {
                Fail "the downloaded file is not the one GitHub lists (size or checksum differs). Nothing was changed."
            }
            Expand-Archive $file (Join-Path $tmp "new")
            & $python -B (Join-Path $tmp "new\app\update\zip_copy.py") (Join-Path $tmp "new") $dir
            if ($LASTEXITCODE -ne 0) { Fail "the app was not put in $dir (see above)." }
        } finally {
            Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue
        }
    } elseif ($gitCopy) {
        Say "Updating the app in $dir"
        git -C $dir pull -q --ff-only
        if ($LASTEXITCODE -ne 0) { Fail "could not update $dir (changed files in it?). Nothing was removed." }
    } elseif ($ours) {
        Fail "GitHub did not answer, or its newest release has no zip. Nothing was changed: try again later."
    } else {
        Say "Downloading the app into $dir"
        git clone -q --depth 1 $repo $dir
        if ($LASTEXITCODE -ne 0) { Fail "could not download $repo." }
    }

    # ---- 3. Python environment ----------------------------------------------------------------------------------
    Say "Installing the Python libraries (in $dir\.venv, nothing system-wide)"
    $venv = Join-Path $dir ".venv\Scripts\python.exe"
    $old = $false     # made with a Python older than the libraries need: made anew (it holds only those libraries)
    if (Test-Path $venv) {
        & $venv -c "import sys; sys.exit(3 if sys.version_info < (3, 11) else 0)" 2>$null
        $old = $LASTEXITCODE -eq 3
    }
    if ($old -or -not (Test-Path $venv)) {
        & $python -m venv --clear (Join-Path $dir ".venv")
        if ($LASTEXITCODE -ne 0) { Fail "could not make the Python environment." }
    }
    & $venv -m pip install --upgrade pip
    & $venv -m pip install -r (Join-Path $dir "requirements.txt")
    if ($LASTEXITCODE -ne 0) { Fail "installing the Python libraries failed (see above). Run this again to retry." }
    # an update cut off, or Qt's own to 6.12.1, left it without PySide6/__init__.py. The check itself prints nothing: with
    # "Stop" above, Windows PowerShell ends the script at a program's first error line, 2>$null or not (GEEKOM, 2026-12-29)
    & $venv -c "import sys, importlib.util as u; s = u.find_spec('PySide6'); sys.exit(0 if s and s.origin else 3)"
    if ($LASTEXITCODE -ne 0) {
        Say "Some library files are missing: installing the libraries again"
        & $venv -m pip install --force-reinstall --no-deps -r (Join-Path $dir "requirements.txt")
        if ($LASTEXITCODE -ne 0) { Fail "installing the Python libraries failed (see above). Run this again to retry." }
    }

    # ---- 4. shortcuts -------------------------------------------------------------------------------------------
    $shell = New-Object -ComObject WScript.Shell
    $places = @([Environment]::GetFolderPath("Programs"), [Environment]::GetFolderPath("Desktop"))
    foreach ($place in $places) {
        $link = $shell.CreateShortcut((Join-Path $place "DetailsBench.lnk"))
        $link.TargetPath = Join-Path $dir "run.bat"
        $link.WorkingDirectory = $dir
        $link.Description = "Find, install, run and record PC benchmarks"
        $link.Save()
    }
    $policy = Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Control\CI\Policy" -ErrorAction SilentlyContinue
    if ($policy.VerifiedAndReputablePolicyState -eq 1) {
        Say "Smart App Control is on: Windows may block a library some tests need. The app names those tests."
    }
    Say "Done. Start it from the Start menu or the desktop (DetailsBench)."
    if (-not $env:PCBM_NO_START) {
        Say "Starting DetailsBench"
        Start-Process -FilePath (Join-Path $dir "run.bat") -WorkingDirectory $dir
    }
}

Install-DetailsBench
