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
- **Custom domains**: add more domains to `config.json`; the proxy probes plain, uppercase-SNI and no-SNI + Host for each of them and remembers the working method.

## How it works

The DPI filter reads the SNI hostname in the TLS handshake and drops connections to blocked names. The local proxy (`127.0.0.1:8899`) intercepts only the listed domains with a locally trusted CA and re-encrypts upstream as follows:

1. YouTube and Google pages: the upstream SNI is UPPERCASE (`WWW.YOUTUBE.COM`). The DPI match is case-sensitive; Google servers do not care.
2. Video (`*.googlevideo.com`): connects to the Google cache IP from DNS using SNI `www.google.com` and the real video host in the HTTP `Host` header.
3. Discord: connects to Discord servers with no SNI at all; Cloudflare routes by the `Host` header.
4. Discord voice: UDP ports 19294–19344 and 50000–50100 are blocked on Beeline, so voice address ranges `104.29.128.0/18` and `35.217.0.0/16` are routed through a usque (Cloudflare WARP MASQUE over HTTP/2) tunnel.

Telegram is **not** handled by the proxy: its servers are blocked by IP ranges on Beeline, and routing it through WARP from Russia was tested and is too unreliable. An optional separate component (`setup-telegram.bat`) downloads [Flowseal tg-ws-proxy](https://github.com/Flowseal/tg-ws-proxy) for Telegram Desktop.

## Install

1. Download the repository (Code → Download ZIP) and extract it to a folder without spaces or non-Latin characters, e.g. `C:\Tools\yt-discord-sni-bypass`. `ytproxy.exe` and `yttray.exe` are already in the root; Python is not needed.
2. Run `install.bat`. It creates a per-machine local CA, trusts it for the current user, enables the system proxy `127.0.0.1:8899`, sets up tray autostart and runs a self-test.
3. Optional, for Discord voice: run `setup-voice.bat` as administrator. It downloads `usque` and `wintun.dll`, registers a free Cloudflare WARP profile and creates the `YTDiscordVoiceTunnel` scheduled task. If registration fails because `api.cloudflareclient.com` is blocked, turn on any VPN for a minute, run `setup-voice.bat` again, then turn the VPN off.
4. Restart your browser and Discord.

`uninstall.bat` removes the system proxy, autostart, trusted certificate, processes and the voice task.

## Settings

`config.json` (created on first run, see `config.example.json`; the tray menu has "Открыть config.json"):

```json
{
  "port": 8899,
  "custom_domains": ["example.com"],
  "discord_mode": "nosni"
}
```

`discord_mode`:

- `nosni` (default): the proxy intercepts Discord domains and connects upstream without SNI; Cloudflare routes by `Host`.
- `plain`: Discord is not intercepted and goes through the ordinary opaque tunnel with normal SNI. Try this if Discord does not start at all with the bypass. Restart the proxy from the tray after editing.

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
- Channel avatars from `yt3.ggpht.com` may not load (does not affect video playback).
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
