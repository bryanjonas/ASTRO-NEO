"""Client for the standalone ASIAir-MCP server (streamable HTTP, POST).

Read-only tools need no PIN. Guarded tools (slew/exposure/sequence)
require the operator PIN from local config; this client never logs it.
"""
from __future__ import annotations

import json
import urllib.request

from .config import Config


class McpError(RuntimeError):
    pass


class McpClient:
    def __init__(self, cfg: Config, timeout: float = 30.0):
        self.url = cfg.mcp_url
        self.pin = cfg.mcp_pin
        self.timeout = timeout
        self._id = 0

    def call(self, tool: str, arguments: dict | None = None) -> dict:
        self._id += 1
        body = {"jsonrpc": "2.0", "id": self._id, "method": "tools/call",
                "params": {"name": tool, "arguments": arguments or {}}}
        req = urllib.request.Request(
            self.url, data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json",
                     "Accept": "application/json, text/event-stream"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                payload = json.loads(r.read().decode("utf-8", "replace"))
        except Exception as exc:
            raise McpError(f"MCP {tool} unreachable: {exc}") from exc
        if "error" in payload:
            raise McpError(f"MCP {tool} error: {payload['error']}")
        result = payload.get("result", {})
        for item in result.get("content", []):
            if item.get("type") == "text":
                try:
                    return json.loads(item["text"])
                except json.JSONDecodeError:
                    return {"text": item["text"]}
        return result

    def _guarded(self, tool: str, arguments: dict) -> dict:
        if not self.pin:
            raise McpError(f"{tool} requires operator PIN in local config "
                           "(mcp_pin); refusing")
        return self.call(tool, {**arguments, "operator_pin": self.pin})

    # read-only
    def health(self): return self.call("get_health")
    def mount_state(self): return self.call("get_mount_state")
    def camera_state(self): return self.call("camera_state")
    def sequence_status(self): return self.call("get_sequence_status")

    # guarded / motion
    def slew(self, ra_hours: float, dec_deg: float):
        return self._guarded("slew_to_target",
                             {"ra_hours": ra_hours, "dec_deg": dec_deg})

    def set_tracking(self, enabled: bool):
        return self._guarded("set_tracking", {"enabled": enabled})

    def start_sequence(self, count: int, exposure_s: float, gain: int = 200,
                       binning: int = 1, dither_arcsec: float = 10.0,
                       session_name: str = ""):
        return self._guarded("start_sequence", {
            "count": count, "exposure_seconds": exposure_s, "gain": gain,
            "binning": binning, "dither_arcsec": dither_arcsec,
            "session_name": session_name})

    def emergency_stop(self):
        return self.call("emergency_stop")
