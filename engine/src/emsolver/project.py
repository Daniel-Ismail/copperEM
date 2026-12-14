"""Project file (TOML, version 1): which board, which rails, which loads and limits."""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

SUPPORTED_VERSION = 1


class ProjectError(ValueError):
    pass


@dataclass(frozen=True)
class RailSpec:
    net: str
    voltage: float
    source_ref: str
    sinks: list[tuple[str, float]]
    ref_net: str = "GND"
    ripple_pct: float = 3.0
    budget_pct: float = 3.0
    load_step_a: float = 0.0
    fmax_hz: float = 100e6
    temp_c: float = 20.0
    port_ref: str = ""
    vrm: tuple[float, float, str] | None = None  # (R ohm, L H, source)
    decap_overrides: list[dict] = field(default_factory=list)

    def settings(self) -> dict:
        return {"net": self.net, "ref_net": self.ref_net, "voltage": self.voltage, "ripple_pct": self.ripple_pct,
                "budget_pct": self.budget_pct, "load_step_a": self.load_step_a, "fmax_hz": self.fmax_hz,
                "temp_c": self.temp_c, "source": self.source_ref, "sinks": [list(s) for s in self.sinks],
                "port": self.port_ref, "vrm": list(self.vrm) if self.vrm else None,
                "decap_overrides": self.decap_overrides}


@dataclass(frozen=True)
class Project:
    path: Path
    sha256: str
    board_path: Path
    rails: list[RailSpec]
    overrides: dict[str, str]


def _num(d: dict, key: str, where: str, default=None) -> float:
    if key not in d:
        if default is None:
            raise ProjectError(f"{where}: missing '{key}'")
        return default
    v = d[key]
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ProjectError(f"{where}: '{key}' must be a number, got {v!r}")
    return float(v)


def _ref(d: dict, key: str, where: str, required: bool = True) -> str:
    v = d.get(key)
    if v is None:
        if required:
            raise ProjectError(f"{where}: missing '{key}'")
        return ""
    if not isinstance(v, dict) or not isinstance(v.get("ref"), str):
        raise ProjectError(f"{where}: '{key}' must look like {{ ref = \"U1\" }}")
    return v["ref"]


def load_project(path: str | Path) -> Project:
    path = Path(path).resolve()
    raw = path.read_bytes()
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ProjectError(f"{path.name}: {e}") from e
    if data.get("version") != SUPPORTED_VERSION:
        raise ProjectError(f"{path.name}: project file version {data.get('version')} is not supported "
                           f"(this engine reads version {SUPPORTED_VERSION})")
    if not isinstance(data.get("board"), str):
        raise ProjectError(f"{path.name}: missing 'board' (path to the .kicad_pcb file)")
    board_path = (path.parent / data["board"]).resolve()
    rails = [rail_spec_from_dict(r, i) for i, r in enumerate(data.get("rail", []), start=1)]
    overrides = dict(data.get("classify", {}).get("overrides", {}))
    return Project(path, hashlib.sha256(raw).hexdigest(), board_path, rails, overrides)


def rail_spec_from_dict(r: dict, i: int = 1) -> RailSpec:
    """One [[rail]] table (also the JSON shape the RPC server accepts)."""
    where = f"rail {i} ({r.get('net', '?')})"
    if not isinstance(r.get("net"), str):
        raise ProjectError(f"{where}: missing 'net'")
    voltage = _num(r, "voltage", where)
    src = _ref(r, "source", where)
    sinks_raw = r.get("sinks")
    if not isinstance(sinks_raw, list) or not sinks_raw:
        raise ProjectError(f"{where}: missing 'sinks' (a list like [{{ ref = \"U1\", current_a = 2.0 }}])")
    sinks = []
    for s in sinks_raw:
        if not isinstance(s, dict) or not isinstance(s.get("ref"), str):
            raise ProjectError(f"{where}: each sink needs a 'ref'")
        sinks.append((s["ref"], _num(s, "current_a", f"{where} sink {s['ref']}")))
        if sinks[-1][1] < 0:
            raise ProjectError(f"{where} sink {s['ref']}: 'current_a' must be >= 0 (current drawn by the load, A)")
    total = sum(c for _, c in sinks)
    if total <= 0:
        raise ProjectError(f"{where}: every sink current is 0 A: give each load its current_a (A)")
    vrm = None
    if "vrm" in r:
        v = r["vrm"]
        vrm = (_num(v, "r_ohm", f"{where} vrm"), _num(v, "l_h", f"{where} vrm"), str(v.get("source", "user")))
    load_step = _num(r, "load_step_a", where, 0.5 * total)
    if load_step <= 0:
        raise ProjectError(f"{where}: 'load_step_a' must be > 0 (it sets Z_target = voltage x ripple / step)")
    return RailSpec(
        net=r["net"], voltage=voltage, source_ref=src, sinks=sinks, ref_net=str(r.get("ref_net", "GND")),
        ripple_pct=_num(r, "ripple_pct", where, 3.0), budget_pct=_num(r, "budget_pct", where, 3.0),
        load_step_a=load_step, fmax_hz=_num(r, "fmax_hz", where, 100e6),
        temp_c=_num(r, "temp_c", where, 20.0), port_ref=_ref(r, "port", where, required=False) or sinks[0][0],
        vrm=vrm, decap_overrides=list(r.get("decap", [])))
