"""`emsolver selftest`: proves the numeric stack works inside a frozen binary.

The demo board solves through the direct sparse path, so `import pyamg` never runs there. The self-test exercises every
native dependency once, on small inputs of its own, and reports pass or fail per check and the versions in use.
It changes nothing about how the solver runs.
"""
from __future__ import annotations

import json
import platform
import sys
from importlib import metadata


class SelfTestError(Exception):
    """A wrong result. Raised explicitly: `assert` statements are removed under -O, PYTHONOPTIMIZE and PyInstaller --optimize."""


def _require(ok: bool, message: str) -> None:
    if not ok:
        raise SelfTestError(message)


def _laplacian(n: int):
    import scipy.sparse as sp

    t = sp.diags([-1.0, 2.0, -1.0], [-1, 0, 1], shape=(n, n))
    eye = sp.identity(n)
    return (sp.kron(eye, t) + sp.kron(t, eye)).tocsr()


def check_pyamg() -> None:
    import numpy as np
    import pyamg
    from scipy.sparse.linalg import cg

    A = _laplacian(30)  # 900 unknowns, several AMG levels
    b = np.ones(A.shape[0])
    ml = pyamg.ruge_stuben_solver(A, max_coarse=50)
    _require(len(ml.levels) > 1, "pyamg built no coarse levels")
    x, info = cg(A, b, rtol=1e-10, maxiter=200, M=ml.aspreconditioner())
    res = float(np.linalg.norm(b - A @ x) / np.linalg.norm(b))
    _require(info == 0 and res < 1e-8, f"pyamg-preconditioned CG residual {res:.2e} (info={info})")


def check_scipy() -> None:
    import numpy as np
    from scipy.sparse.linalg import spsolve

    A = _laplacian(12)
    b = np.arange(A.shape[0], dtype=float)
    x = spsolve(A.tocsc(), b)
    res = float(np.linalg.norm(b - A @ x) / np.linalg.norm(b))
    _require(res < 1e-10, f"spsolve residual {res:.2e}")


def check_shapely() -> None:
    from shapely.geometry import box

    a, b = box(0, 0, 2, 2), box(1, 1, 3, 3)
    _require(abs(a.intersection(b).area - 1.0) < 1e-9 and abs(a.union(b).area - 7.0) < 1e-9, "shapely intersection/union area is wrong")
    # rounded offset of a 2 x 2 square by 0.5: 4 + perimeter 8 * 0.5 + pi * 0.5^2
    _require(abs(a.buffer(0.5).area - (4 + 4 + 3.141592653589793 * 0.25)) < 0.02, "shapely buffer area is wrong")


def check_kipy() -> None:
    """kicad-python and the generated protobuf modules it needs at runtime (built, serialised and parsed back)."""
    import kipy  # noqa: F401
    from kipy.proto.common.commands.base_commands_pb2 import GetVersion
    from kipy.proto.common.envelope_pb2 import ApiRequest

    req = ApiRequest()
    req.message.Pack(GetVersion())
    back = ApiRequest.FromString(req.SerializeToString())
    _require(back.message.Is(GetVersion.DESCRIPTOR), "kipy protobuf round trip failed")


def check_pynng() -> None:
    """pynng's compiled nng library: a Pair0 socket opens and closes, listening only on an in-process address."""
    import pynng

    with pynng.Pair0() as sock:
        sock.listen("inproc://emsolver-selftest")


def check_zstandard() -> None:
    import zstandard

    data = b"emsolver selftest " * 64
    _require(zstandard.ZstdDecompressor().decompress(zstandard.ZstdCompressor().compress(data)) == data, "zstandard round trip failed")


