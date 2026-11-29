param([string]$AppRoot = (Join-Path $env:LOCALAPPDATA 'AZ AI Center'), [switch]$SkipShortcuts)
$ErrorActionPreference = 'Stop'
$compiler = Join-Path ([Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()) 'csc.exe'
$exe = Join-Path $AppRoot 'AZ AI Center.exe'
$icon = Join-Path $AppRoot 'local-ai-center.ico'
& $compiler /nologo /target:winexe "/out:$exe" "/win32icon:$icon" /reference:System.Windows.Forms.dll (Join-Path $AppRoot 'Center.cs')
if ($LASTEXITCODE) { throw "Compiler exited with $LASTEXITCODE" }
if ($SkipShortcuts) { return }
$shell = New-Object -ComObject WScript.Shell
foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
    $names = @('AZ AI Center.lnk')
    $legacy = Join-Path $dir 'AZ Agents.lnk'
    if (Test-Path -LiteralPath $legacy) {
        $oldLink = $shell.CreateShortcut($legacy)
        $oldScript = Join-Path $env:USERPROFILE 'AZ-Agents\agents.ps1'
        if ($oldLink.Arguments -like "*`"$oldScript`"*") { $names += 'AZ Agents.lnk' }
    }
    foreach ($name in $names) {
        $link = $shell.CreateShortcut((Join-Path $dir $name))
        $link.TargetPath = $exe
        $link.Arguments = ''
        $link.WorkingDirectory = $AppRoot
        $link.IconLocation = "$exe,0"
        $link.Description = 'AZ AI Center 3.0'
        $link.Save()
    }
}
