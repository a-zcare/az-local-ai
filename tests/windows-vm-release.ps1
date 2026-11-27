param(
    [Parameter(Mandatory)][string]$Package,
    [ValidateSet('Verify','Install','Resume','Acceptance','Maintenance')][string]$Phase = 'Verify',
    [ValidateSet('Auto','GPU','CPU')][string]$Compute = 'CPU',
    [switch]$DisposableVm,
    [string]$UpgradeArchive
)
$ErrorActionPreference = 'Stop'
$Package = (Resolve-Path -LiteralPath $Package).Path
. "$Package\release\Common.ps1"
if ($Phase -ne 'Verify' -and !$DisposableVm) {
    throw 'Pass -DisposableVm only on a fresh dedicated Windows test VM.'
}
$manifest = Test-ReleaseManifest $Package
$dry = & "$Package\release\Install-LocalAI.ps1" -DryRun -Profile lite -Compute $Compute | ConvertFrom-Json
if (!$dry.PackageVerified -or !$dry.WindowsReady) { throw 'Package or guest preflight failed.' }
if ($Phase -eq 'Verify') {
    & "$Package\launcher\windows\launcher.ps1" -SelfTest
    & "$Package\launcher\windows\launcher.ps1" -UiTest
    & "$Package\release\Install-LocalAI.ps1" -UiTest -Compute $Compute
    "PASS manifest for $($manifest.commit), $($dry.PackageFiles) files, WSL exit $($dry.WslExitCode)"
    return
}

