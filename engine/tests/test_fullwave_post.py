"""openEMS probe files -> U(f), I(f) -> Z (spec §6.4): the time-to-frequency transform, the port matrix of P
terminated excitations, the low-frequency limit (§6.5), and the records that are refused (truncated, diverged, not
rung down)."""

from __future__ import annotations

import json

import numpy as np
import pytest
from emsolver.pdn.fullwave import FullwaveError
from emsolver.pdn.fullwave.post import (
    RINGDOWN_DB,
    RUN_FILE,
    FwRun,
    check_run,
    f_lo,
    read_port,
    read_run,
    ringdown_db,
    to_freq,
    z_full,
)


def _gauss_pulse(t, t0, tau):
    """The derivative of a Gaussian: no net charge, so a capacitor driven by it ends uncharged."""
    return -(t - t0) / tau**2 * np.exp(-0.5 * ((t - t0) / tau) ** 2)


def test_to_freq_rc_network():
    """A series RC (R 0.5 ohm, C 1 nF) driven by a Gaussian-derivative current, sampled as openEMS samples a probe
    (every few time steps, the voltage from t = 0): U(f) / I(f) is R + 1 / (j w C) within 0.5 % across the band the
    pulse covers, and to_freq is the Fourier integral of the samples (a pulse's U(0) is its area)."""
    r, c = 0.5, 1e-9
    tau, t0, h = 0.1e-9, 1e-9, 2e-12
    t = np.arange(0, 40e-9, h)
    i = _gauss_pulse(t, t0, tau)
    q = np.exp(-0.5 * ((t - t0) / tau) ** 2)  # the charge: d q / d t = i
    u = r * i + q / c
    f = np.logspace(7, 9.3, 60)
    uf, if_ = to_freq(t, u, i, f)
    z = uf / if_
    want = r + 1 / (2j * np.pi * f * c)
    assert np.max(np.abs(z / want - 1)) < 5e-3
    u0, _ = to_freq(t, q, i, np.array([0.0]))
    assert u0[0] == pytest.approx(tau * np.sqrt(2 * np.pi), rel=1e-6)


def _passive(p, f, rng):
    """A random passive P-port Z(f): R + j w L - j / (w C) with R, L, 1/C symmetric positive definite."""
    def spd():
        a = rng.normal(size=(p, p))
        return a @ a.T + p * np.eye(p)
    r, ell, s = spd() * 0.1, spd() * 1e-10, spd() * 1e9
    w = 2 * np.pi * f[:, None, None]
    return r[None] + 1j * w * ell[None] - 1j * s[None] / w


def test_z_full_exact_on_synthetic():
    """Three excitations of a random passive 3-port, each with the excited port driven through R_t and the others
    terminated in R_t (spec §6.4's full check): stacking their port voltages and currents (currents into the ports)
    gives back Z = V I^-1 to 1e-9."""
    rng = np.random.default_rng(7)
    f = np.logspace(7, 9, 25)
    z = _passive(3, f, rng)
    r_t = 0.3
    v = np.empty_like(z)
    i = np.empty_like(z)
    for k in range(3):
        src = np.zeros(3)
        src[k] = 1.0
        ik = np.linalg.solve(z + r_t * np.eye(3)[None], np.broadcast_to(src, (len(f), 3))[..., None])[..., 0]
        i[:, :, k] = ik
        v[:, :, k] = (z @ ik[..., None])[..., 0]
    got = z_full(v, i)
    assert got.shape == (len(f), 3, 3)
    assert np.max(np.abs(got - z) / np.abs(z)) < 1e-9
    with pytest.raises(FullwaveError, match="excitations"):
        z_full(v[:, :, :2], i[:, :, :2])


def _probe(path, kind, t, x):
    head = [f"% time-domain {kind} integration by openEMS v0.37.0 @Sat Dec 19 12:09:34 2026",
            "% start-coordinates: (0.00325,0.00298519,0.00054) m -> [42,32,30]",
            "% stop-coordinates: (0.00275,0.00298519,0.00054) m -> [36,32,30]",
            f"% t/s\t{kind}"]
    path.write_text("\n".join([*head, *(f"{a:.12g}\t{b:.12g}" for a, b in zip(t, x))]) + "\n")


def test_read_port_aligns_the_current_half_step(tmp_path):
    """openEMS samples a port's voltage at n dt and its current half a time step later ((n + 1/2) dt, the H-field's
    time): read_port puts the current on the voltage's times (it is band limited and sampled far above f_top, so
    linear interpolation is exact to ~1e-5 at f_top), and keeps the span both files hold (a run killed while writing
    can leave a partial last line, which is dropped)."""
    dt, every = 5e-14, 50
    tv = np.arange(400) * every * dt
    ti = tv + dt / 2
    sig = np.sin(2 * np.pi * 1e9 * tv) * np.exp(-tv / 3e-9)
    _probe(tmp_path / "port_ut_2", "voltage", tv, sig)
    _probe(tmp_path / "port_it_2", "current", ti[:-3], np.sin(2 * np.pi * 1e9 * ti[:-3]) * np.exp(-ti[:-3] / 3e-9))
    with open(tmp_path / "port_it_2", "a") as fh:
        fh.write("1.2345e-0")  # a partial last line
    t, u, i = read_port(tmp_path, 2)
    assert len(t) == len(u) == len(i) == 397 and np.allclose(t, tv[:397], rtol=1e-11, atol=0)
    assert np.allclose(u, sig[:397], rtol=1e-9, atol=1e-12)
    assert np.max(np.abs(i - sig[:397])) < 1e-4
    with pytest.raises(FullwaveError, match="port_ut_5"):
        read_port(tmp_path, 5)


