#!/usr/bin/env python3
"""Unit tests for target_selection. Run: python3 -m pytest scripts/test_target_selection.py
or plain: python3 scripts/test_target_selection.py"""
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import target_selection as ts

FIXTURE = """\
GSRCWB   96 2026 12 31.8   6.0671 +47.6224 18.9 Updated Jan. 1.15 UT            48   0.30 24.8  0.043
P22ucQP  72 2026 12 30.4   7.8831 +18.7166 21.1 Added Dec. 31.66 UT              3   0.04 17.3  1.774
MHD3080  99 2026 12 31.2   5.0983 +53.5359 17.6 Added Dec. 31.42 UT              6   0.02 16.6  0.935
not a candidate line
"""


def test_parse_line_fields():
    c = ts.parse_line(FIXTURE.splitlines()[0])
    assert c.designation == "GSRCWB"
    assert c.mpc_score == 96
    assert abs(c.ra_hours - 6.0671) < 1e-9
    assert abs(c.dec_deg - 47.6224) < 1e-9
    assert c.vmag == 18.9
    assert c.status == "Updated"
    assert c.n_obs == 48
    assert c.arc_days == 0.30
    assert c.h_mag == 24.8
    assert c.uncertainty_deg == 0.043
    assert c.epoch_utc == "2026-12-31T19:12:00Z"


def test_parse_feed_skips_garbage():
    assert len(ts.parse_feed(FIXTURE)) == 3


def test_horizon_mask():
    assert ts.horizon_min_alt_deg(0) == 25.0
    assert ts.horizon_min_alt_deg(180) == 60.0
    assert ts.horizon_min_alt_deg(90) == 35.0


def test_alt_az_circumpolar_north():
    # Dec +89 should stay near latitude altitude all night
    now = datetime(2027, 1, 1, 5, 0, tzinfo=timezone.utc)
    alt, az = ts.alt_az(0.0, 89.0, now)
    assert 35 < alt < 43


def test_scoring_go_and_nogo():
    now = datetime(2027, 1, 1, 4, 30, tzinfo=timezone.utc)
    result = ts.select(FIXTURE, now)
    by_name = {t["designation"]: t for t in result["targets"]}
    # faint + huge uncertainty -> no-go with reasons
    assert by_name["P22ucQP"]["go"] is False
    assert any("uncertainty" in r or "limit" in r for r in by_name["P22ucQP"]["reasons"])
    # bright northern fresh target ranks above the no-go
    names = [t["designation"] for t in result["targets"]]
    assert names.index("GSRCWB") < names.index("P22ucQP")
    for t in result["targets"]:
        assert 0 <= t["score"]["total"] <= 100
        assert set(t["score"]["weights"]) == {
            "mpc", "magnitude", "altitude_window", "uncertainty",
            "freshness", "time_remaining"}


def test_darkness_window_winter_night():
    now = datetime(2027, 1, 1, 4, 30, tzinfo=timezone.utc)  # 23:30 EST
    start, end = ts.darkness_window(now)
    assert start < now < end
    assert 8 < (end - start).total_seconds() / 3600 < 14


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"PASS {name}")
