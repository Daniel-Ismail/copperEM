"""FastHenry reference cases for the decap mounting-inductance model (spec 6.4, engine pdn/mounting.py).

    python tools/fasthenry/make_cases.py            # write cases/<name>.inp only
    python tools/fasthenry/make_cases.py --run      # also run FastHenry and record the solved L in the JSON
    python tools/fasthenry/make_cases.py --run --closure rail-via   # comparison closure: prints L only

The case geometry is defined here once (CASES) and written, with the solved reference L, to
engine/src/emsolver/pdn/mount_l_cases.json, which the engine re-reads to check its closed-form model
(mount_l_validated). See README.md for the FastHenry build and the modelling choices.

Coordinates in mm, z up: the bottom surface of the top (mounting) copper is z = 0. The decap's pads sit on the top
copper, the near plane's top surface is at z = -depth, the far plane's top surface at z = -(depth + t_plane +
cavity). Pad 1 (rail) is at x = -pitch/2, pad 2 (return) at x = +pitch/2; escapes run outward along x from the
pad's outer edge to the via.
"""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CASES_DIR = HERE / "cases"
JSON_PATH = ROOT / "engine" / "src" / "emsolver" / "pdn" / "mount_l_cases.json"
BINARY = HERE / "FastHenry2" / "bin" / "fasthenry"
FREQ_HZ = 1e8  # 100 MHz: skin depth in copper 6.6 um, well below every conductor thickness (HF inductance)
SIGMA_PER_MM = 5.8e4  # copper, S/mm (FastHenry takes sigma in 1/(ohm * length unit))
FH_VERSION = ("FastHenry 3.0.1 (28May12), github.com/ediloren/FastHenry2 master @ "
              "363e43ed57ad3b9affa11cba5a86624fad0edaa9")

COMMON = dict(pad_pitch_mm=1.0, pad_len_mm=0.6, pad_w_mm=0.6, escape_w_mm=0.25, via_drill_mm=0.3,
              plating_mm=0.025, antipad_mm=0.8, top_t_mm=0.035, plane_t_mm=0.035, vias_per_pad=1,
              via_pitch_mm=0.0, near="ret")
THIN = dict(depth_mm=0.1, cavity_mm=0.075)  # 4-layer, examples/demo-like: F.Cu | 0.1 | GND | 0.075 | PWR
THICK = dict(depth_mm=0.2, cavity_mm=1.0)  # 1.6 mm 4-layer: F.Cu | 0.2 prepreg | GND | 1.0 core | PWR

CASES = [
    dict(name="via_in_pad", escape_mm=0.0, **THIN),
    dict(name="short_escape", escape_mm=0.5, **THIN),
    dict(name="long_escape", escape_mm=2.0, **THIN),
    dict(name="via_in_pad_thick", escape_mm=0.0, **THICK),
    dict(name="short_escape_thick", escape_mm=0.5, **THICK),
    dict(name="two_vias_short_escape", escape_mm=0.5, vias_per_pad=2, via_pitch_mm=0.7, **THIN),
]


def full(case: dict) -> dict:
    return {**COMMON, **case}


def via_xy(c: dict, sign: int) -> list[tuple[float, float]]:
    """Via centres of the pad at x = sign * pitch/2 (sign -1: rail pad, +1: return pad)."""
    x = sign * (c["pad_pitch_mm"] / 2 + (c["pad_len_mm"] / 2 + c["escape_mm"] if c["escape_mm"] > 0 else 0.0))
    n = c["vias_per_pad"]
    return [(x, (k - (n - 1) / 2) * c["via_pitch_mm"]) for k in range(n)]


CLOSURES = ("far", "rail-via")


