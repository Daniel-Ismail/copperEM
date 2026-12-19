"""openEMS probe files -> port voltages and currents -> U(f), I(f) -> Z (spec §6.4, §6.5).

openEMS writes each probe of csx.write_xml to a file of its name in the run's directory: port_ut_<i> (the port's
voltage, V(rail) - V(reference)) and port_it_<i> (its current, into the rail), i the port's index in FwModel.ports.
Each is a text file of "% ..." header lines and then rows "t value" (s, V or A), sampled every few time steps: the
voltage at n dt, the current half a time step later, at (n + 1/2) dt (the H field's time). read_port puts the current
on the voltage's times by linear interpolation: the samples are many per period of f_top, so this is exact to about
(pi f dt)^2 / 4 relative (1e-5 at f_top), far below the run's own accuracy.

to_freq is the Fourier integral of the samples, X(f) = sum x(t_n) exp(-j 2 pi f t_n) h (h the sample spacing). A
run ends on the end criterion (energy down end_db from its peak) or on its max_steps; what the probes have not seen by
then is missing at low frequency, and §6.5 trusts the result only above f_lo = F_LO_PER_T / t_end (f_lo()).

z_full: P excitations (port k driven through R_t, every other port terminated in R_t, spec §6.4's full check) give
P columns of port voltages and currents; stacking them, Z = V I^-1 exactly.

FwRun is one excitation's record (read_run, the cache): the port names in the model's order (a region crop drops
ports, so a port is named, never only numbered), the time base, every port's u and i, and how the run ended.

A record must be whole and sane before it is cached:
- read_run: the probes must end within one probe interval of the run's end, steps x dt. Otherwise the record is
  truncated, or its probe files are not that run's, and read_run raises FullwaveError. The tolerance also allows
  RECORD_RTOL of steps x dt, because openEMS prints dt to 6 digits.
- check_run (runner.run_excitations calls it before FwCache.put): every u and i finite, and the record not growing:
  the largest |u| of any port over its last RINGDOWN_TAIL of samples (at least 2) at most GROW_DB above the largest
  |u| before them, and the same for i. Otherwise it raises FullwaveError: openEMS diverged (NaN, inf, or growing
  signals), and the record is not cached. A record that does not grow but whose end is less than RINGDOWN_DB below
  its peak (ringdown_db) is kept: a high-Q board stopped by its max_steps, hours of stepping that are valid above f_lo
  (spec §6.5). check_run returns False for it (FwRun.rung_down, kept in the cache), and the comparison and the result
  carry a warning (compare.py). This is a sanity bound, not the accuracy criterion. Accuracy is f_lo = F_LO_PER_T /
  t_end (spec §6.5); in the f_lo study the ports were 50 dB down at a usable t_end. Measured with the real openEMS:
  the one-port test case, run to an end criterion of -20 dB, ends with its voltages 27.6 dB and its currents 17.2 dB
  below their peaks (the port current carries the port cell's displacement current, which rings longer)."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import FullwaveError

F_LO_PER_T = 5.0  # f_lo = F_LO_PER_T / t_end (spec §6.5: "a few / simulated time")
RUN_FILE = "run.json"  # runner.run_excitation's record beside the probe files: dt, steps, how the run ended
RECORD_RTOL = 1e-5  # read_run: steps x dt is known to this (openEMS prints dt to 6 digits)
RINGDOWN_DB = 10.0  # check_run: the end of a record at least this far below its peak (a factor 3.16 in amplitude)
RINGDOWN_TAIL = 0.05  # check_run: the end of a record is its last 5 % of samples (at least 2)
GROW_DB = 1.0  # check_run: an end more than this above the peak before it is growth (openEMS diverged)


@dataclass(frozen=True)
class FwRun:
    """One excitation's result: every port's voltage and current over the run, by name."""

    names: tuple[str, ...]  # every port of the model, FwModel.ports order: the rows of u and i
    excite: int  # the excited port, index in names
    t: np.ndarray  # (N,) s, the sample times (the voltage's)
    u: np.ndarray  # (P, N) V(rail) - V(reference), V
    i: np.ndarray  # (P, N) current into the rail, A (on the same times)
    dt: float  # openEMS's time step, s
    steps: int  # time steps run
    ended: str  # "end_db": the end criterion; "max_steps": the run's bound (f_lo from the bound)
    rung_down: bool = True  # False: the record ends less than RINGDOWN_DB below its peak (check_run)

    @property
    def excite_name(self) -> str:
        return self.names[self.excite]

    @property
    def t_end(self) -> float:
        """Simulated time, s."""
        return self.steps * self.dt

    @property
    def f_lo(self) -> float:
        return f_lo(self.t_end)

    def freq(self, f: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """(U, I), each (F, P): every port's voltage and current at the frequencies f (Hz)."""
        f = np.asarray(f, dtype=float)
        uf, if_ = to_freq(self.t, self.u, self.i, f)
        return uf.T, if_.T


