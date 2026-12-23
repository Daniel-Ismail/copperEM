"""Touchstone 1.1 export of the plane model's Z_board (pdn/plane/touchstone.py; spec §5.5, Task 13): `# Hz Z RI R 1`,
15 significant digits, a `! port` comment per port, rows wrapped at 4 complex pairs a line."""

from __future__ import annotations

import numpy as np
import pytest

from emsolver.pdn.plane.touchstone import read_touchstone, write_touchstone


def _ports(p: int) -> list[dict]:
    kinds = ["load", "vrm", *(["decap"] * max(0, p - 2))][:p]
    names = ["U1", "U5", *(f"C{k}" for k in range(1, p - 1))][:p]
    return [{"name": n, "kind": k, "ref": n, "xy_mm": [10.0 + i, 20.5 - 0.25 * i], "layer": "F.Cu", "n_vias": 1}
            for i, (n, k) in enumerate(zip(names, kinds))]


def _z(p: int, nf: int = 4, seed: int = 0) -> tuple[np.ndarray, np.ndarray]:
    """A symmetric Z (nf, p, p) whose entries span 1e-4 .. 1e3 ohm with full-precision mantissas, on 1e5 .. 1e9 Hz."""
    rng = np.random.default_rng(seed)
    a = rng.standard_normal((nf, p, p)) + 1j * rng.standard_normal((nf, p, p))
    a = a * 10.0 ** rng.uniform(-4, 3, (nf, p, p))
    return np.logspace(5, 9, nf) * (1 + 1 / 3), a + np.swapaxes(a, 1, 2)


def _data(path) -> list[str]:
    return [ln for ln in path.read_text().splitlines() if ln.strip() and not ln.lstrip().startswith(("!", "#"))]


def test_roundtrip_15_digits(tmp_path):
    for p in (1, 2, 3, 5, 9):
        f, z = _z(p)
        path = tmp_path / f"board.s{p}p"
        write_touchstone(path, f, z, _ports(p))
        f2, z2, names = read_touchstone(path)
        assert names == [q["name"] for q in _ports(p)]
        assert f2.shape == f.shape and z2.shape == z.shape and z2.dtype == np.complex128
        np.testing.assert_allclose(f2, f, rtol=5e-15, atol=0)
        np.testing.assert_allclose(z2.real, z.real, rtol=5e-15, atol=0)
        np.testing.assert_allclose(z2.imag, z.imag, rtol=5e-15, atol=0)
        for tok in _data(path)[0].split():
            mant = tok.split("e")[0].replace("-", "").replace(".", "")
            assert len(mant) == 15, tok  # 15 significant digits


def test_header_and_port_comments(tmp_path):
    f, z = _z(3)
    path = tmp_path / "board.s3p"
    write_touchstone(path, f, z, _ports(3))
    lines = path.read_text().splitlines()
    options = [ln for ln in lines if ln.startswith("#")]
    assert options == ["# Hz Z RI R 1"]
    first_data = next(i for i, ln in enumerate(lines) if ln.strip() and not ln.startswith(("!", "#")))
    assert lines.index("# Hz Z RI R 1") < first_data  # the option line before the data
    assert [ln for ln in lines if ln.startswith("! port ")] == [
        "! port 1 U1 load 10.0000 20.5000 F.Cu",
        "! port 2 U5 vrm 11.0000 20.2500 F.Cu",
        "! port 3 C1 decap 12.0000 20.0000 F.Cu",
    ]
    assert all(ln.startswith("!") for ln in lines[:first_data] if not ln.startswith("#"))


