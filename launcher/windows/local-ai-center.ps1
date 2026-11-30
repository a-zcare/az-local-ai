param([switch]$SmokeTest)
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$form = New-Object System.Windows.Forms.Form
$form.Text = "AZ AI Center 3.0"
$form.ClientSize = New-Object System.Drawing.Size(650,850)
$form.AutoScroll = $false
$form.AutoScaleMode = [System.Windows.Forms.AutoScaleMode]::Dpi
$appIcon = Join-Path $PSScriptRoot 'local-ai-center.ico'
$form.Icon = if (Test-Path -LiteralPath $appIcon) { New-Object System.Drawing.Icon($appIcon) } else { [System.Drawing.SystemIcons]::Application }
$form.StartPosition = "CenterScreen"
$form.FormBorderStyle = "FixedDialog"
$form.MaximizeBox = $false
$form.BackColor = [System.Drawing.Color]::FromArgb(21,25,35)
$form.ForeColor = [System.Drawing.Color]::White
$form.Font = New-Object System.Drawing.Font("Segoe UI",10)

$script:wslDistroArgs = @()
$distroFile = Join-Path $PSScriptRoot 'wsl-distro.txt'
if (Test-Path -LiteralPath $distroFile) {
    $distro = [IO.File]::ReadAllText($distroFile).Trim()
    if ($distro) { $script:wslDistroArgs = @('--distribution', $distro) }
}
$userFile = Join-Path $PSScriptRoot 'wsl-user.txt'
if (Test-Path -LiteralPath $userFile) {
    $linuxUser = [IO.File]::ReadAllText($userFile).Trim()
    if ($linuxUser) { $script:wslDistroArgs += @('--user', $linuxUser) }
}
$script:sessions = @{}
$script:worker = $null
$script:pendingUrl = ''
$script:pendingHealth = ''
$script:deadline = [datetime]::MinValue
$script:outTask = $null
$script:errTask = $null
$script:action = ''
function Normalize-Output([string]$value) {
    return ($value -replace '\r\n|\r|\n', "`r`n")
}
function Show-Output($title,$output) {
    $window = New-Object System.Windows.Forms.Form
    $window.Text = $title
    $window.Size = New-Object System.Drawing.Size(900,650)
    $window.BackColor=$form.BackColor
    $window.StartPosition='CenterScreen'
    $header=New-Object System.Windows.Forms.Label
    $header.Dock='Top'; $header.Height=44; $header.Text=$title
    $header.Font=New-Object System.Drawing.Font('Segoe UI',16)
    $header.ForeColor=[Drawing.Color]::White
    $text=New-Object System.Windows.Forms.RichTextBox
    $text.Dock='Fill'; $text.ReadOnly=$true; $text.WordWrap=$false
    $text.Font=New-Object System.Drawing.Font('Consolas',10)
    $text.BackColor=$form.BackColor; $text.ForeColor=[Drawing.Color]::Gainsboro
    $bar=New-Object System.Windows.Forms.Button
    $bar.Text='Copy report'; $bar.Dock='Bottom'; $bar.Height=36
    $bar.Add_Click({ if ($text.TextLength) { [System.Windows.Forms.Clipboard]::SetText($text.Text) } }.GetNewClosure())
    $window.Controls.Add($text); $window.Controls.Add($bar); $window.Controls.Add($header)
    foreach ($line in ((Normalize-Output $output) -split '\r\n')) {
        $text.SelectionColor=if ($line -match '^=====') {[Drawing.Color]::LightSkyBlue} elseif ($line -match '(?i)\b(error|failed|traceback)\b') {[Drawing.Color]::Salmon} elseif ($line -match '(?i)\b(warning|waiting)\b') {[Drawing.Color]::Gold} else {[Drawing.Color]::Gainsboro}
        $text.AppendText($line+"`r`n")
    }
    $text.Select(0,0); $text.ScrollToCaret()
    [void]$window.ShowDialog($form); $window.Dispose()
}
function Show-SystemStatus([string]$output) {
    $lines=@('===== SERVICE STATUS =====','Service              Port    State','-------------------------------------------')
    foreach ($name in $script:ports.Keys) {
        $status=if ($script:online[$name] -and $script:ready[$name]) {'Ready'} elseif ($script:online[$name]) {'Waiting'} elseif ($script:online.ContainsKey($name)) {'Offline'} else {'Unknown'}
        $lines+=('{0,-20} {1,-7} {2}' -f $name,$script:ports[$name],$status)
    }
    $lines+=@('','===== RESOURCE DETAILS =====','')
    Show-Output 'System Status' (($lines -join "`r`n")+"`r`n"+$output)
}
$script:logPath = Join-Path $PSScriptRoot 'launcher.log'
$script:retired = New-Object System.Collections.ArrayList
$script:current = $null
$script:next = $null
$script:online = @{}
$script:ready = @{}
$script:httpTasks = @{}
$script:healthDue = @{}
Add-Type -AssemblyName System.Net.Http
$handler = New-Object System.Net.Http.HttpClientHandler
$handler.UseProxy = $false
$script:http = New-Object System.Net.Http.HttpClient($handler)
$script:http.Timeout = [TimeSpan]::FromSeconds(3)
$script:healthPaths = @{Ollama='/api/tags'; 'Open WebUI'='/health'; ComfyUI='/system_stats'; LiteLLM='/health/readiness'; MCP='/docs'; Qdrant='/'; n8n='/healthz'; SearXNG='/'}
$script:targets = @{
    start=@('Ollama','Open WebUI','LiteLLM','MCP','Qdrant','n8n','SearXNG')
    all=@('Ollama','Open WebUI','LiteLLM','MCP','Qdrant','n8n','SearXNG','ComfyUI')
    restart=@('Ollama','Open WebUI','LiteLLM','MCP','Qdrant','n8n','SearXNG')
    stop=@('Open WebUI','LiteLLM','MCP','Qdrant','n8n','SearXNG','ComfyUI')
    'only-chat'=@('Ollama','Open WebUI','MCP','Qdrant','SearXNG')
    'images-async'=@('ComfyUI'); 'only-n8n'=@('n8n'); 'only-search'=@('SearXNG'); 'only-qdrant'=@('Qdrant'); 'only-litellm'=@('Ollama','LiteLLM'); 'only-mcp'=@('MCP'); 'only-ollama'=@('Ollama')
}
function Write-Log($message) { Add-Content -LiteralPath $script:logPath -Value ("$(Get-Date -Format s) $message") -Encoding UTF8 }
function Run-AI {
    param([string]$Action,[string]$Url='', [string]$Health='')
    if ($Action -eq 'dev') {
        if ($script:sessions.ContainsKey('Aider') -and -not $script:sessions['Aider'].HasExited) { return }
        $project = Convert-ToWslPath $agentDir.Text.Trim()
        if (-not $project) { $project = '~' }
        $backend = $script:azAgents + ' aider --dir ' + (Quote-Bash $project)
        $script:sessions['Aider'] = Start-Process wsl.exe -PassThru -ArgumentList (Join-Args ($script:wslDistroArgs + @('--exec','/bin/bash','-lc',$backend)))
        return
    }
    if ($Action -eq 'images') { $Action='images-async' }
    if ($script:current) {
        if (-not $script:current.Exited) { [void]$script:retired.Add($script:current) }
        $script:current=$null
    }
    $script:next=@{Action=$Action; Url=$Url.Replace('localhost','127.0.0.1'); Health=$Health.Replace('localhost','127.0.0.1')}
    $state.Text="Starting: $Action"
    $detail.Text="Preparing operation..."
    $progress.Visible=$true


}
function Start-App($Action,$Url,$Health) { Run-AI $Action $Url $Health }
function Finish-Operation($message) {
    $state.Text=$message
    $progress.Visible=$false

    $detail.Text=''
    Write-Log $message
    $script:current=$null
}
function Open-Browser([string]$url) {
    $psi=New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName='explorer.exe'
    $psi.Arguments=$url
    $psi.UseShellExecute=$true
    [void][System.Diagnostics.Process]::Start($psi)
}
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 500
$timer.Add_Tick({
    try {
        foreach ($old in @($script:retired.ToArray())) {
            if ($old.Process.HasExited -and $old.OutTask.IsCompleted -and $old.ErrTask.IsCompleted) {
                Write-Log "Superseded $($old.Action): exit=$($old.Process.ExitCode) $($old.OutTask.Result) $($old.ErrTask.Result)"
                $old.Process.Dispose(); $script:retired.Remove($old)
            }
        }
        if (-not $script:current) {
            if (-not $script:next) { return }
            $next=$script:next; $script:next=$null
            $action=$next.Action
            if (-not $script:targets.ContainsKey($action) -and $action -notin @('status','logs','help')) { throw "Unknown action: $action" }
            $psi=New-Object System.Diagnostics.ProcessStartInfo
            $psi.FileName='wsl.exe'
            $psi.Arguments = Join-Args ($script:wslDistroArgs + @('--exec', '/bin/bash', '-lc', ($script:azAgents + ' stack ' + $action)))
            $psi.UseShellExecute=$false
            $psi.CreateNoWindow=$true
            $psi.RedirectStandardOutput=$true
            $psi.RedirectStandardError=$true
            $proc=New-Object System.Diagnostics.Process
            $proc.StartInfo=$psi
            if (-not $proc.Start()) { throw 'Cannot start WSL' }
            $script:current=@{Action=$action; Url=$next.Url; Health=$next.Health; Process=$proc; OutTask=$proc.StandardOutput.ReadToEndAsync(); ErrTask=$proc.StandardError.ReadToEndAsync(); Started=[datetime]::Now; Exited=$false; BrowserOpened=$false; Code=$null}
            $progress.Visible=$true


            Write-Log "Started $action PID=$($proc.Id)"
        }
        $op=$script:current
        $elapsed=[int]([datetime]::Now-$op.Started).TotalSeconds
        $names=@($script:targets[$op.Action] | Where-Object { $_ })
        $waiting=@($names | Where-Object { $_ -notin $op.Skipped } | Where-Object { if ($op.Action -eq 'stop') { -not $script:online.ContainsKey($_) -or $script:online[$_] } else { -not ($script:online[$_] -and $script:ready[$_]) } })
        $state.Text="$($op.Action) | ${elapsed}s"

        $detail.Text=if ($waiting.Count) { 'Waiting: '+($waiting -join ', ') } else { 'Checking command completion...' }
        if (-not $op.Exited -and $op.Process.HasExited -and $op.OutTask.IsCompleted -and $op.ErrTask.IsCompleted) {
            $op.Process.WaitForExit()
            $op.Code=$op.Process.ExitCode
            $output=(Normalize-Output $op.OutTask.Result)+"`r`n"+(Normalize-Output $op.ErrTask.Result)
            $op.Skipped = @($output -split '\r?\n' | Where-Object { $_ -like 'AZ_STACK_SKIP=*' } | ForEach-Object { $_.Substring(14) })
            Write-Log "$($op.Action) exit=$($op.Code)`r`n$output"
            $op.Process.Dispose()
            $op.Exited=$true
            if ($op.Action -in @('status','logs','help')) {
                if ($op.Action -eq 'logs') { $output += "`r`n===== LAUNCHER =====`r`n"+((Get-Content $script:logPath -Tail 100) -join "`r`n") }
                Finish-Operation "Diagnostics exit=$($op.Code)"
                if ($op.Action -eq 'status') { Show-SystemStatus $output } else { Show-Output "Server Logs" $output }
                return
            }
        }
        if ($op.Exited -and $op.Code -eq 3) {
            Finish-Operation 'Local AI setup needed'
            Show-Output 'Local AI setup' $output.Trim()
            return
        }
        if ($op.Exited -and $op.Code -ne 0) {
            Finish-Operation "Failed: $($op.Action), exit $($op.Code)"
            Show-Output 'Local AI service' $output.Trim()
            return
        }
        if ($op.Exited -and $op.Url -and -not $op.BrowserOpened) {
            $port=([uri]$op.Url).Port
            $name=@($script:ports.Keys | Where-Object { $script:ports[$_] -eq $port })[0]
            if ($name -and $script:online[$name] -and $script:ready[$name]) {
                Open-Browser $op.Url
                $op.BrowserOpened=$true
                if (-not $op.Exited) { [void]$script:retired.Add($op) }
                Finish-Operation "Opened: $($op.Url)"
                return
            }
        }
        if ($op.Exited -and $waiting.Count -eq 0 -and (-not $op.Url -or $op.BrowserOpened)) {
            Finish-Operation "Completed: $($op.Action) in ${elapsed}s"
            return
        }
        if ($elapsed -ge $(if ($op.Action -in @('all','images-async')) { 300 } else { 90 })) {
            if (-not $op.Exited) { [void]$script:retired.Add($op) }
            Finish-Operation "Timeout: $($op.Action) - see Logs"
        }
    } catch {
        Write-Log ($_ | Out-String)
        if (-not $script:current -or $script:current.Exited) { Finish-Operation 'Launcher error - see Logs' }
        else { [void]$script:retired.Add($script:current); Finish-Operation 'Launcher error - see Logs' }
    }
})
function Add-Label {
    param($Text,$X,$Y,$Size)

    $label = New-Object System.Windows.Forms.Label
    $label.Text = $Text
    $label.Location = New-Object System.Drawing.Point($X,$Y)
    $label.AutoSize = $false
    $label.Size = New-Object System.Drawing.Size(610, $(if ($Size -ge 19) { 34 } else { 24 }))
    $label.Font = New-Object System.Drawing.Font("Segoe UI",$Size)
    $form.Controls.Add($label)
}

