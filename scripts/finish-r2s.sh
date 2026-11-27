#!/usr/bin/env bash
set -euo pipefail
REPO_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
SOURCE_DIR=${SOURCE_DIR:-"$REPO_DIR/lede"}
OUTPUT_DIR=${OUTPUT_DIR:-"$REPO_DIR/output"}
TARGET_DIR="$SOURCE_DIR/bin/targets/rockchip/armv8"
mkdir -p "$OUTPUT_DIR/buildinfo"
shopt -s nullglob
builders=("$TARGET_DIR"/*imagebuilder*.tar.xz)
if (( ${#builders[@]} != 1 )); then
  echo "Expected exactly one standalone ImageBuilder; found ${#builders[@]}" >&2
  exit 1
fi
IB_DIR="$REPO_DIR/imagebuilder"
if [[ -e "$IB_DIR" ]]; then
  echo "ImageBuilder directory already exists; use a fresh checkout/output directory." >&2
  exit 1
fi
mkdir -p "$IB_DIR"
tar -xJf "${builders[0]}" -C "$IB_DIR" --strip-components=1
cp "$SOURCE_DIR/key-build" "$SOURCE_DIR/key-build.pub" "$IB_DIR/"
if [[ -f "$SOURCE_DIR/key-build.ucert" ]]; then
  cp "$SOURCE_DIR/key-build.ucert" "$IB_DIR/"
fi
export ADD_LOCAL_KEY=1
python3 - "$IB_DIR/include/target.mk" <<'PY'
import sys
from pathlib import Path
p = Path(sys.argv[1])
# The image target clears MAKEFLAGS before its recursive make, so a command-line
# DEFAULT_PACKAGES override would be lost. Persist it in the builder itself.
p.write_text(p.read_text() + "\n# R2S slim uses an explicit package list.\nDEFAULT_PACKAGES :=\n")
PY

SLIM_PACKAGES=$(python3 - "$REPO_DIR/r2s.slim.packages" <<'PY'
import sys
from pathlib import Path
print(" ".join(line.split("#", 1)[0].strip() for line in Path(sys.argv[1]).read_text().splitlines() if line.split("#", 1)[0].strip()))
PY
)
cd "$IB_DIR"
# R2S profile packages (USB Ethernet and button driver) are retained.
make image PROFILE=friendlyarm_nanopi-r2s \
  PACKAGES="$SLIM_PACKAGES" EXTRA_IMAGE_NAME=slim \
  FILES="$REPO_DIR/slim-files" 2>&1 | tee "$OUTPUT_DIR/slim.log"
printf '%s\n' "$SLIM_PACKAGES" > "$IB_DIR/r2s-slim-packages.txt"
cat > "$IB_DIR/README-R2S.md" <<'EOF'
# R2S standalone ImageBuilder

The usual LEDE default application list is cleared for the slim profile.
Rebuild the baseline image with:

    make image PROFILE=friendlyarm_nanopi-r2s PACKAGES="$(cat r2s-slim-packages.txt)"

Append optional package names to PACKAGES to preinstall them. The private signing
key is not distributed; the ImageBuilder generates a new local key when needed.
EOF
images=(bin/targets/rockchip/armv8/*nanopi-r2s*ext4*sysupgrade.img.gz)
if (( ${#images[@]} != 1 )); then
  echo "Expected one R2S ext4 sysupgrade image; found ${#images[@]}" >&2
  exit 1
fi
cp "${images[0]}" "$OUTPUT_DIR/r2s-slim.img.gz"
for info in bin/targets/rockchip/armv8/*.manifest bin/targets/rockchip/armv8/*.buildinfo bin/targets/rockchip/armv8/profiles.json; do
  [[ ! -f "$info" ]] || cp "$info" "$OUTPUT_DIR/buildinfo/"
done
python3 "$REPO_DIR/scripts/verify-manifest.py" bin/targets/rockchip/armv8/*.manifest

# The standalone builder contains both target and feed packages, including m.
cd "$IB_DIR/packages"
export MKHASH="$SOURCE_DIR/staging_dir/host/bin/mkhash"
"$SOURCE_DIR/scripts/ipkg-make-index.sh" . > Packages
gzip -9nc Packages > Packages.gz
"$SOURCE_DIR/staging_dir/host/bin/usign" -S -m Packages -s "$SOURCE_DIR/key-build"
cp "$SOURCE_DIR/key-build.pub" ./r2s-build.pub
cat > ./README.md <<'EOF'
# Matching R2S package repository

Extract r2s-packages.tar.gz onto persistent storage, then register this directory:

    opkg-key add /mnt/r2s-feed/packages/r2s-build.pub
    echo 'src/gz r2s_local file:///mnt/r2s-feed/packages' >> /etc/opkg/customfeeds.conf
    opkg update
    opkg install <package-name>

Use packages from the same firmware build, especially kmod packages. Install
selected packages through opkg or LuCI; do not install every IPK in this directory.
See the buildinfo reports for unavailable optional packages and source revisions.
EOF
tar -czf "$OUTPUT_DIR/r2s-packages.tar.gz" -C "$IB_DIR" packages

# Never export a private package-signing key. The builder can generate its own.
rm -f "$IB_DIR/key-build" "$IB_DIR/key-build.pub" "$IB_DIR/key-build.ucert"
tar -cJf "$OUTPUT_DIR/r2s-imagebuilder.tar.xz" -C "$REPO_DIR" imagebuilder

cp "$IB_DIR/packages/README.md" "$OUTPUT_DIR/PACKAGES-README.md"
LEDE_COMMIT=$(cat "$OUTPUT_DIR/buildinfo/lede.commit")
cat > "$OUTPUT_DIR/BUILD-SUMMARY.md" <<EOF
# R2S EC20 build

LEDE commit: $LEDE_COMMIT

- r2s-slim.img.gz: R2S ext4 SD/sysupgrade image, EC20 QMI/AT, USB audio, VoCat prerequisites and basic LuCI.
- r2s-packages.tar.gz: packages from this exact build, with signed index and public key.
- r2s-imagebuilder.tar.xz: standalone ImageBuilder from the same source/kernel build.
- buildinfo: resolved configuration, seed, manifests, feeds commits and unavailable optional package reports.

Optional packages are separate from the slim root filesystem. Samba/ksmbd is disabled.
For split Release files, concatenate numbered parts in order before extracting.
Consult PACKAGES-README.md for installation instructions and kernel ABI requirements.
EOF
cd "$OUTPUT_DIR"
sha256sum r2s-slim.img.gz r2s-packages.tar.gz r2s-imagebuilder.tar.xz > SHA256SUMS
