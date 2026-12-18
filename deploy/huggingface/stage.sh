#!/bin/sh
# Assemble the files a Hugging Face Space needs to build the demo, into an empty directory:
#
#   deploy/huggingface/stage.sh /path/to/space-dir
#
# Taken from the committed tree (git archive), so local edits and build output never leak into the
# Space. The Space's README.md is the card with its front matter; the image builds from it too.
set -eu
out="${1:?usage: stage.sh <empty directory>}"
mkdir -p "$out"
# Absolute before the cd below, so a relative path means where the caller ran this from.
out="$(cd "$out" && pwd)"
if [ -n "$(ls -A "$out")" ]; then
  echo "$out is not empty" >&2
  exit 1
fi
root="$(git rev-parse --show-toplevel)"
cd "$root"
git archive HEAD pyproject.toml uv.lock LICENSE NOTICE src samples web deploy/huggingface | tar -x -C "$out"
cp "$out/deploy/huggingface/Dockerfile" "$out/Dockerfile"
cp "$out/deploy/huggingface/space-README.md" "$out/README.md"
# The image's ignore file, for a build from this directory: no settings or secrets go in.
cp "$out/deploy/huggingface/Dockerfile.dockerignore" "$out/.dockerignore"
echo "Staged $(git rev-parse --short HEAD) in $out"
