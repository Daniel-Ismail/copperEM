"""Per-excitation full-wave result cache (spec §6.4): cache_dir()/fullwave/<key>/exc_<i>.npz, the key a hash of
everything the run's result depends on; atomic writes; a corrupt file is a miss."""

from __future__ import annotations

import threading
import time
from dataclasses import replace

import numpy as np
import pytest
from shapely.affinity import translate
from test_fullwave_geometry import _board, _model

from emsolver.pdn.fullwave.cache import FwCache
from emsolver.pdn.fullwave.locate import cache_dir
from emsolver.pdn.fullwave.mesh import FwMesh, build_mesh

F_TOP = 1e9


@pytest.fixture
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "xdg"))
    return FwCache()


def _run(p=3, n=50, seed=0):
    rng = np.random.default_rng(seed)
    return np.arange(n) * 2.5e-11, rng.normal(size=(p, n)), rng.normal(size=(p, n))


def test_key_covers_every_input():
    """The key is the same for the same inputs (rebuilt from the board: deterministic) and changes with each of:
    geometry (a metal, a via, a strap, the outline), stackup (a dielectric's eps_r or tan_d), mesh, ports (a name, a
    box), R_t, f_top, the dielectric model (f_lo of the Debye fit, the Debye variant), the end criterion and the
    openEMS version."""
    m, _ = _model(_board())
    mesh = build_mesh(m, F_TOP)
    base = FwCache.key(m, mesh, 0.5, F_TOP)
    m2, _ = _model(_board())
    assert FwCache.key(m2, build_mesh(m2, F_TOP), 0.5, F_TOP) == base
    assert len(base) == 64 and int(base, 16) >= 0

    layer, g, z0, z1 = m.metals[0]
    name, box, axis = m.ports[0]
    via = m.vias[0]
    d0 = m.dielectrics[0]
    strap = m.straps[0]
    variants = {
        "metal": FwCache.key(replace(m, metals=[(layer, translate(g, 1e-6), z0, z1), *m.metals[1:]]), mesh, 0.5,
                             F_TOP),
        "via": FwCache.key(replace(m, vias=[(via[0] + 1e-6, *via[1:]), *m.vias[1:]]), mesh, 0.5, F_TOP),
        "strap": FwCache.key(replace(m, straps=[(strap[0], strap[1], strap[2] + 1e-6), *m.straps[1:]]), mesh, 0.5,
                             F_TOP),
        "outline": FwCache.key(replace(m, outline=translate(m.outline, 1e-6)), mesh, 0.5, F_TOP),
        "eps_r": FwCache.key(replace(m, dielectrics=[(*d0[:2], d0[2] + 0.1, d0[3]), *m.dielectrics[1:]]), mesh, 0.5,
                             F_TOP),
        "tan_d": FwCache.key(replace(m, dielectrics=[(*d0[:3], d0[3] * 2), *m.dielectrics[1:]]), mesh, 0.5, F_TOP),
        "mesh": FwCache.key(m, FwMesh(mesh.x, mesh.y, mesh.z + np.r_[np.zeros(len(mesh.z) - 1), 1e-6]), 0.5, F_TOP),
        "port name": FwCache.key(replace(m, ports=[("X1", box, axis), *m.ports[1:]]), mesh, 0.5, F_TOP),
        "port box": FwCache.key(replace(m, ports=[(name, (box[0] + 1e-6, *box[1:]), axis), *m.ports[1:]]), mesh,
                                0.5, F_TOP),
        "r_t": FwCache.key(m, mesh, 0.25, F_TOP),
        "f_top": FwCache.key(m, mesh, 0.5, 2 * F_TOP),
        "f_lo": FwCache.key(m, mesh, 0.5, F_TOP, f_lo=F_TOP / 50),
        "debye": FwCache.key(m, mesh, 0.5, F_TOP, debye="cavity"),
        "end_db": FwCache.key(m, mesh, 0.5, F_TOP, end_db=-60),
        "version": FwCache.key(m, mesh, 0.5, F_TOP, version="v0.38.0"),
    }
    assert base not in variants.values()
    assert len(set(variants.values())) == len(variants), variants


