# -*- coding: utf-8 -*-
"""System tray control panel for yt-discord-sni-bypass."""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import webbrowser

import pystray
from PIL import Image, ImageDraw

REPO_URL = "https://github.com/Adamanty1712/yt-discord-sni-bypass"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

if getattr(sys, "frozen", False):
    BASE = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE = os.path.dirname(os.path.abspath(__file__))

PROXY_EXE = os.path.join(BASE, "ytproxy.exe")
PROXY_LOG = os.path.join(BASE, "proxy.log")
CONFIG_PATH = os.path.join(BASE, "config.json")
REPORT_PATH = os.path.join(BASE, "report.txt")
UPDATE_STATE_PATH = os.path.join(BASE, "update_state.json")
TRAY_LOG = os.path.join(BASE, "tray.log")

GREEN = (74, 201, 112, 255)
YELLOW = (255, 209, 102, 255)
RED = (255, 104, 108, 255)
BLUE = (47, 129, 247, 255)
DARK = (15, 23, 40, 255)
WHITE = (244, 247, 251, 255)


def _port():
    port = 8899
    try:
        with open(os.path.join(BASE, "config.json"), "r", encoding="utf-8-sig") as f:
            port = int(json.load(f).get("port", 8899))
    except Exception:
        pass
    try:
        port = int(os.environ.get("YT_PROXY_PORT") or port)
    except Exception:
        pass
    return port


def tlog(msg):
    try:
        with open(TRAY_LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def port_open(timeout=0.6):
    try:
        import socket
        s = socket.create_connection(("127.0.0.1", _port()), timeout=timeout)
        s.close()
        return True
    except Exception:
        return False


def _internet_settings_key(write=False):
    import winreg
    return winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        0, winreg.KEY_SET_VALUE if write else winreg.KEY_READ,
    )


def sys_proxy_active():
    try:
        import winreg
        k = _internet_settings_key()
        try:
            val, _ = winreg.QueryValueEx(k, "ProxyEnable")
        finally:
            winreg.CloseKey(k)
        return int(val) == 1
    except Exception:
        return False


def _refresh_inet():
    try:
        wininet = ctypes.windll.wininet
        wininet.InternetSetOptionW(0, 39, 0, 0)
        wininet.InternetSetOptionW(0, 37, 0, 0)
    except Exception:
        pass


def set_system_proxy(enabled):
    try:
        import winreg
        k = _internet_settings_key(write=True)
        try:
            winreg.SetValueEx(k, "ProxyServer", 0, winreg.REG_SZ, "127.0.0.1:%d" % _port())
            winreg.SetValueEx(k, "ProxyOverride", 0, winreg.REG_SZ, "localhost;127.0.0.1;<local>")
            winreg.SetValueEx(k, "ProxyEnable", 0, winreg.REG_DWORD, 1 if enabled else 0)
        finally:
            winreg.CloseKey(k)
        _refresh_inet()
        return True
    except Exception as e:
        tlog("set_system_proxy err %r" % (e,))
        return False


def start_proxy():
    if port_open(0.5):
        return True
    if not os.path.exists(PROXY_EXE):
        tlog("proxy exe not found: " + PROXY_EXE)
        return False
    try:
        subprocess.Popen([PROXY_EXE], cwd=BASE, creationflags=CREATE_NO_WINDOW, close_fds=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as e:
        tlog("start_proxy err %r" % (e,))
        return False
    for _ in range(30):
        time.sleep(0.3)
        if port_open(0.4):
            return True
    return False


def stop_proxy():
    set_system_proxy(False)
    try:
        subprocess.run(["taskkill", "/F", "/IM", "ytproxy.exe"], creationflags=CREATE_NO_WINDOW,
                       capture_output=True, timeout=15)
    except Exception as e:
        tlog("stop_proxy err %r" % (e,))


def enable_bypass(icon=None, item=None):
    ok = start_proxy()
    if not ok:
        notify("Не удалось запустить прокси. Проверь, что ytproxy.exe лежит рядом с yttray.exe.", error=True)
        return
    set_system_proxy(True)
    notify("Обход включён. Перезапусти браузер, если он был открыт.")


def disable_bypass(icon=None, item=None):
    stop_proxy()
    notify("Обход выключен, интернет работает напрямую.")


def restart_proxy(icon=None, item=None):
    was_on = sys_proxy_active() or port_open(0.5)
    stop_proxy()
    time.sleep(1.0)
    if was_on:
        if start_proxy():
            set_system_proxy(True)
            notify("Прокси перезапущен.")
        else:
            notify("Не удалось перезапустить прокси.", error=True)


_voice_cache = {"ts": 0.0, "ok": False}


def voice_active():
    now = time.time()
    if now - _voice_cache["ts"] < 15:
        return _voice_cache["ok"]
    ps = ("$t = Get-ScheduledTask -TaskName 'YTDiscordVoiceTunnel' -ErrorAction SilentlyContinue; "
          "$r = Get-NetRoute -DestinationPrefix '104.29.128.0/18' -ErrorAction SilentlyContinue; "
          "if ($t -and $r) { 'VOICE_OK' } else { 'VOICE_MISSING' }")
    ok = False
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps], capture_output=True,
                           timeout=20, creationflags=CREATE_NO_WINDOW)
        ok = b"VOICE_OK" in r.stdout
    except Exception:
        ok = False
    _voice_cache["ts"] = now
    _voice_cache["ok"] = ok
    return ok


