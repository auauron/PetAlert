@echo off
title Roblox Pet Alert
cd /d "%~dp0"
python -c "import winrt.windows.media.ocr, numpy, PIL" 2>nul || (
  echo Installing the few Python packages this needs, one time only...
  python -m pip install --disable-pip-version-check winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Globalization winrt-Windows.Graphics.Imaging winrt-Windows.Storage.Streams winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.UI.Notifications winrt-Windows.Data.Xml.Dom numpy pillow
)
python pet_alert.py %*
rem 3 = a newer Pet Alert window took over: close this one without waiting for a key.
if errorlevel 3 exit /b 0
pause
