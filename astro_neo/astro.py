"""Small stdlib astronomy helpers (alt/az, darkness, trailing)."""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone


def julian_date(dt: datetime) -> float:
    return dt.timestamp() / 86400.0 + 2440587.5


def lst_hours(dt: datetime, lon_deg: float) -> float:
    jd = julian_date(dt)
    t = (jd - 2451545.0) / 36525.0
    gmst = (280.46061837 + 360.98564736629 * (jd - 2451545.0)
            + 0.000387933 * t * t - t ** 3 / 38710000.0)
    return ((gmst + lon_deg) % 360.0) / 15.0


def alt_az(ra_hours: float, dec_deg: float, dt: datetime,
           lat: float, lon: float) -> tuple[float, float]:
    ha = math.radians(((lst_hours(dt, lon) - ra_hours + 12) % 24 - 12) * 15.0)
    dec, phi = math.radians(dec_deg), math.radians(lat)
    alt = math.asin(math.sin(dec) * math.sin(phi)
                    + math.cos(dec) * math.cos(phi) * math.cos(ha))
    az = math.atan2(math.sin(ha),
                    math.cos(ha) * math.sin(phi) - math.tan(dec) * math.cos(phi))
    return math.degrees(alt), (math.degrees(az) + 180.0) % 360.0


def sun_alt_deg(dt: datetime, lat: float, lon: float) -> float:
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


def darkness_window(now: datetime, lat: float, lon: float) -> tuple[datetime, datetime]:
    step = timedelta(minutes=5)
    dark, t = [], now - timedelta(hours=12)
    while t < now + timedelta(hours=24):
        if sun_alt_deg(t, lat, lon) < -18.0:
            dark.append(t)
        t += step
    if not dark:
        return now, now
    blocks = [[dark[0]]]
    for t in dark[1:]:
        if t - blocks[-1][-1] <= step * 1.5:
            blocks[-1].append(t)
        else:
            blocks.append([t])
    for b in blocks:
        if b[-1] >= now:
            return b[0], b[-1]
    return blocks[-1][0], blocks[-1][-1]


def exposure_recommendation(rate_arcsec_min: float | None, vmag: float | None,
                            image_scale: float = 1.04,
                            limiting_mag: float = 18.0) -> dict:
    """Trailing-limited sub-exposure + frame count guidance.

    Cap trail at ~2 px. Bright targets get shorter subs; faint targets
    need many subs for synthetic shift-and-stack regardless.
    """
    if rate_arcsec_min and rate_arcsec_min > 0:
        trail_cap_s = (2.0 * image_scale) / (rate_arcsec_min / 60.0)
    else:
        trail_cap_s = 60.0
    sub_s = max(5.0, min(60.0, trail_cap_s))
    # Round to a sane step
    for step in (5, 10, 15, 20, 30, 45, 60):
        if sub_s <= step:
            sub_s = float(step)
            break
    if vmag is None:
        count = 30
    elif vmag <= 18:
        count = 20
    elif vmag <= 19.5:
        count = 40
    elif vmag <= limiting_mag:
        count = 80
    else:
        count = 120
    return {
        "sub_exposure_s": sub_s,
        "frame_count": count,
        "trail_arcsec_per_sub": (round(rate_arcsec_min / 60.0 * sub_s, 2)
                                 if rate_arcsec_min else None),
        "basis": "trail capped ~2px; count by magnitude for shift-and-stack",
    }


def iso(dt: datetime | None) -> str | None:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if dt else None
