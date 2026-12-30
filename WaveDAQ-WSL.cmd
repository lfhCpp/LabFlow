@echo off
cd /d "%~dp0CAEN_AutoDAQ"
wsl.exe -d Ubuntu -- env QT_QPA_PLATFORM=xcb bash scripts/wavedaq
if errorlevel 1 pause
