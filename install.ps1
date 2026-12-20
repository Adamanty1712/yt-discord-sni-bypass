$ErrorActionPreference = 'Stop'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
$exe = Join-Path $dir 'ytproxy.exe'
if (-not (Test-Path $exe)) { throw 'ytproxy.exe not found next to install.ps1' }
$ca = Join-Path $dir 'ca.crt'
$thumbPath = Join-Path $dir 'ca.thumbprint'
if (-not (Test-Path $ca) -or -not (Test-Path $thumbPath)) {
    Start-Process -FilePath $exe -ArgumentList '--init' -WorkingDirectory $dir -WindowStyle Hidden -Wait
    Start-Sleep -Milliseconds 500
}
if (-not (Test-Path $ca) -or -not (Test-Path $thumbPath)) { throw 'Failed to create local CA (ca.crt). Check antivirus or folder permissions.' }
$thumb = (Get-Content $thumbPath -Raw).Trim()
$found = Get-ChildItem Cert:\CurrentUser\Root | Where-Object { $_.Thumbprint -eq $thumb }
if (-not $found) { certutil -user -addstore -f Root $ca | Out-Null }
$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
Set-ItemProperty -Path $runKey -Name 'YTDiscordBypass' -Value ('"' + $exe + '"')
$listening = Get-NetTCPConnection -LocalPort 8899 -State Listen -ErrorAction SilentlyContinue
if (-not $listening) {
    Start-Process -FilePath $exe -WorkingDirectory $dir
    Start-Sleep -Seconds 3
}
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $dir 'enable-proxy.ps1')
Write-Output 'Installed: proxy started, system proxy enabled. Restart your browser and Discord.'
