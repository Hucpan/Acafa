@echo off
rem Запуск мониторинга. Аргумент — файл конфига (по умолчанию config.toml).
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
    py -3 -m venv .venv || python -m venv .venv
    .venv\Scripts\python -m pip install -r requirements.txt
)
set CONFIG=%~1
if "%CONFIG%"=="" set CONFIG=config.toml
.venv\Scripts\python -m leak_monitor --config "%CONFIG%" %2
if errorlevel 1 pause