def test_put_get_roundtrip(cache, tmp_path):
    """put writes cache_dir()/fullwave/<key>/exc_<i>.npz by a temp file and a rename (no temp file stays); get gives
    back the run: its time base, every port's u and i (by name, in the model's order), the excited port and how the
    run ended. A run not in the cache is None."""
    t, u, i = _run()
    cache.put("k" * 64, 1, u, i, t=t, names=("C1", "U1", "U2"), dt=5e-14, steps=1000, ended="end_db")
    path = cache_dir() / "fullwave" / ("k" * 64) / "exc_1.npz"
    assert path.is_file()
    assert sorted(p.name for p in path.parent.iterdir()) == ["exc_1.npz"]
    run = cache.get("k" * 64, 1)
    assert run is not None
    assert run.names == ("C1", "U1", "U2") and run.excite == 1 and run.excite_name == "U1"
    assert np.array_equal(run.t, t) and np.array_equal(run.u, u) and np.array_equal(run.i, i)
    assert run.ended == "end_db" and run.steps == 1000 and run.t_end == pytest.approx(1000 * 5e-14)
    assert cache.get("k" * 64, 0) is None and cache.get("j" * 64, 1) is None


def test_rung_down_flag_roundtrip(cache):
    """A run that ended on its max_steps without ringing down (post.check_run False) is cached all the same, with
    rung_down False, and comes back so; a record put without the flag (or written before it existed) has rung down."""
    t, u, i = _run()
    cache.put("r" * 64, 0, u, i, t=t, names=("C1", "U1", "U2"), dt=5e-14, steps=1000, ended="max_steps",
              rung_down=False)
    assert cache.get("r" * 64, 0).rung_down is False
    cache.put("r" * 64, 1, u, i, t=t, names=("C1", "U1", "U2"), dt=5e-14, steps=1000, ended="max_steps")
    assert cache.get("r" * 64, 1).rung_down is True
    path = cache.path("r" * 64, 2)
    np.savez(path, names=np.array(["C1", "U1", "U2"]), excite=np.int64(2), t=t, u=u, i=i, dt=np.float64(5e-14),
             steps=np.int64(1000), ended=np.array("max_steps"))
    assert cache.get("r" * 64, 2).rung_down is True


