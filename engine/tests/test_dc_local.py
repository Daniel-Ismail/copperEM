"""The fine-grid check (dc/local.py): it may sign off only what a finer grid of the whole board would confirm."""
import math
from dataclasses import replace

import numpy as np
import pytest
from cases import _hole_free, _rect_ring, annulus_board, board_with
from shapely.geometry import Point, box
from shapely.ops import unary_union

from emsolver.constants import RHO_CU_20
from emsolver.dc import Rail, Terminal, run_dc
from emsolver.dc import local
from emsolver.dc.network import solve_dc_once
from emsolver.geometry import net_copper
from emsolver.model import Pad, Via, Zone
from emsolver.notes import UNVALIDATED, severity_of
from emsolver.results import validation_status


def _pad(ref, x, y, w, h=None, layer="F.Cu", num="1"):
    return Pad(ref, num, "N", (layer,), "rect", (x, y), (w, h or w), 0.0)


def _rail(*sinks):
    return Rail("N", Terminal("J1", voltage=1.0), [Terminal(r, current=i) for r, i in sinks])


def via_entry_board():
    """The case the check is for: the source pad sits on a small F.Cu strip, two small vias take its current into a
    plane. The whole board still moves by 3 % from 0.25 to 0.125 mm."""
    zones = [Zone("N", "B.Cu", [_rect_ring(0, 0, 40e-3, 30e-3)]),
             Zone("N", "F.Cu", [_rect_ring(5.37e-3, 14.39e-3, 7.67e-3, 15.79e-3)]),
             Zone("N", "F.Cu", [_rect_ring(33e-3, 13e-3, 37e-3, 17e-3)])]
    vias = [Via("N", (x * 1e-3, y * 1e-3), 0.5e-3, 0.2e-3, ("F.Cu", "B.Cu")) for x, y in ((7.07, 14.69), (7.27, 15.54))]
    vias += [Via("N", (x * 1e-3, y * 1e-3), 0.6e-3, 0.3e-3, ("F.Cu", "B.Cu"))
             for x, y in ((34.1, 14.1), (35.9, 14.1), (34.1, 15.9), (35.9, 15.9))]
    pads = [_pad("J1", 5.67e-3, 15.09e-3, 0.25e-3), _pad("U1", 35e-3, 15e-3, 2.5e-3)]
    return board_with(pads=pads, zones=zones, vias=vias), _rail(("U1", 1.0))


def neck_board():
    """Large pads, and the grid's error in a narrow slanted neck halfway: outside every window."""
    ring = [(0, 0), (20e-3, 0), (20e-3, 10.1e-3), (22e-3, 10.5e-3), (22e-3, 0), (41e-3, 0), (41e-3, 20e-3),
            (22e-3, 20e-3), (22e-3, 10.56e-3), (20e-3, 10.16e-3), (20e-3, 20e-3), (0, 20e-3)]
    pads = [_pad("J1", 3e-3, 10e-3, 4e-3, 16e-3), _pad("U1", 38e-3, 10e-3, 4e-3, 16e-3)]
    return board_with(pads=pads, zones=[Zone("N", "F.Cu", [ring])]), _rail(("U1", 1.0))


def _pair(board, rail, h):
    nc = net_copper(board, rail.net)
    coarse = solve_dc_once(board, rail, 2 * h, net_cu=nc, keep=True)
    return coarse, solve_dc_once(board, rail, h, net_cu=nc, guess=coarse, keep=True), nc


def _check(board, rail, h):
    coarse, fine, nc = _pair(board, rail, h)
    return coarse, fine, local.local_check(board, rail, coarse, fine, nc, abs(1 - coarse.max_drop / fine.max_drop))


def test_signs_off_a_crowded_source_and_a_finer_board_agrees():
    board, rail = via_entry_board()
    res = run_dc(board, rail, h0=0.5e-3)
    assert res.local is not None and res.local.grid_delta > 0.02, "the board alone must not converge, or this tests nothing"
    assert res.converged and res.delta == res.local.delta < 0.02
    assert res.local.mismatch < 1e-6
    assert res.solution.network is None
    assert any("fine-grid check" in w and "J1, U1" in w for w in res.warnings)
    assert all(severity_of(w) != UNVALIDATED for w in res.warnings)
    assert validation_status({"N": res}, {}) == "validated"
    # the whole board at a quarter of the cell size
    finest = solve_dc_once(board, rail, res.h_used / 4)
    assert res.solution.max_drop == pytest.approx(finest.max_drop, rel=res.delta + 1e-3)


