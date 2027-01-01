#!/usr/bin/env bash
# Run ON THREADRIPPER as athene. Idempotent.
set -euo pipefail
cd "$HOME/astro-neo"
python3 -m venv .venv
mkdir -p state logs "$HOME/.config/astro-neo"
if [ ! -f "$HOME/.config/astro-neo/config.json" ]; then
  cp config.example.json "$HOME/.config/astro-neo/config.json"
  chmod 600 "$HOME/.config/astro-neo/config.json"
  echo "Created config template: fill site_lat/site_lon/mcp_pin in ~/.config/astro-neo/config.json"
fi
mkdir -p "$HOME/.config/systemd/user"
cp deploy/astro-neo-plan.service deploy/astro-neo-plan.timer "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now astro-neo-plan.timer
echo "Installed. Timer: $(systemctl --user is-enabled astro-neo-plan.timer)"
