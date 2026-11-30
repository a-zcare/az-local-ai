param(
    [string]$Distro = "Ubuntu",
    [switch]$InstallWSL
)

$ErrorActionPreference = "Stop"

Write-Host "Local AI Center - Windows Bootstrap" -ForegroundColor Cyan

function Install-UbuntuWsl {
    if ($Distro -notmatch '^[A-Za-z0-9][A-Za-z0-9_.-]*$') { throw 'Invalid WSL distribution name.' }
    Write-Host "wsl --install -d $Distro"
    Write-Host 'This step requires administrator access and may require a Windows restart.'
    if (-not $InstallWSL) {
        Write-Host 'Run this script with -InstallWSL to review and confirm installation.'
        exit 1
    }
    if ((Read-Host 'Type INSTALL to approve administrator access and a possible restart') -cne 'INSTALL') { exit 1 }
    $process = Start-Process wsl.exe -Verb RunAs -ArgumentList @('--install', '-d', $Distro) -Wait -PassThru
    if ($process.ExitCode -notin @(0, 3010)) { exit $process.ExitCode }
    Write-Host 'If Windows requests a restart, restart and run this script again. It will continue with the WSL and package checks.'
    exit 0
}

if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    Write-Host "WSL is missing." -ForegroundColor Yellow
    Install-UbuntuWsl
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
    Install-UbuntuWsl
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
