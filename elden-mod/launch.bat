@echo off
REM Windows 10/11 launcher for the Elden Ring Rune & Loadout Editor.
REM Double-click this file. It starts the local server and opens your browser.
cd /d "%~dp0"

REM Prefer the Python launcher (py), fall back to python on PATH.
where py >nul 2>nul
if %errorlevel%==0 (
    py app.py
) else (
    where python >nul 2>nul
    if %errorlevel%==0 (
        python app.py
    ) else (
        echo Python 3 was not found. Install it from https://www.python.org/downloads/
        echo During install, tick "Add python.exe to PATH".
    )
)
echo.
echo If the page did not open, browse to http://127.0.0.1:8765
pause
