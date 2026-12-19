"""BLAS threads of the plane model's solves (ruling R8.8, R11.7).

The plane model's work is many small dense solves (the modal sweep's reduced systems, ARPACK's vectors, the branch
networks) next to other work on the same cores (a DC job, the validation gate, the app): more BLAS threads than free
cores only contend there (the validation gate's case 4 took 100-176 s with 4 threads on busy cores, about 1 s capped).
The engine process caps them before numpy is loaded (cli.py sets OPENBLAS_NUM_THREADS, OMP_NUM_THREADS and
MKL_NUM_THREADS to 1 unless the environment already sets them), which covers the sidecar, `emsolver run` and
`python -m emsolver`; the test suite's conftest does the same. Where numpy was loaded first (a host program), capped()
limits them for the duration of a block through threadpoolctl when it is importable, and is a no-op otherwise. On idle
cores the cap can cost time where the reduced systems are wide: the 8-layer perf board's sweep (about 600) took 64 s
capped and 46 s with 4 threads.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

BLAS_THREADS = 1


@contextmanager
def capped() -> Iterator[None]:
    """BLAS limited to BLAS_THREADS threads inside the block (threadpoolctl, when importable)."""
    try:
        from threadpoolctl import threadpool_limits
    except ImportError:
        yield
        return
    with threadpool_limits(limits=BLAS_THREADS, user_api="blas"):
        yield
