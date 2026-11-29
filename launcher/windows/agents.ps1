param([switch]$SelfTest)
# AZ Agents: окно Windows для запуска Claude Code, Codex и локального Qwen в WSL
# с автопереключением при лимитах (логика в agents/az-agents.sh внутри WSL).
$ErrorActionPreference = 'Stop'
$AppRoot = Join-Path $env:LOCALAPPDATA 'AZ-Agents'
$SettingsPath = Join-Path $AppRoot 'settings.json'
$Terminal = Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps\wt.exe'

function Quote-Argument([string]$Value) {
    if ($Value -and $Value -notmatch '[\s"]') { return $Value }
    '"' + [regex]::Replace($Value, '(\\*)("|$)', {
        param($m)
        $s = $m.Groups[1].Value
        if ($m.Groups[2].Value -eq '"') { return $s + $s + '\"' }
        $s + $s
    }) + '"'
}
function Join-Arguments([string[]]$Values) { ($Values | ForEach-Object { Quote-Argument $_ }) -join ' ' }
function Quote-Bash([string]$Value) { "'" + $Value.Replace("'", "'\''") + "'" }

function Convert-ToWslPath([string]$Path, [string]$Distro) {
    if ($Path -match '^\\\\wsl(\.localhost|\$)\\[^\\]+(\\.*)?$') {
        $rest = $Matches[2]; if (!$rest) { return '/' }
        return $rest.Replace('\', '/')
    }
    if ($Path -match '^([A-Za-z]):\\?(.*)$') {
        return '/mnt/' + $Matches[1].ToLower() + '/' + $Matches[2].Replace('\', '/').TrimEnd('/')
    }
    $Path
}

if ($SelfTest) {
    if ((Convert-ToWslPath 'C:\Users\a b\x' 'Ubuntu') -ne '/mnt/c/Users/a b/x') { throw 'C: path' }
    if ((Convert-ToWslPath '\\wsl.localhost\Ubuntu\home\u\p' 'Ubuntu') -ne '/home/u/p') { throw 'wsl path' }
    if ((Quote-Bash "a'b") -ne "'a'\''b'") { throw 'bash quote' }
    if ((Join-Arguments @('-lc', 'az-agents auto')) -ne '-lc "az-agents auto"') { throw 'args' }
    'AZ Agents self-test passed.'
    return
}

New-Item -ItemType Directory -Force -Path $AppRoot | Out-Null
$settings = [pscustomobject]@{ Distro = 'Ubuntu'; Dir = '~'; Full = $true }
if (Test-Path -LiteralPath $SettingsPath) {
    $saved = Get-Content -LiteralPath $SettingsPath -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($p in 'Distro', 'Dir', 'Full') { if ($null -ne $saved.$p) { $settings.$p = $saved.$p } }
}
function Save-Settings { $settings | ConvertTo-Json | Set-Content -LiteralPath $SettingsPath -Encoding UTF8 }

# Открыть вкладку терминала с командой в WSL
function Start-InWsl([string]$Title, [string]$Command) {
    $wsl = @('-d', $settings.Distro, '--cd', '~', '--', 'bash', '-lc', $Command)
    if (Test-Path -LiteralPath $Terminal) {
        # ';' — разделитель команд Windows Terminal, экранируем
        $wtArgs = (Join-Arguments (@('-w', 'new', 'new-tab', '--title', $Title, 'wsl.exe') + $wsl)).Replace(';', '\;')
        Start-Process -FilePath $Terminal -ArgumentList $wtArgs
    } else {
        Start-Process -FilePath 'wsl.exe' -ArgumentList (Join-Arguments $wsl)
    }
}
function Invoke-Wsl([string]$Command, [int]$TimeoutSeconds = 20) {
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = 'wsl.exe'
    $info.Arguments = Join-Arguments @('-d', $settings.Distro, '--', 'bash', '-lc', $Command)
    $info.UseShellExecute = $false; $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true; $info.StandardOutputEncoding = [Text.Encoding]::UTF8
    $p = [Diagnostics.Process]::Start($info)
    $out = $p.StandardOutput.ReadToEndAsync()
    if (!$p.WaitForExit($TimeoutSeconds * 1000)) { $p.Kill(); return '' }
    $out.GetAwaiter().GetResult().Replace([string][char]0, '').Trim()
}
function Agent-Command([string]$Sub) {
    $flag = if ($chkFull.Checked) { '--full' } else { '--safe' }
    $dir = $txtDir.Text.Trim(); if (!$dir) { $dir = '~' }
    $dirArg = if ($dir -eq '~' -or $dir.StartsWith('~/')) { $dir } else { Quote-Bash $dir }
    $settings.Dir = $dir; $settings.Full = $chkFull.Checked; Save-Settings
    "az-agents $Sub $flag --dir $dirArg"
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()

$bg = [Drawing.Color]::FromArgb(21, 25, 35); $panel = [Drawing.Color]::FromArgb(32, 38, 52)
$accent = [Drawing.Color]::FromArgb(64, 120, 242); $mutedColor = [Drawing.Color]::FromArgb(160, 170, 190)
$form = New-Object Windows.Forms.Form
$form.Text = 'AZ Agents'
$form.ClientSize = [Drawing.Size]::new(560, 560)
$form.StartPosition = 'CenterScreen'; $form.FormBorderStyle = 'FixedDialog'; $form.MaximizeBox = $false
$form.Font = [Drawing.Font]::new('Segoe UI', 10); $form.BackColor = $bg; $form.ForeColor = [Drawing.Color]::White
$icon = Join-Path $AppRoot 'az-agents.ico'
if (Test-Path -LiteralPath $icon) { $form.Icon = [Drawing.Icon]::new($icon) }

function Add-Label([string]$Text, [int]$X, [int]$Y, [int]$W, [int]$H, [float]$Size = 10, [bool]$Muted = $false) {
    $l = New-Object Windows.Forms.Label
    $l.Text = $Text; $l.SetBounds($X, $Y, $W, $H); $l.Font = [Drawing.Font]::new('Segoe UI', $Size)
    if ($Muted) { $l.ForeColor = $mutedColor }
    $form.Controls.Add($l); $l
}
function Add-Button([string]$Text, [int]$X, [int]$Y, [int]$W, [int]$H, [scriptblock]$OnClick, [bool]$Primary = $false) {
    $b = New-Object Windows.Forms.Button
    $b.Text = $Text; $b.SetBounds($X, $Y, $W, $H); $b.FlatStyle = 'Flat'
    $b.BackColor = if ($Primary) { $accent } else { $panel }
    $b.FlatAppearance.BorderColor = if ($Primary) { $accent } else { [Drawing.Color]::FromArgb(60, 68, 88) }
    $b.Cursor = [Windows.Forms.Cursors]::Hand
    $b.Add_Click($OnClick); $form.Controls.Add($b); $b
}

[void](Add-Label 'AZ Agents' 20 12 400 40 20)
[void](Add-Label 'Claude Code, Codex и локальный Qwen в WSL с переключением при лимитах' 22 52 520 22 9 $true)

[void](Add-Label 'Папка проекта (WSL)' 20 88 300 22 9 $true)
$txtDir = New-Object Windows.Forms.TextBox
$txtDir.SetBounds(20, 110, 420, 28); $txtDir.Text = $settings.Dir
$txtDir.BackColor = $panel; $txtDir.ForeColor = [Drawing.Color]::White; $txtDir.BorderStyle = 'FixedSingle'
$form.Controls.Add($txtDir)
[void](Add-Button 'Обзор…' 450 109 90 28 {
    $dlg = New-Object Windows.Forms.FolderBrowserDialog
    $dlg.Description = 'Папка проекта'
    if ($dlg.ShowDialog() -eq 'OK') { $txtDir.Text = Convert-ToWslPath $dlg.SelectedPath $settings.Distro }
})
$chkFull = New-Object Windows.Forms.CheckBox
$chkFull.Text = 'Полные права (без подтверждений и песочницы)'
$chkFull.SetBounds(20, 146, 420, 24); $chkFull.Checked = [bool]$settings.Full
$form.Controls.Add($chkFull)

[void](Add-Button 'Авто: Claude → Codex → Qwen' 20 182 520 48 {
    Start-InWsl 'AZ Авто' (Agent-Command 'auto')
} $true)
[void](Add-Button 'Claude' 20 240 166 38 { Start-InWsl 'Claude' (Agent-Command 'run claude') })
[void](Add-Button 'Codex (GPT)' 197 240 166 38 { Start-InWsl 'Codex' (Agent-Command 'run codex') })
[void](Add-Button 'Qwen (локально)' 374 240 166 38 { Start-InWsl 'Qwen' (Agent-Command 'run qwen') })

[void](Add-Label 'Лимиты' 20 296 200 22 9 $true)
$lblLimits = Add-Label 'Загрузка…' 20 318 520 66 9
[void](Add-Button 'Проверить лимиты сейчас' 20 388 255 34 {
    Start-InWsl 'Лимиты' "az-agents limits --probe && read -rp 'Enter, чтобы закрыть'"
})
$btnLocal = Add-Button 'Локальный ИИ: …' 285 388 255 34 {
    $target = if ($btnLocal.Tag -eq 'on') { 'off' } else { 'on' }
    $form.Cursor = [Windows.Forms.Cursors]::WaitCursor
    [void](Invoke-Wsl "az-agents local $target" 60)
    $form.Cursor = [Windows.Forms.Cursors]::Default
    Update-Status
}

[void](Add-Label 'Реорганизация GitHub' 20 438 300 22 9 $true)
[void](Add-Button 'Открыть работу' 20 460 255 34 { Start-InWsl 'Реорганизация' 'az-agents reorg' })
[void](Add-Button 'Статус' 285 460 255 34 {
    Start-InWsl 'Статус реорганизации' "az-agents reorg status && read -rp 'Enter, чтобы закрыть'"
})
$lblFoot = Add-Label "WSL: $($settings.Distro)" 20 512 520 22 8 $true

function Update-Status {
    $limits = Invoke-Wsl 'az-agents limits'
    $lblLimits.Text = if ($limits) { $limits } else { 'Не удалось получить состояние из WSL (az-agents установлен?)' }
    $local = Invoke-Wsl "az-agents local status | head -1"
    if ($local -match 'LOCAL_AI=off') { $btnLocal.Tag = 'off'; $btnLocal.Text = 'Локальный ИИ: выключен' }
    else { $btnLocal.Tag = 'on'; $btnLocal.Text = 'Локальный ИИ: включён' }
}
$form.Add_Shown({ $form.Refresh(); Update-Status })
[void]$form.ShowDialog()
