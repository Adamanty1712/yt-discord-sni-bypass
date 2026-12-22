$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$tgDir = Join-Path $dir 'tgws'
$exe = Join-Path $tgDir 'TgWsProxy_windows.exe'
if (Get-NetTCPConnection -LocalPort 1443 -State Listen -ErrorAction SilentlyContinue) {
    Write-Host 'A local MTProto proxy is already listening on 127.0.0.1:1443 (probably TgWsProxy is already installed and running).'
    Write-Host 'Use its tray icon: right-click -> "Open in Telegram". If Telegram is not connected, use "Copy Link" and send it to Saved Messages, or add the MTProto proxy manually: 127.0.0.1, port 1443.'
    exit 0
}
New-Item -ItemType Directory -Force -Path $tgDir | Out-Null
if (-not (Test-Path $exe)) {
    Write-Host 'Downloading TgWsProxy (Flowseal/tg-ws-proxy) from GitHub...'
    $urls = @(
        'https://github.com/Flowseal/tg-ws-proxy/releases/latest/download/TgWsProxy_windows.exe',
        'https://github.com/Flowseal/tg-ws-proxy/releases/download/v1.12.0/TgWsProxy_windows.exe'
    )
    $ok = $false
    foreach ($u in $urls) {
        try {
            Invoke-WebRequest -Uri $u -OutFile $exe -UseBasicParsing -TimeoutSec 300
            if ((Test-Path $exe) -and ((Get-Item $exe).Length -gt 1000000)) { $ok = $true; break }
        } catch {
            Write-Host ('  Download failed: ' + $_.Exception.Message)
        }
    }
    if (-not $ok) { Remove-Item $exe -Force -ErrorAction SilentlyContinue; throw 'Could not download TgWsProxy_windows.exe. Check the internet connection or download it manually from https://github.com/Flowseal/tg-ws-proxy/releases' }
}
Write-Host 'Starting TgWsProxy...'
Start-Process -FilePath $exe -WorkingDirectory $tgDir
Write-Host ''
Write-Host 'Telegram component is installed. TgWsProxy sits in the tray near the clock.'
Write-Host '1. Right-click the TgWsProxy tray icon -> "Open in Telegram" (it opens Telegram with the proxy already set).'
Write-Host '2. If Telegram did not connect: right-click the tray icon -> "Copy Link", send it to Saved Messages in Telegram and click it.'
Write-Host '3. Or set it by hand: Telegram -> Settings -> Advanced -> Connection type -> Proxy -> MTProto, server 127.0.0.1, port 1443, secret from TgWsProxy settings.'
Write-Host ''
Write-Host 'Telegram is an optional separate component: the main bypass proxy does not handle Telegram.'
