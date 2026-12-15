@echo off
setlocal
cd /d "%~dp0"
python -m PyInstaller --noconfirm --clean --windowed --onedir --name Slovovod --icon slovovod.ico --add-data "slovovod.ico;." --collect-all faster_whisper --collect-all ctranslate2 --collect-all av --collect-all onnxruntime --collect-all _sounddevice_data --collect-all _soundfile_data --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 --hidden-import pystray._win32 --exclude-module torch --exclude-module transformers --exclude-module scipy --exclude-module matplotlib launcher.py
if errorlevel 1 exit /b %errorlevel%
python -m PyInstaller --noconfirm --clean --windowed --onefile --name SlovovodUpdate --icon slovovod.ico --distpath dist\Slovovod\_internal update_helper.py
if errorlevel 1 exit /b %errorlevel%
python -c "from pathlib import Path; from updates import VERSION; Path('dist/Slovovod/VERSION.txt').write_text(VERSION, encoding='utf-8')"
if errorlevel 1 exit /b %errorlevel%
for %%F in (README.md NOTICE.md LICENSE LICENSE-MIT.txt) do copy /Y "%%F" "dist\Slovovod\"
if not exist dist\Slovovod\docs mkdir dist\Slovovod\docs
copy /Y docs\*.png dist\Slovovod\docs\
python third_party.py dist\Slovovod\ThirdPartyLicenses
exit /b %errorlevel%
