@echo off
rem Демо без железа: 70 виртуальных этажей.
cd /d "%~dp0"
call start_monitor.bat config.building.toml --simulate
