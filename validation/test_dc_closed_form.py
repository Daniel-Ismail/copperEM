"""DC solver against closed-form answers. Tolerances and their reasons: validation/README.md."""

import math

import pytest
from cases import angled_track_board, annulus_board, strip_board, two_layer_via_board, via_in_plane_board

from emsolver.constants import RHO_CU_20
from emsolver.dc import solve_dc_once


@pytest.mark.parametrize("h", [0.1e-3, 0.05025e-3, 0.2e-3])  # aligned, unaligned, contact narrower than a cell
def test_strip_resistance(h):  # tolerance 0.5 %
    b, rail = strip_board(L=20e-3, w=1e-3, t=35e-6)
    r = solve_dc_once(b, rail, h=h).max_drop / 1.0
    assert r == pytest.approx(RHO_CU_20 * (20e-3 - 0.1e-3) / (1e-3 * 35e-6), rel=5e-3)


def test_annulus_spreading():  # tolerance 3 % after convergence
    from emsolver.dc import run_dc  # noqa: PLC0415  (run_dc arrives with the convergence loop)

    b, rail = annulus_board(a=1e-3, b=10e-3, t=35e-6)
    res = run_dc(b, rail, h0=0.4e-3)
    assert res.converged
    assert res.solution.max_drop / 1.0 == pytest.approx(math.log(10) / (2 * math.pi * 35e-6 / RHO_CU_20), rel=3e-2)


def test_via_chain():  # 4 vias in parallel between an equipotential top plate and bottom plate
    b, rail = two_layer_via_board(n_vias=4, drill=0.3e-3, h_between=1.5e-3)
    r_via = RHO_CU_20 * 1.5e-3 / (math.pi * ((0.15e-3) ** 2 - (0.125e-3) ** 2))
    assert solve_dc_once(b, rail, h=0.25e-3).max_drop == pytest.approx(r_via / 4, rel=2e-2)


def test_determinism():
    b, rail = strip_board(20e-3, 1e-3, 35e-6)
    a1, a2 = solve_dc_once(b, rail, 0.1e-3), solve_dc_once(b, rail, 0.1e-3)
    assert a1.v.tobytes() == a2.v.tobytes()


@pytest.mark.parametrize("h", [0.4e-3, 0.25e-3, 0.12e-3, 0.06e-3])
def test_via_spreading_into_plane(h):  # tolerance 3 % at every cell size: via attachment must not depend on h
    b, rail = via_in_plane_board(b=10e-3, drill=0.3e-3, t=35e-6, barrel=1.5e-3)
    sigma_t = 35e-6 / RHO_CU_20
    r_barrel = RHO_CU_20 * 1.5e-3 / (math.pi * ((0.15e-3) ** 2 - (0.125e-3) ** 2))
    expected = r_barrel + math.log(10e-3 / 0.15e-3) / (2 * math.pi * sigma_t)
    assert solve_dc_once(b, rail, h).max_drop == pytest.approx(expected, rel=3e-2)


@pytest.mark.parametrize("angle", [45.0, 30.0])
@pytest.mark.parametrize("h", [0.2e-3, 0.1e-3])
def test_angled_track_resistance(angle, h):  # tolerance 3 %: a thin track off the grid axes
    b, rail = angled_track_board(L=20e-3, w=0.3e-3, angle_deg=angle)
    expected = RHO_CU_20 * (20e-3 - 0.1e-3) / (0.3e-3 * 35e-6)
    assert solve_dc_once(b, rail, h).max_drop == pytest.approx(expected, rel=3e-2)


@pytest.mark.parametrize("angle", [45.0, 30.0])
def test_angled_track_converges(angle):  # tolerance 3 % after convergence
    from emsolver.dc import run_dc  # noqa: PLC0415

    b, rail = angled_track_board(L=20e-3, w=0.3e-3, angle_deg=angle)
    res = run_dc(b, rail)
    assert res.converged
    assert res.solution.max_drop == pytest.approx(RHO_CU_20 * (20e-3 - 0.1e-3) / (0.3e-3 * 35e-6), rel=3e-2)


def test_return_strip_closed_form():  # tolerance 1 %: GND return of a 50 x 5 mm strip carrying 2 A
    from dataclasses import replace  # noqa: PLC0415

    from emsolver.dc.network import rho_at  # noqa: PLC0415
    from emsolver.dc.return_net import run_return  # noqa: PLC0415
    from emsolver.project import RailSpec  # noqa: PLC0415

    b, _ = strip_board(L=50e-3, w=5e-3, t=35e-6)
    b = replace(b, pads=[replace(p, ref="U1") if p.ref == "J2" else p for p in b.pads])
    res, reason = run_return(b, RailSpec("RAIL", 1.0, "J1", [("U1", 2.0)], ref_net="N"))
    assert reason is None and res.dc.converged
    assert res.load_rise_v["U1"] == pytest.approx(2 * rho_at(20) * 50e-3 / (5e-3 * 35e-6), rel=1e-2)
