"""Frame ingest: pull MCP-Captures sessions from ASIAIR SMB share to
data_dir/<date>/<target>/, verify size + FITS header, optional
delete-after-verify (default OFF).
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .config import Config

_SESSION_RE = re.compile(r"^(\d{8}T\d{6}Z)(?:_(.+))?$")


def parse_session_name(name: str) -> dict:
    m = _SESSION_RE.match(name)
    if not m:
        return {"session": name, "date": None, "label": name}
    stamp, label = m.group(1), m.group(2) or ""
    return {"session": name, "date": f"{stamp[:4]}-{stamp[4:6]}-{stamp[6:8]}",
            "label": label or "unlabeled"}


def _smb(cfg: Config, command: str) -> str:
    proc = subprocess.run(
        ["smbclient", f"//{cfg.smb_host}/{cfg.smb_share}", "-N", "-c", command],
        capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError(f"smbclient failed: {proc.stderr[-300:]}")
    return proc.stdout


def list_sessions(cfg: Config) -> list[dict]:
    out = _smb(cfg, f'cd "{cfg.capture_dir}"; ls')
    sessions = []
    for line in out.splitlines():
        m = re.match(r"\s+(\S+)\s+D\s+", line)
        if m and m.group(1) not in (".", ".."):
            sessions.append(parse_session_name(m.group(1)))
    return sessions


def list_frames(cfg: Config, session: str) -> list[dict]:
    out = _smb(cfg, f'cd "{cfg.capture_dir}/{session}"; ls')
    frames = []
    for line in out.splitlines():
        m = re.match(r"\s+(\S+\.fit)\s+\S*\s+(\d+)\s+", line)
        if m:
            frames.append({"name": m.group(1), "bytes": int(m.group(2))})
    return frames


def fits_header(path: Path) -> dict:
    """Minimal FITS primary-header parse (2880-byte blocks, stdlib)."""
    header: dict[str, str] = {}
    with open(path, "rb") as f:
        while True:
            block = f.read(2880)
            if len(block) < 2880:
                break
            end = False
            for i in range(0, 2880, 80):
                card = block[i:i + 80].decode("ascii", "replace")
                key = card[:8].strip()
                if key == "END":
                    end = True
                    break
                if card[8:10] == "= ":
                    header[key] = card[10:].split("/")[0].strip().strip("'").strip()
            if end:
                break
    return header


def ingest_session(cfg: Config, session: str, target: str | None = None,
                   delete_after_verify: bool = False,
                   dry_run: bool = False) -> dict:
    info = parse_session_name(session)
    label = target or info["label"]
    date = info["date"] or "undated"
    dest = Path(cfg.data_dir) / date / label
    frames = list_frames(cfg, session)
    result = {"session": session, "destination": str(dest),
              "frame_count": len(frames),
              "total_bytes": sum(f["bytes"] for f in frames),
              "dry_run": dry_run, "frames": frames, "verified": [],
              "deleted": False}
    if dry_run:
        return result
    dest.mkdir(parents=True, exist_ok=True)
    _smb(cfg, f'cd "{cfg.capture_dir}/{session}"; '
              f'lcd "{dest}"; prompt OFF; mget *.fit')
    for frame in frames:
        local = dest / frame["name"]
        ok = local.is_file() and local.stat().st_size == frame["bytes"]
        header = fits_header(local) if ok else {}
        ok = ok and header.get("SIMPLE") == "T" and "DATE-OBS" in header
        result["verified"].append({
            "name": frame["name"], "ok": ok,
            "date_obs": header.get("DATE-OBS"),
            "exptime": header.get("EXPTIME") or header.get("EXPOSURE")})
    if delete_after_verify and all(v["ok"] for v in result["verified"]) \
            and result["verified"]:
        _smb(cfg, f'cd "{cfg.capture_dir}/{session}"; prompt OFF; mdel *.fit; '
                  f'cd ..; rmdir "{session}"')
        result["deleted"] = True
    return result
