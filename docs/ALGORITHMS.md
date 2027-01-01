# ASTRO-NEO algorithms (v2, optimized 2027-01-01)

Bryan gave latitude to redesign rather than preserve legacy scoring.
Old main is backed up on GitHub (backup/main-pre-athene-20270101).

## Target scoring changes vs v1/legacy
- Added motion-rate component (10%): sweet spot 0.5-10 arcsec/min;
  >60 arcsec/min heavily penalized (trailing SNR loss, field exit).
  Weight taken from MPC score (15->10%) and freshness (15->10%):
  Scout propagation makes epoch age less decisive than geometry.
- Uncertainty component is exponential in uncertainty/FOV-height
  (100*exp(-1.2*ratio)) instead of linear: small uncertainties are
  nearly free, >1 FOV falls off fast, matching mosaic cost growth.
- Top candidates are Scout-propagated (median variant orbit, 90th
  percentile spread as uncertainty) before final scoring, so alt/az,
  window, magnitude, and rate reflect session time, not feed epoch.
- Exposure: sub length capped at ~2px trail, frame count by magnitude
  for synthetic shift-and-stack (20 bright / 40 mid / 80 faint).

## Validation
- Unit tests cover scoring GO/NO-GO, Scout median/uncertainty,
  trailing caps, executor dry-run/live-refusal.
- Live plan runs compare feed-epoch vs propagated ranking; fast
  movers (e.g. ~69 arcsec/min) now rank below slower equal-mag targets.

## Later (detection/reduction design, not MVP)
- Synthetic tracking along Scout rate vector with rate/PA search grid
  sized by uncertainty; dithered subs to reject pattern noise.
- Centroid + residual gate vs predicted position before any report;
  marginal tracklets never submitted (false-tracklet risk).

## Magnitude limit (2027-01-01 revision)
- Default  lowered 20.5 (placeholder) -> 18.0.
- Basis: reduction prototype synthetic-injection shift-stack on real
  IC 405 frames reached limiting magnitude G~17-17.5 in a bright
  nebula field with 24x60s. A dark field should go deeper, so 18.0
  is a conservative working limit pending a dark-field pilot night
  measurement; raise only on measured evidence.
- Config:  in config.json (alias  still
  accepted), env  / .
- Magnitude score rescaled: 100 at V<=16 falling to 0 at the limit;
  targets beyond the limit are NO-GO.
