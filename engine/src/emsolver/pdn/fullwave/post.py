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

The f_lo rule (f_lo_rule, spec §6.5, §6.7; Task 20a's case-6 study): f_lo = K / t_end by how the run ended, never
below the Debye fit's band (FwRun.f_fit). K = F_LO_PER_T (5) for a run to its bound; F_LO_PER_T_RINGDOWN (1) for one
stopped on its ring-down (ringdown_at: every port 50 dB down over the last 10 % of the time): on case 6's records
(fit 30 MHz, stopped at 2.40 ns, f_lo 417 MHz), Z = V I^-1 is within 0.35 % of the 42 ns record at f_lo for every cut
where the stop holds (2.4-30 ns), within 0.8 % at f_lo / 2; F_LO_PER_T_CAP (5) for one stopped by its time limit
before it rang down, conservative (case 6 cut at 1.8-2.2 ns, its currents 38-49 dB down: within 0.6 % from 5 / t_end
to 3 GHz, but 1.8-4.8 % at 4 GHz near the cavity's resonances; a cut record's peaks may be under-resolved whatever
its f_lo, and the result says so).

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

import bisect
import json
import math
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np

from . import FullwaveError

F_LO_PER_T = 5.0  # f_lo = F_LO_PER_T / t_end (spec §6.5: "a few / simulated time"): a run to its bound
F_LO_PER_T_RINGDOWN = 1.0  # f_lo of a run stopped on its ring-down (f_lo_rule; Task 20a's case-6 study)
F_LO_PER_T_CAP = 5.0  # f_lo of a run stopped by its time limit before it rang down (f_lo_rule): conservative
RINGDOWN_STOP_DB = 50.0  # ringdown_at: a run stops once its port signals are this far below their peak ...
RINGDOWN_WINDOW = 0.1  # ... over the last RINGDOWN_WINDOW of the time elapsed (no stop on a passing zero crossing)
_ENDED_K = {"end_db": F_LO_PER_T, "max_steps": F_LO_PER_T, "ringdown": F_LO_PER_T_RINGDOWN,
            "time_cap": F_LO_PER_T_CAP}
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
    ended: str  # "end_db" its end criterion, "max_steps" its bound, "ringdown" the ring-down stop, "time_cap" its
    # share of the time limit (f_lo_rule)
    rung_down: bool = True  # False: the record ends less than RINGDOWN_DB below its peak (check_run)
    f_fit: float | None = None  # Hz: the Debye fit's lower band edge (FwSettings.f_lo), when known: f_lo's floor
    budget_s: float | None = None  # s: the run's share of its check's time limit, if it had one

    @property
    def excite_name(self) -> str:
        return self.names[self.excite]

    @property
    def t_end(self) -> float:
        """Simulated time, s."""
        return self.steps * self.dt

    @property
    def f_lo(self) -> float:
        return f_lo_rule(self.t_end, self.ended, self.f_fit)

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


def f_lo_rule(t_end: float, ended: str, f_fit: float | None = None) -> float:
    """The lowest frequency (Hz) a record of simulated time t_end (s) is trusted at, by how it ended (spec §6.5,
    §6.7): K / t_end, K F_LO_PER_T for a run to its bound or its end criterion ("max_steps", "end_db"),
    F_LO_PER_T_RINGDOWN for one stopped on its ring-down ("ringdown": its ports RINGDOWN_STOP_DB down, what is left
    of the response is below that), F_LO_PER_T_CAP for one stopped by its time limit ("time_cap": cut short,
    conservative); never below f_fit (the Debye fit's band: the dielectric model holds above it), when given.
    ValueError for any other `ended`."""
    try:
        k = _ENDED_K[ended]
    except KeyError:
        raise ValueError(f"unknown end of a run {ended!r}: one of {', '.join(_ENDED_K)}") from None
    out = k / t_end
    return max(out, f_fit) if f_fit is not None else out


def _last_loud(a: np.ndarray, db: float) -> np.ndarray:
    """For each sample n of the envelope a (N,), the last sample m <= n louder than db below the peak up to n (-1 for
    none): a stack of ever smaller values (each sample pops those it is as loud as), searched for the last one above
    the threshold."""
    n = len(a)
    peak = np.maximum.accumulate(a) if n else a
    thr = peak * 10 ** (-db / 20)
    out = np.full(n, -1, dtype=np.int64)
    idx: list[int] = []
    neg: list[float] = []  # -a of the stack: ascending, for bisect
    for k in range(n):
        v = float(a[k])
        while neg and -neg[-1] <= v:
            neg.pop()
            idx.pop()
        neg.append(-v)
        idx.append(k)
        j = bisect.bisect_left(neg, -float(thr[k])) - 1  # entries with -a < -thr, i.e. a > thr: a prefix
        out[k] = idx[j] if j >= 0 else -1
    return out


def _envelopes(u: np.ndarray, i: np.ndarray):
    """The largest |u| and the largest |i| of any port at each sample: (N,) each."""
    for x in (u, i):
        yield np.max(np.abs(np.atleast_2d(np.asarray(x, dtype=float))), axis=0)


def ringdown_at(t: np.ndarray, u: np.ndarray, i: np.ndarray, *, db: float | None = None,
                window: float | None = None) -> float | None:
    """The time (s) at which the ring-down stop holds first on a record (t (N,), u and i (P, N) every port's): the
    first sample time T with every port's voltage db (RINGDOWN_STOP_DB by default) below the voltages' peak up to T
    over the last `window` (RINGDOWN_WINDOW by default) of the time elapsed, [T (1 - window), T], and the currents the
    same below theirs (the port cell's displacement current rings longer than the voltage, Task 18). None when it
    never holds (still ringing, or no signal). The runner checks it (ringdown_now) on the probe files while openEMS
    runs."""
    db = RINGDOWN_STOP_DB if db is None else db
    w = RINGDOWN_WINDOW if window is None else window
    t = np.asarray(t, dtype=float)
    if t.size < 2:
        return None
    ok = np.ones(t.size, dtype=bool)
    lo = np.searchsorted(t, t * (1 - w), side="left")  # each window's first sample
    for a in _envelopes(u, i):
        if not np.any(a > 0):
            return None
        ok &= (_last_loud(a, db) < lo) & (np.maximum.accumulate(a) > 0)
    hit = np.flatnonzero(ok)
    return float(t[hit[0]]) if hit.size else None


def ringdown_now(t: np.ndarray, u: np.ndarray, i: np.ndarray, *, db: float | None = None,
                 window: float | None = None) -> bool:
    """Whether the ring-down stop (ringdown_at) holds at the record's last sample: the voltages over the last `window`
    of the time elapsed db below their peak, and the currents below theirs."""
    db = RINGDOWN_STOP_DB if db is None else db
    w = RINGDOWN_WINDOW if window is None else window
    t = np.asarray(t, dtype=float)
    if t.size < 2:
        return False
    inside = t >= t[-1] * (1 - w)
    for a in _envelopes(u, i):
        peak = float(a.max()) if a.size else 0.0
        if not peak > 0 or float(a[inside].max()) > peak * 10 ** (-db / 20):
            return False
    return True


def cut_at_ringdown(run: FwRun, db: float | None = None) -> FwRun:
    """A run stopped on its ring-down ("ringdown") cut at the first sample where the stop holds (ringdown_at): the
    runner notices the ring-down some seconds after it holds (it polls the probe files), so the record is cut where
    it held, the same on every machine (the validation record reproduces). Any other run, or one where it never
    holds, as it is."""
    if run.ended != "ringdown":
        return run
    at = ringdown_at(run.t, run.u, run.i, db=db)
    if at is None:
        return run
    n = int(np.searchsorted(run.t, at, side="right"))
    return replace(run, t=run.t[:n], u=run.u[:, :n], i=run.i[:, :n], steps=round(at / run.dt))


def read_run(workdir: Path, names: list[str] | tuple[str, ...], excite: int) -> FwRun:
    """The FwRun of the run in workdir (runner.run_excitation): every port's probes (port i = names[i]) on one time
    base, and the run's record (RUN_FILE: also the Debye fit's band edge and the run's share of a time limit, when
    it has them)."""
    workdir = Path(workdir)
    try:
        info = json.loads((workdir / RUN_FILE).read_text(encoding="utf-8"))
        dt, steps, ended = float(info["dt"]), int(info["steps"]), str(info["ended"])
        f_fit = float(info["f_fit"]) if info.get("f_fit") is not None else None
        budget_s = float(info["budget_s"]) if info.get("budget_s") is not None else None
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
    return FwRun(tuple(names), int(excite), t, u, i, dt, steps, ended, f_fit=f_fit, budget_s=budget_s)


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