def update_info():
    try:
        with open(UPDATE_STATE_PATH, "r", encoding="utf-8") as f:
            st = json.load(f)
        if st.get("newer"):
            return st
    except Exception:
        pass
    return None


def check_updates_worker(icon=None):
    threading.Thread(target=_check_updates_run, args=(icon,), daemon=True).start()


def _check_updates_run(icon=None):
    if os.path.exists(PROXY_EXE):
        try:
            subprocess.run([PROXY_EXE, "--check-update"], cwd=BASE, creationflags=CREATE_NO_WINDOW,
                           capture_output=True, timeout=25)
        except Exception as e:
            tlog("update check err %r" % (e,))
    st = update_info()
    if st:
        notify("Доступно обновление %s. Открой меню и нажми «Скачать обновление»." % st.get("latest"))
    elif icon is not None:
        notify("Обновлений нет, у тебя последняя версия.")


def show_selftest(icon=None, item=None):
    if not port_open(0.5):
        msgbox("Прокси не запущен. Сначала нажми «Включить обход».", error=True)
        return
    threading.Thread(target=_selftest_run, daemon=True).start()


def _selftest_run():
    if not os.path.exists(PROXY_EXE):
        msgbox("ytproxy.exe не найден рядом с yttray.exe.", error=True)
        return
    try:
        subprocess.run([PROXY_EXE, "--selftest"], cwd=BASE, creationflags=CREATE_NO_WINDOW,
                       capture_output=True, timeout=120)
    except Exception as e:
        tlog("selftest err %r" % (e,))
    try:
        with open(REPORT_PATH, "r", encoding="utf-8-sig") as f:
            text = f.read()
    except Exception:
        text = "Отчёт не найден: " + REPORT_PATH
    msgbox(text)


def open_logs(icon=None, item=None):
    try:
        os.startfile(BASE)
    except Exception:
        pass
    if os.path.exists(REPORT_PATH):
        try:
            os.startfile(REPORT_PATH)
        except Exception:
            pass


def open_config(icon=None, item=None):
    if not os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "w", encoding="utf-8") as f:
                json.dump({
                    "port": _port(),
                    "custom_domains": [],
                    "discord_mode": "auto",
                    "youtube_mode": "auto",
                }, f, ensure_ascii=False, indent=2)
        except Exception as e:
            msgbox("Не удалось создать config.json: %r" % (e,), error=True)
            return
    try:
        os.startfile(CONFIG_PATH)
    except Exception:
        try:
            subprocess.Popen(["notepad.exe", CONFIG_PATH])
        except Exception as e:
            msgbox("Не удалось открыть config.json: %r" % (e,), error=True)
            return
    notify("После правки config.json нажми «Перезапустить прокси» в меню трея.")


def open_update(icon=None, item=None):
    st = update_info()
    if st and st.get("url"):
        webbrowser.open(st["url"])
    else:
        webbrowser.open(REPO_URL + "/releases/latest")


def run_setup_voice(icon=None, item=None):
    bat = os.path.join(BASE, "setup-voice.bat")
    if os.path.exists(bat):
        try:
            os.startfile(bat)
        except Exception as e:
            msgbox("Не удалось запустить setup-voice.bat: %r" % (e,), error=True)
    else:
        msgbox("setup-voice.bat не найден в папке программы.", error=True)


def run_setup_telegram(icon=None, item=None):
    bat = os.path.join(BASE, "setup-telegram.bat")
    if os.path.exists(bat):
        try:
            os.startfile(bat)
        except Exception as e:
            msgbox("Не удалось запустить setup-telegram.bat: %r" % (e,), error=True)
    else:
        msgbox("setup-telegram.bat не найден в папке программы.", error=True)


def msgbox(text, error=False):
    try:
        ctypes.windll.user32.MessageBoxW(0, str(text), "yt-discord-sni-bypass", 0x10 if error else 0x40)
    except Exception:
        pass


