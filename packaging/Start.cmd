@echo off
setlocal
"%~dp0runtime\python.exe" -B "%~dp0app\run.py" --desktop --port 0
if errorlevel 1 (
    echo AI Chat Archive could not start. Extract the entire ZIP first.
    pause
    exit /b 1
)
