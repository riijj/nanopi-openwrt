#!/usr/bin/env bash
set -euo pipefail
REPO_DIR=$(cd -- "$(dirname -- "$0")/.." && pwd)
cd "$REPO_DIR"
case "${1:-}" in
  save)
    mkdir -p state
    # Retain permissions, timestamps and symlinks, restore at the same workspace
    # path because toolchain/staging files contain absolute paths.
    printf '%s\n' "$REPO_DIR" > output/buildinfo/workspace-path.txt
    tar -I 'zstd -T2 -1' --exclude=lede/.ccache \
      -cf state/lede-state.tar.zst lede output
    ;;
  restore)
    [[ ! -e lede ]] || { echo '::error::Expected an empty source directory'; exit 1; }
    tar -I zstd -xf state/lede-state.tar.zst
    [[ "$(cat output/buildinfo/workspace-path.txt)" == "$REPO_DIR" ]] || \
      { echo '::error::Checkpoint workspace path changed; cannot reuse this toolchain'; exit 1; }
    rm -- state/lede-state.tar.zst
    ;;
  *) echo 'Usage: ci-checkpoint.sh save|restore' >&2; exit 2 ;;
esac
