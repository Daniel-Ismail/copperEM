"""Project file (TOML): which board, which rails, which loads and limits. Version 1, 2 when it has a power tree, 3
when it has signal integrity settings, 4 when a load current is a suggestion nobody has confirmed: an engine that does not
know them must refuse the file, not drop them and sign the board off without them."""

from __future__ import annotations

import hashlib
import math
import os
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .power.tree import PowerTree
    from .si.spec import SiSpec

SUPPORTED_VERSION = 1
TREE_VERSION = 2  # of a file with a [tree] table (emsolver.power)
SI_VERSION = 3  # of a file with an [si] table (emsolver.si), with or without a [tree]
ASSUMED_VERSION = 4  # of a file with an `assumed` sink, with or without the others
PLANE_MODELS = ("2d", "cavity")  # per rail: the 2D plane model (default) or the legacy lumped node + rectangle cavity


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
    gnd_in_budget: bool = False  # budget = rail drop + GND rise of this rail's own return
    # decap mounting inductance from geometry instead of the flat default (the legacy model's switch); None: not set
    # (off), False: set off by the user (the plane model then notes that the switch does not apply to it, R12.9)
    computed_mount_l: bool | None = None
    plane_model: str = "2d"  # PLANE_MODELS: "2d" the plane model, "cavity" the legacy model (and its switches)
    # the plane model's local field solve of two-pad decaps on their plate (design 2026-12-23-plate-field-solve §10):
    # the project's [pdn] local_two_pad, given to every rail (load_project); a two-pad part in the relief form is in
    # the correction set either way, and is not corrected with it off
    local_two_pad: bool = True
    # the part whose ref_net pads take this rail's return current: the regulator, for a source without a pad there (a
    # buck's inductor, a 0R link); "": the source itself (dc.return_net)
    return_ref: str = ""
    # the lowest current of a sink, A, by ref (0 where not given): what the power tree's worst case may take a load down to
    sink_min: dict[str, float] = field(default_factory=dict)
    # where a sink's current came from, by ref, while it is a suggestion the user has not confirmed: no sign-off with one
    assumed: dict[str, str] = field(default_factory=dict)

    def settings(self) -> dict:
        return {"net": self.net, "ref_net": self.ref_net, "voltage": self.voltage, "ripple_pct": self.ripple_pct,
                "budget_pct": self.budget_pct, "load_step_a": self.load_step_a, "fmax_hz": self.fmax_hz,
                "temp_c": self.temp_c, "source": self.source_ref, "sinks": [list(s) for s in self.sinks],
                "port": self.port_ref, "vrm": list(self.vrm) if self.vrm else None,
                "decap_overrides": self.decap_overrides, "gnd_in_budget": self.gnd_in_budget,
                "computed_mount_l": bool(self.computed_mount_l), "plane_model": self.plane_model,
                **({} if self.local_two_pad else {"local_two_pad": False}),  # only when off: settings as before
                **({"return_source": self.return_ref} if self.return_ref else {}),  # only when given
                **({"sink_min": dict(self.sink_min)} if self.sink_min else {}),
                **({"assumed": dict(self.assumed)} if self.assumed else {})}


@dataclass(frozen=True)
class Project:
    path: Path
    sha256: str
    board_path: Path
    rails: list[RailSpec]
    overrides: dict[str, str]
    view3d: dict = field(default_factory=dict)  # the optional [view3d] table; the app owns it
    plane_model_defaulted: list[str] = field(default_factory=list)  # nets of the rails whose file has no plane_model
    tree: PowerTree | None = None  # the power tree, when the project has one
    si: SiSpec | None = None  # the signal integrity settings, when the project has them
    jumpers: dict[str, str] = field(default_factory=dict)  # ref -> one of JUMPER_STATES: on the real board, as the user set it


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


def _rail_where(r: dict, i: int) -> str:
    """How a refusal names the i-th [[rail]] table, from 1."""
    return f"rail {i} ({r.get('net', '?')})"


