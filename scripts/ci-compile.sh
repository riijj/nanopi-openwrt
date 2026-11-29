#!/usr/bin/env bash
set -euo pipefail
REPO_DIR=$(cd -- "$(dirname -- "$0")/.." && pwd)
mkdir -p "$REPO_DIR/output"
cd "$REPO_DIR/lede"
jobs=$(nproc)
(( jobs <= 4 )) || jobs=4
# Some upstream host prerequisites use many file descriptors.
ulimit -n 65000 || true
case "${BUILD_STAGE:-firmware}" in
  toolchain) targets=(tools/compile toolchain/compile) ;;
  firmware) targets=(world) ;;
  *) echo '::error::Invalid build stage'; exit 1 ;;
esac
log="$REPO_DIR/output/build-${BUILD_STAGE:-firmware}-${BUILD_ATTEMPT:-1}.log"
set +e
LC_ALL=C timeout --verbose --signal=TERM --kill-after=60s "${BUILD_BUDGET:-220m}" \
  make -j"$jobs" BUILD_LOG=1 "${targets[@]}" 2>&1 | tee "$log"
status=("${PIPESTATUS[@]}")
result=${status[0]}
set -e
(( status[1] == 0 )) || { echo '::error::Unable to write compilation log'; exit 1; }
# GNU timeout returns 137 when it must SIGKILL a stuck compiler. Distinguish
# that budget expiry from a compiler killed by the kernel (for example OOM).
if [[ "$result" == 137 ]] && grep -Eq '^timeout: sending signal (TERM|KILL) to command ' "$log"; then
  result=124
fi
case "$result" in
  0) echo 'complete=true' >> "$GITHUB_OUTPUT" ;;
  124)
    echo 'complete=false' >> "$GITHUB_OUTPUT"
    echo '::warning::Build budget reached; preserving state for the next job.'
    ;;
  *) echo "::error::Compilation failed with exit code $result; inspect package logs."; exit "$result" ;;
esac