function Add-Button {
    param($Text,$X,$Y,$W,$Color,$Action)

    $button = New-Object System.Windows.Forms.Button
    $button.Text = $Text
    $button.Location = New-Object System.Drawing.Point($X,$Y)
    $button.Size = New-Object System.Drawing.Size($W,34)
    $button.FlatStyle = "Flat"
    $button.FlatAppearance.BorderSize = 0
    $button.BackColor = [System.Drawing.ColorTranslator]::FromHtml($Color)
    $button.ForeColor = [System.Drawing.Color]::White
    $button.Cursor = [System.Windows.Forms.Cursors]::Hand
    $button.Add_Click($Action)
    $form.Controls.Add($button)
}

Add-Label "AZ AI CENTER 3.0" 20 12 19
Add-Label "Windows / WSL / Ollama / Claude / Codex" 22 46 9

Add-Label "SERVER CONTROL" 20 220 10

# Ряд управления: 5 кнопок по 114 px (Start Ollama раньше стоял на y=202 и залезал под панель статуса)
Add-Button "Start Ollama" 20 248 114 "#374151" { Run-AI "only-ollama" }

Add-Button "Start AI" 144 248 114 "#166534" {
    Run-AI "start"
}

Add-Button "Start ALL" 268 248 114 "#166534" {
    Run-AI "all"
}

