# Invoked from desktop.py with $action set to status, on or off.
$root = Join-Path $env:LOCALAPPDATA 'AZ AI Center New'
$name = 'AZ AI Center (new).lnk'
$link = Join-Path ([Environment]::GetFolderPath('Startup')) $name
$exe = Join-Path $root 'venv\Scripts\pythonw.exe'
$arguments = '"' + (Join-Path $root 'app.py') + '"'
$shell = New-Object -ComObject WScript.Shell
$exists = Test-Path -LiteralPath $link
$item = $shell.CreateShortcut($link)
$ours = $exists -and $item.TargetPath -ieq $exe -and $item.Arguments -eq $arguments

if ($action -eq 'status') {
    if ($ours) { 'on' } else { 'off' }
    exit
}
if ($exists -and -not $ours) { throw 'The sign-in shortcut belongs to another program.' }
if ($action -eq 'on' -and -not $ours) {
    if (!(Test-Path -LiteralPath (Join-Path $root '.az-center-new-installed')) -or
        !(Test-Path -LiteralPath $exe) -or !(Test-Path -LiteralPath (Join-Path $root 'app.py'))) {
        throw 'Install AZ AI Center (new) before enabling sign-in startup.'
    }
    $item.TargetPath = $exe
    $item.Arguments = $arguments
    $item.WorkingDirectory = $root
    $item.Save()
}
if ($action -eq 'off' -and $ours) { Remove-Item -LiteralPath $link }
$action
