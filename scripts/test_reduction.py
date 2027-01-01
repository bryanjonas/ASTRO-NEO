#!/usr/bin/env python3
"""Unit tests for astro_neo.reduction (synthetic, no real frames)."""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from astro_neo.reduction import (Injection, ades_draft, bin2x2, centroid,
                                 inject, midpoint, phase_shift, shift_image,
                                 shift_stack, star_mask)

rng = np.random.default_rng(42)


def test_bin2x2():
    assert bin2x2(np.ones((4, 6))).shape == (2, 3)
    assert bin2x2(np.ones((4, 6)))[0, 0] == 4


def test_inject_centroid():
    img = rng.normal(1000, 10, (200, 200))
    out = inject(img, 100.3, 80.7, 5000)
    x, y, tot = centroid(out, 100, 81)
    assert abs(x - 100.3) < 0.3 and abs(y - 80.7) < 0.3
    assert abs(tot - 5000) < 1500


def test_phase_shift():
    img = rng.normal(0, 1, (128, 128))
    img[50, 60] += 100
    shifted = np.roll(np.roll(img, 3, axis=0), -5, axis=1)
    dy, dx = phase_shift(img, shifted)
    assert (dy, dx) == (-3.0, 5.0), (dy, dx)


def test_shift_stack_recovers_mover():
    scale = 2.08
    frames, masks, times = [], [], []
    inj = Injection(100, 100, 2.0, 60.0, 3000)
    for i in range(12):
        img = rng.normal(1000, 20, (200, 200))
        x, y = inj.position(i * 1.0, scale)
        frames.append(inject(img, x, y, 3000))
        masks.append(np.zeros((200, 200), bool))
        times.append(float(i))
    st = shift_stack(frames, masks, times, 2.0, 60.0, scale)
    snr, px, py = st.peak_snr(exclude_border=10)
    assert snr > 15, snr
    assert abs(px - 100) <= 1 and abs(py - 100) <= 1
    wrong = shift_stack(frames, masks, times, 5.0, 200.0, scale)
    assert wrong.peak_snr(exclude_border=10)[0] < snr


def test_star_mask():
    img = rng.normal(1000, 10, (100, 100))
    img[50, 50] = 50000
    m = star_mask(img)
    assert m[50, 50] and m[52, 52] and not m[10, 10]


def test_ades_and_midpoint():
    t = midpoint("2027-01-01T00:00:00", 60)
    assert t.second == 30
    txt = ades_draft([{"obs_time": t, "ra_deg": 79.5, "dec_deg": 34.3,
                       "mag": 18.5}])
    assert "XXX" in txt and "79.500000" in txt


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all passed")
