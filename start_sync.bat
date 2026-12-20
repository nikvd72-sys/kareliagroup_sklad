@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Запуск сервера синхронизации «Склад»...
where py >nul 2>nul
if %errorlevel%==0 (
  py -3 sklad_sync.py
) else (
  python sklad_sync.py
)
pause
