import math

import pytest
from cases import board_with

from emsolver.model import CopperLayer, Dielectric, Stackup
from emsolver.stackup_compare import compare_stackup


def _board(cu=("F.Cu", "B.Cu"), t=(35e-6, 35e-6), dielectrics=None):
    cu_l = [CopperLayer(n, i, x) for i, (n, x) in enumerate(zip(cu, t))]
    d = dielectrics or [Dielectric(1.5e-3, 4.3, 0.02) for _ in range(len(cu) - 1)]
    return board_with(stackup=Stackup(cu_l, d))


def _kicad(cu=("F.Cu", "B.Cu"), t=(0.035, 0.035), dielectric=((1.5, 4.3, 0.02),), mid=None):
    out = [{"name": "F.SilkS", "type": "other", "thickness_mm": 0.0, "parts": []}]
    for i, n in enumerate(cu):
        out.append({"name": n, "type": "copper", "thickness_mm": t[i], "parts": []})
        if i < len(cu) - 1:
            out.append({"name": f"dielectric {i + 1}", "type": "dielectric", "thickness_mm": 0.0,
                        "parts": [{"thickness_mm": a, "epsilon_r": b, "loss_tangent": c}
                                  for a, b, c in (mid or dielectric)]})
    return out


def test_same_stackup_has_no_differences():
    assert compare_stackup(_board(), _kicad()) == []


def test_same_stackup_with_sublayers_combined_like_the_loader():
    two = [(1.0, 4.0, 0.01), (0.5, 4.6, 0.03)]
    t = 1.5e-3
    eps = t / (1.0e-3 / 4.0 + 0.5e-3 / 4.6)
    tan = (1.0 * 0.01 + 0.5 * 0.03) / 1.5
    b = _board(dielectrics=[Dielectric(t, eps, tan)])
    assert compare_stackup(b, _kicad(mid=two)) == []


def test_thinner_copper_is_reported():
    got = compare_stackup(_board(), _kicad(t=(0.035, 0.018)))
    assert got == ["B.Cu: thickness 35.0 µm in the board file, 18.0 µm in KiCad"]


def test_copper_within_tolerance_is_same():
    assert compare_stackup(_board(), _kicad(t=(0.0354, 0.0346))) == []


def test_dielectric_eps_r_change_is_reported():
    got = compare_stackup(_board(), _kicad(dielectric=((1.5, 4.1, 0.02),)))
    assert got == ["dielectric between F.Cu and B.Cu: εr 4.30 in the board file, 4.10 in KiCad"]


def test_dielectric_thickness_and_tan_d_are_reported():
    got = compare_stackup(_board(), _kicad(dielectric=((1.6, 4.3, 0.0150),)))
    assert got == ["dielectric between F.Cu and B.Cu: thickness 1500.0 µm in the board file, 1600.0 µm in KiCad",
                   "dielectric between F.Cu and B.Cu: tan δ 0.0200 in the board file, 0.0150 in KiCad"]


def test_different_copper_lists_are_one_difference_and_skip_the_rest():
    b = _board(cu=("F.Cu", "In1.Cu", "In2.Cu", "B.Cu"), t=(35e-6,) * 4)
    got = compare_stackup(b, _kicad(t=(0.001, 0.001)))
    assert got == ["copper layers differ: F.Cu, In1.Cu, In2.Cu, B.Cu in the board file, F.Cu, B.Cu in KiCad"]
    swapped = compare_stackup(_board(cu=("F.Cu", "B.Cu")), _kicad(cu=("B.Cu", "F.Cu")))
    assert swapped == ["copper layers differ: F.Cu, B.Cu in the board file, B.Cu, F.Cu in KiCad"]


def test_no_dielectric_between_copper_is_the_loader_default():
    b = _board(dielectrics=[Dielectric(0.1e-3, 4.5, 0.02)])
    k = _kicad()
    k = [x for x in k if x["type"] != "dielectric"]
    assert compare_stackup(b, k) == []


@pytest.mark.parametrize("bad", [
    None, {}, [1], [{"name": "F.Cu"}], [{"name": "F.Cu", "type": "metal", "thickness_mm": 0.1, "parts": []}],
    [{"name": "F.Cu", "type": "copper", "thickness_mm": "0.035", "parts": []}],
    [{"name": "F.Cu", "type": "copper", "thickness_mm": float("nan"), "parts": []}],
    [{"name": "F.Cu", "type": "copper", "thickness_mm": True, "parts": []}],
    [{"name": 3, "type": "copper", "thickness_mm": 0.1, "parts": []}],
    [{"name": "d", "type": "dielectric", "thickness_mm": 0, "parts": None}],
    [{"name": "d", "type": "dielectric", "thickness_mm": 0, "parts": [{"thickness_mm": 1}]}],
    [{"name": "d", "type": "dielectric", "thickness_mm": 0,
      "parts": [{"thickness_mm": "x", "epsilon_r": 4, "loss_tangent": 0}]}],
])
def test_bad_shapes_raise_value_error(bad):
    with pytest.raises(ValueError):
        compare_stackup(_board(), bad)


def test_epsilon_zero_does_not_divide_by_zero():
    got = compare_stackup(_board(), _kicad(dielectric=((1.5, 0.0, 0.02),)))
    assert all("εr" in g or "thickness" in g or "tan" in g for g in got)
