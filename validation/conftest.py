"""Validation suite: engine results against closed-form references (see README.md)."""

import os

# BLAS threads capped before numpy loads, as the engine process caps them (engine/tests/conftest.py says why).
for _var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "1")
