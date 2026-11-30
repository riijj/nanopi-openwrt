#!/usr/bin/env bash
set -euo pipefail
REPO_DIR=$(cd -- "$(dirname -- "$0")/.." && pwd)
PLAN="$REPO_DIR/handoff/buildinfo/image-plan.json"
NAME=$(python3 -c 'import json,sys;p=json.load(open(sys.argv[1]));print(p["name"]+"-"+p["date"])' "$PLAN")
DATE=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["date"])' "$PLAN")
cd "$REPO_DIR/release"
find . -maxdepth 1 -name '*.log' -delete
python3 "$REPO_DIR/scripts/ci-image.py" verify-release --plan "$PLAN" --variant normal --output "$PWD"
cat > "$NAME-SOURCE.txt" <<EOF
Upstream: https://github.com/coolsnowwolf/lede
LEDE commit: $(cat "$REPO_DIR/handoff/buildinfo/lede.commit")
Seed: $(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["variant"])' "$PLAN")
Build date (Asia/Hong_Kong): $DATE
Slim includes matching optional IPKs at /local_feed.
Normal installs requested apps without Docker. Docker image adds Docker apps.
Software manifests remain in the build artifacts for package validation. VoCat itself is not installed.
EOF
TAG="$DATE"
ensure_release() {
  local tag="$1" title="$2" notes="$3"
  if ! gh release view "$tag" --repo "$GITHUB_REPOSITORY" >/dev/null 2>&1; then
    # Multiple devices can finish on the same date. A concurrent create is OK
    # only if the other job actually created this Release.
    gh release create "$tag" --repo "$GITHUB_REPOSITORY" --target "$GITHUB_SHA" \
      --title "$title" --notes "$notes" || \
      gh release view "$tag" --repo "$GITHUB_REPOSITORY" >/dev/null
  fi
}
NOTES="$REPO_DIR/firmware-release-notes.txt"
cat > "$NOTES" <<EOF
NanoPi firmware built from current coolsnowwolf/lede.

Three image variants (when enabled by the seed): slim, normal, and with-docker.
Software manifests are retained in build artifacts, not attached separately to this Release.
GitHub displays the uploaded asset SHA256 digest.
Slim embeds matching optional IPKs at /local_feed; normal installs selected apps; with-docker adds Docker.
Matching IPKs and build information are attached separately.
Standalone ImageBuilder: https://github.com/$GITHUB_REPOSITORY/releases/tag/ImageBuilder-$DATE

LEDE commit: $(cat "$REPO_DIR/handoff/buildinfo/lede.commit")
Build date (Asia/Hong_Kong): $DATE
EOF
ensure_release "$TAG" "$DATE 自动发布" 'NanoPi firmware built from current LEDE.'
gh release edit "$TAG" --repo "$GITHUB_REPOSITORY" --title "$DATE 自动发布" --notes-file "$NOTES" --latest
# Keep manifests available in build artifacts and for validation above.
# Only exclude the standalone manifest files from GitHub Release assets.
mapfile -d '' -t assets < <(find . -maxdepth 1 -type f ! -name '*.manifest' -print0)
gh release upload "$TAG" --repo "$GITHUB_REPOSITORY" --clobber "${assets[@]}"
mkdir -p "$REPO_DIR/builder-release"
cp "$REPO_DIR/handoff/builder/"*imagebuilder*.tar.xz "$REPO_DIR/builder-release/$NAME-imagebuilder.tar.xz"
cd "$REPO_DIR/builder-release"
TAG="ImageBuilder-$DATE"
ensure_release "$TAG" "ImageBuilder $DATE" 'Matching standalone ImageBuilder; firmware is in the date Release.'
gh release edit "$TAG" --repo "$GITHUB_REPOSITORY" --latest=false
gh release upload "$TAG" --repo "$GITHUB_REPOSITORY" --clobber ./*
