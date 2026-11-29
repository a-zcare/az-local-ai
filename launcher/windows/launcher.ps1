param([switch]$SelfTest, [switch]$UiTest)
. "$PSScriptRoot\..\..\release\Common.ps1"
$root = (Resolve-Path "$PSScriptRoot\..\..").Path
$settingsPath = Join-Path $script:StateRoot 'settings.json'
$actions = [ordered]@{
    'Start AI' = 'open-webui'; 'Start All' = 'all'; 'Stop All' = 'stop'
    'AI Chat' = 'open-webui'; 'Image Studio' = 'comfyui'; 'Video Studio' = 'video'
    'Voice Studio' = 'voice'; 'Codex GPT' = 'codex-gpt'; 'Codex Qwen' = 'codex-qwen'
    'AI Teacher' = 'ai-teacher'; 'Aider' = 'aider'; 'Continue / VS Code' = 'continue'
    'n8n' = 'n8n'; 'SearXNG' = 'searxng'; 'Qdrant' = 'qdrant'
    'MCP' = 'mcp'; 'LiteLLM' = 'litellm'; 'Model Manager' = 'models'
    'Status' = 'status'; 'Logs' = 'logs'; 'AI Guide' = 'guide'
    'Settings' = 'settings'; 'Update' = 'update'; 'Backup / Restore' = 'snapshot'
}
if ($SelfTest) {
    $argument = Join-Arguments @('--list','--quiet','path with space')
    if ($argument -ne '--list --quiet "path with space"' -or $actions.Count -ne 24) {
        throw 'Launcher routing or native arguments failed'
    }
    $profiles = Get-Content "$root\release\components.json" -Raw | ConvertFrom-Json
    if ('codex-qwen' -notin @(Get-ProfileComponents $profiles full)) { throw 'Invalid profile data' }
    'Launcher action map and argument checks passed.'
    return
}
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
if (!$UiTest -and !(Test-Path -LiteralPath $settingsPath)) {
    [void][Windows.Forms.MessageBox]::Show('Run Install-LocalAI.cmd first.', 'Local AI Center')
    return
}
$settings = if ($UiTest) {
    [pscustomobject]@{ Installed = [pscustomobject]@{
        components = @(Get-ProfileComponents ((Get-Content "$root\release\components.json" -Raw) | ConvertFrom-Json) 'full' |
            Where-Object { $_ -ne 'codex-gpt' }) + 'codex-gpt' + 'ai-teacher'
        model = 'qwen3:1.7b'; ports = [pscustomobject]@{ 'open-webui' = 1; 'comfyui' = 1; 'ollama' = 1 }
    } }
} else { Get-Content -LiteralPath $settingsPath -Raw -Encoding UTF8 | ConvertFrom-Json }
if (!$UiTest -and $settings.ActiveApp -and $settings.ActiveApp -ne $root) {
    $active = Join-Path $settings.ActiveApp 'launcher\windows\launcher.ps1'
    if (Test-Path -LiteralPath $active -PathType Leaf) {
        Start-Process $script:PowerShell -WindowStyle Hidden -ArgumentList (Join-Arguments @(
            '-NoProfile','-STA','-ExecutionPolicy','Bypass','-File',$active))
        return
    }
    [void][Windows.Forms.MessageBox]::Show('The active program is missing. Use Update to roll back.', 'Local AI Center')
}
$enabled = @($settings.Installed.components)
$form = New-Object Windows.Forms.Form
$form.Text = 'Local AI Center Alpha'
$form.ClientSize = [Drawing.Size]::new(672, 616)
$form.StartPosition = 'CenterScreen'
$form.FormBorderStyle = 'FixedDialog'
$form.MaximizeBox = $false
$form.Font = [Drawing.Font]::new('Segoe UI', 10)
$form.BackColor = [Drawing.Color]::FromArgb(21,25,35)
$form.ForeColor = [Drawing.Color]::White
$title = New-Object Windows.Forms.Label
$title.Text = 'Local AI Center'
$title.Font = [Drawing.Font]::new('Segoe UI', 21)
$title.SetBounds(16,12,620,42)
$form.Controls.Add($title)
$state = New-Object Windows.Forms.Label
$state.Text = "Ready to start | $($settings.Installed.model)"
$state.SetBounds(16,55,630,24)
$form.Controls.Add($state)
$progress = New-Object Windows.Forms.ProgressBar
$progress.SetBounds(16,80,640,10)
$form.Controls.Add($progress)
$output = New-Object Windows.Forms.TextBox
$output.Multiline = $true
$output.ReadOnly = $true
$output.ScrollBars = 'Vertical'
$output.Font = [Drawing.Font]::new('Consolas', 9)
$output.BackColor = [Drawing.Color]::FromArgb(33,39,53)
$output.ForeColor = [Drawing.Color]::Gainsboro
$output.SetBounds(16,471,640,140)
$form.Controls.Add($output)
$lamps = [ordered]@{}
$x = 16
foreach ($pair in @(@('ollama','Ollama'),@('open-webui','Chat'),@('comfyui','ComfyUI'),@('voice','Voice'))) {
    $lamp = New-Object Windows.Forms.Label
    $lamp.Text = "$($pair[1]): off"
    $lamp.Tag = $pair[1]
    $lamp.ForeColor = [Drawing.Color]::DarkGray
    $lamp.SetBounds($x,444,154,22)
    $lamp.Visible = [bool]($settings.Installed.ports.PSObject.Properties[$pair[0]] -and
        ($pair[0] -in $enabled -or ($pair[0] -eq 'voice' -and ($enabled | Where-Object { $_ -in @('whisper','silero','kokoro') }))))
    $lamps[$pair[0]] = $lamp
    $form.Controls.Add($lamp)
    $x += 156
}

