param(
    [string]$Distro = "Ubuntu"
)

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$Root = (Resolve-Path "$PSScriptRoot\..\..").Path

$LinuxRoot = (
    wsl.exe -d $Distro --exec wslpath -u "$Root"
).Trim()

if ($LASTEXITCODE -ne 0 -or -not $LinuxRoot) {
    throw "Cannot locate project in WSL"
}

$Config = Get-Content "$Root\launcher\apps.json" -Raw |
    ConvertFrom-Json

$Ports = @{}

if (Test-Path "$Root\.env") {
    Get-Content "$Root\.env" | ForEach-Object {
        if ($_ -match '^([A-Z_]+_PORT)=(\d+)$') {
            $Ports[$Matches[1]] = $Matches[2]
        }
    }
}

$form = New-Object System.Windows.Forms.Form
$form.Text = "Local AI Center"
$form.Size = New-Object System.Drawing.Size(650,615)
$form.StartPosition = "CenterScreen"
$form.FormBorderStyle = "FixedSingle"
$form.MaximizeBox = $false
$form.Font = New-Object System.Drawing.Font("Segoe UI",10)

$title = New-Object System.Windows.Forms.Label
$title.Text = "Local AI Center"
$title.Font = New-Object System.Drawing.Font("Segoe UI",20)
$title.SetBounds(20,15,580,45)
$form.Controls.Add($title)

$output = New-Object System.Windows.Forms.TextBox
$output.Multiline = $true
$output.ReadOnly = $true
$output.ScrollBars = "Vertical"
$output.Font = New-Object System.Drawing.Font("Consolas",10)
$output.SetBounds(20,340,590,190)
$form.Controls.Add($output)

$status = New-Object System.Windows.Forms.Label
$status.Text = "Ready"
$status.SetBounds(20,540,590,25)
$form.Controls.Add($status)

function Add-Button {
    param($Text,$X,$Y,$Action)

    $button = New-Object System.Windows.Forms.Button
    $button.Text = $Text
    $button.SetBounds($X,$Y,185,42)
    $button.Add_Click($Action)
    $form.Controls.Add($button)
}

$i = 0

foreach ($app in $Config.apps) {
    $port = $app.port

    if ($app.port_key -and $Ports.ContainsKey($app.port_key)) {
        $port = $Ports[$app.port_key]
    }

    $url = "http://localhost:$port" + $app.path

    $action = {
        Start-Process $url
    }.GetNewClosure()

    Add-Button $app.name `
        (20 + ($i % 3) * 200) `
        (75 + [Math]::Floor($i / 3) * 50) `
        $action

    $i++
}

Add-Button "Status" 20 240 {
    $output.Text = (
        wsl.exe -d $Distro --cd "$LinuxRoot" `
            --exec python3 scripts/health.py 2>&1 |
            Out-String
    )
}

Add-Button "Hardware" 220 240 {
    $output.Text = (
        wsl.exe -d $Distro --cd "$LinuxRoot" `
            --exec python3 installer/hardware.py 2>&1 |
            Out-String
    )
}

Add-Button "Models" 420 240 {
    $output.Text = (
        wsl.exe -d $Distro --cd "$LinuxRoot" `
            --exec ollama list 2>&1 |
            Out-String
    )
}

Add-Button "Start Standard" 20 290 {
    Start-Process wsl.exe -ArgumentList @(
        "-d",$Distro,"--cd",('"' + $LinuxRoot + '"'),
        "--exec","bash","scripts/manage.sh","start","standard"
    )
}

Add-Button "Start All" 220 290 {
    Start-Process wsl.exe -ArgumentList @(
        "-d",$Distro,"--cd",('"' + $LinuxRoot + '"'),
        "--exec","bash","scripts/manage.sh","start","full"
    )
}

Add-Button "Stop" 420 290 {
    Start-Process wsl.exe -ArgumentList @(
        "-d",$Distro,"--cd",('"' + $LinuxRoot + '"'),
        "--exec","bash","scripts/manage.sh","stop"
    )
}

[void]$form.ShowDialog()
