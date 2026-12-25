"""The local field solve's FastHenry decks (plate-field-solve plan Task 2; design 2026-12-23-plate-field-solve §8.2,
§8.4, §8.6): the definitions in tools/fasthenry/make_cases.py ("local_cases") and their inputs, before any of them is
solved or scored.

- Body decks (LOCAL_BODY): the plate-pad decks and path_mixed_rail_spokes with C1's body strip drawn as the measured
  throwaway decks of §2 drew it (make_cases.body_lines): a strip of the narrower pad's width at pad level on top of
  the F.Cu copper, from pad centre to pad centre, the port across a cut at its middle. Each is its base deck but for
  its title line and that port's .external line.
- Held-out decks (LOCAL_HELD_OUT, "(held out)" ending each description): written and committed before any run or
  scoring of them.
- Window decks (the window writer, make_cases.inp_window): the copper of a window JSON file (tools/fasthenry/windows,
  written by validation/make_local_windows.py from the engine's window Board: local/window.window_json) rasterised on
  a uniform lattice. make_cases.py reads only that JSON, never emsolver; the committed JSON must be what the engine
  writes now, and its sha256 the one the case records.
- FastHenry folds node names to lower case, so no two node definitions of one deck may be equal after .lower()
  (a clash such as NbG against Nbg makes FastHenry exit 1).
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MAKE_CASES = ROOT / "tools" / "fasthenry" / "make_cases.py"
CASES_DIR = ROOT / "tools" / "fasthenry" / "cases"


def _make_cases():
    spec = importlib.util.spec_from_file_location("fasthenry_make_cases_local", MAKE_CASES)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


mc = _make_cases()
DEFS = {c["name"]: c for _, cs in mc.SECTIONS for c in cs}
WINDOW_NAMES = [c["name"] for c in mc.LOCAL_CASES if c["kind"] == mc.WINDOW]

# The body lines of the two decks measured in §2 (the throwaway generator's, 388.65 and 419.64 pH), as literals.
BODY_P4 = [
    "* body strip at pad level on top of the F.Cu copper, port across a cut at its middle",
    "NbodyV x=-5 y=0 z=0.0525",
    "NbodyG x=-1 y=0 z=0.0525",
    "NcutR x=-3 y=0 z=0.0525",
    "NcutG x=-3 y=0 z=0.0525",
    "Ebodyr NbodyV NcutR w=1 h=0.035 nhinc=3 rh=2 rw=2 nwinc=7",
    "Ebodyg NcutG NbodyG w=1 h=0.035 nhinc=3 rh=2 rw=2 nwinc=7",
    ".equiv NbodyV NpC1_1",
    ".equiv NbodyG NpC1_2",
    ".external NcutR NcutG C1",
]
BODY_P112 = [
    "* body strip at pad level on top of the F.Cu copper, port across a cut at its middle",
    "NbodyV x=-2.12 y=0 z=0.0525",
    "NbodyG x=-1 y=0 z=0.0525",
    "NcutR x=-1.56 y=0 z=0.0525",
    "NcutG x=-1.56 y=0 z=0.0525",
    "Ebodyr NbodyV NcutR w=1 h=0.035 nhinc=3 rh=2 rw=2 nwinc=7",
    "Ebodyg NcutG NbodyG w=1 h=0.035 nhinc=3 rh=2 rw=2 nwinc=7",
    ".equiv NbodyV NpC1_1",
    ".equiv NbodyG NpC1_2",
    ".external NcutR NcutG C1",
]


@pytest.mark.parametrize(("base", "body"), [("path_plate_pad_p4", BODY_P4), ("path_plate_pad_p112", BODY_P112)])
def test_body_deck_is_the_measured_one(base, body):
    """A body deck is its base deck (the committed one) with the port's .external line replaced by the body lines,
    but for its title line."""
    old = (CASES_DIR / f"{base}.inp").read_text().splitlines()
    assert old.count(".external NpC1_1 NpC1_2 C1") == 1
    k = old.index(".external NpC1_1 NpC1_2 C1")
    want = old[:k] + body + old[k + 1:]
    got = mc.inp_path(mc.full(DEFS[f"{base}_body"])).splitlines()
    assert got[0] != want[0] and got[0].startswith(f"* path case {base}_body: ")
    assert got[1:] == want[1:]


BODY_ORDER = ["path_plate_pad_p4_via_in2_body", "path_plate_pad_p112_body", "path_plate_pad_p2_body",
              "path_plate_pad_p3_body", "path_plate_pad_p4_body", "path_mixed_rail_spokes_body"]


def _copper(c: dict) -> dict:
    return {k: v for k, v in c.items() if k not in ("name", "what", "body")}


def test_body_decks_cover_the_family():
    """LOCAL_BODY: the five plate-pad decks and path_mixed_rail_spokes, each with its base's copper and "body": "C1"
    (batch A's run order: the three-plate deck first); LOCAL_CASES is the four lists (LOCAL_FINE: Task 4 Step 8's
    convergence decks), the last section of the JSON; PENDING names local decks and the pair decks' convergence decks
    (Task 4, R4.3: a pair case at fh_scale 0.5, named <case>_fine) only, each once."""
    assert [c["name"] for c in mc.LOCAL_BODY] == BODY_ORDER
    for c in mc.LOCAL_BODY:
        base = DEFS[c["name"].removesuffix("_body")]
        assert c["kind"] == mc.PATH and c["body"] == "C1" and "body" not in base
        assert _copper(c) == _copper(base), c["name"]
        assert not c["what"].endswith("(held out)")
    assert mc.LOCAL_CASES == mc.LOCAL_BODY + mc.LOCAL_HELD_OUT + mc.LOCAL_KRIA + mc.LOCAL_FINE
    assert mc.SECTIONS[-1] == ("local_cases", mc.LOCAL_CASES)
    local = [c["name"] for c in mc.LOCAL_CASES]
    assert len(set(local)) == len(local) and len(set(DEFS)) == sum(len(cs) for _, cs in mc.SECTIONS)
    fine = {c["name"] for c in mc.PAIR_CASES if c.get("fh_scale") == 0.5 and c["name"].endswith("_fine")}
    assert len(set(mc.PENDING)) == len(mc.PENDING) and set(mc.PENDING) <= set(local) | fine
    for name in fine:  # its case's geometry at half the mesh
        assert {**DEFS[name], "name": name.removesuffix("_fine")} == {**DEFS[name.removesuffix("_fine")], "fh_scale": 0.5}
    assert not any("body" in c for _, cs in mc.SECTIONS[:-1] for c in cs)  # no existing deck changes
    for c in mc.LOCAL_BODY + [c for c in mc.LOCAL_HELD_OUT if c.get("body")]:  # the description gives the width
        assert f"{mc.body_width(c):g} mm wide" in c["what"], c["name"]


def _ring_nodes(text: str) -> set[tuple[float, float]]:
    """The (x, y) of a pair deck's ring-contact nodes (Nring<k>, the port's plate terminal)."""
    return {(float(m[1]), float(m[2])) for m in re.finditer(r"^\+ Nring\d+ \(([-0-9.]+),([-0-9.]+),", text, re.MULTILINE)}


@pytest.mark.parametrize("name", [c["name"] for c in mc.PAIR_CASES if c.get("fh_scale") == 0.5])
def test_pair_fine_deck_keeps_the_ring_contact(name):
    """A pair deck's _fine form (ruling R4.3: the deck's convergence) changes the mesh alone: its ring contact is its
    base deck's, every plane node within one base mesh pitch (MESH_MM) outside the antipad's rim, now on the finer
    lattice (the base deck's ring nodes among them), not one finer pitch wide (review I2: the field test's ring is
    MESH_MM wide). Its plane mesh is fh_scale times the base's."""
    c, base = mc.full(DEFS[name]), mc.full(DEFS[name.removesuffix("_fine")])
    g = mc.pair_geometry(c)
    (px, py), r_a = g["port_xy"], g["antipad_r_mm"]
    ax, ay = c["plane_mm"]
    pitch = mc.MESH_MM * c["fh_scale"]
    nx, ny = round(ax / pitch), round(ay / pitch)
    band = {(round(i * ax / nx - ax / 2, 5), round(j * ay / ny - ay / 2, 5)) for i in range(nx + 1)
            for j in range(ny + 1)
            if r_a < math.hypot(i * ax / nx - ax / 2 - px, j * ay / ny - ay / 2 - py) <= r_a + mc.MESH_MM}
    fine = _ring_nodes((CASES_DIR / f"{name}.inp").read_text())
    assert fine == _ring_nodes(mc.case_inp(c, mc.MESH_MM, None))
    assert fine == band
    assert _ring_nodes(mc.case_inp(base, mc.MESH_MM, None)) <= fine
    assert f"seg1={nx} seg2={ny}" in mc.case_inp(c, mc.MESH_MM, None)


