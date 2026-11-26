$ErrorActionPreference = 'Stop'
$script:Distro = 'LocalAI-Center-Alpha'
$script:StateRoot = Join-Path $env:LOCALAPPDATA 'LocalAICenter-Alpha'
$script:PowerShell = Join-Path $PSHOME 'powershell.exe'

function Quote-Argument([string]$Value) {
    if ($Value -and $Value -notmatch '[\s"]') { return $Value }
    '"' + [regex]::Replace($Value, '(\\*)("|$)', {
        param($match)
        $slashes = $match.Groups[1].Value
        if ($match.Groups[2].Value -eq '"') { return $slashes + $slashes + '\"' }
        $slashes + $slashes
    }) + '"'
}

function Join-Arguments([string[]]$Values) {
    ($Values | ForEach-Object { Quote-Argument $_ }) -join ' '
}

function Invoke-Native([string]$File, [string[]]$Arguments, [switch]$AllowFailure, [int]$TimeoutSeconds = 0) {
    $info = New-Object Diagnostics.ProcessStartInfo
    $info.FileName = $File
    $info.Arguments = Join-Arguments $Arguments
    $info.UseShellExecute = $false
    $info.CreateNoWindow = $true
    $info.RedirectStandardOutput = $true
    $info.RedirectStandardError = $true
    $info.StandardOutputEncoding = [Text.Encoding]::UTF8
    $info.StandardErrorEncoding = [Text.Encoding]::UTF8
    $process = [Diagnostics.Process]::Start($info)
    try {
        $stdout = $process.StandardOutput.ReadToEndAsync()
        $stderr = $process.StandardError.ReadToEndAsync()
        if ($TimeoutSeconds -gt 0 -and !$process.WaitForExit($TimeoutSeconds * 1000)) {
            $process.Kill()
            if (!$AllowFailure) { throw "$File timed out." }
            return [pscustomobject]@{ Code = 124; Output = ''; Error = 'Process timed out.' }
        }
        $process.WaitForExit()
        $out = $stdout.GetAwaiter().GetResult().Replace([string][char]0, '')
        $err = $stderr.GetAwaiter().GetResult().Replace([string][char]0, '')
        if (!$AllowFailure -and $process.ExitCode -ne 0) {
            throw "$File exited with $($process.ExitCode). $out $err"
        }
        [pscustomobject]@{ Code = $process.ExitCode; Output = $out.Trim(); Error = $err.Trim() }
    } finally { $process.Dispose() }
}

function Test-WslTransportError($Result) {
    $Result.Code -eq 124 -or ("$($Result.Output) $($Result.Error)" -match
        '(?i)UtilAcceptVsock.*accept4 failed 110|HCS_E_CONNECTION_TIMEOUT|Wsl/(?:Service|Interop)/.*(?:TIMEOUT|0x800705b4)')
}

function Invoke-WslTransport([string[]]$Arguments, [switch]$AllowFailure,
                             [int]$Attempts = 3, [int]$TimeoutSeconds = 45) {
    for ($i = 1; $i -le $Attempts; $i++) {
        $r = Invoke-Native 'wsl.exe' $Arguments -AllowFailure -TimeoutSeconds $TimeoutSeconds
        $transport = $r.Code -ne 0 -and (Test-WslTransportError $r)
        if (!$transport) { break }
        if ($i -lt $Attempts) {
            [Console]::Error.WriteLine("WSL transport attempt $i/$Attempts failed: $($r.Error)")
            Start-Sleep -Seconds (2 * $i)
        }
    }
    if ($transport) {
        throw "WSL transport failed after $Attempts attempt(s). Resume from Windows after WSL responds. Installer checkpoints are retained. $($r.Error)"
    }
    if (!$AllowFailure -and $r.Code -ne 0) {
        throw "WSL command exited with $($r.Code). $($r.Output) $($r.Error)"
    }
    $r
}

function Invoke-Wsl([string[]]$Arguments, [switch]$AllowFailure,
                    [int]$Attempts = 3, [int]$TimeoutSeconds = 45) {
    $options = @{ Arguments = @('-d', $script:Distro) + $Arguments; AllowFailure = $AllowFailure
                  Attempts = $Attempts; TimeoutSeconds = $TimeoutSeconds }
    Invoke-WslTransport @options
}

