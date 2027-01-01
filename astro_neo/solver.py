"""Plate-solver adapters: ASTAP CLI (primary), astrometry.net fallback.

ASTAP proven on threadripper 2027-01-01: astap_cli + D05 catalog
solves CarbonStar 150 / ASI585MC Pro frames in ~0.3 s, hinted and
blind, scale 1.041 arcsec/px, FOV 1.111 x 0.624 deg. Command:

    astap_cli -f frame.fit -d <catalog_dir> -D d05 -fov 0.624 \
        -ra <hours> -spd <90+dec_deg> -r 2 -z 0 -sip

ASTAP writes <frame>.ini (WCS keys) and <frame>.wcs beside the input;
we solve via a symlink in a temp dir so originals are never touched.
No web API (no key, frames stay local). Centering loop and reduction
share this WCS path.
"""
from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from .config import Config


@dataclass
class SolveResult:
    ok: bool
    ra_hours: float | None = None
    dec_deg: float | None = None
    detail: str = ""
    scale_arcsec_px: float | None = None
    rotation_deg: float | None = None
    fov_width_deg: float | None = None
    fov_height_deg: float | None = None
    solve_time_s: float | None = None
    wcs: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok, "ra_hours": self.ra_hours,
            "dec_deg": self.dec_deg, "detail": self.detail,
            "scale_arcsec_px": self.scale_arcsec_px,
            "rotation_deg": self.rotation_deg,
            "fov_deg": [self.fov_width_deg, self.fov_height_deg],
            "solve_time_s": self.solve_time_s, "wcs": self.wcs,
        }


def parse_astap_ini(text: str) -> SolveResult:
    """Parse ASTAP .ini WCS output. Pure function for tests."""
    vals: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip()
    if vals.get("PLTSOLVD", "").upper() not in ("T", "TRUE", "1"):
        return SolveResult(False, detail="astap: PLTSOLVD not true")
    try:
        crval1 = float(vals["CRVAL1"]); crval2 = float(vals["CRVAL2"])
        cdelt1 = float(vals.get("CDELT1", 0.0))
        cdelt2 = float(vals.get("CDELT2", 0.0))
    except (KeyError, ValueError):
        return SolveResult(False, detail="astap ini missing/invalid CRVAL")
    scale = abs(cdelt2) * 3600.0 if cdelt2 else (
        abs(cdelt1) * 3600.0 if cdelt1 else None)
    rotation = None
    for key in ("CROTA2", "CROTA1"):
        if vals.get(key):
            try:
                rotation = float(vals[key]) % 360.0
                break
            except ValueError:
                pass
    wcs = {}
    for key in ("CRPIX1", "CRPIX2", "CRVAL1", "CRVAL2", "CDELT1", "CDELT2",
                "CROTA1", "CROTA2", "CD1_1", "CD1_2", "CD2_1", "CD2_2"):
        if vals.get(key):
            try:
                wcs[key] = float(vals[key])
            except ValueError:
                pass
    # SIP distortion terms, when present (-sip).
    for key, val in vals.items():
        if key.startswith(("A_", "B_", "AP_", "BP_")) or key in (
                "A_ORDER", "B_ORDER", "AP_ORDER", "BP_ORDER"):
            try:
                wcs[key] = float(val)
            except ValueError:
                pass
    return SolveResult(
        True, ra_hours=(crval1 % 360.0) / 15.0, dec_deg=crval2,
        detail="astap solved", scale_arcsec_px=scale,
        rotation_deg=rotation, wcs=wcs)


class Solver:
    name = "none"

    def available(self) -> bool:
        return False

    def status(self) -> dict:
        return {"solver": self.name, "available": self.available()}

    def solve(self, fits_path: str, ra_hint_h: float | None = None,
              dec_hint_deg: float | None = None,
              radius_deg: float = 2.0) -> SolveResult:
        return SolveResult(False, detail="no plate solver installed")


