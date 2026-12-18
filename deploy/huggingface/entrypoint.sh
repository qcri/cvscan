#!/bin/sh
# The API on loopback over a copy of the demo database in /tmp (a Space's filesystem may be
# read-only elsewhere, and SQLite wants to write its journal beside the file), then the web app on
# $PORT. Either one stopping stops the container, so the Space restarts it rather than half-serving.
set -eu
data="${TMPDIR:-/tmp}/cvscan"
mkdir -p "$data"
cp /app/demo.db "$data/cvscan.db"

cvscan serve --db "$data/cvscan.db" --host 127.0.0.1 --port 8000 &
api=$!
node /web/server.js &
web=$!

trap 'kill "$api" "$web" 2>/dev/null' INT TERM
# Whichever exits first ends the container.
while kill -0 "$api" 2>/dev/null && kill -0 "$web" 2>/dev/null; do sleep 2; done
kill "$api" "$web" 2>/dev/null || true
wait
exit 1
