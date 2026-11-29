param([string]$Source = $PSScriptRoot)
# Устанавливает окно AZ Agents: копирует его в %LOCALAPPDATA%\AZ-Agents,
# рисует иконку и создаёт ярлыки на рабочем столе и в меню «Пуск».
$ErrorActionPreference = 'Stop'
$AppRoot = Join-Path $env:LOCALAPPDATA 'AZ-Agents'
New-Item -ItemType Directory -Force -Path $AppRoot | Out-Null
Copy-Item -LiteralPath (Join-Path $Source 'agents.ps1') -Destination (Join-Path $AppRoot 'agents.ps1') -Force

Add-Type -AssemblyName System.Drawing
$iconPath = Join-Path $AppRoot 'az-agents.ico'
$bmp = New-Object Drawing.Bitmap 64, 64
$g = [Drawing.Graphics]::FromImage($bmp)
$g.SmoothingMode = 'AntiAlias'; $g.TextRenderingHint = 'AntiAliasGridFit'
$path = New-Object Drawing.Drawing2D.GraphicsPath
$r = 14; $path.AddArc(0, 0, $r, $r, 180, 90); $path.AddArc(63 - $r, 0, $r, $r, 270, 90)
$path.AddArc(63 - $r, 63 - $r, $r, $r, 0, 90); $path.AddArc(0, 63 - $r, $r, $r, 90, 90); $path.CloseFigure()
$g.FillPath((New-Object Drawing.SolidBrush ([Drawing.Color]::FromArgb(64, 120, 242))), $path)
$fmt = New-Object Drawing.StringFormat; $fmt.Alignment = 'Center'; $fmt.LineAlignment = 'Center'
$g.DrawString('AZ', (New-Object Drawing.Font('Segoe UI', 22, [Drawing.FontStyle]::Bold)), [Drawing.Brushes]::White,
    (New-Object Drawing.RectangleF(0, 0, 64, 64)), $fmt)
$g.Dispose()
$icon = [Drawing.Icon]::FromHandle($bmp.GetHicon())
$fs = [IO.File]::Create($iconPath); $icon.Save($fs); $fs.Close()

$shell = New-Object -ComObject WScript.Shell
$targets = @(
    (Join-Path ([Environment]::GetFolderPath('Desktop')) 'AZ Agents.lnk'),
    (Join-Path ([Environment]::GetFolderPath('Programs')) 'AZ Agents.lnk')
)
foreach ($t in $targets) {
    $lnk = $shell.CreateShortcut($t)
    $lnk.TargetPath = Join-Path $PSHOME 'powershell.exe'
    $lnk.Arguments = "-NoProfile -STA -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$AppRoot\agents.ps1`""
    $lnk.WorkingDirectory = $AppRoot
    $lnk.IconLocation = "$iconPath,0"
    $lnk.Description = 'Claude Code, Codex и Qwen в WSL с переключением при лимитах'
    $lnk.Save()
    "Ярлык: $t"
}
