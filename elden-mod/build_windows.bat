@echo off
REM Build a single self-contained Windows .exe (bundles Python + all resources).
REM Output: dist\elden-rune-editor.exe   (no Python needed to RUN it)
REM Requires Python 3 installed to BUILD (only once). Double-click this file.
cd /d "%~dp0"

where py >nul 2>nul && (set PY=py) || (set PY=python)

%PY% -m venv .buildenv
call .buildenv\Scripts\activate.bat
python -m pip install --upgrade pip pyinstaller

pyinstaller --onefile --console --name elden-rune-editor --clean -y ^
  --add-data "engine_alf/Resources;Resources" ^
  --paths engine --paths engine_alf ^
  --hidden-import hexedit --hidden-import stat_progression ^
  --hidden-import itemdata --hidden-import allitems_dict ^
  --hidden-import Final --hidden-import builds --hidden-import builds_gear ^
  --hidden-import gear_engine ^
  --exclude-module tkinter --exclude-module PIL --exclude-module requests ^
  --exclude-module numpy ^
  app.py

echo.
echo Built: dist\elden-rune-editor.exe  -- run it directly, no Python required.
pause
