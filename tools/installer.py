# -*- coding: utf-8 -*-
"""One-file installer for yt-discord-sni-bypass.

Extracts the bundled payload (payload.zip) into the install folder and runs
install.ps1. Existing per-PC files (CA, config.json, WARP profile, logs) are
kept during an upgrade.
"""
import argparse
import os
import shutil
import subprocess
import sys
import time
import zipfile

APP_NAME = "yt-discord-sni-bypass"
PROTECTED_FILES = {
    "ca.crt", "ca.key", "ca.thumbprint",
    "config.json", "autoprobe.json", "update_state.json",
    "report.txt", "proxy.log", "proxy.log.1", "tray.log", "voice-tunnel.log", "warp-socks.log",
    "usque-config.json",
}
PROTECTED_PATHS = {
    "usque/config.json", "usque/usque_err.log", "usque/usque_out.log",
    "usque/usque_socks_err.log", "usque/usque_socks_out.log",
}


def default_target():
    local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    base = os.path.join(local, "Programs", APP_NAME)
    legacy = os.path.join("C:\\Tools", APP_NAME)
    if os.path.exists(os.path.join(base, "ytproxy.exe")):
        return base
    if os.path.exists(os.path.join(legacy, "ytproxy.exe")):
        return legacy
    return base


def payload_path(arg):
    if arg:
        return arg
    bundled = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "payload.zip")
    if os.path.exists(bundled):
        return bundled
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), "payload.zip")
    if os.path.exists(here):
        return here
    raise SystemExit("payload.zip not found")


def is_protected(name):
    norm = name.replace("\\", "/").lstrip("./")
    if norm.startswith("certs/") or "/certs/" in norm:
        return True
    if norm in PROTECTED_PATHS or norm.endswith("/" + "usque/config.json") or norm.endswith("/" + "usque/usque-config.json"):
        return True
    if "/" not in norm and os.path.basename(norm) in PROTECTED_FILES:
        return True
    return False


def stop_running(target):
    if not os.path.exists(os.path.join(target, "ytproxy.exe")):
        return
    for image in ("yttray.exe", "ytproxy.exe"):
        try:
            subprocess.run(["taskkill", "/F", "/IM", image], capture_output=True, timeout=15, creationflags=0x08000000)
        except Exception:
            pass
    time.sleep(1.0)


def extract(payload, target):
    os.makedirs(target, exist_ok=True)
    root = os.path.abspath(target)
    count = 0
    with zipfile.ZipFile(payload, "r") as zf:
        names = zf.namelist()
        prefix = None
        if names and "/" in names[0]:
            first = names[0].split("/", 1)[0] + "/"
            if all(n == first[:-1] or n.startswith(first) for n in names):
                prefix = first
        for info in zf.infolist():
            name = info.filename.replace("\\", "/")
            if prefix and name.startswith(prefix):
                name = name[len(prefix):]
            if not name or name.endswith("/"):
                continue
            if name.startswith("/") or ".." in name.split("/"):
                continue
            dest = os.path.abspath(os.path.join(root, name.replace("/", os.sep)))
            if not dest.startswith(root + os.sep):
                continue
            if is_protected(name) and os.path.exists(dest):
                continue
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            with zf.open(info, "r") as src, open(dest, "wb") as dst:
                shutil.copyfileobj(src, dst)
            count += 1
    return count


def main():
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--dir", default=None)
    ap.add_argument("--payload", default=None)
    ap.add_argument("--no-run", action="store_true")
    ap.add_argument("--no-pause", action="store_true")
    args, _ = ap.parse_known_args()

    try:
        target = os.path.abspath(args.dir or default_target())
        payload = payload_path(args.payload)
    except SystemExit as e:
        print(e)
        return 1

    print("=" * 64)
    print("  yt-discord-sni-bypass — установка")
    print("=" * 64)
    print("Папка установки:", target)
    print("Распаковка файлов...")
    try:
        stop_running(target)
        count = extract(payload, target)
    except Exception as e:
        print("Не удалось распаковать файлы:", repr(e))
        if not args.no_pause:
            try:
                input("Нажми Enter, чтобы закрыть окно...")
            except Exception:
                pass
        return 1
    print("Распаковано файлов: %d" % count)

    rc = 0
    if not args.no_run:
        ps1 = os.path.join(target, "install.ps1")
        print("Запуск установки и самопроверки...")
        try:
            rc = subprocess.run([
                "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps1,
            ], cwd=target).returncode
        except Exception as e:
            print("Не удалось запустить install.ps1:", repr(e))
            rc = 1
        print("")
        if rc == 0:
            print("Готово. Обход установлен, значок работает в трее рядом с часами.")
        else:
            print("Установка завершилась с ошибкой. Смотри report.txt и proxy.log в папке:")
            print(target)
    if not args.no_pause:
        try:
            input("Нажми Enter, чтобы закрыть окно...")
        except Exception:
            pass
    return 0 if rc == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