def test_wrapping_over_4_ports(tmp_path):
    """Touchstone 1.1: each matrix row starts a line, at most 4 complex pairs a line, the frequency on the first line of
    each point. 9 ports: each row is lines of 4, 4 and 1 pairs."""
    p, nf = 9, 3
    f, z = _z(p, nf)
    path = tmp_path / "board.s9p"
    write_touchstone(path, f, z, _ports(p))
    data = _data(path)
    assert len(data) == nf * p * 3
    counts = [len(ln.split()) for ln in data]
    per_point = [9, 8, 2] + [8, 8, 2] * (p - 1)  # the first line carries the frequency too: 1 + 8 values
    assert counts == per_point * nf
    for k in range(nf):  # the first line of a point starts with its frequency
        assert float(data[k * p * 3].split()[0]) == pytest.approx(f[k], rel=1e-14)
    row = [float(x) for x in " ".join(data[3:6]).split()]  # row 2 of the first point
    np.testing.assert_allclose(row[0::2], z[0, 1].real, rtol=5e-15)
    np.testing.assert_allclose(row[1::2], z[0, 1].imag, rtol=5e-15)
    for p in (3, 4):  # one line per row
        f, z = _z(p, 2)
        write_touchstone(tmp_path / f"b.s{p}p", f, z, _ports(p))
        assert [len(ln.split()) for ln in _data(tmp_path / f"b.s{p}p")] == ([1 + 2 * p] + [2 * p] * (p - 1)) * 2


def test_two_port_order_is_11_21_12_22(tmp_path):
    """Touchstone 1.1's two-port exception: one line N11 N21 N12 N22."""
    f = np.array([1e6, 2e6])
    z = np.array([[[1 + 1j, 2 + 2j], [3 + 3j, 4 + 4j]], [[5 + 5j, 6 + 6j], [7 + 7j, 8 + 8j]]])
    path = tmp_path / "b.s2p"
    write_touchstone(path, f, z, _ports(2))
    first = [float(x) for x in _data(path)[0].split()]
    assert first == [1e6, 1, 1, 3, 3, 2, 2, 4, 4]
    np.testing.assert_array_equal(read_touchstone(path)[1], z)


def test_reads_standard_z_files(tmp_path):
    """Files from other tools: MA and DB formats, MHz/GHz/kHz, a reference other than 1 ohm (Z normalised to R),
    comments after the data, a two-port noise block (ignored), no port comments (names "1".."P")."""
    path = tmp_path / "other.s2p"
    path.write_text("! made elsewhere\n"
                    "# mhz z ma r 50\n"
                    "1 0.02 90 0.01 -90 0.01 -90 0.04 0 ! a comment after the data\n"
                    "10 0.2 45 0.1 0 0.1 0 0.4 180\n"
                    "! noise parameters\n"
                    "5 1.2 0.3 20 0.5\n")
    f, z, names = read_touchstone(path)
    assert names == ["1", "2"]
    np.testing.assert_allclose(f, [1e6, 1e7])
    np.testing.assert_allclose(z[0], 50 * np.array([[0.02j, -0.01j], [-0.01j, 0.04]]), atol=1e-12)
    np.testing.assert_allclose(z[1], 50 * np.array([[0.2 * np.exp(0.25j * np.pi), 0.1], [0.1, -0.4]]), atol=1e-12)

    path = tmp_path / "other.s3p"
    rows = [" ".join(f"{20 * np.log10(abs(v)):.15g} {np.degrees(np.angle(v)):.15g}" for v in r)
            for r in np.array([[2, 1j, -1], [1j, 3, 0.5], [-1, 0.5, 4]], dtype=complex)]
    path.write_text("# GHz Z DB R 2\n" + f"0.001 {rows[0]}\n{rows[1]}\n{rows[2]}\n")
    f, z, names = read_touchstone(path)
    assert names == ["1", "2", "3"] and f.tolist() == pytest.approx([1e6])
    np.testing.assert_allclose(z[0], 2 * np.array([[2, 1j, -1], [1j, 3, 0.5], [-1, 0.5, 4]]), atol=1e-12)

    path = tmp_path / "k.s1p"
    path.write_text("# KHz Z RI R 1\n100 1e-3 2e-3\n200 3e-3 -4e-3\n")
    f, z, _ = read_touchstone(path)
    np.testing.assert_allclose(f, [1e5, 2e5])
    np.testing.assert_allclose(z[:, 0, 0], [1e-3 + 2e-3j, 3e-3 - 4e-3j])


