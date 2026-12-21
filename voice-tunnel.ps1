$ErrorActionPreference = 'SilentlyContinue'
$base = Split-Path -Parent $MyInvocation.MyCommand.Path
$usqueDir = Join-Path $base 'usque'
$usqueExe = Join-Path $usqueDir 'usque.exe'
$logFile = Join-Path $base 'voice-tunnel.log'
$prefixes = @(
    '104.29.128.0/18', '35.217.0.0/16'
)
Get-Process usque -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep -Milliseconds 800

function Add-VoiceRoutes {
    $ad = Get-NetAdapter | Where-Object { $_.Name -match '^usque' -and $_.Status -eq 'Up' } | Select-Object -First 1
    if (-not $ad) { return }
    foreach ($pfx in $prefixes) {
        $r = Get-NetRoute -DestinationPrefix $pfx -InterfaceIndex $ad.ifIndex -ErrorAction SilentlyContinue
        if (-not $r) {
            New-NetRoute -DestinationPrefix $pfx -InterfaceIndex $ad.ifIndex -NextHop '0.0.0.0' -RouteMetric 1 -PolicyStore ActiveStore -ErrorAction SilentlyContinue | Out-Null
        }
    }
}
function Log($m) { try { Add-Content -LiteralPath $logFile -Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss ') + $m) -Encoding UTF8 } catch {} }

Log 'voice-tunnel watcher started'
while ($true) {
    try {
        $p = Start-Process -FilePath $usqueExe -ArgumentList 'nativetun --http2 --always-reconnect -s www.cloudflare.com' -WorkingDirectory $usqueDir -WindowStyle Hidden -PassThru -RedirectStandardError (Join-Path $usqueDir 'usque_err.log') -RedirectStandardOutput (Join-Path $usqueDir 'usque_out.log')
        Log ("usque started pid=" + $p.Id)
        for ($i = 0; $i -lt 40; $i++) {
            Start-Sleep -Milliseconds 500
            Add-VoiceRoutes
            if ($p.HasExited) { break }
        }
        while (-not $p.HasExited) {
            Start-Sleep -Seconds 5
            Add-VoiceRoutes
        }
        Log ("usque exited code=" + $p.ExitCode)
    } catch {
        Log ("watcher error: " + $_.Exception.Message)
    }
    Start-Sleep -Seconds 3
}
