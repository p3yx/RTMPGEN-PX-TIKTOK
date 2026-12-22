@echo off
setlocal
cd /d "%~dp0"
python -m PyInstaller --noconfirm --onefile --noconsole --name "RTMPGEN PX TIKTOK" --icon "rtmpgen.ico" --add-data "tiktok-comment-tts.py;." --add-data "generate_rtmp.py;." --add-data "rtmpgen.ico;." --hidden-import edge_tts --hidden-import edge_tts.communicate --hidden-import edge_tts.constants --hidden-import edge_tts.data_classes --hidden-import edge_tts.drm --hidden-import edge_tts.exceptions --hidden-import edge_tts.typing --hidden-import edge_tts.voices --hidden-import edge_tts.util --hidden-import unidecode --hidden-import websockets.sync.client --hidden-import PIL.ImageGrab --collect-all yt_dlp peyx-tts-popup.py
echo.
echo Hasil: dist\RTMPGEN PX TIKTOK.exe
pause