def _contacts(text: str) -> tuple[list, list, list, list]:
    """What a path deck's mesh does not set: its equipotential rectangles (pads, track entries, port terminals), its
    .external lines, its segments but for their filaments across (nwinc), and its free nodes (track ends, barrels)."""
    lines = text.splitlines()
    return (sorted(re.findall(r"^\+ contact equiv_rect (\S+ \([^)]*\))", text, re.MULTILINE)),
            [line for line in lines if line.startswith(".external ")],
            sorted(re.sub(r"nwinc=\d+", "", line) for line in lines if re.match(r"^E\S+ \S+ \S+ ", line)),
            sorted(line for line in lines if re.match(r"^N\S+ x=", line)))


@pytest.mark.parametrize("name", [c["name"] for c in mc.LOCAL_FINE])
def test_fine_path_decks_change_the_mesh_alone(name):
    """A LOCAL_FINE deck (fh_scale 0.5) refines its base deck's mesh alone (review I2): its cells, its seam ties and
    its filaments across the tracks; every contact rectangle (pads, track entries, port terminals), port, segment
    cross-section and free node is its base deck's."""
    base = mc.inp_path(mc.full(DEFS[name.removesuffix("_fine")]))
    assert _contacts(mc.case_inp(mc.full(DEFS[name]), mc.MESH_MM, None)) == _contacts(base)


@pytest.mark.parametrize("name", [c["name"] for c in mc.LOCAL_CASES
                                  if c["name"].endswith("_body") and c["name"].removesuffix("_body") in DEFS])
def test_body_deck_is_its_base_with_the_body(name):
    """Every body deck with a base deck (LOCAL_BODY, the held-out _body forms) is that deck but for its title line and
    the port's .external line, which the ten body lines replace (the strip at z 0.0525, on the F.Cu copper)."""
    base = mc.inp_path(mc.full(DEFS[name.removesuffix("_body")])).splitlines()
    got = mc.inp_path(mc.full(DEFS[name])).splitlines()
    ext = [k for k, line in enumerate(base) if line.startswith(".external ") and line.endswith(" C1")]
    assert len(ext) == 1
    k = ext[0]
    assert got[1:k] == base[1:k] and got[k + 10:] == base[k + 1:]
    assert got[k] == "* body strip at pad level on top of the F.Cu copper, port across a cut at its middle"
    assert got[k + 9] == ".external NcutR NcutG C1"
    assert all(" z=0.0525" in line for line in got[k + 1:k + 5])


def test_local_inputs_fit_fasthenry():
    """Every local deck's committed input is what make_cases.py writes now, and each of its lines is shorter than
    FastHenry's 1000-character line buffer (MAXLINE; a longer line, comments too, is cut)."""
    for c in mc.LOCAL_CASES:
        text = (CASES_DIR / f"{c['name']}.inp").read_text()
        assert text == mc.case_inp(mc.full(c), mc.MESH_MM, None), c["name"]
        assert max(len(line) for line in text.splitlines()) < mc.FH_LINE - 1, c["name"]


