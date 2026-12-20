"""Decap mounting inductance (spec 6.4): the closed-form model against FastHenry 3D solves (see README.md).

The cases and their reference values live in the engine package (emsolver/pdn/mount_l_cases.json) so the frozen
sidecar can re-check them at run time (mount_l_validated); tools/fasthenry/make_cases.py writes them.
"""

import pytest

from emsolver.pdn.mounting import TOL, load_cases, mount_inductance, mount_l_validated, reference_case

DOC = load_cases()
CASES = {c["geometry"]["name"]: c for c in DOC["cases"]}


def test_required_cases_present():
    # spec 6.4: via-in-pad, short escape, long escape, one via per pad
    for name in ("via_in_pad", "short_escape", "long_escape"):
        assert CASES[name]["geometry"]["vias_per_pad"] == 1
    assert all(c["source"] for c in CASES.values())


@pytest.mark.parametrize("name", sorted(CASES))
def test_case_within_tolerance(name):
    case = CASES[name]
    g, body_len = reference_case(case["geometry"])
    model = mount_inductance(g, body_len).total_h
    ref = case["reference_h"]
    assert TOL == 0.20 and abs(model - ref) / ref <= TOL, f"{name}: model {model:.3e} H vs {ref:.3e} H"


PHYS = {c["geometry"]["name"]: c for c in DOC["phys_cases"]}


@pytest.mark.parametrize("name", sorted(CASES))
def test_near_closure_vs_physical_copper(name):
    """R20.5: the near closure (the plane model's branch: the surface loop down to the near plane) of each spec-6.4
    footprint within 20 % of FastHenry on its physical copper closed in the near plane ("<case>_phys_near": the real
    pads and gap, via pads, barrels; tools/fasthenry/make_cases.py inp_phys, drawn without the model's strips)."""
    g, body_len = reference_case(CASES[name]["geometry"])
    model = mount_inductance(g, body_len, closure="near").total_h
    ref = PHYS[f"{name}_phys_near"]["reference_h"]
    assert TOL == 0.20 and abs(model - ref) / ref <= TOL, f"{name}: model {model:.3e} H vs {ref:.3e} H"


def test_validated_flag_true():
    ok, why = mount_l_validated()
    assert ok, why
