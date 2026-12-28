#!/usr/bin/env bash
# Start the cvscan API for the end-to-end tests on a fresh database seeded from the synthetic
# samples. The sidecar backend reads the samples' pre-extracted .cv.json files, so no model is
# called and no key is needed; nothing here touches the network.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
port="${E2E_API_PORT:-18511}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

export CVSCAN_BACKEND=sidecar CVSCAN_ANALYSIS=0 CVSCAN_LOOKUP_H_INDEX=0 CVSCAN_API_TOKEN="${E2E_API_TOKEN:-}"
# The test suite's ranking table, so cards show world ranks. It names only test institutions.
export CVSCAN_RANKINGS="$repo/tests/data/university_ranks.tsv"
# Copies, so ingest never writes beside the checked-in samples.
cp -r "$repo/samples" "$work/samples"
cd "$repo"
uv run --quiet cvscan ingest "$work/samples" --backend sidecar --db "$work/e2e.db" >/dev/null
# One stored research dossier and virtual interview, which this environment cannot produce itself.
uv run --quiet python "$here/seed_investigations.py" "$work/e2e.db" "Chen Wei" >/dev/null
# One candidate carrying the integrity flags an attack CV earns; the samples themselves are honest.
uv run --quiet python "$here/seed_integrity.py" "$work/e2e.db" "Sara Lindqvist" >/dev/null
# And one whose PDF was too large to check for hidden text: a neutral note, not a warning. Left out
# when recording the README's pictures or demo, where an invented 250-page CV would only puzzle.
if [ -z "${README_IMAGES_DIR:-}" ] && [ -z "${DEMO_FRAMES_DIR:-}" ] && [ -z "${HIRING_MEDIA_DIR:-}" ]; then
  uv run --quiet python "$here/seed_integrity.py" "$work/e2e.db" "Marcus Bell" --not-checked >/dev/null
fi
# A fictional hiring team, which switches the install to accounts: only when recording the hiring
# pictures and demo (e2e/hiring-media.spec.ts), as the rest of the suite signs in with one password.
if [ -n "${HIRING_MEDIA_DIR:-}" ]; then
  uv run --quiet python "$here/seed_team.py" "$work/e2e.db" "${E2E_TEAM_PASSWORD:-sample-pass-123}" >/dev/null
fi
# The folder scan in the Library reads this; the samples are all it holds.
export CVSCAN_CV_ROOT="$work/samples"
exec uv run --quiet cvscan serve --db "$work/e2e.db" --port "$port"
