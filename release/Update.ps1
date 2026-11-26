. "$PSScriptRoot\Common.ps1"

function Get-ReleaseIdentity([string]$Root) {
    $info = Test-ReleaseManifest $Root
    $sequence = if ($info.sequence) { [int]$info.sequence } else { 1 }
    $schema = if ($info.runtime_schema) { [int]$info.runtime_schema } else { 1 }
    [pscustomobject]@{ Version = $info.version; Sequence = $sequence; Schema = $schema; Commit = $info.commit }
}

function Copy-ReleaseHttp([Uri]$Uri, [IO.Stream]$Target, [long]$Limit, [int]$TimeoutSeconds) {
    Add-Type -AssemblyName System.Net.Http
    $handler = [Net.Http.HttpClientHandler]::new()
    $handler.AllowAutoRedirect = $false
    $client = [Net.Http.HttpClient]::new($handler)
    $cancel = [Threading.CancellationTokenSource]::new([TimeSpan]::FromSeconds($TimeoutSeconds))
    $response = $null
    try {
        $response = $client.GetAsync($Uri, [Net.Http.HttpCompletionOption]::ResponseHeadersRead,
                                     $cancel.Token).GetAwaiter().GetResult()
        if ([int]$response.StatusCode -ne 200 -or $response.Content.Headers.ContentLength -gt $Limit) {
            throw "Invalid release response: HTTP $([int]$response.StatusCode)."
        }
        $source = $response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
        $buffer = New-Object byte[] 65536
        $total = [long]0
        while (($size = $source.ReadAsync($buffer,0,$buffer.Length,$cancel.Token).GetAwaiter().GetResult()) -gt 0) {
            $total += $size
            if ($total -gt $Limit) { throw 'Release response exceeds the download limit.' }
            $Target.Write($buffer,0,$size)
        }
    } finally {
        if ($response) { $response.Dispose() }
        $cancel.Dispose()
        $client.Dispose()
    }
}

function Get-ReleaseFeed([string]$Address) {
    $uri = [Uri]$Address
    if (!$uri.IsAbsoluteUri -or $uri.Scheme -ne 'https' -or $uri.UserInfo -or $uri.Fragment) {
        throw 'Enter a trusted HTTPS release feed URL.'
    }
    $content = [IO.MemoryStream]::new()
    try {
        Copy-ReleaseHttp $uri $content 65536 25
        $feed = [Text.Encoding]::UTF8.GetString($content.ToArray()) | ConvertFrom-Json
    } finally { $content.Dispose() }
    if ($feed.sha256 -notmatch '^[a-f0-9]{64}$' -or $feed.commit -notmatch '^[a-f0-9]{40}$' -or
        $feed.asset -notmatch '^Local-AI-Center-v[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.]+)?-Windows-WSL2\.zip$' -or
        $feed.version -notmatch '^v[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.]+)?$' -or
        [int]$feed.sequence -lt 1 -or [int]$feed.runtime_schema -lt 1) {
        throw 'Release feed metadata is invalid.'
    }
    $feed | Add-Member -NotePropertyName AssetUri -NotePropertyValue ([Uri]::new($uri, [string]$feed.asset))
    $feed
}

function Expand-VerifiedRelease([string]$Archive, [string]$Digest, [string]$Destination) {
    if ($Digest -notmatch '^[a-f0-9]{64}$' -or
        (Get-FileHash -LiteralPath $Archive -Algorithm SHA256).Hash -ne $Digest) {
        throw 'Release ZIP SHA256 mismatch.'
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($Archive)
    try {
        $known = [Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
        $total = [long]0
        if ($zip.Entries.Count -gt 1000) { throw 'Too many release files.' }
        foreach ($entry in $zip.Entries) {
            $name = $entry.FullName
            if ($name -notmatch '^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*$' -or
                $name -match '(?i)(^|/)(\.{1,2}|con(?:\..*)?|prn(?:\..*)?|aux(?:\..*)?|nul(?:\..*)?|(?:com|lpt)[0-9](?:\..*)?)(/|$)' -or
                $name -match '\.(/|$)' -or !$known.Add($name)) { throw "Unsafe ZIP entry: $name" }
            $total += $entry.Length
            if ($total -gt 64MB) { throw 'Release archive exceeds the extraction limit.' }
            $path = Join-Path $Destination $name
            [void][IO.Directory]::CreateDirectory((Split-Path $path))
            [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $path, $false)
        }
        $manifest = Test-ReleaseManifest $Destination
        if ($known.Count -ne @($manifest.files.PSObject.Properties).Count + 1) {
            throw 'Release archive contains files outside its manifest.'
        }
        Get-ReleaseIdentity $Destination
    } finally { $zip.Dispose() }
}

function Test-ReleaseCompatibility($Local, $Candidate) {
    if ($Candidate.Schema -ne $Local.Schema) { throw 'Release requires a runtime migration.' }
    if ($Candidate.Sequence -le $Local.Sequence) { throw 'Release is not newer than the active sequence.' }
}

function Set-ActiveRelease($Settings, [string]$SettingsPath, [string]$Root, [string]$LinuxRoot) {
    $old = if ($Settings.ActiveApp) { $Settings.ActiveApp } else { $Settings.Project }
    $Settings | Add-Member -NotePropertyName PreviousApp -NotePropertyValue $old -Force
    $Settings | Add-Member -NotePropertyName PreviousLinuxRoot -NotePropertyValue $Settings.LinuxRoot -Force
    $Settings | Add-Member -NotePropertyName ActiveApp -NotePropertyValue $Root -Force
    $Settings | Add-Member -NotePropertyName LinuxRoot -NotePropertyValue $LinuxRoot -Force
    Write-JsonFile $SettingsPath $Settings
}
