"""Ephemeris propagation: JPL Scout for NEOCP objects, Horizons for
numbered/designated objects. Both public, no API keys.

Scout eph rows are variant-orbit samples; we take the median RA/Dec and
the spread as a sky-plane uncertainty proxy. Rate units are arcsec/min,
PA is degrees east of north (Scout API v1.3 fields ra/dec/rate/pa/vmag).
"""
from __future__ import annotations

import json
import math
import statistics
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from .config import Config


def _get_json(url: str, timeout: float = 30.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "ASTRO-NEO/0.2"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def parse_scout(payload: dict, when: datetime) -> dict | None:
    """Median ephemeris from a Scout response. Pure function for tests."""
    eph = payload.get("eph") or []
    rows: list[list] = []
    for entry in eph:
        rows.extend(entry.get("data") or [])
    if not rows:
        obj = payload.get("object") or {}
        if obj.get("rate") is None:
            return None
        return {"source": "scout-object", "rate_arcsec_min": float(obj["rate"]),
                "vmag": float(obj["Vmag"]) if obj.get("Vmag") else None,
                "uncertainty_deg": float(obj["unc"]) if obj.get("unc") else None}
    ras = [float(r[0]) for r in rows]
    decs = [float(r[1]) for r in rows]
    rates = [float(r[2]) for r in rows]
    pas = [float(r[3]) for r in rows]
    vmags = [float(r[4]) for r in rows]
    ra_med, dec_med = statistics.median(ras), statistics.median(decs)
    # spread of variants around median, degrees (RA scaled by cos dec)
    seps = [math.hypot((ra - ra_med) * math.cos(math.radians(dec_med)),
                       dec - dec_med) for ra, dec in zip(ras, decs)]
    seps.sort()
    unc = seps[int(0.9 * (len(seps) - 1))] if seps else None
    return {
        "source": "scout",
        "epoch_utc": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "ra_deg": ra_med, "ra_hours": ra_med / 15.0, "dec_deg": dec_med,
        "rate_arcsec_min": statistics.median(rates),
        "pa_deg": statistics.median(pas),
        "vmag": statistics.median(vmags),
        "uncertainty_deg": unc,
        "variant_count": len(rows),
    }


def scout_ephemeris(cfg: Config, designation: str, when: datetime) -> dict | None:
    start = when.astimezone(timezone.utc)
    stop = start + timedelta(days=1)
    params = {
        "tdes": designation,
        # Scout rejects datetime eph-start; date-only window bracketing
        # session time (median variant position, approx epoch = start).
        "eph-start": start.strftime("%Y-%m-%d"),
        "eph-stop": stop.strftime("%Y-%m-%d"),
        "eph-step": "6h",
        "obs-code": "500",  # geocentric; topocentric parallax noted in plan
    }
    url = cfg.scout_url + "?" + urllib.parse.urlencode(params)
    try:
        return parse_scout(_get_json(url, timeout=90.0), when)
    except Exception as exc:  # network/API failure must not kill planning
        return {"source": "scout", "error": str(exc)}


def parse_horizons_table(text: str) -> list[dict]:
    """Parse Horizons observer table rows between $$SOE/$$EOE.

    Requested quantities 1,9,20,23,24 with CSV format:
    date, RA, Dec, APmag, dRA*cosD, dDec, rate, PA ... column layout
    varies; we parse defensively by position of known fields.
    """
    rows = []
    in_table = False
    for line in text.splitlines():
        if "$$SOE" in line:
            in_table = True
            continue
        if "$$EOE" in line:
            break
        if not in_table or "," not in line:
            continue
        parts = [p.strip() for p in line.split(",")]
        # CSV observer: Date, , RA(hms), Dec(dms), APmag, S-brt, dRA, dDec, ...
        try:
            ra_hms = parts[2].split()
            dec_dms = parts[3].split()
            ra_h = (float(ra_hms[0]) + float(ra_hms[1]) / 60
                    + float(ra_hms[2]) / 3600)
            sign = -1 if dec_dms[0].startswith("-") else 1
            dec = sign * (abs(float(dec_dms[0])) + float(dec_dms[1]) / 60
                          + float(dec_dms[2]) / 3600)
            row = {"date_ut": parts[0], "ra_hours": ra_h, "dec_deg": dec}
            if len(parts) > 4 and parts[4]:
                row["vmag"] = float(parts[4])
            if len(parts) > 7 and parts[6] and parts[7]:
                dra, ddec = float(parts[6]), float(parts[7])  # arcsec/hr
                row["rate_arcsec_min"] = math.hypot(dra, ddec) / 60.0
                row["pa_deg"] = math.degrees(math.atan2(dra, ddec)) % 360.0
            rows.append(row)
        except (IndexError, ValueError):
            continue
    return rows


def horizons_ephemeris(cfg: Config, designation: str, when: datetime) -> dict | None:
    start = when.astimezone(timezone.utc)
    params = {
        "format": "json",
        "COMMAND": f"'{designation}'",
        "OBJ_DATA": "NO", "MAKE_EPHEM": "YES", "EPHEM_TYPE": "OBSERVER",
        "CENTER": "'coord@399'",
        "SITE_COORD": f"'{cfg.site_lon},{cfg.site_lat},{cfg.site_elev_m/1000:.3f}'",
        "START_TIME": f"'{start.strftime('%Y-%m-%d %H:%M')}'",
        "STOP_TIME": f"'{(start + timedelta(hours=1)).strftime('%Y-%m-%d %H:%M')}'",
        "STEP_SIZE": "'1h'", "QUANTITIES": "'1,9,20'", "CSV_FORMAT": "YES",
    }
    url = cfg.horizons_url + "?" + urllib.parse.urlencode(params)
    try:
        payload = _get_json(url, timeout=60.0)
        rows = parse_horizons_table(payload.get("result", ""))
        if not rows:
            return {"source": "horizons", "error": "no ephemeris rows parsed"}
        row = rows[0]
        return {"source": "horizons", "epoch_utc": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                **row}
    except Exception as exc:
        return {"source": "horizons", "error": str(exc)}
