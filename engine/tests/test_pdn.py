import math
from pathlib import Path

import numpy as np
import pytest

from emsolver.constants import C0, EPS0
from emsolver.io.kicad import load_kicad_pcb
from emsolver.pdn import CavityPlane, Decap, Vrm, detect_decaps, parse_value, plane_capacitance, run_pdn, z_cavity, z_decap
from emsolver.pdn.run import find_plane

DEMO_B = load_kicad_pcb(Path(__file__).resolve().parents[2] / "examples" / "demo" / "demo.kicad_pcb")
p_center_off_axis = CavityPlane(0.093, 0.034, 75e-6, 4.2, 0.02, (0.2 * 0.093, 0.3 * 0.034), 4e-3)


def test_series_resonance_and_esr():  # validation case: exact
    d = Decap("c", 1, 100e-9, 0.03, 0.5e-9, 1.0, "user", True)
    f0 = 1 / (2 * math.pi * math.sqrt(100e-9 * 0.5e-9))
    assert abs(z_decap(d, np.array([f0]))[0]) == pytest.approx(0.03, rel=1e-9)


def test_bank_of_n_divides_impedance():
    one = Decap("c", 1, 1e-6, 0.01, 0.6e-9, 1.0, "user", True)
    four = Decap("c", 4, 1e-6, 0.01, 0.6e-9, 1.0, "user", True)
    f = np.logspace(5, 9, 11)
    assert np.allclose(z_decap(four, f), z_decap(one, f) / 4, rtol=1e-12)


def test_plane_capacitance():  # validation case 4a, 1 %
    assert plane_capacitance(p_center_off_axis) == pytest.approx(EPS0 * 4.2 * 0.093 * 0.034 / 75e-6, rel=1e-2)


def test_first_cavity_resonance():  # validation case 4b, 2 %
    f = np.linspace(600e6, 1000e6, 4001)
    z = np.abs(z_cavity(p_center_off_axis, f))
    assert f[np.argmax(z)] == pytest.approx(C0 / (2 * 0.093 * math.sqrt(4.2)), rel=2e-2)


def test_cavity_is_inductive_below_first_mode():
    f = np.array([10e6, 20e6])
    z = z_cavity(p_center_off_axis, f)
    assert np.all(z.imag > 0) and z[1].imag / z[0].imag == pytest.approx(2.0, rel=0.02)


def test_value_parsing():
    vals = [parse_value(s) for s in ["100nF", "22uF", "4u7", "1µF", "0.1uF/16V", "10p", "2.2uF 25V"]]
    assert vals == pytest.approx([100e-9, 22e-6, 4.7e-6, 1e-6, 0.1e-6, 10e-12, 2.2e-6])
    assert parse_value("DNP") is None


def test_detect_decaps_groups_demo():
    groups = {d.name: d for d in detect_decaps(DEMO_B, "+0V85_CORE")}
    assert set(groups) == {"C30 group 100nF 0201", "C10 group 22uF 0603"}
    g = groups["C30 group 100nF 0201"]
    assert g.n == 4 and g.c == pytest.approx(100e-9) and g.esl == pytest.approx(0.25e-9 + 0.3e-9)
    assert g.source == "default" and not g.confirmed


def test_find_plane_demo():
    p, warn = find_plane(DEMO_B, "+0V85_CORE", "GND", "U1")
    assert (p.a, p.b) == pytest.approx((93e-3, 34e-3), rel=1e-6)
    assert p.d == pytest.approx(75e-6) and p.eps_r == pytest.approx(4.2)
    assert not any("irregular" in w for w in warn)


def test_target_and_band():
    r = run_pdn(DEMO_B, "+0V85_CORE", "GND", "U1", detect_decaps(DEMO_B, "+0V85_CORE"), Vrm(0.6e-3, 15e-9, "user"),
                0.85, 0.03, 3.0, 1e8)
    assert r.z_target == pytest.approx(0.85 * 0.03 / 3.0)
    assert np.all(r.z_lo <= r.z + 1e-15) and np.all(r.z <= r.z_hi + 1e-15)
    assert set(r.unconfirmed) == {"C30 group 100nF 0201", "C10 group 22uF 0603"}
    assert r.markers["M2"][0] == pytest.approx(1e8)
    assert r.markers["M3"][0] == pytest.approx(C0 / (2 * 93e-3 * math.sqrt(4.2)), rel=1e-6)
    m1 = r.markers["M1"]
    assert m1 is not None and m1[1] > r.z_target and m1[0] <= 1e8


def test_no_plane_warns_and_still_solves():
    r = run_pdn(DEMO_B, "SW_CORE", "GND", "U3", [], Vrm(1e-3, 10e-9, "user"), 0.85, 0.03, 1.0, 1e8)
    assert any("no plane" in w for w in r.warnings) and r.markers["M3"] is None
    assert np.isfinite(r.z).all()


def test_port_without_pad_on_net_is_a_setup_error():
    from emsolver.dc import DcSetupError

    with pytest.raises(DcSetupError, match=r"port U1 has no pad on net 'SW_CORE'"):
        run_pdn(DEMO_B, "SW_CORE", "GND", "U1", [], Vrm(1e-3, 10e-9, "user"), 0.85, 0.03, 1.0, 1e8)
    with pytest.raises(DcSetupError, match=r"net 'GDN' not found on the board; did you mean GND"):
        run_pdn(DEMO_B, "SW_CORE", "GDN", "U3", [], Vrm(1e-3, 10e-9, "user"), 0.85, 0.03, 1.0, 1e8)


def test_m1_is_the_worst_point_of_the_first_band_over_target():
    args = (DEMO_B, "+0V85_CORE", "GND", "U1", detect_decaps(DEMO_B, "+0V85_CORE"), Vrm(0.6e-3, 15e-9, "user"),
            0.85, 0.03, 3.0, 1e8)
    m1 = run_pdn(*args).markers["M1"]
    dense = run_pdn(*args, f=np.logspace(5, 9, 40001))  # reference: 10000 points per decade
    over = dense.z > dense.z_target
    i0 = int(np.argmax(over))
    i1 = i0 + int(np.argmin(over[i0:]))  # first point back under the target
    k = i0 + int(np.argmax(dense.z[i0:i1]))
    assert m1[0] == pytest.approx(dense.f[k], rel=1e-3) and m1[1] == pytest.approx(dense.z[k], rel=1e-4)
    assert m1[1] < dense.z[(dense.f <= 1e8)].max()  # not the worst point overall: the first band's
