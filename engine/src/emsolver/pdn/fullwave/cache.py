"""Per-excitation full-wave results, cached by a hash of everything they depend on (spec §6.4): re-running after a
capacitor change costs nothing (the elements are attached afterwards), and a cancelled full check resumes with the
excitations it finished.

Layout: cache_dir()/fullwave/<key>/exc_<i>.npz, one file per excitation i (the index of the excited port in
FwModel.ports; the key holds the port list, names and boxes, so i names the same port for the same key). Each holds
the run's FwRun (post.py): the port names, the time base, every port's u(t) and i(t), the time step, the steps run,
how the run ended and whether it rang down (post.check_run; a record without the field has). Time-domain, so any
frequency grid (and the run's f_lo) can be had from it.

The key (FwCache.key) is the SHA-256 of: CACHE_VERSION; the model's geometry (every metal, via, strap and the
outline, as WKB, with their z), its stackup (the dielectrics' z, eps_r, tan_d) and cavity spans; the mesh lines; the
ports (names, boxes, axes); R_t, f_top, f_lo (the Debye fit's band and the run's bound), the end criterion, the Debye
variant and the fit's constants (poles per decade, margin); and the openEMS version. Since Task 20a also the mesh
preset (FwModel.preset) and the ring-down stop (its level and window), each only when set (not fine, a stop): a fine
run to its bound keeps the key it had. Floats are hashed by their exact bits.

Writes are atomic: the npz goes to a temp file in the same directory, then os.replace. Two puts of one excitation at
once (two runs of it, each in its own work directory: runner.py) each write a whole file of their own, and the last
rename stays: a reader sees one complete record or the other, never a mix. On Windows a rename and an open of the
same file refuse each other for a moment (PermissionError): each side tries again for up to REPLACE_WAIT_S, so a put
while a get reads is neither lost nor read as a miss. A file that cannot be read back whole
(truncated, garbled) is a miss, never an error; the next put replaces it. A record with NaN or inf is refused."""

from __future__ import annotations

import contextlib
import hashlib
import os
import struct
import tempfile
import time
import zipfile
from pathlib import Path

import numpy as np

from . import csx
from .geometry import FwModel
from .locate import cache_dir
from .mesh import FwMesh
from .post import RINGDOWN_WINDOW, FwRun

CACHE_VERSION = 1  # bump when the run, its post-processing or this file's layout changes what a key means
END_DB = -50.0
_ENDED = ("end_db", "max_steps", "ringdown", "time_cap")  # post.f_lo_rule


REPLACE_WAIT_S = 1.0  # a put's rename is tried again for this long while a reader has the target open (Windows)
_REPLACE_TRIES = 20


def _replace(tmp: str, path: Path) -> None:
    """os.replace(tmp, path). Windows refuses it (PermissionError) while another thread or process has `path` open, as
    a get does for a moment: tried again up to _REPLACE_TRIES times over REPLACE_WAIT_S, then the error is raised."""
    for k in range(_REPLACE_TRIES):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if k == _REPLACE_TRIES - 1:
                raise
            time.sleep(REPLACE_WAIT_S / _REPLACE_TRIES)


class _Hash:
    def __init__(self) -> None:
        self.h = hashlib.sha256()

    def tag(self, s: str) -> None:
        b = s.encode("utf-8")
        self.h.update(struct.pack("<I", len(b)) + b)

    def num(self, *vs: float) -> None:
        for v in vs:
            self.h.update(struct.pack("<d", float(v)))

    def arr(self, a) -> None:
        a = np.ascontiguousarray(np.asarray(a, dtype="<f8"))
        self.h.update(struct.pack("<Q", a.size) + a.tobytes())

    def geom(self, g) -> None:
        b = g.wkb
        self.h.update(struct.pack("<Q", len(b)) + b)