def test_f_lo_is_five_over_the_simulated_time():
    assert f_lo(250e-9) == pytest.approx(20e6)
    assert f_lo(1e-9) == pytest.approx(5e9)


def _write_run(path, steps, dt, every, n, ports=2):
    """A run record: ports' probes sampled every `every` steps (n samples from t = 0) and RUN_FILE saying `steps`."""
    tv = np.arange(n) * every * dt
    for k in range(ports):
        _probe(path / f"port_ut_{k}", "voltage", tv, np.exp(-tv / 1e-9) * (k + 1))
        _probe(path / f"port_it_{k}", "current", tv + dt / 2, np.exp(-(tv + dt / 2) / 1e-9) * (k + 1))
    (path / RUN_FILE).write_text(json.dumps({"dt": dt, "steps": steps, "ended": "max_steps"}))


def test_read_run_refuses_a_truncated_record(tmp_path):
    """The probes must end within one probe interval of the run's end (steps x dt): a record that stops short (a
    killed run, a probe file of another run) or runs past it is a FullwaveError, and so is one sample only."""
    dt, every, n = 5e-14, 40, 100
    for steps in (99 * every, 99 * every + every - 1):  # on the last sample; just before the next one
        _write_run(tmp_path, steps, dt, every, n)
        run = read_run(tmp_path, ["A", "B"], 0)
        assert run.u.shape == (2, n) and run.steps == steps
    for steps in (101 * every, 99 * every - every - 1, 50 * every):  # samples missing; more samples than steps
        _write_run(tmp_path, steps, dt, every, n)
        with pytest.raises(FullwaveError, match="truncated record"):
            read_run(tmp_path, ["A", "B"], 0)
    _write_run(tmp_path, 0, dt, every, 1)
    with pytest.raises(FullwaveError, match="truncated record"):
        read_run(tmp_path, ["A", "B"], 0)


def _fw_run(u, i):
    t = np.arange(u.shape[1]) * 1e-11
    return FwRun(("A", "B"), 0, t, u, i, 1e-13, 100 * (u.shape[1] - 1), "max_steps")


def test_check_run_refuses_diverged_records_and_flags_ringing_ones():
    """check_run (Task 19 carry: a run bounded by its max_steps on a high-Q board is hours of work, valid above f_lo,
    spec §6.5) refuses only a record that must not be used: a NaN or inf, no signal, or growth (its last 5 % above
    its peak before them). A record whose end is less than RINGDOWN_DB (10 dB) below its peak (voltages or
    currents) but not growing is kept: check_run returns False (not rung down), True when it has rung down."""
    assert RINGDOWN_DB == 10.0
    n = 200
    decay = np.exp(-np.arange(n) / 20.0)
    good = np.vstack([decay, 0.5 * decay])
    assert check_run(_fw_run(good, -good)) is True
    for bad, which in ((np.nan, "u"), (np.inf, "i")):
        u, i = good.copy(), -good.copy()
        (u if which == "u" else i)[1, 50] = bad
        with pytest.raises(FullwaveError, match="diverged"):
            check_run(_fw_run(u, i))
    for db, rung in ((11.0, True), (9.0, False), (0.0, False)):  # the last 5 % (10 samples) at -db from the peak
        u = good.copy()
        u[0, -10:] = 10 ** (-db / 20)
        assert check_run(_fw_run(u, -good)) is rung
        assert check_run(_fw_run(good, -u)) is rung
    grow = good.copy()
    grow[1, -10:] = 1.5  # above the peak of everything before
    with pytest.raises(FullwaveError, match="diverged.*voltages grow"):
        check_run(_fw_run(grow, -good))
    with pytest.raises(FullwaveError, match="currents grow"):
        check_run(_fw_run(good, -grow))
    with pytest.raises(FullwaveError, match="no signal"):
        check_run(_fw_run(np.zeros((2, n)), np.zeros((2, n))))


def test_check_run_record_too_short_is_not_growth():
    """A record no longer than its tail (RINGDOWN_TAIL, at least 2 samples) has nothing before the tail to compare
    with: check_run refuses it as too short to check, not as growth of "inf dB"."""
    one = np.array([[1.0, 0.5], [0.5, 0.25]])
    for u in (one, one[:, :1]):
        with pytest.raises(FullwaveError, match="too short") as e:
            check_run(_fw_run(u, -u))
        assert "inf" not in str(e.value) and "grow" not in str(e.value)


def test_ringdown_db_and_the_run_flag():
    """ringdown_db: how far (dB) the end of a record is below its peak, the worse of voltages and currents; FwRun
    carries rung_down (True unless the runner found it had not rung down)."""
    n = 200
    decay = np.exp(-np.arange(n) / 20.0)
    good = np.vstack([decay, 0.5 * decay])
    u = good.copy()
    u[0, -10:] = 10 ** (-7.5 / 20)
    assert ringdown_db(_fw_run(u, -good)) == pytest.approx(7.5)
    assert _fw_run(good, -good).rung_down is True