function Start-Action([string[]]$Command, [string]$After = '', [string]$Label = '') {
    $attempts = if ($Command[0] -eq 'video') { 1 } else { 3 }
    Start-WslAction (Get-StackArguments $settings $Command) $Label $After $attempts
}

function Start-WslAction([string[]]$Arguments, [string]$Label, [string]$After = '',
                         [int]$Attempts = 1, [string]$GpuMode = '') {
    $options = @{ Arguments = $Arguments; Attempts = $Attempts; GpuMode = $GpuMode
                  GpuScript = "$($settings.LinuxRoot)/release/install-gpu.sh" }
    Start-External $script:PowerShell @('-NoProfile','-ExecutionPolicy','Bypass','-File',
        "$root\release\wsl-worker.ps1",'-Payload',(ConvertTo-WorkerPayload $options)) $Label $After
}

function Start-External([string]$Executable, [string[]]$Arguments, [string]$Label, [string]$After = '') {
    if ($script:worker) { throw 'Wait for the current operation to finish.' }
    $script:callback = $After
    $script:currentLabel = $Label
    $script:worker = Start-Worker $Executable $Arguments
    $progress.Style = 'Marquee'
    $timer.Start()
}

function Format-WslFolder([string]$Folder) {
    if ($Folder -match '^[A-Za-z]:\\') { return Get-LinuxPath $Folder }
    if ($Folder.StartsWith('/')) { return $Folder }
    throw 'Choose a Windows folder or enter an absolute Linux path.'
}

function Start-Terminal([string]$Client) {
    $directory = if ($script:teacher) { "$($settings.Data)/AI-TEACHER" }
        elseif ($settings.WorkingFolder) { Format-WslFolder $settings.WorkingFolder }
        else { "$($settings.Data)/workspace" }
    $argsList = @('launch', $Client, '--directory', $directory)
    if ($script:teacher) { $argsList += '--teacher' }
    if ($settings.FullAccess -and $Client.StartsWith('codex-')) { $argsList += '--full-access' }
    $argsList = Get-StackArguments $settings $argsList
    if (($directory -notmatch ';') -and (Get-Command wt.exe -ErrorAction SilentlyContinue)) {
        Start-Process 'wt.exe' -ArgumentList (Join-Arguments (@('new-tab','wsl.exe') + $argsList))
    } else {
        Start-Process 'wsl.exe' -ArgumentList (Join-Arguments $argsList)
    }
}

function Get-DialogFile($Dialog, [string]$Filter) {
    $Dialog.Filter = $Filter
    try { if ($Dialog.ShowDialog($form) -eq 'OK') { $Dialog.FileName } }
    finally { $Dialog.Dispose() }
}

