"""2D against full-wave (spec §6.4, §6.6) and the sign-off curve (spec §7.3).

FwResult is a finished full-wave check of one rail as the comparison and the sign-off use it: the quick check's one
run (the sign-off load excited, every other port terminated in R_t: its terminated responses z_term, (F, P), the
port voltages per amp into the load, Z_in in the load's column) or the full check's P runs (Z_board = V I^-1,
z_full_runs). fw_result makes one from the runs (runner.run_excitations, the cache); `evaluate` gives the same at any
frequency (the runs are time records: post.to_freq), `at` uses it.

z_full_runs stacks the runs' port voltages and currents by excited port, in the model's port order, and checks the
current matrix I per frequency before Z = V I^-1: openEMS steps in single precision (about 1e-7 relative), so a
cond(I) above COND_MAX (1e5) would leave Z with more than about 1 % of noise. An ill-conditioned I is a port that
carries next to no current in every run, an open port: z_full_runs names it (the left singular vector of I's smallest
singular value peaks at that port's row) and raises FullwaveError. geometry.build_fw_model already leaves out the ports
whose pads reach no plate (the demo's U5), so this is a backstop.

compare (§6.4, §6.6) works on the terminated responses, both checks alike: the full-wave's (the quick run's z_term,
or network.z_terminated of the full check's Z_board) against the 2D Z_board with the same terminations on every other
port: R_t (network.z_terminated) for the full check, whose terminations are applied to V I^-1 as exact R_t; for the
quick check the ones its run had, as its probes see them (FwResult.loads, -U_o / I_o: openEMS's lumped R_t reads as
R_t (0.89 - 0.10j) at 3 GHz on case 7's pad ports, its cell's own field with it; with exact R_t on the 2D side the
quick check read 2.1 dB and a 2 % peak shift where the full check reads 1.6 dB and 0.7 %); apples to apples,
R17.2: the full-wave port of a stacked-strap part carries its straps' residual loop (FwModel.strap_l), so j w strap_l
is added to that 2D port's self term, for the comparison only. Over the band [f_lo, min(f_top, 3 f_max)], on a grid
of PER_DECADE points per decade (local maxima refined on a finer one):

- peaks: the load's Z_in (the sign-off response). A peak is a local maximum of |Z| (dB) with a prominence of at least
  PROMINENCE_DB; each 2D peak in the band is matched to the nearest full-wave peak within MATCH (and each full-wave
  peak in the band to a 2D one): (f_2d, f_fw, f_fw / f_2d - 1), within PEAK_TOL (3 %) to pass. A pair is judged when
  either of its peaks lies in the band (a full-wave peak inside it whose 2D partner lies just past its top too). A
  peak with no partner is a disagreement (NaN in the tuple: a resonance one model has and the other has not).
- |Z| off the peaks, every response (Z_in and the voltage at every other port per amp): |dB(fw) - dB(2d)| within
  DB_TOL (2 dB). Three rules make "off the peaks" exact:
  1. the full-wave's frequency axis is aligned on the 2D one through the matched peaks (f_fw / f_2d interpolated
     linearly in log f between them, the end ratios held beyond): a peak shift is the first criterion's and is not
     counted again on the skirts of the peak, where it dominates |Z| (a Q = 30 resonance moved 2 %, inside PEAK_TOL,
     reads 3.9 dB high 5 % from its peak without the alignment);
  2. the off-peak mask: frequencies within MASK (5 %, in f) of a matched peak, of any prominent peak or dip (prominence
     PROMINENCE_DB) of either response, aligned, are left out. There the level is the resonance's own (its height and
     its depth are set by loss: the full-wave copper is lossless, PEC), not the board's.
  3. the ends: the peaks and dips are searched for, and the mask built, on the data past the band's top where it
     exists, up to hi (1 + MATCH) (every peak and dip found there masks the band too: a resonance 1 % past the top
     whose skirt reaches into the band is masked like one inside it; unmasked, a Q 20 against Q 200 resonance read
     2.2 dB there). The search starts at f_lo, never below (the full-wave is not trusted there, §6.5), so it always
     stops short of lo / (1 + MATCH) at the low end; at the top it stops short where the models do (the full-wave's
     f_top, or the 2D sweep's top in pdn/plane/run.py, at or near the band's top). At an end where it stops short a
     peak past the end cannot be located: a peak with no partner within MATCH of that end is not judged (its
     partner may lie past it), and |Z| within MATCH of that end is left out: a peak past the end may pair with one
     inside, and rule 1 would align the skirts (a Q = 30 resonance moved 2.5 % reads 3 dB off 5 % from its peak
     unaligned). So |Z| is judged on [f_lo (1 + MATCH), hi] (Comparison.judged), and on less where the top stops
     short. Build both models past the band's top by MATCH to have the top judged.
  The worst |dB| outside the mask is max_db, at at_hz (the 2D axis).
An empty band (f_lo at or above min(f_top, 3 f_max)) is not compared: Comparison.compared False, passed False and
the reason, never an agreement. Nor is a band in which nothing was judged: no resonance in it and no |Z| point left
(rule 3 trims a band whose top is at most f_lo (1 + MATCH) to nothing, re-review N1; or the mask covers all of it). A
band with a resonance pair but no |Z| point left is compared on the pair alone, judged an empty range.

A disagreement names its likely causes in §6.6's order, only those that apply (BoardFacts: board_facts): edge
fringing on a small plane (Hammerstad's edge extension, hammerstad_dl, the one fringing model here, in the 2D model's
cavities and in validation case 6: the fringing share of the smallest cavity's plane capacitance, at least
FRINGING_MIN, its plane the rectangle of its outer outline's area and perimeter; the 2D model grows its cavities by
that extension (cavities.py, Task 20d), and the text says so, but on a small plane the full-wave's fringing reads more:
case 7's openEMS plane capacitance is 4.8-6.1 % above its plates' less the Debye share, Hammerstad's 1.7-1.9 %;
fringing lowers the full-wave's resonances, so it is not named when the only failures are full-wave resonances above
their 2D partners), a signal layer inside the pair (Cavity.between_copper), plate-edge coupling (a rail plate that
does not cover its reference plate, or the reverse, by more than EDGE_MIN of its area), dielectric dispersion (the
full-wave's Debye fit, csx.debye_fit, has eps' = eps_r only at its band's middle and (2 / pi) tan_d ln 10 more a
decade below, less a decade above; the 2D model's eps_r is constant; named on any lossy board), mounting closed forms
(the 2D ports' via, escape and pad inductances; the stacked straps' residual where there are any), conductor loss
(the full-wave copper is PEC), mesh (both models').

The sign-off curve (§7.3): with a current full check, from f_lo up (and up to the full-wave's top) the point-by-point
maximum of the 2D and full-wave |Z_in| and of their bands (signoff_curve), the 2D curve elsewhere; signoff_source
names the engine that set each point. pdn/plane/run.py applies it.

Units: SI (Hz, ohm, H, m; plane_mm in mm for the text)."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

import numpy as np
from scipy.signal import find_peaks

from ...model import Board
from ..plane.cavities import _fill, find_cavities, hammerstad_dl, plane_rect
from ..plane.network import _attach, z_terminated
from . import FullwaveError
from .post import FwRun, ringdown_db, z_full

PEAK_TOL = 0.03  # §6.6: resonance frequencies within 3 % (starting threshold)
DB_TOL = 2.0  # §6.6: |Z| within 2 dB off the peaks (starting threshold)
COND_MAX = 1e5  # z_full_runs: cond(I) above this is an open port (module docstring)
PROMINENCE_DB = 3.0  # a peak or a dip: a local extremum with at least this prominence in dB
MATCH = 0.15  # a peak's partner in the other model: the nearest peak within this (relative f)
MASK = 0.05  # the off-peak mask: this far (relative f) around every peak and dip
PER_DECADE = 100  # compare's grid
REFINE = 21  # points of the finer grid across the two grid steps around a peak
BAND_FMAX = 3.0  # §6.6: the band's top is min(f_top, BAND_FMAX x f_max)
FRINGING_MIN = 0.01  # edge fringing named as a cause from this share of the plane capacitance
EDGE_MIN = 0.01  # plate-edge coupling named from this share of a plate's area outside the other plate


@dataclass(frozen=True, eq=False)
class FwResult:
    """A finished full-wave check (module docstring). z_term: quick, (F, P) the port voltages per amp into the excited
    port (Z_in in its column), every other port in r_t; zb: full, (F, P, P) Z_board. f_lo: the latest run's (spec
    §6.5); stale: its hash no longer the board's (§7.3)."""

    key: str
    mode: str  # "quick" | "full"
    f: np.ndarray  # Hz, the grid z_term / zb are on
    f_lo: float
    z_term: np.ndarray | None
    zb: np.ndarray | None
    stale: bool
    names: tuple[str, ...] = ()  # the full-wave ports, FwModel.ports order: the columns of z_term / zb
    excite: int | None = None  # quick: the excited port (index in names)
    f_top: float = math.inf
    r_t: float = 0.0  # the runs' terminations, ohm
    strap_l: dict[str, float] = field(default_factory=dict)  # FwModel.strap_l: the stacked straps' residual loop, H
    notes: tuple[str, ...] = ()
    rung_down: bool = True  # every run rang down (post.check_run)
    runs: int = 0
    cells: int = 0
    evaluate: Callable[[np.ndarray], np.ndarray] | None = None  # f -> z_term (quick) or zb (full) at any f
    loads: Callable[[np.ndarray], np.ndarray] | None = None  # quick: f -> (F, P) the run's terminations (NaN: excited)
    preset: str = "fine"  # the mesh preset of its runs (presets.py: fullwave_validated is per preset)
    capped: bool = False  # a run was stopped by the check's time limit: trusted above f_lo only (post.f_lo_rule)

    def at(self, f: np.ndarray) -> np.ndarray:
        """z_term (quick) or zb (full) at the frequencies f: evaluate, else interpolated in log f from the grid."""
        f = np.atleast_1d(np.asarray(f, dtype=float))
        if self.evaluate is not None:
            return np.asarray(self.evaluate(f))
        z = self.z_term if self.mode == "quick" else self.zb
        lf, lx = np.log(self.f), np.log(f)
        flat = z.reshape(len(self.f), -1)
        out = np.stack([np.interp(lx, lf, c.real) + 1j * np.interp(lx, lf, c.imag) for c in flat.T], -1)
        return out.reshape((len(f), *z.shape[1:]))