function ConvertTo-WorkerPayload($Value) {
    [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -InputObject $Value -Compress)))
}

function Get-LinuxPath([string]$Path) {
    (Invoke-Wsl @('-u', 'root', '--exec', 'wslpath', '-u', $Path)).Output
}

function Get-HostInfo {
    $os = Get-CimInstance Win32_OperatingSystem
    $system = Get-CimInstance Win32_ComputerSystem
    $processors = @(Get-CimInstance Win32_Processor)
    $adapters = @(Get-CimInstance Win32_VideoController)
    $gpu = @($adapters | ForEach-Object { $_.Name })
    $vendors = @($adapters | ForEach-Object {
        switch -Regex ($_.PNPDeviceID) {
            'VEN_10DE' { 'NVIDIA CUDA candidate' }
            'VEN_1002' { 'AMD detected (CPU in this package)' }
            'VEN_8086' { 'Intel detected (CPU in this package)' }
        }
    } | Select-Object -Unique)
    $vram = 0
    if (Get-Command nvidia-smi.exe -ErrorAction SilentlyContinue) {
        $query = Invoke-Native 'nvidia-smi.exe' @('--query-gpu=memory.total','--format=csv,noheader,nounits') -AllowFailure -TimeoutSeconds 12
        foreach ($line in ($query.Output -split '\r?\n')) {
            if ($line -match '^\s*(\d+)\s*$') { $vram = [Math]::Max($vram, [int]$Matches[1]) }
        }
    }
    [pscustomobject]@{
        Build = [int]$os.BuildNumber
        Ram = [int][Math]::Floor($system.TotalPhysicalMemory / 1GB)
        Virtual = [bool]($system.HypervisorPresent -or ($processors | Where-Object VirtualizationFirmwareEnabled))
        Vram = [int][Math]::Round($vram / 1024, 0)
        GpuSupport = $vendors -join ' / '
        Gpu = $gpu -join ', '
        Arch = [string](Get-ItemPropertyValue 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Environment' PROCESSOR_ARCHITECTURE)
    }
}

function Get-ProfileComponents($Profiles, [string]$Name) {
    foreach ($item in $Profiles.$Name) {
        if ($item.StartsWith('@')) { Get-ProfileComponents $Profiles $item.Substring(1) }
        else { $item }
    }
}

function Publish-File([string]$Staged, [string]$Path) {
    if ([IO.File]::Exists($Path)) {
        $backup = "$Staged.previous"
        [IO.File]::Replace($Staged, $Path, $backup)
        Remove-Item -LiteralPath $backup
    } else { [IO.File]::Move($Staged, $Path) }
}

function Write-JsonFile([string]$Path, $Value) {
    $temp = "$Path.$PID.tmp"
    [IO.File]::WriteAllText($temp, ($Value | ConvertTo-Json -Depth 10), [Text.UTF8Encoding]::new($false))
    Publish-File $temp $Path
}

function Select-Folder([string]$Initial) {
    $picker = New-Object Windows.Forms.FolderBrowserDialog
    try {
        if (Test-Path -LiteralPath $Initial) { $picker.SelectedPath = $Initial }
        if ($picker.ShowDialog() -eq 'OK') { $picker.SelectedPath }
    } finally { $picker.Dispose() }
}

function Get-StackArguments($Settings, [string[]]$Command) {
    $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($Settings.Vhd))
    @('-d', $script:Distro, '-u', 'lac', '--exec',
        'bash', "$($Settings.LinuxRoot)/release/control.sh", '--data', $Settings.Data, '--host-free', [string]$drive.AvailableFreeSpace) + $Command
}

function Start-Worker([string]$File, [string[]]$Arguments) {
    $logs = Join-Path $script:StateRoot 'logs'
    [void][IO.Directory]::CreateDirectory($logs)
    $prefix = Join-Path $logs ("{0:yyyyMMdd-HHmmss}-{1}" -f (Get-Date), [guid]::NewGuid().ToString('N'))
    $params = @{
        FilePath = $File; ArgumentList = (Join-Arguments $Arguments); WindowStyle = 'Hidden'
        RedirectStandardOutput = "$prefix.out"; RedirectStandardError = "$prefix.err"; PassThru = $true
    }
    $process = Start-Process @params
    [pscustomobject]@{ Process = $process; Prefix = $prefix; Watch = [Diagnostics.Stopwatch]::StartNew() }
}

