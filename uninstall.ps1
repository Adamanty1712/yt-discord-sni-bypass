$ErrorActionPreference = 'SilentlyContinue'
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $dir 'disable-proxy.ps1')
Remove-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name 'YTDiscordBypass'
$thumbPath = Join-Path $dir 'ca.thumbprint'
if (Test-Path $thumbPath) {
    $thumb = (Get-Content $thumbPath -Raw).Trim()
    if ($thumb) { certutil -user -delstore Root $thumb | Out-Null }
}
Get-CimInstance Win32_Process -Filter "Name='ytproxy.exe'" | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Unregister-ScheduledTask -TaskName 'YTDiscordVoiceTunnel' -Confirm:$false -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'voice-tunnel\.ps1|usque\.exe' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Write-Output 'Uninstalled: proxy disabled, autostart removed, certificate removed, voice tunnel task removed.'
