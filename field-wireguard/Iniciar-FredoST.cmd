@echo off
cd /d "%~dp0"
set "PY=python"
where python >nul 2>nul
if errorlevel 1 set "PY=py -3"
if exist "C:\videos\test.mp4" (
  %PY% deploy.py demo --preview --browser --video "C:\videos\test.mp4"
) else (
  %PY% deploy.py demo --preview --browser
)
pause
