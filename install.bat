@echo off
chcp 65001 >nul
title yt-discord-sni-bypass - install
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
echo.
pause