SUPERSEDED_NAMES = {
    # LOCAL_BODY's family-style decks but the recorded p112_body
    "path_plate_pad_p4_via_in2_body", "path_plate_pad_p2_body", "path_plate_pad_p3_body", "path_plate_pad_p4_body",
    "path_mixed_rail_spokes_body",
    # LOCAL_HELD_OUT's path-kind decks
    "local_p2_gap0p1", "local_p2_gap0p4", "local_p6", "local_p2_gap0p1_body", "local_p2_gap0p4_body", "local_p6_body",
    "local_0402_relief_body",
    # LOCAL_FINE's unrun decks, and pair_5's
    "path_mixed_rail_spokes_fine", "path_mixed_rail_spokes_far_fine", "path_plate_pad_p4_via_in2_fine",
    "path_rail_spokes_in_fill_fine", "path_rail_spokes_far_in_fill_fine", "pair_5_fine"}
WINDOW_PENDING = {"local_qfn16_ep", "local_th_connector", "local_three_pad_via_in2", "local_kria_c115",
                  "local_kria_j_som240_1"}


def test_superseded_decks():
    """Ruling R4.17 (Task 2b): the family-style decks that conforming decks replace (studies 1 and 2: the family drawing
    reads 4 to 36 % low where a pad lies on its plate) leave PENDING into SUPERSEDED, (name, reason) pairs with a
    one-line reason each that names the ruling; their definitions and committed inputs stay (the drift test and
    test_local_inputs_fit_fasthenry still check them), and none has a JSON entry. PENDING keeps only window decks,
    those not recorded yet."""
    assert isinstance(mc.SUPERSEDED, tuple) and all(isinstance(e, tuple) and len(e) == 2 for e in mc.SUPERSEDED)
    names = [n for n, _ in mc.SUPERSEDED]
    assert len(set(names)) == len(names) and set(names) == SUPERSEDED_NAMES
    for name, why in mc.SUPERSEDED:
        assert why and "\n" not in why and "R4.17" in why and why == why.strip(), name
        assert name in DEFS, name
        text = (CASES_DIR / f"{name}.inp").read_text()
        assert text == mc.case_inp(mc.full(DEFS[name]), mc.MESH_MM, None), name
    doc = json.loads((ROOT / "engine" / "src" / "emsolver" / "pdn" / "mount_l_cases.json").read_text())
    recorded = {e["geometry"]["name"] for key, _ in mc.SECTIONS for e in doc.get(key, [])}
    assert set(mc.PENDING) <= WINDOW_PENDING <= set(mc.PENDING) | recorded  # a recording commit takes names out
    assert not recorded & set(names)
    assert set(mc.RECORDED_LOCAL) <= recorded


def test_held_out_says_so():
    """The local decks whose description ends "(held out)" are exactly LOCAL_HELD_OUT."""
    held = {c["name"] for c in mc.LOCAL_CASES if c["what"].endswith("(held out)")}
    assert held == {c["name"] for c in mc.LOCAL_HELD_OUT}
    assert {c["name"] for c in mc.LOCAL_HELD_OUT} == {
        "local_p2_gap0p1", "local_p2_gap0p4", "local_p6", "local_p2_gap0p1_body", "local_p2_gap0p4_body",
        "local_p6_body", "local_0402_relief_body", "local_qfn16_ep", "local_th_connector", "local_three_pad_via_in2"}
    assert [c["name"] for c in mc.LOCAL_KRIA] == ["local_kria_c115", "local_kria_j_som240_1"]


def test_fine_decks_are_their_base_finer():
    """LOCAL_FINE (Task 4 Step 8, design §8.2): each <case>_fine deck is path case <case>'s copper at fh_scale 0.5;
    the fill decks' are drawn as their spokes decks' _fine (same_deck), as PATH_FILL draws them. Its input is its
    base's at that scale but for the title line."""
    assert [c["name"] for c in mc.LOCAL_FINE] == [
        "path_mixed_rail_spokes_fine", "path_mixed_rail_spokes_far_fine", "path_plate_pad_p3_fine",
        "path_plate_pad_p4_fine", "path_plate_pad_p4_via_in2_fine", "path_rail_spokes_in_fill_fine",
        "path_rail_spokes_far_in_fill_fine"]
    for c in mc.LOCAL_FINE:
        base = DEFS[c["name"].removesuffix("_fine")]
        assert c["kind"] == mc.PATH and c["fh_scale"] == 0.5 and "body" not in c
        assert c.get("same_deck") == (f"{base['same_deck']}_fine" if "same_deck" in base else None)
        assert _copper({k: v for k, v in c.items() if k not in ("fh_scale", "same_deck")}) == \
            _copper({k: v for k, v in base.items() if k != "same_deck"}), c["name"]
        assert mc.case_inp(mc.full(c), mc.MESH_MM, None).splitlines()[1:] == \
            mc.inp_path(mc.full(base), 0.5).splitlines()[1:], c["name"]


