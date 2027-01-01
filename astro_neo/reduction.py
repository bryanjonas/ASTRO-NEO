"""NEO reduction prototype: synthetic injection + shift-and-stack detection.

Design notes (optimize, don't preserve legacy):
- Work on 2x2-summed luminance from the color sensor: halves dimensions,
  doubles pixel scale (~2.08"/px at 574mm), keeps PSF sampled ~1.5px.
- Register frames by FFT phase correlation (robust to dither/drift).
- Star masking: sigma-clipped bright pixels dilated; masked pixels are
  excluded (weight 0) in stacks rather than subtracted, avoiding
  subtraction residuals that mimic moving sources.
- Detection: shift-and-stack along a rate vector; blind grid search over
  rate/PA; peak SNR in masked stack. Control stacks (wrong rate) give
  false-positive level.
- Astrometry: pixel centroids -> RA/Dec via plate-solve WCS when
  available, else header pointing + nominal scale (labeled as such).
- ADES draft: mock observatory code XXX, midpoint timing
  DATE-OBS + EXPTIME/2. Never submitted by this code.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np


# ---------- image prep ----------

def bin2x2(img: np.ndarray) -> np.ndarray:
    h, w = img.shape
    img = img[: h - h % 2, : w - w % 2].astype(np.float64)
    return img.reshape(h // 2, 2, w // 2, 2).sum(axis=(1, 3))


def robust_stats(img: np.ndarray) -> tuple[float, float]:
    med = float(np.median(img))
    mad = float(np.median(np.abs(img - med)))
    return med, 1.4826 * mad


def highpass(img: np.ndarray, size: int = 31) -> np.ndarray:
    """Subtract broad background (nebula/gradient) via box blur.
    Point sources (PSF ~2-3px) survive; nebula structure removed."""
    from scipy.ndimage import uniform_filter
    return img - uniform_filter(img, size=size, mode="nearest")


def star_mask(img: np.ndarray, thresh_sigma: float = 8.0,
              dilate: int = 3) -> np.ndarray:
    """True where bright (star) pixels, dilated. Nebula gradients are
    broad; threshold on high-pass (img - box blur approx via stride)."""
    med, sig = robust_stats(img)
    bright = img > med + thresh_sigma * sig
    # dilate by shifts (small radius, no scipy dependency here)
    out = bright.copy()
    for dy in range(-dilate, dilate + 1):
        for dx in range(-dilate, dilate + 1):
            if dy == 0 and dx == 0:
                continue
            out |= np.roll(np.roll(bright, dy, axis=0), dx, axis=1)
    # zero rolled edges
    out[:dilate, :] = out[-dilate:, :] = False
    out[:, :dilate] = out[:, -dilate:] = False
    return out


def phase_shift(ref: np.ndarray, img: np.ndarray) -> tuple[float, float]:
    """Integer+parabolic subpixel shift of img relative to ref (dy, dx),
    such that img shifted by (-dy,-dx) aligns to ref."""
    a = ref - ref.mean()
    b = img - img.mean()
    fa = np.fft.rfft2(a)
    fb = np.fft.rfft2(b)
    cross = fa * np.conj(fb)
    cross /= np.abs(cross) + 1e-12
    corr = np.fft.irfft2(cross, s=ref.shape)
    iy, ix = np.unravel_index(np.argmax(corr), corr.shape)
    dy = iy if iy <= ref.shape[0] // 2 else iy - ref.shape[0]
    dx = ix if ix <= ref.shape[1] // 2 else ix - ref.shape[1]
    return float(dy), float(dx)


def shift_image(img: np.ndarray, dy: float, dx: float,
                fill: float = np.nan) -> np.ndarray:
    """Shift by fractional pixels via FFT (periodic; edges masked later)."""
    fy = np.fft.fftfreq(img.shape[0])[:, None]
    fx = np.fft.fftfreq(img.shape[1])[None, :]
    phase = np.exp(-2j * np.pi * (fy * dy + fx * dx))
    out = np.fft.ifft2(np.fft.fft2(img) * phase).real
    return out


# ---------- injection ----------

@dataclass
class Injection:
    x0: float            # binned px at t0 (frame 0 midpoint)
    y0: float
    rate_arcsec_min: float
    pa_deg: float        # position angle, east of north
    total_flux_adu: float
    psf_sigma_px: float = 1.2

    def velocity_px_per_min(self, scale_arcsec_px: float) -> tuple[float, float]:
        """(vx, vy) in image coords: x east is -RA; assume north up,
        east left (typical, rotation ~270deg header). Caller flips if WCS
        says otherwise; truth bookkeeping uses same convention."""
        r = self.rate_arcsec_min / scale_arcsec_px
        pa = math.radians(self.pa_deg)
        vx = -r * math.sin(pa)   # eastward motion -> decreasing x if east left
        vy = -r * math.cos(pa)   # northward -> decreasing y
        return vx, vy

    def position(self, dt_min: float, scale: float) -> tuple[float, float]:
        vx, vy = self.velocity_px_per_min(scale)
        return self.x0 + vx * dt_min, self.y0 + vy * dt_min


def inject(img: np.ndarray, x: float, y: float, flux: float,
           sigma: float = 1.2) -> np.ndarray:
    out = img.copy()
    r = int(4 * sigma) + 1
    xi, yi = int(round(x)), int(round(y))
    y0, y1 = max(0, yi - r), min(img.shape[0], yi + r + 1)
    x0, x1 = max(0, xi - r), min(img.shape[1], xi + r + 1)
    yy, xx = np.mgrid[y0:y1, x0:x1]
    psf = np.exp(-((xx - x) ** 2 + (yy - y) ** 2) / (2 * sigma ** 2))
    psf /= psf.sum()
    out[y0:y1, x0:x1] += flux * psf
    return out


# ---------- shift-and-stack ----------

@dataclass
class StackResult:
    image: np.ndarray
    weight: np.ndarray
    rate_arcsec_min: float
    pa_deg: float

    def peak_snr(self, exclude_border: int = 120) -> tuple[float, float, float]:
        from scipy.ndimage import gaussian_filter
        img = self.image.copy()
        med0 = np.nanmedian(img)
        filled = np.nan_to_num(img, nan=med0)
        # matched filter for PSF sigma ~1.2px
        img = gaussian_filter(filled, 1.2)
        img[:exclude_border, :] = img[-exclude_border:, :] = np.nan
        img[:, :exclude_border] = img[:, -exclude_border:] = np.nan
        med = np.nanmedian(img)
        sig = 1.4826 * np.nanmedian(np.abs(img - med))
        iy, ix = np.unravel_index(np.nanargmax(img), img.shape)
        return float((img[iy, ix] - med) / sig), float(ix), float(iy)


def shift_stack(frames: list[np.ndarray], masks: list[np.ndarray],
                times_min: list[float], rate_arcsec_min: float,
                pa_deg: float, scale_arcsec_px: float,
                integer: bool = False) -> StackResult:
    """Stack frames shifted so a source moving at rate/PA aligns at its
    t=times[0] position. Masked pixels get weight 0. integer=True uses
    fast roll shifts for coarse blind search (subpixel refine after)."""
    inj = Injection(0, 0, rate_arcsec_min, pa_deg, 0)
    vx, vy = inj.velocity_px_per_min(scale_arcsec_px)
    acc = np.zeros_like(frames[0])
    wacc = np.zeros_like(frames[0])
    t0 = times_min[0]
    for img, mask, t in zip(frames, masks, times_min):
        dt = t - t0
        if integer:
            dy, dx = int(round(-vy * dt)), int(round(-vx * dt))
            shifted = np.roll(np.roll(img, dy, axis=0), dx, axis=1)
            w = np.roll(np.roll((~mask).astype(np.float64), dy, axis=0),
                        dx, axis=1)
        else:
            shifted = shift_image(img, -vy * dt, -vx * dt)
            w = shift_image((~mask).astype(np.float64), -vy * dt, -vx * dt)
            w = np.clip(w, 0, 1)
        acc += shifted * w
        wacc += w
    stack = np.where(wacc > len(frames) * 0.5, acc / np.maximum(wacc, 1), np.nan)
    return StackResult(stack, wacc, rate_arcsec_min, pa_deg)


def blind_rate_search(frames, masks, times_min, scale,
                      rates=(0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0),
                      pas=range(0, 360, 15)) -> list[dict]:
    results = []
    for rate in rates:
        for pa in pas:
            st = shift_stack(frames, masks, times_min, rate, float(pa),
                             scale, integer=True)
            snr, x, y = st.peak_snr()
            results.append({"rate": rate, "pa": float(pa), "snr": snr,
                            "x": x, "y": y})
    return sorted(results, key=lambda r: -r["snr"])


def centroid(img: np.ndarray, x: float, y: float, radius: int = 5
             ) -> tuple[float, float, float]:
    xi, yi = int(round(x)), int(round(y))
    sub = img[yi - radius:yi + radius + 1, xi - radius:xi + radius + 1].copy()
    med = np.nanmedian(sub)
    sub = np.nan_to_num(sub - med, nan=0.0)
    sub[sub < 0] = 0
    yy, xx = np.mgrid[yi - radius:yi + radius + 1, xi - radius:xi + radius + 1]
    tot = sub.sum()
    if tot <= 0:
        return x, y, 0.0
    return float((xx * sub).sum() / tot), float((yy * sub).sum() / tot), float(tot)


# ---------- ADES draft ----------

def ades_draft(observations: list[dict], designation: str = "TESTNEO",
               obs_code: str = "XXX") -> str:
    """Minimal ADES PSV draft. observations: dicts with obs_time (datetime
    UTC midpoint), ra_deg, dec_deg, mag, band. Not submitted."""
    lines = [
        "# version=2017",
        "# observatory",
        f"! mpcCode {obs_code}",
        "# submitter",
        "! name ASTRO-NEO prototype (mock, do not submit)",
        "# observers",
        "! name ASTRO-NEO",
        "# telescope",
        "! aperture 0.15",
        "! design Reflector",
        "! detector CCD",
        "# measurers",
        "! name ASTRO-NEO",
        "permID|provID|trkSub|mode|stn|obsTime|ra|dec|astCat|mag|band|notes",
    ]
    for o in observations:
        t = o["obs_time"].strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        lines.append(
            f"||{designation}|CCD|{obs_code}|{t}|{o['ra_deg']:.6f}|"
            f"{o['dec_deg']:.6f}|Gaia3|{o.get('mag', 0):.2f}|"
            f"{o.get('band', 'G')}|synthetic injection test")
    return "\n".join(lines) + "\n"


def parse_astap_ini(path: str) -> dict:
    vals = {}
    for line in Path(path).read_text(errors="replace").splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            try:
                vals[k.strip()] = float(v.strip())
            except ValueError:
                vals[k.strip()] = v.strip()
    return vals


def wcs_pixel_to_sky(wcs: dict, x_binned: float, y_binned: float,
                     binning: int = 2) -> tuple[float, float]:
    """Binned pixel -> RA/Dec deg via ASTAP CD matrix (1-based CRPIX)."""
    x = x_binned * binning + 1
    y = y_binned * binning + 1
    dx = x - wcs["CRPIX1"]
    dy = y - wcs["CRPIX2"]
    ra = wcs["CRVAL1"] + wcs["CD1_1"] * dx + wcs["CD1_2"] * dy
    dec = wcs["CRVAL2"] + wcs["CD2_1"] * dx + wcs["CD2_2"] * dy
    return ra % 360.0, dec


def midpoint(date_obs: str, exptime_s: float) -> datetime:
    dt = datetime.fromisoformat(date_obs.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt + timedelta(seconds=exptime_s / 2)
