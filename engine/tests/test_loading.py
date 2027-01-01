"""The share of its current limit each piece of copper carries (dc.loading), on shapes with a hand calculation."""
import numpy as np
import pytest

from cases import board_with, two_layer_stackup

from emsolver.dc.loading import LayerMap, copper_limit_a, copper_width_m, merge_maps, necks
from emsolver.dc.network import Rail, Terminal
from emsolver.dc.run import run_dc
from emsolver.findings import current_findings
from emsolver.model import Pad, Track, Zone

T = 35e-6
MM = 1e-3


def pads(x1, w0, w1, y=0.0):
    return [Pad("J1", "1", "V", ("F.Cu",), "rect", (0.0, y), (0.2 * MM, w0), 0.0),
            Pad("U1", "1", "V", ("F.Cu",), "rect", (x1, y), (0.2 * MM, w1), 0.0)]


def solve(board, amps, h=None):
    return run_dc(board, Rail("V", Terminal("J1", voltage=5.0), [Terminal("U1", current=amps)]), h).solution


def rect(x0, x1, w):
    return [(x0, -w / 2), (x1, -w / 2), (x1, w / 2), (x0, w / 2)]


def test_limit_is_ipc_2221_and_its_inverse():
    # 1 mm of 35 um copper, 10 K: 54.25 mil^2, 0.048 * 10^0.44 * 54.25^0.725 = 2.39 A outside, half of it inside
    assert copper_limit_a(1 * MM, T, True) == pytest.approx(2.39, abs=0.01)
    assert copper_limit_a(1 * MM, T, False) == pytest.approx(copper_limit_a(1 * MM, T, True) / 2)
    assert copper_width_m(float(copper_limit_a(0.7 * MM, T, False)), T, False) == pytest.approx(0.7 * MM)


@pytest.mark.parametrize("end", [(20.0, 0.0), (14.0, 14.0), (18.0, 7.0)])
@pytest.mark.parametrize("amps", [1.0, 1.6])  # 0.5 mm: 1.45 A
def test_a_track_carries_its_current_in_its_own_width_at_any_angle(end, amps):
    w = 0.5 * MM
    end = (end[0] * MM, end[1] * MM)
    p = [Pad(r, "1", "V", ("F.Cu",), "circle", at, (w, w), 0.0) for r, at in (("J1", (0.0, 0.0)), ("U1", end))]
    s = solve(board_with(pads=p, tracks=[Track("F.Cu", "V", (0.0, 0.0), end, w)], stackup=two_layer_stackup(T, T)), amps)
    share, width = s.loading[0]
    g = s.grids[0]
    j, i = int((end[1] / 2 - g.y0) / g.h), int((end[0] / 2 - g.x0) / g.h)
    assert share[j, i] == pytest.approx(amps / copper_limit_a(w, T, True), rel=0.06)
    # the exact width where it decides; elsewhere what the cells give, which changes the share by a few percent only
    assert width[j, i] == pytest.approx(w, rel=0.06 if amps > 1.45 else 0.2)


@pytest.mark.parametrize("h", [None, 0.2 * MM, 0.05 * MM])
def test_a_neck_between_two_pours_is_found_with_its_width_on_any_mesh(h):
    neck = 0.8 * MM
    zones = [Zone("V", "F.Cu", [rect(-0.1 * MM, 8 * MM, 8 * MM), rect(7.9 * MM, 11.1 * MM, neck),
                                rect(11 * MM, 19.1 * MM, 8 * MM)])]
    b = board_with(pads=pads(19 * MM, 8 * MM, 8 * MM), zones=zones, stackup=two_layer_stackup(T, T))
    s = solve(b, 3.0, h)
    found = necks(b, s)
    assert len(found) == 1
    n = found[0]
    assert 7.5 * MM < n.x < 11.5 * MM and abs(n.y) < 0.5 * MM
    assert n.width == pytest.approx(neck, rel=0.12)
    assert n.current == pytest.approx(3.0, rel=0.12)
    assert n.needed == pytest.approx(copper_width_m(3.0, T, True), rel=0.15)
    f, = current_findings(b, s, "V")
    assert (f.rule, f.severity, f.layer, f.id) == ("COPPER-CURRENT", "warn", "F.Cu", "CU-001")


def test_wide_copper_is_judged_on_ten_millimetres():
    b = board_with(pads=pads(40 * MM, 30 * MM, 30 * MM), zones=[Zone("V", "F.Cu", [rect(-0.1 * MM, 40.1 * MM, 30 * MM)])],
                   stackup=two_layer_stackup(T, T))
    s = solve(b, 6.0)
    share, width = s.loading[0]
    mid = share.shape[0] // 2, share.shape[1] // 2
    assert width[mid] == pytest.approx(10 * MM)
    assert share[mid] == pytest.approx(2.0 / copper_limit_a(10 * MM, T, True), rel=0.05)
    assert not necks(b, s)


def test_merged_maps_keep_every_peak_and_put_vias_on_top():
    a = np.full((100, 100), 0.1, np.float32)
    a[3, 7] = 0.9
    fine, coarse = LayerMap("F.Cu", 0.0, 0.0, 0.01 * MM, a), LayerMap("F.Cu", 0.0, 0.0, 1 * MM, np.full((4, 4), 0.2, np.float32))
    m = merge_maps([fine, coarse], [(3.5 * MM, 3.5 * MM, 0.3 * MM, 0.05)])
    assert np.nanmax(m.values) == pytest.approx(0.9)
    assert m.values[int(3.5 * MM / m.h), int(3.5 * MM / m.h)] == pytest.approx(0.05)  # the via's own, not the copper around it
    assert m.values[int(2.5 * MM / m.h), int(2.5 * MM / m.h)] == pytest.approx(0.2)
    assert merge_maps([LayerMap("F.Cu", 0, 0, 1, np.full((2, 2), np.nan))]) is None