def test_held_out_path_decks():
    """The held-out path-format decks: path_plate_pad_p2's copper at cavity gaps 0.1 and 0.4 mm, the p-series at a
    6 mm pitch, each also with its body, and the 0402 relief with its body (the brief's copper, mm)."""
    p2 = _copper(DEFS["path_plate_pad_p2"])
    for gap in ("0p1", "0p4"):
        c = DEFS[f"local_p2_gap{gap}"]
        assert c["stack"] == {"t_mm": 0.035, "gaps_mm": [float(gap.replace("p", ".")), 0.2, 0.2]}
        assert {**_copper(c), "stack": p2["stack"]} == p2
    p6 = DEFS["local_p6"]
    assert p6["pads"] == [["C1", "1", "VDD", "F.Cu", -7, 0, 1.0, 1.0], ["C1", "2", "GND", "F.Cu", -1, 0, 1.0, 1.0]]
    assert {**_copper(p6), "pads": p2["pads"]} == p2
    for base in ("local_p2_gap0p1", "local_p2_gap0p4", "local_p6"):
        assert DEFS[f"{base}_body"]["body"] == "C1" and _copper(DEFS[f"{base}_body"]) == _copper(DEFS[base])
    r = DEFS["local_0402_relief_body"]
    assert r["body"] == "C1" and r["kind"] == mc.PATH
    assert r["zones"] == [["VDD", "F.Cu", -10, -5, 10, 5], ["GND", "In1.Cu", -10, -5, 10, 5]]
    assert r["holes"] == [["F.Cu", -2.415, -0.44, -1.585, 0.44], ["F.Cu", -1.415, -0.44, -0.585, 0.44]]
    assert r["pads"] == [["C1", "1", "VDD", "F.Cu", -2, 0, 0.59, 0.64], ["C1", "2", "GND", "F.Cu", -1, 0, 0.59, 0.64]]
    assert sorted(r["tracks"]) == sorted([["VDD", "F.Cu", -2.295, 0, -2.415, 0, 0.2],
                                          ["VDD", "F.Cu", -1.705, 0, -1.585, 0, 0.2],
                                          ["VDD", "F.Cu", -2, 0.32, -2, 0.44, 0.2],
                                          ["VDD", "F.Cu", -2, -0.32, -2, -0.44, 0.2]])
    assert r["vias"] == [["GND", -1, 0, 0.2, 0.4, "F.Cu", "In1.Cu"]]
    assert r["shorts"] == [[5, 0, 0.3, "F.Cu", "In1.Cu"]]


_NODE = re.compile(r"^(N\S*)\s+x=")  # a node line
_POINT = re.compile(r"^\+\s+(N\S*)\s+\(")  # a plane's named point
_RECT = re.compile(r"^\+\s+contact\s+equiv_rect\s+(\S+)\s+\(")  # a non-uniform plane's equipotential rectangle


def _clashes(text: str) -> list[str]:
    names = [m.group(1) for line in text.splitlines() if (m := _NODE.match(line) or _POINT.match(line)
                                                          or _RECT.match(line))]
    return [n for n, k in Counter(n.lower() for n in names).items() if k > 1]


def test_node_names_differ_case_insensitively():
    """No two node definitions of a deck (node lines, plane points, equiv_rect contacts) are equal after .lower():
    every committed deck, and every local deck as written now."""
    for path in sorted(CASES_DIR.glob("*.inp")):
        assert _clashes(path.read_text()) == [], path.name
    for c in mc.LOCAL_CASES:
        assert _clashes(mc.case_inp(mc.full(c), mc.MESH_MM, None)) == [], c["name"]


def _ring(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]


def _disc(x, y, r, n=32):
    import math

    pts = [[x + r * math.cos(2 * math.pi * k / n), y + r * math.sin(2 * math.pi * k / n)] for k in range(n)]
    return pts + [pts[0]]


def _hand_json(side: str = "top", **change) -> dict:
    """A hand-written window JSON (schema 1, mm) on two layers: the VDD plate (0, 0)-(2, 2) on the pads' layer (the
    top one, or with side "bottom" the bottom one) and the GND plate (1, 0)-(3, 2) on the other, U1's VDD pad lying on
    the VDD plate, its GND pad beside the VDD plate over the GND plate, a GND via in it into the GND plate, two shorts
    across the cavity where the plates overlap."""
    top, bottom = ("F.Cu", "In1.Cu") if side == "top" else ("In2.Cu", "B.Cu")
    pads, plate = (top, bottom) if side == "top" else (bottom, top)
    gnd_pad = _ring(2.2, 0.8, 2.6, 1.2)
    doc = {"schema": 1, "name": "hand", "what": "a hand-written window", "port": "U1", "mount": pads,
           "layers": [{"name": top, "z_mm": 0.0, "t_mm": 0.035}, {"name": bottom, "z_mm": -0.235, "t_mm": 0.035}],
           "copper": [{"layer": pads, "net": "VDD", "polygons": [[_ring(0, 0, 2, 2)]]},
                      {"layer": pads, "net": "GND", "polygons": [[gnd_pad]]},
                      {"layer": plate, "net": "GND", "polygons": [[_ring(1, 0, 3, 2)]]}],
           "vias": [{"net": "GND", "x": 2.4, "y": 1.0, "drill": 0.2, "from": top, "to": bottom}],
           "pads": [{"key": "U1:1", "net": "VDD", "layer": pads, "polygon": [_ring(0.4, 0.8, 0.8, 1.2)]},
                    {"key": "U1:2", "net": "GND", "layer": pads, "polygon": [gnd_pad]}],
           "plus": ["U1:1"], "minus": ["U1:2"], "body": None,
           "shorts": [{"x": 1.5, "y": y, "upper": top, "lower": bottom, "drill": 0.3} for y in (0.5, 1.5)]}
    return {**doc, **change}


def _hand_case(tmp_path: Path, doc: dict) -> dict:
    p = tmp_path / "hand.json"
    p.write_bytes(json.dumps(doc, indent=1).encode())
    return {"name": "hand", "kind": mc.WINDOW, "what": doc["what"], "window": str(p),
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "lattice_mm": 0.05}


def _groups(text: str) -> dict[str, int]:
    """Each name of the deck's .equiv lines mapped to its group (the .equiv lines' connected sets)."""
    parent: dict[str, str] = {}

    def find(a):
        while parent.setdefault(a, a) != a:
            a = parent[a]
        return a

    for line in text.splitlines():
        if line.startswith(".equiv "):
            names = line.split()[1:]
            for n in names[1:]:
                parent[find(n)] = find(names[0])
    roots = {n: find(n) for n in list(parent)}
    ids = {r: k for k, r in enumerate(dict.fromkeys(roots.values()))}
    return {n: ids[r] for n, r in roots.items()}


