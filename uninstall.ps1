$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$dir = Split-Path -Parent $MyInvocation.MyCommand.Path

Get-Process yttray -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.Id -Force }
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $dir 'disable-proxy.ps1') | Out-Null
Remove-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name 'YTDiscordBypass'
Get-CimInstance Win32_Process -Filter "Name='ytproxy.exe'" | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }

$thumbPath = Join-Path $dir 'ca.thumbprint'
if (Test-Path $thumbPath) {
    $thumb = (Get-Content $thumbPath -Raw).Trim()
    if ($thumb) { certutil -user -delstore Root $thumb | Out-Null }
}

Unregister-ScheduledTask -TaskName 'YTDiscordVoiceTunnel' -Confirm:$false -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'voice-tunnel\.ps1|usque\.exe' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

$tgwsPrefix = (Join-Path $dir 'tgws') + '\'
Get-CimInstance Win32_Process -Filter "Name='TgWsProxy_windows.exe'" | Where-Object { $_.ExecutablePath -and $_.ExecutablePath.StartsWith($tgwsPrefix, [System.StringComparison]::OrdinalIgnoreCase) } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
$runKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$tgRun = (Get-ItemProperty -Path $runKey -Name 'TgWsProxy' -ErrorAction SilentlyContinue).TgWsProxy
if ($tgRun -and $tgRun -like "*$tgwsPrefix*") { Remove-ItemProperty -Path $runKey -Name 'TgWsProxy' -ErrorAction SilentlyContinue }

Write-Output 'Uninstalled: tray and proxy stopped, system proxy disabled, autostart removed, certificate removed, voice tunnel task removed.'
