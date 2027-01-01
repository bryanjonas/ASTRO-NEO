"""Ephemeris propagation: JPL Scout for NEOCP objects, Horizons for
numbered/designated objects. Both public, no API keys.

Scout eph rows are variant-orbit samples; we take the median RA/Dec and
the spread as a sky-plane uncertainty proxy. Rate units are arcsec/min,
PA is degrees east of north (Scout API v1.3 fields ra/dec/rate/pa/vmag).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
import statistics
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from .config import Config


class EphemerisCache:
    """Disk cache for Scout/Horizons results with TTL.

    Scout calls take ~26 s and sometimes time out; the hourly plan
    refresh re-asks for mostly the same designations and session date.
    Cache key: source + designation + session date (UTC). Successful
    results only; errors are never cached. Stats are per-process and
    reported in plan JSON.
    """

    def __init__(self, cfg: Config):
        self.enabled = cfg.ephemeris_cache_enabled
        self.ttl_s = cfg.ephemeris_cache_ttl_hours * 3600.0
        base = cfg.ephemeris_cache_dir or os.path.join(
            cfg.state_dir, "ephemeris-cache")
        self.dir = os.path.expanduser(base)
        self.hits = 0
        self.misses = 0
        self._lock = threading.Lock()

    def _path(self, source: str, designation: str, when: datetime) -> str:
        key = f"{source}|{designation}|{when:%Y-%m-%d}"
        digest = hashlib.sha256(key.encode()).hexdigest()[:24]
        safe = "".join(c if c.isalnum() else "_" for c in designation)
        return os.path.join(self.dir, f"{source}-{safe}-{digest}.json")

    def get(self, source: str, designation: str,
            when: datetime) -> dict | None:
        if not self.enabled:
            return None
        path = self._path(source, designation, when)
        try:
            with open(path) as fh:
                entry = json.load(fh)
            if time.time() - entry["fetched_unix"] > self.ttl_s:
                with self._lock:
                    self.misses += 1
                return None
            result = dict(entry["result"])
            result["cache"] = "hit"
            result["cache_age_s"] = round(time.time() - entry["fetched_unix"])
            with self._lock:
                self.hits += 1
            return result
        except (OSError, ValueError, KeyError):
            with self._lock:
                self.misses += 1
            return None

    def put(self, source: str, designation: str, when: datetime,
            result: dict | None) -> None:
        if not self.enabled or not result or "error" in result:
            return
        try:
            os.makedirs(self.dir, exist_ok=True)
            path = self._path(source, designation, when)
            tmp = path + f".tmp{os.getpid()}"
            with open(tmp, "w") as fh:
                json.dump({"fetched_unix": time.time(), "result": result}, fh)
            os.replace(tmp, path)
        except OSError:
            pass  # cache is best-effort; planning must not fail on it

    def stats(self) -> dict:
        return {"enabled": self.enabled, "ttl_hours": self.ttl_s / 3600.0,
                "dir": self.dir, "hits": self.hits, "misses": self.misses}


_CACHE: EphemerisCache | None = None
_CACHE_LOCK = threading.Lock()


def get_cache(cfg: Config) -> EphemerisCache:
    global _CACHE
    with _CACHE_LOCK:
        if _CACHE is None or _CACHE.dir != EphemerisCache(cfg).dir:
            _CACHE = EphemerisCache(cfg)
        return _CACHE


def cache_stats(cfg: Config) -> dict:
    return get_cache(cfg).stats()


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
    cache = get_cache(cfg)
    cached = cache.get("scout", designation, when)
    if cached is not None:
        return cached
    result = _scout_ephemeris_live(cfg, designation, when)
    cache.put("scout", designation, when, result)
    if result is not None and "error" not in result:
        result = {**result, "cache": "miss"}
    return result


def _scout_ephemeris_live(cfg: Config, designation: str, when: datetime) -> dict | None:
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
    cache = get_cache(cfg)
    cached = cache.get("horizons", designation, when)
    if cached is not None:
        return cached
    result = _horizons_ephemeris_live(cfg, designation, when)
    cache.put("horizons", designation, when, result)
    if result is not None and "error" not in result:
        result = {**result, "cache": "miss"}
    return result


def _horizons_ephemeris_live(cfg: Config, designation: str, when: datetime) -> dict | None:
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
