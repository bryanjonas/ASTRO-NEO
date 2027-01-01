"""Target engine v2: NEOCP feed + Scout-propagated ephemerides.

Reuses the v1 scoring weights; adds propagated position/rate at session
time for the top candidates, uncertainty-vs-FOV from Scout variant
spread, and trailing-aware exposure recommendations.
"""
from __future__ import annotations

import re
import sys
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import astro
from .config import Config, public_dict
from .ephemeris import cache_stats, scout_ephemeris

# Reuse the v1 parser (scripts/target_selection.py) when available.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
try:
    from target_selection import parse_feed  # type: ignore
except Exception:  # pragma: no cover - fallback minimal parser
    parse_feed = None  # type: ignore


@dataclass
class Candidate:
    designation: str
    mpc_score: int | None
    epoch_utc: str | None
    ra_hours: float
    dec_deg: float
    vmag: float | None
    status: str | None
    n_obs: int | None
    arc_days: float | None
    h_mag: float | None
    uncertainty_deg: float | None


_LINE_RE = re.compile(
    r"^(\S+)\s+(\d+)\s+(\d{4})\s+(\d{2})\s+(\d{1,2}(?:\.\d+)?)\s+"
    r"(\d+(?:\.\d+)?)\s+([+-]?\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s+"
    r"(Added|Updated)\s+.+?\s+UT\s+(\d+)\s+(\d+(?:\.\d+)?)\s+"
    r"(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)\s*$")


def parse_feed_fallback(text: str) -> list[Candidate]:
    out = []
    for line in text.splitlines():
        m = _LINE_RE.match(line.strip())
        if not m:
            continue
        g = m.groups()
        day = float(g[4])
        epoch = datetime(int(g[2]), int(g[3]), int(day), tzinfo=timezone.utc) \
            + timedelta(days=day - int(day))
        out.append(Candidate(g[0], int(g[1]), epoch.strftime("%Y-%m-%dT%H:%M:%SZ"),
                             float(g[5]), float(g[6]), float(g[7]), g[8],
                             int(g[9]), float(g[10]), float(g[11]), float(g[12])))
    return out


def fetch_candidates(cfg: Config, text: str | None = None) -> list[Candidate]:
    if text is None:
        req = urllib.request.Request(cfg.neocp_url,
                                     headers={"User-Agent": "ASTRO-NEO/0.2"})
        with urllib.request.urlopen(req, timeout=30) as r:
            text = r.read().decode("utf-8", "replace")
    if parse_feed is not None:
        return [Candidate(c.designation, c.mpc_score, c.epoch_utc, c.ra_hours,
                          c.dec_deg, c.vmag, c.status, c.n_obs, c.arc_days,
                          c.h_mag, c.uncertainty_deg) for c in parse_feed(text)]
    return parse_feed_fallback(text)


def _clamp(x: float) -> float:
    return max(0.0, min(100.0, x))


def score(cfg: Config, c: Candidate, now: datetime,
          dark_start: datetime, dark_end: datetime,
          ra_h: float, dec: float, unc_deg: float | None,
          vmag: float | None, rate_arcsec_min: float | None = None) -> dict:
    usable = []
    t = max(now, dark_start)
    while t <= dark_end:
        alt, az = astro.alt_az(ra_h, dec, t, cfg.site_lat, cfg.site_lon)
        if alt >= cfg.horizon_min_alt(az):
            usable.append((t, alt, az))
        t += timedelta(minutes=10)
    best = max(usable, key=lambda x: x[1]) if usable else None
    alt_now, az_now = astro.alt_az(ra_h, dec, now, cfg.site_lat, cfg.site_lon)
    epoch_age_h = None
    if c.epoch_utc:
        epoch = datetime.strptime(c.epoch_utc, "%Y-%m-%dT%H:%M:%SZ") \
            .replace(tzinfo=timezone.utc)
        epoch_age_h = (now - epoch).total_seconds() / 3600.0
    s_mpc = float(c.mpc_score if c.mpc_score is not None else 50)
    # Magnitude score: 100 at V<=16, falling to 0 at the measured-basis
    # limit (default 18.0); targets beyond the limit are NO-GO below.
    s_mag = 30.0 if vmag is None else _clamp(
        100 - max(0.0, vmag - 16.0) * 100 / max(0.1, cfg.limiting_mag - 16.0))
    s_alt = _clamp(((best[1] if best else alt_now) - 20) * 100 / 55) if usable else 0.0
    unc_ratio = unc_deg / cfg.fov_height_deg if unc_deg is not None else None
    import math as _m
    s_unc = 40.0 if unc_ratio is None else _clamp(100 * _m.exp(-1.2 * unc_ratio))
    if epoch_age_h is None:
        s_fresh = 40.0
    elif epoch_age_h < 12:
        s_fresh = 100.0
    elif epoch_age_h < 36:
        s_fresh = 100 - (epoch_age_h - 12) * 40 / 24
    elif epoch_age_h < 96:
        s_fresh = 60 - (epoch_age_h - 36) * 40 / 60
    else:
        s_fresh = max(0.0, 20 - (epoch_age_h - 96) * 0.05)
    hours_left = max(0.0, (usable[-1][0] - now).total_seconds() / 3600) if usable else 0.0
    s_time = _clamp(hours_left * 20)
    # Rate: sweet spot 0.5-10 arcsec/min (measurable motion, mild trailing);
    # very fast movers cost SNR per sub and leave the field quickly.
    if rate_arcsec_min is None:
        s_rate = 50.0
    elif rate_arcsec_min < 0.2:
        s_rate = 40.0
    elif rate_arcsec_min <= 10:
        s_rate = 100.0
    elif rate_arcsec_min <= 30:
        s_rate = 70.0
    elif rate_arcsec_min <= 60:
        s_rate = 40.0
    else:
        s_rate = 15.0
    total = (0.10 * s_mpc + 0.20 * s_mag + 0.20 * s_alt
             + 0.20 * s_unc + 0.10 * s_fresh + 0.10 * s_time
             + 0.10 * s_rate)
    reasons, go = [], True
    if vmag is not None and vmag > cfg.limiting_mag:
        go = False
        reasons.append(f"V {vmag:.1f} beyond mag limit {cfg.limiting_mag} "
                           "(measured-basis, pending dark-field pilot)")
    if not usable:
        go = False
        reasons.append("never clears horizon mask in darkness tonight")
    if unc_ratio is not None and unc_ratio > 2.0:
        go = False
        reasons.append(f"uncertainty {unc_deg:.2f} deg is {unc_ratio:.1f}x FOV height")
    if go:
        reasons.append("within mag limit, clears horizon, uncertainty fits FOV")
    return {
        "alt_now_deg": round(alt_now, 1), "az_now_deg": round(az_now, 1),
        "best_window": {
            "start_utc": astro.iso(usable[0][0]) if usable else None,
            "end_utc": astro.iso(usable[-1][0]) if usable else None,
            "peak_alt_deg": round(best[1], 1) if best else None,
            "peak_az_deg": round(best[2], 1) if best else None,
            "peak_utc": astro.iso(best[0]) if best else None,
            "usable_hours": round(len(usable) * 10 / 60, 2),
            "hours_remaining": round(hours_left, 2),
        },
        "epoch_age_hours": round(epoch_age_h, 1) if epoch_age_h is not None else None,
        "uncertainty_vs_fov_height": round(unc_ratio, 2) if unc_ratio is not None else None,
        "score": {"total": round(total, 1), "mpc": round(s_mpc, 1),
                  "magnitude": round(s_mag, 1), "altitude_window": round(s_alt, 1),
                  "uncertainty": round(s_unc, 1), "freshness": round(s_fresh, 1),
                  "rate": round(s_rate, 1),
                  "time_remaining": round(s_time, 1)},
        "go": go, "reasons": reasons,
    }


