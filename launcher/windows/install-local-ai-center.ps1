param(
    [string]$AppRoot = (Join-Path $env:LOCALAPPDATA 'AZ AI Center'),
    [string]$Distro,
    [string]$LinuxUser,
    [switch]$SkipShortcuts,
    [switch]$Uninstall
)
$ErrorActionPreference = 'Stop'
$exe = Join-Path $AppRoot 'AZ AI Center.exe'
$marker = Join-Path $AppRoot '.az-center-installed'
$managed = @('AZ AI Center.exe', 'launcher.ps1', 'local-ai-center.ico', 'wsl-distro.txt', 'wsl-user.txt')
$shortcutPaths = @()
if (-not $SkipShortcuts) {
    $shell = New-Object -ComObject WScript.Shell
    foreach ($folder in @('Desktop', 'Programs')) {
        $dir = [Environment]::GetFolderPath($folder)
        if ($dir -and (Test-Path -LiteralPath $dir -PathType Container)) {
            $shortcutPaths += (Join-Path $dir 'AZ AI Center.lnk')
        }
    }
}
if ($Uninstall) {
    if (Test-Path -LiteralPath $marker) {
        foreach ($path in $shortcutPaths) {
            if ((Test-Path -LiteralPath $path) -and $shell.CreateShortcut($path).TargetPath -eq $exe) {
                Remove-Item -LiteralPath $path
            }
        }
        foreach ($file in ($managed + '.az-center-installed')) {
            $path = Join-Path $AppRoot $file
            if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path }
        }
    }
    return
}
if (-not $Distro) {
    $distros = @((& wsl.exe -l -q) -replace [char]0 | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if ($distros.Count -ne 1) { throw 'Install from the intended Windows 11 WSL2 distribution using agents/install.sh.' }
    $Distro = $distros[0]
}
[void][IO.Directory]::CreateDirectory($AppRoot)
$stage = Join-Path $AppRoot ([guid]::NewGuid().ToString())
[void][IO.Directory]::CreateDirectory($stage)
try {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'local-ai-center.ps1') -Destination (Join-Path $stage 'launcher.ps1')
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'az-agents.ico') -Destination (Join-Path $stage 'local-ai-center.ico')
    [IO.File]::WriteAllText((Join-Path $stage 'wsl-distro.txt'), $Distro)
    [IO.File]::WriteAllText((Join-Path $stage 'wsl-user.txt'), $LinuxUser)
    $compiler = Join-Path ([Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()) 'csc.exe'
    $stagedExe = Join-Path $stage 'AZ AI Center.exe'
    $icon = Join-Path $stage 'local-ai-center.ico'
    & $compiler /nologo /target:winexe "/out:$stagedExe" "/win32icon:$icon" /reference:System.Windows.Forms.dll (Join-Path $PSScriptRoot 'Center.cs')
    if ($LASTEXITCODE) { throw "Windows compiler exited with $LASTEXITCODE." }
    $backup = Join-Path $AppRoot ('backup-' + (Get-Date -Format 'yyyyMMdd-HHmmss-fff'))
    foreach ($file in $managed) {
        $target = Join-Path $AppRoot $file
        if (Test-Path -LiteralPath $target) {
            [void][IO.Directory]::CreateDirectory($backup)
            Copy-Item -LiteralPath $target -Destination $backup
        }
    }
    $published = @()
    $links = @()
    try {
        # Replace the EXE first so a running copy fails before the other files change.
        foreach ($file in $managed) {
            $source = Join-Path $stage $file
            $target = Join-Path $AppRoot $file
            if ([IO.File]::Exists($target)) { [IO.File]::Copy($source, $target, $true) }
            else { [IO.File]::Move($source, $target) }
            $published += $file
        }
        foreach ($path in $shortcutPaths) {
            if (Test-Path -LiteralPath $path) {
                $previousLink = $shell.CreateShortcut($path)
                if ($previousLink.TargetPath -ne $exe) { throw "Shortcut already belongs to another program: $path" }
            } else { $links += $path }
            $link = $shell.CreateShortcut($path)
            $link.TargetPath = $exe
            $link.Arguments = ''
            $link.WorkingDirectory = $AppRoot
            $link.IconLocation = "$exe,0"
            $link.Description = 'AZ AI Center 3.0'
            $link.Save()
        }
        [IO.File]::WriteAllText($marker, $Distro)
    } catch {
        foreach ($path in $links) {
            if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path }
        }
        foreach ($file in $published) {
            $target = Join-Path $AppRoot $file
            $previous = Join-Path $backup $file
            if (Test-Path -LiteralPath $previous) { Copy-Item -LiteralPath $previous -Destination $target }
            else { Remove-Item -LiteralPath $target }
        }
        throw
    }
} finally {
    Remove-Item -LiteralPath $stage -Recurse -Force
}
