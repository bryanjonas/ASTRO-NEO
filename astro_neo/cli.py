"""ASTRO-NEO service CLI: plan | status | run | ingest | reduce.

JSON state snapshots land in state_dir (plan.json, status.json) for the
Muse dashboard Space hourly pull. See docs/SERVICE.md.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import ingest as ingest_mod
from . import targets
from .config import Config, load_config, public_dict
from .executor import Executor
from .mcp_client import McpClient, McpError
from .solver import solver_status


def _write_state(cfg: Config, name: str, payload: dict) -> Path:
    state = Path(cfg.state_dir)
    state.mkdir(parents=True, exist_ok=True)
    path = state / name
    path.write_text(json.dumps(payload, indent=2) + "\n")
    return path


def cmd_plan(cfg: Config, args) -> int:
    result = targets.plan(cfg, with_ephemeris=not args.no_ephemeris)
    path = _write_state(cfg, "plan.json", result)
    top = result["targets"][:5]
    print(f"{result['candidate_count']} candidates, {result['go_count']} GO "
          f"-> {path}")
    for t in top:
        eph = t.get("ephemeris") or {}
        print(f"  {t['designation']}: score {t['score']['total']} "
              f"{'GO' if t['go'] else 'NO-GO'} V{t['vmag_session']} "
              f"rate={eph.get('rate_arcsec_min')} arcsec/min "
              f"src={t['position_source']} "
              f"exp={t['exposure']['frame_count']}x"
              f"{t['exposure']['sub_exposure_s']}s")
    if args.json:
        print(json.dumps(result, indent=2))
    return 0


def cmd_status(cfg: Config, args) -> int:
    client = McpClient(cfg)
    status = {"schema": "astro-neo/status/v1",
              "generated_utc": datetime.now(timezone.utc)
              .strftime("%Y-%m-%dT%H:%M:%SZ"),
              "config": public_dict(cfg), "solver": solver_status(cfg)}
    try:
        status["mcp_health"] = client.health()
        status["mount"] = client.mount_state()
        cam = client.camera_state()
        status["camera"] = {k: cam.get(k) for k in
                            ("available", "sensor_temp_c", "binning",
                             "focal_length_mm", "focuser_position")}
        status["mcp_reachable"] = True
    except McpError as exc:
        status["mcp_reachable"] = False
        status["mcp_error"] = str(exc)
    try:
        status["capture_sessions"] = ingest_mod.list_sessions(cfg)
    except Exception as exc:
        status["capture_sessions_error"] = str(exc)
    path = _write_state(cfg, "status.json", status)
    print(json.dumps(status, indent=2))
    print(f"-> {path}", file=sys.stderr)
    return 0 if status["mcp_reachable"] else 1


def cmd_run(cfg: Config, args) -> int:
    plan_path = Path(cfg.state_dir) / "plan.json"
    if not plan_path.is_file():
        print("no plan.json; run `astro-neo plan` first", file=sys.stderr)
        return 2
    plan = json.loads(plan_path.read_text())
    ranked = plan["targets"]
    if args.target:
        match = [t for t in ranked if t["designation"] == args.target]
        if not match:
            print(f"target {args.target} not in plan", file=sys.stderr)
            return 2
        target = match[0]
    else:
        go = [t for t in ranked if t["go"]]
        if not go:
            print("no GO targets in plan", file=sys.stderr)
            return 2
        target = go[0]
    executor = Executor(cfg, target, live=args.live, approved=args.approved)
    result = executor.run()
    _write_state(cfg, "last_run.json", result)
    print(json.dumps(result, indent=2))
    return 0 if result["mode"] in ("dry-run", "live") else 1


def cmd_ingest(cfg: Config, args) -> int:
    if args.list or not args.session:
        print(json.dumps(ingest_mod.list_sessions(cfg), indent=2))
        return 0
    result = ingest_mod.ingest_session(
        cfg, args.session, target=args.target,
        delete_after_verify=args.delete_after_verify, dry_run=args.dry_run)
    print(json.dumps(result, indent=2))
    return 0


def cmd_simulate(cfg: Config, args) -> int:
    """Full simulated session vs mock MCP: approval->slew->sequence->restore."""
    from .mock_mcp import MockMcpClient
    plan_path = Path(cfg.state_dir) / "plan.json"
    target = {"designation": "SIM-TARGET", "ra_hours_session": 5.85,
              "dec_deg_session": 57.4,
              "exposure": {"frame_count": 40, "sub_exposure_s": 10}}
    if plan_path.is_file():
        ranked = json.loads(plan_path.read_text())["targets"]
        go = [t for t in ranked if t["go"]]
        if go:
            target = go[0]
    sim_cfg = Config(**{**cfg.__dict__, "mcp_pin": "mock-pin"})
    mock = MockMcpClient()
    result = Executor(sim_cfg, target, live=True, approved=True,
                      client=mock).run()
    result["mock_calls"] = mock.calls
    result["final_mount"] = mock.mount_state()
    _write_state(cfg, "last_simulation.json", result)
    print(json.dumps(result, indent=2))
    return 0 if result["mode"] == "live" else 1


def cmd_reduce(cfg: Config, args) -> int:
    result = {"schema": "astro-neo/reduce/v1", "status": "stub",
              "solver": solver_status(cfg),
              "detail": "Reduction (solve/shift-stack/centroid/residuals/ADES) "
                        "lands after pilot frames flow; solver availability "
                        "reported above."}
    print(json.dumps(result, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="astro-neo", description=__doc__)
    ap.add_argument("--config", help="config JSON path")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("plan"); p.add_argument("--no-ephemeris", action="store_true")
    p.add_argument("--json", action="store_true"); p.set_defaults(fn=cmd_plan)
    p = sub.add_parser("status"); p.set_defaults(fn=cmd_status)
    p = sub.add_parser("run")
    p.add_argument("--target"); p.add_argument("--dry-run", action="store_true",
                                              help="default; explicit no-op")
    p.add_argument("--live", action="store_true")
    p.add_argument("--approved", action="store_true")
    p.set_defaults(fn=cmd_run)
    p = sub.add_parser("ingest")
    p.add_argument("session", nargs="?"); p.add_argument("--list", action="store_true")
    p.add_argument("--target"); p.add_argument("--dry-run", action="store_true")
    p.add_argument("--delete-after-verify", action="store_true")
    p.set_defaults(fn=cmd_ingest)
    p = sub.add_parser("reduce"); p.set_defaults(fn=cmd_reduce)
    p = sub.add_parser("simulate"); p.set_defaults(fn=cmd_simulate)
    args = ap.parse_args(argv)
    cfg = load_config(args.config)
    return args.fn(cfg, args)


if __name__ == "__main__":
    raise SystemExit(main())
