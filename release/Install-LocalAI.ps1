param(
    [switch]$Resume,
    [switch]$DryRun,
    [switch]$UiTest,
    [ValidateSet('Auto','GPU','CPU')][string]$Compute = 'Auto',
    [ValidateSet('lite','standard','developer','creative','full','custom')]
    [string]$Profile = 'standard'
)
. "$PSScriptRoot\Common.ps1"
$profiles = Get-Content "$PSScriptRoot\components.json" -Raw | ConvertFrom-Json
if ($DryRun) {
    $info = Get-HostInfo
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($env:LOCALAPPDATA))
    $wslFailure = $null
    $wsl = try { Invoke-WslTransport @('--list','--quiet') -AllowFailure }
        catch { $wslFailure = $_.Exception.Message; [pscustomobject]@{ Code = 124 } }
    $packageRoot = Split-Path $PSScriptRoot
    $manifest = if (Test-Path -LiteralPath (Join-Path $packageRoot 'release-manifest.json')) {
        Test-ReleaseManifest $packageRoot
    }
    [pscustomobject]@{
        Mode = 'Dry run'; Profile = $Profile; HostInfo = $info
        PackageVerified = [bool]$manifest
        PackageFiles = if ($manifest) { @($manifest.files.PSObject.Properties).Count } else { 0 }
        Components = @(Get-ProfileComponents $profiles $Profile | Sort-Object -Unique)
        Distro = $script:Distro; WslExitCode = $wsl.Code; WslFailure = $wslFailure; Compute = $Compute
        DefaultDriveFreeGiB = [Math]::Round($drive.AvailableFreeSpace / 1GB, 1)
        WindowsReady = ($info.Arch -eq 'AMD64' -and $info.Build -ge 22000 -and $info.Virtual -and $info.Ram -ge 8)
    } | ConvertTo-Json -Depth 5
    return
}
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
$request = Join-Path $script:StateRoot 'pending.json'
if (!$UiTest) { [void][IO.Directory]::CreateDirectory($script:StateRoot) }
$saved = if (!$UiTest -and (Test-Path -LiteralPath $request)) { Get-Content -LiteralPath $request -Raw | ConvertFrom-Json }
$form = New-Object Windows.Forms.Form
$form.Text = 'Local AI Center Alpha - Setup'
$form.ClientSize = [Drawing.Size]::new(750, 655)
$form.StartPosition = 'CenterScreen'
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.Font = [Drawing.Font]::new('Segoe UI', 10)
$info = Get-HostInfo

function Add-Label($Text, $X, $Y, $Width) {
    $control = New-Object Windows.Forms.Label
    $control.Text = $Text
    $control.SetBounds($X,$Y,$Width,24)
    $form.Controls.Add($control)
}
Add-Label "Windows build $($info.Build) | RAM $($info.Ram) GiB | Virtualization $($info.Virtual)" 16 12 715
$video = if ($info.Vram) { "$($info.Vram) GiB NVIDIA VRAM" } else { 'VRAM unavailable' }
Add-Label "$($info.Gpu) | $video" 16 36 715

Add-Label 'Profile' 16 70 110
$presets = New-Object Windows.Forms.ComboBox
$presets.DropDownStyle = 'DropDownList'
$presets.SetBounds(135,68,175,28)
[void]$presets.Items.AddRange(@('Lite','Standard','Developer','Creative','Full','Custom'))
$form.Controls.Add($presets)
Add-Label 'Ollama compute' 336 70 125
$computeMode = New-Object Windows.Forms.ComboBox
$computeMode.DropDownStyle = 'DropDownList'
$computeMode.SetBounds(465,68,100,28)
[void]$computeMode.Items.AddRange(@('Auto','GPU','CPU'))
$computeMode.SelectedItem = if ($saved.Compute -in @('Auto','GPU','CPU')) { $saved.Compute } else { $Compute }
$form.Controls.Add($computeMode)
$hint = New-Object Windows.Forms.ToolTip
$hint.SetToolTip($computeMode, "GPU requires NVIDIA CUDA in WSL2. Auto falls back to CPU. $($info.GpuSupport)")
$checks = New-Object Windows.Forms.CheckedListBox
$checks.CheckOnClick = $true
$checks.Font = [Drawing.Font]::new('Segoe UI', 9)
$checks.MultiColumn = $true
$checks.ColumnWidth = 225
$checks.SetBounds(16,108,714,132)
$names = @(Get-ProfileComponents $profiles full | Sort-Object -Unique) + 'ai-teacher'
[void]$checks.Items.AddRange($names)
$form.Controls.Add($checks)
$presets.Add_SelectedIndexChanged({
    $choice = $presets.SelectedItem.ToLowerInvariant()
    if ($choice -eq 'custom') { return }
    $members = @(Get-ProfileComponents $profiles $choice)
    for ($i = 0; $i -lt $checks.Items.Count; $i++) {
        $checks.SetItemChecked($i, $checks.Items[$i] -in $members)
    }
})
$presets.SelectedItem = if ($saved) { $saved.Profile } else { 'Standard' }
if ($saved) {
    for ($i = 0; $i -lt $checks.Items.Count; $i++) {
        $checks.SetItemChecked($i, $checks.Items[$i] -in $saved.Components)
    }
}