def load_project(path: str | Path) -> Project:
    path = Path(path).resolve()
    raw = path.read_bytes()
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ProjectError(f"{path.name}: {e}") from e
    version = data.get("version")
    if isinstance(version, bool) or version not in (SUPPORTED_VERSION, TREE_VERSION, SI_VERSION, ASSUMED_VERSION):
        raise ProjectError(f"{path.name}: project file version {version} is not supported "
                           f"(this engine reads versions {SUPPORTED_VERSION} to {ASSUMED_VERSION})")
    if "si" in data and version < SI_VERSION:
        raise ProjectError(f"{path.name}: a project with an [si] table must have version = {SI_VERSION}")
    if "tree" in data and version < TREE_VERSION:
        raise ProjectError(f"{path.name}: a project with a [tree] table must have version = {TREE_VERSION}")
    if not isinstance(data.get("board"), str):
        raise ProjectError(f"{path.name}: missing 'board' (path to the .kicad_pcb file)")
    board_path = (path.parent / data["board"]).resolve()
    raw_rails = data.get("rail", [])
    for i, r in enumerate(raw_rails, start=1):
        if isinstance(r, dict) and "local_two_pad" in r:
            raise ProjectError(f"{_rail_where(r, i)}: 'local_two_pad' is a project setting: put it in the [pdn] "
                               "table")
    two_pad = _pdn_table(data.get("pdn", {}))
    rails = [replace(rail_spec_from_dict(r, i), local_two_pad=two_pad) for i, r in enumerate(raw_rails, start=1)]
    if version < ASSUMED_VERSION and (bad := [s.net for s in rails if s.assumed]):
        raise ProjectError(f"{path.name}: {bad[0]} has an 'assumed' load current, so the file must have version = {ASSUMED_VERSION}")
    overrides = dict(data.get("classify", {}).get("overrides", {}))
    view3d = parse_view3d(data["view3d"]) if "view3d" in data else {}
    defaulted = [spec.net for spec, r in zip(rails, raw_rails) if "plane_model" not in r]
    return Project(path, hashlib.sha256(raw).hexdigest(), board_path, rails, overrides, view3d, defaulted,
                   parse_tree(data["tree"]) if "tree" in data else None, parse_si(data["si"]) if "si" in data else None,
                   parse_jumpers(data.get("jumpers", {})))


def parse_tree(d) -> PowerTree:
    from .power.tree import TreeError, tree_from_dict

    try:
        return tree_from_dict(d)
    except TreeError as e:
        raise ProjectError(str(e)) from e


def parse_si(d) -> SiSpec:
    from .si.spec import SiError, si_from_dict

    try:
        return si_from_dict(d)
    except SiError as e:
        raise ProjectError(str(e)) from e


JUMPER_STATES = ("open", "bridged", "1-2", "2-3")


def parse_jumpers(v) -> dict[str, str]:
    """The [jumpers] table: each jumper as it is on the real board."""
    if not isinstance(v, dict):
        raise ProjectError("[jumpers]: must be a table such as JP1 = \"bridged\"")
    for ref, state in v.items():
        if state not in JUMPER_STATES:
            raise ProjectError(f"[jumpers]: {ref} must be \"open\", \"bridged\", or \"1-2\" or \"2-3\" for a jumper between "
                               f"three nets, got {state!r}")
    return dict(v)


def _pdn_table(v) -> bool:
    """The [pdn] table's local_two_pad (default true): its only key, a bool."""
    if not isinstance(v, dict):
        raise ProjectError("[pdn]: must be a table")
    for k in v:
        if k != "local_two_pad":
            raise ProjectError(f"[pdn]: unknown setting {k!r}")
    two_pad = v.get("local_two_pad", True)
    if not isinstance(two_pad, bool):
        raise ProjectError(f"[pdn]: 'local_two_pad' must be true or false, got {two_pad!r}")
    return two_pad


_VIEW3D_SHOW = ("current", "return", "loops")