def _points(text: str) -> list[tuple[str, float, float, float]]:
    out = []
    for line in text.splitlines():
        m = re.match(r"^\+\s+(N\S*)\s+\(([^,]+),([^,]+),([^)]+)\)", line)
        if m:
            out.append((m.group(1), float(m.group(2)), float(m.group(3)), float(m.group(4))))
    return out


def test_window_deck_from_json(tmp_path):
    """The window writer on a hand-written JSON: one .external line, across U1's pads; NSTRIP plating strips per via
    and per short; each plate 40 x 40 kept lattice nodes at 0.05 mm (the GND pad 8 x 8); each pad's lattice nodes in
    one .equiv group, the two pads' groups apart."""
    c = _hand_case(tmp_path, _hand_json())
    text = mc.inp_window(c)
    lines = text.splitlines()
    ext = [line for line in lines if line.startswith(".external")]
    assert len(ext) == 1 and ext[0].endswith(" U1")
    strips = [line for line in lines if line.startswith("E")]
    assert len(strips) == 3 * mc.NSTRIP  # one via, two shorts
    n = mc.window_counts(c)
    assert n["copper"] == {"F.Cu VDD": 1600, "F.Cu GND": 64, "In1.Cu GND": 1600}
    assert n["nodes"] == 3264 and n["segments"] == 2 * (2 * 40 * 39) + 2 * 8 * 7 + 3 * mc.NSTRIP
    groups = _groups(text)
    pts = _points(text)
    in_vdd = [p for p, x, y, z in pts if 0.4 < x < 0.8 and 0.8 < y < 1.2 and abs(z - 0.0175) < 1e-9]
    in_gnd = [p for p, x, y, z in pts if 2.2 < x < 2.6 and 0.8 < y < 1.2 and abs(z - 0.0175) < 1e-9]
    assert len(in_vdd) == 64 and len(in_gnd) == 64
    assert len({groups[p] for p in in_vdd}) == 1 and len({groups[p] for p in in_gnd}) == 1
    assert groups[in_vdd[0]] != groups[in_gnd[0]]
    plus, minus = ext[0].split()[1:3]
    assert groups[plus] == groups[in_vdd[0]] and groups[minus] == groups[in_gnd[0]]
    assert ".freq fmin=1e+08 fmax=1e+08 ndec=1" in lines and text.endswith(".end\n")
    assert _clashes(text) == []


@pytest.mark.parametrize(("side", "z", "z_pad"), [("top", 0.0525, 0.0175), ("bottom", -0.2525, -0.2175)])
def test_window_body_on_the_mounting_face(tmp_path, side, z, z_pad):
    """With a body, the body lines on the outer face of the mounting copper (above it on the window's top layer,
    below it on its bottom one), joined to the plus and minus terminals, the port across the cut."""
    body = {"from": [0.6, 1.0], "to": [2.4, 1.0], "w": 0.4}
    c = _hand_case(tmp_path, _hand_json(side, body=body))
    text = mc.inp_window(c)
    lines = text.splitlines()
    assert f"NbodyV x=0.6 y=1 z={z:g}" in lines and f"NcutR x=1.5 y=1 z={z:g}" in lines
    assert "Ebodyr NbodyV NcutR w=0.4 h=0.035 nhinc=3 rh=2 rw=2 nwinc=7" in lines
    assert [line for line in lines if line.startswith(".external")] == [".external NcutR NcutG U1"]
    groups = _groups(text)
    pts = _points(text)
    vdd = next(p for p, x, y, zz in pts if 0.4 < x < 0.8 and 0.8 < y < 1.2 and abs(zz - z_pad) < 1e-9)
    gnd = next(p for p, x, y, zz in pts if 2.2 < x < 2.6 and 0.8 < y < 1.2 and abs(zz - z_pad) < 1e-9)
    assert groups["NbodyV"] == groups[vdd] and groups["NbodyG"] == groups[gnd] and groups[vdd] != groups[gnd]


def test_window_deck_refuses_another_json(tmp_path):
    """A window case reads only the JSON whose sha256 it records."""
    c = _hand_case(tmp_path, _hand_json())
    with pytest.raises(ValueError, match="sha256"):
        mc.inp_window({**c, "sha256": "0" * 64})


def test_window_deck_refuses_an_open_deck(tmp_path):
    """A deck whose conductors do not join its port's plus and minus terminals is refused, not written: here the In1
    GND plate is two pieces, the GND via landing on one and the shorts on the other."""
    doc = _hand_json()
    doc["copper"][2]["polygons"] = [[_ring(1, 0, 1.9, 2)], [_ring(2.1, 0, 3, 2)]]
    c = _hand_case(tmp_path, doc)
    with pytest.raises(ValueError, match="not joined"):
        mc.inp_window(c)


def _ties(text: str) -> dict[str, str]:
    """Each second name of the deck's two-name .equiv lines mapped to the first (a strip end to its lattice node)."""
    out = {}
    for line in text.splitlines():
        parts = line.split()
        if parts[:1] == [".equiv"] and len(parts) == 3:
            out[parts[2]] = parts[1]
    return out


def test_window_barrels_tie_each_strip_at_its_place(tmp_path):
    """Each plating strip of a via and of a short is tied at each end, at its own place (_barrel's), to the kept
    lattice node of its copper nearest that place on that layer, as inp_path ties each strip to the plate under it:
    here NSTRIP distinct nodes per end (every node round these barrels is kept, so the nearest is the lattice's)."""
    import math

    c = _hand_case(tmp_path, _hand_json())
    text = mc.inp_window(c)
    at = {n: (x, y, z) for n, x, y, z in _points(text)}
    ties = _ties(text)
    p, z_top, z_bottom = 0.05, 0.0175, -0.2175
    for vid, xy, drill in (("v0_0", (2.4, 1.0), 0.2), ("s0", (1.5, 0.5), 0.3), ("s1", (1.5, 1.5), 0.3)):
        _, ends, _ = mc._barrel(vid, xy, drill / 2 + mc.PLATING_MM / 2, mc.PLATING_MM, z_top, z_bottom, "")
        assert len(ends) == mc.NSTRIP
        for end, z in (("t", z_top), ("b", z_bottom)):
            nodes = []
            for k, (_, xs, ys) in enumerate(ends):
                node = ties[f"N{vid}{end}{k}"]
                x, y, zz = at[node]
                want = ((math.floor(xs / p) + 0.5) * p, (math.floor(ys / p) + 0.5) * p)
                assert (x, y, zz) == pytest.approx((*want, z), abs=1e-9), (vid, end, k)
                nodes.append(node)
            assert len(set(nodes)) == mc.NSTRIP, (vid, end)


