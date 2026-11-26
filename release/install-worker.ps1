param([Parameter(Mandatory)][string]$Request)
. "$PSScriptRoot\Common.ps1"
$settings = Get-Content -LiteralPath $Request -Raw -Encoding UTF8 | ConvertFrom-Json
$mutex = New-Object Threading.Mutex($false, 'Local\LocalAICenter-Alpha-Installer')
$locked = $false
try {
    try { $locked = $mutex.WaitOne(0) } catch [Threading.AbandonedMutexException] { $locked = $true }
    if (!$locked) { throw 'Installation is already running' }
    Write-Output '[1/6] Windows and storage preflight'
    $hostInfo = Get-HostInfo
    if ($hostInfo.Arch -ne 'AMD64') { throw 'This alpha bundle requires Windows x64.' }
    if ($hostInfo.Build -lt 22000 -or !$hostInfo.Virtual -or $hostInfo.Ram -lt 8) {
        throw 'Windows 11, hardware virtualization and at least 8 GiB of RAM are required.'
    }
    foreach ($folder in @($settings.Project, $settings.Vhd, $settings.Shortcuts)) {
        if ($folder -notmatch '^[A-Za-z]:\\.+') { throw 'Use absolute local Windows folder paths.' }
        $drive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($folder))
        if ($drive.DriveType -ne 'Fixed' -or $drive.DriveFormat -ne 'NTFS') {
            throw "A fixed NTFS disk is required for $folder"
        }
        if ($drive.AvailableFreeSpace -lt 2GB) { throw "Insufficient free space for $folder" }
    }
    $separator = [IO.Path]::DirectorySeparatorChar
    $projectPath = [IO.Path]::GetFullPath($settings.Project).TrimEnd($separator) + $separator
    $diskPath = [IO.Path]::GetFullPath($settings.Vhd).TrimEnd($separator) + $separator
    if ($projectPath.StartsWith($diskPath,[StringComparison]::OrdinalIgnoreCase) -or
        $diskPath.StartsWith($projectPath,[StringComparison]::OrdinalIgnoreCase)) {
        throw 'Choose separate program and virtual disk folders.'
    }
    $vhdDrive = [IO.DriveInfo]::new([IO.Path]::GetPathRoot($settings.Vhd))
    $diskRequired = if ($settings.Components -contains 'comfyui') { 45 } elseif ($settings.Components -contains 'open-webui') { 20 } else { 10 }
    if ($settings.Data -notmatch '^/home/lac/[A-Za-z0-9_. /-]+$' -or $settings.Data -match '(^|/)\.{1,2}(/|$)') {
        throw 'Choose a WSL data directory below /home/lac.'
    }
    $profiles = Get-Content "$PSScriptRoot\components.json" -Raw | ConvertFrom-Json
    $known = @(Get-ProfileComponents $profiles full) + 'ai-teacher'
    if (@($settings.Components | Where-Object { $_ -notin $known }).Count) { throw 'Unknown component selection' }
    if (!$settings.Components.Count) { throw 'Select at least one component' }
    if (($settings.Components -contains 'ai-teacher') -and $settings.Teacher -and
        !(Test-Path -LiteralPath (Join-Path $settings.Teacher 'scripts\install.py') -PathType Leaf)) {
        throw 'Choose an AI Teacher checkout.'
    }
    Write-Output '[2/6] WSL2 availability'
    $version = Invoke-Native 'wsl.exe' @('--version') -AllowFailure
    $status = Invoke-Native 'wsl.exe' @('--status') -AllowFailure
    if ($version.Code -ne 0 -or $status.Code -ne 0) {
        $resume = Join-Arguments @($script:PowerShell, '-NoProfile', '-STA', '-ExecutionPolicy', 'Bypass',
                                    '-WindowStyle', 'Hidden', '-File', "$PSScriptRoot\Install-LocalAI.ps1", '-Resume')
        if ($resume.Length -gt 260) { throw 'Move the installer to a shorter path before enabling WSL.' }
        $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce'
        [void](New-Item -Path $key -Force)
        Set-ItemProperty $key -Name 'LocalAICenterAlphaResume' -Value $resume
        $p = Start-Process 'wsl.exe' -Verb RunAs -ArgumentList '--install --no-distribution' -Wait -PassThru
        if ($p.ExitCode -notin @(0, 3010)) { throw "WSL installation returned $($p.ExitCode)." }
        Write-Output 'Restart Windows to continue. If setup does not reopen, run Install-LocalAI.cmd again.'
        exit 10
    }
    $listed = Invoke-Native 'wsl.exe' @('--list', '--quiet') -AllowFailure
    $exists = $script:Distro -in @($listed.Output -split '\r?\n' | ForEach-Object { $_.Trim() })
    if (!$exists -and $vhdDrive.AvailableFreeSpace -lt ($diskRequired * 1GB)) {
        throw "At least $diskRequired GiB of free space is required on the distribution drive."
    }
    $ownership = Join-Path $script:StateRoot 'distribution.json'
    if ($exists -and !(Test-Path -LiteralPath $ownership)) { throw 'The distribution name is already in use.' }
    if (Test-Path -LiteralPath $ownership) {
        $owner = Get-Content -LiteralPath $ownership -Raw | ConvertFrom-Json
        if ($settings.Vhd -ne $owner.Vhd) { throw 'Changing the WSL virtual disk path requires a separate migration.' }
        if ($settings.Data -ne $owner.Data -or $settings.Project -ne $owner.Project) {
            throw 'Project and data paths are fixed for this installation.'
        }
    }
    $source = Split-Path $PSScriptRoot
    $destination = [IO.Path]::GetFullPath($settings.Project)
    $marker = Join-Path $destination '.local-ai-center-alpha'
    if ($source -eq $destination) { throw 'Choose a separate project folder.' }
    if ((Test-Path -LiteralPath $destination) -and !(Test-Path -LiteralPath $marker) -and
        @(Get-ChildItem -LiteralPath $destination -Force).Count) { throw 'The project folder must be empty.' }
    Write-Output '[3/6] Verify and copy release files'
    $manifest = Test-ReleaseManifest $source
    [void][IO.Directory]::CreateDirectory($destination)
    [IO.File]::WriteAllText($marker, 'Local AI Center alpha')
    $files = @($manifest.files.PSObject.Properties.Name) + 'release-manifest.json'
    foreach ($entry in $files) {
        $target = Join-Path $destination $entry
        [void][IO.Directory]::CreateDirectory((Split-Path $target))
        $staged = "$target.$PID.incoming"
        [IO.File]::Copy((Join-Path $source $entry), $staged, $true)
        Publish-File $staged $target
    }

    Write-Output '[4/6] Dedicated Ubuntu 24.04'
    if (!$exists) {
        if ((Test-Path -LiteralPath $settings.Vhd) -and @(Get-ChildItem -LiteralPath $settings.Vhd -Force).Count) {
            throw 'The virtual disk folder must be empty.'
        }
        $name = 'ubuntu-noble-wsl-amd64-24.04lts.rootfs.tar.gz'
        $url = 'https://cloud-images.ubuntu.com/wsl/releases/24.04/current'
        $sums = (Invoke-WebRequest -UseBasicParsing "$url/SHA256SUMS").Content
        if ($sums -is [byte[]]) { $sums = [Text.Encoding]::UTF8.GetString($sums) }
        if ($sums -notmatch "(?m)^([a-f0-9]{64})\s+\*?$([regex]::Escape($name))\s*$") {
            throw 'Cannot verify Ubuntu image checksum'
        }
        $expected = $Matches[1]
        $rootfs = Join-Path $script:StateRoot $name
        if (!(Test-Path -LiteralPath $rootfs) -or (Get-FileHash -LiteralPath $rootfs).Hash -ne $expected) {
            $download = Invoke-Native 'curl.exe' @('-fLS','--retry','3','-C','-','-o',"$rootfs.part","$url/$name") -AllowFailure
            if ($download.Code -ne 0) { throw "Ubuntu download failed. $($download.Error)" }
            if ((Get-FileHash -LiteralPath "$rootfs.part").Hash -ne $expected) {
                Remove-Item -LiteralPath "$rootfs.part"
                throw 'Ubuntu image SHA256 mismatch. Start again to download a fresh copy.'
            }
            Move-Item -LiteralPath "$rootfs.part" -Destination $rootfs -Force
        }
        [void][IO.Directory]::CreateDirectory($settings.Vhd)
        Write-JsonFile $ownership @{ Vhd = $settings.Vhd; Data = $settings.Data; Project = $settings.Project }
        (Invoke-Native 'wsl.exe' @('--import', $script:Distro, $settings.Vhd, $rootfs, '--version', '2')).Output
    }
    $kernel = (Invoke-Wsl @('-u', 'root', '--exec', 'uname', '-r')).Output
    if ($kernel -notmatch '(?i)WSL2') { throw 'The dedicated distro must run in WSL2.' }
    $linuxRoot = Get-LinuxPath $destination
    $markerCheck = Invoke-Wsl @('-u', 'root', '--exec', 'test', '-f', '/etc/local-ai-center/owned') -AllowFailure
    if ($markerCheck.Code -ne 0) {
        (Invoke-Wsl @('-u', 'root', '--exec', 'bash', "$linuxRoot/release/bootstrap-linux.sh")).Output
        (Invoke-Native 'wsl.exe' @('--terminate', $script:Distro)).Output
    }
    if ((Invoke-Wsl @('-u', 'root', '--exec', 'cat', '/proc/1/comm')).Output -ne 'systemd') {
        throw 'Unable to activate systemd in the dedicated distribution.'
    }
    Write-Output '[5/6] Docker, runtime and selected components'
    $dockerComponents = @('ollama','open-webui','searxng','qdrant','n8n','aider','continue','litellm','codex-qwen')
    $runtime = if (@($settings.Components | Where-Object { $_ -in $dockerComponents }).Count) { 'docker' } else { 'base' }
    $argsLinux = @('-d',$script:Distro,'-u','root','--exec','bash',"$linuxRoot/release/install-runtime.sh",$runtime,$settings.Data)
    if ($settings.Components -contains 'playwright') { $argsLinux += 'playwright' }
    & wsl.exe @argsLinux
    if ($LASTEXITCODE -ne 0) { throw 'Linux runtime installation failed.' }
    $settings | Add-Member -NotePropertyName LinuxRoot -NotePropertyValue $linuxRoot -Force
    if ($settings.Components -contains 'continue') { Install-Continue }
    $ports = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners() |
        ForEach-Object { $_.Port } | Sort-Object -Unique
    $command = @('install','--components',($settings.Components -join ','),'--ram',"$($hostInfo.Ram)",
                 '--vram',"$($hostInfo.Vram)","--reserved=$($ports -join ',')")
    $teacherArchive = $null
    try {
        if ($settings.Teacher -and $settings.Components -contains 'ai-teacher') {
            if ($settings.Teacher -match '^\\\\(?:wsl\$|wsl\.localhost)\\([^\\]+)\\(.+)$') {
                $origin = $Matches[1]
                $teacherPath = '/' + $Matches[2].Replace('\','/')
                $teacherArchive = Join-Path $script:StateRoot ("teacher-" + [guid]::NewGuid().ToString('N') + ".tar")
                $export = (Invoke-Native 'wsl.exe' @('-d',$origin,'--exec','wslpath','-u',$teacherArchive)).Output
                (Invoke-Native 'wsl.exe' @('-d',$origin,'--exec','git','-C',$teacherPath,
                    'archive','--format=tar',"--output=$export",'HEAD')).Output
                $command += @('--teacher-archive', (Get-LinuxPath $teacherArchive))
            } else {
                $command += @('--teacher-source', (Get-LinuxPath $settings.Teacher))
            }
        }
        $stackArgs = Get-StackArguments $settings $command
        & wsl.exe @stackArgs
        if ($LASTEXITCODE -ne 0) { throw 'Component installation failed. Reopen the installer to resume.' }
    } finally {
        if ($teacherArchive -and (Test-Path -LiteralPath $teacherArchive)) {
            Remove-Item -LiteralPath $teacherArchive
        }
    }
    Write-Output '[6/6] Launcher and shortcut'
    $config = Invoke-Wsl @('-u','lac','--exec','cat',"$($settings.Data)/ready.json")
    if ($settings.Components -contains 'continue') { Write-ContinueConfig $settings }
    $settings | Add-Member -NotePropertyName Installed -NotePropertyValue ($config.Output | ConvertFrom-Json) -Force
    $preferences = Join-Path $script:StateRoot 'settings.json'
    if (Test-Path -LiteralPath $preferences) {
        $old = Get-Content -LiteralPath $preferences -Raw | ConvertFrom-Json
        foreach ($name in @('FullAccess','WorkingFolder')) {
            if ($old.PSObject.Properties[$name]) { $settings | Add-Member -NotePropertyName $name -NotePropertyValue $old.$name -Force }
        }
    }
    Write-JsonFile $preferences $settings
    [void][IO.Directory]::CreateDirectory($settings.Shortcuts)
    $link = Join-Path $settings.Shortcuts 'Local AI Center Alpha.lnk'
    if (!(Test-Path -LiteralPath $link)) {
        $shell = New-Object -ComObject WScript.Shell
        $shortcut = $shell.CreateShortcut($link)
        $shortcut.TargetPath = Join-Path $env:WINDIR 'System32\wscript.exe'
        $shortcut.Arguments = Join-Arguments @("$destination\release\run-hidden.vbs", "$destination\launcher\windows\launcher.ps1")
        $shortcut.WorkingDirectory = $destination
        $shortcut.Save()
    }
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce'
    Remove-ItemProperty $key -Name 'LocalAICenterAlphaResume' -ErrorAction SilentlyContinue
    Write-Output 'Installation completed.'
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
