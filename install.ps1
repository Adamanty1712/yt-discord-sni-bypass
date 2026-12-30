$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$proxyExe = Join-Path $dir 'ytproxy.exe'
$trayExe = Join-Path $dir 'yttray.exe'
if (-not (Test-Path $proxyExe)) { throw 'ytproxy.exe not found next to install.ps1' }

Write-Host '1/4 Creating local certificate...'
$ca = Join-Path $dir 'ca.crt'
$thumbPath = Join-Path $dir 'ca.thumbprint'
if (-not (Test-Path $ca) -or -not (Test-Path $thumbPath)) {
    Start-Process -FilePath $proxyExe -ArgumentList '--init' -WorkingDirectory $dir -WindowStyle Hidden -Wait
    Start-Sleep -Milliseconds 500
}
if (-not (Test-Path $ca) -or -not (Test-Path $thumbPath)) { throw 'Failed to create local CA (ca.crt). Check antivirus or folder permissions.' }
$thumb = (Get-Content $thumbPath -Raw).Trim().ToUpper()
$found = Get-ChildItem Cert:\CurrentUser\Root | Where-Object { $_.Thumbprint -eq $thumb }
if (-not $found) {
    certutil -user -addstore -f Root $ca | Out-Null
    Write-Host '   Certificate added to CurrentUser Root store.'
} else {
    Write-Host '   Certificate is already trusted.'
}

Write-Host '2/4 Setting autostart...'
$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$hasTray = Test-Path $trayExe
if ($hasTray) {
    Set-ItemProperty -Path $runKey -Name 'YTDiscordBypass' -Value ('"' + $trayExe + '" --autostart')
    if (-not (Get-Process yttray -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath $trayExe -ArgumentList '--autostart' -WorkingDirectory $dir
    }
} else {
    Set-ItemProperty -Path $runKey -Name 'YTDiscordBypass' -Value ('"' + $proxyExe + '"')
}

$warpScript = Join-Path $dir 'warp-socks.ps1'
if ((Test-Path $warpScript) -and (Test-Path (Join-Path $dir 'usque\config.json'))) {
    Set-ItemProperty -Path $runKey -Name 'YTWarpSocks' -Value ('powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $warpScript + '"')
    if (-not (Get-NetTCPConnection -LocalPort 1081 -State Listen -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoProfile', '-WindowStyle', 'Hidden', '-ExecutionPolicy', 'Bypass', '-File', $warpScript) -WindowStyle Hidden
    }
}

Write-Host '3/4 Starting proxy...'
$listening = $false
for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Milliseconds 500
    if (Get-NetTCPConnection -LocalPort 8899 -State Listen -ErrorAction SilentlyContinue) { $listening = $true; break }
}
if (-not $listening) {
    Start-Process -FilePath $proxyExe -WorkingDirectory $dir
    for ($i = 0; $i -lt 20; $i++) {
        Start-Sleep -Milliseconds 500
        if (Get-NetTCPConnection -LocalPort 8899 -State Listen -ErrorAction SilentlyContinue) { $listening = $true; break }
    }
}
if (-not $listening) { throw 'Proxy did not start on port 8899. Check proxy.log and antivirus.' }
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $dir 'enable-proxy.ps1') | Out-Null
Write-Host '   Proxy is listening on 127.0.0.1:8899, system proxy enabled.'

Write-Host '4/4 Running self-test...'
$reportFile = Join-Path $dir 'report.txt'
try { Remove-Item $reportFile -Force -ErrorAction SilentlyContinue } catch {}
$p = Start-Process -FilePath $proxyExe -ArgumentList '--selftest' -WorkingDirectory $dir -WindowStyle Hidden -PassThru -Wait
$report = ''
if (Test-Path $reportFile) { $report = Get-Content $reportFile -Raw -Encoding UTF8 }
if ($report) { Write-Host ''; Write-Host $report.Trim(); Write-Host '' }
if ($p.ExitCode -eq 0) {
    Write-Host 'Installed: YouTube and Discord bypass is ready. Restart your browser and Discord.' -ForegroundColor Green
} else {
    Write-Host 'Installed, but self-test found problems (see [FAIL] lines above and report.txt).' -ForegroundColor Yellow
    Write-Host 'If Discord voice fails, run setup-voice.bat. If sites do not open, check proxy.log.' -ForegroundColor Yellow
}
if ($hasTray) { Write-Host 'Look for the tray icon near the clock: there you can turn the bypass on or off and run the check again.' }
