# ASTRO-NEO pilot-night runbook

Machine for all commands: **threadripper**, user `athene`,
`cd ~/astro-neo-mvp` (repo checkout once GitHub push lands).

## Before dark (daytime)
1. `.venv/bin/python -m astro_neo plan` — ranked targets, Scout rates.
2. `.venv/bin/python -m astro_neo simulate` — mock session sanity.
3. `.venv/bin/python -m astro_neo status` — MCP/mount/camera read-only.
4. Bryan fills `~/.config/astro-neo/config.json` (mode 600):
   real `site_lat`, `site_lon`, `mcp_pin`. Verify eMMC free space,
   cooler at setpoint, mount parked/home, cables slack.

## Approval gates (all required for live)
- Bryan explicit go for the session + target.
- `--live --approved` flags (or `state/APPROVED` file Bryan creates).
- PIN present in local config; MCP `live_motion_enabled` enabled
  on-device only for the session, restored false after.

## Session
```
.venv/bin/python -m astro_neo run --dry-run --target <DESIG>
.venv/bin/python -m astro_neo run --live --approved --target <DESIG>
.venv/bin/python -m astro_neo ingest --list
.venv/bin/python -m astro_neo ingest <session> --dry-run
.venv/bin/python -m astro_neo ingest <session>
.venv/bin/python -m astro_neo reduce   # ASTAP solver status (available: true)
```

## Abort criteria (any one -> emergency stop, tracking off)
- Mount state stale/unreachable >30s, unexpected pier side/altitude,
  cable/snag risk, weather, cooler failure, sequence error,
  target uncertainty >2x FOV, Bryan says stop.
- Emergency stop: MCP `emergency_stop` tool (unauthenticated by design).

## After
- Verify frames in `/media/bryan/4TB/ASTRO/NEO/<date>/<target>/`,
  DATE-OBS/EXPTIME headers, count vs plan.
- Restore `live_motion_enabled=false`; remove `state/APPROVED`.
- No MPC submission without Bryan approval + observatory code;
  ADES drafts only (`astro_neo/ades.py`).