def inp(c: dict, mesh_mm: float, plane_mm: tuple[float, float], closure: str = "far") -> str:
    """The FastHenry input for case c, planes meshed uniformly at mesh_mm over plane_mm (x, y), centred at 0.

    closure "far" (the reference, spec 6.4): the loop closes in the far plane of the pair (comment below).
    closure "rail-via" (comparison only, never written to the JSON): the near-plane net's vias stop at the near plane
    and the port spans the cavity at the rail via, between the far plane and the near plane at the edge of the rail
    via's antipad, so the rail via in the cavity is paired with the port, not with a return via (README: closure)."""
    if closure not in CLOSURES:
        raise ValueError(f"closure {closure!r} not in {CLOSURES}")
    far_closure = closure == "far"
    t, tp = c["top_t_mm"], c["plane_t_mm"]
    z_top = t / 2  # centre line of the top copper
    z_near = -c["depth_mm"] - tp / 2
    z_far = -(c["depth_mm"] + tp + c["cavity_mm"]) - tp / 2
    z_plane = {"near": z_near, "far": z_far}
    rail_plane, ret_plane = ("far", "near") if c["near"] == "ret" else ("near", "far")
    r_out = c["via_drill_mm"] / 2 + c["plating_mm"]
    r_mid = r_out - c["plating_mm"] / 2  # barrel strips sit on the mid-radius of the plating
    nstrip = 8
    strip_w = 2 * r_mid * math.sin(math.pi / nstrip)
    lines = [f"* decap mounting loop, case {c['name']} (tools/fasthenry/make_cases.py)", ".units mm",
             f".default sigma={SIGMA_PER_MM:g}", ""]
    ax, ay = plane_mm
    nx, ny = round(ax / mesh_mm), round(ay / mesh_mm)
    rail_xy, ret_xy = via_xy(c, -1), via_xy(c, +1)
    plane_nodes = {"near": [], "far": []}
    holes = {"near": [], "far": []}
    # Closure (spec 6.4: "via pair ... h = via length to the far plane of the pair"): the loop closes in the far
    # plane of the pair. The via(s) of the near-plane net are continued through the cavity to the far plane, and the
    # port is the small gap at the far plane between the end of that continuation and the edge of its antipad. Each
    # via passes through the other net's plane in an antipad (hole circle).
    nets = [(p, rail_plane) for p in rail_xy] + [(p, ret_plane) for p in ret_xy]
    for xy, own in nets:
        if own == "far" or far_closure:  # rail-via closure: near-plane vias stop at the near plane, no far antipad
            holes["far" if own == "near" else "near"].append(xy)
    body = []
    port, port_xy = None, None
    for vid, (xy, own) in enumerate(nets, start=1):
        x0, y0 = xy
        body.append(f"* via {vid} at ({x0:g}, {y0:g}) to the {own} plane"
                    + (", continued to the far plane (closure)" if own == "near" and far_closure else ""))
        body.append(f"Nv{vid} x={x0:g} y={y0:g} z={z_top:g}")
        for k in range(nstrip):
            a = 2 * math.pi * (k + 0.5) / nstrip
            xs, ys = x0 + r_mid * math.cos(a), y0 + r_mid * math.sin(a)
            seg = (f"w={strip_w:.5f} h={c['plating_mm']:g} wx={-math.sin(a):.5f} wy={math.cos(a):.5f} wz=0 "
                   "nwinc=1 nhinc=1")
            body.append(f"Nv{vid}t{k} x={xs:.5f} y={ys:.5f} z={z_top:g}")
            body.append(f"Nv{vid}b{k} x={xs:.5f} y={ys:.5f} z={z_plane[own]:g}")
            body.append(f"Ev{vid}s{k} Nv{vid}t{k} Nv{vid}b{k} {seg}")
            body.append(f".equiv Nv{vid} Nv{vid}t{k}")
            plane_nodes[own].append((f"Ngv{vid}b{k}", xs, ys, z_plane[own]))
            body.append(f".equiv Nv{vid}b{k} Ngv{vid}b{k}")
            if own == "near" and far_closure:
                body.append(f"Nv{vid}x{k} x={xs:.5f} y={ys:.5f} z={z_far:g}")
                body.append(f"Ev{vid}x{k} Nv{vid}b{k} Nv{vid}x{k} {seg}")
                port = port or f"Nv{vid}x{k}"
                body.append(f".equiv {port} Nv{vid}x{k}")
                if port_xy is None:
                    toward = -1.0 if x0 > 0 else 1.0  # the antipad edge facing the other pad
                    port_xy = (x0 + toward * (c["antipad_mm"] / 2 + mesh_mm), y0)
                    plane_nodes["far"].append(("Ngport", *port_xy, z_far))
            if own == "far" and not far_closure and port_xy is None:  # port across the cavity at the rail via
                toward = -1.0 if x0 > 0 else 1.0
                port_xy = (x0 + toward * (c["antipad_mm"] / 2 + mesh_mm), y0)
                port = "Ngportf"
                plane_nodes["far"].append(("Ngportf", *port_xy, z_far))
                plane_nodes["near"].append(("Ngport", *port_xy, z_near))
    # top copper: rail via(s) -> escape -> pad -> body -> pad -> escape -> return via(s), all on z_top
    xe = c["pad_pitch_mm"] / 2 + c["pad_len_mm"] / 2  # outer pad edge
    xp = c["pad_pitch_mm"] / 2
    strip = f"h={t:g} nhinc=3 rh=2 rw=2"
    # pads + body: one strip of pad width between the pad centres: the loop under the part (README)
    top = [f"Npr x={-xp:g} y=0 z={z_top:g}", f"Npg x={xp:g} y=0 z={z_top:g}",
           f"Ebody Npr Npg w={c['pad_w_mm']:g} {strip} nwinc=7"]
    nr = len(rail_xy)
    if c["escape_mm"] > 0:
        top += [f"Ner x={-xe:g} y=0 z={z_top:g}", f"Neg x={xe:g} y=0 z={z_top:g}",
                f"Epadr Ner Npr w={c['pad_w_mm']:g} {strip} nwinc=7",
                f"Epadg Npg Neg w={c['pad_w_mm']:g} {strip} nwinc=7"]
        top += [f"Eescr{k} Nv{1 + k} Ner w={c['escape_w_mm']:g} {strip} nwinc=5" for k in range(nr)]
        top += [f"Eescg{k} Neg Nv{1 + nr + k} w={c['escape_w_mm']:g} {strip} nwinc=5" for k in range(len(ret_xy))]
    else:  # via-in-pad: the via top node is the pad centre
        top += [f".equiv Npr Nv{1 + k}" for k in range(nr)]
        top += [f".equiv Npg Nv{1 + nr + k}" for k in range(len(ret_xy))]
    for which in ("near", "far"):
        z = z_plane[which]
        g = [f"G{which} x1={-ax / 2:g} y1={-ay / 2:g} z1={z:g} x2={ax / 2:g} y2={-ay / 2:g} z2={z:g} "
             f"x3={ax / 2:g} y3={ay / 2:g} z3={z:g}",
             f"+ thick={tp:g} seg1={nx} seg2={ny} nhinc=3 rh=2"]
        g += [f"+ {name} ({x:.5f},{y:.5f},{zz:g})" for name, x, y, zz in plane_nodes[which]]
        g += [f"+ hole circle ({x:g},{y:g},{z:g},{c['antipad_mm'] / 2:g})" for x, y in holes[which]]
        lines += g + [""]
    lines += body + [""] + top + [""]
    lines += [f".external {port} Ngport",
              f".freq fmin={FREQ_HZ:g} fmax={FREQ_HZ:g} ndec=1", ".end", ""]
    return "\n".join(lines)


