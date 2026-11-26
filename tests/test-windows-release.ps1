param([string]$Archive)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
. "$root\release\Update.ps1"
$script:transportCalls = 0
function Invoke-Native {
    param($File, $Arguments, [switch]$AllowFailure, [int]$TimeoutSeconds)
    $script:transportCalls++
    if ($script:transportCalls -lt 3) {
        return [pscustomobject]@{ Code = 1; Output = ''; Error = 'WSL ERROR: UtilAcceptVsock:273: accept4 failed 110' }
    }
    [pscustomobject]@{ Code = 0; Output = 'ready'; Error = '' }
}
function Start-Sleep {}
if ((Invoke-WslTransport @('--status')).Output -ne 'ready' -or $script:transportCalls -ne 3) {
    throw 'Transport retry did not recover on the third attempt.'
}
$script:transportCalls = 0
try { Invoke-WslTransport @('--status') -Attempts 2; throw 'Unexpected recovery' }
catch { if ($_.Exception.Message -notmatch 'WSL transport failed after 2') { throw } }
if ($script:transportCalls -ne 2) { throw 'Transport retry was unbounded.' }
function Invoke-Native {
    param($File, $Arguments, [switch]$AllowFailure, [int]$TimeoutSeconds)
    $script:transportCalls++
    [pscustomobject]@{ Code = 2; Output = ''; Error = 'Application error' }
}
$script:transportCalls = 0
try { Invoke-WslTransport @('--status'); throw 'Unexpected command success' }
catch { if ($script:transportCalls -ne 1 -or $_.Exception.Message -notmatch 'Application error') { throw } }
'PASS WSL transport retry, exhausted recovery and single attempt for application failure'

if ($Archive) {
    $temp = Join-Path ([IO.Path]::GetTempPath()) ("lac-update-test-" + [guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($temp)
    try {
        $digest = (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash
        $candidate = Expand-VerifiedRelease $Archive $digest (Join-Path $temp 'candidate')
        Test-ReleaseCompatibility ([pscustomobject]@{ Schema = $candidate.Schema; Sequence = ($candidate.Sequence - 1) }) $candidate
        try { Test-ReleaseCompatibility $candidate $candidate; throw 'Unexpected compatibility' }
        catch { if ($_.Exception.Message -notmatch 'not newer') { throw } }
        try { Expand-VerifiedRelease $Archive ('0' * 64) (Join-Path $temp 'bad'); throw 'Unexpected integrity success' }
        catch { if ($_.Exception.Message -notmatch 'SHA256 mismatch') { throw } }
        try {
            Test-ReleaseCompatibility $candidate ([pscustomobject]@{ Schema = $candidate.Schema + 1
                                                                     Sequence = $candidate.Sequence + 1 })
            throw 'Unexpected schema compatibility'
        } catch { if ($_.Exception.Message -notmatch 'requires a runtime migration') { throw } }
        try { Get-ReleaseFeed 'http://example.invalid/release-feed.json'; throw 'Unexpected insecure feed success' }
        catch { if ($_.Exception.Message -notmatch 'trusted HTTPS') { throw } }
        $badZip = Join-Path $temp 'unsafe.zip'
        $zip = [IO.Compression.ZipFile]::Open($badZip,[IO.Compression.ZipArchiveMode]::Create)
        try { [void]$zip.CreateEntry('../escape.txt') } finally { $zip.Dispose() }
        $badDigest = (Get-FileHash -LiteralPath $badZip -Algorithm SHA256).Hash
        try { Expand-VerifiedRelease $badZip $badDigest (Join-Path $temp 'badzip'); throw 'Unexpected unsafe ZIP success' }
        catch { if ($_.Exception.Message -notmatch 'Unsafe ZIP entry') { throw } }
        if (Test-Path -LiteralPath (Join-Path $temp 'escape.txt')) { throw 'ZIP escaped the staging directory.' }
        $path = Join-Path $temp 'settings.json'
        $settings = [pscustomobject]@{ Project = 'stable'; LinuxRoot = 'old-linux'; Data = 'keep-me' }
        Write-JsonFile $path $settings
        Set-ActiveRelease $settings $path 'candidate' 'new-linux'
        $previous = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
        if ($previous.ActiveApp -ne 'candidate' -or $previous.PreviousApp -ne 'stable' -or $previous.Data -ne 'keep-me') {
            throw 'Program activation changed persistent data.'
        }
        Set-ActiveRelease $previous $path $previous.PreviousApp $previous.PreviousLinuxRoot
        $restored = Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
        if ($restored.ActiveApp -ne 'stable' -or $restored.LinuxRoot -ne 'old-linux') { throw 'Rollback failed.' }
        $shortcutRoot = Join-Path $temp 'program with spaces'
        $scriptFolder = Join-Path $shortcutRoot 'launcher\windows'
        $loaderFolder = Join-Path $shortcutRoot 'release'
        [void][IO.Directory]::CreateDirectory($scriptFolder)
        [void][IO.Directory]::CreateDirectory($loaderFolder)
        Copy-Item -LiteralPath "$root\release\run-hidden.vbs" -Destination $loaderFolder
        [IO.File]::WriteAllText((Join-Path $scriptFolder 'launcher.ps1'),
            '[IO.File]::WriteAllText((Join-Path $PSScriptRoot "sentinel"), "OK")')
        $linkFolder = Join-Path $temp 'shortcuts'
        $link = New-LauncherShortcut $shortcutRoot $linkFolder
        $original = (Get-FileHash -LiteralPath $link).Hash
        [void](New-LauncherShortcut "$shortcutRoot absent" $linkFolder)
        if ((Get-FileHash -LiteralPath $link).Hash -ne $original) { throw 'Existing shortcut was overwritten.' }
        Start-Process -FilePath $link
        $sentinel = Join-Path $scriptFolder 'sentinel'
        for ($i = 0; $i -lt 90 -and !(Test-Path -LiteralPath $sentinel); $i++) { [Threading.Thread]::Sleep(200) }
        if (!(Test-Path -LiteralPath $sentinel) -or (Get-Content -LiteralPath $sentinel) -ne 'OK') {
            throw 'The hidden shortcut did not launch its worker.'
        }
        'PASS shortcut creation, path quoting, hidden launch and existing-link retention'
        'PASS verified ZIP, upgrade eligibility, checksum rejection, program activation and rollback'
    } finally { Remove-Item -LiteralPath $temp -Recurse -Force }
}