@dataclass(frozen=True)
class Comparison:
    """compare's verdict (module docstring): peaks (f_2d, f_fw, rel) of the load's Z_in, NaN where a peak has no
    partner; max_db the worst |Z| difference off the peaks, at at_hz, in `worst` (which response); band [lo, hi] and
    judged, the part of it where |Z| was judged (rule 3); causes in §6.6 order, [] when passed. An empty band is not
    compared: compared False, passed False, reason the why (never an agreement)."""

    peaks: list[tuple[float, float, float]]
    max_db: float
    at_hz: float
    passed: bool
    causes: list[str]
    band: tuple[float, float]
    worst: str = ""
    peak_tol: float = PEAK_TOL
    db_tol: float = DB_TOL
    compared: bool = True  # False: nothing to compare (an empty band; `reason` says why); passed is then False
    reason: str = ""
    judged: tuple[float, float] = (0.0, 0.0)  # where |Z| off the peaks was judged (rule 3 trims the band's ends)


@dataclass(frozen=True)
class BoardFacts:
    """What decides which §6.6 causes apply to a board (board_facts)."""

    fringing: float = 0.0  # Hammerstad's fringing share of the smallest cavity's plane capacitance
    plane_mm: tuple[float, float] = (0.0, 0.0)  # that cavity's plane as an equivalent rectangle, mm
    signal_inside: tuple[str, ...] = ()  # "In2.Cu between In1.Cu and In3.Cu"
    edge_coupling: tuple[str, ...] = ()  # "the VDD plate's edge inside the GND plate's on In2.Cu/In1.Cu"
    fringing_2d: float = 0.0  # the edge extension the 2D model grows that cavity by (Cavity.edge_m), m; 0: none
    tan_d: float = 0.0  # the cavities' largest loss tangent: the full-wave's Debye fit disperses eps' (csx.debye_fit)


