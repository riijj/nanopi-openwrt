#!/usr/bin/env bash
set -euo pipefail
REPO_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
SOURCE_DIR=${SOURCE_DIR:-"$REPO_DIR/lede"}
OUTPUT_DIR=${OUTPUT_DIR:-"$REPO_DIR/output"}
mkdir -p "$OUTPUT_DIR/buildinfo"
cd "$SOURCE_DIR"
python3 "$REPO_DIR/scripts/fix-lede.py" --source "$SOURCE_DIR"
git diff -- package/kernel/linux/modules/video.mk > "$OUTPUT_DIR/buildinfo/lede-source.patch"
./scripts/feeds update -a 2>&1 | tee "$OUTPUT_DIR/feeds-update.log"
./scripts/feeds install -a 2>&1 | tee "$OUTPUT_DIR/feeds-install.log"
# Generate current Kconfig/package metadata before filtering stale package names.
make defconfig 2>&1 | tee "$OUTPUT_DIR/metadata.log"
python3 "$REPO_DIR/scripts/configure.py" prepare --source "$SOURCE_DIR" --repo "$REPO_DIR"
make defconfig 2>&1 | tee "$OUTPUT_DIR/defconfig.log"
python3 "$REPO_DIR/scripts/configure.py" verify --source "$SOURCE_DIR" --repo "$REPO_DIR"
cp .config "$OUTPUT_DIR/buildinfo/lede.config"
cp "$REPO_DIR/r2s.config.seed" "$REPO_DIR/r2s.slim.packages" "$OUTPUT_DIR/buildinfo/"
cp feeds.conf.default "$OUTPUT_DIR/buildinfo/feeds.conf.default"
cp -a build-reports/. "$OUTPUT_DIR/buildinfo/"
git rev-parse HEAD > "$OUTPUT_DIR/buildinfo/lede.commit"
git log -1 --format='%H %cI %s' > "$OUTPUT_DIR/buildinfo/lede-version.txt"
./scripts/diffconfig.sh > "$OUTPUT_DIR/buildinfo/diffconfig.seed"
: > "$OUTPUT_DIR/buildinfo/feeds-commits.txt"
for feed in feeds/*; do
  if [[ -d "$feed/.git" ]]; then
    printf '%s %s\n' "$(basename "$feed")" "$(git -C "$feed" rev-parse HEAD)" >> "$OUTPUT_DIR/buildinfo/feeds-commits.txt"
  fi
done
# No legacy merge_packages.sh/patches.sh or shared SSH host keys are applied.
