@echo off
rem Opens the Pet Alert app: start / stop Pet Alert and change its settings.
cd /d "%~dp0"
where python >nul 2>nul || (
  echo Python isn't installed yet. Get it from https://www.python.org/downloads/
  echo On the installer's first screen, tick "Add python.exe to PATH".
  pause
  exit /b 1
)
python -c "import winrt.windows.media.ocr, numpy, PIL, tkinter" 2>nul || (
  echo Installing the few Python packages this needs, one time only...
  python -m pip install --disable-pip-version-check winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Globalization winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.UI.Notifications winrt-Windows.Data.Xml.Dom numpy pillow
  python -c "import winrt.windows.media.ocr, numpy, PIL, tkinter" || (
    echo.
    echo Something is still missing - see the message above.
    pause
    exit /b 1
  )
)
set "PYW="
for /f "delims=" %%P in ('python -c "import os, sys; print(os.path.join(os.path.dirname(sys.executable), 'pythonw.exe'))"') do set "PYW=%%P"
if not exist "%PYW%" set "PYW=python"
start "" "%PYW%" "%~dp0pet_alert_app.py" %*
