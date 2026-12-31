@echo off
cd /d "%~dp0"
for /f "delims=" %%i in ('wsl.exe -d Ubuntu -- pwd') do set "LABFLOW_WSL=%%i"
if not defined LABFLOW_WSL exit /b 1
codex -c "mcp_servers.labflow.command='wsl.exe'" -c "mcp_servers.labflow.args=['-d','Ubuntu','--','env','AUTODAQ_PERMISSION=supervised','bash','%LABFLOW_WSL%/CAEN_AutoDAQ/scripts/labflow','mcp','--compact']" %*
