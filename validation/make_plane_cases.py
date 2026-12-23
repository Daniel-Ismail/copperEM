"""Write engine/src/emsolver/pdn/plane_cases.json: the references of plane_model_validated()'s reduced cases (spec §8
cases 1, 3, 4, 4b, 8; rulings P5, R11.3), from this suite's own references, for the geometry the gate runs
(emsolver.pdn.plane.validated.CASE_GEOMETRY):

    python3 validation/make_plane_cases.py

- 1: pdn/cavity.py's modal sum (z_cavity, transfer_map; full Z') at the port and the observation square;
- 3: segmentation of analytic rectangles (segmentation.py, n_edge converged), the plane capacitance taken out;
- 4: the two analytic cavities joined through the stitches (plane_references.StitchedCavities), the same;
- 4b: the DC solver's VDD + GND plate resistance between the two via barrels (plane_references.dc_plate_resistance);
- 8: the legacy model with its plane capacitance as lossy as its modal sum (plane_references.legacy_reference),
  nominal and at the (ESL x 1.2, derate x 0.8) corner.

Every gate frequency must lie more than NEAR (5 %) in f from every peak and dip of its reference |Z| (on a fine grid):
asserted here. validation/test_plane_mount.py regenerates these values and checks the file has not drifted.
Complex values are [re, im] pairs. Cases 2 (closed form), 5, 5b, 9 and 9a (FastHenry, mount_l_cases.json: 9 and 9a
the copper-path cases, "path_cases") are not here.
"""

from __future__ import annotations

import functools
import json
import math
import sys
from pathlib import Path

import numpy as np
from cases import plane_pair_board, plane_shape, shape_board, six_layer_gnd_vdd_gnd
from plane_references import StitchedCavities, dc_plate_resistance, legacy_reference
from segmentation import Joint, Material, Rect, segment_z_converged, via_square
from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from emsolver.constants import MU0
from emsolver.pdn.cavity import CavityPlane, transfer_map, z_cavity
from emsolver.pdn.elements import Decap, Vrm
from emsolver.pdn.plane.cavities import find_cavities
from emsolver.pdn.plane.ports import find_ports
from emsolver.pdn.plane.validated import CASE_GEOMETRY, CASES_FILE
from emsolver.pdn.run import find_plane_and_layers
from emsolver.project import RailSpec

JSON_PATH = Path(__file__).resolve().parents[1] / "engine" / "src" / "emsolver" / "pdn" / CASES_FILE
NEAR = 0.05  # a gate frequency is off resonance: more than this (relative) from every peak and dip of the reference
FINE_PER_DECADE = 400


def _off_resonance(name: str, f: list[float], mag_of) -> None:
    """Assert every f is more than NEAR from each interior local extremum of mag_of on a fine grid over f's span."""
    fine = np.logspace(math.log10(min(f) / 1.1), math.log10(max(f) * 1.1),
                       int(FINE_PER_DECADE * math.log10(max(f) / min(f) * 1.21)) + 1)
    mag = np.asarray(mag_of(fine))
    for row in mag.reshape(len(fine), -1).T:
        inner = row[1:-1]
        ext = fine[1:-1][((inner > row[:-2]) & (inner > row[2:])) | ((inner < row[:-2]) & (inner < row[2:]))]
        for fk in f:
            assert np.all(np.abs(fk / ext - 1) > NEAR), f"case {name}: {fk:g} Hz within {NEAR:.0%} of {ext}"


def _pairs(z: np.ndarray) -> list:
    """Complex array as nested [re, im] lists."""
    z = np.asarray(z, dtype=np.complex128)
    return np.stack([z.real, z.imag], axis=-1).tolist()


def case_1(g: dict) -> dict:
    p = CavityPlane(g["a"], g["b"], g["d"], g["eps_r"], g["tan_d"], tuple(g["port"]), g["w"], t_cu=g["t_cu"])

    def ref(f):
        xs, ys = np.array([g["obs"][0]]), np.array([g["obs"][1]])
        tr = [transfer_map(p, fk, xs, ys, g["w"], full_zs=g["full_zs"])[0, 0] for fk in f]
        return np.stack([z_cavity(p, np.asarray(f), full_zs=g["full_zs"]), np.array(tr)], axis=1)

    _off_resonance("1", g["f"], lambda f: np.abs(ref(f)))
    return {"z": _pairs(ref(g["f"]))}