def test_corrupt_file_is_a_miss(cache):
    """A truncated or garbled npz (a crash mid-write on a file system without atomic rename, a disk error) is a miss,
    never an exception; the next put replaces it."""
    t, u, i = _run()
    key = "c" * 64
    cache.put(key, 0, u, i, t=t, names=("C1", "U1", "U2"), dt=5e-14, steps=1000, ended="max_steps")
    path = cache.path(key, 0)
    data = path.read_bytes()
    path.write_bytes(data[: len(data) // 2])
    assert cache.get(key, 0) is None
    path.write_bytes(b"not a zip file at all")
    assert cache.get(key, 0) is None
    cache.put(key, 0, u, i, t=t, names=("C1", "U1", "U2"), dt=5e-14, steps=1000, ended="max_steps")
    assert cache.get(key, 0) is not None


def test_put_rejects_mismatched_shapes(cache):
    t, u, i = _run()
    with pytest.raises(ValueError, match="names"):
        cache.put("d" * 64, 0, u, i, t=t, names=("C1", "U1"), dt=5e-14, steps=10, ended="end_db")
    with pytest.raises(ValueError, match="samples"):
        cache.put("d" * 64, 0, u, i[:, :-1], t=t, names=("C1", "U1", "U2"), dt=5e-14, steps=10, ended="end_db")


def test_put_refuses_nan(cache):
    t, u, i = _run()
    u[1, 7] = np.nan
    with pytest.raises(ValueError, match="NaN"):
        cache.put("e" * 64, 0, u, i, t=t, names=("C1", "U1", "U2"), dt=5e-14, steps=10, ended="end_db")
    assert cache.get("e" * 64, 0) is None


def test_concurrent_puts_last_complete_write_wins(cache):
    """Two runs of one excitation put their records at the same time (each from its own work directory): every get
    meanwhile sees one complete record or the other, never a mix or a miss, and the last put stays."""
    key, names = "f" * 64, ("C1", "U1", "U2")
    recs = [_run(n=400, seed=s) for s in (1, 2)]
    cache.put(key, 2, recs[0][1], recs[0][2], t=recs[0][0], names=names, dt=5e-14, steps=1000, ended="max_steps")
    stop = threading.Event()
    seen, bad, errors = [], [], []

    def writer(k):
        t, u, i = recs[k]
        try:
            for _ in range(40):
                cache.put(key, 2, u, i, t=t, names=names, dt=5e-14, steps=1000, ended="max_steps")
        except BaseException as e:  # noqa: BLE001 - asserted empty below
            errors.append(e)

    def reader():  # reads back to back with a 1 ms pause, as no real reader polls (a busy loop starves the renames)
        while not stop.is_set():
            time.sleep(0.001)
            run = cache.get(key, 2)
            if run is None:
                bad.append("miss")
                continue
            which = [k for k, (t, u, i) in enumerate(recs)
                     if np.array_equal(run.u, u) and np.array_equal(run.i, i) and np.array_equal(run.t, t)]
            (seen if which else bad).append(which[0] if which else "mix")

    r = threading.Thread(target=reader)
    r.start()
    ws = [threading.Thread(target=writer, args=(k,)) for k in (0, 1)]
    for w in ws:
        w.start()
    for w in ws:
        w.join()
    stop.set()
    r.join()
    assert not errors and not bad and seen
    cache.put(key, 2, recs[1][1], recs[1][2], t=recs[1][0], names=names, dt=5e-14, steps=1000, ended="max_steps")
    assert np.array_equal(cache.get(key, 2).u, recs[1][1])
    assert sorted(p.name for p in cache.path(key, 2).parent.iterdir()) == ["exc_2.npz"]  # no temp file left


def _put_one(cache, key="a" * 64):
    t, u, i = _run()
    cache.put(key, 0, u, i, t=t, names=("C1", "U1", "U2"), dt=5e-14, steps=10, ended="max_steps")
    return key


def test_put_retries_the_replace_a_reader_blocks(cache, monkeypatch):
    """Windows refuses os.replace (PermissionError) while a reader has the target open: put tries again and stores."""
    from emsolver.pdn.fullwave import cache as cache_mod

    real, calls = cache_mod.os.replace, []

    def flaky(src, dst):
        calls.append(src)
        if len(calls) <= 2:
            raise PermissionError(13, "Access is denied")
        real(src, dst)

    monkeypatch.setattr(cache_mod.os, "replace", flaky)
    monkeypatch.setattr(cache_mod, "REPLACE_WAIT_S", 0.1)
    key = _put_one(cache)
    assert len(calls) == 3 and cache.get(key, 0) is not None
    assert sorted(p.name for p in cache.path(key, 0).parent.iterdir()) == ["exc_0.npz"]


def test_put_gives_up_when_the_replace_is_always_refused(cache, monkeypatch):
    from emsolver.pdn.fullwave import cache as cache_mod

    def refused(src, dst):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(cache_mod.os, "replace", refused)
    monkeypatch.setattr(cache_mod, "REPLACE_WAIT_S", 0.1)
    with pytest.raises(PermissionError):
        _put_one(cache)
    d = cache.path("a" * 64, 0).parent
    assert list(d.iterdir()) == []  # no temp file left


def test_get_retries_an_open_a_replace_blocks(cache, monkeypatch):
    """Windows refuses to open a file for the moment a put's rename replaces it (PermissionError): get tries the open
    again within REPLACE_WAIT_S instead of calling the record a miss (a miss costs a whole openEMS run). A file that
    stays refused is a miss."""
    from emsolver.pdn.fullwave import cache as cache_mod

    _put_one(cache)
    real, calls = cache_mod.np.load, []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) <= 2:
            raise PermissionError(13, "Access is denied")
        return real(*a, **k)

    monkeypatch.setattr(cache_mod.np, "load", flaky)
    monkeypatch.setattr(cache_mod, "REPLACE_WAIT_S", 0.1)
    assert cache.get("a" * 64, 0) is not None and len(calls) == 3

    def refused(*a, **k):
        raise PermissionError(13, "Access is denied")

    monkeypatch.setattr(cache_mod.np, "load", refused)
    t0 = time.monotonic()
    assert cache.get("a" * 64, 0) is None and time.monotonic() - t0 < 1.0