def parse_view3d(v) -> dict:
    """Validate the [view3d] table. Known keys are type-checked; unknown keys are the app's and kept verbatim."""
    if not isinstance(v, dict):
        raise ProjectError("view3d: must be a table")
    out = dict(v)
    if "rail" in v and not isinstance(v["rail"], str):
        raise ProjectError(f"view3d.rail: must be a net name (string), got {v['rail']!r}")
    if "region_mm" in v:
        r = v["region_mm"]
        if (not isinstance(r, (list, tuple)) or len(r) != 4
                or any(isinstance(x, bool) or not isinstance(x, (int, float)) for x in r)):
            raise ProjectError(f"view3d.region_mm: must be four numbers [x0, y0, x1, y1] in mm, got {r!r}")
        out["region_mm"] = [float(x) for x in r]
    if "z_scale" in v:
        out["z_scale"] = _num(v, "z_scale", "view3d.z_scale")
    if "show" in v:
        sh = v["show"]
        if not isinstance(sh, dict):
            raise ProjectError(f"view3d.show: must be a table of true/false, got {sh!r}")
        for k in _VIEW3D_SHOW:
            if k in sh and not isinstance(sh[k], bool):
                raise ProjectError(f"view3d.show.{k}: must be true or false, got {sh[k]!r}")
    if "return_mode" in v and v["return_mode"] not in ("rail", "all"):
        raise ProjectError(f"view3d.return_mode: must be \"rail\" or \"all\", got {v['return_mode']!r}")
    if "peeled" in v:
        p = v["peeled"]
        if not isinstance(p, (list, tuple)) or any(not isinstance(x, str) for x in p):
            raise ProjectError(f"view3d.peeled: must be a list of layer names, got {p!r}")
        out["peeled"] = list(p)
    return out


def rail_spec_from_dict(r: dict, i: int = 1) -> RailSpec:
    """One [[rail]] table (also the JSON shape the RPC server accepts)."""
    where = _rail_where(r, i)
    if not isinstance(r.get("net"), str):
        raise ProjectError(f"{where}: missing 'net'")
    voltage = _num(r, "voltage", where)
    src = _ref(r, "source", where)
    sinks_raw = r.get("sinks")
    if not isinstance(sinks_raw, list) or not sinks_raw:
        raise ProjectError(f"{where}: missing 'sinks' (a list like [{{ ref = \"U1\", current_a = 2.0 }}])")
    sinks, sink_min, assumed = [], {}, {}
    for s in sinks_raw:
        if not isinstance(s, dict) or not isinstance(s.get("ref"), str):
            raise ProjectError(f"{where}: each sink needs a 'ref'")
        sinks.append((s["ref"], _num(s, "current_a", f"{where} sink {s['ref']}")))
        if sinks[-1][1] < 0:
            raise ProjectError(f"{where} sink {s['ref']}: 'current_a' must be >= 0 (current drawn by the load, A)")
        if s.get("min_a") is not None:
            low = _num(s, "min_a", f"{where} sink {s['ref']}")
            if not 0 <= low <= sinks[-1][1]:
                raise ProjectError(f"{where} sink {s['ref']}: 'min_a' must be between 0 and 'current_a'")
            if low:
                sink_min[s["ref"]] = low
        if s.get("assumed") is not None:
            if not isinstance(s["assumed"], str) or not s["assumed"].strip():
                raise ProjectError(f"{where} sink {s['ref']}: 'assumed' must say where the current comes from")
            assumed[s["ref"]] = s["assumed"]
    total = sum(c for _, c in sinks)
    if total <= 0:
        raise ProjectError(f"{where}: every sink current is 0 A: give each load its current_a (A)")
    flags = {}
    # computed_mount_l: None when not given; local_two_pad: the RPC shape's (a project file's is its [pdn] table's)
    for k, default in (("gnd_in_budget", False), ("computed_mount_l", None), ("local_two_pad", True)):
        if k in r and not isinstance(r[k], bool):
            raise ProjectError(f"{where}: '{k}' must be true or false, got {r[k]!r}")
        flags[k] = r.get(k, default)
    vrm = None
    if "vrm" in r:
        v = r["vrm"]
        vrm = (_num(v, "r_ohm", f"{where} vrm"), _num(v, "l_h", f"{where} vrm"), str(v.get("source", "user")))
    load_step = _num(r, "load_step_a", where, 0.5 * total)
    if load_step <= 0:
        raise ProjectError(f"{where}: 'load_step_a' must be > 0 (it sets Z_target = voltage x ripple / step)")
    plane_model = r.get("plane_model", "2d")
    if plane_model not in PLANE_MODELS:
        raise ProjectError(f"{where}: 'plane_model' must be \"2d\" or \"cavity\", got {plane_model!r}")
    return RailSpec(
        net=r["net"], voltage=voltage, source_ref=src, sinks=sinks, ref_net=str(r.get("ref_net", "GND")),
        ripple_pct=_num(r, "ripple_pct", where, 3.0), budget_pct=_num(r, "budget_pct", where, 3.0),
        load_step_a=load_step, fmax_hz=_num(r, "fmax_hz", where, 100e6),
        temp_c=_num(r, "temp_c", where, 20.0), port_ref=_ref(r, "port", where, required=False) or sinks[0][0],
        vrm=vrm, decap_overrides=_decap_overrides(r.get("decap", []), where), plane_model=plane_model,
        return_ref=_ref(r, "return_source", where, required=False), sink_min=sink_min, assumed=assumed, **flags)