def _read_probe(path: Path) -> tuple[np.ndarray, np.ndarray]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise FullwaveError(f"openEMS wrote no {path.name} in {path.parent}: {e.strerror or e}") from None
    rows = []
    for line in text.splitlines():
        if line.startswith("%") or not line.strip():
            continue
        parts = line.split()
        if len(parts) != 2:
            break  # a partial last line (a run killed while writing)
        try:
            rows.append((float(parts[0]), float(parts[1])))
        except ValueError:
            break
    if not rows:
        raise FullwaveError(f"{path.name} in {path.parent} holds no samples")
    data = np.asarray(rows)
    return data[:, 0], data[:, 1]


def read_port(workdir: Path, i: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(t, u(t), i(t)) of port i (index in FwModel.ports) from its probe files in workdir: the current on the
    voltage's times (module docstring), over the span both files hold."""
    workdir = Path(workdir)
    tu, u = _read_probe(workdir / f"port_ut_{i}")
    ti, cur = _read_probe(workdir / f"port_it_{i}")
    keep = tu <= ti[-1] + 1e-3 * (tu[1] - tu[0] if len(tu) > 1 else 0.0)
    tu, u = tu[keep], u[keep]
    if len(ti) > 1:  # the voltage's first time is before the current's first one: extend it by a line
        ti = np.concatenate([[2 * ti[0] - ti[1]], ti])
        cur = np.concatenate([[2 * cur[0] - cur[1]], cur])
    return tu, u, np.interp(tu, ti, cur)


def to_freq(t: np.ndarray, u: np.ndarray, i: np.ndarray, f: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(U(f), I(f)): the Fourier integral of the samples u(t), i(t) (uniform t; u and i of shape (..., N), the
    result (..., F)) (module docstring)."""
    t = np.asarray(t, dtype=float)
    f = np.atleast_1d(np.asarray(f, dtype=float))
    h = float(t[1] - t[0]) if len(t) > 1 else 1.0
    kernel = np.exp(-2j * np.pi * np.outer(t, f)) * h  # (N, F)
    return np.asarray(u) @ kernel, np.asarray(i) @ kernel


def z_full(u: np.ndarray, i: np.ndarray) -> np.ndarray:
    """(F, P, P) Z = V I^-1 from P excitations: u[f, port, k], i[f, port, k] the port voltages and currents (into
    the ports) of excitation k."""
    u = np.asarray(u)
    i = np.asarray(i)
    if u.ndim != 3 or u.shape != i.shape or u.shape[1] != u.shape[2]:
        raise FullwaveError(f"Z = V I^-1 needs as many excitations as ports: V {u.shape}, I {i.shape}")
    # Z I = V  <=>  I^T Z^T = V^T
    return np.swapaxes(np.linalg.solve(np.swapaxes(i, 1, 2), np.swapaxes(u, 1, 2)), 1, 2)


def f_lo(t_end: float) -> float:
    """The lowest frequency a run of simulated time t_end (s) is trusted at (spec §6.5): F_LO_PER_T / t_end."""
    return F_LO_PER_T / t_end


def read_run(workdir: Path, names: list[str] | tuple[str, ...], excite: int) -> FwRun:
    """The FwRun of the run in workdir (runner.run_excitation): every port's probes (port i = names[i]) on one time
    base, and the run's record (RUN_FILE)."""
    workdir = Path(workdir)
    try:
        info = json.loads((workdir / RUN_FILE).read_text(encoding="utf-8"))
        dt, steps, ended = float(info["dt"]), int(info["steps"]), str(info["ended"])
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise FullwaveError(f"no run record ({RUN_FILE}) in {workdir}: {e}") from None
    ports = [read_port(workdir, k) for k in range(len(names))]
    n = min(len(t) for t, _, _ in ports)
    t = ports[0][0][:n]
    for tk, _, _ in ports:
        if not np.allclose(tk[:n], t, rtol=0, atol=1e-6 * max(abs(t[-1]), 1e-30)):
            raise FullwaveError(f"the probes in {workdir} are not sampled at the same times")
    t_end = steps * dt
    h = float(t[1] - t[0]) if n > 1 else math.inf
    if n < 2 or abs(t[-1] - t_end) > h + RECORD_RTOL * t_end:
        raise FullwaveError(f"truncated record in {workdir}: its probes hold {n} samples, the last at {t[-1]:.6g} s, "
                            f"but the run went {steps} steps of {dt:.6g} s, to {t_end:.6g} s (one probe interval: "
                            f"{h:.3g} s)")
    u = np.stack([uk[:n] for _, uk, _ in ports])
    i = np.stack([ik[:n] for _, _, ik in ports])
    return FwRun(tuple(names), int(excite), t, u, i, dt, steps, ended)


def _tail(run: FwRun) -> int:
    """Samples at the end of the record that are its tail (RINGDOWN_TAIL, at least 2)."""
    return max(2, math.ceil(RINGDOWN_TAIL * len(run.t)))


def _ends(run: FwRun):
    """(what, peak, peak before the tail, end) of the voltages and of the currents: the largest |x| of any port over
    the whole record, before its last RINGDOWN_TAIL, and over that tail."""
    tail = _tail(run)
    for what, x in (("voltages", run.u), ("currents", run.i)):
        a = np.abs(x)
        before = a[:, :-tail]
        yield (what, float(a.max()) if a.size else 0.0, float(before.max()) if before.size else 0.0,
               float(a[:, -tail:].max()) if a.size else 0.0)


def ringdown_db(run: FwRun) -> float:
    """How far (dB) the end of the record (its last RINGDOWN_TAIL) is below its peak: the worse of voltages and
    currents (module docstring). inf for a record that ends at zero."""
    out = math.inf
    for _what, peak, _before, end in _ends(run):
        if peak > 0 and end > 0:
            out = min(out, 20 * math.log10(peak / end))
    return out


def check_run(run: FwRun) -> bool:
    """Raise FullwaveError if `run` must not be cached: a u or i that is NaN or inf, a record no longer than its tail
    (nothing before it to judge growth by), no signal, or signals that grow (their end more than GROW_DB above their
    peak before it). Otherwise True when the record has rung down RINGDOWN_DB
    from its peak, False when it has not (kept, FwRun.rung_down; module docstring)."""
    if not (np.all(np.isfinite(run.u)) and np.all(np.isfinite(run.i))):
        raise FullwaveError(f"openEMS run diverged (excitation {run.excite_name}): its port signals hold NaN or inf; "
                            "not cached")
    tail = _tail(run)
    if len(run.t) <= tail:
        raise FullwaveError(f"openEMS run record too short to check (excitation {run.excite_name}): {len(run.t)} "
                            f"samples, none before its last {tail}; not cached")
    for what, peak, before, end in _ends(run):
        if not peak > 0:
            raise FullwaveError(f"openEMS run has no signal (excitation {run.excite_name}): every port's "
                                f"{what[:-1]} is zero; not cached")
        if end > before * 10 ** (GROW_DB / 20):
            db = 20 * math.log10(end / before) if before > 0 else math.inf
            raise FullwaveError(f"openEMS run diverged (excitation {run.excite_name}): its port {what} grow, their "
                                f"end {db:.1f} dB above their peak before it; not cached")
    return ringdown_db(run) >= RINGDOWN_DB
