param(
    [string]$Distro = "Ubuntu",
    [switch]$InstallWSL
)

$ErrorActionPreference = "Stop"

Write-Host "Local AI Center - Windows Bootstrap" -ForegroundColor Cyan

if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    Write-Host "WSL is missing." -ForegroundColor Yellow

    if ($InstallWSL) {
        wsl.exe --install -d $Distro
        exit $LASTEXITCODE
    }

    Write-Host "Run with -InstallWSL to install WSL."
    exit 1
}

$distros = @(
    wsl.exe --list --quiet |
    ForEach-Object {
        ($_ -replace "`0", "").Trim()
    } |
    Where-Object { $_ }
)

if ($distros -notcontains $Distro) {
    Write-Host "Distribution $Distro is missing."

    if ($InstallWSL) {
        wsl.exe --install -d $Distro
        exit $LASTEXITCODE
    }

    Write-Host "Run with -InstallWSL to install Ubuntu."
    exit 1
}

wsl.exe -d $Distro --exec uname -r

if ($LASTEXITCODE -ne 0) {
    throw "Unable to start WSL distribution."
}

$kernel = (
    wsl.exe -d $Distro --exec uname -r |
    Out-String
).Trim()

if ($kernel -notmatch "WSL2") {
    throw "WSL2 could not be confirmed."
}

Write-Host "WSL2: READY" -ForegroundColor Green

$linuxScript = (
    wsl.exe -d $Distro --exec wslpath -u "$PSScriptRoot/dependencies.sh" |
    Out-String
).Trim()

if ($LASTEXITCODE -ne 0) {
    throw "Unable to resolve dependency script."
}

wsl.exe -d $Distro --exec bash $linuxScript --check

if ($LASTEXITCODE -ne 0) {
    throw "Dependency check failed."
}

Write-Host "Bootstrap check completed." -ForegroundColor Green
