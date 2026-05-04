@echo off
title Whisper AI Transcriber

echo Kiem tra / Cai dat thu vien Flask...
pip install -r requirements.txt --quiet

echo Dang khoi dong Web UI Server...
echo =======================================
python app.py

pause
