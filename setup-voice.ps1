$ErrorActionPreference = 'Stop'
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$usqueDir = Join-Path $scriptDir 'usque'
New-Item -ItemType Directory -Force -Path $usqueDir | Out-Null
$usqueExe = Join-Path $usqueDir 'usque.exe'
$wintunDll = Join-Path $usqueDir 'wintun.dll'
$configJson = Join-Path $usqueDir 'config.json'

function Fail($msg) {
    Write-Host $msg -ForegroundColor Yellow
    try {
        $ws = New-Object -ComObject WScript.Shell
        [void]$ws.Popup($msg, 0, 'YT Discord voice tunnel', 48)
    } catch {}
    exit 1
}

if (-not (Test-Path $usqueExe)) {
    Write-Host 'Downloading usque...'
    $tmpZip = Join-Path $env:TEMP 'usque_win64.zip'
    $url = 'https://github.com/Diniboy1123/usque/releases/download/v5.0.0/usque_5.0.0_windows_amd64.zip'
    try {
        Invoke-WebRequest -Uri $url -OutFile $tmpZip -UseBasicParsing -TimeoutSec 180
    } catch {
        Fail ('Could not download usque: ' + $_.Exception.Message)
    }
    $tmpEx = Join-Path $env:TEMP 'usque_win64_extract'
    Remove-Item $tmpEx -Recurse -Force -ErrorAction SilentlyContinue
    Expand-Archive -LiteralPath $tmpZip -DestinationPath $tmpEx -Force
    $found = Get-ChildItem $tmpEx -Recurse -Filter 'usque.exe' | Select-Object -First 1
    if (-not $found) { Fail 'usque.exe not found inside downloaded archive' }
    Copy-Item $found.FullName $usqueExe -Force
}

if (-not (Test-Path $wintunDll)) {
    Write-Host 'Downloading wintun...'
    $tmpZip = Join-Path $env:TEMP 'wintun.zip'
    try {
        Invoke-WebRequest -Uri 'https://www.wintun.net/builds/wintun-0.14.1.zip' -OutFile $tmpZip -UseBasicParsing -TimeoutSec 180
    } catch {
        Fail ('Could not download wintun: ' + $_.Exception.Message)
    }
    $tmpEx = Join-Path $env:TEMP 'wintun_extract'
    Remove-Item $tmpEx -Recurse -Force -ErrorAction SilentlyContinue
    Expand-Archive -LiteralPath $tmpZip -DestinationPath $tmpEx -Force
    $found = Get-ChildItem $tmpEx -Recurse -Filter 'wintun.dll' | Where-Object { $_.FullName -match 'amd64' } | Select-Object -First 1
    if (-not $found) { Fail 'wintun.dll (amd64) not found inside downloaded archive' }
    Copy-Item $found.FullName $wintunDll -Force
}

$importConfig = Join-Path $scriptDir 'usque-config.json'
if (-not (Test-Path $configJson) -and (Test-Path $importConfig)) {
    Copy-Item $importConfig $configJson -Force
    Write-Host 'Using the WARP profile from usque-config.json.'
}

if (-not (Test-Path $configJson)) {
    Write-Host 'Registering a free Cloudflare WARP profile (usque register)...'
    Write-Host 'Note: api.cloudflareclient.com must be reachable right now. If it is blocked, turn off the bypass and turn on a system-wide VPN first.'
    $regOut = ''
    Push-Location $usqueDir
    try {
        $regOut = (& $usqueExe register --accept-tos 2>&1 | Out-String).Trim()
    } catch {
        $regOut = $_.Exception.Message
    }
    Pop-Location
    if ($regOut) { Write-Host $regOut }
    if (-not (Test-Path $configJson)) {
        $lastLine = ($regOut -split "`r?`n" | Where-Object { $_.Trim() -ne '' } | Select-Object -Last 1)
        if (-not $lastLine) { $lastLine = 'no output' }
        if ($lastLine.Length -gt 240) { $lastLine = $lastLine.Substring(0, 240) + '...' }
        $msg = "Could not register a WARP profile: api.cloudflareclient.com is not reachable.`n`nusque said: $lastLine`n`n1. Tray -> Disable bypass for a minute.`n2. Turn on a system-wide VPN (not a browser extension) and check in PowerShell:`n   curl.exe -sS -m 15 -o NUL -w `"%{http_code}`" https://api.cloudflareclient.com/`n3. Run setup-voice.bat again, then turn the VPN off and enable bypass.`n`nIf it still fails: register on another PC/network, copy its usque\config.json next to setup-voice.bat as usque-config.json and run setup-voice.bat again."
        Fail $msg
    }
}

$voiceScript = Join-Path $scriptDir 'voice-tunnel.ps1'
$user = "$env:USERDOMAIN\$env:USERNAME"
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument ('-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $voiceScript + '"')
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'YTDiscordVoiceTunnel' -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force | Out-Null
Start-ScheduledTask -TaskName 'YTDiscordVoiceTunnel'
Write-Output 'Voice tunnel task installed and started.'

# Video and avatars go through a local WARP SOCKS5 proxy (usque socks, warp-socks.ps1).
$warpScript = Join-Path $scriptDir 'warp-socks.ps1'
if (Test-Path $warpScript) {
    $runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    Set-ItemProperty -Path $runKey -Name 'YTWarpSocks' -Value ('powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $warpScript + '"')
    $socksUp = Get-NetTCPConnection -LocalPort 1081 -State Listen -ErrorAction SilentlyContinue
    if (-not $socksUp) {
        Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile', '-WindowStyle', 'Hidden', '-ExecutionPolicy', 'Bypass', '-File', $warpScript) -WindowStyle Hidden
    }
    Write-Output 'WARP video tunnel (warp-socks.ps1) installed and started.'
}
