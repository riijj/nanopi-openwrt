#!/usr/bin/env bash
set -euo pipefail
: "${GH_TOKEN:?GH_TOKEN is required}"
: "${RELEASE_TAG:?RELEASE_TAG is required}"
: "${RELEASE_TITLE:?RELEASE_TITLE is required}"
: "${ASSET_DIR:?ASSET_DIR is required}"
: "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}"
STAGING_DIR="$RUNNER_TEMP/release-$GITHUB_JOB"
mkdir -p "$STAGING_DIR"
while IFS= read -r -d '' asset; do
  if (( $(stat -c %s "$asset") > 1990000000 )); then
    split -b 1900M -d -a 3 "$asset" "$STAGING_DIR/$(basename "$asset").part-"
  else
    cp "$asset" "$STAGING_DIR/"
  fi
done < <(find "$ASSET_DIR" -maxdepth 1 -type f ! -name '*.log' -print0)
if ! find "$STAGING_DIR" -type f -print -quit | grep -q .; then
  echo "No release assets" >&2
  exit 1
fi
(cd "$STAGING_DIR" && find . -maxdepth 1 -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS)
NOTES="$RUNNER_TEMP/release-notes-$GITHUB_JOB.md"
if [[ -f "$ASSET_DIR/BUILD-SUMMARY.md" ]]; then
  cp "$ASSET_DIR/BUILD-SUMMARY.md" "$NOTES"
else
  printf '%s\n\nSource build: %s/actions/runs/%s\n' "$RELEASE_TITLE" "$GITHUB_SERVER_URL/$GITHUB_REPOSITORY" "$GITHUB_RUN_ID" > "$NOTES"
fi
printf '\nSplit archives: concatenate numbered parts in order before extracting.\n' >> "$NOTES"
if ! gh release view "$RELEASE_TAG" --repo "$GITHUB_REPOSITORY" >/dev/null 2>&1; then
  gh release create "$RELEASE_TAG" --repo "$GITHUB_REPOSITORY" --target "$GITHUB_SHA" \
    --title "$RELEASE_TITLE" --notes-file "$NOTES" --draft
fi
while IFS= read -r -d '' asset; do
  uploaded=false
  for attempt in 1 2 3; do
    echo "Uploading $(basename "$asset"), attempt $attempt"
    if timeout 15m gh release upload "$RELEASE_TAG" "$asset" --clobber --repo "$GITHUB_REPOSITORY"; then
      uploaded=true
      break
    fi
    sleep 10
  done
  [[ "$uploaded" == true ]] || exit 1
done < <(find "$STAGING_DIR" -maxdepth 1 -type f -print0 | sort -z)
gh release edit "$RELEASE_TAG" --repo "$GITHUB_REPOSITORY" --draft=false --latest=false \
  --title "$RELEASE_TITLE" --notes-file "$NOTES"
