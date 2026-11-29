#!/usr/bin/env bash
set -euo pipefail
REPO_DIR=$(cd -- "$(dirname -- "$0")/.." && pwd)
PLAN="$REPO_DIR/handoff/buildinfo/image-plan.json"
if ! python3 - "$PLAN" "$IMAGE_VARIANT" <<'PY'
import json, sys
raise SystemExit(0 if sys.argv[2] in json.load(open(sys.argv[1]))['profiles'] else 1)
PY
then
  echo 'Docker image not requested for this device'
  exit 0
fi
mkdir -p "$REPO_DIR/imagebuilder" "$REPO_DIR/release"
shopt -s nullglob
builders=("$REPO_DIR/handoff/builder"/*imagebuilder*.tar.xz)
(( ${#builders[@]} == 1 )) || { echo '::error::Expected exactly one ImageBuilder'; exit 1; }
tar -xJf "${builders[0]}" -C "$REPO_DIR/imagebuilder" --strip-components=1
cd "$REPO_DIR/imagebuilder"
python3 "$REPO_DIR/scripts/ci-image.py" prepare --builder "$PWD" --plan "$PLAN" --variant "$IMAGE_VARIANT"
export MKHASH="$PWD/staging_dir/host/bin/mkhash"
if [[ ! -s key-build || ! -s key-build.pub ]]; then
  ./staging_dir/host/bin/usign -G -s key-build -p key-build.pub -c 'Local build key'
fi
make _check_keys
./scripts/ipkg-make-index.sh packages > packages/Packages
gzip -9nc packages/Packages > packages/Packages.gz
./staging_dir/host/bin/usign -S -m packages/Packages -s key-build
cp key-build.pub packages/build.pub
if [[ "$IMAGE_VARIANT" == slim ]]; then
  # Preserve the original slim local-feed behavior without privileged bind mounts.
  cp -al packages custom-files/local_feed
fi
make image PROFILE="$(cat selected.profile)" PACKAGES="$(cat selected.packages)" \
  BIN_DIR="$PWD/generated" FILES="$PWD/custom-files" ADD_LOCAL_KEY=1 \
  EXTRA_IMAGE_NAME="$IMAGE_VARIANT" 2>&1 | tee "$REPO_DIR/release/$IMAGE_VARIANT.log"
python3 "$REPO_DIR/scripts/ci-image.py" collect --bin "$PWD/generated" \
  --output "$REPO_DIR/release" --plan "$PLAN" --variant "$IMAGE_VARIANT" --index "$PWD/packages/Packages"
if [[ "$IMAGE_VARIANT" == slim ]]; then
  NAME=$(python3 -c 'import json,sys;p=json.load(open(sys.argv[1]));print(p["name"]+"-"+p["date"])' "$PLAN")
  cp -a "$REPO_DIR/handoff/buildinfo" buildinfo
  cat > packages/INSTALL.txt <<'EOF'
Extract this matching package feed to persistent router storage.
opkg-key add /mnt/local-feed/packages/build.pub
echo 'src/gz local_build file:///mnt/local-feed/packages' >> /etc/opkg/customfeeds.conf
opkg update
opkg install <package-name>
Use the packages matching this image, especially kernel modules.
EOF
  tar -I 'pigz -1' -cf "$REPO_DIR/release/$NAME-packages.tar.gz" packages
  tar -I 'pigz -1' -cf "$REPO_DIR/release/$NAME-buildinfo.tar.gz" buildinfo
fi
