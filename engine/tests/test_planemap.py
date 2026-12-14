import numpy as np
import pytest

from emsolver.pdn.cavity import transfer_map, z_cavity
from emsolver.pdn.planemap import current_shares, element_impedances, plane_map


def test_transfer_at_port_equals_self_impedance(demo_plane):
    p = demo_plane
    for f in (1e6, 3e8, 1e9):
        t = transfer_map(p, f, np.array([p.port[0]]), np.array([p.port[1]]), obs_w=p.port_w)[0, 0]
        assert t == pytest.approx(z_cavity(p, np.array([f]))[0], rel=5e-3)


def test_transfer_map_rows_are_y_and_columns_are_x(demo_plane):
    p = demo_plane
    xs, ys = np.array([0.01, 0.04, 0.08]), np.array([0.005, 0.03])
    t = transfer_map(p, 5e8, xs, ys, obs_w=1e-3)
    assert t.shape == (2, 3)
    one = transfer_map(p, 5e8, xs[2:], ys[:1], obs_w=1e-3)[0, 0]
    assert t[0, 2] == pytest.approx(one, rel=1e-12)


def test_find_plane_sets_the_origin_to_the_fill_min_corner(demo_board, demo_plane):
    zone = next(z for z in demo_board.zones if z.net == "+0V85_CORE")
    pts = np.array([q for r in zone.filled for q in r])
    assert demo_plane.origin == pytest.approx(tuple(pts.min(axis=0)), abs=1e-12)


def test_shares_sum_to_one(demo_spec, demo_pdn):
    s = current_shares(demo_pdn.f, demo_pdn.decaps, demo_pdn.vrm, demo_pdn.plane)
    assert np.allclose(sum(s.values()), 1.0, atol=1e-9) and {"VRM", "Plane C"} <= s.keys()


def test_element_impedances_are_keyed_like_the_shares(demo_pdn):
    r = demo_pdn
    z = element_impedances(r.f, r.decaps, r.vrm, r.plane)
    s = current_shares(r.f, r.decaps, r.vrm, r.plane)
    assert list(z) == list(s) == ["VRM", *[d.name for d in r.decaps], "Plane C"]
    lumped = 1 / sum(1 / v for v in z.values())  # the lumped network alone: the share of each is Z_lumped / Z_k
    assert np.allclose(lumped + z_cavity(r.plane, r.f), r.z_complex, rtol=1e-9)  # the elements run_pdn used
    for k in z:
        assert np.allclose(s[k], lumped / z[k], rtol=1e-12)


def test_plane_map_uniform_at_low_frequency(demo_board, demo_spec, demo_pdn):
    m = plane_map(demo_board, demo_spec, demo_pdn.decaps, demo_pdn.vrm, 1e3)
    z = m.z_ohm[np.isfinite(m.z_ohm)]
    assert z.max() / z.min() < 1.05 and np.isnan(m.z_ohm).any()


def test_plane_map_shows_mode_at_first_resonance(demo_board, demo_spec, demo_pdn):
    m = plane_map(demo_board, demo_spec, demo_pdn.decaps, demo_pdn.vrm, demo_pdn.markers["M3"][0])
    z = m.z_ohm[np.isfinite(m.z_ohm)]
    assert z.max() / z.min() > 3


def test_plane_map_at_port_matches_pdn_curve(demo_board, demo_spec, demo_pdn):
    f = 2e7
    m = plane_map(demo_board, demo_spec, demo_pdn.decaps, demo_pdn.vrm, f)
    assert m.z_port_ohm == pytest.approx(np.interp(f, demo_pdn.f, demo_pdn.z), rel=0.02)


def test_plane_map_grid_covers_the_plane_from_its_origin(demo_board, demo_spec, demo_pdn):
    p = demo_pdn.plane
    m = plane_map(demo_board, demo_spec, demo_pdn.decaps, demo_pdn.vrm, 2e7)
    assert (m.x0_mm, m.y0_mm) == pytest.approx((p.origin[0] * 1e3, p.origin[1] * 1e3))
    assert m.h_mm == pytest.approx(max(p.a, p.b) * 1e3 / 96)
    assert m.z_ohm.shape == (m.ny, m.nx) and m.z_ohm.dtype == np.float32
    assert m.nx * m.h_mm >= p.a * 1e3 - 1e-9 and m.ny * m.h_mm >= p.b * 1e3 - 1e-9
    assert (m.nx - 1) * m.h_mm < p.a * 1e3 and (m.ny - 1) * m.h_mm < p.b * 1e3
    u1 = np.mean([q.center for q in demo_board.pads if q.ref == "U1" and q.net == "+0V85_CORE"], axis=0)
    assert m.port_mm == pytest.approx(tuple(u1 * 1e3))