def notify(msg, error=False):
    try:
        if _ICON is not None:
            _ICON.notify(msg, "yt-discord-sni-bypass")
            return
    except Exception:
        pass
    tlog(("ERROR " if error else "") + msg)


def _status_line(item=None):
    if port_open(0.5) and sys_proxy_active():
        return "Статус: обход включён"
    if port_open(0.5):
        return "Статус: прокси работает, системный прокси выключен"
    return "Статус: обход выключен"


def _toggle_text(item=None):
    if port_open(0.5) or sys_proxy_active():
        return "Выключить обход"
    return "Включить обход"


def _toggle_action(icon, item):
    if port_open(0.5) or sys_proxy_active():
        disable_bypass(icon, item)
    else:
        enable_bypass(icon, item)


def _voice_text(item=None):
    return "Голос Discord: туннель работает" if voice_active() else "Голос Discord: не настроен"


def _update_text(item=None):
    st = update_info()
    return ("Скачать обновление " + str(st.get("latest"))) if st else "Проверить обновления"


def _update_action(icon, item):
    if update_info():
        open_update(icon, item)
    else:
        check_updates_worker(icon)


def _update_visible(item=None):
    return True


def _make_icon(color):
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse([2, 2, 62, 62], fill=DARK, outline=BLUE, width=4)
    d.polygon([(25, 20), (25, 44), (46, 32)], fill=WHITE)
    d.ellipse([43, 43, 61, 61], fill=color, outline=DARK, width=2)
    return img


_ICON = None
_running = True


def _build_menu():
    has_voice = os.path.exists(os.path.join(BASE, "setup-voice.bat"))
    has_tg = os.path.exists(os.path.join(BASE, "setup-telegram.bat"))
    items = [
        pystray.MenuItem(_status_line, None, enabled=False),
        pystray.MenuItem(_voice_text, None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem(_toggle_text, _toggle_action, default=True),
        pystray.MenuItem("Проверить сейчас", show_selftest),
        pystray.MenuItem("Перезапустить прокси", restart_proxy),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Настроить голос Discord", run_setup_voice, visible=lambda item: has_voice),
        pystray.MenuItem("Подключить Telegram", run_setup_telegram, visible=lambda item: has_tg),
        pystray.MenuItem(_update_text, _update_action),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Открыть папку и журнал", open_logs),
        pystray.MenuItem("Открыть config.json", open_config),
        pystray.MenuItem("Сайт проекта на GitHub", lambda icon, item: webbrowser.open(REPO_URL)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Выход", lambda icon, item: icon.stop()),
    ]
    return pystray.Menu(*items)


def _state_icon():
    if port_open(0.5):
        return GREEN if sys_proxy_active() else YELLOW
    return RED


def _refresh_loop(icon):
    last_color = None
    tick = 0
    while _running:
        try:
            color = _state_icon()
            if color != last_color:
                last_color = color
                icon.icon = _make_icon(color)
            icon.title = "yt-discord-sni-bypass — " + _status_line()
            if tick % 10 == 0:
                icon.update_menu()
            tick += 1
        except Exception as e:
            tlog("refresh err %r" % (e,))
        time.sleep(3)


def _startup_enable(icon=None):
    time.sleep(1.5)
    try:
        if not port_open(0.5):
            if start_proxy():
                set_system_proxy(True)
                tlog("autostart: bypass enabled")
            else:
                notify("Прокси не запустился при входе в Windows. Открой меню и нажми «Включить обход».", error=True)
        elif not sys_proxy_active():
            set_system_proxy(True)
            tlog("autostart: system proxy re-enabled")
    except Exception as e:
        tlog("autostart err %r" % (e,))


def main():
    global _ICON, _running
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW(None, False, "Local\\yt-discord-sni-bypass-tray")
        if kernel32.GetLastError() == 183:
            return
    except Exception:
        pass
    _ICON = pystray.Icon("yt-discord-sni-bypass", _make_icon(_state_icon()), "yt-discord-sni-bypass", _build_menu())
    threading.Thread(target=_refresh_loop, args=(_ICON,), daemon=True).start()
    if "--autostart" in sys.argv[1:]:
        threading.Thread(target=_startup_enable, args=(_ICON,), daemon=True).start()
    threading.Thread(target=_startup_update_check, daemon=True).start()
    _ICON.run()
    _running = False


def _startup_update_check():
    time.sleep(4)
    try:
        if os.path.exists(PROXY_EXE) and not update_info():
            subprocess.run([PROXY_EXE, "--check-update"], cwd=BASE, creationflags=CREATE_NO_WINDOW,
                           capture_output=True, timeout=25)
        st = update_info()
        if st:
            notify("Доступно обновление %s." % st.get("latest"))
    except Exception:
        pass


if __name__ == "__main__":
    main()
