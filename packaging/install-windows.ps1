# Install or update Annotald 2 and Treebank Studio (Windows).
#
#   Double-click install-windows.cmd (one folder up), which runs this script.
#
# Installs the newest treebankstudio-*.whl and annotald2-*.whl next to this
# script (the packages/ folder). It uses uv, a small installer for Python programs; if uv is
# missing it installs it first (from astral.sh, into %USERPROFILE%\.local\bin).
# uv brings its own Python, so nothing else is needed.
#
# Uninstall:  uv tool uninstall annotald2
#             uv tool uninstall treebankstudio
#
# (Plain ASCII on purpose: Windows PowerShell 5.1 reads a script without a
# byte-order mark in the system code page.)

$ErrorActionPreference = "Stop"
$here = Split-Path -Parent $MyInvocation.MyCommand.Path

function Newest($pattern) {
    Get-ChildItem -Path $here -Filter $pattern -File -ErrorAction SilentlyContinue |
        Sort-Object Name | Select-Object -Last 1
}

$tbs = Newest "treebankstudio-*.whl"
$ann = Newest "annotald2-*.whl"
if (-not $tbs -and -not $ann) {
    Write-Host "No treebankstudio-*.whl or annotald2-*.whl file found in $here." -ForegroundColor Red
    exit 1
}

$bin = Join-Path $env:USERPROFILE ".local\bin"
$env:Path = "$bin;$env:Path"
if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Host "Installing uv (the installer for Python programs) ..."
    try {
        Invoke-RestMethod https://astral.sh/uv/install.ps1 | Invoke-Expression
    } catch {
        Write-Host "Could not download uv: $_" -ForegroundColor Red
        Write-Host "Check the internet connection, then run install-windows.cmd again."
        exit 1
    }
    $env:Path = "$bin;$env:Path"
    if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
        Write-Host "uv was installed but cannot be found. Open a new terminal and run install-windows.cmd again." -ForegroundColor Red
        exit 1
    }
}

# uv reports progress on stderr; with "Stop", Windows PowerShell 5.1 would
# take that for a failure, so from here on the exit codes decide
$ErrorActionPreference = "Continue"
foreach ($wheel in @($tbs, $ann)) {
    if (-not $wheel) { continue }
    Write-Host "Installing $($wheel.Name) ..."
    & uv tool install --force --python 3.12 $wheel.FullName
    if ($LASTEXITCODE -ne 0) {
        Write-Host "Installing $($wheel.Name) failed (see above)." -ForegroundColor Red
        exit 1
    }
}

# make sure the folder with the commands is on the PATH of new terminals
& uv tool update-shell *> $null

Write-Host ""
Write-Host "Done. Open a new terminal and type:  annotald2 --help   (and  treebankstudio --help)"