def _decap_overrides(raw, where: str) -> list[dict]:
    """The [[rail.decap]] list, kept as written. esl_body_h (body ESL of one part, H; used by the legacy model with the
    switch computed_mount_l, by the plane model always) must be a positive finite number."""
    if not isinstance(raw, list):
        raise ProjectError(f"{where}: 'decap' must be a list of tables")
    for o in raw:
        if isinstance(o, dict) and "esl_body_h" in o:
            name = o.get("name", "?")
            v = _num(o, "esl_body_h", f"{where} decap {name}")
            if not (math.isfinite(v) and v > 0):
                raise ProjectError(f"{where} decap {name}: 'esl_body_h' must be a positive finite inductance (H), "
                                   f"got {o['esl_body_h']!r}")
    return list(raw)


def board_ref(board: Path, project_dir: Path) -> str:
    try:
        return Path(os.path.relpath(board, project_dir)).as_posix()
    except ValueError:
        # Windows: no relative path between drives, so keep the absolute board path.
        return board.as_posix()


def project_to_dict(p: Project) -> dict:
    """Plain-dict form of a project: the board path relative to the project file, rails in RPC shape (each with its
    plane_model, the default included), overrides."""
    from .power.tree import tree_to_dict
    from .si.spec import si_to_dict

    return {"board": board_ref(p.board_path, p.path.parent), **({"tree": tree_to_dict(p.tree)} if p.tree else {}),
            **({"si": si_to_dict(p.si)} if p.si else {}),
            **({"jumpers": dict(p.jumpers)} if p.jumpers else {}),
            "rails": [dict(_rail_to_dict(r), plane_model=r.plane_model) for r in p.rails],
            "overrides": dict(p.overrides), "view3d": dict(p.view3d) if p.view3d else None}


def _rail_to_dict(r: RailSpec) -> dict:
    d: dict = {"net": r.net, "ref_net": r.ref_net, "voltage": r.voltage, "ripple_pct": r.ripple_pct,
               "budget_pct": r.budget_pct, "load_step_a": r.load_step_a, "fmax_hz": r.fmax_hz, "temp_c": r.temp_c,
               "source": {"ref": r.source_ref}, "sinks": [{"ref": ref, "current_a": a, **({"min_a": r.sink_min[ref]} if ref in r.sink_min else {}),
                                                          **({"assumed": r.assumed[ref]} if ref in r.assumed else {})}
                                                         for ref, a in r.sinks],
               "port": {"ref": r.port_ref}}
    if r.return_ref:
        d["return_source"] = {"ref": r.return_ref}
    if r.gnd_in_budget:
        d["gnd_in_budget"] = True
    if r.computed_mount_l:
        d["computed_mount_l"] = True
    if r.plane_model != "2d":  # written only when not the default
        d["plane_model"] = r.plane_model
    if not r.local_two_pad:  # the RPC shape only: save_project writes it to the [pdn] table
        d["local_two_pad"] = False
    if r.vrm:
        d["vrm"] = {"r_ohm": r.vrm[0], "l_h": r.vrm[1], "source": r.vrm[2]}
    if r.decap_overrides:
        d["decap"] = [dict(x) for x in r.decap_overrides]
    return d