def test_window_deck_refuses_a_middle_mount(tmp_path):
    """The mounting face is the window's first layer (the body above it) or its last (below it), by the layers'
    order; a mounting layer between them is refused."""
    doc = _hand_json()
    doc["layers"] = [*doc["layers"], {"name": "In2.Cu", "z_mm": -0.47, "t_mm": 0.035}]
    c = _hand_case(tmp_path, {**doc, "mount": "In1.Cu"})
    with pytest.raises(ValueError, match="neither the first nor the last"):
        mc.inp_window(c)


@pytest.mark.parametrize("name", WINDOW_NAMES)
def test_window_decks_are_closed(name):
    """Each committed window deck's conductors (its planes, segments and .equiv lines) join its port's two terminals:
    FastHenry would otherwise solve an open circuit."""
    assert mc.open_ports((CASES_DIR / f"{name}.inp").read_text()) == []


def test_window_decks_run_options(tmp_path, monkeypatch):
    """Window decks run under WINDOW_FH_OPTS (Task 2b finish, ruling R2b.2), as path decks run under PATH_FH_OPTS:
    no preconditioner, up to 1500 GMRES iterations. On the Kria windows FastHenry's mesh basis holds duplicate meshes
    (a plane cell beside a notch of holes drawn twice), so every sparse preconditioner (the default cube one, -p seg,
    -p diag) fails to factor ("Error on factor: 3", singular: local_kria_j_som240_1 exited 1), and the local one
    converges slower than none; unpreconditioned GMRES solves the consistent system. The other kinds keep FastHenry's
    defaults. main() passes a window deck's options to FastHenry, and its entry names them."""
    assert mc.WINDOW_FH_OPTS == ("-p", "off", "-c", "1500")
    kinds = {c["kind"] for c in mc.LOCAL_CASES}
    assert kinds == {mc.PATH, mc.WINDOW}
    for c in mc.LOCAL_CASES:
        assert mc.fh_opts(mc.full(c)) == {mc.PATH: mc.PATH_FH_OPTS, mc.WINDOW: mc.WINDOW_FH_OPTS}[c["kind"]], c["name"]
    assert mc.fh_opts(mc.full(mc.CASES[0])) == () and mc.fh_opts(mc.full(mc.PHYS_CASES[0])) == ()

    c = _hand_case(tmp_path, _hand_json())
    seen = []

    def fake_solve_z(text, binary, opts=()):
        seen.append(tuple(opts))
        return 1e8, [[complex(1e-3, 2 * math.pi * 1e8 * 3e-10)]]

    monkeypatch.setattr(mc, "solve_z", fake_solve_z)
    monkeypatch.setattr(mc, "SECTIONS", (("local_cases", [c]),))
    monkeypatch.setattr(mc, "CASES_DIR", tmp_path / "cases")
    monkeypatch.setattr(mc, "JSON_PATH", tmp_path / "cases.json")
    assert mc.main(["--run", "--only", "hand"]) == 0
    assert seen == [mc.WINDOW_FH_OPTS]
    entry = json.loads((tmp_path / "cases.json").read_text())["local_cases"][0]
    assert entry["geometry"]["name"] == "hand" and entry["reference_h"] == pytest.approx(3e-10)
    assert f"{mc.FH_VERSION} {' '.join(mc.WINDOW_FH_OPTS)};" in entry["reference"]
    assert "default options" not in entry["reference"]


def _numbers(x):
    if isinstance(x, dict):
        for v in x.values():
            yield from _numbers(v)
    elif isinstance(x, list):
        for v in x:
            yield from _numbers(v)
    elif isinstance(x, float):
        yield x


def _same(a, b, where: str = "$") -> None:
    """a and b (parsed window JSON) alike: the same structure, keys (in order), strings and counts, ints exact, every
    float within 1e-6 mm (one step of the grid make_local_windows rounds to)."""
    if isinstance(a, dict):
        assert isinstance(b, dict) and list(a) == list(b), where
        for k in a:
            _same(a[k], b[k], f"{where}.{k}")
    elif isinstance(a, list):
        assert isinstance(b, list) and len(a) == len(b), where
        for k, (u, v) in enumerate(zip(a, b)):
            _same(u, v, f"{where}[{k}]")
    elif type(a) is float:
        assert type(b) is float and abs(round(a * 1e6) - round(b * 1e6)) <= 1, (where, a, b)
    else:
        assert type(a) is type(b) and a == b, (where, a, b)


@pytest.mark.skipif(sys.platform == "win32", reason=(
    "the record is made and reproduced on Linux: on Windows the geometry library (another compiler's build) "
    "lists a window's corners in another order, so window digests differ; the gate's own checks still run here "
    "(test_local_gate, test_local_cases_json_version)"))