class FwCache:
    """cache_dir()/fullwave/<key>/exc_<i>.npz (module docstring)."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root is not None else cache_dir() / "fullwave"

    @staticmethod
    def key(m: FwModel, mesh: FwMesh, r_t: float, f_top: float, *, f_lo: float | None = None,
            end_db: float = END_DB, debye: str = "all", version: str = "", stop_db: float | None = None) -> str:
        """The hash of everything a run of `m` on `mesh` depends on (module docstring); f_lo None is write_xml's
        default (f_top / csx.F_LO_RATIO). The mesh preset (m.preset) and the ring-down stop (stop_db, the runner's
        RINGDOWN_STOP_DB; None: none, a run to its bound) are in it, except for fine without a stop: those keys are
        the ones they had before presets (the recorded validation runs)."""
        h = _Hash()
        h.tag(f"copperem-fullwave-{CACHE_VERSION}")
        if m.preset != "fine":
            h.tag(f"preset {m.preset}")
        if stop_db is not None:  # the record is cut where the stop holds (post.cut_at_ringdown): its window too
            h.tag("ringdown stop")
            h.num(stop_db, RINGDOWN_WINDOW)
        h.tag("metals")
        for layer, g, z0, z1 in m.metals:
            h.tag(layer)
            h.geom(g)
            h.num(z0, z1)
        h.tag("vias")
        for v in m.vias:
            h.num(*v)
        h.tag("straps")
        for name, g, z in m.straps:
            h.tag(name)
            h.geom(g)
            h.num(z)
        h.tag("outline")
        h.geom(m.outline)
        h.tag("dielectrics")
        for d in m.dielectrics:
            h.num(*d)
        h.tag("cavities")
        for span in m.cavities:
            h.num(*span)
        h.tag("mesh")
        for lines in (mesh.x, mesh.y, mesh.z):
            h.arr(lines)
        h.tag("ports")
        for name, box, axis in m.ports:
            h.tag(name)
            h.num(*box, axis)
        h.tag("run")
        h.num(r_t, f_top, f_top / csx.F_LO_RATIO if f_lo is None else f_lo, end_db)
        h.tag(debye)
        h.num(csx.POLES_PER_DECADE, csx.POLE_MARGIN_DECADES)
        h.tag(version)
        return h.h.hexdigest()

    def path(self, key: str, i: int) -> Path:
        return self.root / key / f"exc_{int(i)}.npz"

    def get(self, key: str, i: int) -> FwRun | None:
        """The cached run of excitation i, or None (not there, or unreadable)."""
        path = self.path(key, i)
        for k in range(_REPLACE_TRIES):
            try:
                with np.load(path, allow_pickle=False) as z:
                    names = tuple(str(v) for v in z["names"])
                    run = FwRun(names, int(z["excite"]), z["t"].copy(), z["u"].copy(), z["i"].copy(),
                                float(z["dt"]), int(z["steps"]), str(z["ended"]),
                                bool(z["rung_down"]) if "rung_down" in z.files else True,
                                float(z["f_fit"]) if "f_fit" in z.files else None,
                                float(z["budget_s"]) if "budget_s" in z.files else None)
                break
            except PermissionError:  # Windows: a put's rename is replacing the file this moment (_replace)
                if k == _REPLACE_TRIES - 1:
                    return None
                time.sleep(REPLACE_WAIT_S / _REPLACE_TRIES)
            except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
                return None
        p, n = run.u.shape if run.u.ndim == 2 else (-1, -1)
        if run.excite != int(i) or len(names) != p or run.i.shape != (p, n) or run.t.shape != (n,) \
                or run.ended not in _ENDED:
            return None
        return run

    def put(self, key: str, i: int, u: np.ndarray, i_: np.ndarray, *, t: np.ndarray, names: tuple[str, ...],
            dt: float, steps: int, ended: str, rung_down: bool = True, f_fit: float | None = None,
            budget_s: float | None = None) -> None:
        """Store excitation i's run: u, i_ (P, N) every port's voltage and current on the times t (N,), the ports'
        names (P, FwModel.ports order), openEMS's time step, the steps run, how it ended ("end_db", "max_steps",
        "ringdown" or "time_cap": post.f_lo_rule), whether it rang down (post.check_run), the Debye fit's lower band
        edge f_fit (Hz) and, for a run under a time limit, its share of it (budget_s, s). Atomic (module
        docstring)."""
        u, i_, t = np.asarray(u, dtype=float), np.asarray(i_, dtype=float), np.asarray(t, dtype=float)
        if u.ndim != 2 or u.shape[0] != len(names):
            raise ValueError(f"u has {u.shape[0] if u.ndim == 2 else '?'} rows for {len(names)} port names")
        if i_.shape != u.shape or t.shape != (u.shape[1],):
            raise ValueError(f"u {u.shape}, i {i_.shape} and t {t.shape} do not hold the same samples")
        if not 0 <= int(i) < len(names) or ended not in _ENDED:
            raise ValueError(f"bad run record: excitation {i} of {len(names)} ports, ended {ended!r}")
        if not (np.all(np.isfinite(u)) and np.all(np.isfinite(i_)) and np.all(np.isfinite(t))):
            raise ValueError("a run record with NaN or inf is never cached (post.check_run)")
        path = self.path(key, i)
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=path.stem + ".", suffix=".tmp", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as fh:
                extra = {k: np.float64(v) for k, v in (("f_fit", f_fit), ("budget_s", budget_s)) if v is not None}
                np.savez(fh, names=np.array(names, dtype=str), excite=np.int64(i), t=t, u=u, i=i_,
                         dt=np.float64(dt), steps=np.int64(steps), ended=np.array(ended),
                         rung_down=np.bool_(rung_down), **extra)
            _replace(tmp, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