def _close(a, b) -> bool:
    return bool(np.allclose(np.asarray(a, dtype=float), np.asarray(b, dtype=float), rtol=1e-12, atol=1e-15))


def _l_shape(g: dict) -> tuple[list[Rect], list[Joint], list[tuple[float, float, float]], Material, float]:
    """Case 3's L (segmentation pieces), after checking the gate's hand-made L is validation case 3's board: the
    outline of cases.plane_shape("L"), and find_ports on cases.shape_board giving the gate's via nodes."""
    rects, joints, xy = plane_shape("L")
    outline = unary_union([box(*r) for r in rects])
    assert outline.symmetric_difference(Polygon(g["outline"])).area < 1e-12, "case 3: not the L of plane_shape"
    board = shape_board("L", d=g["d"], eps_r=g["eps_r"], tan_d=g["tan_d"], t_cu=g["t_cu"])
    cavs, _ = find_cavities(board, "VDD", "GND")
    ports, stitches, _ = find_ports(board, RailSpec("VDD", 1.0, "", []), cavs, ["P1", "P2"])
    assert len(cavs) == 1 and not stitches and math.isclose(cavs[0].area, outline.area, rel_tol=1e-12)
    cav = cavs[0]
    assert _close([cav.d, cav.eps_r, cav.tan_d, cav.t_upper], [g["d"], g["eps_r"], g["tan_d"], g["t_cu"]])
    assert [len(p.nodes) for p in ports] == [1, 1]
    assert _close([p.nodes[0].xy for p in ports], g["ports"]) and _close([p.nodes[0].r for p in ports], [g["r"]] * 2)
    mat = Material(g["d"], g["eps_r"], g["tan_d"], g["t_cu"], full_zs=True)
    return [Rect(*r) for r in rects], [Joint(*j) for j in joints], [(x, y, via_square(g["r"])) for x, y in xy], mat, \
        float(outline.area)


def case_3(g: dict) -> dict:
    rects, joints, ports, mat, area = _l_shape(g)
    model, history = segment_z_converged(rects, joints, ports, np.array(g["f"]), material=mat)

    def ref(f):
        z = model.z(np.asarray(f)) - mat.mode00(np.asarray(f), area)[:, None, None]
        return np.stack([z[:, 0, 0], z[:, 1, 0], z[:, 1, 1]], axis=1)

    _off_resonance("3", g["f"], lambda f: np.abs(ref(f)))
    return {"z": _pairs(ref(g["f"])), "n_edge": history[-1][0]}


def case_4(g: dict) -> dict:
    """After checking the gate's hand-made case 4 is validation case 4's board (cases.six_layer_gnd_vdd_gnd with P1 on
    F.Cu, P2 on B.Cu): find_ports gives the gate's port nodes and stitches, their signs and plate segment."""
    mat = Material(g["d"], g["eps_r"], g["tan_d"], g["t_cu"], full_zs=True)
    r = g["r"]
    plate_l = MU0 * g["t_cu"] / (2 * math.pi) * math.log((r + g["antipad_fallback"]) / r)
    parts = [{"ref": ref, "kind": "decap", "at": tuple(at), "pins": [(0.0, 0.0, "VDD", True)], "pkg": "", "layer": side}
             for ref, at, side in (("P1", g["p1"], "F.Cu"), ("P2", g["p2"], "B.Cu"))]
    board = six_layer_gnd_vdd_gnd(a=g["a"], b=g["b"], d=g["d"], eps_r=g["eps_r"],
                                  stitch=[tuple(x) for x in g["stitch"]], parts=parts)
    cavs, _ = find_cavities(board, "VDD", "GND")
    ports, stitches, _ = find_ports(board, RailSpec("VDD", 1.0, "", []), cavs, ["P1", "P2"])
    assert _close([(c.d, c.eps_r, c.tan_d, c.t_upper, c.t_lower) for c in cavs],
                  [(g["d"], g["eps_r"], g["tan_d"], g["t_cu"], g["t_cu"])] * 2)
    assert [[(n.cavity, n.sign, n.r) for n in p.nodes] for p in ports] == [[(0, 1, r)], [(1, 1, r)]]
    assert _close([p.nodes[0].xy for p in ports], [g["p1"], g["p2"]])
    assert sorted(st.nodes[0].xy for st in stitches) == sorted(tuple(x) for x in g["stitch"])
    for st in stitches:
        assert [(n.cavity, n.sign, n.r) for n in st.nodes] == [(0, 1, r), (1, -1, r)] and st.run in ((), (0, 0))
        assert _close(st.plate_l, [plate_l])
    model = StitchedCavities(g["a"], g["b"], mat, tuple(g["p1"]), tuple(g["p2"]), [tuple(s) for s in g["stitch"]], r,
                             plate_l)

    def ref(f):
        z = model.z(np.asarray(f)) - mat.mode00(np.asarray(f), 2 * g["a"] * g["b"])[:, None, None]
        return np.stack([z[:, 0, 0], z[:, 1, 0], z[:, 1, 1]], axis=1)

    _off_resonance("4", g["f"], lambda f: np.abs(ref(f)))
    return {"z": _pairs(ref(g["f"]))}


