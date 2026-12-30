@echo off
cd /d "%~dp0CAEN_AutoDAQ"
wsl.exe -d Ubuntu -- env QT_QPA_PLATFORM=xcb bash scripts/analysis-studio
if errorlevel 1 pause