function Save-LauncherPreferences([hashtable]$Values) {
    $lock = [Threading.Mutex]::new($false, 'Local\LocalAICenter-Alpha-Installer')
    $held = $false
    try {
        try { $held = $lock.WaitOne(0) } catch [Threading.AbandonedMutexException] { $held = $true }
        if (!$held) { throw 'Finish the current installation or update before saving settings.' }
        $current = Get-Content -LiteralPath $settingsPath -Raw -Encoding UTF8 | ConvertFrom-Json
        foreach ($field in $Values.Keys) {
            $current | Add-Member -NotePropertyName $field -NotePropertyValue $Values[$field] -Force
            $settings | Add-Member -NotePropertyName $field -NotePropertyValue $Values[$field] -Force
        }
        Write-JsonFile $settingsPath $current
    } finally {
        if ($held) { $lock.ReleaseMutex() }
        $lock.Dispose()
    }
}

function Show-Settings {
    $dialog = New-Object Windows.Forms.Form
    $dialog.Text = 'Settings'
    $dialog.ClientSize = [Drawing.Size]::new(560, 223)
    $dialog.StartPosition = 'CenterParent'
    $work = New-Object Windows.Forms.TextBox
    $work.SetBounds(12,15,444,28)
    $work.Text = $settings.WorkingFolder
    $dialog.Controls.Add($work)
    $browse = New-Object Windows.Forms.Button
    $browse.Text = 'Work folder'
    $browse.SetBounds(463,15,86,28)
    $browse.Add_Click({ $folder = Select-Folder $work.Text; if ($folder) { $work.Text = $folder } })
    $dialog.Controls.Add($browse)
    $full = New-Object Windows.Forms.CheckBox
    $full.Text = 'Allow Codex to run outside the workspace sandbox'
    $full.Checked = [bool]$settings.FullAccess
    $full.SetBounds(12,52,530,30)
    $dialog.Controls.Add($full)
    $computeLabel = New-Object Windows.Forms.Label
    $computeLabel.Text = 'Ollama compute'
    $computeLabel.SetBounds(12,99,122,26)
    $dialog.Controls.Add($computeLabel)
    $compute = New-Object Windows.Forms.ComboBox
    $compute.DropDownStyle = 'DropDownList'
    $compute.SetBounds(138,94,100,28)
    [void]$compute.Items.AddRange(@('Auto','GPU','CPU'))
    $compute.SelectedItem = if ($settings.Compute -in @('Auto','GPU','CPU')) { $settings.Compute } else { 'CPU' }
    $compute.Enabled = 'ollama' -in $enabled
    $dialog.Controls.Add($compute)
    $feedLabel = New-Object Windows.Forms.Label
    $feedLabel.Text = 'HTTPS release feed'
    $feedLabel.SetBounds(12,137,126,26)
    $dialog.Controls.Add($feedLabel)
    $feed = New-Object Windows.Forms.TextBox
    $feed.Text = $settings.UpdateFeed
    $feed.SetBounds(138,133,411,28)
    $dialog.Controls.Add($feed)
    $save = New-Object Windows.Forms.Button
    $save.Text = 'Save'
    $save.SetBounds(12,179,85,30)
    $save.Add_Click({
        if ($full.Checked -and !$settings.FullAccess) {
            $warning = 'Codex commands can access every file available to the Linux user, including mounted Windows files, and can change system state. Enable full access?'
            if ([Windows.Forms.MessageBox]::Show($dialog,$warning,'Full access','YesNo','Warning') -ne 'Yes') { return }
        }
        try { Save-LauncherPreferences @{ WorkingFolder = $work.Text.Trim(); FullAccess = $full.Checked
                                        UpdateFeed = $feed.Text.Trim() } }
        catch { [void][Windows.Forms.MessageBox]::Show($dialog,$_.Exception.Message,'Settings'); return }
        if ($compute.Enabled -and $compute.SelectedItem -ne $settings.Compute) {
            $script:pendingCompute = $compute.SelectedItem
            $mode = $compute.SelectedItem.ToLowerInvariant()
            Start-WslAction (Get-StackArguments $settings @('compute',$mode)) 'Ollama compute' 'compute' 3 $mode
        }
        $dialog.Close()
    })
    $dialog.Controls.Add($save)
    $remove = New-Object Windows.Forms.Button
    $remove.Text = 'Remove runtime'
    $remove.SetBounds(407,179,142,30)
    $remove.Add_Click({
        $message = 'Remove the local stack containers and its shortcut? Models and data will be retained.'
        if ([Windows.Forms.MessageBox]::Show($dialog,$message,'Remove runtime','YesNo','Warning') -ne 'Yes') { return }
        Start-Action @('uninstall') 'removed' 'Remove runtime'
        $dialog.Close()
    })
    $dialog.Controls.Add($remove)
    [void]$dialog.ShowDialog($form)
    $dialog.Dispose()
}

