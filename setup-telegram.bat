@echo off
chcp 65001 >nul
title yt-discord-sni-bypass - Telegram component
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup-telegram.ps1"
echo.
pause
