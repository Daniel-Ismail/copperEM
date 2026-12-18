"""Find decoupling capacitors between a rail and its reference net, grouped by value and package; with the rail
switch computed_mount_l, split each part's ESL into body ESL + mounting L computed from its geometry (spec 6.4)."""

from __future__ import annotations

import math
import re
from dataclasses import replace

from ..model import Board
from ..notes import CAUTION, Note
from .elements import Decap, parse_value, split_esl
from .mounting import mount_geometry, mount_inductance, mount_l_validated, pad_pitch_m
from .run import plane_layers

_PKG = re.compile(r"(0201|0402|0603|0805|1206|1210)")
ESL_BY_PKG = {"0201": 0.25e-9, "0402": 0.4e-9, "0603": 0.6e-9, "0805": 0.8e-9, "1206": 1.0e-9, "1210": 1.0e-9}
ESL_UNKNOWN_PKG = 1.0e-9
MOUNTING_L = 0.3e-9  # pads + vias to the planes, typical
ESR_DEFAULT = 0.020
DEFAULT_FIELDS = ("esr", "esl", "derate")  # model fields a detected group takes from defaults


def _natural(ref: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", ref)]


def _pkg(lib_id: str) -> str:
    m = _PKG.search(lib_id)
    return m.group(1) if m else "?"


def body_esl(board: Board, ref: str) -> float:
    """Body ESL of part `ref` from its package (ESL_BY_PKG): a default, unconfirmed."""
    fp = next((f for f in board.footprints if f.ref == ref), None)
    return ESL_BY_PKG.get(_pkg(fp.lib_id) if fp else "?", ESL_UNKNOWN_PKG)


def detect_decaps(board: Board, net: str, ref_net: str = "GND") -> list[Decap]:
    """Two-pad parts with one pad on `net` and one on `ref_net`. C is the board's value field;
    ESR, ESL and DC-bias derating are defaults (source 'default', unconfirmed) until the user or a
    cited datasheet replaces them."""
    by_ref: dict[str, list] = {}
    for p in board.pads:
        by_ref.setdefault(p.ref, []).append(p)
    fps = {f.ref: f for f in board.footprints}
    groups: dict[tuple[float, str], list[str]] = {}
    labels: dict[tuple[float, str], str] = {}
    for ref, pads in by_ref.items():
        if len(pads) != 2 or sorted(p.net for p in pads) != sorted([net, ref_net]):
            continue
        fp = fps.get(ref)
        if fp is None:
            continue
        c = parse_value(fp.value)
        if c is None:
            continue
        pkg = _pkg(fp.lib_id)
        key = (c, pkg)
        groups.setdefault(key, []).append(ref)
        labels[key] = fp.value
    out = []
    for (c, pkg), refs in sorted(groups.items(), key=lambda kv: _natural(sorted(kv[1], key=_natural)[0])):
        refs = sorted(refs, key=_natural)
        esl = ESL_BY_PKG.get(pkg, ESL_UNKNOWN_PKG) + MOUNTING_L
        out.append(Decap(f"{refs[0]} group {labels[(c, pkg)]} {pkg}", len(refs), c, ESR_DEFAULT, esl, 1.0, "default",
                         False, tuple(refs), DEFAULT_FIELDS))
    return out


# ---- split ESL: body + computed mounting L (spec 6.4) ------------------------------------------------------------

COINCIDE = "rail and return vias coincide (short?)"
SPLIT_ORDER = ("c", "esr", "esl_body", "mount", "derate")  # unconfirmed_fields of a split group, in this order
_AUTO = object()


def _coincide(g) -> bool:
    """A rail target and a return target that touch or overlap (centres no further apart than r_a + r_b: a net-to-net
    short, a DRC violation): the via pair has no real loop, its closed form gives ~0 or nonsense."""
    return any(math.hypot(a[0] - b[0], a[1] - b[1]) <= a[2] + b[2] for a in g.rail.targets_m for b in g.ret.targets_m)


def override_confirmed(o: dict) -> bool:
    """Whether a [[rail.decap]] override's values count as confirmed: its `confirmed` key, else its source (default
    "user") is user, vendor or datasheet. The rule for every override field (c_f, esr_ohm, esl_h, derate, esl_body_h)."""
    return bool(o.get("confirmed", str(o.get("source", "user")) in ("user", "vendor", "datasheet")))


def mount_record(board: Board, ref: str, net: str, ref_net: str, layers: tuple[str, str] | None,
                 group: str = "") -> dict:
    """Computed mounting L of decap `ref` as a wire record: {ref, group, mount_h, surface_h, via_h, dominant, formula,
    path_mm: {rail, ret} (mm, z down from the board top) or None, error, used_in_pdn (False here)}. On `error` (no
    plane pair, not locally connected, coincident vias, ...) the inductances are None; path_mm is kept when the
    geometry was found."""
    rec = {"ref": ref, "group": group, "mount_h": None, "surface_h": None, "via_h": None, "dominant": None,
           "formula": None, "path_mm": None, "error": None, "used_in_pdn": False}
    g, why = mount_geometry(board, ref, net, ref_net, layers)
    if g is None:
        rec["error"] = why
        return rec
    rec["path_mm"] = {"rail": [list(p) for p in g.rail.path_mm], "ret": [list(p) for p in g.ret.path_mm]}
    if _coincide(g):
        rec["error"] = COINCIDE
        return rec
    try:
        m = mount_inductance(g, pad_pitch_m(g))
    except Exception as e:  # noqa: BLE001 -- one odd part must not stop the rail's PDN
        rec["error"] = f"mounting L not computed: {type(e).__name__}: {e}"
        return rec
    if not (math.isfinite(m.total_h) and m.total_h > 0 and m.via_h > 0):
        rec["error"] = f"computed mounting L {m.total_h * 1e12:.3g} pH is not > 0 (rail and return vias coincide?)"
        return rec
    rec.update(mount_h=m.total_h, surface_h=m.surface_h, via_h=m.via_h, dominant=m.dominant, formula=m.formula)
    return rec


def mount_dicts(board: Board, net: str, ref_net: str, decaps: list[Decap], layers=_AUTO) -> list[dict]:
    """mount_record of every part of `decaps` (groups in order, parts in refs order), each marked used_in_pdn False.
    Independent of the switch computed_mount_l (the 3D view shows the loops of every project). `layers`: the plane
    pair (pdn.run.plane_layers), found here when not given."""
    if layers is _AUTO:
        layers = plane_layers(board, net, ref_net)
    return [mount_record(board, ref, net, ref_net, layers, d.name) for d in decaps for ref in d.refs]


def _ph(h: float) -> str:
    return f"{h * 1e12:.0f} pH"


def decaps_with_mounting(board: Board, spec, decaps: list[Decap]) -> tuple[list[Decap], list[dict], list[str]]:
    """With spec.computed_mount_l: (decaps with split ESL, mount records, warnings); otherwise (decaps, [], []).

    Each detected group gets esl_body = the project's body-ESL override (esl_body_h) when given, else the package
    table (an unconfirmed default), and mounts = the computed mounting L per part; a part whose L cannot be computed
    (no plane pair, not locally connected, coincident vias) gets the flat MOUNTING_L with a warning.
    unconfirmed_fields has esl_body and mount in place of esl; esl_body is confirmed only by an esl_body_h override
    whose source is confirmed (override_confirmed); mount is unconfirmed while mount_l_validated() is False or any part
    of the group fell back. A project override that gives a total ESL (esl_h) wins, also over esl_body_h: the group
    keeps it and no mounts (its records stay, used_in_pdn False, for comparison); one that gives only C, ESR, derate,
    esl_body_h or n keeps the computed mounts. An n other than the parts on the board gives every part the group's
    mean mount: those records get used_in_pdn True and mean_of_group True. Banks added by overrides (no refs) are
    unchanged."""
    if not spec.computed_mount_l:
        return decaps, [], []
    layers = plane_layers(board, spec.net, spec.ref_net)
    records = mount_dicts(board, spec.net, spec.ref_net, decaps, layers)
    by_ref = {r["ref"]: r for r in records}
    ok, why = mount_l_validated()
    warnings: list[str] = []
    if not ok:
        warnings.append(Note(f"computed mounting L unconfirmed: its validation cases fail: {why}", CAUTION))
    total_esl = {o.get("name") for o in spec.decap_overrides if "esl_h" in o}
    body_given = {o.get("name"): (float(o["esl_body_h"]), override_confirmed(o), str(o.get("source", "user")))
                  for o in spec.decap_overrides if "esl_body_h" in o}
    out, fallbacks = [], []
    for d in decaps:
        if not d.refs or d.name in total_esl:
            out.append(d)
            continue
        ms = []
        for ref in d.refs:
            rec = by_ref[ref]
            if rec["error"] is None:
                rec["used_in_pdn"] = True
                ms.append(rec["mount_h"])
            else:
                ms.append(MOUNTING_L)
                fallbacks.append(rec)
        fell_back = any(by_ref[r]["error"] is not None for r in d.refs)
        if d.n != len(ms):  # the project overrides the count: the parts on the board give the group's mean
            mean = sum(ms) / len(ms)
            warnings.append(Note(f"{d.name}: n = {d.n} overrides the {len(ms)} parts on the board: each part gets "
                                 f"their mean mounting L, {_ph(mean)}", CAUTION))
            ms = [mean] * d.n
            for ref in d.refs:
                by_ref[ref].update(used_in_pdn=True, mean_of_group=True)
        body, body_ok, src = body_given.get(d.name, (body_esl(board, d.refs[0]), False, d.source))
        fields = tuple(f for f in SPLIT_ORDER if f in d.unconfirmed_fields or (f == "esl_body" and not body_ok)
                       or (f == "mount" and (not ok or fell_back)))
        out.append(replace(d, esl=split_esl(body, tuple(ms)), esl_body=body, mounts=tuple(ms), source=src,
                           unconfirmed_fields=fields, confirmed=not fields))
    if layers is None and fallbacks:
        warnings.append(Note(f"mounting L: no plane pair for {spec.net}/{spec.ref_net}: flat default "
                             f"{_ph(MOUNTING_L)} used for every decap ({len(fallbacks)} parts)", CAUTION))
    else:
        warnings += [Note(f"{r['ref']}: mounting L not computed ({r['error']}): flat default {_ph(MOUNTING_L)} used",
                          CAUTION) for r in fallbacks]
    return out, records, warnings
