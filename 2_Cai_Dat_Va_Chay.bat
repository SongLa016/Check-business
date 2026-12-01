@echo off
chcp 65001 >nul
title Cài đặt phụ thuộc & Chạy ChatGPT SheerID Student Filter
echo ======================================================
echo    Cài đặt phụ thuộc & Khởi chạy ứng dụng
echo ======================================================
echo.
echo Đang kiểm tra và cài đặt các thư viện cần thiết...
pip install -r requirements.txt
echo.
echo Cài đặt hoàn tất! Đang khởi động...
echo.
start "" "http://127.0.0.1:8000"
python app.py
pause

