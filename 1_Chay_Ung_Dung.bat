@echo off
chcp 65001 >nul
title ChatGPT SheerID Student Filter
echo ======================================================
echo    ChatGPT SheerID Student Filter & Manager
echo ======================================================
echo.
echo Đang khởi động máy chủ tại http://127.0.0.1:8000 ...
echo Vui lòng đợi trong giây lát...
echo.

start "" "http://127.0.0.1:8000"
python app.py
pause