def test_rejects_what_it_cannot_write_or_read(tmp_path):
    f, z = _z(3)
    with pytest.raises(ValueError, match=r"\.s3p"):
        write_touchstone(tmp_path / "board.txt", f, z, _ports(3))
    with pytest.raises(ValueError, match="3 ports"):
        write_touchstone(tmp_path / "board.s3p", f, z, _ports(2))
    with pytest.raises(ValueError, match="increasing"):
        write_touchstone(tmp_path / "board.s3p", f[::-1], z, _ports(3))
    bad = tmp_path / "s.s2p"
    bad.write_text("# Hz S RI R 50\n1 0 0 0 0 0 0 0 0\n")
    with pytest.raises(ValueError, match="Z parameters"):
        read_touchstone(bad)
    short = tmp_path / "t.s3p"
    short.write_text("# Hz Z RI R 1\n1 0 0 0 0 0 0\n")
    with pytest.raises(ValueError, match="values"):
        read_touchstone(short)
    with pytest.raises(ValueError, match=r"\.sNp"):
        read_touchstone(tmp_path / "board.txt")


def test_written_z_board_keeps_z_in(tmp_path):
    """The plane model's Z_board through the file: Z_in with the elements attached to the read-back matrix is the run's,
    to 15 digits times the cancellation at 100 kHz, where Z_board is kilohms and Z_in milliohms (why 15 digits, spec
    §5.4: with 6 it would be lost)."""
    from cases import plane_pair_board

    from emsolver.pdn.elements import Decap, Vrm
    from emsolver.pdn.plane import run as pr
    from emsolver.pdn.plane.network import z_elements, z_in
    from emsolver.project import RailSpec

    mm = 1e-3
    pins = [(-0.5 * mm, 0.0, "VDD", True), (0.5 * mm, 0.0, "GND", True)]
    parts = [{"ref": "U1", "kind": "load", "at": (12 * mm, 9 * mm), "pkg": "BGA", "pins": pins},
             {"ref": "C1", "kind": "decap", "at": (26 * mm, 16 * mm), "pkg": "Capacitor_SMD:C_0402_1005Metric",
              "value": "100n", "pins": pins},
             {"ref": "U5", "kind": "vrm", "at": (4 * mm, 4 * mm), "pkg": "QFN", "pins": pins}]
    board = plane_pair_board(a=30 * mm, b=20 * mm, d=0.2e-3, parts=parts)
    spec = RailSpec("VDD", 1.0, "U5", [("U1", 1.0)], port_ref="U1")
    decaps = [Decap("C1 group", 1, 100e-9, 0.02, 0.5e-9, 0.9, "datasheet", True, ("C1",))]
    vrm = Vrm(1e-3, 1e-9, "default")
    r = pr.run_pdn_plane(board, spec, decaps, vrm, 0.05, 100e6)
    plane = pr._CACHE[r.z_board_key]
    curve = pr._Curve(pr.signoff_mesh(plane, "U1"), plane, pr._element_decaps(board, spec, decaps), vrm, "U1")
    idx = np.searchsorted(r.f, [1e5, 1e6, 1e7, 1e8, 1e9])
    f = r.f[idx]
    zb = curve.zb(f, 1.0)
    path = tmp_path / f"board.s{len(r.ports)}p"
    write_touchstone(path, f, zb, r.ports)
    f2, zb2, names = read_touchstone(path)
    assert names == [p["name"] for p in r.ports] == ["C1", "U1", "U5"]
    load = names.index("U1")
    zel = z_elements(f2, curve.ports, curve.decaps, vrm)
    ratio = abs(zb[0, load, load]) / abs(r.z_complex[idx[0]])
    print(f"|Z_board| / |Z_in| at 100 kHz: {ratio:.3g}")
    assert ratio > 1e6  # the plane capacitance dwarfs Z_in at 100 kHz: 15 digits leave ~1e-15 x ratio
    np.testing.assert_allclose(z_in(zb, zel, load), r.z_complex[idx], rtol=1e-12)  # the run's, before the file
    np.testing.assert_allclose(z_in(zb2, zel, load), r.z_complex[idx], rtol=1e-14 * ratio)
