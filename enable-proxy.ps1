$ErrorActionPreference = 'Stop'
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Internet Settings'
Set-ItemProperty -Path $key -Name ProxyServer -Value '127.0.0.1:8899'
Set-ItemProperty -Path $key -Name ProxyOverride -Value 'localhost;127.0.0.1;<local>'
Set-ItemProperty -Path $key -Name ProxyEnable -Value 1 -Type DWord
$sig = @'
[DllImport("wininet.dll", SetLastError=true)] public static extern bool InternetSetOption(IntPtr hInternet, int dwOption, IntPtr lpBuffer, int dwBufferLength);
'@
$t = Add-Type -MemberDefinition $sig -Name WinInetNative -Namespace LocalProxy -PassThru
[void]$t::InternetSetOption([IntPtr]::Zero, 39, [IntPtr]::Zero, 0)
[void]$t::InternetSetOption([IntPtr]::Zero, 37, [IntPtr]::Zero, 0)
Write-Output 'system proxy enabled: 127.0.0.1:8899'
