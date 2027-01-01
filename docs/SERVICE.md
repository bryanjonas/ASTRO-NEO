# ASTRO-NEO threadripper service (MVP)

Deterministic worker that replaces the MeLE: target planning, session
execution via the standalone ASIAir-MCP server, frame ingest, and
(later) reduction/reporting. Athene does judgment/review; this service
executes. Human approval is required before any live session and
before any MPC submission. The old FastAPI/Postgres/NINA stack in this
repo is dormant; the service is the stdlib-only `astro_neo/` package.

## Layout (threadripper)

- Code: `~/astro-neo/` (git checkout of this repo)
- Venv: `~/astro-neo/.venv` (stdlib only in MVP; no pip deps)
- Config: `~/.config/astro-neo/config.json` (mode 600; template
  `config.example.json` in repo root). Fill in real `site_lat`/
  `site_lon` and `mcp_pin` there — never in git, never in chat.
- State JSON: `~/astro-neo/state/{plan,status,last_run}.json`
- Frames: `/media/bryan/4TB/ASTRO/NEO/<date>/<target>/` (astro group)
- Logs: `~/astro-neo/logs/` + systemd journal (user units)

## CLI

```
astro-neo plan              # NEOCP + Scout ephemerides -> state/plan.json
astro-neo status            # MCP health/mount/camera + capture sessions
astro-neo run --dry-run     # executor dry-run for top GO target (default)
astro-neo run --live --approved --target GSRCWB
astro-neo ingest --list
astro-neo ingest <session> --dry-run
astro-neo ingest <session> [--delete-after-verify]
astro-neo reduce            # solver status (ASTAP) + reduction stub
```

Live mode requires ALL of: `--live`, `mcp_pin` in local config, and
approval (`--approved` or `~/astro-neo/state/APPROVED` file).

## Dashboard feed

`state/plan.json` schema `astro-neo/plan/v2` and `state/status.json`
schema `astro-neo/status/v1` are the feed for the Muse ASTRO-NEO
Space: an hourly script-first pull copies them off threadripper
(tailscale SSH) and refreshes the Space. The Space shows synced
snapshots; threadripper is source of truth. No separate web dashboard.

## Scheduling

systemd user timer `astro-neo-plan.timer` runs `astro-neo plan`
hourly (script-first; no agent wake unless results change materially).
Units in `deploy/`.

## Known stubs / next steps

- Plate solving: ASTAP CLI + D05 catalog wired in `astro_neo/solver.py`
  (config `astap_binary`/`astap_catalog_dir`/`astap_catalog_name`/
  `solver_fov_height_deg`, default ~/.local/astap + d05 + 0.624 deg).
  Proven 2027-01-01 on a real IC 405 frame: ~0.34 s hinted and blind,
  scale 1.041 arcsec/px, FOV 1.111x0.625 deg, full WCS incl. SIP terms.
  Executor centering loop (expose -> solve -> offset slew, <30 arcsec,
  max 3 iterations) uses it when a centering frame provider is wired;
  without one it reports honestly and does a single slew.
- Ephemeris cache: Scout/Horizons results cached on disk
  (`<state_dir>/ephemeris-cache`, TTL `ephemeris_cache_ttl_hours`,
  default 6 h; errors never cached). Plan JSON reports
  `ephemeris_cache` hits/misses; Scout is ~26 s/call uncached.
- Reduction (shift-and-stack, centroid, residuals) and ADES drafting
  land after pilot frames flow.
- Scout ephemerides are geocentric (obs-code 500); topocentric
  parallax correction pending.
- MPC observatory code, measured limiting magnitude, and measured
  horizon mask measured 2027-01-01 from backyard panoramas (numeric mask file local to deployment host, imagery not in repo); set horizon_mask_file in local config.
