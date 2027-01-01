#!/usr/bin/env python3
"""ASTRO-NEO target selection v1: standalone, stdlib-only.

Fetches the live MPC NEOCP text feed, ranks candidates for a backyard
rig (ASIAIR Mini + AM3N, 574 mm, ASI585MC Pro), and emits JSON.

This is deliberately independent of the FastAPI/Postgres/NINA stack: the
computation side ranks targets; movement is the ASIAIR/MCP layer's job
(see bryanjonas/ASIAir-MCP). No hardware is touched here.

Site coordinates come from ASTRO_NEO_LAT / ASTRO_NEO_LON environment
variables; the defaults below are rounded example values, not a real
observing site. Set the env vars to your own site before relying on
alt/az or darkness windows.

Assumptions are explicit in the output JSON ("assumptions" block):
provisional limiting magnitude, horizon model, FOV, and the fact that
NEOCP RA/Dec are the feed epoch position, not a propagated ephemeris.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone

NEOCP_URL = "https://minorplanetcenter.net/iau/NEO/neocp.txt"

# Site / rig. Coordinates via env; defaults are rounded examples only.
SITE_LAT = float(os.environ.get("ASTRO_NEO_LAT", "38.68"))
SITE_LON = float(os.environ.get("ASTRO_NEO_LON", "-77.13"))
FOV_WIDTH_DEG = 1.11
FOV_HEIGHT_DEG = 0.63
IMAGE_SCALE_ARCSEC_PX = 1.04
LIMITING_MAG = 18.0  # measured-basis: G~17-17.5 nebula field 24x60s, pending dark-field pilot


@dataclass
class Candidate:
    designation: str
    mpc_score: int | None
    epoch_utc: str | None
    ra_hours: float
    dec_deg: float
    vmag: float | None
    status: str | None
    status_ut: str | None
    n_obs: int | None
    arc_days: float | None
    h_mag: float | None
    uncertainty_deg: float | None
    raw: str


LINE_RE = re.compile(
    r"^(?P<desig>\S+)\s+(?P<score>\d+)\s+"
    r"(?P<year>\d{4})\s+(?P<month>\d{2})\s+(?P<day>\d{1,2}(?:\.\d+)?)\s+"
    r"(?P<ra>\d+(?:\.\d+)?)\s+(?P<dec>[+-]?\d+(?:\.\d+)?)\s+"
    r"(?P<vmag>\d+(?:\.\d+)?)\s+"
    r"(?P<status>Added|Updated)\s+(?P<status_ut>.+?)\s+UT\s+"
    r"(?P<nobs>\d+)\s+(?P<arc>\d+(?:\.\d+)?)\s+"
    r"(?P<h>\d+(?:\.\d+)?)\s+(?P<unc>\d+(?:\.\d+)?)\s*$"
)


def parse_line(line: str) -> Candidate | None:
    m = LINE_RE.match(line.strip())
    if not m:
        return None
    g = m.groupdict()
    day = float(g["day"])
    epoch = datetime(int(g["year"]), int(g["month"]), int(day),
                     tzinfo=timezone.utc) + timedelta(days=day - int(day))
    return Candidate(
        designation=g["desig"],
        mpc_score=int(g["score"]),
        epoch_utc=epoch.strftime("%Y-%m-%dT%H:%M:%SZ"),
        ra_hours=float(g["ra"]),
        dec_deg=float(g["dec"]),
        vmag=float(g["vmag"]),
        status=g["status"],
        status_ut=g["status_ut"].strip() + " UT",
        n_obs=int(g["nobs"]),
        arc_days=float(g["arc"]),
        h_mag=float(g["h"]),
        uncertainty_deg=float(g["unc"]),
        raw=line.strip(),
    )


def parse_feed(text: str) -> list[Candidate]:
    out = []
    for line in text.splitlines():
        c = parse_line(line)
        if c:
            out.append(c)
    return out


def fetch_feed(url: str = NEOCP_URL, timeout: float = 30.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "ASTRO-NEO-target-selection/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


# --- astronomy (approx, stdlib) ---

def julian_date(dt: datetime) -> float:
    return dt.timestamp() / 86400.0 + 2440587.5


def lst_hours(dt: datetime, lon_deg: float) -> float:
    jd = julian_date(dt)
    t = (jd - 2451545.0) / 36525.0
    gmst = 280.46061837 + 360.98564736629 * (jd - 2451545.0) \
        + 0.000387933 * t * t - t ** 3 / 38710000.0
    return ((gmst + lon_deg) % 360.0) / 15.0


def alt_az(ra_hours: float, dec_deg: float, dt: datetime,
           lat: float = SITE_LAT, lon: float = SITE_LON) -> tuple[float, float]:
    ha = math.radians(((lst_hours(dt, lon) - ra_hours + 12) % 24 - 12) * 15.0)
    dec = math.radians(dec_deg)
    phi = math.radians(lat)
    alt = math.asin(math.sin(dec) * math.sin(phi)
                    + math.cos(dec) * math.cos(phi) * math.cos(ha))
    az = math.atan2(math.sin(ha),
                    math.cos(ha) * math.sin(phi) - math.tan(dec) * math.cos(phi))
    return math.degrees(alt), (math.degrees(az) + 180.0) % 360.0


def sun_alt_deg(dt: datetime, lat: float = SITE_LAT, lon: float = SITE_LON) -> float:
    """Low-precision solar position; good to ~0.1 deg, fine for darkness."""
    jd = julian_date(dt)
    n = jd - 2451545.0
    mean_lon = (280.460 + 0.9856474 * n) % 360.0
    anomaly = math.radians((357.528 + 0.9856003 * n) % 360.0)
    ecl_lon = math.radians((mean_lon + 1.915 * math.sin(anomaly)
                            + 0.020 * math.sin(2 * anomaly)) % 360.0)
    obliq = math.radians(23.439 - 0.0000004 * n)
    ra = math.degrees(math.atan2(math.cos(obliq) * math.sin(ecl_lon),
                                 math.cos(ecl_lon))) / 15.0 % 24.0
    dec = math.degrees(math.asin(math.sin(obliq) * math.sin(ecl_lon)))
    return alt_az(ra, dec, dt, lat, lon)[0]


def horizon_min_alt_deg(az_deg: float) -> float:
    """Bryan's backyard: usable N/NE/NW/overhead. South only high.

    Placeholder mask until a measured horizon profile exists.
    """
    if az_deg >= 315 or az_deg <= 45:      # NW-N-NE
        return 25.0
    if 45 < az_deg <= 90 or 270 <= az_deg < 315:  # E / W shoulders
        return 35.0
    return 60.0                            # S: overhead only


def darkness_window(now: datetime) -> tuple[datetime, datetime]:
    """Astronomical darkness (sun < -18) bracketing tonight, approx."""
    step = timedelta(minutes=5)
    start = now - timedelta(hours=12)
    dark = []
    t = start
    while t < now + timedelta(hours=24):
        if sun_alt_deg(t) < -18.0:
            dark.append(t)
        t += step
    if not dark:
        return now, now
    # contiguous block containing or next after `now`
    blocks: list[list[datetime]] = [[dark[0]]]
    for t in dark[1:]:
        if t - blocks[-1][-1] <= step * 1.5:
            blocks[-1].append(t)
        else:
            blocks.append([t])
    for b in blocks:
        if b[-1] >= now:
            return b[0], b[-1]
    return blocks[-1][0], blocks[-1][-1]


# --- scoring ---

def clamp(x: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, x))


def score_candidate(c: Candidate, now: datetime,
                    dark_start: datetime, dark_end: datetime) -> dict:
    alt_now, az_now = alt_az(c.ra_hours, c.dec_deg, now)

    # best window: scan darkness at 10-min steps, horizon-mask aware
    usable: list[tuple[datetime, float, float]] = []
    t = max(now, dark_start)
    while t <= dark_end:
        alt, az = alt_az(c.ra_hours, c.dec_deg, t)
        if alt >= horizon_min_alt_deg(az):
            usable.append((t, alt, az))
        t += timedelta(minutes=10)
    best = max(usable, key=lambda x: x[1]) if usable else None
    window_start = usable[0][0] if usable else None
    window_end = usable[-1][0] if usable else None
    usable_hours = len(usable) * 10.0 / 60.0
    hours_left = max(0.0, (window_end - now).total_seconds() / 3600.0) if window_end else 0.0

    epoch_age_h = None
    if c.epoch_utc:
        epoch = datetime.strptime(c.epoch_utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        epoch_age_h = (now - epoch).total_seconds() / 3600.0

    # components, each 0-100
    s_mpc = float(c.mpc_score if c.mpc_score is not None else 50)
    if c.vmag is None:
        s_mag = 30.0
    else:
        s_mag = clamp(100.0 - max(0.0, c.vmag - 17.5) * (100.0 / max(0.1, LIMITING_MAG - 17.5)))
    peak_alt = best[1] if best else alt_now
    s_alt = clamp((peak_alt - 20.0) * (100.0 / 55.0)) if usable else 0.0
    if c.uncertainty_deg is None:
        s_unc = 40.0
        unc_ratio = None
    else:
        unc_ratio = c.uncertainty_deg / FOV_HEIGHT_DEG
        s_unc = clamp(100.0 - unc_ratio * 55.0)
    if epoch_age_h is None:
        s_fresh = 40.0
    elif epoch_age_h < 12:
        s_fresh = 100.0
    elif epoch_age_h < 36:
        s_fresh = 100.0 - (epoch_age_h - 12) * (40.0 / 24.0)
    elif epoch_age_h < 96:
        s_fresh = 60.0 - (epoch_age_h - 36) * (40.0 / 60.0)
    else:
        s_fresh = max(0.0, 20.0 - (epoch_age_h - 96) * 0.05)
    s_time = clamp(hours_left * 20.0)  # 5h+ usable remaining = 100

    total = (0.15 * s_mpc + 0.20 * s_mag + 0.20 * s_alt
             + 0.20 * s_unc + 0.15 * s_fresh + 0.10 * s_time)

    reasons: list[str] = []
    go = True
    if c.vmag is not None and c.vmag > LIMITING_MAG:
        go = False
        reasons.append(f"V {c.vmag:.1f} beyond provisional limit {LIMITING_MAG}")
    if not usable:
        go = False
        reasons.append("never clears northern horizon mask in darkness tonight")
    if unc_ratio is not None and unc_ratio > 2.0:
        go = False
        reasons.append(f"uncertainty {c.uncertainty_deg:.2f} deg is {unc_ratio:.1f}x FOV height; mosaic/search needed")
    if go:
        reasons.append("within mag limit, clears horizon, uncertainty fits FOV")
    if epoch_age_h is not None and epoch_age_h > 48:
        reasons.append(f"epoch {epoch_age_h:.0f}h old; position may have moved, needs fresh ephemeris")
    if c.arc_days is not None and c.arc_days < 0.1:
        reasons.append(f"very short arc {c.arc_days:.2f}d; high follow-up value, high uncertainty growth")

    fmt = lambda d: d.strftime("%Y-%m-%dT%H:%M:%SZ") if d else None
    return {
        **asdict(c),
        "alt_now_deg": round(alt_now, 1),
        "az_now_deg": round(az_now, 1),
        "best_window": {
            "start_utc": fmt(window_start),
            "end_utc": fmt(window_end),
            "peak_alt_deg": round(best[1], 1) if best else None,
            "peak_az_deg": round(best[2], 1) if best else None,
            "peak_utc": fmt(best[0]) if best else None,
            "usable_hours": round(usable_hours, 2),
            "hours_remaining": round(hours_left, 2),
        },
        "epoch_age_hours": round(epoch_age_h, 1) if epoch_age_h is not None else None,
        "uncertainty_vs_fov_height": round(unc_ratio, 2) if unc_ratio is not None else None,
        "score": {
            "total": round(total, 1),
            "mpc": round(s_mpc, 1),
            "magnitude": round(s_mag, 1),
            "altitude_window": round(s_alt, 1),
            "uncertainty": round(s_unc, 1),
            "freshness": round(s_fresh, 1),
            "time_remaining": round(s_time, 1),
            "weights": {"mpc": 0.15, "magnitude": 0.20, "altitude_window": 0.20,
                        "uncertainty": 0.20, "freshness": 0.15, "time_remaining": 0.10},
        },
        "go": go,
        "reasons": reasons,
    }


def select(text: str, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    dark_start, dark_end = darkness_window(now)
    candidates = parse_feed(text)
    ranked = [score_candidate(c, now, dark_start, dark_end) for c in candidates]
    ranked.sort(key=lambda r: (r["go"], r["score"]["total"]), reverse=True)
    return {
        "generated_utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": NEOCP_URL,
        "site": {"lat": SITE_LAT, "lon": SITE_LON},
        "rig": {"focal_length_mm": 574, "camera": "ASI585MC Pro",
                "fov_deg": [FOV_WIDTH_DEG, FOV_HEIGHT_DEG],
                "image_scale_arcsec_px": IMAGE_SCALE_ARCSEC_PX},
        "darkness_utc": {
            "start": dark_start.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "end": dark_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
        "assumptions": [
            f"Provisional limiting magnitude {LIMITING_MAG} (not yet measured on this rig)",
            "Horizon mask placeholder: min alt 25 deg NW-N-NE, 35 deg E/W, 60 deg S",
            "RA/Dec are NEOCP feed epoch positions, not propagated ephemerides; "
            "alt/az and windows are therefore approximate for fast movers",
            "Uncertainty is the feed's sky-plane uncertainty in degrees vs FOV height",
            "Moon, weather, and motion rate not yet included",
        ],
        "candidate_count": len(ranked),
        "go_count": sum(1 for r in ranked if r["go"]),
        "targets": ranked,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--input", help="read NEOCP text from file instead of live feed")
    ap.add_argument("--output", help="write JSON here (default stdout)")
    ap.add_argument("--now", help="ISO UTC timestamp override, e.g. 2027-01-01T04:30:00Z")
    args = ap.parse_args(argv)
    text = open(args.input).read() if args.input else fetch_feed()
    now = None
    if args.now:
        now = datetime.strptime(args.now, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    result = select(text, now)
    payload = json.dumps(result, indent=2)
    if args.output:
        with open(args.output, "w") as f:
            f.write(payload + "\n")
        print(f"{result['candidate_count']} candidates, {result['go_count']} GO -> {args.output}",
              file=sys.stderr)
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