def cavity_xml(steps: int) -> str:
    """An openEMS run of an empty metal box, 100 x 80 x 20 mm in 5 mm cells, struck by a short pulse off its middle."""
    lines = {"XLines": range(0, 101, 5), "YLines": range(0, 81, 5), "ZLines": range(0, 21, 5)}
    grid = "".join(f"<{k}>{','.join(map(str, v))}</{k}>" for k, v in lines.items())
    line = '<Primitives><Box Priority="1"><P1 X="{0}" Y="{1}" Z="0"/><P2 X="{0}" Y="{1}" Z="20"/></Box></Primitives>'
    return (f'<openEMS><FDTD NumberOfTimesteps="{steps}" endCriteria="1e-9"><Excitation Type="0" f0="2.4e9" fc="1e9"/>'
            '<BoundaryCond xmin="PEC" xmax="PEC" ymin="PEC" ymax="PEC" zmin="PEC" zmax="PEC"/></FDTD>'
            '<ContinuousStructure CoordSystem="0"><Properties>'
            '<Excitation Name="pulse" Number="0" Enabled="1" Type="0" Excite="0,0,1">' + line.format(35, 30) + "</Excitation>"
            '<ProbeBox Name="ut" Type="0" Weight="-1">' + line.format(60, 45) + "</ProbeBox></Properties>"
            f'<RectilinearGrid DeltaUnit="0.001" CoordSystem="0">{grid}</RectilinearGrid></ContinuousStructure></openEMS>')


def check_openems(exe=None) -> None:
    """The openEMS installed with CopperEM simulates a metal box, whose lowest resonance has a closed formula: TM110,
    c/2 sqrt(1/a^2 + 1/b^2) = 2.40 GHz."""
    import tempfile
    import threading
    from pathlib import Path

    import numpy as np

    from .constants import C0
    from .pdn.fullwave.locate import bundled_path, locate_openems
    from .pdn.fullwave.post import _read_probe
    from .pdn.fullwave.runner import _run_child

    found = locate_openems(str(exe or bundled_path()))
    _require(found is not None, f"{exe or bundled_path()} is missing or does not start")
    timeout = threading.Event()
    timer = threading.Timer(60.0, timeout.set)
    timer.daemon = True
    timer.start()
    # the folder's name is outside every one-byte code page, as a person's user name may be
    with tempfile.TemporaryDirectory(prefix="copperem \u0645\u6e2c\u00e9 ") as tmp:
        xml = Path(tmp) / "cavity.xml"
        xml.write_text(cavity_xml(4000), encoding="utf-8")
        rc, out, err = _run_child([str(found.path), str(xml), "--numThreads=1"], Path(tmp), timeout)
        timer.cancel()
        _require(rc == 0, f"openEMS ended with code {rc}: {' | '.join((err or out)[-5:])}")
        t, u = _read_probe(Path(tmp) / "ut")
    f = np.linspace(1.6e9, 3.2e9, 3201)
    spectrum = np.abs(np.exp(-2j * np.pi * np.outer(f, t)) @ (u * np.hanning(len(u))))
    peak, exact = float(f[np.argmax(spectrum)]), C0 / 2 * float(np.hypot(1 / 0.1, 1 / 0.08))
    _require(abs(peak / exact - 1) < 0.01, f"openEMS puts the resonance of a metal box at {peak / 1e9:.4f} GHz, not {exact / 1e9:.4f}")


CHECKS = {"pyamg": check_pyamg, "scipy": check_scipy, "shapely": check_shapely, "kipy": check_kipy,
          "pynng": check_pynng, "zstandard": check_zstandard}


def _version(dist: str) -> str:
    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return ""


def _checks() -> dict:
    """CHECKS, and openEMS's when the engine is installed with one (not in a build of the engine alone)."""
    from .pdn.fullwave.locate import bundled_path

    ours = bundled_path()
    return CHECKS | {"openems": check_openems} if ours is not None and (ours.parent / "COPYING.txt").is_file() else CHECKS


def run() -> dict:
    checks = {}
    for name, fn in _checks().items():
        try:
            fn()
            checks[name] = {"ok": True}
        except Exception as e:  # report every failure, never raise
            checks[name] = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    versions = {"python": platform.python_version()}
    for mod in ("numpy", "scipy", "shapely", "pyamg"):
        try:
            versions[mod] = __import__(mod).__version__
        except Exception:
            versions[mod] = _version(mod)
    for dist in ("kicad-python", "pynng", "zstandard"):
        versions[dist] = _version(dist)
    return {"ok": all(c["ok"] for c in checks.values()), "checks": checks, "versions": versions}


def main() -> int:
    result = run()
    print(json.dumps(result), flush=True)
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