def test_reported_drop_is_still_the_board_solve():
    board, rail = via_entry_board()
    res = run_dc(board, rail, h0=0.5e-3)
    assert res.solution.max_drop == pytest.approx(solve_dc_once(board, rail, 0.125e-3).max_drop, rel=1e-6)


def test_change_outside_the_windows_is_refused():
    board, rail = neck_board()
    res = run_dc(board, rail, h0=0.5e-3)
    assert res.local is not None and res.local.outside > 0.02 and res.local.inside < 0.01
    assert not res.converged and res.delta > 0.02
    assert any(w.startswith("mesh not converged") and "fine-grid check" in w for w in res.warnings)
    assert not validation_status({"N": res}, {}).startswith("validated")


def test_change_inside_the_windows_is_refused():
    """A centre contact far smaller than a cell: the first finer grid already moves the drop by more than the limit."""
    board, rail = annulus_board(0.02e-3, 12e-3, 35e-6)
    rail = Rail("N", Terminal("U1", voltage=1.0), [Terminal("J1", current=1.0)])
    _, fine, c = _check(board, rail, 0.25e-3)
    exact = math.log(12e-3 / 0.02e-3) * RHO_CU_20 / (2 * math.pi * 35e-6)
    assert abs(fine.max_drop / exact - 1) > 0.02
    assert c is None or c.delta > 0.02


def test_closed_form_annulus():
    """Source: a small centre contact; load: the ring around it. What the check passes is right, in absolute terms."""
    board, rail = annulus_board(0.3e-3, 12e-3, 35e-6)
    rail = Rail("N", Terminal("U1", voltage=1.0), [Terminal("J1", current=1.0)])
    _, fine, c = _check(board, rail, 0.125e-3)
    exact = math.log(12 / 0.3) * RHO_CU_20 / (2 * math.pi * 35e-6)
    assert c is not None and c.delta < 0.02 and c.mismatch < 1e-6
    assert fine.max_drop == pytest.approx(exact, rel=0.02)


def test_windows_reproduce_the_board_solve_and_its_shares():
    board, rail = via_entry_board()
    rail = _rail(("U1", 1.0), ("U2", 0.4))
    board = replace(board, pads=[*board.pads, _pad("U2", 20e-3, 27e-3, 1e-3, layer="B.Cu")])
    for h in (0.25e-3, 0.125e-3):
        _, _, c = _check(board, rail, h)
        assert c.mismatch < 1e-6


def test_source_and_load_in_one_window():
    board, rail = via_entry_board()
    board = replace(board, pads=[p for p in board.pads if p.ref == "J1"] + [_pad("U1", 12e-3, 15e-3, 0.5e-3, layer="B.Cu")])
    coarse, fine, c = _check(board, rail, 0.125e-3)
    assert c.mismatch < 1e-6
    finest = solve_dc_once(board, rail, 0.03125e-3)
    assert c.delta >= abs(finest.max_drop / fine.max_drop - 1) - 1e-3


@pytest.mark.parametrize("why", ["too many loads", "window too large", "not half the cell", "tied"])
def test_what_it_cannot_do_stays_unconverged(monkeypatch, why):
    board, rail = via_entry_board()
    coarse, fine, nc = _pair(board, rail, 0.25e-3)
    if why == "too many loads":
        monkeypatch.setattr(local, "MAX_LOADS", 0)
    elif why == "window too large":
        monkeypatch.setattr(local, "MAX_WINDOW_CELLS", 1000)
    elif why == "not half the cell":
        coarse = solve_dc_once(board, rail, 0.49e-3, keep=True)
    else:
        rail = Rail(rail.net, rail.source, [replace(rail.sinks[0], tied=True)])
    assert local.local_check(board, rail, coarse, fine, nc, 0.03) is None


