@echo off
setlocal
cd /d "%~dp0"
python -m PyInstaller --noconfirm --clean --windowed --onedir --name Slovovod --icon slovovod.ico --add-data "slovovod.ico;." --collect-all faster_whisper --collect-all ctranslate2 --collect-all av --collect-all onnxruntime --collect-all _sounddevice_data --collect-all _soundfile_data --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 --hidden-import pystray._win32 --exclude-module torch --exclude-module transformers --exclude-module scipy --exclude-module matplotlib launcher.py
if errorlevel 1 exit /b %errorlevel%
python third_party.py dist\Slovovod\ThirdPartyLicenses
exit /b %errorlevel%
