param([ValidateSet('Check','Download','Local','Rollback')][string]$Action,
      [string]$Archive, [string]$ExpectedCommit, [string]$ExpectedDigest)
. "$PSScriptRoot\Update.ps1"
$settingsPath = Join-Path $script:StateRoot 'settings.json'
$mutex = [Threading.Mutex]::new($false, 'Local\LocalAICenter-Alpha-Installer')
$locked = $false
$stage = $null
$download = $null
try {
    try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
    if (!$locked) { throw 'Another install or update is running.' }
    $settings = Get-Content -LiteralPath $settingsPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $currentRoot = if ($settings.ActiveApp) { $settings.ActiveApp } else { $settings.Project }
    if ($Action -eq 'Rollback') {
        if (!$settings.PreviousApp -or !$settings.PreviousLinuxRoot) { throw 'No previous release is available.' }
        $previous = Get-ReleaseIdentity $settings.PreviousApp
        if ($previous.Schema -ne 1) { throw 'Previous release requires a runtime migration.' }
        $previousApp = $settings.PreviousApp
        $previousLinuxRoot = $settings.PreviousLinuxRoot
        Set-ActiveRelease $settings $settingsPath $previousApp $previousLinuxRoot
        "Rolled back to $($previous.Version) build $($previous.Sequence). Restart the launcher."
        return
    }
    $current = Get-ReleaseIdentity $currentRoot
    if ($Action -in @('Check','Download')) {
        if (!$settings.UpdateFeed) { throw 'Configure a trusted HTTPS feed in Settings.' }
        $feed = Get-ReleaseFeed $settings.UpdateFeed
        $available = ([int]$feed.sequence -gt $current.Sequence -and [int]$feed.runtime_schema -eq $current.Schema)
        if ($Action -eq 'Check') {
            [pscustomobject]@{ Available = $available; Current = "$($current.Version) build $($current.Sequence)"
                Candidate = "$($feed.version) build $($feed.sequence)"; Commit = $feed.commit; Digest = $feed.sha256; SchemaCompatible = ([int]$feed.runtime_schema -eq $current.Schema) } |
                ConvertTo-Json -Compress
            return
        }
        if (!$available) { throw 'The feed has no newer compatible release.' }
        if (!$ExpectedCommit -or $ExpectedCommit -ne $feed.commit -or $ExpectedDigest -ne $feed.sha256) { throw 'Release feed changed. Check it again.' }
        $download = Join-Path $script:StateRoot ("update-" + [guid]::NewGuid().ToString('N') + ".zip")
        $target = [IO.File]::Open($download,[IO.FileMode]::CreateNew)
        try { Copy-ReleaseHttp $feed.AssetUri $target 64MB 120 }
        finally { $target.Dispose() }
        $Archive = $download
        $digest = [string]$feed.sha256
    } else {
        $raw = Get-Content -LiteralPath "$Archive.sha256" -Raw
        if ($raw -notmatch '^\s*([a-fA-F0-9]{64})\s+') { throw 'Missing or invalid ZIP SHA256 sidecar.' }
        $digest = $Matches[1]
    }
    if ((Get-Item -LiteralPath $Archive).Length -gt 64MB) { throw 'Release ZIP exceeds the size limit.' }
    $store = Join-Path $script:StateRoot 'releases'
    [void][IO.Directory]::CreateDirectory($store)
    $stage = Join-Path $store ("staging-" + [guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($stage)
    $candidate = Expand-VerifiedRelease $Archive $digest $stage
    Test-ReleaseCompatibility $current $candidate
    if ($feed -and ($candidate.Commit -ne $feed.commit -or $candidate.Sequence -ne [int]$feed.sequence -or
        $candidate.Version -ne $feed.version)) { throw 'Release ZIP metadata does not match the feed.' }
    (Invoke-Native $script:PowerShell @('-NoProfile','-ExecutionPolicy','Bypass','-File',
        "$stage\launcher\windows\launcher.ps1",'-SelfTest') -TimeoutSeconds 90).Output
    $destination = Join-Path $store ("build-$($candidate.Sequence)-$($candidate.Commit)")
    if (!(Test-Path -LiteralPath $destination)) { [IO.Directory]::Move($stage, $destination) }
    else {
        $existing = Get-ReleaseIdentity $destination
        if ($existing.Commit -ne $candidate.Commit -or $existing.Sequence -ne $candidate.Sequence) {
            throw 'Existing staged release has a different identity.'
        }
    }
    $linux = Get-LinuxPath $destination
    (Invoke-Wsl @('-u','lac','--exec','python3',"$linux/release/stack.py",'--help')).Output
    Set-ActiveRelease $settings $settingsPath $destination $linux
    "Activated $($candidate.Version) build $($candidate.Sequence). Restart the launcher."
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
} finally {
    if ($stage -and (Test-Path -LiteralPath $stage)) { Remove-Item -LiteralPath $stage -Recurse -Force }
    if ($download -and (Test-Path -LiteralPath $download)) { Remove-Item -LiteralPath $download -Force }
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