Add-Button "Restart AI" 392 248 114 "#374151" {
    Run-AI "restart"
}

Add-Button "Stop AI" 516 248 114 "#991B1B" {
    $answer = [System.Windows.Forms.MessageBox]::Show(
        "Stop local AI services and unload local models? Shared Ollama stays running.",
        "Confirm",
        "YesNo"
    )
    if ($answer -eq "Yes") {
        Run-AI "stop"
    }
}

Add-Label "APPLICATIONS" 20 294 10

Add-Button "AI Chat" 20 322 196 "#1D4ED8" {
    Start-App "only-chat" "http://localhost:3001" "http://localhost:3001/health"
}

Add-Button "ComfyUI - Images" 227 322 196 "#6D28D9" {
    Start-App "images" "http://localhost:8190" "http://localhost:8190/system_stats"
}

Add-Button "Aider - Developer" 434 322 196 "#374151" {
    Run-AI "dev"
}

Add-Button "VS Code - Continue" 20 362 196 "#374151" {
    $project = Convert-ToWslPath $agentDir.Text.Trim()
    if (-not $project) { $project = '~' }
    $backend = 'cd ' + (Quote-Bash $project) + ' && ' + $script:azAgents + ' skills apply-continue && exec code .'
    if ($project -eq '~') { $backend = 'cd "$HOME" && ' + $script:azAgents + ' skills apply-continue && exec code .' }
    if ($project -like '~/*') { $backend = 'cd "$HOME"/' + (Quote-Bash $project.Substring(2)) + ' && ' + $script:azAgents + ' skills apply-continue && exec code .' }
    Start-InWsl 'Continue' $backend
}

Add-Button "n8n - Automation" 227 362 196 "#374151" {
    Start-App "only-n8n" "http://localhost:5678" "http://localhost:5678/healthz"
}

Add-Button "SearXNG - Search" 434 362 196 "#374151" {
    Start-App "only-search" "http://localhost:8888" "http://localhost:8888"
}

Add-Button "Qdrant - Database" 20 402 196 "#374151" {
    Start-App "only-qdrant" "http://localhost:6333/dashboard" "http://localhost:6333/"
}

Add-Button "LiteLLM - API" 227 402 196 "#374151" {
    Start-App "only-litellm" "http://localhost:4000/ui/" "http://localhost:4000/health/readiness"
}

