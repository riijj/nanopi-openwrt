#!/usr/bin/env bash
set -euo pipefail
REPO_DIR=$(cd -- "$(dirname -- "$0")/.." && pwd)
SOURCE_DIR="$REPO_DIR/lede"
OUTPUT_DIR="$REPO_DIR/output"
mkdir -p "$OUTPUT_DIR/buildinfo"
cd "$SOURCE_DIR"
requested() {
  local seeds=("${REPO_DIR}/common.seed" "${REPO_DIR}/extra_packages.seed" "${REPO_DIR}/${DEVICE}.config.seed")
  [[ "$VARIANT" != ec20 ]] || seeds+=("${REPO_DIR}/r2s-ec20.config.seed")
  grep -Eq "^CONFIG_PACKAGE_($1)=[ym]$" "${seeds[@]}"
}
# Retain the original NAS add-ons only when requested. Keep upstream's own
# feeds/branches intact; never replace the current helloworld feed with a fork.
if requested 'luci-app-(linkease|ddnsto)'; then
  grep -Eq '^src-git nas ' feeds.conf.default || \
    printf '\nsrc-git nas https://github.com/linkease/nas-packages.git;master\n' >> feeds.conf.default
  grep -Eq '^src-git nas_luci ' feeds.conf.default || \
    printf 'src-git nas_luci https://github.com/linkease/nas-packages-luci.git;main\n' >> feeds.conf.default
fi
# Upstream owns kernel/device patches and feed branches. No legacy 5.x patches.
./scripts/feeds update -a 2>&1 | tee "$OUTPUT_DIR/feeds-update.log"
./scripts/feeds install -a 2>&1 | tee "$OUTPUT_DIR/feeds-install.log"
# The original wolplus add-on is not in LEDE's standard feeds. Alias its old
# seed name after installing the current package, and record its source commit.
if requested 'luci-app-(services-)?wolplus' && \
   ! find -L package/feeds -name luci-app-wolplus -print -quit | grep -q .; then
  mkdir -p .ci-sources package/custom
  timeout --kill-after=30s 5m git clone --depth=1 --single-branch \
    https://github.com/sundaqiang/openwrt-packages.git .ci-sources/wolplus
  cp -a .ci-sources/wolplus/luci-app-wolplus package/custom/
  printf 'wolplus %s\n' "$(git -C .ci-sources/wolplus rev-parse HEAD)" > "$OUTPUT_DIR/buildinfo/custom-sources.txt"
fi
# Fix only the historic missing Lima dependency if upstream still needs it.
python3 - <<'PY'
from pathlib import Path
import re
p = Path('package/kernel/linux/modules/video.mk')
s = p.read_text()
m = re.search(r'^define KernelPackage/drm-lima\n(.*?)^endef$', s, re.M | re.S)
if m and 'CONFIG_DRM_LIMA' in m[1] and not re.search(r'\+kmod-drm-(gem-)?shmem-helper', m[1]):
    for name in ('drm-gem-shmem-helper', 'drm-shmem-helper'):
        provider = re.search(r'^define KernelPackage/' + name + r'\n(.*?)^endef$', s, re.M | re.S)
        if provider and 'drm_shmem_helper.ko' in provider[1]:
            body = re.sub(r'^(\s*DEPENDS[^\n]+)', r'\1 +kmod-' + name, m[1], count=1, flags=re.M)
            p.write_text(s[:m.start(1)] + body + s[m.end(1):])
            break
PY
make defconfig 2>&1 | tee "$OUTPUT_DIR/metadata.log"
python3 "$REPO_DIR/scripts/ci-config.py" prepare --repo "$REPO_DIR" --source "$SOURCE_DIR" \
  --device "$DEVICE" --variant "$VARIANT"
make defconfig 2>&1 | tee "$OUTPUT_DIR/defconfig.log"
python3 "$REPO_DIR/scripts/ci-config.py" verify --repo "$REPO_DIR" --source "$SOURCE_DIR" \
  --device "$DEVICE" --variant "$VARIANT"
cp .config "$OUTPUT_DIR/buildinfo/lede.config"
cp feeds.conf.default "$OUTPUT_DIR/buildinfo/feeds.conf.default"
cp -a build-reports/. "$OUTPUT_DIR/buildinfo/"
cp README.md "$OUTPUT_DIR/buildinfo/lede-README.md"
cp "$REPO_DIR/common.seed" "$REPO_DIR/extra_packages.seed" "$REPO_DIR/$DEVICE.config.seed" "$OUTPUT_DIR/buildinfo/"
if [[ "$VARIANT" == ec20 ]]; then
  cp "$REPO_DIR/r2s-ec20.config.seed" "$OUTPUT_DIR/buildinfo/"
fi
git rev-parse HEAD > "$OUTPUT_DIR/buildinfo/lede.commit"
git log -1 --format='%H %cI %s' > "$OUTPUT_DIR/buildinfo/lede-version.txt"
git diff > "$OUTPUT_DIR/buildinfo/lede-source.patch"
./scripts/diffconfig.sh > "$OUTPUT_DIR/buildinfo/diffconfig.seed"
: > "$OUTPUT_DIR/buildinfo/feeds-commits.txt"
for feed in feeds/*; do
  if [[ -e "$feed/.git" ]]; then
    printf '%s %s\n' "$(basename "$feed")" "$(git -C "$feed" rev-parse HEAD)" >> "$OUTPUT_DIR/buildinfo/feeds-commits.txt"
  fi
done
# Bounded retries; retain the source download cache across runs.
downloaded=false
for attempt in 1 2 3; do
  if timeout --kill-after=30s 20m make download -j8 2>&1 | tee "$OUTPUT_DIR/download-$attempt.log"; then
    downloaded=true
    break
  fi
done
[[ "$downloaded" == true ]] || { echo '::error::Source downloads failed after three attempts'; exit 1; }
