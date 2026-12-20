@echo off
setlocal
cd /d "%~dp0"
python -m PyInstaller --noconfirm --onefile --noconsole --name ytproxy --distpath dist --workpath build\work --specpath build src\proxy.py
if errorlevel 1 (
  echo Build failed.
  pause
  exit /b 1
)
echo.
echo Built: dist\ytproxy.exe
echo Copy it over ytproxy.exe in the repository root if you want to redistribute it.
pause
