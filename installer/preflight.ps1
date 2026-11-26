$ErrorActionPreference = "Continue"

Write-Host "====================================" -ForegroundColor Cyan
Write-Host " Local AI Center - Windows Check"
Write-Host "====================================" -ForegroundColor Cyan

Write-Host "`n===== WINDOWS ====="
Get-CimInstance Win32_OperatingSystem |
    Select-Object Caption, Version, OSArchitecture |
    Format-List

Write-Host "`n===== HARDWARE ====="
Get-CimInstance Win32_ComputerSystem |
    Select-Object Manufacturer, Model,
    @{Name="RAM_GB";Expression={
        [math]::Round($_.TotalPhysicalMemory / 1GB, 2)
    }} |
    Format-List

Get-CimInstance Win32_Processor |
    Select-Object Name, NumberOfCores,
    NumberOfLogicalProcessors,
    VirtualizationFirmwareEnabled |
    Format-List

Write-Host "`n===== GPU ====="
Get-CimInstance Win32_VideoController |
    Select-Object Name, DriverVersion |
    Format-Table -AutoSize

if (Get-Command nvidia-smi -ErrorAction SilentlyContinue) {
    nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv
}

Write-Host "`n===== STORAGE ====="
Get-PSDrive -PSProvider FileSystem |
    Select-Object Name,
    @{Name="Free_GB";Expression={
        [math]::Round($_.Free / 1GB, 2)
    }} |
    Format-Table -AutoSize

Write-Host "`n===== WSL ====="
if (Get-Command wsl.exe -ErrorAction SilentlyContinue) {
    wsl.exe --version
    wsl.exe --status
    wsl.exe --list --verbose
} else {
    Write-Host "WSL: MISSING" -ForegroundColor Yellow
}

Write-Host "`n===== SOFTWARE ====="
foreach ($cmd in @("docker", "git", "winget", "code", "ollama")) {
    if (Get-Command $cmd -ErrorAction SilentlyContinue) {
        Write-Host "${cmd}: INSTALLED" -ForegroundColor Green
    } else {
        Write-Host "${cmd}: NOT FOUND IN WINDOWS PATH" -ForegroundColor Yellow
    }
}

Write-Host "`n===== WSL CONFIG ====="
$config = Join-Path $env:USERPROFILE ".wslconfig"

if (Test-Path $config) {
    Get-Content $config
} else {
    Write-Host "Default WSL settings"
}

Write-Host "`nSystem check completed." -ForegroundColor Green
