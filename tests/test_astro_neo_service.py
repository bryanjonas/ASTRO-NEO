"""Unit tests for astro_neo service MVP (no hardware, no network)."""
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from astro_neo import astro, ingest, targets
from astro_neo.config import Config
from astro_neo.ephemeris import parse_horizons_table, parse_scout
from astro_neo.executor import Executor

FEED = """GSRCWB 96 2027 01 01.5 5.85 +57.4 17.9 Updated Jan. 1.5 UT 49 7.22 24.8 0.12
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


# --- ASTAP solver + ephemeris cache + centering (2027-01-01) ---

ASTAP_INI = """PLTSOLVD=T
CRPIX1= 1.9205000000000000E+003
CRPIX2= 1.0805000000000000E+003
CRVAL1= 7.9140340263357984E+001
CRVAL2= 3.4346894713173135E+001
CDELT1= 2.8926370282151892E-004
CDELT2= 2.8912153863403211E-004
CROTA1= 8.9649564829046767E+001
CROTA2= 8.9682089044065023E+001
CD1_1= 1.7691973825384537E-006
CD1_2=-2.8925829238007618E-004
CD2_1= 2.8911708806991966E-004
CD2_2= 1.6042094877053045E-006
"""


def test_astap_ini_parse():
    from astro_neo.solver import parse_astap_ini
    r = parse_astap_ini(ASTAP_INI)
    assert r.ok
    assert abs(r.ra_hours - 79.14034 / 15.0) < 1e-4
    assert abs(r.dec_deg - 34.34689) < 1e-4
    assert abs(r.scale_arcsec_px - 1.041) < 0.01
    assert abs(r.rotation_deg - 89.68) < 0.1
    assert parse_astap_ini("PLTSOLVD=F\n").ok is False


def test_astap_command_build():
    from astro_neo.solver import AstapSolver
    solver = AstapSolver(Config())
    cmd = solver.build_command("frame.fit", 5.271, 34.39, 2.0)
    assert cmd[1:3] == ["-f", "frame.fit"]
    assert "-D" in cmd and "d05" in cmd
    assert "-fov" in cmd and "0.624" in cmd
    assert "-spd" in cmd and "124.390000" in cmd
    blind = solver.build_command("frame.fit")
    assert "-ra" not in blind and "180" in blind


def test_ephemeris_cache_hit_miss_ttl(tmp_path=None):
    import tempfile
    from astro_neo import ephemeris
    with tempfile.TemporaryDirectory() as tmp:
        cfg = Config(state_dir=tmp, ephemeris_cache_ttl_hours=6.0)
        cache = ephemeris.EphemerisCache(cfg)
        when = datetime(2027, 1, 2, 2, 0, tzinfo=timezone.utc)
        assert cache.get("scout", "TEST1", when) is None
        assert cache.misses == 1
        cache.put("scout", "TEST1", when,
                  {"source": "scout", "ra_hours": 5.85, "dec_deg": 57.4})
        hit = cache.get("scout", "TEST1", when)
        assert hit["cache"] == "hit" and hit["ra_hours"] == 5.85
        assert cache.hits == 1
        cache.put("scout", "ERR1", when, {"source": "scout", "error": "x"})
        assert cache.get("scout", "ERR1", when) is None  # errors not cached
        stale = ephemeris.EphemerisCache(
            Config(state_dir=tmp, ephemeris_cache_ttl_hours=0.0))
        assert stale.get("scout", "TEST1", when) is None  # TTL expired


def test_centering_loop_converges():
    from astro_neo.solver import SolveResult

    class FakeSolver:
        name = "fake"
        def __init__(self):
            self.calls = 0
        def available(self):
            return True
        def status(self):
            return {"solver": "fake", "available": True}
        def solve(self, frame, ra_hint_h=None, dec_hint_deg=None,
                  radius_deg=2.0):
            self.calls += 1
            if self.calls == 1:  # 10 arcmin off in dec
                return SolveResult(True, 5.85, 57.4 - 10 / 60.0, "fake")
            return SolveResult(True, 5.85, 57.4, "fake")

    class SlewClient(FakeClient):
        def __init__(self):
            self.slews = []
        def slew(self, ra, dec):
            self.slews.append((ra, dec))

    client = SlewClient()
    cfg = Config(state_dir="/tmp/astro-neo-test-state")
    target = {"designation": "X", "ra_hours_session": 5.85,
              "dec_deg_session": 57.4, "exposure": {}}
    ex = Executor(cfg, target, live=True, approved=True, client=client,
                  solver=FakeSolver(),
                  frame_provider=lambda: "/tmp/frame.fit")
    result = ex.centering_loop(5.85, 57.4)
    assert result["centered"] is True
    assert len(result["iterations"]) == 2
    assert len(client.slews) == 1  # one correction slew
    assert result["iterations"][0]["offset_arcsec"]["total"] > 500


def test_horizon_mask_file_interpolation():
    import tempfile, json as _json, os
    mask = {"mask": [{"azimuth_deg": 0, "min_altitude_deg": 20},
                     {"azimuth_deg": 90, "min_altitude_deg": 30},
                     {"azimuth_deg": 180, "min_altitude_deg": 25},
                     {"azimuth_deg": 270, "min_altitude_deg": 15}]}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fh:
        _json.dump(mask, fh); path = fh.name
    try:
        cfg = Config(horizon_mask_file=path)
        assert cfg.horizon_min_alt(0) == 20
        assert abs(cfg.horizon_min_alt(45) - 25) < 1e-9
        assert abs(cfg.horizon_min_alt(315) - 17.5) < 1e-9  # wraps
        assert Config().horizon_min_alt(0) == 25.0  # placeholder fallback
    finally:
        os.unlink(path)
