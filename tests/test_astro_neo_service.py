"""Unit tests for astro_neo service MVP (no hardware, no network)."""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from astro_neo import astro, ingest, targets
from astro_neo.config import Config
from astro_neo.ephemeris import parse_horizons_table, parse_scout
from astro_neo.executor import Executor

FEED = """GSRCWB 96 2027 01 01.5 5.85 +57.4 19.3 Updated Jan. 1.5 UT 49 7.22 24.8 0.12
FAINT1 100 2027 01 01.5 5.0 +40.0 22.5 Added Jan. 1.5 UT 10 0.50 25.0 0.10
garbage line
"""


def test_parse_and_plan_no_ephemeris():
    cfg = Config()
    now = datetime(2027, 1, 2, 0, 0, tzinfo=timezone.utc)
    result = targets.plan(cfg, now=now, feed_text=FEED, with_ephemeris=False)
    assert result["candidate_count"] == 2
    assert result["targets"][0]["designation"] == "GSRCWB"
    faint = [t for t in result["targets"] if t["designation"] == "FAINT1"][0]
    assert faint["go"] is False  # beyond limiting mag


def test_scout_parse_median_and_uncertainty():
    payload = {"eph": [{"data": [
        ["84.75", "57.40", "25.0", "336.0", "19.7"],
        ["84.85", "57.50", "26.0", "337.0", "19.8"],
        ["84.65", "57.30", "24.0", "335.0", "19.6"],
    ]}]}
    eph = parse_scout(payload, datetime(2027, 1, 2, tzinfo=timezone.utc))
    assert abs(eph["ra_deg"] - 84.75) < 1e-9
    assert eph["rate_arcsec_min"] == 25.0
    assert eph["uncertainty_deg"] > 0


def test_horizons_parse():
    text = ("$$SOE\n 2027-Jan-02 00:00, , 05 51 00.00, +57 24 00.0, "
            "19.70, 22.1, 12.0, -5.0,\n$$EOE\n")
    rows = parse_horizons_table(text)
    assert len(rows) == 1
    assert abs(rows[0]["ra_hours"] - 5.85) < 1e-6
    assert rows[0]["rate_arcsec_min"] > 0


def test_exposure_trailing_cap():
    fast = astro.exposure_recommendation(60.0, 19.0)  # 1 arcsec/s
    assert fast["sub_exposure_s"] <= 5
    slow = astro.exposure_recommendation(1.0, 18.0)
    assert slow["sub_exposure_s"] == 60
    assert slow["frame_count"] == 20


class FakeClient:
    def health(self): return {"ok": True}
    def mount_state(self): return {"tracking": False}
    def camera_state(self): return {"available": True, "sensor_temp_c": -20,
                                    "binning": 1, "focal_length_mm": 575}
    def slew(self, *a): raise AssertionError("dry-run must not slew")
    def start_sequence(self, **k): raise AssertionError("dry-run no sequence")


def test_executor_dry_run_transitions():
    cfg = Config(state_dir="/tmp/astro-neo-test-state")
    target = {"designation": "GSRCWB", "ra_hours_session": 5.85,
              "dec_deg_session": 57.4,
              "exposure": {"frame_count": 40, "sub_exposure_s": 5}}
    result = Executor(cfg, target, live=False, client=FakeClient()).run()
    assert result["mode"] == "dry-run"
    states = [e["state"] for e in result["log"]]
    assert states == ["preflight", "awaiting_approval", "done"]


def test_executor_live_refused_without_pin():
    cfg = Config(state_dir="/tmp/astro-neo-test-state")
    target = {"designation": "X", "ra_hours": 1.0, "dec_deg": 40.0}
    result = Executor(cfg, target, live=True, approved=True,
                      client=FakeClient()).run()
    assert result["mode"] == "live-refused"


def test_ingest_session_name():
    info = ingest.parse_session_name("20270101T142640Z_GSRCWB")
    assert info == {"session": "20270101T142640Z_GSRCWB",
                    "date": "2027-01-01", "label": "GSRCWB"}
    assert ingest.parse_session_name("random")["date"] is None


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"PASS {name}")


def test_simulated_session_mock_mcp():
    from astro_neo.mock_mcp import MockMcpClient
    cfg = Config(state_dir="/tmp/astro-neo-test-state", mcp_pin="mock")
    mock = MockMcpClient()
    target = {"designation": "SIM", "ra_hours_session": 5.85,
              "dec_deg_session": 57.4,
              "exposure": {"frame_count": 40, "sub_exposure_s": 10}}
    result = Executor(cfg, target, live=True, approved=True, client=mock).run()
    assert result["mode"] == "live"
    assert mock.calls[0] == "health" and "slew" in mock.calls
    assert mock.tracking is False  # restored


def test_ades_draft_requires_code_and_3_obs():
    from astro_neo.ades import Observation, draft_ades, residual_arcsec
    obs = [Observation("GSRCWB", "2027-01-02T01:00:00Z", 87.75, 57.4, 19.5)
           for _ in range(3)]
    xml = draft_ades(obs, "W84")
    assert "GSRCWB" in xml and "W84" in xml
    assert residual_arcsec(obs[0], 87.75, 57.4) == 0.0
    try:
        draft_ades(obs, "XXX")
        raise AssertionError("should refuse XXX")
    except ValueError:
        pass
