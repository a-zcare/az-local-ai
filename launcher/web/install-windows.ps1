param(
    [string]$AppRoot = (Join-Path $env:LOCALAPPDATA 'AZ AI Center New'),
    [string]$Distro = '',
    [string]$LinuxUser = '',
    [string]$Runtime = '',
    [switch]$SkipShortcuts,
    [switch]$SkipVenv,
    [switch]$Uninstall
)
# Installs "AZ AI Center (new)" NEXT TO the classic AZ AI Center. The classic folder
# %LOCALAPPDATA%\AZ AI Center, its launcher.ps1, AZ AI Center.exe and the
# "AZ AI Center" shortcuts are never read for writing, replaced or removed here.
$ErrorActionPreference = 'Stop'
$name = 'AZ AI Center (new)'
$classic = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'AZ AI Center')).TrimEnd('\')
$AppRoot = [IO.Path]::GetFullPath($AppRoot).TrimEnd('\')
if ($AppRoot -ieq $classic -or $classic.StartsWith($AppRoot + '\', [StringComparison]::OrdinalIgnoreCase) -or
    $AppRoot.StartsWith($classic + '\', [StringComparison]::OrdinalIgnoreCase)) {
    throw "Refusing to use the classic AZ AI Center folder: $AppRoot"
}
$marker = Join-Path $AppRoot '.az-center-new-installed'
$pythonw = Join-Path $AppRoot 'venv\Scripts\pythonw.exe'
$shell = New-Object -ComObject WScript.Shell
$links = @('Desktop', 'Programs') | ForEach-Object { Join-Path ([Environment]::GetFolderPath($_)) "$name.lnk" }
function Test-Ours([string]$link) {
    $item = $shell.CreateShortcut($link)
    $target = $item.TargetPath
    $app = Join-Path $AppRoot 'app.py'
    return ($target -and $target.StartsWith($AppRoot + '\', [StringComparison]::OrdinalIgnoreCase)) -or
        ($item.Arguments -and $item.Arguments.Contains($app))
}
# Window process without a console. The venv pythonw.exe of Python 3.13.0 re-launches the console
# python.exe (fixed upstream in 3.13.1), so Windows opens a terminal and closing it closes the window.
# The base interpreter's pythonw.exe is a true GUI program; app.py adds the venv site-packages itself.
function Get-WindowPython {
    $cfg = Join-Path $AppRoot 'venv\pyvenv.cfg'
    if (Test-Path -LiteralPath $cfg) {
        $home_ = (Get-Content -LiteralPath $cfg | Where-Object { $_ -match '^home\s*=' } | Select-Object -First 1) -replace '^home\s*=\s*', ''
        if ($home_) {
            $base = Join-Path $home_.Trim() 'pythonw.exe'
            if (Test-Path -LiteralPath $base) { return $base }
        }
    }
    return $pythonw
}

if ($Uninstall) {
    $startup = Join-Path ([Environment]::GetFolderPath('Startup')) "$name.lnk"
    foreach ($link in @($links) + @($startup)) {
        if ((Test-Path -LiteralPath $link) -and (Test-Ours $link)) { Remove-Item -LiteralPath $link -Force }
    }
    if (Test-Path -LiteralPath $marker) { Remove-Item -LiteralPath $AppRoot -Recurse -Force }
    Write-Output "$name removed. The classic AZ AI Center was not changed."
    exit 0
}
if (-not $Runtime) { throw 'Run agents/install.sh or launcher/web/install.sh from WSL; it passes -Runtime.' }
if (-not $SkipShortcuts) {
    foreach ($link in $links) {
        if ((Test-Path -LiteralPath $link) -and -not (Test-Ours $link)) { throw "Shortcut already belongs to another program: $link" }
    }
}

[void][IO.Directory]::CreateDirectory($AppRoot)
New-Item -ItemType File -Force -Path $marker | Out-Null
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'windows_bootstrap.py') -Destination (Join-Path $AppRoot 'app.py') -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'requirements-windows.txt') -Destination $AppRoot -Force
$icon = Join-Path $PSScriptRoot 'az-ai-center.ico'
if (Test-Path -LiteralPath $icon) { Copy-Item -LiteralPath $icon -Destination (Join-Path $AppRoot 'az-agents.ico') -Force }  # multi-size icon (16-256 px)
$conf = [ordered]@{ distro = $Distro; user = $LinuxUser; runtime = $Runtime } | ConvertTo-Json
[IO.File]::WriteAllText((Join-Path $AppRoot 'launcher.json'), $conf, (New-Object Text.UTF8Encoding $false))

if (-not $SkipVenv) {
    $python = $null
    foreach ($candidate in @(@('py.exe', '-3'), @('python.exe'))) {
        $exe = Get-Command $candidate[0] -ErrorAction SilentlyContinue
        if (-not $exe -or $exe.Source -like '*\WindowsApps\*') { continue }
        $probe = @($candidate | Select-Object -Skip 1) + @('-c', 'import sys; print(sys.version_info >= (3, 10))')
        if ((& $exe.Source @probe 2>$null) -eq 'True') { $python = @($exe.Source) + @($candidate | Select-Object -Skip 1); break }
    }
    if (-not $python) {
        throw 'Windows Python 3.10+ is required for the window. Install it from https://www.python.org/downloads/windows/ and run the installer again.'
    }
    if (-not (Test-Path -LiteralPath $pythonw)) {
        $pyArgs = @($python | Select-Object -Skip 1) + @('-m', 'venv', (Join-Path $AppRoot 'venv'))
        & $python[0] @pyArgs
        if ($LASTEXITCODE) { throw 'Could not create the Python environment.' }
    }
    $pip = Join-Path $AppRoot 'venv\Scripts\python.exe'
    & $pip -m pip install --disable-pip-version-check --quiet --prefer-binary -r (Join-Path $AppRoot 'requirements-windows.txt')
    if ($LASTEXITCODE) {
        Write-Warning 'pywebview could not be installed; the launcher will open in an Edge app window instead.'
    }
}

if (-not $SkipShortcuts) {
    foreach ($link in $links) {
        [void][IO.Directory]::CreateDirectory((Split-Path -Parent $link))
        $item = $shell.CreateShortcut($link)
        $item.TargetPath = Get-WindowPython
        $item.Arguments = '"' + (Join-Path $AppRoot 'app.py') + '"'
        $item.WorkingDirectory = $AppRoot
        $item.Description = 'AZ AI Center web launcher (preview, next to the classic window)'
        $ico = Join-Path $AppRoot 'az-agents.ico'
        if (Test-Path -LiteralPath $ico) { $item.IconLocation = "$ico,0" }
        $item.Save()
    }
}
Write-Output "$name installed in $AppRoot. The classic AZ AI Center was not changed."