_ESC = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\t": "\\t", "\n": "\\n", "\f": "\\f", "\r": "\\r"}


def _toml_str(s: str) -> str:
    out = []
    for ch in s:
        if ch in _ESC:
            out.append(_ESC[ch])
        elif ord(ch) < 0x20 or ord(ch) == 0x7F:
            out.append(f"\\u{ord(ch):04X}")
        else:
            out.append(ch)
    return '"' + "".join(out) + '"'


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if v != v:
            return "nan"
        if v in (float("inf"), float("-inf")):
            return "inf" if v > 0 else "-inf"
        return repr(v)
    if isinstance(v, str):
        return _toml_str(v)
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{_toml_str(str(k))} = {_toml_value(x)}" for k, x in v.items()) + " }"
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    raise ProjectError(f"cannot write a {type(v).__name__} value to the project file: {v!r}")


def _toml_table(lines: list[str], d: dict) -> None:
    for k, v in d.items():
        lines.append(f"{_toml_str(str(k))} = {_toml_value(v)}")


def save_project(path: str | Path, board: str, rails: list[dict], overrides: dict[str, str],
                 view3d: dict | None = None, tree: dict | None = None,
                 si: dict | None = None, jumpers: dict[str, str] | None = None) -> str:
    """Write a project file atomically and return its SHA-256: version 1, 2 with a power tree, 3 with signal integrity
    settings, 4 with an assumed load current. Bad rails, [view3d], [tree], [si] or [jumpers] raise ProjectError first."""
    if not isinstance(board, str) or not board:
        raise ProjectError("board: path to the .kicad_pcb file is required")
    specs = [rail_spec_from_dict(r, i) for i, r in enumerate(rails, start=1)]
    v3 = parse_view3d(view3d) if view3d else {}
    power = parse_tree(tree) if tree else None
    signals = parse_si(si) if si else None
    signals = signals if signals and signals != type(signals)() else None  # nothing set: the file stays as without it
    links_set = parse_jumpers(jumpers or {})
    lines = [f"version = {ASSUMED_VERSION if any(x.assumed for x in specs) else SI_VERSION if signals else TREE_VERSION if power else SUPPORTED_VERSION}", f"board = {_toml_str(board)}", "", "[classify.overrides]"]
    _toml_table(lines, overrides)
    if links_set:
        lines += ["", "[jumpers]"]
        _toml_table(lines, links_set)
    if not all(spec.local_two_pad for spec in specs):  # a project setting: any rail off turns it off
        lines += ["", "[pdn]", "local_two_pad = false"]
    for r, spec in zip(rails, specs):
        d = _rail_to_dict(spec)
        vrm, decap = d.pop("vrm", None), d.pop("decap", [])
        d.pop("local_two_pad", None)  # in [pdn]
        lines += ["", "[[rail]]"]
        _toml_table(lines, d)
        if vrm:
            lines += ["", "[rail.vrm]"]
            _toml_table(lines, vrm)
        for dc in decap:
            lines += ["", "[[rail.decap]]"]
            _toml_table(lines, dc)
    if power:
        from .power.tree import tree_to_dict

        d = tree_to_dict(power)
        convs, links = d.pop("converters"), d.pop("links")
        lines += ["", "[tree]"]
        _toml_table(lines, d)
        for name, tables in (("converters", convs), ("links", links)):
            for t in tables:
                lines += ["", f"[[tree.{name}]]"]
                _toml_table(lines, t)
    if signals:
        from .si.spec import si_to_dict

        d = si_to_dict(signals)
        lists = {k: d.pop(k) for k in ("targets", "groups", "accepted")}
        lines += ["", "[si]"]
        _toml_table(lines, d)
        for name, tables in lists.items():
            for t in tables:
                lines += ["", f"[[si.{name}]]"]
                _toml_table(lines, t)
    if v3:
        lines += ["", "[view3d]"]
        _toml_table(lines, v3)
    data = ("\n".join(lines) + "\n").encode("utf-8")
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return hashlib.sha256(data).hexdigest()
