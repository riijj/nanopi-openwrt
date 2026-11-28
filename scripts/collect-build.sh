#!/usr/bin/env bash
set -euo pipefail
REPO_DIR=$(cd -- "$(dirname -- "$0")/.." && pwd)
SOURCE_DIR=${SOURCE_DIR:-"$REPO_DIR/lede"}
OUTPUT_DIR=${OUTPUT_DIR:-"$REPO_DIR/output"}
HANDOFF_DIR=${HANDOFF_DIR:-"$REPO_DIR/handoff"}
mkdir -p "$HANDOFF_DIR/buildinfo" "$HANDOFF_DIR/builder"
cp -a "$OUTPUT_DIR/buildinfo/." "$HANDOFF_DIR/buildinfo/"
TARGET_DIR=$(python3 - "$SOURCE_DIR" "$OUTPUT_DIR/buildinfo/image-plan.json" <<'PY'
import json, sys
from pathlib import Path
p = json.loads(Path(sys.argv[2]).read_text())
print(Path(sys.argv[1]) / 'bin/targets' / p['board'] / p['subtarget'])
PY
)
shopt -s nullglob
builders=("$TARGET_DIR"/*imagebuilder*.tar.xz)
if (( ${#builders[@]} != 1 )); then
  echo "Expected one standalone ImageBuilder; found ${#builders[@]}" >&2
  exit 1
fi
# Pass the upstream archive unchanged: no second xz compression and no signing keys.
cp "${builders[0]}" "$HANDOFF_DIR/builder/"
for item in "$TARGET_DIR"/*.manifest "$TARGET_DIR"/*.buildinfo "$TARGET_DIR"/profiles.json; do
  [[ ! -f "$item" ]] || cp "$item" "$HANDOFF_DIR/buildinfo/"
done
(cd "$HANDOFF_DIR/builder" && sha256sum ./*.tar.xz > SHA256SUMS)