@pytest.mark.parametrize("name", WINDOW_NAMES)
def test_window_jsons_are_the_engines(name):
    """Each window deck's committed JSON is the engine's window JSON of its board now (make_local_windows, every
    coordinate and length rounded to 1e-6 mm), compared parsed: structure, keys, strings and counts exact, numbers
    within 1e-6 mm (a shapely or GEOS build may move the last digits). The committed bytes are the ones the case
    records by sha256, kept LF on every checkout (.gitattributes -text). The case records its path, its description
    and the 0.05 mm lattice."""
    import make_local_windows

    c = DEFS[name]
    path = ROOT / c["window"]
    assert c["window"] == f"tools/fasthenry/windows/{name}.json"
    assert c["sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert "tools/fasthenry/windows/*.json -text" in (ROOT / ".gitattributes").read_text().splitlines()
    doc = json.loads(path.read_bytes())
    now = json.loads(make_local_windows.text(name))
    for d in (doc, now):
        assert all(v == round(v, 6) for v in _numbers(d))
    _same(doc, now)
    assert doc["name"] == name and doc["what"] == c["what"] and c["lattice_mm"] == 0.05


MM = 1e-3


def _whole(make, ref):
    """(board, spec, shorts, window board, WindowSpec) of a synthetic board solved whole, its port found as the
    plane model finds it (find_cavities, find_ports)."""
    from emsolver.pdn.plane.cavities import find_cavities
    from emsolver.pdn.plane.local.window import whole_board
    from emsolver.pdn.plane.ports import find_ports

    board, spec, shorts = make()
    cavs, _ = find_cavities(board, spec.net, spec.ref_net, fringing=False)
    ports, _, _ = find_ports(board, spec, cavs, [])
    port = next(p for p in ports if p.name == ref)
    return (board, spec, shorts, *whole_board(board, spec, cavs, port, False, shorts))


def _gap(board, layer, net, geom) -> float:
    """The distance, mm, from geom to the copper of `net` on `layer`."""
    from emsolver.geometry import copper

    return copper(board, layer, net).distance(geom) / MM


def _common(board, shorts, layers):
    """The three boards' common parts: the path stack, the outline, the far short across the F.Cu/In1 cavity."""
    import numpy as np
    from emsolver.constants import PLATING_DEFAULT_M

    st = board.stackup
    assert [c.name for c in st.copper] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert [c.thickness for c in st.copper] == pytest.approx([35e-6] * 4)
    assert [d.thickness for d in st.dielectrics] == pytest.approx([0.2e-3] * 3)
    assert [d.eps_r for d in st.dielectrics] == [4.3] * 3
    ox, oy = np.asarray(board.outline).T / MM
    assert (ox.min(), oy.min(), ox.max(), oy.max()) == pytest.approx((-7, -3, 3, 3))
    assert len(shorts) == 1 and shorts[0].xy == pytest.approx((2e-3, 0.0))
    assert shorts[0].r == pytest.approx(0.15e-3 + PLATING_DEFAULT_M)
    assert layers[:2] == ("F.Cu", "In1.Cu")


def _zone(board, layer, net):
    """The fill of `net`'s zones on `layer` (no pads or tracks), as one geometry."""
    from shapely.geometry import Polygon
    from shapely.ops import unary_union

    return unary_union([Polygon(r) for z in board.zones if (z.layer, z.net) == (layer, net) for r in z.filled])


def test_qfn16_board():
    """local_qfn16_ep's board: U1's 1.6 mm GND exposed pad lying on the F.Cu GND plate (no hole round it), 16 pins
    0.25 x 0.7 mm at 0.5 mm pitch 1.45 mm from the part's centre (-3, 0); pins 4, 8, 12 and 16 (each side's last) GND,
    joined solid to that plate, the others each in a 0.12 mm clearance of it; pins 2 and 10 VDD, each on a 0.25 mm
    track to a VDD via 0.5 mm beyond its outer end into the In1 VDD plate. The plate keeps no copper narrower than
    0.1 mm (opened by 0.05 mm, as a zone fill's minimum width), and the GND pins join the exposed pad's copper to the
    plate round the part, where the far short lands (ruling R2.1)."""
    import local_boards
    from emsolver.geometry import pad_polygon
    from shapely.geometry import Point, box

    board, spec, shorts, _, w = _whole(local_boards.qfn16_board, "U1")
    _common(board, shorts, w.layers)
    assert (spec.net, spec.ref_net) == ("VDD", "GND") and w.layers == ("F.Cu", "In1.Cu")
    pads = {q.number: q for q in board.pads if q.ref == "U1"}
    assert len(pads) == 17
    assert {n for n, q in pads.items() if q.net == "VDD"} == {"2", "10"}
    assert {n for n, q in pads.items() if q.net == "GND"} == {"4", "8", "12", "16", "17"}
    ep = pads["17"]
    assert ep.center == pytest.approx((-3e-3, 0.0)) and ep.size == pytest.approx((1.6e-3, 1.6e-3))
    from emsolver.geometry import copper

    plate = _zone(board, "F.Cu", "GND")
    assert plate.covers(pad_polygon(ep).buffer(0.1e-3))  # no hole round the pad
    for n in map(str, range(1, 17)):
        q = pads[n]
        dx, dy = (q.center[0] + 3e-3) / MM, q.center[1] / MM
        assert max(abs(dx), abs(dy)) == pytest.approx(1.45)
        long, short = (q.size[0], q.size[1]) if abs(dx) > abs(dy) else (q.size[1], q.size[0])
        assert (long, short) == pytest.approx((0.7e-3, 0.25e-3))
        if q.net == "GND":  # joined solid: the plate under the whole pin
            assert plate.covers(pad_polygon(q)), n
        else:
            assert _gap(board, "F.Cu", "GND", pad_polygon(q)) == pytest.approx(0.12, abs=1e-6), n
    corners = ((-4.45e-3, 0.75e-3), (-2.25e-3, 1.45e-3), (-1.55e-3, -0.75e-3), (-3.75e-3, -1.45e-3))
    assert [pads[n].center for n in ("4", "8", "12", "16")] == [pytest.approx(xy) for xy in corners]
    opened = plate.buffer(-0.05 * MM, join_style="mitre").buffer(0.05 * MM, join_style="mitre")
    assert plate.symmetric_difference(opened).area < 1e-14  # m^2: no copper narrower than 0.1 mm
    piece = next(g for g in getattr(plate, "geoms", [plate]) if g.covers(pad_polygon(ep)))
    assert piece.covers(Point(local_boards.SHORT_XY).buffer(local_boards.SHORT_DRILL))  # the pad's plate is closed
    assert pads["2"].center == pytest.approx((-4.45e-3, -0.25e-3))
    assert pads["10"].center == pytest.approx((-1.55e-3, 0.25e-3))
    vias = sorted((v.center, v.drill, v.diameter, v.layers) for v in board.vias)
    assert vias == [((pytest.approx(-5.3e-3), pytest.approx(-0.25e-3)), pytest.approx(0.2e-3),
                     pytest.approx(0.4e-3), ("F.Cu", "In1.Cu")),
                    ((pytest.approx(-0.7e-3), pytest.approx(0.25e-3)), pytest.approx(0.2e-3),
                     pytest.approx(0.4e-3), ("F.Cu", "In1.Cu"))]
    assert all(t.width == pytest.approx(0.25e-3) and t.net == "VDD" for t in board.tracks) and len(board.tracks) == 2
    for v in board.vias:
        assert _gap(board, "F.Cu", "GND", Point(v.center).buffer(v.diameter / 2)) == pytest.approx(0.12, abs=2e-3)
    assert copper(board, "In1.Cu", "VDD").covers(box(-7e-3, -3e-3, 3e-3, 3e-3).buffer(-1e-9))
    assert w.plus == ("U1:2", "U1:10") and set(w.minus) == {"U1:4", "U1:8", "U1:12", "U1:16", "U1:17"}


def test_th_connector_board():
    """local_th_connector's board: J1, a 1 x 3 header at 2.54 mm pitch, round 1.7 mm pads and 1.0 mm plated holes
    through all four layers; pin 1 VDD joined solid to the F.Cu VDD plate, in a 0.3 mm antipad of the In1 GND plate;
    pins 2 and 3 GND, each in a 0.3 mm clearance of the F.Cu plate and joined solid to In1."""
    import local_boards
    from emsolver.geometry import copper, pad_polygon

    board, _spec, shorts, _, w = _whole(local_boards.th_connector_board, "J1")
    _common(board, shorts, w.layers)
    pads = {q.number: q for q in board.pads if q.ref == "J1"}
    assert sorted(pads) == ["1", "2", "3"]
    assert [pads[n].center[0] / MM for n in "123"] == pytest.approx([-5.54, -3, -0.46])
    assert {(q.shape, q.size, q.drill, q.layers) for q in pads.values()} == {
        ("circle", (1.7e-3, 1.7e-3), 1.0e-3, ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"))}
    assert [pads[n].net for n in "123"] == ["VDD", "GND", "GND"]
    assert copper(board, "F.Cu", "VDD").covers(pad_polygon(pads["1"]))
    assert _gap(board, "In1.Cu", "GND", pad_polygon(pads["1"])) == pytest.approx(0.3, abs=2e-3)
    for n in "23":
        assert _gap(board, "F.Cu", "VDD", pad_polygon(pads[n])) == pytest.approx(0.3, abs=2e-3)
        assert copper(board, "In1.Cu", "GND").covers(pad_polygon(pads[n]))
    assert not board.vias and not board.tracks
    assert w.layers == ("F.Cu", "In1.Cu", "In2.Cu", "B.Cu") and (w.plus, w.minus) == (("J1:1",), ("J1:2", "J1:3"))


def test_three_pad_board():
    """local_three_pad_via_in2's board: U2's 1 x 1 mm pads, pad 1 VDD at (-5, 0) lying on the F.Cu VDD plate with a
    via in it into the In2 VDD plate through a 0.6 mm clearance of the In1 GND plate, pad 2 GND at (-1, 0) in a 0.12 mm
    clearance with two vias at (-1, +-0.25) into In1, pad 3 SW at (-3, 1.5) in a 0.12 mm clearance; a second VDD via at
    (2, 1) F.Cu to In2 through a 0.6 mm clearance of In1."""
    import local_boards
    from emsolver.geometry import copper, pad_polygon
    from shapely.geometry import Point, box

    board, _spec, shorts, _, w = _whole(local_boards.three_pad_board, "U2")
    _common(board, shorts, w.layers)
    pads = {q.number: q for q in board.pads if q.ref == "U2"}
    assert {n: (q.net, q.center, q.size) for n, q in pads.items()} == {
        "1": ("VDD", (-5e-3, 0.0), (1e-3, 1e-3)), "2": ("GND", (-1e-3, 0.0), (1e-3, 1e-3)),
        "3": ("SW", (-3e-3, 1.5e-3), (1e-3, 1e-3))}
    assert copper(board, "F.Cu", "VDD").covers(pad_polygon(pads["1"]))
    for n in "23":
        assert _gap(board, "F.Cu", "VDD", pad_polygon(pads[n])) == pytest.approx(0.12, abs=1e-6)
    vias = sorted((v.net, v.center, v.layers) for v in board.vias)
    assert vias == sorted([("VDD", (-5e-3, 0.0), ("F.Cu", "In2.Cu")), ("VDD", (2e-3, 1e-3), ("F.Cu", "In2.Cu")),
                           ("GND", (-1e-3, -0.25e-3), ("F.Cu", "In1.Cu")),
                           ("GND", (-1e-3, 0.25e-3), ("F.Cu", "In1.Cu"))])
    assert {(v.drill, v.diameter) for v in board.vias} == {(0.2e-3, 0.4e-3)}
    for xy in ((-5e-3, 0.0), (2e-3, 1e-3)):
        assert _gap(board, "In1.Cu", "GND", Point(xy)) == pytest.approx(0.3, abs=2e-3)
    assert copper(board, "In2.Cu", "VDD").covers(box(-7e-3, -3e-3, 3e-3, 3e-3).buffer(-1e-9))
    assert w.layers == ("F.Cu", "In1.Cu", "In2.Cu") and (w.plus, w.minus) == (("U2:1",), ("U2:2",))
