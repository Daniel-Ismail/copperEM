"""BLAS threads of the plane model's solves (ruling R8.8, R11.7).

The plane model's work is many small dense solves (the modal sweep's reduced systems, ARPACK's vectors, the branch
networks) next to other work on the same cores (a DC job, the validation gate, the app): more BLAS threads than free
cores only contend there (the validation gate's case 4 took 100-176 s with 4 threads on busy cores, about 1 s capped).
The engine process caps them before numpy is loaded (cli.py sets OPENBLAS_NUM_THREADS, OMP_NUM_THREADS and
MKL_NUM_THREADS to 1 unless the environment already sets them), which covers the sidecar, `emsolver run` and
`python -m emsolver`; the test suite's conftest does the same. Where numpy was loaded first (a host program), capped()
limits them for the duration of a block through threadpoolctl when it is importable, and is a no-op otherwise.

The cores are used instead by running independent work side by side (ruling R12.1): pmap runs a function over items
in a pool of workers() threads, each calling BLAS with its one thread. LAPACK, the batched matrix products and
SuperLU's solves release the GIL, so the sweep's reduced solves scale with the cores (3.7x on 4 measured) and the
direct solves less (2.3x: the factorisation keeps part of it). Each item is computed exactly as in a serial loop, so
the results do not depend on the number of workers. A function given to pmap must not call pmap itself (one pool);
start runs one beside the caller in a thread of its own, which may.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import contextmanager
from typing import TypeVar

BLAS_THREADS = 1
WORKERS: int | None = None  # threads of pmap; None: the cores this process may run on

_T = TypeVar("_T")
_R = TypeVar("_R")
_POOL: ThreadPoolExecutor | None = None
_POOL_SIZE = 0
_POOL_LOCK = threading.Lock()


def workers() -> int:
    """pmap's thread count: WORKERS, else the cores this process may run on (its affinity mask where there is one)."""
    if WORKERS is not None:
        return max(1, int(WORKERS))
    return len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)


def _pool(n: int) -> ThreadPoolExecutor:
    global _POOL, _POOL_SIZE
    with _POOL_LOCK:
        if _POOL is None or _POOL_SIZE != n:
            if _POOL is not None:
                _POOL.shutdown(wait=False)
            _POOL, _POOL_SIZE = ThreadPoolExecutor(n, thread_name_prefix="emsolver-plane"), n
        return _POOL


def pmap(fn: Callable[[_T], _R], items: Sequence[_T]) -> list[_R]:
    """[fn(x) for x in items], in workers() threads (in this one when there is one worker or one item)."""
    n = workers()
    if n == 1 or len(items) <= 1:
        return [fn(x) for x in items]
    return list(_pool(n).map(fn, items))


def start(fn: Callable[[], _R]) -> Future[_R]:
    """fn() in a thread of its own, beside the caller's work (run now, in this thread, with one worker). The thread
    is not one of pmap's workers, so fn may call pmap: its items share the pool with the caller's."""
    done: Future[_R] = Future()

    def go() -> None:
        try:
            done.set_result(fn())
        except BaseException as e:  # noqa: BLE001 -- handed to the caller through the future
            done.set_exception(e)

    if workers() > 1:
        threading.Thread(target=go, name="emsolver-plane-beside", daemon=True).start()
    else:
        go()
    return done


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
