#!/usr/bin/env bash
# Records the README's hiring pictures (docs/images/{case,evaluate,reveal,people}.png) and demo
# (docs/images/hiring.gif): builds the app, runs e2e/hiring-media.spec.ts against the e2e stack with a
# fictional team (e2e/seed_team.py) over the synthetic samples -- no model, no web -- then reduces the
# pictures to a 256-colour palette and turns the frames into a GIF. All five are made in a temporary
# folder and copied into docs/images only when every one is ready. Usage: npm run hiring-media
set -euo pipefail
cd "$(dirname "$0")/.."

out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
npm run build
HIRING_MEDIA_DIR="$out" npx playwright test hiring-media --reporter=line
mkdir "$out/final"
uv run --project .. python - "$out/images" "$out/final" <<'PY'
import sys
from pathlib import Path

from PIL import Image

names = ["case", "evaluate", "reveal", "people"]
for name in names:
    raw = Path(sys.argv[1]) / f"{name}.png"
    Image.open(raw).convert("RGB").quantize(256, method=Image.Quantize.MEDIANCUT).save(
        Path(sys.argv[2]) / raw.name, optimize=True
    )
PY
uv run --project .. python scripts/demo-gif.py "$out/frames" "$out/final/hiring.gif"
cp "$out"/final/* ../docs/images/
ls -l ../docs/images/{case,evaluate,reveal,people}.png ../docs/images/hiring.gif
