param([string]$Root = (Split-Path $PSScriptRoot))
$ErrorActionPreference = 'Stop'
Get-ChildItem -LiteralPath $Root -Recurse -Filter '*.ps1' | ForEach-Object {
    $tokens = $null
    $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($_.FullName,[ref]$tokens,[ref]$errors)
    if ($errors.Count) { throw "$($_.Name): $($errors -join [Environment]::NewLine)" }
    "PASS $($_.Name)"
}
& "$Root\launcher\windows\launcher.ps1" -SelfTest
