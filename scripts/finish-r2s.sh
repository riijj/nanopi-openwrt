#!/usr/bin/env bash
set -euo pipefail
REPO_DIR=$(cd -- "$(dirname -- "$0")/.." && pwd)
HANDOFF_DIR=${HANDOFF_DIR:-"$REPO_DIR/handoff"}
OUTPUT_DIR=${OUTPUT_DIR:-"$REPO_DIR/output"}
IB_DIR=${IB_DIR:-"$REPO_DIR/imagebuilder"}
mkdir -p "$OUTPUT_DIR/buildinfo"
cp -a "$HANDOFF_DIR/buildinfo/." "$OUTPUT_DIR/buildinfo/"
shopt -s nullglob
builders=("$HANDOFF_DIR/builder"/*imagebuilder*.tar.xz)
if (( ${#builders[@]} != 1 )); then
  echo "Expected one standalone ImageBuilder; found ${#builders[@]}" >&2
  exit 1
fi
if [[ -e "$IB_DIR" ]]; then
  echo "ImageBuilder directory already exists; use a fresh packaging job." >&2
  exit 1
fi
mkdir -p "$IB_DIR"
tar -xJf "${builders[0]}" -C "$IB_DIR" --strip-components=1
# Read the image plan through fixed field names, never evaluate config as shell.
DEVICE=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["device"])' "$OUTPUT_DIR/buildinfo/image-plan.json")
PROFILE=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["profile"])' "$OUTPUT_DIR/buildinfo/image-plan.json")
python3 - "$IB_DIR/include/target.mk" "$OUTPUT_DIR/buildinfo/image-plan.json" <<'PY'
import json, sys
from pathlib import Path
p = Path(sys.argv[1])
# make image clears MAKEFLAGS; persist the override so recursive make keeps it.
p.write_text(p.read_text() + '\n# Images use explicit package lists.\nDEFAULT_PACKAGES :=\n')
plan = json.loads(Path(sys.argv[2]).read_text())
for name, packages in plan['profiles'].items():
    (Path(sys.argv[2]).parent / (name + '.packages')).write_text(' '.join(packages) + '\n')
(Path(sys.argv[2]).parent / 'required.packages').write_text('\n'.join(plan['required']) + '\n')
PY
export ADD_LOCAL_KEY=1
export MKHASH="$IB_DIR/staging_dir/host/bin/mkhash"
cd "$IB_DIR"
# Generate a fresh local key. The same key signs this job's images and package index.
make _check_keys
# Standalone builder must use only its exact-build local packages.
python3 - "$IB_DIR/repositories.conf" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
lines = p.read_text().splitlines()
remote = [s for s in lines if s.strip().startswith(('src ', 'src/gz ')) and 'file:' not in s]
if remote:
    raise SystemExit('Standalone ImageBuilder unexpectedly has remote feeds: ' + str(remote))
PY
for variant in slim normal with-docker; do
  PACKAGE_FILE="$OUTPUT_DIR/buildinfo/$variant.packages"
  [[ -f "$PACKAGE_FILE" ]] || continue
  case "$variant" in
    slim) NAME="$DEVICE-slim" ;;
    normal) NAME="$DEVICE" ;;
    with-docker) NAME="$DEVICE-with-docker" ;;
  esac
  BIN_DIR="$IB_DIR/generated/$variant"
  make image PROFILE="$PROFILE" PACKAGES="$(cat "$PACKAGE_FILE")" \
    BIN_DIR="$BIN_DIR" EXTRA_IMAGE_NAME="$variant" \
    FILES="$REPO_DIR/slim-files" 2>&1 | tee "$OUTPUT_DIR/$variant.log"
  python3 "$REPO_DIR/scripts/collect-image.py" --bin "$BIN_DIR" --output "$OUTPUT_DIR" \
    --name "$NAME" --required "$OUTPUT_DIR/buildinfo/required.packages" --variant "$variant"
done
cd "$IB_DIR/packages"
"$IB_DIR/scripts/ipkg-make-index.sh" . > Packages
gzip -9nc Packages > Packages.gz
"$IB_DIR/staging_dir/host/bin/usign" -S -m Packages -s "$IB_DIR/key-build"
cp "$IB_DIR/key-build.pub" ./build.pub
cat > README.md <<EOF
Matching package repository for $DEVICE. Extract $DEVICE-packages.tar.gz onto
persistent storage, then register the directory on the router:

    opkg-key add /mnt/local-feed/packages/build.pub
    echo 'src/gz local_build file:///mnt/local-feed/packages' >> /etc/opkg/customfeeds.conf
    opkg update
    opkg install <package-name>

Use packages from this firmware build, especially kmod packages. Optional LuCI
applications are compiled separately; do not install all IPKs at once.
EOF
# Fast parallel gzip; IPKs are already compressed.
tar -I 'pigz -1' -cf "$OUTPUT_DIR/$DEVICE-packages.tar.gz" -C "$IB_DIR" packages
cp README.md "$OUTPUT_DIR/PACKAGES-README.md"
LEDE_COMMIT=$(cat "$OUTPUT_DIR/buildinfo/lede.commit")
cat > "$OUTPUT_DIR/BUILD-SUMMARY.md" <<EOF
$DEVICE firmware, LEDE commit $LEDE_COMMIT.

slim: core services and basic LuCI; optional applications remain in the package archive.
normal: configured preinstalled packages, without Docker.
with-docker (when selected): normal packages plus dockerd and LuCI Docker management.
All profiles exclude Samba/ksmbd. EC20 builds retain QMI/AT, USB audio and VoCat prerequisites.

The matching standalone ImageBuilder is published in a separate ImageBuilder Release.
Consult PACKAGES-README.md and the build reports for package installation and source revisions.
EOF
tar -I 'pigz -1' -cf "$OUTPUT_DIR/$DEVICE-buildinfo.tar.gz" -C "$OUTPUT_DIR" buildinfo
(cd "$OUTPUT_DIR" && sha256sum ./*.img.gz ./*.tar.gz > SHA256SUMS)
# Keep the private signing key inside this disposable packaging workspace only.
