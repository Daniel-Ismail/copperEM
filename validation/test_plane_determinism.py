"""Validation case 9 (spec §8): determinism. The same board solved twice by the 2D plane model, each time from an
empty cache (every mesh, near-field correction, modal model and sweep built again), gives a bit-identical Z_board at
every frequency of the run, and a bit-identical Z_in, band and markers.

Thread settings, the same in both runs: BLAS capped at one thread (validation/conftest.py sets OPENBLAS_NUM_THREADS,
OMP_NUM_THREADS and MKL_NUM_THREADS to 1 before numpy loads, as the engine process does; run_pdn_plane's
threads.capped() also limits BLAS through threadpoolctl when it is importable), and the plane model's own pool at
threads.workers() (every core this process may run on, threads.WORKERS unset). The pool computes each item as a
serial loop would (threads.py), so the result does not depend on the number of workers; a BLAS with more than one
thread is not covered here (its reductions may be ordered differently from run to run).

Board: GND In1, VDD In2, GND In3 (two cavities sharing the VDD plate, 40 x 30 mm, 0.2 mm), GND stitching vias at the
corners, a 3 x 3 via-in-pad load U1, three decaps and a VRM: two cavities, stitch runs and a multi-pin port, so the
modal model, the convergence pair and the pool all take part."""

from __future__ import annotations

import os

import numpy as np
from cases import six_layer_gnd_vdd_gnd
from emsolver.pdn.elements import Decap, Vrm
from emsolver.pdn.plane import run as pr
from emsolver.pdn.plane import threads
from emsolver.project import RailSpec

MM = 1e-3
SPEC = RailSpec("VDD", 1.0, "U2", [("U1", 1.0)], port_ref="U1", load_step_a=1.0)
DECAPS = [Decap("C1 group 100n", 2, 100e-9, 0.02, 0.5e-9, 0.9, "datasheet", True, ("C1", "C2")),
          Decap("C3 group 10u", 1, 10e-6, 0.005, 0.6e-9, 0.9, "datasheet", True, ("C3",))]
VRM = Vrm(1e-3, 1e-9, "user")


def _cap(ref, x, y):
    return {"ref": ref, "kind": "decap", "at": (x * MM, y * MM), "pkg": "Capacitor_SMD:C_0402_1005Metric",
            "pins": [(-0.5 * MM, 0.0, "VDD", True), (0.5 * MM, 0.0, "GND", True)]}


def _board():
    load = {"ref": "U1", "kind": "load", "at": (25 * MM, 15 * MM), "pkg": "BGA",
            "pins": [((i - 1) * MM, (j - 1) * MM, "VDD" if (i + j) % 2 == 0 else "GND", True)
                     for i in range(3) for j in range(3)]}
    vrm = {"ref": "U2", "kind": "vrm", "at": (5 * MM, 5 * MM), "pkg": "SOT",
           "pins": [(0.0, -0.5 * MM, "VDD", True), (0.0, 0.5 * MM, "GND", True)]}
    parts = [load, vrm, _cap("C1", 21, 15), _cap("C2", 25, 19), _cap("C3", 10, 22)]
    stitch = [(2 * MM, 2 * MM), (38 * MM, 2 * MM), (2 * MM, 28 * MM), (38 * MM, 28 * MM)]
    return six_layer_gnd_vdd_gnd(a=40 * MM, b=30 * MM, stitch=stitch, parts=parts)


def _solve():
    pr.clear_cache()
    r = pr.run_pdn_plane(_board(), SPEC, DECAPS, VRM, 0.05, 1e8)
    curve = pr.curve_for(r, "U1")
    assert r.model == "2d" and curve is not None
    zb = curve.zb(r.f, 1.0)
    pr.clear_cache()
    return r, zb


def test_two_runs_bit_identical():
    for var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        assert os.environ.get(var) == "1", f"{var}: this test relies on BLAS capped at one thread (module docstring)"
    assert threads.WORKERS is None
    a, zb_a = _solve()
    b, zb_b = _solve()
    assert len(a.cavities) == 2 and zb_a.shape[1] == len(a.ports) >= 5
    assert np.array_equal(a.f, b.f)
    assert np.array_equal(zb_a, zb_b)  # bit for bit, every port pair at every frequency
    for name in ("z_complex", "z", "z_lo", "z_hi"):
        assert np.array_equal(getattr(a, name), getattr(b, name)), name
    assert a.markers == b.markers and a.quality.h == b.quality.h and a.quality.modes == b.quality.modes
