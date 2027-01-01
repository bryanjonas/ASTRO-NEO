#!/usr/bin/env bash
# Pull plan/status JSON from threadripper for the Muse ASTRO-NEO Space.
# Run from the Muse workspace host; hourly script-first cadence.
set -euo pipefail
DEST="${1:-$HOME/workspace/astro-neo-feed}"
mkdir -p "$DEST"
for f in plan.json status.json; do
  ~/workspace/tailscale-ssh/threadripper-ssh "cat ~/astro-neo-mvp/state/$f" > "$DEST/$f" || echo "warn: $f pull failed" >&2
done
echo "feed synced to $DEST"
