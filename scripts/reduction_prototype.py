#!/usr/bin/env python3
"""Synthetic NEO injection + shift-and-stack recovery on real frames.

Usage: reduction_prototype.py --frames 'glob' --out results.json
Requires numpy + astropy. Originals unmodified (read-only).
"""
import argparse
import glob
import json
import math
import sys
from pathlib import Path

import numpy as np
from astropy.io import fits

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from astro_neo.reduction import (Injection, ades_draft, bin2x2,
                                 blind_rate_search, centroid, highpass,
                                 inject, midpoint, phase_shift, robust_stats,
                                 parse_astap_ini, shift_image, shift_stack,
                                 star_mask, wcs_pixel_to_sky)

SCALE_BINNED = 2.08  # arcsec/px, 574mm ASI585 2x2 summed


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", required=True)
    ap.add_argument("--count", type=int, default=24)
    ap.add_argument("--rate", type=float, default=2.0)
    ap.add_argument("--pa", type=float, default=60.0)
    ap.add_argument("--flux", type=float, default=0.0,
                    help="injected total ADU (binned); 0=auto SNR~5 single")
    ap.add_argument("--out", default="reduction_results.json")
    ap.add_argument("--ades", default="ades_draft.psv")
    ap.add_argument("--wcs-ini", default="", help="ASTAP .ini WCS for frame 0")
    args = ap.parse_args()

    files = sorted(glob.glob(args.frames))
    # evenly spaced subset from middle of the run
    start = len(files) // 3
    files = files[start:start + args.count]
    print(f"{len(files)} frames: {Path(files[0]).name} .. {Path(files[-1]).name}")

    frames, times, headers = [], [], []
    for f in files:
        with fits.open(f) as hdul:
            img = bin2x2(hdul[0].data.astype(np.float64))
            hdr = hdul[0].header
        frames.append(img)
        headers.append(hdr)
        times.append(midpoint(hdr["DATE-OBS"], hdr["EXPTIME"]))
    t_min = [(t - times[0]).total_seconds() / 60.0 for t in times]
    print(f"span {t_min[-1]:.1f} min, cadence ~{t_min[1]-t_min[0]:.2f} min")

    # register to frame 0
    registered = [frames[0]]
    shifts = [(0.0, 0.0)]
    for img in frames[1:]:
        dy, dx = phase_shift(frames[0], img)
        shifts.append((dy, dx))
        registered.append(shift_image(img, -dy, -dx))
    print("registration shifts px:", [(round(a,1), round(b,1)) for a,b in shifts])

    med, sig = robust_stats(highpass(registered[0]))
    print(f"frame0 highpass median {med:.0f} sigma {sig:.0f} ADU (binned)")
    # peak ADU = flux/(2*pi*sigma_psf^2); target peak SNR ~4 single frame
    flux = args.flux or 4.0 * sig * 2 * math.pi * 1.2 ** 2
    print(f"injected flux {flux:.0f} ADU total")

    h, w = registered[0].shape
    inj = Injection(x0=w * 0.45, y0=h * 0.55,
                    rate_arcsec_min=args.rate, pa_deg=args.pa,
                    total_flux_adu=flux)
    injected, truth = [], []
    for img, t in zip(registered, t_min):
        x, y = inj.position(t, SCALE_BINNED)
        truth.append((x, y))
        injected.append(inject(img, x, y, flux))

    registered = [highpass(f) for f in registered]
    injected = [highpass(f) for f in injected]
    masks = [star_mask(f, thresh_sigma=3.5, dilate=8) for f in registered]
    print(f"star mask fraction {np.mean([m.mean() for m in masks]):.3f}")

    # single-frame SNR at truth (frame 0)
    x0, y0 = truth[0]
    cx, cy, tot = centroid(injected[0] - registered[0], x0, y0)
    single_snr = (injected[0][int(y0), int(x0)] - med) / sig
    print(f"single-frame peak SNR ~{single_snr:.1f}")

    # true-rate stack
    st = shift_stack(injected, masks, t_min, args.rate, args.pa, SCALE_BINNED)
    snr, px, py = st.peak_snr()
    cx, cy, _ = centroid(np.nan_to_num(st.image, nan=med), px, py)
    err_px = math.hypot(cx - x0, cy - y0)
    print(f"true-rate stack SNR {snr:.1f} peak ({px:.0f},{py:.0f}) "
          f"centroid ({cx:.2f},{cy:.2f}) truth ({x0:.2f},{y0:.2f}) "
          f"err {err_px:.2f}px = {err_px*SCALE_BINNED:.2f} arcsec")

    # control: wrong rate + no injection at true rate
    ctrl = shift_stack(registered, masks, t_min, args.rate * 2.7,
                       (args.pa + 130) % 360, SCALE_BINNED)
    ctrl_snr, _, _ = ctrl.peak_snr()
    noinj = shift_stack(registered, masks, t_min, args.rate, args.pa,
                        SCALE_BINNED)
    noinj_snr, _, _ = noinj.peak_snr()
    print(f"control wrong-rate SNR {ctrl_snr:.1f}; no-injection SNR {noinj_snr:.1f}")

    # blind search (coarse grid, center crop for speed)
    cy0, cx0 = h // 2 - 400, w // 2 - 400
    crop_f = [f[cy0:cy0 + 800, cx0:cx0 + 800] for f in injected]
    crop_m = [m[cy0:cy0 + 800, cx0:cx0 + 800] for m in masks]
    blind = blind_rate_search(crop_f, crop_m, t_min, SCALE_BINNED)
    print("blind top5:", [(b["rate"], b["pa"], round(b["snr"],1)) for b in blind[:5]])

    # segment centroids: 4 segments, stack each at true rate, position
    # referred to segment start time
    seg = len(injected) // 4
    observations = []
    ra0, dec0 = headers[0]["RA"], headers[0]["DEC"]
    seg_results = []
    for s in range(4):
        idx = range(s * seg, (s + 1) * seg)
        sub_f = [injected[i] for i in idx]
        sub_m = [masks[i] for i in idx]
        sub_t = [t_min[i] for i in idx]
        sst = shift_stack(sub_f, sub_m, sub_t, args.rate, args.pa, SCALE_BINNED)
        ssnr, spx, spy = sst.peak_snr()
        tx, ty = truth[s * seg]
        # centroid in window around predicted position (ephemeris-guided,
        # as in real follow-up; global peak is artifact-prone)
        from scipy.ndimage import gaussian_filter
        sm = gaussian_filter(np.nan_to_num(sst.image, nan=med), 1.2)
        win = sm[int(ty) - 15:int(ty) + 16, int(tx) - 15:int(tx) + 16]
        wy, wx = np.unravel_index(np.argmax(win), win.shape)
        scx, scy, _ = centroid(sm, tx - 15 + wx, ty - 15 + wy)
        serr = math.hypot(scx - tx, scy - ty)
        if args.wcs_ini:
            wcs = parse_astap_ini(args.wcs_ini)
            ra_deg, dec_deg = wcs_pixel_to_sky(wcs, scx, scy)
        else:
            dra = -(scx - w / 2) * SCALE_BINNED / 3600 / math.cos(math.radians(dec0))
            ddec = -(scy - h / 2) * SCALE_BINNED / 3600
            ra_deg, dec_deg = ra0 + dra, dec0 + ddec
        obs = {"obs_time": times[s * seg], "ra_deg": ra_deg,
               "dec_deg": dec_deg, "mag": 18.5, "band": "G"}
        observations.append(obs)
        seg_results.append({"segment": s, "snr": ssnr, "err_arcsec":
                            serr * SCALE_BINNED, "x": scx, "y": scy,
                            "truth_x": tx, "truth_y": ty})
        print(f"segment {s} SNR {ssnr:.1f} err {serr*SCALE_BINNED:.2f} arcsec")

    Path(args.ades).write_text(ades_draft(observations))
    results = {
        "frames": len(files), "span_min": t_min[-1],
        "injected": {"rate_arcsec_min": args.rate, "pa_deg": args.pa,
                     "flux_adu_binned": flux},
        "single_frame_peak_snr": single_snr,
        "true_rate_stack_snr": snr,
        "position_error_arcsec": err_px * SCALE_BINNED,
        "control_wrong_rate_snr": ctrl_snr,
        "no_injection_snr": noinj_snr,
        "blind_top5": blind[:5],
        "segments": seg_results,
        "astrometry_source": ("ASTAP WCS" if args.wcs_ini else
                              "header RA/DEC + nominal scale (no WCS)"),
        "ades_draft": args.ades,
    }
    Path(args.out).write_text(json.dumps(results, indent=2, default=str))
    print(f"wrote {args.out} and {args.ades}")


if __name__ == "__main__":
    main()
