#!/usr/bin/env bash
set -euo pipefail
REPO_DIR=$(cd -- "$(dirname -- "$0")/.." && pwd)
cd "$REPO_DIR/imagebuilder"
mkdir -p "$REPO_DIR/release"
size=$(sed -n 's/^CONFIG_TARGET_ROOTFS_PARTSIZE=//p' .config)
[[ "$size" =~ ^[1-9][0-9]*$ ]] || { echo '::error::Invalid rootfs partition size'; exit 1; }
# Docker/containerd plus the requested apps exceed the historic 640 MiB rootfs.
# Change only ImageBuilder's partition size; keep all seed package selections.
if [[ "$IMAGE_VARIANT" == with-docker ]] && (( size < 1024 )); then
  size=1024
fi
log="$REPO_DIR/release/$IMAGE_VARIANT.log"
: > "$log"
for attempt in 1 2 3; do
  attempt_log="$REPO_DIR/release/$IMAGE_VARIANT-attempt-$attempt.log"
  printf 'ImageBuilder attempt %s: rootfs partition %s MiB\n' "$attempt" "$size" | tee -a "$log"
  set +e
  make image PROFILE="$(cat selected.profile)" PACKAGES="$(cat selected.packages)" \
    ROOTFS_PARTSIZE="$size" BIN_DIR="$PWD/generated" FILES="$PWD/custom-files" ADD_LOCAL_KEY=1 \
    EXTRA_IMAGE_NAME="$IMAGE_VARIANT" 2>&1 | tee "$attempt_log" | tee -a "$log"
  status=("${PIPESTATUS[@]}")
  set -e
  (( status[1] == 0 && status[2] == 0 )) || { echo '::error::Unable to write image log'; exit 1; }
  if (( status[0] == 0 )); then
    printf '%s\n' "$size" > selected.rootfs-size
    exit 0
  fi
  if ! grep -Eq '^error: ext4_allocate[^:]*: .*out of space' "$attempt_log"; then
    exit "${status[0]}"
  fi
  if (( attempt == 3 || size >= 4096 )); then
    echo '::error::Rootfs still exceeds the image partition after bounded retries.'
    exit "${status[0]}"
  fi
  size=$(( size * 2 ))
  (( size <= 4096 )) || size=4096
  echo "::warning::Rootfs partition full; retrying ImageBuilder with $size MiB."
done