# ---- full-wave results from the runs ---------------------------------------------------------------------------

def _stack(runs: Sequence[FwRun], f: np.ndarray) -> tuple[tuple[str, ...], np.ndarray, np.ndarray]:
    if not runs:
        raise FullwaveError("the full check has no runs")
    names = runs[0].names
    by: dict[int, FwRun] = {}
    for r in runs:
        if r.names != names:
            raise FullwaveError(f"the runs are of different port lists: {', '.join(names)} and {', '.join(r.names)}")
        if r.excite in by:
            raise FullwaveError(f"the full check excites {r.excite_name} twice")
        by[r.excite] = r
    missing = [n for k, n in enumerate(names) if k not in by]
    if missing:
        raise FullwaveError(f"the full check needs one run per port: no run excites {', '.join(missing)}")
    p = len(names)
    u = np.empty((len(f), p, p), dtype=np.complex128)
    i = np.empty_like(u)
    for k in range(p):
        u[:, :, k], i[:, :, k] = by[k].freq(f)
    return names, u, i


def z_full_runs(runs: Sequence[FwRun], f: np.ndarray) -> np.ndarray:
    """(F, P, P) Z_board = V I^-1 of the full check's runs (one per port, any order) at f, in the model's port order
    (runs[0].names). Raises FullwaveError for a missing or repeated excitation and for an ill-conditioned I (cond >
    COND_MAX at some frequency): the port that carries next to no current is named (module docstring)."""
    f = np.atleast_1d(np.asarray(f, dtype=float))
    names, u, i = _stack(runs, f)
    scale = np.linalg.norm(i, axis=1, keepdims=True)  # each excitation's column to unit norm: cond is I's own
    scale[scale == 0] = 1.0
    cond = np.linalg.cond(i / scale)
    k = int(np.argmax(cond))
    if not cond[k] <= COND_MAX:  # NaN too
        left = np.linalg.svd(i[k] / scale[k])[0][:, -1]
        port = names[int(np.argmax(np.abs(left)))]
        raise FullwaveError(f"the full check's port currents are singular at {f[k] / 1e6:.4g} MHz (cond {cond[k]:.3g} "
                            f"> {COND_MAX:g}): port {port} carries next to no current in any run, an open port (do "
                            "its pads reach a plate?); Z = V I^-1 not formed")
    return z_full(u, i)