def case_4b(g: dict) -> dict:
    assert g["shape"] == "3"
    g3 = CASE_GEOMETRY["3"]
    plates = [dc_plate_resistance(net, g3["r"], g3["d"]) for net in ("VDD", "GND")]
    assert all(conv for _, conv in plates)
    return {"r_dc": sum(r for r, _ in plates)}


def case_8(g: dict) -> dict:
    a, b = g["a"], g["b"]
    pins = [((i - 1.5) * 1e-3, (j - 1.5) * 1e-3, "VDD" if (i + j) % 2 == 0 else "GND", True)
            for i in range(4) for j in range(4)]
    part = {"ref": "U1", "kind": "load", "at": tuple(g["load"]), "pkg": "BGA-16", "pins": pins}
    board = plane_pair_board(a=a, b=b, d=g["d"], eps_r=g["eps_r"], tan_d=g["tan_d"], t_cu=g["t_cu"], parts=[part])
    plane, warnings, _ = find_plane_and_layers(board, "VDD", "GND", "U1")
    centre = (plane.origin[0] + plane.port[0], plane.origin[1] + plane.port[1])
    assert not warnings and plane.a == a and plane.b == b and math.isclose(plane.port_w, g["load_w"], rel_tol=1e-12)
    assert all(math.isclose(c, x, rel_tol=1e-12) for c, x in zip(centre, g["load"]))
    decaps, first = [], 1
    for name, n, c, esr, esl, der in g["decaps"]:
        decaps.append(Decap(name, n, c, esr, esl, der, "datasheet", True, tuple(f"C{k}" for k in range(first,
                                                                                                    first + n))))
        first += n
    vrm = Vrm(*g["vrm"], "default")
    out = {}
    for key, (esl_s, der_s) in (("nominal", (1.0, 1.0)), ("corner", tuple(g["corner"]))):
        ref = functools.partial(legacy_reference, plane, decaps=decaps, vrm=vrm, esl_s=esl_s, der_s=der_s)
        _off_resonance(f"8 ({key})", g["f"], lambda f, ref=ref: np.abs(ref(np.asarray(f))))
        out[key] = _pairs(ref(np.asarray(g["f"])))
    return out


MAKERS = {"1": case_1, "3": case_3, "4": case_4, "4b": case_4b, "8": case_8}


def references() -> dict:
    """The file's content: per case its geometry (CASE_GEOMETRY's entry) and reference values."""
    cases = {name: {"geometry": CASE_GEOMETRY[name], **make(CASE_GEOMETRY[name])} for name, make in MAKERS.items()}
    return {"schema": 1,
            "note": "References of plane_model_validated()'s reduced cases (emsolver.pdn.plane.validated). Written by "
                    "validation/make_plane_cases.py from the validation suite's references; do not edit by hand. "
                    "Cases 2 (closed form), 5, 5b, 9 and 9a (FastHenry: mount_l_cases.json) are not here.",
            "cases": cases}


def main() -> int:
    JSON_PATH.write_text(json.dumps(references(), indent=1) + "\n")
    print(JSON_PATH)
    return 0


if __name__ == "__main__":
    sys.exit(main())
