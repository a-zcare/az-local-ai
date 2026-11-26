$ErrorActionPreference = "Stop"

$Path = Join-Path $PSScriptRoot "launcher.ps1"
$Tokens = $null
$Errors = $null

[System.Management.Automation.Language.Parser]::ParseFile(
    $Path,
    [ref]$Tokens,
    [ref]$Errors
) | Out-Null

if ($Errors.Count -gt 0) {
    $Errors | Format-List
    exit 1
}

Write-Host "Launcher syntax: PASS"
exit 0