def fw_result(runs: Sequence[FwRun], *, key: str, mode: str, f: np.ndarray, r_t: float, f_top: float,
              strap_l: dict[str, float], preset: str, stale: bool = False, cells: int = 0,
              notes: Sequence[str] = ()) -> FwResult:
    """The FwResult of a finished check: mode "quick" (one run: z_term = U / I at its excited port) or "full" (one
    run per port: zb = z_full_runs), on the grid f, its evaluate from the runs at any frequency; f_lo the latest of
    the runs' (§6.5, post.f_lo_rule by how each ended), rung_down every run's (a run that has not is noted), capped
    when a run was stopped by the time limit (noted with its f_lo), on the mesh preset `preset` (no default: the
    validation that labels it is per preset, plane.validated.fullwave_validated)."""
    f = np.atleast_1d(np.asarray(f, dtype=float))
    runs = list(runs)
    if mode == "quick":
        if len(runs) != 1:
            raise FullwaveError(f"the quick check is one run, got {len(runs)}")
        run = runs[0]
        k = run.excite

        def evaluate(ff: np.ndarray) -> np.ndarray:
            u, i = run.freq(ff)
            return u / i[:, [k]]

        def loads(ff: np.ndarray) -> np.ndarray:
            u, i = run.freq(ff)
            z = -u / i
            z[:, k] = np.nan
            return z

        zt, zb, excite = evaluate(f), None, k
    elif mode == "full":
        def evaluate(ff: np.ndarray) -> np.ndarray:
            return z_full_runs(runs, ff)

        zt, zb, excite, loads = None, evaluate(f), None, None
    else:
        raise ValueError(f"unknown full-wave mode {mode!r}")
    late = [r for r in runs if not r.rung_down]
    capped = [r for r in runs if r.ended == "time_cap"]
    notes = [*notes,
             *(f"{r.excite_name}: stopped by the time limit at {r.t_end * 1e9:.3g} ns of simulated time (its share "
               f"{r.budget_s or 0:.0f} s), its ports {ringdown_db(r):.0f} dB below their peak: trusted above f_lo "
               f"{r.f_lo / 1e6:.0f} MHz only (spec §6.7), its peaks may be under-resolved" for r in capped),
             *(f"{r.excite_name}: its record ends {ringdown_db(r):.1f} dB below its peak (not rung down: "
               f"stopped by its max_steps); trusted above f_lo, but its peaks may be under-resolved"
               for r in late if r.ended != "time_cap")]
    return FwResult(key, mode, f, max(r.f_lo for r in runs), zt, zb, stale, runs[0].names, excite, float(f_top),
                    float(r_t), dict(strap_l), tuple(notes), not late, len(runs), int(cells), evaluate, loads,
                    preset, bool(capped))


# ---- the comparison -------------------------------------------------------------------------------------------