def plan(cfg: Config, now: datetime | None = None, feed_text: str | None = None,
         with_ephemeris: bool = True) -> dict:
    now = now or datetime.now(timezone.utc)
    dark_start, dark_end = astro.darkness_window(now, cfg.site_lat, cfg.site_lon)
    session_time = max(now, dark_start)
    candidates = fetch_candidates(cfg, feed_text)
    # First pass on feed positions to pick ephemeris candidates.
    prelim = []
    for c in candidates:
        s = score(cfg, c, now, dark_start, dark_end,
                  c.ra_hours, c.dec_deg, c.uncertainty_deg, c.vmag)
        prelim.append((s["score"]["total"], c))
    prelim.sort(key=lambda x: x[0], reverse=True)
    eph_for = {c.designation for _, c in prelim[:cfg.ephemeris_top_n]} \
        if with_ephemeris else set()
    from concurrent.futures import ThreadPoolExecutor
    eph_map = {}
    if eph_for:
        with ThreadPoolExecutor(max_workers=5) as pool:
            futs = {d: pool.submit(scout_ephemeris, cfg, d, session_time)
                    for d in eph_for}
            eph_map = {d: f.result() for d, f in futs.items()}
    ranked = []
    for _, c in prelim:
        ra_h, dec, unc, vmag, eph = c.ra_hours, c.dec_deg, c.uncertainty_deg, c.vmag, None
        if c.designation in eph_for:
            eph = eph_map.get(c.designation)
            if eph and "ra_hours" in eph:
                ra_h, dec = eph["ra_hours"], eph["dec_deg"]
                unc = eph.get("uncertainty_deg", unc)
                vmag = eph.get("vmag", vmag)
        rate0 = eph.get("rate_arcsec_min") if eph else None
        s = score(cfg, c, now, dark_start, dark_end, ra_h, dec, unc, vmag, rate0)
        rate = eph.get("rate_arcsec_min") if eph else None
        ranked.append({
            **asdict(c),
            "position_source": "scout-propagated" if eph and "ra_hours" in eph
                               else "neocp-feed-epoch",
            "ra_hours_session": ra_h, "dec_deg_session": dec,
            "vmag_session": vmag, "uncertainty_deg_session": unc,
            "ephemeris": eph,
            "exposure": astro.exposure_recommendation(
                rate, vmag, cfg.image_scale_arcsec_px, cfg.limiting_mag),
            **s,
        })
    ranked.sort(key=lambda r: (r["go"], r["score"]["total"]), reverse=True)
    return {
        "schema": "astro-neo/plan/v2",
        "generated_utc": astro.iso(now),
        "session_time_utc": astro.iso(session_time),
        "source": cfg.neocp_url,
        "config": public_dict(cfg),
        "darkness_utc": {"start": astro.iso(dark_start), "end": astro.iso(dark_end)},
        "assumptions": [
            f"Mag limit {cfg.limiting_mag}: reduction prototype reached "
            "G~17-17.5 in nebula field 24x60s; pending dark-field pilot",
            "Horizon mask placeholder: 25 NW-N-NE / 35 E-W / 60 S",
            f"Top {cfg.ephemeris_top_n} candidates Scout-propagated to session time "
            "(geocentric, obs-code 500; topocentric parallax not applied)",
            "Scout uncertainty = 90th-percentile variant spread vs FOV height",
            "Moon/weather not included; human approval required before live session",
        ],
        "ephemeris_cache": cache_stats(cfg) if with_ephemeris else None,
        "candidate_count": len(ranked),
        "go_count": sum(1 for r in ranked if r["go"]),
        "targets": ranked,
    }
