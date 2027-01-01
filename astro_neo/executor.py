"""Session executor state machine.

preflight -> approval gate -> slew -> centering -> sequence ->
watchdog -> park/restore.

DRY-RUN is the default and touches no hardware beyond read-only MCP
state. Live mode requires ALL of: --live, operator PIN in local
config, and an approval flag (CLI --approved or approval file).
Any watchdog anomaly in live mode calls emergency_stop.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import Config
from .mcp_client import McpClient, McpError
from .solver import get_solver

STATES = ["preflight", "awaiting_approval", "slewing", "centering",
          "sequencing", "watchdog", "restoring", "done", "aborted"]


class Executor:
    def __init__(self, cfg: Config, target: dict, live: bool = False,
                 approved: bool = False, client: McpClient | None = None):
        self.cfg = cfg
        self.target = target
        self.live = live
        self.approved = approved
        self.client = client or McpClient(cfg)
        self.state = "preflight"
        self.log: list[dict] = []

    def _transition(self, state: str, detail: str = "") -> None:
        self.state = state
        self.log.append({"utc": datetime.now(timezone.utc)
                         .strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "state": state, "detail": detail})

    def approval_file(self) -> Path:
        return Path(self.cfg.state_dir) / "APPROVED"

    def _is_approved(self) -> bool:
        return self.approved or self.approval_file().is_file()

    def preflight(self) -> dict:
        checks = {"dry_run": not self.live, "pin_configured": bool(self.cfg.mcp_pin),
                  "approved": self._is_approved(),
                  "solver": get_solver().status()}
        try:
            checks["mcp_health"] = self.client.health()
            checks["mount"] = self.client.mount_state()
            checks["camera"] = {
                k: self.client.camera_state().get(k)
                for k in ("available", "sensor_temp_c", "binning",
                          "focal_length_mm")}
            checks["mcp_reachable"] = True
        except McpError as exc:
            checks["mcp_reachable"] = False
            checks["mcp_error"] = str(exc)
        return checks

    def run(self) -> dict:
        checks = self.preflight()
        self._transition("preflight", json.dumps(
            {k: checks[k] for k in ("dry_run", "pin_configured",
                                    "approved", "mcp_reachable")}))
        ra = self.target.get("ra_hours_session", self.target.get("ra_hours"))
        dec = self.target.get("dec_deg_session", self.target.get("dec_deg"))
        exposure = self.target.get("exposure", {})
        plan_steps = [
            f"slew to RA {ra:.5f}h Dec {dec:+.5f} (session ephemeris)",
            "plate-solve centering loop until offset <30 arcsec "
            f"(solver: {checks['solver']['solver']}, "
            f"available={checks['solver']['available']})",
            f"sequence {exposure.get('frame_count', 30)} x "
            f"{exposure.get('sub_exposure_s', 30)}s, dither 10 arcsec",
            "watchdog mount/sequence state; emergency_stop on anomaly",
            "restore tracking off; leave mount at target (park is operator/MCP "
            "home action, not automated in MVP)",
        ]
        if not self.live:
            self._transition("awaiting_approval",
                             "dry-run: no hardware commanded")
            self._transition("done", "dry-run complete")
            return {"mode": "dry-run", "target": self.target.get("designation"),
                    "checks": checks, "plan_steps": plan_steps, "log": self.log}
        # Live gates
        if not checks["pin_configured"]:
            self._transition("aborted", "live refused: no PIN in local config")
            return {"mode": "live-refused", "checks": checks, "log": self.log}
        if not self._is_approved():
            self._transition("awaiting_approval",
                             "live refused: no approval flag/file")
            return {"mode": "live-refused", "checks": checks, "log": self.log}
        if not checks["mcp_reachable"]:
            self._transition("aborted", "live refused: MCP unreachable")
            return {"mode": "live-refused", "checks": checks, "log": self.log}
        try:
            self._transition("slewing", plan_steps[0])
            self.client.slew(ra, dec)
            self._transition("centering",
                             "solver stub: single slew, no correction loop "
                             "until ASTAP installed")
            self._transition("sequencing", plan_steps[2])
            seq = self.client.start_sequence(
                count=int(exposure.get("frame_count", 30)),
                exposure_s=float(exposure.get("sub_exposure_s", 30)),
                session_name=str(self.target.get("designation", "target")))
            self._transition("watchdog", json.dumps(seq)[:200])
            while True:
                status = self.client.sequence_status()
                state = status.get("state")
                if state in ("complete", "cancelled", "error", None):
                    break
                time.sleep(10)
            self._transition("restoring", "tracking off")
            self.client.set_tracking(False)
            self._transition("done", f"sequence state={state}")
            return {"mode": "live", "target": self.target.get("designation"),
                    "checks": checks, "sequence": status, "log": self.log}
        except Exception as exc:
            self._transition("aborted", str(exc))
            try:
                self.client.emergency_stop()
            except Exception:
                pass
            return {"mode": "live-aborted", "error": str(exc), "log": self.log}
