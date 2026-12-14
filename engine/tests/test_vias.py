import math
from pathlib import Path

import numpy as np
import pytest
from cases import board_with, two_layer_via_board

from emsolver.constants import RHO_CU_20
from emsolver.dc import solve_dc_once
from emsolver.dc.grid import rasterize
from emsolver.dc.vias import via_links, via_segment_conductance
from emsolver.geometry import copper, net_layers
from emsolver.io.kicad import load_kicad_pcb
from emsolver.model import CopperLayer, Dielectric, Pad, Stackup, Via, Zone

DEMO_B = load_kicad_pcb(Path(__file__).resolve().parents[2] / "examples" / "demo" / "demo.kicad_pcb")


def grids_for(board, net, h=0.25e-3):
    layers = net_layers(board, net)
    polys = [copper(board, l, net) for l in layers]
    bs = [p.bounds for p in polys]
    bounds = (min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs))
    grids = [rasterize(p, bounds, h, 4, l) for p, l in zip(polys, layers)]
    idx = np.full((len(layers), grids[0].ny, grids[0].nx), -1, dtype=np.int64)
    n = 0
    for li, g in enumerate(grids):
        m = g.coverage >= 0.05
        idx[li][m] = np.arange(n, n + m.sum())
        n += m.sum()
    return layers, grids, idx


def layer_pair(layers, idx, link):
    a, b, _ = link
    la = int(np.argwhere(idx == a)[0][0])
    lb = int(np.argwhere(idx == b)[0][0])
    return tuple(sorted((layers[la], layers[lb]), key=layers.index))


def test_segment_formula():
    g = via_segment_conductance(0.3e-3, 25e-6, 1.5e-3, RHO_CU_20)
    assert 1 / g == pytest.approx(RHO_CU_20 * 1.5e-3 / (math.pi * ((0.15e-3) ** 2 - (0.125e-3) ** 2)), rel=1e-12)


def test_tiny_drill_is_solid_barrel():  # drill <= 2 * plating: filled copper cylinder
    g = via_segment_conductance(0.04e-3, 25e-6, 1e-3, RHO_CU_20)
    assert 1 / g == pytest.approx(RHO_CU_20 * 1e-3 / (math.pi * (0.02e-3) ** 2), rel=1e-12)


def _four_layer():
    return Stackup([CopperLayer("F.Cu", 0, 35e-6), CopperLayer("In1.Cu", 1, 17e-6), CopperLayer("In2.Cu", 2, 17e-6),
                    CopperLayer("B.Cu", 3, 35e-6)],
                   [Dielectric(100e-6, 3.9, 0.02), Dielectric(1.0e-3, 4.2, 0.02), Dielectric(100e-6, 3.9, 0.02)])


def test_via_skips_layers_without_copper():
    st = _four_layer()
    sq = [(0, 0), (2e-3, 0), (2e-3, 2e-3), (0, 2e-3)]
    b = board_with(zones=[Zone("N", "F.Cu", [sq]), Zone("N", "B.Cu", [sq])],
                   vias=[Via("N", (1e-3, 1e-3), 0.6e-3, 0.3e-3, ("F.Cu", "B.Cu"))], stackup=st)
    layers, grids, idx = grids_for(b, "N")
    links = via_links(b, "N", layers, grids, idx)
    assert [layer_pair(layers, idx, l) for l in links] == [("F.Cu", "B.Cu")]
    assert links[0][2] == pytest.approx(via_segment_conductance(0.3e-3, 25e-6, st.z_center("F.Cu", "B.Cu"), RHO_CU_20))


def test_demo_vias_link_plane_layers():
    layers, grids, idx = grids_for(DEMO_B, "+0V85_CORE")
    pairs = {layer_pair(layers, idx, l) for l in via_links(DEMO_B, "+0V85_CORE", layers, grids, idx)}
    assert pairs == {("F.Cu", "In2.Cu"), ("In2.Cu", "B.Cu")}


def test_pth_pad_acts_as_via():
    b, rail = two_layer_via_board(n_vias=1, drill=0.3e-3, h_between=1.5e-3)
    pth = Pad("J9", "1", "N", ("F.Cu", "B.Cu"), "circle", (2e-3, 3e-3), (1.6e-3, 1.6e-3), 0.0, drill=1.0e-3)
    b2 = board_with(pads=[*b.pads, pth], zones=b.zones, vias=[], stackup=b.stackup)
    r_pth = RHO_CU_20 * 1.5e-3 / (math.pi * ((0.5e-3) ** 2 - (0.475e-3) ** 2))
    assert solve_dc_once(b2, rail, 0.25e-3).max_drop == pytest.approx(r_pth, rel=2e-2)


def test_via_segment_records():
    b, rail = two_layer_via_board(n_vias=4, drill=0.3e-3, h_between=1.5e-3)
    sol = solve_dc_once(b, rail, 0.25e-3)
    assert [(v.name, v.net, v.from_layer, v.to_layer, v.connected) for v in sol.vias] == \
        [(f"via {k}", "N", "F.Cu", "B.Cu", True) for k in range(4)]
    assert sum(v.current for v in sol.vias) == pytest.approx(1.0, rel=1e-9)  # all the current crosses the vias
    assert (sol.vias[0].x, sol.vias[0].y) == pytest.approx(b.vias[0].center)
    assert sol.via_current_max == pytest.approx(max(abs(v.current) for v in sol.vias))


def test_via_on_floating_island_does_not_poison_the_max():
    from cases import _rect_ring, strip_board_with_island
    b0, rail = strip_board_with_island()  # 2 x 2 mm island at (5..7, 3..5) mm on F.Cu
    zones = [*b0.zones, Zone("N", "B.Cu", [_rect_ring(5e-3, 3e-3, 7e-3, 5e-3)]),
             Zone("N", "B.Cu", [_rect_ring(9e-3, 0, 11e-3, 1e-3)])]
    vias = [Via("N", (6e-3, 4e-3), 0.6e-3, 0.3e-3, ("F.Cu", "B.Cu")),  # island on both layers
            Via("N", (10e-3, 0.5e-3), 0.6e-3, 0.3e-3, ("F.Cu", "B.Cu"))]  # strip to a dead-end B.Cu pad
    sol = solve_dc_once(board_with(pads=b0.pads, zones=zones, vias=vias, stackup=b0.stackup), rail, 0.1e-3)
    island, stub = sol.vias
    assert not island.connected and island.current == 0.0
    assert stub.connected and math.isfinite(stub.current)
    assert math.isfinite(sol.via_current_max)
