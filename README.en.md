# yt-discord-sni-bypass

[![Release](https://img.shields.io/github/v/release/Adamanty1712/yt-discord-sni-bypass?color=blue)](https://github.com/Adamanty1712/yt-discord-sni-bypass/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-lightgrey)

[Русская версия](README.md)

A local proxy for Windows 10/11 x64 that bypasses SNI-based DPI blocking of YouTube and Discord without a VPN. Tested on Beeline 5G (Russia): YouTube plays video, Discord works including voice channels.

## What it does

- **YouTube**: website, thumbnails and video playback, including `googlevideo.com`.
- **Discord**: website, desktop app, text, attachments and voice (voice goes through a Cloudflare WARP tunnel via usque).
- **Everything else** passes through as an opaque CONNECT tunnel; it is not intercepted or decrypted.
- **Tray icon** (`yttray.exe`): status, Enable / Disable, Check now, Restart proxy, Open logs, update check.
- **Watchdog**: restarts the proxy if it crashes; if it crashes 4 times within 2 minutes, the watchdog disables the Windows system proxy so the browser does not lose the whole internet.
- **Installer self-test**: `install.bat` checks YouTube, Discord, certificate and proxy settings and writes `report.txt`.
- **Update check**: once a day the tool asks GitHub for the latest release and shows a tray notice when a newer version exists.
- **Auto mode selection**: for YouTube and Discord the proxy checks once whether a plain connection works; if not, it tries uppercase SNI or no-SNI and remembers the working method for 6 hours. This adapts to different ISPs and leaves traffic untouched where nothing is blocked.
- **Custom domains**: add more domains to `config.json`; the proxy probes plain, uppercase-SNI and no-SNI + Host for each of them and remembers the working method.
- **One-file installer**: `YTDiscordBypass-Setup.exe` bundles the binaries, scripts, `usque.exe` and `wintun.dll`.

## How it works

The DPI filter reads the SNI hostname in the TLS handshake and drops connections to blocked names. The local proxy (`127.0.0.1:8899`) intercepts only the listed domains with a locally trusted CA and re-encrypts upstream as follows:

1. YouTube and Google pages: the upstream SNI is UPPERCASE (`WWW.YOUTUBE.COM`). The DPI match is case-sensitive; Google servers do not care.
2. Video (`*.googlevideo.com`) and channel avatars (`yt3.ggpht.com`): relayed end-to-end through a local Cloudflare WARP SOCKS5 proxy (`usque socks` on `127.0.0.1:1081`, kept alive by `warp-socks.ps1`). Beeline blocks Google video cache IPs at the network level, which the SNI trick cannot bypass. If WARP is not running, the proxy falls back to the old route: Google cache IP from DNS, SNI `www.google.com`, real video host in the HTTP `Host` header.
3. Discord: connects to Discord servers with no SNI at all; Cloudflare routes by the `Host` header.
4. Discord voice: UDP ports 19294–19344 and 50000–50100 are blocked on Beeline, so voice address ranges `104.29.128.0/18` and `35.217.0.0/16` are routed through a usque (Cloudflare WARP MASQUE over HTTP/2) tunnel. The same `usque` in SOCKS mode serves video and avatars.

Telegram is **not** handled by the proxy: its servers are blocked by IP ranges on Beeline, and routing it through WARP from Russia was tested and is too unreliable. An optional separate component (`setup-telegram.bat`) downloads [Flowseal tg-ws-proxy](https://github.com/Flowseal/tg-ws-proxy) for Telegram Desktop.

## Install

1. Download one file — `YTDiscordBypass-Setup.exe` — from the [latest release](https://github.com/Adamanty1712/yt-discord-sni-bypass/releases/latest) (`releases/latest/download/YTDiscordBypass-Setup.exe`). It already contains `ytproxy.exe`, `yttray.exe`, all scripts, `usque.exe` and `wintun.dll`; Python is not needed.
2. Run `YTDiscordBypass-Setup.exe`. It extracts files to `%LOCALAPPDATA%\Programs\yt-discord-sni-bypass` (or updates an existing `C:\Tools\yt-discord-sni-bypass`), creates a per-machine local CA, trusts it for the current user, enables the system proxy `127.0.0.1:8899`, sets up tray autostart and runs a self-test. Existing `config.json`, CA and WARP profile are kept on upgrade.
3. Optional, for Discord voice: run `setup-voice.bat` from the install folder as administrator. `usque` and `wintun.dll` are already bundled; it registers a free Cloudflare WARP profile and creates the `YTDiscordVoiceTunnel` scheduled task. If registration fails because `api.cloudflareclient.com` is blocked, disable the bypass in the tray, turn on a system-wide VPN for a minute, run `setup-voice.bat` again, then turn the VPN off.
4. Restart your browser and Discord.

Manual install without the installer: unpack `yt-discord-sni-bypass-portable.zip` from the release and run `install.bat`. `uninstall.bat` removes the system proxy, autostart, trusted certificate, processes and the voice task.

## Settings

`config.json` (created on first run, see `config.example.json`; the tray menu has "Открыть config.json"):

```json
{
  "port": 8899,
  "custom_domains": ["example.com"],
  "discord_mode": "auto",
  "youtube_mode": "auto"
}
```

`discord_mode`:

- `auto` (default): probes plain, uppercase SNI and no-SNI once; if plain works, Discord is left un-intercepted; otherwise the working upstream method is used. Cached for 6 hours.
- `nosni`: always intercept Discord and connect upstream without SNI; Cloudflare routes by `Host` (works on Beeline).
- `upper`: intercept and connect upstream with uppercase SNI.
- `plain`: do not intercept Discord; pass it through the ordinary opaque tunnel.

`youtube_mode`: `auto` (default; plain if it works, otherwise uppercase SNI + Google cache routing), `upper` (always bypass), `plain` (do not intercept). Restart the proxy from the tray after editing.

These modes cover SNI-based filtering. IP-level blocking of Google video caches (`googlevideo.com`) is bypassed by routing video through the WARP SOCKS proxy; if it is off, video will not play. Bandwidth throttling (e.g. `googlevideo` on Rostelecom) is not fixed by WARP either.

For each custom domain the proxy probes three methods once (plain, uppercase SNI, no SNI + Host), picks a working one and caches it in `autoprobe.json` for 6 hours. Subdomains are covered automatically. Manual probe: `ytproxy.exe --probe example.com`.

## Troubleshooting voice setup

If `setup-voice.bat` says `Could not register a WARP profile`, `api.cloudflareclient.com` is unreachable from your network and `usque` cannot register. Steps:

1. Disable the bypass in the tray for a minute.
2. Turn on a system-wide VPN (TUN client, not a browser extension) and check in PowerShell: `curl.exe -sS -m 15 -o NUL -w "%{http_code}" https://api.cloudflareclient.com/` (any HTTP code means it is reachable).
3. Run `setup-voice.bat` again, then turn the VPN off and enable the bypass.

Alternatively register the profile on another PC/network, copy its `usque\config.json` next to `setup-voice.bat` as `usque-config.json`, and run `setup-voice.bat` again. Keep that file private: it contains your WARP profile.

## Build from source

Requires Python 3.12+ (tested on 3.14) on Windows x64.

```bat
pip install -r src\requirements.txt
build.bat
```

This builds `dist\ytproxy.exe` and `dist\yttray.exe` and copies them to the repository root. The GitHub Actions workflow (`.github/workflows/build.yml`) builds both binaries and `SHA256SUMS.txt` on every release tag.

## Limitations

- Windows 10/11 x64 only.
- Tuned for Beeline DPI behaviour; other ISPs may filter differently.
- Channel avatars (`yt3.ggpht.com`) go through the same WARP SOCKS proxy as video; if WARP is not running they do not load (see `warp-socks.log`).
- Default port is 8899. If it is busy, the proxy will not start.
- Voice needs its own WARP registration made by `setup-voice.bat`.
- Python proxy is fine for 1080p; 4K on very fast connections may be limited by Python throughput.

## Security

- The root CA (`ca.crt`, `ca.key`) is generated locally on each machine during install. Never share `ca.key`.
- Only YouTube, Google Video, Discord and user-added `custom_domains` are decrypted. Other HTTPS traffic goes through an opaque tunnel.
- `uninstall.bat` removes the certificate from the trust store and disables the system proxy.

## License

MIT. Thanks to [usque](https://github.com/Diniboy1123/usque), [Wintun](https://www.wintun.net/), [pystray](https://github.com/moses-palmer/pystray), [Pillow](https://python-pillow.org/), [cryptography](https://cryptography.io/) and [tg-ws-proxy](https://github.com/Flowseal/tg-ws-proxy).

Use at your own risk and in accordance with the laws of your country.