Add-Button "MCP - Tools" 434 402 196 "#374151" { Start-App "only-mcp" "http://localhost:8010/docs" "http://localhost:8010/docs" }
# ===== AI AGENTS: Claude / Codex / Qwen с переключением при лимитах (az-agents в WSL) =====
$script:agentSettingsPath = Join-Path $PSScriptRoot 'agents.json'
$script:agentSettings = [pscustomobject]@{ Dir = '~' }
if (Test-Path -LiteralPath $script:agentSettingsPath) {
    try {
        $saved = Get-Content -LiteralPath $script:agentSettingsPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if ($saved.Dir) { $script:agentSettings.Dir = $saved.Dir }
    } catch { Write-Log "agents.json: $($_.Exception.Message)" }
}
$script:terminal = Join-Path $env:LOCALAPPDATA 'Microsoft\WindowsApps\wt.exe'
$script:azAgents = '"$HOME/.local/bin/az-agents"'
function Quote-Arg([string]$v) {
    if ($v -and $v -notmatch '[\s"]') { return $v }
    '"' + [regex]::Replace($v, '(\\*)("|$)', { param($m) $b=$m.Groups[1].Value; if ($m.Groups[2].Value -eq '"') { $b+$b+'\"' } else { $b+$b } }) + '"'
}
function Join-Args([string[]]$v) { ($v | ForEach-Object { Quote-Arg $_ }) -join ' ' }
function Quote-Bash([string]$v) { "'" + $v.Replace("'", "'\''") + "'" }
function Convert-ToWslPath([string]$path) {
    if ($path -match '^\\\\wsl(\.localhost|\$)\\[^\\]+(\\.*)?$') { if ($Matches[2]) { return $Matches[2].Replace('\','/') } else { return '/' } }
    if ($path -match '^([A-Za-z]):\\?(.*)$') { return '/mnt/' + $Matches[1].ToLower() + '/' + $Matches[2].Replace('\','/').TrimEnd('/') }
    $path
}
# Вкладка Windows Terminal (или консоль WSL) с командой
function Start-InWsl([string]$title, [string]$command) {
    $wsl = $script:wslDistroArgs + @('--cd','~','--','bash','-lc',$command)
    if (Test-Path -LiteralPath $script:terminal) {
        $a = (Join-Args (@('-w','new','new-tab','--title',$title,'wsl.exe') + $wsl)).Replace(';','\;')
        Start-Process -FilePath $script:terminal -ArgumentList $a
    } else { Start-Process -FilePath 'wsl.exe' -ArgumentList (Join-Args $wsl) }
    Write-Log "Agents: $title -> $command"
}
function Save-AgentSettings {
    $script:agentSettings.Dir = $agentDir.Text.Trim()
    $script:agentSettings | ConvertTo-Json | Set-Content -LiteralPath $script:agentSettingsPath -Encoding UTF8
}
function Agent-Command([string]$sub) {
    Save-AgentSettings
    $dir = Convert-ToWslPath $agentDir.Text.Trim()
    if (-not $dir) { $dir = '~' }
    $flag = if ($agentFull.Checked) { '--full' } else { '--safe' }
    $localFlag = if ($agentLocalOk.Checked -and $sub -eq 'auto') { ' --local-ok' } else { '' }
    "$script:azAgents $sub $flag --dir $(Quote-Bash $dir)$localFlag"
}

Add-Label "AI AGENTS - CLAUDE / CODEX / QWEN" 20 448 10
$agentDir = New-Object System.Windows.Forms.TextBox
$agentDir.Location = New-Object System.Drawing.Point(20,477)
$agentDir.Size = New-Object System.Drawing.Size(403,28)
$agentDir.Text = $script:agentSettings.Dir
$agentDir.BackColor = [Drawing.ColorTranslator]::FromHtml('#222938'); $agentDir.ForeColor = [Drawing.Color]::White
$agentDir.BorderStyle = 'FixedSingle'
$form.Controls.Add($agentDir)
$agentTip = New-Object System.Windows.Forms.ToolTip
$agentTip.SetToolTip($agentDir, 'Папка проекта в WSL, где будет работать агент')
Add-Button "Folder..." 434 474 196 "#374151" {
    $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
    $dlg.Description = 'Папка проекта'
    try { if ($dlg.ShowDialog() -eq 'OK') { $agentDir.Text = $dlg.SelectedPath; Save-AgentSettings } } finally { $dlg.Dispose() }
}
$agentFull = New-Object System.Windows.Forms.CheckBox
$agentFull.Text = 'Full rights (no confirmations, no sandbox)'
$agentFull.Location = New-Object System.Drawing.Point(20,512)
$agentFull.Size = New-Object System.Drawing.Size(380,24)
$agentFull.add_CheckedChanged({
    if ($agentFull.Checked -and [Windows.Forms.MessageBox]::Show(
        'Full rights lets cloud agents run without confirmations or a sandbox. Enable for this window?',
        'Full rights', 'YesNo', 'Warning') -ne 'Yes') { $agentFull.Checked = $false }
})
$form.Controls.Add($agentFull)
$agentLocalOk = New-Object Windows.Forms.CheckBox
$agentLocalOk.Text = 'Allow Qwen for this task'
$agentLocalOk.Location = New-Object Drawing.Point(415,512)
$agentLocalOk.Size = New-Object Drawing.Size(215,24)
$form.Controls.Add($agentLocalOk)


Add-Button "AUTO: Use configured agent order" 20 540 610 "#1D4ED8" {
    $command = Agent-Command 'auto'
    $agentLocalOk.Checked = $false
    Start-InWsl 'AI Auto' $command
}
Add-Button "Claude Code" 20 582 196 "#9A3412" { Start-InWsl 'Claude' (Agent-Command 'run claude') }
Add-Button "Codex GPT - Cloud" 227 582 196 "#065F46" { Start-InWsl 'Codex GPT' (Agent-Command 'run codex') }
Add-Button "Codex Qwen - Local" 434 582 196 "#4338CA" { Start-InWsl 'Codex Qwen' (Agent-Command 'run qwen') }
Add-Button "Auth and limits" 20 622 196 "#374151" {
    Start-InWsl 'Limits' "$script:azAgents limits --probe && read -rp 'Enter to close'"
    $script:nextLimits = [datetime]::Now.AddSeconds(5)
}
Add-Button "Local AI: ..." 227 622 196 "#374151" {
    $target = if ($localAiButton.Tag -eq 'off') { 'on' } else { 'off' }
    if ($target -eq 'off') {
        $answer = [System.Windows.Forms.MessageBox]::Show("Disable local-agent selection? Services can be stopped separately.", "Local AI", "YesNo")
        if ($answer -ne 'Yes') { return }
    }
    $localAiButton.Text = "Local AI: switching..."
    Start-Process wsl.exe -WindowStyle Hidden -ArgumentList (Join-Args ($script:wslDistroArgs + @('--exec', '/bin/bash', '-lc', ($script:azAgents + ' local ' + $target + ' --keep-services'))))
    $script:nextLimits = [datetime]::Now.AddSeconds(4)
}
$localAiButton = $form.Controls[$form.Controls.Count - 1]
Add-Button "Queue and logs" 434 622 196 "#374151" {
    $menu = New-Object Windows.Forms.ContextMenuStrip
    $items = [ordered]@{
        'Start / attach' = '"$HOME/az-runner/start.sh"'
        'Status and recent logs' = '"$HOME/az-runner/az-agent-runner.sh" --status && tail -n 35 "$HOME/az-runner/logs/runner.log" && read -rp "Enter to close"'
        'Stop runner' = '"$HOME/az-runner/start.sh" --stop'
        'Pause after active attempt' = '"$HOME/az-runner/az-agent-runner.sh" pause'
        'Retry a failed task' = 'ls "$HOME/az-runner/failed"; read -rp "Task name (without .md): " task && "$HOME/az-runner/az-agent-runner.sh" retry --task "$task"; read -rp "Enter to close"'
        'Resume queue' = '"$HOME/az-runner/az-agent-runner.sh" resume && "$HOME/az-runner/start.sh"'
        'Open pending tasks' = 'cd "$HOME/az-runner/pending" && explorer.exe .'
        'Open log directory' = 'cd "$HOME/az-runner/logs" && explorer.exe .'
    }
    foreach ($entry in $items.GetEnumerator()) {
        $title = $entry.Key
        $cmd = $entry.Value
        $item = $menu.Items.Add($title)
        $item.Tag = @($title, $cmd)
        $item.Add_Click({ param($sender,$eventArgs) Start-InWsl $sender.Tag[0] $sender.Tag[1] })
    }
    $menu.Show([Windows.Forms.Cursor]::Position)
}

function Read-Text([string]$title, [string]$prompt, [string]$default = '') {
    $dlg = New-Object Windows.Forms.Form
    $dlg.Text = $title; $dlg.FormBorderStyle = 'FixedDialog'; $dlg.StartPosition = 'CenterParent'
    $dlg.ClientSize = New-Object Drawing.Size(460, 120); $dlg.MaximizeBox = $false; $dlg.MinimizeBox = $false
    $label = New-Object Windows.Forms.Label; $label.Text = $prompt; $label.SetBounds(12, 10, 436, 22); $dlg.Controls.Add($label)
    $box = New-Object Windows.Forms.TextBox; $box.Text = $default; $box.SetBounds(12, 38, 436, 24); $dlg.Controls.Add($box)
    $ok = New-Object Windows.Forms.Button; $ok.Text = 'OK'; $ok.DialogResult = 'OK'; $ok.SetBounds(292, 78, 75, 28); $dlg.Controls.Add($ok)
    $cancel = New-Object Windows.Forms.Button; $cancel.Text = 'Cancel'; $cancel.DialogResult = 'Cancel'; $cancel.SetBounds(373, 78, 75, 28); $dlg.Controls.Add($cancel)
    $dlg.AcceptButton = $ok; $dlg.CancelButton = $cancel
    try { if ($dlg.ShowDialog() -eq 'OK') { return $box.Text.Trim() } else { return $null } } finally { $dlg.Dispose() }
}
function Get-SkillName([string]$value) {
    $leaf = ($value.TrimEnd('/', '\') -split '[/:\\]')[-1]
    $name = ($leaf.ToLower() -replace '\.git$', '' -replace '[^a-z0-9-]+', '-').Trim('-')
    if ($name.Length -gt 64) { $name = $name.Substring(0, 64).Trim('-') }
    $name
}
function Test-SkillName([string]$name) { $name -cmatch '^[a-z0-9][a-z0-9-]{0,63}$' }
function Select-Folder([string]$description) {
    $dlg = New-Object System.Windows.Forms.FolderBrowserDialog
    $dlg.Description = $description
    try { if ($dlg.ShowDialog() -eq 'OK') { return $dlg.SelectedPath } else { return $null } } finally { $dlg.Dispose() }
}
function Ask-Copy([string]$what) {
    ([Windows.Forms.MessageBox]::Show("Copy $what into the Agent Kit store?`nYes = physical copy, No = link to the folder (changes are picked up live).",
        'Copy or link', 'YesNoCancel', 'Question'))
}
# Пункты меню AI Skills / Agent Kit: заголовок -> команда WSL или scriptblock (диалог Windows)
function Get-SkillMenu([string]$dir) {
    $kit = "$script:azAgents skills"
    $pick = 'echo; read -rp "Source name: " name && '
    [ordered]@{
        'Sources' = "$kit sources"
        'Add source from folder...' = {
            $kit = "$script:azAgents skills"
            $folder = Select-Folder 'Folder with skills (.agents/skills or skills) and a LICENSE'
            if (-not $folder) { return }
            $name = Read-Text 'Add source' 'Source name (lowercase letters, digits, dashes):' (Get-SkillName $folder)
            if (-not $name) { return }
            if (-not (Test-SkillName $name)) { [void][Windows.Forms.MessageBox]::Show('Invalid source name.', 'Add source'); return }
            $copy = Ask-Copy 'the folder'
            if ($copy -eq 'Cancel') { return }
            $flag = if ($copy -eq 'Yes') { ' --copy' } else { '' }
            "$kit add-source --name $(Quote-Bash $name) --path $(Quote-Bash (Convert-ToWslPath $folder))$flag && $kit sources"
        }
        'Add source from Git URL...' = {
            $kit = "$script:azAgents skills"
            $url = Read-Text 'Add source' 'Git URL (https://... or git@host:owner/repo):'
            if (-not $url) { return }
            $ref = Read-Text 'Add source' 'Branch or tag to pin:' 'main'
            if (-not $ref) { return }
            $name = Read-Text 'Add source' 'Source name (lowercase letters, digits, dashes):' (Get-SkillName $url)
            if (-not $name) { return }
            if (-not (Test-SkillName $name)) { [void][Windows.Forms.MessageBox]::Show('Invalid source name.', 'Add source'); return }
            "$kit add-source --name $(Quote-Bash $name) --git $(Quote-Bash $url) --ref $(Quote-Bash $ref) && $kit sources"
        }
        'Remove source...' = "$kit sources; $pick$kit remove-source --name `"`$name`""
        'Update source...' = "$kit sources; $pick$kit update-source --name `"`$name`" && $kit sources"
        'Rollback source...' = "$kit sources; $pick$kit rollback --name `"`$name`" && $kit sources"
        'Enable source...' = "$kit sources; $pick$kit enable-source --name `"`$name`""
        'Disable source...' = "$kit sources; $pick$kit disable-source --name `"`$name`""
        'Add own skill...' = {
            $kit = "$script:azAgents skills"
            $folder = Select-Folder 'Folder with SKILL.md (and LICENSE)'
            if (-not $folder) { return }
            $name = Read-Text 'Add own skill' 'Skill name (must match name: in SKILL.md):' (Get-SkillName $folder)
            if (-not $name) { return }
            if (-not (Test-SkillName $name)) { [void][Windows.Forms.MessageBox]::Show('Invalid skill name.', 'Add own skill'); return }
            $copy = Ask-Copy 'the skill folder'
            if ($copy -eq 'Cancel') { return }
            $flag = if ($copy -eq 'Yes') { ' --copy' } else { '' }
            "$kit custom --skill $(Quote-Bash $name) --dir $(Quote-Bash (Convert-ToWslPath $folder))$flag"
        }
        'Remove own skill...' = ($kit + ' status | python3 -c "import json,sys; print(*json.load(sys.stdin)[''custom''], sep=chr(10))"; echo; read -rp "Own skill name: " name && ' + $kit + ' remove-custom --skill "$name"')
        'Catalog and status' = "$kit status"
        'Migrate to az-agent-kit (GitHub)' = "$kit migrate && $kit sources"
        'Enable Agent Kit' = "$kit enable"
        'Disable Agent Kit' = "$kit disable"
        'License...' = "$kit sources; $pick$kit license --name `"`$name`""
        'Choose skill for project and provider' = ('read -rp "Provider: " provider && read -rp "Skill name or auto: " skill && ' + $kit + ' select --provider "$provider" --skill "$skill" --project ' + (Quote-Bash $dir))
        'Preview project instructions' = ('read -rp "Provider: " provider && ' + $kit + ' preview --provider "$provider" --project ' + (Quote-Bash $dir))
    }
}
Add-Button "AI Skills / Agent Kit" 20 742 300 "#374151" {
    $dir = Convert-ToWslPath $agentDir.Text.Trim()
    if (-not $dir) { $dir = '~' }
    $menu = New-Object Windows.Forms.ContextMenuStrip
    foreach ($entry in (Get-SkillMenu $dir).GetEnumerator()) {
        if ($entry.Key -eq 'Catalog and status') { [void]$menu.Items.Add((New-Object Windows.Forms.ToolStripSeparator)) }
        $item = $menu.Items.Add($entry.Key)
        $item.Tag = @($entry.Key, $entry.Value)
        $item.Add_Click({ param($sender,$eventArgs)
            $command = $sender.Tag[1]
            if ($command -is [scriptblock]) { $command = & $command }
            if ($command) { Start-InWsl $sender.Tag[0] ($command + '; read -rp "Enter to close"') }
        })
    }
    $menu.Show([Windows.Forms.Cursor]::Position)
}

Add-Button "Agent settings" 330 742 300 "#374151" {
    $menu = New-Object Windows.Forms.ContextMenuStrip
    $settings = [ordered]@{
        'Enable Claude' = "$script:azAgents setting CLAUDE_ENABLED on"
        'Disable Claude' = "$script:azAgents setting CLAUDE_ENABLED off"
        'Enable Codex' = "$script:azAgents setting CODEX_ENABLED on"
        'Disable Codex' = "$script:azAgents setting CODEX_ENABLED off"
        'Enable automatic switching' = "$script:azAgents setting AUTO_SWITCH on"
        'Disable automatic switching' = "$script:azAgents setting AUTO_SWITCH off"
        'Set agent order' = ('read -rp "Agent order (claude,codex,qwen): " order && ' + $script:azAgents + ' setting AGENT_ORDER "$order"')
        'Enable autonomous queue' = '"$HOME/az-runner/az-agent-runner.sh" resume && "$HOME/az-runner/start.sh" --detach'
        'Pause autonomous queue' = '"$HOME/az-runner/az-agent-runner.sh" pause'
    }
    foreach ($entry in $settings.GetEnumerator()) {
        $item = $menu.Items.Add($entry.Key)
        $item.Tag = @($entry.Key, $entry.Value + '; read -rp "Enter to close"')
        $item.Add_Click({ param($sender,$eventArgs) Start-InWsl $sender.Tag[0] $sender.Tag[1] })
    }
    $startupPath = Join-Path ([Environment]::GetFolderPath('Startup')) 'AZ AI Center.lnk'
    $item = $menu.Items.Add('Start AZ AI Center at Windows sign-in')
    $item.Checked = Test-Path -LiteralPath $startupPath
    $item.Tag = $startupPath
    $item.Add_Click({
        param($sender,$eventArgs)
        if ($sender.Checked) { Remove-Item -LiteralPath $sender.Tag }
        else {
            $exe = Join-Path $PSScriptRoot 'AZ AI Center.exe'
            if (!(Test-Path -LiteralPath $exe)) { Show-Output 'Startup' 'Install the AZ AI Center EXE first.'; return }
            $shortcut = (New-Object -ComObject WScript.Shell).CreateShortcut($sender.Tag)
            $shortcut.TargetPath = $exe
            $shortcut.WorkingDirectory = $PSScriptRoot
            $shortcut.Save()
        }
    })
    $menu.Show([Windows.Forms.Cursor]::Position)
}

# Лимиты агентов: асинхронно раз в минуту, окно не подвисает
$script:limitsProc = $null; $script:limitsTask = $null; $script:nextLimits = [datetime]::MinValue
$queueLabel = New-Object Windows.Forms.Label
$queueLabel.Location = New-Object Drawing.Point(20,656)
$queueLabel.Size = New-Object Drawing.Size(610,20)
$queueLabel.AutoEllipsis = $true
$queueLabel.Text = 'Queue: checking…'
$form.Controls.Add($queueLabel)
function Start-LimitsRefresh {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = 'wsl.exe'
    $backend = '"$HOME/az-runner/az-agent-runner.sh" --status | sed -n "1p"; ' +
        $script:azAgents + ' limits; ' + $script:azAgents + ' local status | head -1'
    $psi.Arguments = Join-Args ($script:wslDistroArgs + @('--exec', '/bin/bash', '-lc', $backend))
    $psi.UseShellExecute = $false; $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true; $psi.StandardOutputEncoding = [Text.Encoding]::UTF8
    $script:limitsProc = [System.Diagnostics.Process]::Start($psi)
    $script:limitsTask = $script:limitsProc.StandardOutput.ReadToEndAsync()
}
function Update-AgentLamps([string]$out) {
    $current = $out -split "`n" | Where-Object { $_ -match '^\{' } | Select-Object -First 1
    $queueLabel.Text = 'Queue: unknown'
    if ($current) {
        $job = $current | ConvertFrom-Json
        $attempt = if ($job.attempt) { " #$($job.attempt)" } else { '' }
        $elapsed = if ($job.started_at) { ' ' + ([datetimeoffset]::UtcNow - [datetimeoffset]::FromUnixTimeSeconds($job.started_at)).ToString('hh\:mm\:ss') } else { '' }
        $stage = if ($job.stage -and $job.stage -ne $job.task) { " [$($job.stage)]" } else { '' }
        $queueLabel.Text = "Queue: $($job.status) $($job.task)$stage $($job.agent)$attempt$elapsed $($job.project)"
        $agentTip.SetToolTip($queueLabel, $queueLabel.Text)
    }
    $map = @{ claude = 'Claude'; codex = 'Codex GPT'; qwen = 'Codex Qwen' }
    foreach ($k in $map.Keys) {
        $lamp = $script:lamps[$map[$k]]
        $line = ($out -split "`n" | Where-Object { $_ -match "^${k}:" } | Select-Object -First 1)
        $message = 'Unknown'
        $color = [Drawing.Color]::Gray
        if ($job.status -eq 'running' -and $job.agent -eq $k) {
            $message = 'Running'; $color = [Drawing.Color]::LightGreen
        } elseif ($line -match 'disabled|выключен') {
            $message = 'Off'
        } elseif ($line -match 'quota') {
            $message = 'Quota'; $color = [Drawing.Color]::Gold
        } elseif ($line -match 'auth|network') {
            $message = $Matches[0]; $color = [Drawing.Color]::Salmon
        } elseif ($line -match 'available at|модель установлена') {
            $message = if ($k -eq 'qwen') { 'Ready' } else { 'OK' }
            $color = [Drawing.Color]::LightGreen
        } elseif ($line -match 'недоступны') {
            $message = 'Unavailable'; $color = [Drawing.Color]::Salmon
        }
        $lamp.ForeColor = $color
        $lamp.Text = "● $($map[$k]) - $message"
        $agentTip.SetToolTip($lamp, $(if ($line) { $line } else { $message }))
    }
    if ($job.holds) {
        $holdText = ($job.holds.PSObject.Properties | ForEach-Object { "$($_.Name) $($_.Value)" }) -join "`n"
        $agentTip.SetToolTip($queueLabel, "$($queueLabel.Text)`n$holdText")
    }
    $local = if ($out -match 'LOCAL_AI=on') { 'on' } elseif ($out -match 'LOCAL_AI=off') { 'off' } else { 'unknown' }
    $localAiButton.Tag = $local
    $localAiButton.Text = "Local AI: $($local.ToUpperInvariant())"
    $localAiButton.BackColor = [Drawing.ColorTranslator]::FromHtml($(if ($local -eq 'on') { '#166534' } else { '#374151' }))
}

Add-Label "DIAGNOSTICS" 20 677 9

Add-Button "System Status" 20 698 196 "#374151" {
    Run-AI "status"
}

Add-Button "Server Logs" 227 698 196 "#374151" {
    if ($script:current) { Show-Output "Launcher log" ((Get-Content $script:logPath -Tail 100 -ErrorAction SilentlyContinue) -join "`r`n") } else { Run-AI "logs" }
}


function Show-Guide {
    $window = New-Object System.Windows.Forms.Form
    $window.Text = "Local AI Center - Руководство"
    $window.Size = New-Object System.Drawing.Size(850,750)
    $window.StartPosition = "CenterScreen"
    $window.BackColor = [System.Drawing.Color]::FromArgb(21,25,35)

    $text = New-Object System.Windows.Forms.RichTextBox
    $text.Dock = "Fill"
    $text.ReadOnly = $true
    $text.Font = New-Object System.Drawing.Font("Segoe UI",12)
    $text.BackColor = [System.Drawing.Color]::FromArgb(21,25,35)
    $text.ForeColor = [System.Drawing.Color]::White

    $text.Text = @"
LOCAL AI CENTER — РУКОВОДСТВО

========================================
УПРАВЛЕНИЕ
========================================

Start AI — основные серверы.
Start ALL — основные серверы + ComfyUI.
Restart AI — перезапуск.
Stop AI — остановка сервисов и выгрузка моделей; Ollama остаётся запущенной.
Status — состояние RAM, GPU и серверов.
Logs — диагностика ошибок.


========================================
ЯЗЫКОВЫЕ МОДЕЛИ
========================================

Qwen3.5 9B
Основная универсальная модель.
Общение, анализ, программирование,
понимание изображений, вызов инструментов.

Qwen3 Developer 14B
Более тяжёлая модель для разработки.
Код, архитектура, сложные задачи.
На этом компьютере работает медленнее.

BGE-M3
Модель семантического поиска.
Используется для RAG и поиска по документам.
Не предназначена для обычного общения.

========================================
ГЕНЕРАЦИЯ ИЗОБРАЖЕНИЙ
========================================

SDXL Base — универсальная модель.
Juggernaut XL — реалистичные фотографии.
DreamShaper XL Turbo — быстрая генерация.
Illustrious XL — аниме и иллюстрации.
CyberRealistic ZIT — фотореализм, GGUF.

IPAdapter — использование референсов.
ControlNet — управление позами и композицией.
FaceDetailer — улучшение лиц.
RealESRGAN — увеличение разрешения.

========================================
ПРИЛОЖЕНИЯ И СЕРВЕРЫ
========================================

Open WebUI — AI-чат
http://127.0.0.1:3001

ComfyUI — генерация изображений
http://127.0.0.1:8190

Ollama — запуск языковых моделей
http://127.0.0.1:11434

n8n — автоматизация процессов
http://127.0.0.1:5678

SearXNG — поиск в интернете
http://127.0.0.1:8888

Qdrant — векторная база данных
http://127.0.0.1:6333/dashboard

LiteLLM — универсальный AI API
http://127.0.0.1:4000/ui/

MCP — подключение инструментов к AI
http://127.0.0.1:8010/docs

AI AGENTS
AUTO — Claude Code; когда кончается лимит, работа сохраняется
в .az/HANDOFF.md папки проекта и продолжается в Codex GPT,
затем в Codex Qwen (локально). Когда лимиты восстанавливаются,
работа возвращается к Claude/Codex.
Claude Code / Codex GPT / Codex Qwen — один агент без переключения.
Full rights — без подтверждений и песочницы (как YOLO).
Auth and limits — проверка входа и известных сроков восстановления без генерации.
Local AI ON/OFF — выгрузить модели и работать только в облаке.
Queue and logs — запуск, пауза между попытками, продолжение и журналы очереди.
Aider — разработка через терминал.
Continue — AI-помощник в VS Code.
Whisper — распознавание речи.
PaddleOCR — распознавание текста.
Docling — обработка документов.
Kokoro — синтез речи.
Playwright — автоматизация браузера.

========================================
РЕКОМЕНДАЦИИ
========================================

Обычное общение: Qwen3.5 9B.
Сложный код: Qwen3 Developer 14B.
Фотографии: Juggernaut XL.
Быстрые картинки: DreamShaper Turbo.
Аниме: Illustrious XL.

Не запускай одновременно тяжёлую LLM
и генерацию изображений без необходимости.

RTX 4060: 8 GB VRAM.
Оперативная память: 16 GB.

Некоторые интеграции ещё требуют настройки
и функционального тестирования.
"@

    $window.Controls.Add($text)
    [void]$window.ShowDialog()
}

Add-Button "AI Guide" 434 698 196 "#164E63" {
    Show-Guide
}

$state = New-Object System.Windows.Forms.Label
$state.Location = New-Object System.Drawing.Point(20,786)
$state.Size = New-Object System.Drawing.Size(610,22)
$state.Text = 'Ready'
$state.AutoEllipsis=$true
$form.Controls.Add($state)
$progress=New-Object System.Windows.Forms.Panel
$progress.Location=New-Object System.Drawing.Point(20,812)
$progress.Size=New-Object System.Drawing.Size(610,8)

$progress.Visible=$false

$progress.BackColor=[Drawing.ColorTranslator]::FromHtml('#374151')
$segment=New-Object System.Windows.Forms.Panel
$segment.Size=New-Object Drawing.Size(120,8)
$segment.BackColor=[Drawing.ColorTranslator]::FromHtml('#60A5FA')
$progress.Controls.Add($segment)
$form.Controls.Add($progress)
$animation=New-Object System.Windows.Forms.Timer
$animation.Interval=35
$animation.Add_Tick({
    if ($progress.Visible) {
        $segment.Left=($segment.Left+9) % ($progress.ClientSize.Width+120)
        if ($segment.Left -gt $progress.ClientSize.Width) { $segment.Left=-119 }
    }
})
$animation.Start()
$detail=New-Object System.Windows.Forms.Label
$detail.Location=New-Object System.Drawing.Point(20,823)
$detail.Size=New-Object System.Drawing.Size(610,20)
$detail.Text=""
$detail.Visible=$true
$form.Controls.Add($detail)

# Status panel: asynchronous TCP checks, no WSL commands or model loading.
$panel = New-Object System.Windows.Forms.Panel
$panel.Location = New-Object System.Drawing.Point(20,76)
$panel.Size = New-Object System.Drawing.Size(610,128)
$panel.BackColor = [Drawing.ColorTranslator]::FromHtml('#222938')
$form.Controls.Add($panel)
$summary = New-Object System.Windows.Forms.Label
$summary.Location = New-Object System.Drawing.Point(12,3)
$summary.Size = New-Object System.Drawing.Size(580,24)
$summary.Text = 'SERVER STATUS - checking...'
$panel.Controls.Add($summary)
$script:lamps = @{}
$script:ports = [ordered]@{ Ollama=11434; 'Open WebUI'=3001; ComfyUI=8190; LiteLLM=4000; MCP=8010; Qdrant=6333; n8n=5678; SearXNG=8888 }
function Add-Lamp($name,$x,$y,$width) {
    $l = New-Object System.Windows.Forms.Label
    $l.Location = New-Object System.Drawing.Point($x,$y)
    $l.Size = New-Object System.Drawing.Size($width,22)
    $l.Font = New-Object System.Drawing.Font('Segoe UI',10)
    $l.Text = "● $name"
    $l.ForeColor = [Drawing.Color]::Gray
    $panel.Controls.Add($l)
    $script:lamps[$name] = $l
}
$i=0
foreach ($name in $script:ports.Keys) {
    Add-Lamp $name (12+($i%3)*198) (29+[Math]::Floor($i/3)*22) 195
    $i++
}
Add-Lamp 'Aider' 12 100 130
Add-Lamp 'Claude' 145 100 150
Add-Lamp 'Codex GPT' 298 100 155
Add-Lamp 'Codex Qwen' 456 100 150
$script:probes = @{}
$script:nextProbe = [datetime]::MinValue
$script:probeDeadline = [datetime]::MinValue
$statusTimer = New-Object System.Windows.Forms.Timer
$statusTimer.Interval = 250
$statusTimer.Add_Tick({
    $now = [datetime]::Now
    if ($script:probes.Count -eq 0 -and $now -ge $script:nextProbe) {
        $script:probeDeadline = $now.AddSeconds(2)
        foreach ($name in $script:ports.Keys) {
            $client = New-Object System.Net.Sockets.TcpClient
            try {
                $task = $client.ConnectAsync('127.0.0.1',[int]$script:ports[$name])
                $script:probes[$name] = @{Client=$client; Task=$task}
            } catch { $client.Close(); $script:lamps[$name].ForeColor = [Drawing.Color]::Gray }
        }
        $script:nextProbe = $now.AddSeconds(2)
    }
    foreach ($name in @($script:probes.Keys)) {
        $probe = $script:probes[$name]
        if ($probe.Task.IsCompleted -or $now -ge $script:probeDeadline) {
            $online = $probe.Task.Status -eq [Threading.Tasks.TaskStatus]::RanToCompletion -and $probe.Client.Connected
            $script:online[$name] = $online
            if (-not $online) { $script:ready[$name]=$false }
            $lamp = $script:lamps[$name]
            $lamp.ForeColor = if ($online) { [Drawing.Color]::LightGreen } else { [Drawing.Color]::Gray }
            $lamp.Text = if ($online) { "● $name - Online" } else { "● $name - Offline" }
            $probe.Client.Close()
            [void]$script:probes.Remove($name)
        }
    }
    if ($script:probes.Count -eq 0) {
        $count = @($script:ports.Keys | Where-Object { $script:lamps[$_].ForeColor -eq [Drawing.Color]::LightGreen }).Count
        $summary.Text = "SERVER STATUS   $count / 8 ports online"
    }
    foreach ($name in $script:ports.Keys) {
        if ($script:httpTasks.ContainsKey($name)) {
            $task=$script:httpTasks[$name]
            if ($task.IsCompleted) {
                $ok=$false
                if ($task.Status -eq [Threading.Tasks.TaskStatus]::RanToCompletion) {
                    $response=$task.Result
                    $ok=$response.IsSuccessStatusCode
                    $response.Dispose()
                }
                $script:ready[$name]=$ok
                [void]$script:httpTasks.Remove($name)
            }
        } elseif ($script:online[$name] -and (-not $script:healthDue.ContainsKey($name) -or $now -ge $script:healthDue[$name])) {
            $script:healthDue[$name]=$now.AddSeconds(2)
            $url='http://127.0.0.1:'+ $script:ports[$name]+$script:healthPaths[$name]
            $script:httpTasks[$name]=$script:http.GetAsync($url,[Net.Http.HttpCompletionOption]::ResponseHeadersRead)
        } elseif (-not $script:online[$name]) { $script:ready[$name]=$false }
        $lamp=$script:lamps[$name]
        if ($script:online[$name]) {
            if ($script:ready[$name]) { $lamp.ForeColor=[Drawing.Color]::LightGreen; $lamp.Text="● $name - Ready" }
            else { $lamp.ForeColor=[Drawing.Color]::Gold; $lamp.Text="● $name - Waiting" }
        }
    }
    $count=@($script:ports.Keys | Where-Object { $script:online[$_] -and $script:ready[$_] }).Count
    $summary.Text="SERVER STATUS   $count / 8 ready"
    if ($script:limitsTask -and $script:limitsTask.IsCompleted) {
        try { Update-AgentLamps $script:limitsTask.Result } catch { Write-Log "limits: $($_.Exception.Message)" }
        $script:limitsProc.Dispose(); $script:limitsProc = $null; $script:limitsTask = $null
    }
    if (-not $script:limitsProc -and $now -ge $script:nextLimits) {
        $script:nextLimits = $now.AddSeconds(10)
        try { Start-LimitsRefresh } catch { Write-Log "limits: $($_.Exception.Message)" }
    }
    foreach ($name in @('Aider')) {
        $running = $false
        if ($script:sessions.ContainsKey($name)) {
            $running = -not $script:sessions[$name].HasExited
        }
        $script:lamps[$name].ForeColor = if ($running) { [Drawing.Color]::LightGreen } else { [Drawing.Color]::Gray }
        $script:lamps[$name].Text = if ($running) { "● $name - Open" } else { "● $name - Idle" }
    }
})
if (-not $SmokeTest) { $statusTimer.Start() }

$timer.Start()
$tray = New-Object Windows.Forms.NotifyIcon
$tray.Text = 'AZ AI Center 3.0'
$tray.Icon = $form.Icon
$trayMenu = New-Object Windows.Forms.ContextMenuStrip
$showItem = $trayMenu.Items.Add('Open AZ AI Center')
$exitItem = $trayMenu.Items.Add('Exit')
$tray.ContextMenuStrip = $trayMenu
function Restore-Center {
    $form.Show()
    $form.WindowState = 'Normal'
    $form.Activate()
}
$showItem.Add_Click({ Restore-Center })
$exitItem.Add_Click({ $form.Close() })
$tray.Add_DoubleClick({ Restore-Center })
$form.Add_Resize({
    if ($form.WindowState -eq 'Minimized') { $form.Hide() }
})
$form.Add_FormClosing({ if (-not $SmokeTest) { Save-AgentSettings } })
if ($SmokeTest) {
    $smoke = New-Object Windows.Forms.Timer
    $smoke.Interval = 700
    $smoke.Add_Tick({
        $smoke.Stop()
        $form.WindowState = 'Minimized'
        $hidden = -not $form.Visible
        Restore-Center
        $pathsPassed = (Convert-ToWslPath 'C:\Work Files\Project') -eq '/mnt/c/Work Files/Project' -and
            (Convert-ToWslPath '\\wsl.localhost\ExampleDistribution\home\example') -eq '/home/example' -and
            (Convert-ToWslPath '/home/example') -eq '/home/example'
        Update-AgentLamps ('{"status":"running","agent":"codex","task":"fixture"}' + "`nclaude: quota; retry 12:00`ncodex: unknown`nqwen: выключен`nLOCAL_AI=off")
        $activePassed = $script:lamps['Codex GPT'].Text -match 'Running' -and
            $script:lamps['Claude'].Text -match 'Quota' -and $script:lamps['Codex Qwen'].Text -match 'Off'
        Update-AgentLamps ('{"status":"waiting","holds":{"fixture":"decision"}}' + "`nclaude: auth; retry 12:00`ncodex: network; retry 12:00`nqwen: модель установлена`nLOCAL_AI=on")
        $waitingPassed = $script:lamps['Claude'].Text -match 'auth' -and
            $script:lamps['Codex GPT'].Text -match 'network' -and $script:lamps['Codex Qwen'].Text -match 'Ready' -and
            $agentTip.GetToolTip($queueLabel) -match 'decision'
        # Раскладка: кнопки не пересекают панель статуса и друг друга
        $buttons = @($form.Controls | Where-Object { $_ -is [Windows.Forms.Button] -and $_.Visible })
        $layoutPassed = -not ($buttons | Where-Object { $_.Bounds.IntersectsWith($panel.Bounds) -or $_.Bounds.IntersectsWith($state.Bounds) -or
            $_.Bounds.IntersectsWith($detail.Bounds) -or $_.Bounds.Bottom -gt $form.ClientSize.Height })
        for ($a = 0; $a -lt $buttons.Count; $a++) { for ($b = $a + 1; $b -lt $buttons.Count; $b++) {
            if ($buttons[$a].Bounds.IntersectsWith($buttons[$b].Bounds)) { $layoutPassed = $false } } }
        if ($env:AZ_SMOKE_SHOT) {
            $bmp = New-Object Drawing.Bitmap($form.Width, $form.Height)
            $form.DrawToBitmap($bmp, (New-Object Drawing.Rectangle(0, 0, $form.Width, $form.Height)))
            $bmp.Save($env:AZ_SMOKE_SHOT, [Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
        }
        $skillMenu = Get-SkillMenu '/home/example'
        $skillsPassed = -not (@('Sources', 'Add source from folder...', 'Add source from Git URL...', 'Remove source...',
            'Update source...', 'Add own skill...', 'Remove own skill...') | Where-Object { -not $skillMenu.Contains($_) }) -and
            $skillMenu['Sources'] -match 'skills sources$' -and $skillMenu['Update source...'] -match 'update-source --name "\$name"' -and
            (Get-SkillName 'https://github.com/a-zcare/Agent_Kit.git') -eq 'agent-kit' -and (Get-SkillName 'C:\Work\My Skills\') -eq 'my-skills' -and (Test-SkillName 'az-agent-kit') -and
            -not (Test-SkillName "x'; rm") -and $skillMenu['Add own skill...'] -is [scriptblock]
        $script:smokePassed = $hidden -and $form.Visible -and $pathsPassed -and $activePassed -and $waitingPassed -and $layoutPassed -and $skillsPassed
        $form.Close()
    })
    $smoke.Start()
} else { $tray.Visible = $true }
[void]$form.ShowDialog()
if ($SmokeTest) {
    if (-not $script:smokePassed) { throw 'Smoke test failed (window, lamps, layout overlap or skill menu)' }
    'Window opened, minimized, restored and closed. Windows/WSL path conversion, agent states, button layout and Agent Kit menu passed.' | Set-Content (Join-Path $PSScriptRoot 'smoke-result.txt')
}
$tray.Dispose()
$trayMenu.Dispose()
$animation.Stop(); $animation.Dispose()
$timer.Stop()
$statusTimer.Stop()
$script:http.Dispose()
foreach ($probe in $script:probes.Values) { $probe.Client.Close() }