class AstapSolver(Solver):
    name = "astap"

    def __init__(self, cfg: Config | None = None):
        self.cfg = cfg or Config()
        self.binary = os.path.expanduser(self.cfg.astap_binary)
        self.catalog_dir = os.path.expanduser(self.cfg.astap_catalog_dir)
        self.catalog_name = self.cfg.astap_catalog_name

    def available(self) -> bool:
        binary = self.binary if os.sep in self.binary else shutil.which(self.binary)
        if not binary or not os.access(binary, os.X_OK):
            return False
        cat = Path(self.catalog_dir)
        return cat.is_dir() and any(cat.glob(f"{self.catalog_name}_*.1476"))

    def status(self) -> dict:
        return {"solver": self.name, "available": self.available(),
                "binary": self.binary, "catalog_dir": self.catalog_dir,
                "catalog": self.catalog_name,
                "fov_height_deg": self.cfg.solver_fov_height_deg}

    def build_command(self, frame_name: str, ra_hint_h=None,
                      dec_hint_deg=None, radius_deg: float = 2.0) -> list[str]:
        cmd = [self.binary, "-f", frame_name,
               "-d", self.catalog_dir, "-D", self.catalog_name,
               "-fov", f"{self.cfg.solver_fov_height_deg:.3f}"]
        if ra_hint_h is not None and dec_hint_deg is not None:
            cmd += ["-ra", f"{ra_hint_h % 24.0:.6f}",
                    "-spd", f"{90.0 + dec_hint_deg:.6f}",
                    "-r", f"{radius_deg:g}"]
        else:
            cmd += ["-r", "180"]  # blind all-sky search
        cmd += ["-z", "0", "-sip"]
        return cmd

    def solve(self, fits_path, ra_hint_h=None, dec_hint_deg=None,
              radius_deg=2.0):
        if not self.available():
            return SolveResult(False, detail=(
                f"astap unavailable: binary={self.binary} "
                f"catalog={self.catalog_dir}/{self.catalog_name}"))
        src = Path(fits_path)
        if not src.is_file():
            return SolveResult(False, detail=f"frame not found: {fits_path}")
        started = time.monotonic()
        with tempfile.TemporaryDirectory(prefix="astro-neo-solve-") as tmp:
            link = Path(tmp) / "frame.fit"
            try:
                link.symlink_to(src.resolve())
            except OSError:
                shutil.copy2(src, link)
            cmd = self.build_command("frame.fit", ra_hint_h,
                                     dec_hint_deg, radius_deg)
            try:
                proc = subprocess.run(
                    cmd, cwd=tmp, capture_output=True, text=True,
                    timeout=self.cfg.solver_timeout_s)
            except subprocess.TimeoutExpired:
                return SolveResult(
                    False, detail=f"astap timeout after "
                                  f"{self.cfg.solver_timeout_s:g}s",
                    solve_time_s=time.monotonic() - started)
            except OSError as exc:
                return SolveResult(False, detail=f"astap exec failed: {exc}")
            ini = Path(tmp) / "frame.ini"
            elapsed = time.monotonic() - started
            if not ini.is_file():
                tail = (proc.stdout or proc.stderr or "")[-300:]
                return SolveResult(
                    False, detail=f"astap no solution (rc={proc.returncode}): {tail}",
                    solve_time_s=elapsed)
            result = parse_astap_ini(ini.read_text(errors="replace"))
            result.solve_time_s = round(elapsed, 3)
            if result.ok and result.scale_arcsec_px:
                # FOV from scale and (assumed) full-frame dimensions in WCS
                # centre pixel: width ~= 2*CRPIX1, height ~= 2*CRPIX2.
                crpix1 = result.wcs.get("CRPIX1")
                crpix2 = result.wcs.get("CRPIX2")
                if crpix1 and crpix2:
                    result.fov_width_deg = round(
                        2 * crpix1 * result.scale_arcsec_px / 3600.0, 3)
                    result.fov_height_deg = round(
                        2 * crpix2 * result.scale_arcsec_px / 3600.0, 3)
            elif not result.ok:
                tail = (proc.stdout or "")[-200:]
                result.detail = f"{result.detail}: {tail}".strip()
            return result


class SolveFieldSolver(Solver):
    name = "astrometry.net"

    def available(self) -> bool:
        return shutil.which("solve-field") is not None

    def solve(self, fits_path, ra_hint_h=None, dec_hint_deg=None, radius_deg=2.0):
        if not self.available():
            return SolveResult(False, detail="solve-field binary not found")
        cmd = ["solve-field", "--no-plots", "--overwrite", fits_path]
        if ra_hint_h is not None:
            cmd += ["--ra", str(ra_hint_h * 15), "--dec", str(dec_hint_deg or 0),
                    "--radius", str(radius_deg)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired:
            return SolveResult(False, detail="solve-field timeout")
        return SolveResult(proc.returncode == 0,
                           detail=proc.stdout[-300:] if proc.returncode else "solved")


def get_solver(cfg: Config | None = None) -> Solver:
    astap = AstapSolver(cfg)
    if astap.available():
        return astap
    field_solver = SolveFieldSolver()
    if field_solver.available():
        return field_solver
    return astap  # report ASTAP status/install hint as primary path


def solver_status(cfg: Config | None = None) -> dict:
    solver = get_solver(cfg)
    status = solver.status()
    if not status["available"]:
        status["install_hint"] = (
            "Install ASTAP CLI + D05 star catalog user-level "
            "(~/.local/astap/astap_cli, catalog dir with d05_*.1476) "
            "or astrometry.net + index files. Configure astap_binary / "
            "astap_catalog_dir / astap_catalog_name in local config.")
    return status


def offset_arcsec(solved_ra_h: float, solved_dec_deg: float,
                  target_ra_h: float, target_dec_deg: float) -> tuple[float, float, float]:
    """(dra_arcsec, ddec_arcsec, total_arcsec) solved -> target."""
    dra = ((target_ra_h - solved_ra_h + 12.0) % 24.0 - 12.0) * 15.0 \
        * math.cos(math.radians(target_dec_deg)) * 3600.0
    ddec = (target_dec_deg - solved_dec_deg) * 3600.0
    return dra, ddec, math.hypot(dra, ddec)
