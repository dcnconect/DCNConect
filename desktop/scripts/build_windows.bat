@echo off
setlocal
cd /d "%~dp0\.."

py -3.12 -m venv .build-venv
if errorlevel 1 exit /b 1
set "PYTHON=.build-venv\Scripts\python.exe"

%PYTHON% -m pip install -r requirements.txt pyinstaller==6.14.2 pyinstaller-hooks-contrib==2026.11
if errorlevel 1 exit /b 1
%PYTHON% -c "import tkinter, serial"
if errorlevel 1 (
  echo Tkinter o pyserial no estan disponibles en el Python seleccionado.
  exit /b 1
)

%PYTHON% -m PyInstaller --noconfirm --clean --onefile --windowed --name DCNConect-Desktop-Windows-x64 --distpath dist --workpath .build\work --specpath .build dcnconect_desktop.py
if errorlevel 1 exit /b 1

dist\DCNConect-Desktop-Windows-x64.exe --self-test
if errorlevel 1 exit /b 1

echo Build terminado. Ejecutable: dist\DCNConect-Desktop-Windows-x64.exe
endlocal