def _db(z: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore"):
        return 20 * np.log10(np.maximum(np.abs(z), 1e-300))


def _extrema(d: np.ndarray, sign: float = 1.0) -> np.ndarray:
    """Indices of the local maxima (sign 1) or minima (-1) of d with a prominence of PROMINENCE_DB or more."""
    idx, _ = find_peaks(sign * d, prominence=PROMINENCE_DB)
    return idx


def _refined(f: np.ndarray, d: np.ndarray, idx: np.ndarray, of: Callable[[np.ndarray], np.ndarray]) -> list[float]:
    """The frequency of each peak (index into f) refined on a finer grid across its two grid steps, then by a parabola
    in log f through the finer grid's top three points."""
    out = []
    for i in idx:
        fine = np.geomspace(f[max(i - 1, 0)], f[min(i + 1, len(f) - 1)], REFINE)
        g = of(fine)
        j = int(np.argmax(g))
        lf = math.log(fine[j])
        if 0 < j < REFINE - 1:
            h = math.log(fine[1] / fine[0])
            a, b, c = g[j - 1], g[j], g[j + 1]
            den = a - 2 * b + c
            if den < 0:
                lf += 0.5 * h * (a - c) / den
        out.append(math.exp(lf))
    return out


def _match(p2: list[float], pw: list[float], lo: float, hi: float) -> list[tuple[float, float, float]]:
    """Peak pairs (f_2d, f_fw, rel): the closest pairs (in log f) within MATCH first, each peak in one pair at most
    (so the pairs keep their order); a 2D peak with no partner gives (f_2d, NaN, NaN), a full-wave one (NaN, f_fw,
    NaN). Only pairs with a peak in [lo, hi] (either: a full-wave peak inside the band whose 2D partner lies just
    outside is judged too) and unpartnered peaks in [lo, hi] are kept."""
    cand = sorted((abs(math.log(b / a)), i, j) for i, a in enumerate(p2) for j, b in enumerate(pw)
                  if abs(b / a - 1) <= MATCH)
    pair: dict[int, int] = {}
    for _, i, j in cand:
        if i in pair or j in pair.values():
            continue
        if any((i < k) != (j < m) for k, m in pair.items()):  # would cross a pair already made
            continue
        pair[i] = j

    def inside(x: float) -> bool:
        return lo <= x <= hi

    out = [(a, pw[pair[i]], pw[pair[i]] / a - 1) if i in pair else (a, math.nan, math.nan)
           for i, a in enumerate(p2) if inside(a) or (i in pair and inside(pw[pair[i]]))]
    out += [(math.nan, b, math.nan) for j, b in enumerate(pw) if j not in pair.values() and inside(b)]
    return sorted(out, key=lambda t: t[0] if math.isfinite(t[0]) else t[1])


def compare(fw: FwResult, zb_2d_on: Callable[[np.ndarray], np.ndarray], r_t: float, load: int, f_max: float,
            facts: BoardFacts | None = None, *, peak_tol: float = PEAK_TOL, db_tol: float = DB_TOL) -> Comparison:
    """§6.6 verdict of fw against the 2D model (module docstring). zb_2d_on(f): the 2D Z_board (F, P, P) at fw's ports
    (fw.names, that order); r_t the 2D side's terminations (the runs' for apples to apples); load: the sign-off
    port, index in fw.names (for a quick check, the excited one, else ValueError). peak_tol, db_tol: §6.6's; the
    validation cases set their own (validation/test_fullwave_rect.py: an analytic reference in place of the 2D
    model). An empty band (f_lo at or above min(f_top, 3 f_max)), or one where nothing was judged (no resonance, no
    |Z| point left: rule 3, the mask), is not compared (Comparison.compared False)."""
    if fw.mode == "quick" and fw.excite != load:
        raise ValueError(f"the quick check excited {fw.names[fw.excite]}, not the load {fw.names[load]}: its "
                         "responses are not the load's")
    lo, hi = float(fw.f_lo), float(min(fw.f_top, BAND_FMAX * f_max))
    band = (lo, hi)
    if not hi > lo:
        why = (f"nothing to compare: the band [f_lo, min(f_top, {BAND_FMAX:g} f_max)] is empty (f_lo "
               f"{_hz(lo)}, f_top {_hz(fw.f_top)}, {BAND_FMAX:g} f_max {_hz(BAND_FMAX * f_max)})")
        return Comparison([], 0.0, lo, False, [], band, "", peak_tol, db_tol, compared=False, reason=why,
                          judged=(lo, lo))
    names = fw.names
    l_s = np.array([fw.strap_l.get(n, 0.0) for n in names])
    f_hi = fw.f_top if math.isfinite(fw.f_top) else hi * (1 + MATCH)
    if fw.evaluate is None:
        f_hi = min(f_hi, float(fw.f[-1]))
    # from f_lo (never below: §6.5), up to MATCH past the band's top where the models reach (rule 3)
    f_ext = (max(lo, float(fw.f[0])) if fw.evaluate is None else lo, min(hi * (1 + MATCH), f_hi))
    short_lo = f_ext[0] > lo / (1 + MATCH) * (1 + 1e-9)  # rule 3: the search stops short below the band (always)
    short_hi = f_ext[1] < hi * (1 + MATCH) * (1 - 1e-9)  # ... or above it
    n = max(math.ceil(PER_DECADE * math.log10(f_ext[1] / f_ext[0])), 2) + 1
    f = np.geomspace(*f_ext, n)

    def resp_2d(ff: np.ndarray) -> np.ndarray:
        zb = np.array(zb_2d_on(ff), dtype=np.complex128)
        zb[:, np.arange(len(names)), np.arange(len(names))] += 2j * np.pi * ff[:, None] * l_s[None]
        if fw.mode == "quick" and fw.loads is not None:  # the terminations the run had
            return _terminated(zb, np.asarray(fw.loads(ff)), load)
        return z_terminated(zb, r_t, load)[1]

    def resp_fw(ff: np.ndarray) -> np.ndarray:
        z = fw.at(ff)
        return z if fw.mode == "quick" else z_terminated(z, r_t, load)[1]

    d2, dw = _db(resp_2d(f)), _db(resp_fw(f))
    p2 = _refined(f, d2[:, load], _extrema(d2[:, load]), lambda ff: _db(resp_2d(ff)[:, load]))
    pw = _refined(f, dw[:, load], _extrema(dw[:, load]), lambda ff: _db(resp_fw(ff)[:, load]))
    peaks = [(a, b, r) for a, b, r in _match(p2, pw, lo, hi)  # rule 3: no partner, but it may lie past an end
             if math.isfinite(r) or not ((short_hi and (b if math.isnan(a) else a) * (1 + MATCH) > f_ext[1])
                                         or (short_lo and (b if math.isnan(a) else a) / (1 + MATCH) < f_ext[0]))]
    every = _match(p2, pw, 0.0, math.inf)  # every peak found, past the band's ends too (rule 3)
    pairs = sorted((a, b) for a, b, r in every if math.isfinite(r))
    if pairs:  # rule 1: the full-wave's axis aligned on the 2D one through the matched peaks
        ratio = np.exp(np.interp(np.log(f), np.log([a for a, _ in pairs]), np.log([b / a for a, b in pairs])))
        fwa = f * ratio
        dwa = _db(resp_fw(np.clip(fwa, f[0], f[-1])))
    else:
        fwa, dwa = f, dw
    inb = (f >= lo * (1 - 1e-12)) & (f <= hi * (1 + 1e-12))
    fb, fwb, d2b, dwb = f[inb], fwa[inb], d2[inb], dwa[inb]
    keep = np.ones(d2b.shape, dtype=bool)  # rule 2: the off-peak mask
    keep &= ((fwb >= f[0] * (1 - 1e-12)) & (fwb <= f[-1] * (1 + 1e-12)))[:, None]  # aligned past the full-wave's ends
    judged = [lo, hi]
    if short_hi:  # rule 3: a peak past the top end may pair with one below it, and align its skirts
        judged[1] = min(hi, f_ext[1] / (1 + MATCH))
        keep &= (fb <= judged[1])[:, None]
    if short_lo:
        judged[0] = max(lo, f_ext[0] * (1 + MATCH))
        keep &= (fb >= judged[0])[:, None]
    lf = np.log(fb)
    for a, b, _ in every:  # every peak found on the extended grid, in the band or just past its ends
        at = a if math.isfinite(a) else b
        keep &= (np.abs(lf - math.log(at)) > math.log1p(MASK))[:, None]
    lfe = np.log(f)
    for c in range(d2.shape[1]):
        for d in (d2[:, c], dwa[:, c]):  # the extrema on the extended grid, so one just past an end is found
            for sign in (1.0, -1.0):
                for i in _extrema(d, sign):
                    keep[:, c] &= np.abs(lf - lfe[i]) > math.log1p(MASK)
    diff = np.where(keep, np.abs(dwb - d2b), -1.0)
    judged[1] = max(judged[1], judged[0])  # rule 3 may leave none of the band: an empty range, never an inverted one
    if diff.size and diff.max() >= 0:
        i, c = np.unravel_index(int(np.argmax(diff)), diff.shape)
        max_db, at_hz = float(diff[i, c]), float(fb[i])
        worst = f"Z_in at {names[c]}" if c == load else f"the voltage at {names[c]} per amp into {names[load]}"
    elif not peaks:  # nothing judged at all: not compared (re-review N1), never an agreement at 0 dB
        if judged[1] <= judged[0]:
            why = (f"nothing to compare: rule 3 leaves no part of the band [{_hz(lo)}, {_hz(hi)}] to judge |Z| on "
                   f"(it is judged from {1 + MATCH:g} f_lo, {_hz(judged[0])}), and no resonance lies in it")
        else:
            why = (f"nothing to compare: every frequency where |Z| is judged ({_hz(judged[0])} - {_hz(judged[1])}) "
                   f"lies within {100 * MASK:g} % of a peak or dip, and no resonance lies in the band "
                   f"[{_hz(lo)}, {_hz(hi)}]")
        return Comparison([], 0.0, lo, False, [], band, "", peak_tol, db_tol, compared=False, reason=why,
                          judged=(float(judged[0]), float(judged[1])))
    else:
        max_db, at_hz, worst = 0.0, lo, ""
    passed = max_db <= db_tol and all(math.isfinite(r) and abs(r) <= peak_tol for _, _, r in peaks)
    causes = [] if passed else _causes(facts or BoardFacts(), fw.strap_l, peaks, peak_tol, max_db > db_tol)
    return Comparison(peaks, max_db, at_hz, passed, causes, band, worst, peak_tol, db_tol,
                      judged=(float(judged[0]), float(judged[1])))


def _hz(x: float) -> str:
    if not math.isfinite(x):
        return f"{x:g} Hz"
    for scale, prefix in ((1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, "")):
        if abs(x) >= scale:
            return f"{x / scale:.3g} {prefix}Hz"
    return f"{x:.3g} Hz"


def _terminated(zb: np.ndarray, z_t: np.ndarray, load: int) -> np.ndarray:
    """(F, P) the port voltages per amp into `load`, every other port o ending in z_t[:, o] (F, P; network.
    z_terminated with a termination per port and frequency)."""
    o = np.array([p for p in range(zb.shape[1]) if p != load], dtype=np.int64)
    zin, x = _attach(zb, z_t[:, o].astype(np.complex128), load, o)
    v = np.empty(zb.shape[:2], dtype=np.complex128)
    v[:, load] = zin
    v[:, o] = z_t[:, o] * x
    return v


def _causes(facts: BoardFacts, strap_l: dict[str, float], peaks: Sequence[tuple[float, float, float]] = (),
            peak_tol: float = PEAK_TOL, db_failed: bool = True) -> list[str]:
    """§6.6's likely causes of a disagreement, in its order, those that apply (module docstring). Sign-aware: edge
    fringing adds plate capacitance the 2D model has not (or not all of: BoardFacts.fringing_2d) and so moves the
    full-wave's resonances down; it is named for an off-peak |Z| difference and for a failing resonance the full-wave
    has lower (or one model only), never to explain only full-wave resonances above their 2D partners. Dielectric
    dispersion (Task 20d item 4: the full-wave's Debye fit against the 2D model's constant eps_r) can move them
    either way and is named on any lossy board."""
    failing = [r for _, _, r in peaks if not (math.isfinite(r) and abs(r) <= peak_tol)]
    lowers = db_failed or any(not math.isfinite(r) or r < 0 for r in failing)
    out = []
    if facts.fringing >= FRINGING_MIN and lowers:
        a, b = facts.plane_mm
        share = (f"by Hammerstad's edge extension the fringing field adds {facts.fringing * 100:.1f} % to the plane "
                 f"capacitance of the {a:.3g} x {b:.3g} mm plane")
        if facts.fringing_2d > 0:
            out.append(f"edge fringing on a small plane ({share}; the 2D model grows the plane by that extension, "
                       f"{facts.fringing_2d * 1e3:.3g} mm a side, but the full-wave's fringing field on a small plane "
                       "can add more, which moves its resonances down)")
        else:
            out.append(f"edge fringing on a small plane ({share}; the 2D model has none, so its resonances sit about "
                       f"{facts.fringing * 50:.1f} % higher)")
    if facts.signal_inside:
        out.append(f"signal layer inside the pair ({'; '.join(facts.signal_inside)}: the 2D model leaves it out)")
    if facts.edge_coupling:
        out.append(f"plate-edge coupling ({'; '.join(facts.edge_coupling)}: the 2D model has no field beyond a "
                   "plate's edge)")
    if facts.tan_d > 0:
        per = 2 / math.pi * facts.tan_d * math.log(10) * 100
        out.append(f"dielectric dispersion (the full-wave's dielectric is a Debye fit of eps_r with tan_d "
                   f"{facts.tan_d:.3g}: its eps' is eps_r at the middle of the full-wave band only, about {per:.1f} % "
                   "higher a decade below it and as much lower a decade above, which moves its resonances the "
                   "other way by half that; the 2D model's eps_r is constant)")
    straps = "; ".join(f"{n} {v * 1e12:.0f} pH" for n, v in sorted(strap_l.items()) if v > 0)
    out.append("mounting closed forms (the 2D ports' via, escape and pad inductances are closed forms, about +/-50 %"
               + (f"; the full-wave ports' stacked straps add a residual loop, here added to the 2D ports: {straps}"
                  if straps else "") + ")")
    out.append("conductor loss (the full-wave copper is lossless, PEC: its peaks are higher and sharper, and without "
               "the plates' internal inductance its resonances sit slightly higher)")
    out.append("mesh (the 2D plane mesh and the full-wave FDTD mesh: refine either and compare again)")
    return out


# ---- board facts ----------------------------------------------------------------------------------------------

def board_facts(board: Board, net: str, ref_net: str) -> BoardFacts:
    """BoardFacts of rail `net` over `ref_net`: the fringing share of the smallest cavity's plane capacitance by
    Hammerstad's edge extension (hammerstad_dl, h the cavity's d: each side a + 2 dL(b), b + 2 dL(a)), its plane as
    the rectangle of the same area and perimeter as its outer outline (plane_rect: antipad and other holes are not
    plane edge; a square where none fits), the extension the 2D model grows that cavity by (Cavity.edge_m at the
    fringing switch's default), every copper layer between a cavity's plates, every plate that reaches EDGE_MIN of
    its area beyond the other plate of its cavity, and the cavities' largest loss tangent."""
    cavities = find_cavities(board, net, ref_net)[0]
    if not cavities:
        return BoardFacts()
    c = min(cavities, key=lambda x: x.area)
    a, b = plane_rect(c.poly)
    share = ((a + 2 * hammerstad_dl(b, c.d, c.eps_r)) * (b + 2 * hammerstad_dl(a, c.d, c.eps_r))) / (a * b) - 1
    inside = tuple(f"{layer} between {x.upper} and {x.lower}" for x in cavities for layer in x.between_copper)
    rail, ref = _fill(board, net), _fill(board, ref_net)
    edges = []
    for x in cavities:
        r, g = rail.get(x.rail_layer), ref.get(x.ref_layer)
        if r is None or g is None:
            continue
        for mine, other, mn, on, ml in ((r, g, net, ref_net, x.rail_layer), (g, r, ref_net, net, x.ref_layer)):
            if other.difference(mine).area > EDGE_MIN * other.area:
                edges.append(f"the {mn} plate's edge on {ml} inside the {on} plate")
    return BoardFacts(share, (a * 1e3, b * 1e3), inside, tuple(dict.fromkeys(edges)), c.edge_m,
                      max(x.tan_d for x in cavities))


# ---- the sign-off curve ---------------------------------------------------------------------------------------

def _fw_on(f: np.ndarray, fw_zin: np.ndarray | None, f_lo: float) -> np.ndarray:
    """(F,) bool: where the full-wave curve takes part: f >= f_lo and its value finite."""
    if fw_zin is None:
        return np.zeros(len(f), dtype=bool)
    return (np.asarray(f) >= f_lo) & np.all(np.isfinite(fw_zin), axis=0)


def signoff_curve(f: np.ndarray, z_2d: np.ndarray, band_2d: tuple[np.ndarray, np.ndarray],
                  fw_zin: np.ndarray | None, f_lo: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(z, lo, hi) of the sign-off curve (§7.3): where the full-wave takes part (from f_lo up, where its |Z_in| is
    finite: NaN beyond its top) the point-by-point maximum of the 2D |Z_in| and the full-wave's (fw_zin (3, F): its
    nominal, lower and upper band), and of their bands; the 2D curve and band elsewhere, and everywhere when fw_zin is
    None."""
    lo2, hi2 = band_2d
    on = _fw_on(f, fw_zin, f_lo)
    if not on.any():
        return z_2d, lo2, hi2
    return (np.where(on, np.fmax(z_2d, fw_zin[0]), z_2d), np.where(on, np.fmax(lo2, fw_zin[1]), lo2),
            np.where(on, np.fmax(hi2, fw_zin[2]), hi2))


def signoff_source(f: np.ndarray, z_2d: np.ndarray, fw_zin: np.ndarray | None, f_lo: float) -> list[str]:
    """Per frequency, the engine that sets the sign-off curve: "fullwave" where its |Z_in| is above the 2D one, else
    "2d"."""
    on = _fw_on(f, fw_zin, f_lo)
    if not on.any():
        return ["2d"] * len(f)
    return ["fullwave" if o and w > z else "2d" for o, w, z in zip(on, fw_zin[0], z_2d)]


def source_ranges(f, source: list[str] | None) -> list[tuple[str, float, float]]:
    """The sign-off curve's engines as frequency ranges (kind, first f, last f), in order; all "2d" without a source
    list (no full-wave set any of it)."""
    if not len(f):
        return []
    kinds = list(source) if source is not None else ["2d"] * len(f)
    out = []
    start = 0
    for i in range(1, len(f) + 1):
        if i == len(f) or kinds[i] != kinds[start]:
            out.append((kinds[start], float(f[start]), float(f[i - 1])))
            start = i
    return out
