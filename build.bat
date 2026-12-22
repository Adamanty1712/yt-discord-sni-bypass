@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"
python -m PyInstaller --noconfirm --onefile --noconsole --name ytproxy --distpath dist --workpath build\work-proxy --specpath build src\proxy.py
if errorlevel 1 goto fail
python -m PyInstaller --noconfirm --onefile --noconsole --name yttray --hidden-import pystray._win32 --distpath dist --workpath build\work-tray --specpath build src\tray.py
if errorlevel 1 goto fail
copy /Y dist\ytproxy.exe ytproxy.exe >nul
copy /Y dist\yttray.exe yttray.exe >nul
echo.
echo Built: dist\ytproxy.exe and dist\yttray.exe (copied to the repository root)
certutil -hashfile dist\ytproxy.exe SHA256 | findstr /v ":"
certutil -hashfile dist\yttray.exe SHA256 | findstr /v ":"
echo.
echo If you want to redistribute the build, commit ytproxy.exe and yttray.exe and update SHA256SUMS.txt.
pause
exit /b 0
:fail
echo Build failed.
pause
exit /b 1
