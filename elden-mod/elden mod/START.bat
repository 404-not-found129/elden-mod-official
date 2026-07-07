@echo off
setlocal enabledelayedexpansion
cd /d "%~dp0"
title Elden Ring Rune ^& Loadout Editor

REM ============================================================
REM  Just double-click this file. It starts the editor and
REM  opens it in your browser. If Python isn't installed, it
REM  downloads a private copy (no install, no admin) the first
REM  time only.
REM ============================================================

REM 1) Use a system Python if one exists.
where py >nul 2>nul && ( set "PYEXE=py" & goto run )
where python >nul 2>nul && ( set "PYEXE=python" & goto run )

REM 2) Use a previously-downloaded private Python.
if exist ".python\python.exe" ( set "PYEXE=.python\python.exe" & goto run )

REM 3) First run with no Python: fetch the embeddable build.
echo.
echo No Python found. Downloading a private copy (one time, ~11 MB)...
set "PYVER=3.12.7"
set "PYURL=https://www.python.org/ftp/python/%PYVER%/python-%PYVER%-embed-amd64.zip"
powershell -NoProfile -Command "try{[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri '%PYURL%' -OutFile 'python-embed.zip'}catch{exit 1}"
if not exist "python-embed.zip" (
  echo.
  echo Download failed - check your internet connection, or install Python 3
  echo from https://www.python.org/downloads/ ^(tick "Add python.exe to PATH"^).
  pause & exit /b 1
)
powershell -NoProfile -Command "Expand-Archive -Force 'python-embed.zip' '.python'"
del /q python-embed.zip
REM Rewrite the ._pth so the interpreter can import our code. Paths are
REM relative to python.exe (inside .python\), so the app folder is '..'.
powershell -NoProfile -Command "$p=(Get-ChildItem '.python\python*._pth' | Select-Object -First 1); $z=(Get-ChildItem '.python\python*.zip' | Select-Object -First 1).Name; Set-Content $p.FullName \"$z`r`n.`r`n..`r`n..\engine`r`n..\engine_alf`r`nimport site\""
set "PYEXE=.python\python.exe"

:run
echo.
echo Starting the editor... a browser tab will open at http://127.0.0.1:8765
echo Keep this window open while you use it. Close it to stop.
echo.
"%PYEXE%" app.py
echo.
echo (If no tab opened, browse to http://127.0.0.1:8765 )
pause
