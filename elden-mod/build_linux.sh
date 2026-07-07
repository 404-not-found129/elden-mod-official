#!/usr/bin/env bash
# Build a single self-contained Linux binary (bundles Python + all resources).
# Output: dist/elden-rune-editor   (no Python needed to RUN it)
set -e
cd "$(dirname "$0")"

python3 -m venv .buildenv
.buildenv/bin/pip install -q --upgrade pip pyinstaller

.buildenv/bin/pyinstaller --onefile --console --name elden-rune-editor --clean -y \
  --add-data "engine_alf/Resources:Resources" \
  --paths engine --paths engine_alf \
  --hidden-import hexedit --hidden-import stat_progression \
  --hidden-import itemdata --hidden-import allitems_dict \
  --hidden-import Final --hidden-import builds --hidden-import builds_gear \
  --hidden-import gear_engine \
  --exclude-module tkinter --exclude-module PIL --exclude-module requests \
  --exclude-module numpy \
  app.py

echo
echo "Built: dist/elden-rune-editor  — run it directly, no Python required."