function Read-Worker($Worker) {
    $out = Get-Content -LiteralPath "$($Worker.Prefix).out" -Encoding UTF8 -Tail 120 -ErrorAction SilentlyContinue
    $err = Get-Content -LiteralPath "$($Worker.Prefix).err" -Encoding UTF8 -Tail 120 -ErrorAction SilentlyContinue
    (@($out) + @($err)) -join [Environment]::NewLine
}

function Get-VSCode {
    @((Join-Path $env:LOCALAPPDATA 'Programs\Microsoft VS Code\Code.exe'),
      (Join-Path $env:ProgramFiles 'Microsoft VS Code\Code.exe')) |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}

function Get-ContinueArguments([string]$ContinueRoot) {
    @('--user-data-dir', (Join-Path $ContinueRoot 'editor'),
      '--extensions-dir', (Join-Path $ContinueRoot 'extensions'))
}

function Install-Continue {
    $code = Get-VSCode
    if (!$code) {
        if (!(Get-Command winget.exe -ErrorAction SilentlyContinue)) {
            throw 'Install VS Code or Windows App Installer to provision Continue.'
        }
        (Invoke-Native 'winget.exe' @('install','--id','Microsoft.VisualStudioCode','--exact',
            '--scope','user','--source','winget','--accept-package-agreements','--accept-source-agreements')).Output
        $code = Get-VSCode
        if (!$code) { throw 'VS Code is unavailable after installation.' }
    }
    $continueRoot = Join-Path $script:StateRoot 'continue'
    [void][IO.Directory]::CreateDirectory($continueRoot)
    $cli = Join-Path (Split-Path $code) 'resources\app\out\cli.js'
    $cliArgs = @($cli) + (Get-ContinueArguments $continueRoot)
    $previous = $env:ELECTRON_RUN_AS_NODE
    $env:ELECTRON_RUN_AS_NODE = '1'
    try {
        $installed = (Invoke-Native $code ($cliArgs + '--list-extensions')).Output -split '\r?\n'
        if ('continue.continue' -notin $installed) {
            (Invoke-Native $code ($cliArgs + @('--install-extension','Continue.continue'))).Output
        }
    } finally { $env:ELECTRON_RUN_AS_NODE = $previous }
}

function Write-ContinueConfig($Settings) {
    $continueRoot = Join-Path $script:StateRoot 'continue'
    $contents = (Invoke-Wsl @('-u','lac','--exec','cat',"$($Settings.Data)/continue-config.yaml")).Output
    $target = Join-Path $continueRoot 'config.yaml'
    if (!(Test-Path -LiteralPath $target)) { [IO.File]::WriteAllText($target, $contents) }
}

function Test-ReleaseManifest([string]$PackageRoot) {
    $path = Join-Path $PackageRoot 'release-manifest.json'
    $manifest = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($manifest.version -notmatch '^v[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.]+)?$' -or
        $manifest.commit -notmatch '^[a-f0-9]{40}$' -or !$manifest.files) { throw 'Unexpected release manifest' }
    foreach ($entry in $manifest.files.PSObject.Properties) {
        if ($entry.Name -notmatch '^[A-Za-z0-9_.\-/]+$' -or $entry.Name -match '(^|/)\.\.?(/|$)') {
            throw 'Unsafe release manifest path'
        }
        $file = Join-Path $PackageRoot $entry.Name
        if ((Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash -ne $entry.Value) {
            throw "Package checksum mismatch for $($entry.Name)"
        }
    }
    $manifest
}

function New-LauncherShortcut([string]$Project, [string]$Folder) {
    [void][IO.Directory]::CreateDirectory($Folder)
    $link = Join-Path $Folder 'Local AI Center Alpha.lnk'
    if (Test-Path -LiteralPath $link) { return $link }
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($link)
    $shortcut.TargetPath = Join-Path $env:WINDIR 'System32\wscript.exe'
    $shortcut.Arguments = Join-Arguments @("$Project\release\run-hidden.vbs", "$Project\launcher\windows\launcher.ps1")
    $shortcut.WorkingDirectory = $Project
    $shortcut.Save()
    $link
}
