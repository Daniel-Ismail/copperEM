"""The closed list of native libraries that may be in the frozen engine (engine/packaging/native_libs.py)."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("native_libs", ROOT / "engine" / "packaging" / "native_libs.py")
nl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nl)


VERSIONS = b" 3.14.1-CAPI-1.20.5 libquadmath.so.0.0.0-8.5.0-28.el8 "  # what the real files say about themselves


def engine(root: Path, *names: str) -> Path:
    for n in names:
        p = root / "_internal" / n
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes((b"\x7fELF" if ".so" in n else b"MZ\0\0") + VERSIONS)
    (root / "emsolver").write_bytes(b"\x7fELF")
    (root / "_internal" / "data.json").write_text("{}")
    return root


def test_known_libraries_and_modules_pass(tmp_path):
    e = engine(tmp_path, "shapely.libs/libgeos-d1e818bb.so.3.14.1", "scipy.libs/libquadmath-96973f99.so.0.0.0", "libssl.so.3",
               "python3.13/lib-dynload/_ssl.cpython-313-x86_64-linux-gnu.so", "rpds/rpds.cpython-313-x86_64-linux-gnu.so",
               "google/_upb/_message.abi3.so", "_cffi_backend.cpython-313-x86_64-linux-gnu.so")
    assert nl.check(e) == []
    found = {c["name"]: c["found"] for c in nl.shipped(e)}
    assert found == {"GEOS": ["_internal/shapely.libs/libgeos-d1e818bb.so.3.14.1"],
                     "libquadmath": ["_internal/scipy.libs/libquadmath-96973f99.so.0.0.0"], "OpenSSL": ["_internal/libssl.so.3"]}


def test_windows_names_pass(tmp_path):
    e = engine(tmp_path, "python313.dll", "VCRUNTIME140_1.dll", "_ssl.pyd", "_cffi_backend.cp313-win_amd64.pyd", "libcrypto-3.dll",
               "shapely.libs/geos_c-6dd9fd91.dll", "numpy.libs/msvcp140-a4c2229b.dll", "numpy/_core/_multiarray_umath.cp313-win_amd64.pyd")
    assert nl.check(e) == []


def test_an_unknown_library_or_module_fails(tmp_path):
    bad = nl.check(engine(tmp_path, "libmystery.so.1", "newpkg/_fast.cpython-313-x86_64-linux-gnu.so", "_mystery.pyd"))
    assert len(bad) == 3 and all("not in native-libs.json" in b for b in bad), bad


def test_gnu_readline_is_refused_with_the_reason(tmp_path):
    bad = nl.check(engine(tmp_path, "libreadline.so.8", "python3.13/lib-dynload/readline.cpython-313-x86_64-linux-gnu.so"))
    assert len(bad) == 2 and all("GPL-3.0" in b for b in bad), bad


def test_another_version_of_an_lgpl_library_fails(tmp_path):
    e = engine(tmp_path, "shapely.libs/libgeos-d1e818bb.so.3.15.0")
    (e / "_internal" / "shapely.libs" / "libgeos-d1e818bb.so.3.15.0").write_bytes(b"\x7fELF 3.15.0")
    assert nl.check(e) == ["GEOS: no file is version 3.14.1; update the version here and in lgpl_sources.py"]


def test_the_source_bundle_has_the_shipped_versions():
    text = (nl.HERE / "lgpl_sources.py").read_text(encoding="utf-8")
    for c in nl.TABLE["components"]:
        if c.get("replaceable"):
            assert c["version"] in text, c["name"]


def test_every_component_has_a_licence_text():
    for c in nl.TABLE["components"] + [e for e in nl.TABLE["embedded"] if "name" in e]:
        assert c["license"] and c["url"], c["name"]
        assert c.get("in_package") or c["text"], c["name"]
        for f in c.get("text", []):
            assert (nl.HERE / "licenses" / f).stat().st_size > 200, f


def test_lgpl_components_say_where_they_can_be_replaced():
    lgpl = [c for c in nl.TABLE["components"] if "LGPL" in c["license"]]
    assert {c["name"] for c in lgpl} == {"GEOS", "libquadmath"}
    assert all(c["replaceable"].startswith("_internal/") and c["version"] for c in lgpl)
