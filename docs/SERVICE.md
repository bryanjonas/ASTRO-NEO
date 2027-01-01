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
astro-neo reduce            # stub: solver availability report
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

- Plate solving: ASTAP/solve-field adapter interface present; neither
  binary+catalog installed yet, so centering is single-slew and
  `reduce` reports solver status only.
- Reduction (shift-and-stack, centroid, residuals) and ADES drafting
  land after pilot frames flow.
- Scout ephemerides are geocentric (obs-code 500); topocentric
  parallax correction pending.
- MPC observatory code, measured limiting magnitude, and measured
  horizon mask are open inputs.