$fields = @{}
$folders = [ordered]@{
    Project = @('Program files', (Join-Path $script:StateRoot 'app'))
    Vhd = @('WSL virtual disk', (Join-Path $script:StateRoot 'wsl'))
    Data = @('WSL data path', '/home/lac/data')
    Shortcuts = @('Shortcut folder', [Environment]::GetFolderPath('DesktopDirectory'))
    Teacher = @('AI Teacher clone', '')
}
$y = 250
foreach ($key in $folders.Keys) {
    Add-Label $folders[$key][0] 16 ($y+4) 122
    $box = New-Object Windows.Forms.TextBox
    $box.Text = if ($saved) { $saved.$key } else { $folders[$key][1] }
    $box.SetBounds(145,$y,490,27)
    $form.Controls.Add($box)
    $fields[$key] = $box
    if ($key -ne 'Data') {
        $button = New-Object Windows.Forms.Button
        $button.Text = 'Browse'
        $button.SetBounds(643,$y,87,27)
        $button.Tag = $box
        $button.Add_Click({
            param($sender, $eventArgs)
            $selected = Select-Folder $sender.Tag.Text
            if ($selected) { $sender.Tag.Text = $selected }
        })
        $form.Controls.Add($button)
    }
    $y += 34
}
$start = New-Object Windows.Forms.Button
$start.Text = 'Install / Resume'
$start.SetBounds(16,425,150,34)
$form.Controls.Add($start)
$logs = New-Object Windows.Forms.Button
$logs.Text = 'Log folder'
$logs.SetBounds(175,425,100,34)
$logs.Add_Click({ $path = Join-Path $script:StateRoot 'logs'; if (Test-Path $path) { Invoke-Item -LiteralPath $path } })
$form.Controls.Add($logs)
$state = New-Object Windows.Forms.Label
$state.SetBounds(286,431,440,26)
$state.Text = 'Ready'
$form.Controls.Add($state)
$progress = New-Object Windows.Forms.ProgressBar
$progress.SetBounds(16,465,714,15)
$progress.Maximum = 6
$form.Controls.Add($progress)
$output = New-Object Windows.Forms.TextBox
$output.Multiline = $true
$output.ReadOnly = $true
$output.ScrollBars = 'Vertical'
$output.SetBounds(16,488,714,149)
$form.Controls.Add($output)
$timer = New-Object Windows.Forms.Timer
$timer.Interval = 700
$script:worker = $null
$start.Add_Click({
    try {
        $desired = [ordered]@{ Profile = [string]$presets.SelectedItem; Components = @($checks.CheckedItems); Compute = [string]$computeMode.SelectedItem }
        foreach ($key in $fields.Keys) { $desired[$key] = $fields[$key].Text.Trim() }
        Write-JsonFile $request $desired
        $script:worker = Start-Worker $script:PowerShell @('-NoProfile','-ExecutionPolicy','Bypass',
            '-File', "$PSScriptRoot\install-worker.ps1", '-Request', $request)
        $start.Enabled = $false
        $progress.Value = 0
        $timer.Start()
    } catch {
        $output.Text = $_.Exception.Message
    }
})
$timer.Add_Tick({
    $output.Text = Read-Worker $script:worker
    $output.SelectionStart = $output.Text.Length
    $output.ScrollToCaret()
    $stage = [regex]::Matches([string](Get-Content -LiteralPath "$($script:worker.Prefix).out" -Raw -ErrorAction SilentlyContinue), '\[(\d)/6\] ([^\r\n]+)')
    if ($stage.Count) {
        $last = $stage[$stage.Count - 1]
        $progress.Value = [int]$last.Groups[1].Value
        $state.Text = "$($last.Groups[2].Value)   $($script:worker.Watch.Elapsed.ToString('hh\:mm\:ss'))"
    }
    if ($script:worker.Process.HasExited) {
        $timer.Stop()
        $start.Enabled = $true
        $state.Text = switch ($script:worker.Process.ExitCode) {
            0 { 'Installed' }
            10 { 'Restart Windows to continue' }
            default { 'Installation interrupted - see log' }
        }
        $script:worker.Process.Dispose()
    }
})
if ($Resume -and $saved) { $form.Add_Shown({ $start.PerformClick() }) }
if ($UiTest) {
    $form.CreateControl()
    if ($names.Count -ne 19 -or $fields.Count -ne 5) { throw 'Installer WinForms controls incomplete' }
    'Installer WinForms controls initialized.'
} else {
    [void]$form.ShowDialog()
}
$timer.Dispose()
$form.Dispose()