function Show-ModelManager {
    $dialog = New-Object Windows.Forms.Form
    $dialog.Text = 'Model Manager'
    $dialog.ClientSize = [Drawing.Size]::new(560, 160)
    $dialog.StartPosition = 'CenterParent'
    $choices = New-Object Windows.Forms.ComboBox
    $choices.DropDownStyle = 'DropDownList'
    $choices.SetBounds(14,16,530,29)
    $labels = [ordered]@{
        "$($settings.Installed.model) (recommended)" = $settings.Installed.model
        'Qwen 3 1.7B | Apache-2.0' = 'qwen3:1.7b'
        'Qwen 3 4B | Apache-2.0' = 'qwen3:4b'
        'Qwen 3 8B | Apache-2.0' = 'qwen3:8b'
        'BGE-M3 embeddings | MIT' = 'bge-m3:latest'
        'SDXL Base | 16 GiB RAM / 6 GiB VRAM | Open RAIL++-M' = 'SDXL Base'
        'Wan 2.1 1.3B | experimental | 24 GiB RAM / 8 GiB VRAM | Apache-2.0' = 'Wan 2.1 1.3B'
    }
    [void]$choices.Items.AddRange(@($labels.Keys))
    $choices.SelectedIndex = 0
    $dialog.Controls.Add($choices)
    $source = New-Object Windows.Forms.Label
    $source.Text = 'Import uses an Ollama or ComfyUI models folder and verifies its files.'
    $source.SetBounds(14,57,530,24)
    $dialog.Controls.Add($source)
    $options = [ordered]@{ 'Download / verify' = 'download'; 'Import' = 'import'; 'List Ollama models' = 'list' }
    $x = 14
    foreach ($option in $options.Keys) {
        $button = New-Object Windows.Forms.Button
        $button.Text = $option
        $button.Tag = $options[$option]
        $button.SetBounds($x,100,163,34)
        $button.Add_Click({
            param($sender, $eventArgs)
            try {
                $model = $labels[$choices.SelectedItem]
                $cmd = @('models')
                if ($sender.Tag -ne 'list') { $cmd += $model }
                if ($sender.Tag -eq 'import') {
                    $path = Select-Folder ''
                    if (!$path) { return }
                    $cmd += @('--source', (Format-WslFolder $path))
                }
                Start-Action $cmd '' 'Model Manager'
                $dialog.Close()
            } catch { [void][Windows.Forms.MessageBox]::Show($dialog,$_.Exception.Message,'Model Manager') }
        })
        $dialog.Controls.Add($button)
        $x += 183
    }
    [void]$dialog.ShowDialog($form)
    $dialog.Dispose()
}

