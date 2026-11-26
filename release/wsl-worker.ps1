param([Parameter(Mandatory)][string]$Payload)
. "$PSScriptRoot\Common.ps1"
try {
    $request = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Payload)) | ConvertFrom-Json
    if ($request.GpuMode) {
        (Invoke-Wsl @('-u','root','--exec','bash',$request.GpuScript,$request.GpuMode) -TimeoutSeconds 1200 -Attempts 1).Output
    }
    $result = Invoke-WslTransport @($request.Arguments) -Attempts $request.Attempts -TimeoutSeconds 0
    if ($result.Error) { [Console]::Error.WriteLine($result.Error) }
    $result.Output
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}
