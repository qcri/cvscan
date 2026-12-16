#!/usr/bin/env bash
# Records the README's demo GIF (docs/images/demo.gif) from the synthetic samples: builds the app,
# runs e2e/demo.spec.ts against the e2e stack (a temporary store ingested from samples/, no model,
# no web), which writes the screencast's frames, and turns them into a GIF (scripts/demo-gif.py,
# run in the repository's Python environment for Pillow and NumPy). Usage: npm run demo
set -euo pipefail
cd "$(dirname "$0")/.."

frames="$(mktemp -d)"
trap 'rm -rf "$frames"' EXIT
npm run build
DEMO_FRAMES_DIR="$frames" npx playwright test demo --reporter=line
uv run --project .. python scripts/demo-gif.py "$frames" ../docs/images/demo.gif
ls -l ../docs/images/demo.gif
