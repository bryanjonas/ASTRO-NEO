"""Plate-solver adapter interface.

ASTAP CLI adapter if `astap` + catalog are present; astrometry.net
`solve-field` adapter if present; otherwise a stub reporting status.
No web API (no key, frames stay local). Centering loop uses solve()
offsets; reduction will reuse the same WCS path later.
"""
from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


@dataclass
class SolveResult:
    ok: bool
    ra_hours: float | None = None
    dec_deg: float | None = None
    detail: str = ""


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

    def available(self) -> bool:
        return shutil.which("astap") is not None

    def solve(self, fits_path, ra_hint_h=None, dec_hint_deg=None, radius_deg=2.0):
        if not self.available():
            return SolveResult(False, detail="astap binary not found")
        cmd = ["astap", "-f", fits_path, "-r", str(radius_deg), "-wcs"]
        if ra_hint_h is not None:
            cmd += ["-ra", str(ra_hint_h), "-spd",
                    str((dec_hint_deg or 0.0) + 90.0)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        ini = Path(fits_path).with_suffix(".ini")
        if proc.returncode != 0 or not ini.is_file():
            return SolveResult(False, detail=f"astap failed: {proc.stdout[-300:]}")
        vals = {}
        for line in ini.read_text(errors="replace").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                vals[k.strip()] = v.strip()
        try:
            return SolveResult(True, float(vals["CRVAL1"]) / 15.0,
                               float(vals["CRVAL2"]), "astap wcs")
        except (KeyError, ValueError):
            return SolveResult(False, detail="astap ini missing CRVAL")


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
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        return SolveResult(proc.returncode == 0,
                           detail=proc.stdout[-300:] if proc.returncode else "solved")


def get_solver() -> Solver:
    for cls in (AstapSolver, SolveFieldSolver):
        solver = cls()
        if solver.available():
            return solver
    return Solver()


def solver_status() -> dict:
    status = get_solver().status()
    status["install_hint"] = (
        "Install ASTAP + D50/H18 star catalog (user-level, ~1-2 GB catalog) "
        "or astrometry.net + index files; neither present on threadripper "
        "as of MVP. Centering/reduction stubbed until then.")
    return status