def solve(text: str, binary: Path) -> float:
    """Run FastHenry on `text`; return the port inductance in H at FREQ_HZ (imag(Z) / omega)."""
    with tempfile.TemporaryDirectory(prefix="fh-") as tmp:
        p = Path(tmp) / "case.inp"
        p.write_text(text)
        subprocess.run([str(binary), p.name], cwd=tmp, check=True, capture_output=True)
        z = (Path(tmp) / "Zc.mat").read_text()
    m = re.search(r"([-+0-9.eE]+)\s*([-+][0-9.eE]+)j", z.split("\n", 2)[2])
    return float(m.group(2)) / (2 * math.pi * FREQ_HZ)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run", action="store_true", help="run FastHenry and write the JSON")
    ap.add_argument("--mesh", type=float, default=0.05, help="plane mesh pitch, mm")
    ap.add_argument("--plane", type=float, nargs=2, default=(10.0, 6.0), help="plane size x y, mm")
    ap.add_argument("--only", help="one case name")
    ap.add_argument("--binary", type=Path, default=BINARY)
    ap.add_argument("--jobs", type=int, default=1, help="FastHenry runs in parallel")
    ap.add_argument("--closure", choices=CLOSURES, default="far",
                    help="loop closure; 'rail-via' is for comparison only: prints L, writes no JSON and no cases/")
    a = ap.parse_args(argv)
    CASES_DIR.mkdir(exist_ok=True)
    todo = [full(case) for case in CASES if not a.only or case["name"] == a.only]
    texts = [inp(c, a.mesh, tuple(a.plane), a.closure) for c in todo]
    reference = a.closure == "far"
    for c, text in zip(todo, texts):
        if reference:
            (CASES_DIR / f"{c['name']}.inp").write_text(text)
    out = []
    if a.run:
        with ThreadPoolExecutor(max_workers=a.jobs) as pool:
            solved = list(pool.map(lambda t: solve(t, a.binary), texts))
        for c, l_h in zip(todo, solved):
            print(f"{c['name']:24s} {l_h * 1e12:8.1f} pH ({a.closure} closure)", flush=True)
            out.append({"geometry": c, "reference_h": l_h, "source": "FastHenry",
                        "inp": f"tools/fasthenry/cases/{c['name']}.inp"})
    if a.run and not a.only and reference:
        doc = {"schema": 1,
               "note": "Decap mounting-inductance reference cases (spec 6.4). Written by "
                       "tools/fasthenry/make_cases.py; do not edit by hand.",
               "reference": f"{FH_VERSION}; {FREQ_HZ:g} Hz; planes {a.plane[0]:g} x {a.plane[1]:g} mm meshed at "
                            f"{a.mesh:g} mm",
               "tolerance": 0.20,
               "cases": out}
        JSON_PATH.write_text(json.dumps(doc, indent=1) + "\n")
        print(JSON_PATH)
    return 0


if __name__ == "__main__":
    sys.exit(main())
