"""Compare the board file's stackup with KiCad's live one (the `layers` list of the link's `link.stackup`)."""

from __future__ import annotations

import math

from .io.kicad import DEFAULT_EPS_R, DEFAULT_TAN_D, MM, combine_dielectric
from .model import Board

T_TOL_M = 0.5e-6  # thickness, copper and dielectric
EPS_TOL = 0.005
TAN_TOL = 1e-4
_TYPES = ("copper", "dielectric", "other")


def _num(v: object, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError(f"{what} must be a finite number")
    return float(v)


def _parse(kicad_layers: object) -> tuple[list[tuple[str, float]], list[list[tuple[float, float, float]]]]:
    """(copper (name, thickness m) in order, the dielectric sub-layers (m, eps_r, tan_d) between each pair of
    copper layers) or ValueError. Sub-layers without thickness are dropped and a non-positive eps_r reads as
    the default, as the importer does."""
    if not isinstance(kicad_layers, list):
        raise ValueError("stackup must be a list of layers")
    copper: list[tuple[str, float]] = []
    gaps: list[list[tuple[float, float, float]]] = []
    pending: list[tuple[float, float, float]] = []
    for k, layer in enumerate(kicad_layers):
        what = f"stackup[{k}]"
        if not isinstance(layer, dict):
            raise ValueError(f"{what} must be an object")
        name, typ = layer.get("name"), layer.get("type")
        if not isinstance(name, str):
            raise ValueError(f"{what}.name must be a string")
        if typ not in _TYPES:
            raise ValueError(f"{what}.type must be one of {', '.join(_TYPES)}")
        if typ == "copper":
            t = _num(layer.get("thickness_mm"), f"{what}.thickness_mm") * MM
            if copper:
                gaps.append(pending)
            pending = []
            copper.append((name, t))
        elif typ == "dielectric":
            parts = layer.get("parts")
            if not isinstance(parts, list):
                raise ValueError(f"{what}.parts must be a list")
            for j, p in enumerate(parts):
                pw = f"{what}.parts[{j}]"
                if not isinstance(p, dict):
                    raise ValueError(f"{pw} must be an object")
                t = _num(p.get("thickness_mm"), f"{pw}.thickness_mm") * MM
                eps = _num(p.get("epsilon_r"), f"{pw}.epsilon_r")
                tan = _num(p.get("loss_tangent"), f"{pw}.loss_tangent")
                if t > 0 and copper:
                    pending.append((t, eps if eps > 0 else DEFAULT_EPS_R, tan if tan >= 0 else DEFAULT_TAN_D))
    return copper, gaps


def _um(m: float) -> str:
    return f"{m * 1e6:.1f} µm"


def compare_stackup(board: Board, kicad_layers: list[dict]) -> list[str]:
    """Differences between the board file's stackup and KiCad's, as messages; empty when they agree. Raises
    ValueError for a malformed `kicad_layers`."""
    kc_copper, kc_gaps = _parse(kicad_layers)
    su = board.stackup
    file_names = [c.name for c in su.copper]
    kc_names = [n for n, _ in kc_copper]
    if file_names != kc_names:
        return [f"copper layers differ: {', '.join(file_names)} in the board file, {', '.join(kc_names)} in KiCad"]
    out: list[str] = []
    for c, (_, t) in zip(su.copper, kc_copper):
        if abs(c.thickness - t) > T_TOL_M:
            out.append(f"{c.name}: thickness {_um(c.thickness)} in the board file, {_um(t)} in KiCad")
    for i, (d, parts) in enumerate(zip(su.dielectrics, kc_gaps)):
        k = combine_dielectric(parts)
        where = f"dielectric between {file_names[i]} and {file_names[i + 1]}"
        if abs(d.thickness - k.thickness) > T_TOL_M:
            out.append(f"{where}: thickness {_um(d.thickness)} in the board file, {_um(k.thickness)} in KiCad")
        if abs(d.eps_r - k.eps_r) > EPS_TOL:
            out.append(f"{where}: εr {d.eps_r:.2f} in the board file, {k.eps_r:.2f} in KiCad")
        if abs(d.loss_tangent - k.loss_tangent) > TAN_TOL:
            out.append(f"{where}: tan δ {d.loss_tangent:.4f} in the board file, {k.loss_tangent:.4f} in KiCad")
    return out