$qa = Join-Path $script:StateRoot 'vm-qa'
[void][IO.Directory]::CreateDirectory($qa)
$request = Join-Path $script:StateRoot 'pending.json'
$settingsPath = Join-Path $script:StateRoot 'settings.json'
if ($Phase -eq 'Install') {
    if ((Test-Path -LiteralPath $settingsPath) -or (Test-Path -LiteralPath $request)) {
        throw 'Install phase requires a clean product state.'
    }
    Write-JsonFile $request @{
        Profile = 'Lite'; Components = @('ollama','open-webui','codex-qwen','qdrant','mcp')
        Project = (Join-Path $qa 'app'); Vhd = (Join-Path $qa 'wsl')
        Shortcuts = (Join-Path $qa 'shortcuts'); Data = '/home/lac/vm-acceptance'; Compute = $Compute
    }
}
if ($Phase -in @('Install','Resume')) {
    if (!(Test-Path -LiteralPath $request)) { throw 'No saved install request.' }
    & $script:PowerShell -NoProfile -ExecutionPolicy Bypass -File "$Package\release\install-worker.ps1" -Request $request
    if ($LASTEXITCODE -eq 10) {
        Write-Output 'REBOOT REQUIRED. Restart this disposable VM, then run with -Phase Resume.'
        exit 10
    }
    if ($LASTEXITCODE) { throw 'Installation worker failed. Inspect its output and retry with Resume.' }
}
$settings = Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json
if ($settings.Data -ne '/home/lac/vm-acceptance' -or $settings.Project -ne (Join-Path $qa 'app')) {
    throw 'Refusing to test an installation not created by this scenario.'
}
if ($Phase -eq 'Maintenance') {
    $original = if ($settings.ActiveApp) { $settings.ActiveApp } else { $settings.Project }
    $fixture = "$($settings.Data)/workspace/maintenance-$([guid]::NewGuid().ToString('N')).txt"
    $backup = Get-LinuxPath (Join-Path $qa ("snapshot-" + [guid]::NewGuid().ToString('N') + ".tar.gz"))
    $snapshot = @('-u','root','--exec','python3',"$($settings.LinuxRoot)/release/snapshot.py")
    (Invoke-Wsl @('-u','lac','--exec','sh','-c','printf "%s" "$1" > "$2"','qa','before-backup',$fixture)).Output
    (Invoke-Wsl ($snapshot + @('backup',$settings.Data,$backup)) -TimeoutSeconds 600).Output
    (Invoke-Wsl @('-u','lac','--exec','sh','-c','printf "%s" "$1" > "$2"','qa','after-backup',$fixture)).Output
    (Invoke-Wsl ($snapshot + @('restore',$settings.Data,$backup)) -TimeoutSeconds 600).Output
    $read = @('-u','lac','--exec','cat',$fixture)
    if ((Invoke-Wsl $read).Output -ne 'before-backup') { throw 'Restore did not recover the original workspace data.' }
    'PASS backup and restore recovered workspace data'
    if ($UpgradeArchive) {
        $archive = (Resolve-Path -LiteralPath $UpgradeArchive).Path
        & $script:PowerShell -NoProfile -ExecutionPolicy Bypass -File "$Package\release\update-worker.ps1" -Action Local -Archive $archive
        if ($LASTEXITCODE) { throw 'Local update failed.' }
        $updated = Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json
        if ($updated.ActiveApp -eq $original -or $updated.Data -ne $settings.Data -or
            (Invoke-Wsl $read).Output -ne 'before-backup') { throw 'Update did not preserve data.' }
        (Invoke-WslTransport (Get-StackArguments $updated @('start','open-webui')) -TimeoutSeconds 1200 -Attempts 1).Output
        (Invoke-WslTransport (Get-StackArguments $updated @('stop')) -TimeoutSeconds 300).Output
        & $script:PowerShell -NoProfile -ExecutionPolicy Bypass -File "$Package\release\update-worker.ps1" -Action Rollback
        if ($LASTEXITCODE) { throw 'Rollback failed.' }
        $rolledBack = Get-Content -LiteralPath $settingsPath -Raw | ConvertFrom-Json
        if ($rolledBack.ActiveApp -ne $original -or $rolledBack.Data -ne $settings.Data -or
            (Invoke-Wsl $read).Output -ne 'before-backup') { throw 'Rollback did not preserve data.' }
        'PASS update activated a newer release and rollback preserved workspace data'
    }
    return
}
$link = Join-Path $settings.Shortcuts 'Local AI Center Alpha.lnk'
$shell = New-Object -ComObject WScript.Shell
if (!(Test-Path -LiteralPath $link) -or $shell.CreateShortcut($link).TargetPath -notmatch 'wscript\.exe$') {
    throw 'Expected alpha shortcut was not provisioned.'
}
$start = Get-StackArguments $settings @('start','open-webui')
try {
    (Invoke-WslTransport $start -TimeoutSeconds 1200 -Attempts 1).Output
    $ports = $settings.Installed.ports
    foreach ($entry in @(@($ports.'open-webui','/health'),@($ports.ollama,'/api/tags'),@($ports.qdrant,'/collections'))) {
        $uri = "http://127.0.0.1:$($entry[0])$($entry[1])"
        if ((Invoke-WebRequest -UseBasicParsing -TimeoutSec 30 -Uri $uri).StatusCode -ne 200) { throw "Unavailable: $uri" }
    }
    $payload = @{ model = $settings.Installed.model; prompt = 'Reply with a short greeting.'; stream = $false
                  think = $false; options = @{ num_predict = 24 } } | ConvertTo-Json -Depth 3
    $rest = @{ TimeoutSec = 420; Method = 'Post'; ContentType = 'application/json'; Body = $payload
               Uri = "http://127.0.0.1:$($ports.ollama)/api/generate" }
    $generated = Invoke-RestMethod @rest
    if (!$generated.done -or !$generated.eval_count -or !$generated.response) { throw 'Ollama generation failed.' }
    $loaded = Invoke-RestMethod -TimeoutSec 30 -Uri "http://127.0.0.1:$($ports.ollama)/api/ps"
    $loadedModel = $loaded.models | Where-Object { $_.name -eq $settings.Installed.model } | Select-Object -First 1
    if (!$loadedModel) { throw 'The generated model is missing from the process list.' }
    if ($Compute -eq 'GPU' -and $loadedModel.size_vram -le 0) { throw 'GPU mode used no VRAM.' }
    if ($Compute -eq 'CPU' -and $loadedModel.size_vram -ne 0) { throw 'CPU mode used VRAM.' }
    "Generated $($generated.eval_count) tokens, model VRAM bytes $($loadedModel.size_vram)"
} finally {
    $stop = Get-StackArguments $settings @('stop')
    (Invoke-WslTransport $stop -TimeoutSeconds 300 -Attempts 1).Output
}
"PASS VM base acceptance for $($manifest.commit), including dependency startup, shortcut and generation"
