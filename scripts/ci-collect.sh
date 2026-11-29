#!/usr/bin/env bash
set -euo pipefail
REPO_DIR=$(cd -- "$(dirname -- "$0")/.." && pwd)
mkdir -p "$REPO_DIR/handoff/buildinfo" "$REPO_DIR/handoff/builder"
cp -a "$REPO_DIR/output/buildinfo/." "$REPO_DIR/handoff/buildinfo/"
TARGET_DIR=$(python3 - "$REPO_DIR" <<'PY'
import json, sys
from pathlib import Path
r = Path(sys.argv[1])
p = json.loads((r / 'output/buildinfo/image-plan.json').read_text())
print(r / 'lede/bin/targets' / p['board'] / p['subtarget'])
PY
)
shopt -s nullglob
builders=("$TARGET_DIR"/*imagebuilder*.tar.xz)
(( ${#builders[@]} == 1 )) || { echo '::error::Expected exactly one ImageBuilder'; exit 1; }
cp "${builders[0]}" "$REPO_DIR/handoff/builder/"
for file in "$TARGET_DIR"/*.buildinfo "$TARGET_DIR"/*.manifest "$TARGET_DIR"/profiles.json; do
  [[ ! -f "$file" ]] || cp "$file" "$REPO_DIR/handoff/buildinfo/"
done
