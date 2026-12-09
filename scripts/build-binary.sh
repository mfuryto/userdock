#!/bin/sh
set -eu

project_dir=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$project_dir"

.venv/bin/pyinstaller \
  --clean \
  --onefile \
  --name userdock \
  --paths "$project_dir/src" \
  --add-data "$project_dir/src/userdock/_samba_admin/LICENSE:userdock/_samba_admin" \
  --collect-all textual \
  src/userdock/__main__.py
