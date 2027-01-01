"""Mock ASIAir-MCP client for daytime simulated sessions.

Implements the McpClient surface in-memory: slew updates mount state,
sequence completes immediately with synthetic frame records. Used by
`astro-neo simulate` and tests; never touches hardware.
"""
from __future__ import annotations


class MockMcpClient:
    def __init__(self, pin: str = "mock"):
        self.pin = pin
        self.ra, self.dec = 0.0, 89.99
        self.tracking = False
        self.calls: list[str] = []
        self._seq_state = "idle"

    def health(self):
        self.calls.append("health")
        return {"ok": True, "mock": True, "live_motion_enabled": True}

    def mount_state(self):
        self.calls.append("mount_state")
        return {"ra_hours": self.ra, "dec_deg": self.dec,
                "tracking": self.tracking, "parked": self.dec > 89.9}

    def camera_state(self):
        self.calls.append("camera_state")
        return {"available": True, "sensor_temp_c": -20.0, "binning": 1,
                "focal_length_mm": 575, "focuser_position": 4042}

    def slew(self, ra_hours, dec_deg):
        self.calls.append("slew")
        self.ra, self.dec, self.tracking = ra_hours, dec_deg, True
        return {"slewed": True, "ra_hours": ra_hours, "dec_deg": dec_deg}

    def set_tracking(self, enabled):
        self.calls.append("set_tracking")
        self.tracking = enabled
        return {"tracking": enabled}

    def start_sequence(self, count, exposure_s, gain=200, binning=1,
                       dither_arcsec=10.0, session_name=""):
        self.calls.append("start_sequence")
        self._seq_state = "complete"
        return {"started": True, "session": f"mock_{session_name}",
                "smb_path": f"MCP-Captures/mock_{session_name}",
                "frames_planned": count}

    def sequence_status(self):
        self.calls.append("sequence_status")
        return {"state": self._seq_state, "frames_done": 3}

    def emergency_stop(self):
        self.calls.append("emergency_stop")
        self.tracking = False
        return {"stopped": True}
