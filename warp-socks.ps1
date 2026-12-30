$ErrorActionPreference = 'SilentlyContinue'
$base = Split-Path -Parent $MyInvocation.MyCommand.Path
$usqueDir = Join-Path $base 'usque'
$usqueExe = Join-Path $usqueDir 'usque.exe'
$logFile = Join-Path $base 'warp-socks.log'
$port = 1081

function Log($m) { try { Add-Content -LiteralPath $logFile -Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss ') + $m) -Encoding UTF8 } catch {} }
function Test-SocksPort {
    try {
        $c = New-Object Net.Sockets.TcpClient
        $iar = $c.BeginConnect('127.0.0.1', $port, $null, $null)
        $ok = $iar.AsyncWaitHandle.WaitOne(500)
        if ($ok -and $c.Connected) { $c.Close(); return $true }
        $c.Close()
    } catch {}
    return $false
}

Log 'warp socks watcher started'
while ($true) {
    try {
        if (Test-SocksPort) { Start-Sleep -Seconds 5; continue }
        $p = Start-Process -FilePath $usqueExe -ArgumentList 'socks','--http2','--always-reconnect','-b','127.0.0.1','-p',"$port",'-s','www.cloudflare.com' -WorkingDirectory $usqueDir -WindowStyle Hidden -PassThru -RedirectStandardError (Join-Path $usqueDir 'usque_socks_err.log') -RedirectStandardOutput (Join-Path $usqueDir 'usque_socks_out.log')
        Log ("usque socks started pid=" + $p.Id)
        $fails = 0
        while (-not $p.HasExited) {
            Start-Sleep -Seconds 5
            if (Test-SocksPort) { $fails = 0 }
            else {
                $fails++
                if ($fails -ge 4) {
                    Log 'socks port not answering, restarting usque socks'
                    try { $p.Kill() } catch {}
                    break
                }
            }
        }
        Log ("usque socks exited code=" + $p.ExitCode)
    } catch {
        Log ("watcher error: " + $_.Exception.Message)
    }
    Start-Sleep -Seconds 3
}