function Start-Continue {
    $exe = Get-VSCode
    if (!$exe) { throw 'Repair Continue using the installer.' }
    $continue = Join-Path $script:StateRoot 'continue'
    $env:CONTINUE_GLOBAL_DIR = $continue
    $folder = if ($settings.WorkingFolder -match '^[A-Za-z]:\\') { $settings.WorkingFolder }
        else {
            $linux = if ($settings.WorkingFolder) { $settings.WorkingFolder }
                else { "$($settings.Data)/workspace" }
            "\\wsl.localhost\$script:Distro" + $linux.Replace('/','\')
        }
    Start-Process $exe -ArgumentList (Join-Arguments ((Get-ContinueArguments $continue) + @($folder)))
}

function Show-Video {
    $dialog = New-Object Windows.Forms.Form
    $dialog.Text = 'Video Studio - Wan 2.1 (experimental)'
    $dialog.ClientSize = [Drawing.Size]::new(550,185)
    $dialog.StartPosition = 'CenterParent'
    $promptLabel = New-Object Windows.Forms.Label
    $promptLabel.Text = 'Describe the video'
    $promptLabel.SetBounds(14,10,500,24)
    $dialog.Controls.Add($promptLabel)
    $prompt = New-Object Windows.Forms.TextBox
    $prompt.Multiline = $true
    $prompt.SetBounds(14,36,522,85)
    $dialog.Controls.Add($prompt)
    $submit = New-Object Windows.Forms.Button
    $submit.Text = 'Queue in ComfyUI'
    $submit.SetBounds(14,134,145,35)
    $submit.Add_Click({
        if ($prompt.Text.Trim()) {
            Start-Action @('video',$prompt.Text.Trim()) 'browser' 'Video Studio'
            $dialog.Close()
        }
    })
    $dialog.Controls.Add($submit)
    [void]$dialog.ShowDialog($form)
    $dialog.Dispose()
}

function Start-Update([string]$Mode, [string[]]$Extra = @()) {
    $callback = if ($Mode -eq 'Check') { 'update-check' } else { 'update-done' }
    Start-External $script:PowerShell (@('-NoProfile','-ExecutionPolicy','Bypass','-File',
        "$root\release\update-worker.ps1",'-Action',$Mode) + $Extra) 'Release update' $callback
}

function Show-Update {
    $dialog = New-Object Windows.Forms.Form
    $dialog.Text = 'Release update'
    $dialog.ClientSize = [Drawing.Size]::new(500,85)
    $dialog.StartPosition = 'CenterParent'
    $x = 12
    foreach ($action in @('Check','Local','Rollback')) {
        $button = New-Object Windows.Forms.Button
        $button.Tag = $action
        $button.Text = switch ($action) { 'Check' { 'Check HTTPS feed' }; 'Local' { 'Use verified ZIP' }; default { 'Roll back' } }
        $button.SetBounds($x,22,151,39)
        $button.Add_Click({
            param($sender, $eventArgs)
            try {
                switch ($sender.Tag) {
                    'Local' {
                        $archive = Get-DialogFile (New-Object Windows.Forms.OpenFileDialog) 'Release ZIP|*.zip'
                        if (!$archive) { return }
                        Start-Update Local @('-Archive',$archive)
                    }
                    'Rollback' {
                        if ([Windows.Forms.MessageBox]::Show($dialog,'Switch to the previous verified program version?',
                            'Roll back','YesNo','Question') -ne 'Yes') { return }
                        Start-Update Rollback
                    }
                    default { Start-Update Check }
                }
                $dialog.Close()
            } catch { [void][Windows.Forms.MessageBox]::Show($dialog,$_.Exception.Message,'Release update') }
        })
        $dialog.Controls.Add($button)
        $x += 163
    }
    [void]$dialog.ShowDialog($form)
    $dialog.Dispose()
}

function Show-Snapshot([string]$Label) {
    $choice = [Windows.Forms.MessageBox]::Show($form,
        'Yes creates a private backup. No restores a verified backup. Both stop this stack.',
        'Backup / Restore', 'YesNoCancel')
    if ($choice -eq 'Cancel') { return }
    $verb = if ($choice -eq 'Yes') { 'backup' } else { 'restore' }
    $picker = if ($verb -eq 'backup') { New-Object Windows.Forms.SaveFileDialog }
        else { New-Object Windows.Forms.OpenFileDialog }
    $file = Get-DialogFile $picker 'Local AI snapshot|*.tar.gz'
    if ($file) {
        if ($verb -eq 'restore' -and [Windows.Forms.MessageBox]::Show($form,
            'Replace this stack data with the selected backup?', 'Restore', 'YesNo','Warning') -ne 'Yes') { return }
        $linuxFile = Format-WslFolder $file
        Start-WslAction @('-d',$script:Distro,'-u','root','--exec','python3',
            "$($settings.LinuxRoot)/release/snapshot.py",$verb,$settings.Data,$linuxFile) $Label
    }
}

function Invoke-Action([string]$Action, [string]$Label) {
    if ($script:worker) { throw 'Wait for the current operation to finish.' }
    $script:teacher = $false
    switch ($Action) {
        { $_ -in @('codex-gpt','codex-qwen','aider','continue') } {
            Start-Action @('prepare',$Action) $Action $Label
        }
        'ai-teacher' {
            $script:teacher = $true
            if ($UiTest) { $client = 'codex-qwen' }
            elseif ($enabled -contains 'codex-gpt' -and $enabled -contains 'codex-qwen') {
                $provider = [Windows.Forms.MessageBox]::Show($form, 'Use local Qwen? Choose No for Codex GPT.',
                    'AI Teacher provider', 'YesNoCancel')
                if ($provider -eq 'Cancel') { return }
                $client = if ($provider -eq 'Yes') { 'codex-qwen' } else { 'codex-gpt' }
            } else {
                $client = @('codex-qwen','codex-gpt') | Where-Object { $_ -in $enabled } | Select-Object -First 1
            }
            if (!$client) { throw 'Install either Codex mode to use AI Teacher.' }
            Start-Action @('prepare',$client,'--teacher') $client $Label
        }
        'settings' { Show-Settings }
        'guide' { Invoke-Item -LiteralPath "$root\INSTALL.md" }
        'models' { Show-ModelManager }
        'video' { Show-Video }
        'update' { Show-Update }
        'snapshot' { Show-Snapshot $Label }
        { $_ -in @('stop','status','logs') } { Start-Action @($Action) '' $Label }
        default {
            $target = if ($Action -eq 'video') { 'comfyui' } else { $Action }
            $after = if ($Label -in @('Start AI','Start All')) { '' } else { 'browser' }
            Start-Action @('start',$target) $after $Label
        }
    }
}

$script:worker = $null
$timer = New-Object Windows.Forms.Timer
$timer.Interval = 700
$timer.Add_Tick({
    $elapsed = $script:worker.Watch.Elapsed.ToString('hh\:mm\:ss')
    $state.Text = "$script:currentLabel | $elapsed"
    $output.Text = Read-Worker $script:worker
    $output.SelectionStart = $output.Text.Length
    $output.ScrollToCaret()
    if (!$script:worker.Process.HasExited) { return }
    $timer.Stop()
    $progress.Style = 'Blocks'
    $code = $script:worker.Process.ExitCode
    $log = $script:worker.Prefix
    $script:worker.Process.Dispose()
    $script:worker = $null
    if ($code -ne 0) { $state.Text = "Failed | $elapsed | see log"; return }
    $state.Text = "Completed | $elapsed"
    try {
        switch ($script:callback) {
            'browser' {
                $line = Get-Content -LiteralPath "$log.out" -Tail 1
                $addresses = $line | ConvertFrom-Json
                $url = [string]($addresses.PSObject.Properties | Select-Object -First 1).Value
                if ($url -notmatch '^http://(?:127\.0\.0\.1|localhost):[0-9]+/') { throw 'Invalid service URL' }
                Start-Process $url
            }
            'continue' { Start-Continue }
            'update-check' {
                $release = (Get-Content -LiteralPath "$log.out" -Tail 1) | ConvertFrom-Json
                if ($release.Available) {
                    $message = "Installed: $($release.Current). Available: $($release.Candidate). Download and activate?"
                    if ([Windows.Forms.MessageBox]::Show($form,$message,'Release update','YesNo','Question') -eq 'Yes') {
                        Start-Update Download @('-ExpectedCommit',$release.Commit,'-ExpectedDigest',$release.Digest)
                    }
                } else {
                    $output.AppendText([Environment]::NewLine + 'No newer compatible release.')
                }
            }
            'update-done' {
                $state.Text = 'Program version changed | reopening launcher'
                $loader = Join-Path $settings.Project 'release\run-hidden.vbs'
                $entry = Join-Path $settings.Project 'launcher\windows\launcher.ps1'
                Start-Process "$env:WINDIR\System32\wscript.exe" -ArgumentList (Join-Arguments @($loader,$entry))
                $form.Close()
            }
            'compute' {
                Save-LauncherPreferences @{ Compute = $script:pendingCompute }
            }
            'removed' {
                $link = Join-Path $settings.Shortcuts 'Local AI Center Alpha.lnk'
                if (Test-Path -LiteralPath $link) {
                    $shell = New-Object -ComObject WScript.Shell
                    $shortcut = $shell.CreateShortcut($link)
                    $expected = Join-Arguments @("$($settings.Project)\release\run-hidden.vbs", "$($settings.Project)\launcher\windows\launcher.ps1")
                    if ($shortcut.Arguments -eq $expected -and $shortcut.TargetPath -eq "$env:WINDIR\System32\wscript.exe") {
                        Remove-Item -LiteralPath $link
                    }
                }
                $state.Text = 'Runtime removed | Data retained'
            }
            { $_ -in @('codex-gpt','codex-qwen','aider') } { Start-Terminal $_ }
        }
    } catch {
        $state.Text = 'Failed'
        $output.AppendText([Environment]::NewLine + $_.Exception.Message)
    }
})

$i = 0
foreach ($label in $actions.Keys) {
    $button = New-Object Windows.Forms.Button
    $button.Text = $label
    $button.Tag = $actions[$label]
    $button.SetBounds((16 + ($i % 3) * 217), (100 + [Math]::Floor($i / 3) * 42), 206, 37)
    $color = if ($label.StartsWith('Start')) { '#166534' } elseif ($label -eq 'Stop All') { '#991B1B' }
        elseif ($label -in @('AI Chat','Image Studio','Video Studio','Voice Studio')) { '#4338CA' } else { '#374151' }
    $button.BackColor = [Drawing.ColorTranslator]::FromHtml($color)
    $button.FlatStyle = 'Flat'
    $button.Enabled = switch ($button.Tag) {
        'video' { 'comfyui' -in $enabled }
        'voice' { [bool]($enabled | Where-Object { $_ -in @('whisper','silero','kokoro') }) }
        { $_ -in @('open-webui','comfyui','codex-gpt','codex-qwen','ai-teacher','aider','continue','n8n',
                    'searxng','qdrant','mcp','litellm') } { $_ -in $enabled }
        default { $true }
    }
    $button.Add_Click({
        param($sender, $eventArgs)
        try { Invoke-Action $sender.Tag $sender.Text }
        catch { $state.Text = 'Action unavailable'; $output.Text = $_.Exception.Message }
    })
    $form.Controls.Add($button)
    $i++
}
$form.ClientSize = [Drawing.Size]::new(672, 625)
$indicator = New-Object Windows.Forms.Timer
$indicator.Interval = 2400
$indicator.Add_Tick({
    foreach ($service in $lamps.Keys) {
        $lamp = $lamps[$service]
        if (!$lamp.Visible) { continue }
        $client = New-Object Net.Sockets.TcpClient
        try {
            $task = $client.ConnectAsync('127.0.0.1', [int]$settings.Installed.ports.$service)
            $online = $task.Wait(70) -and $client.Connected
        } catch { $online = $false }
        finally { $client.Dispose() }
        $lamp.Text = "$($lamp.Tag): " + $(if ($online) { 'listening' } else { 'offline' })
        $lamp.ForeColor = if ($online) { [Drawing.Color]::LightGreen } else { [Drawing.Color]::DarkGray }
    }
})
if ($UiTest) {
    if ($i -ne 24 -or $form.Controls.Count -lt 28) { throw 'Launcher layout incomplete' }
    function Start-Action([string[]]$Command, [string]$After, [string]$Label) {
        $script:routed = ($Command -join ' ')
    }
    function Show-Settings { $script:routed = 'settings' }
    function Show-ModelManager { $script:routed = 'models' }
    function Show-Video { $script:routed = 'video' }
    function Show-Update { $script:routed = 'update' }
    function Show-Snapshot { $script:routed = 'snapshot' }
    function Invoke-Item { $script:routed = 'guide' }
    $expected = [ordered]@{
        'Start AI' = 'start open-webui'; 'Start All' = 'start all'; 'Stop All' = 'stop'
        'AI Chat' = 'start open-webui'; 'Image Studio' = 'start comfyui'; 'Video Studio' = 'video'
        'Voice Studio' = 'start voice'; 'Codex GPT' = 'prepare codex-gpt'; 'Codex Qwen' = 'prepare codex-qwen'
        'AI Teacher' = 'prepare codex-qwen --teacher'; 'Aider' = 'prepare aider'; 'Continue / VS Code' = 'prepare continue'
        'n8n' = 'start n8n'; 'SearXNG' = 'start searxng'; 'Qdrant' = 'start qdrant'
        'MCP' = 'start mcp'; 'LiteLLM' = 'start litellm'; 'Model Manager' = 'models'
        'Status' = 'status'; 'Logs' = 'logs'; 'AI Guide' = 'guide'
        'Settings' = 'settings'; 'Update' = 'update'; 'Backup / Restore' = 'snapshot'
    }
    $script:routingFailures = @()
    $form.Add_Shown({
        try {
            foreach ($label in $expected.Keys) {
                $button = $form.Controls | Where-Object { $_ -is [Windows.Forms.Button] -and $_.Text -eq $label }
                $script:routed = $null
                if ($button) { $button.PerformClick() }
                if ($script:routed -ne $expected[$label]) { $script:routingFailures += $label }
            }
        } finally { $form.Close() }
    })
    [void]$form.ShowDialog()
    if ($script:routingFailures.Count) { throw "Launcher routing failed: $($script:routingFailures -join ', ')" }
    'PASS all 24 WinForms button events (external operations stubbed).'
} else {
    $indicator.Start()
    [void]$form.ShowDialog()
}
$indicator.Dispose()
$timer.Dispose()
$form.Dispose()
