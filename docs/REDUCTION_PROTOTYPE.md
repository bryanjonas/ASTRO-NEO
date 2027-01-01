# Reduction prototype

Synthetic NEO injection into real IC 405 frames (60 s, Bin1, ASI585MC Pro,
CarbonStar 574 mm) + shift-and-stack recovery. Daytime prototype,
2027-01-01. Originals unmodified; work on copies.

## Pipeline (`astro_neo/reduction.py`, `scripts/reduction_prototype.py`)

1. 2x2-sum luminance (scale ~2.08"/px binned).
2. Register frames to frame 0 by FFT phase correlation.
3. Inject Gaussian PSF (sigma 1.2 binned px) moving at known rate/PA,
   truth positions recorded per frame midpoint (DATE-OBS + EXPTIME/2).
4. High-pass background subtraction (31px box) — essential: IC 405
   nebula structure otherwise dominates stack peaks.
5. Star masking (3.5 sigma, dilated 8px; ~36% of pixels in this rich
   field). Masked pixels weight 0 in stacks; no subtraction residuals.
6. Shift-and-stack at true rate; matched-filter (Gaussian sigma 1.2)
   peak SNR; centroid.
7. Blind rate/PA grid search: integer-roll coarse stacks on center
   crop, rates 0.5-4"/min, PA every 15 deg.
8. Segment stacks (4 x 6 frames) for per-epoch astrometry.
9. ADES PSV draft, mock observatory code XXX, never submitted.

## Results (24 frames, 24.5 min span, 2.0"/min PA 60)

See `results_*.json` from prototype runs on threadripper
(`~/astro-reduction-work/proto/`).

Headline run (injected flux 18,400 ADU binned total):
- True-rate stack SNR 31.3, position error 0.18 arcsec.
- Blind search top hit exactly rate 2.0, PA 60 (SNR 36.4 crop).
- Segment position errors 0.23-0.63 arcsec.
- No-injection control stack peak SNR 9.7 — false-positive floor in
  this nebula field is high; detection threshold must sit well above
  the control distribution, not at textbook 5 sigma.

Fainter injections: 9,200 ADU recovered (stack SNR 15.0, err 0.13",
blind top hit correct rate/PA, segment errors 0.36-1.07" with
ephemeris-window centroiding + ASTAP WCS). 4,600 ADU NOT recovered
(global peak = artifact, blind top hit wrong) — below limit in this
field/configuration.

## Magnitude calibration (Gaia zero point)

Aperture fluxes of Gaia stars (G 13-17) in frame 0 give zero point
ZP ~26.7 (G = ZP - 2.5log10(flux_ADU_binned), 60 s). So injections:
18,400 ADU ~ G16.1, 9,200 ~ G16.8, 4,600 ~ G17.6. Detection limit in
this bright-nebula field with 24x60 s is roughly G17-17.5 — far
brighter than the 20.5 placeholder in target selection. Caveats:
nebula background, uncalibrated frames, color sensor luminance,
Gaia G vs V. Empty fields + longer subs + more frames will go
deeper, but mag 19-20 NEOCP follow-up needs proof, not assumption.
This is the prototype's most important finding.

## Known limitations / pilot gaps

- Astrometry via ASTAP WCS (D05 catalog, ~0.3 s solve, scale
  1.041"/px) when --wcs-ini supplied. Solved center is ~22 arcmin
  from FITS header RA/DEC consistently — header pointing must never
  be used for astrometry. WCS is frame-0 only; per-segment solves
  needed for production (registration drift ~few px).
- IC 405 is a worst-case nebula field; empty NEO fields will have a
  lower false-positive floor and better limiting mag.
- Single rate/PA truth; real NEOCP objects have rate uncertainty —
  grid search must cover ephemeris uncertainty ellipse.
- No flat/dark calibration, no color terms, no trailing loss model
  (60 s at 2"/min trails 2" ~ PSF; faster movers need shorter subs).
- Centroiding is flux-weighted; PSF-fit centroid + WCS distortion
  needed for sub-arcsec MPC astrometry.

## Run

On threadripper (venv with numpy/astropy/scipy):

    python scripts/reduction_prototype.py \
      --frames '/path/to/lights/*.fit' --count 24 --flux 18400