def random_board(seed):
    """Parts on small F.Cu areas joined by a few vias to a B.Cu plane with holes, often with a neck away from the parts.
    No neck in the plane is under 0.15 mm, as in a zone fill; a few gaps are. Sizes in mm until the board is built."""
    r = np.random.default_rng(seed)
    w, h = 30.0, 22.0

    def u(a, b):
        return float(r.uniform(a, b))
    parts, pads, vias, sinks = [], [], [], []
    spots = [(u(4, 8), u(4, h - 4))] + [(u(12, w - 3), u(4, h - 4)) for _ in range(int(r.integers(1, 4)))]
    for k, (x, y) in enumerate(spots):
        ref = f"U{k}" if k else "J1"
        a, b = u(0.5, 1.6), u(0.3, 1.2)
        parts.append(box(x - a, y - b, x + a, y + b))
        for q in range(int(r.integers(1, 4))):
            s, px, py = u(0.2, 0.5), x - a + 0.3, y - b + 0.25 + q * 0.6
            if q == 0 or py + s / 2 < y + b + 0.3:
                pads.append(_pad(ref, px * 1e-3, py * 1e-3, s * 1e-3, num=str(q)))
                parts.append(box(px - s / 2, py - s / 2, px + s / 2, py + s / 2))
        vias += [(x + u(0, a - 0.1), y + u(-b + 0.1, b - 0.1), r.choice([0.2, 0.3])) for _ in range(int(r.integers(1, 5)))]
        if k:
            sinks.append((ref, u(0.2, 1)))
    holes = [Point(u(1, w - 1), u(1, h - 1)).buffer(u(0.25, 0.6)) for _ in range(int(r.integers(0, 120)))]
    if r.random() < 0.5:
        x, y = u(9, 11), u(1, 15)
        holes += [box(x, 0, x + 0.4, y), box(x, y + u(0.2, 3), x + 0.4, h)]
    plane = unary_union([box(0, 0, w, h).difference(unary_union(holes)), *(Point(x, y).buffer(0.25) for x, y, _ in vias)])
    plane = plane.buffer(0.075).buffer(-0.15).buffer(0.075)

    def zones(layer, g):
        return [Zone("N", layer, [[(x * 1e-3, y * 1e-3) for x, y in ring]]) for ring in _hole_free(g)]
    return board_with(pads=pads, zones=zones("B.Cu", plane) + zones("F.Cu", unary_union(parts)),
                      vias=[Via("N", (x * 1e-3, y * 1e-3), (d + 0.3) * 1e-3, d * 1e-3, ("F.Cu", "B.Cu"))
                            for x, y, d in vias]), _rail(*sinks)


@pytest.mark.parametrize("seed, settles", [(4, True), (19, True), (25, True), (0, False), (8, False), (22, False)])
def test_random_boards_against_a_finer_board(seed, settles):
    """A pass must hold on the whole board at a quarter of the cell size. 19 and 25 move by 4 % on the board's own last
    refinement and are settled; 0 and 8 move by less than 2 % there and are not. To extend: any seed works."""
    board, rail = random_board(seed)
    _, fine, c = _check(board, rail, 0.25e-3)
    true = abs(solve_dc_once(board, rail, 0.0625e-3).max_drop / fine.max_drop - 1)
    assert c.settled(0.02) == settles
    assert not c.settled(0.02) or true < 0.02


def test_copper_outside_the_windows_is_held_to_a_quarter():
    c = local.LocalCheck(0.013, 0.006, 0.007, 0.0, 0.0, 0.03, 1e-5, ("J1", "U1"))
    assert not c.settled(0.02)
    assert replace(c, outside=0.004, delta=0.01).settled(0.02)


def test_manifest_names_the_check():
    from emsolver.results import _dc_entry

    res = run_dc(*via_entry_board(), h0=0.5e-3)
    entry = _dc_entry(res)["fine_grid_check"]
    assert entry["refs"] == ("J1", "U1") and entry["delta"] == res.delta


def test_a_hairline_gap_the_cells_bridge_is_refused():
    """A slit of 0.05 mm far from the pads: every board grid here joins its sides, so the halvings agree on a drop that is
    far too low. Only the copper's outline shows it."""
    ring = [(0, 0), (40e-3, 0), (40e-3, 20e-3), (20.08e-3, 20e-3), (20.08e-3, 2e-3), (20.03e-3, 2e-3), (20.03e-3, 20e-3),
            (0, 20e-3)]
    pads = [_pad("J1", 5e-3, 15e-3, 2e-3), _pad("U1", 35e-3, 15e-3, 2e-3)]
    board = board_with(pads=pads, zones=[Zone("N", "F.Cu", [ring])])
    rail = _rail(("U1", 1.0))
    _, fine, c = _check(board, rail, 0.125e-3)
    assert abs(solve_dc_once(board, rail, 0.04e-3).max_drop / fine.max_drop - 1) > 0.1
    assert c.delta < 0.02 and c.outside < 0.005 and c.gap > 0.5 and not c.settled(0.02)
