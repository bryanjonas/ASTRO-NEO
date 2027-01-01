"""Configuration for the ASTRO-NEO threadripper service.

Precedence: environment variables > JSON config file > defaults.
Secrets (MCP operator PIN) are read ONLY from the local config file
(mode 600 on the deployment host) or ASTRO_NEO_MCP_PIN env var.
Never commit a filled-in config; see config.example.json.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CONFIG_PATHS = [
    os.environ.get("ASTRO_NEO_CONFIG", ""),
    str(Path.home() / ".config" / "astro-neo" / "config.json"),
    str(Path.home() / "astro-neo" / "config.json"),
]


@dataclass
class Config:
    # Site: rounded example defaults; set real values in local config/env.
    site_lat: float = 38.68
    site_lon: float = -77.13
    site_elev_m: float = 100.0
    # Rig (CarbonStar 150 + ASI585MC Pro primary)
    focal_length_mm: float = 574.0
    fov_width_deg: float = 1.11
    fov_height_deg: float = 0.63
    image_scale_arcsec_px: float = 1.04
    # Measured-basis limit: reduction prototype reached G~17-17.5 in a
    # nebula field (24x60s shift-stack); 18.0 pending dark-field pilot.
    # Config key: mag_limit (alias limiting_mag kept for compatibility).
    limiting_mag: float = 18.0
    # Measured horizon mask (numeric az/alt JSON or CSV; no imagery).
    # Empty = sector placeholder below. Env: ASTRO_NEO_HORIZON_MASK.
    horizon_mask_file: str = ""
    # Horizon mask placeholder: min alt by azimuth sector
    horizon_north_deg: float = 25.0   # NW-N-NE (315-45)
    horizon_shoulder_deg: float = 35.0  # E/W shoulders
    horizon_south_deg: float = 60.0
    # MCP (ASIAir-MCP standalone server on the Mini)
    mcp_url: str = "http://asiair.local:8765/mcp"
    mcp_pin: str = ""  # local config only; empty = live motion impossible
    # Frame ingest
    smb_host: str = "asiair.local"
    smb_share: str = "EMMC Images"
    capture_dir: str = "MCP-Captures"
    data_dir: str = "/media/bryan/4TB/ASTRO/NEO"
    state_dir: str = str(Path.home() / "astro-neo" / "state")
    # Feeds (public, no API keys)
    neocp_url: str = "https://minorplanetcenter.net/iau/NEO/neocp.txt"
    scout_url: str = "https://ssd-api.jpl.nasa.gov/scout.api"
    horizons_url: str = "https://ssd.jpl.nasa.gov/api/horizons.api"
    ephemeris_top_n: int = 10
    # Ephemeris disk cache (Scout is ~26 s/call; cache makes hourly
    # plan refreshes cheap and resilient to API timeouts)
    ephemeris_cache_enabled: bool = True
    ephemeris_cache_ttl_hours: float = 6.0
    ephemeris_cache_dir: str = ""  # empty = <state_dir>/ephemeris-cache
    # Plate solver (ASTAP CLI + D05 catalog, user-level install)
    astap_binary: str = "~/.local/astap/astap_cli"
    astap_catalog_dir: str = "~/.local/astap/d05-extract/opt/astap"
    astap_catalog_name: str = "d05"
    solver_fov_height_deg: float = 0.624
    solver_timeout_s: float = 120.0
    centering_tolerance_arcsec: float = 30.0
    centering_max_iterations: int = 3
    config_path: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def mag_limit(self) -> float:
        return self.limiting_mag

    @mag_limit.setter
    def mag_limit(self, value: float) -> None:
        self.limiting_mag = float(value)

    _horizon_mask: list | None = field(default=None, repr=False, compare=False)

    def _load_horizon_mask(self) -> list:
        if self._horizon_mask is not None:
            return self._horizon_mask
        rows = []
        if self.horizon_mask_file:
            path = Path(self.horizon_mask_file).expanduser()
            if path.is_file():
                if path.suffix.lower() == ".csv":
                    import csv as _csv
                    with path.open(newline="") as fh:
                        for r in _csv.DictReader(fh):
                            rows.append((float(r["azimuth_deg"]) % 360.0,
                                         float(r["min_altitude_deg"])))
                else:
                    data = json.loads(path.read_text())
                    entries = data["mask"] if isinstance(data, dict) else data
                    for r in entries:
                        rows.append((float(r["azimuth_deg"]) % 360.0,
                                     float(r["min_altitude_deg"])))
                rows.sort()
        self._horizon_mask = rows
        return rows

    def horizon_min_alt(self, az_deg: float) -> float:
        az_deg %= 360.0
        mask = self._load_horizon_mask()
        if mask:
            # linear interpolation, wrapping at 360
            for i, (az0, alt0) in enumerate(mask):
                az1, alt1 = mask[(i + 1) % len(mask)]
                span = (az1 - az0) % 360.0 or 360.0
                if (az_deg - az0) % 360.0 <= span:
                    frac = ((az_deg - az0) % 360.0) / span
                    return alt0 + frac * (alt1 - alt0)
            return mask[0][1]
        if az_deg >= 315 or az_deg <= 45:
            return self.horizon_north_deg
        if 45 < az_deg <= 90 or 270 <= az_deg < 315:
            return self.horizon_shoulder_deg
        return self.horizon_south_deg


_ENV_MAP = {
    "ASTRO_NEO_LAT": ("site_lat", float),
    "ASTRO_NEO_LON": ("site_lon", float),
    "ASTRO_NEO_MCP_URL": ("mcp_url", str),
    "ASTRO_NEO_MCP_PIN": ("mcp_pin", str),
    "ASTRO_NEO_SMB_HOST": ("smb_host", str),
    "ASTRO_NEO_CAPTURE_DIR": ("capture_dir", str),
    "ASTRO_NEO_DATA_DIR": ("data_dir", str),
    "ASTRO_NEO_STATE_DIR": ("state_dir", str),
    "ASTRO_NEO_LIMITING_MAG": ("limiting_mag", float),
    "ASTRO_NEO_MAG_LIMIT": ("limiting_mag", float),
    "ASTRO_NEO_ASTAP_BINARY": ("astap_binary", str),
    "ASTRO_NEO_ASTAP_CATALOG_DIR": ("astap_catalog_dir", str),
    "ASTRO_NEO_ASTAP_CATALOG": ("astap_catalog_name", str),
    "ASTRO_NEO_EPHEMERIS_CACHE_TTL_H": ("ephemeris_cache_ttl_hours", float),
    "ASTRO_NEO_HORIZON_MASK": ("horizon_mask_file", str),
}


def load_config(path: str | None = None) -> Config:
    cfg = Config()
    candidates = [path] if path else [p for p in DEFAULT_CONFIG_PATHS if p]
    for cand in candidates:
        if cand and Path(cand).is_file():
            data = json.loads(Path(cand).read_text())
            for key, value in data.items():
                if key == "mag_limit":
                    cfg.limiting_mag = float(value)
                elif hasattr(cfg, key):
                    setattr(cfg, key, value)
                else:
                    cfg.extra[key] = value
            cfg.config_path = cand
            break
    for env, (attr, conv) in _ENV_MAP.items():
        if os.environ.get(env):
            setattr(cfg, attr, conv(os.environ[env]))
    return cfg


def public_dict(cfg: Config) -> dict:
    """Config summary safe to publish in JSON state (no PIN, rounded site)."""
    return {
        "site_lat_rounded": round(cfg.site_lat, 2),
        "site_lon_rounded": round(cfg.site_lon, 2),
        "focal_length_mm": cfg.focal_length_mm,
        "fov_deg": [cfg.fov_width_deg, cfg.fov_height_deg],
        "image_scale_arcsec_px": cfg.image_scale_arcsec_px,
        "limiting_mag": cfg.limiting_mag, "mag_limit": cfg.limiting_mag,
        "capture_dir": cfg.capture_dir,
        "mcp_pin_configured": bool(cfg.mcp_pin),
        "config_path": cfg.config_path or None,
        "ephemeris_cache_ttl_hours": cfg.ephemeris_cache_ttl_hours,
        "horizon_mask_file": cfg.horizon_mask_file or None,
        "horizon_mask_points": len(cfg._load_horizon_mask()),
        "astap_catalog": cfg.astap_catalog_name,
    }
