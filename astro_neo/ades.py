"""ADES draft generation (never auto-submitted).

Builds an ADES XML observation block from reduced observations.
Submission requires Bryan approval + MPC observatory code; this
module only drafts and validates fields.
"""
from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from dataclasses import dataclass


@dataclass
class Observation:
    designation: str
    obs_time_utc: str  # ISO, exposure midpoint
    ra_deg: float
    dec_deg: float
    mag: float | None = None
    band: str = "G"
    rms_arcsec: float | None = None


def residual_arcsec(obs: Observation, pred_ra_deg: float,
                    pred_dec_deg: float) -> float:
    dra = (obs.ra_deg - pred_ra_deg) * math.cos(math.radians(obs.dec_deg))
    return math.hypot(dra, obs.dec_deg - pred_dec_deg) * 3600.0


def draft_ades(observations: list[Observation], observatory_code: str,
               submitter: str = "") -> str:
    if not observatory_code or observatory_code == "XXX":
        raise ValueError("real MPC observatory code required for ADES draft")
    if len(observations) < 3:
        raise ValueError("MPC expects >=3 observations per object per night")
    root = ET.Element("ades", {"version": "2017"})
    obs_block = ET.SubElement(root, "obsBlock")
    header = ET.SubElement(obs_block, "obsContext")
    ET.SubElement(header, "observatory").text = observatory_code
    if submitter:
        ET.SubElement(header, "submitter").text = submitter
    data = ET.SubElement(obs_block, "obsData")
    for o in observations:
        el = ET.SubElement(data, "optical")
        ET.SubElement(el, "provID").text = o.designation
        ET.SubElement(el, "obsTime").text = o.obs_time_utc
        ET.SubElement(el, "ra").text = f"{o.ra_deg:.6f}"
        ET.SubElement(el, "dec").text = f"{o.dec_deg:.6f}"
        if o.mag is not None:
            ET.SubElement(el, "mag").text = f"{o.mag:.2f}"
            ET.SubElement(el, "band").text = o.band
        if o.rms_arcsec is not None:
            ET.SubElement(el, "rmsRA").text = f"{o.rms_arcsec:.2f}"
            ET.SubElement(el, "rmsDec").text = f"{o.rms_arcsec:.2f}"
    return ET.tostring(root, encoding="unicode", xml_declaration=True)
