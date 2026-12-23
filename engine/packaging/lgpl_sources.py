"""Writes the source code of the LGPL libraries in the frozen engine as one archive, attached to every release.

    python engine/packaging/lgpl_sources.py CopperEM_0.1.0_lgpl-sources.tar.gz

LGPL-2.1 section 4 asks whoever offers the binary for download to offer the source from the same place, so a link to the
upstream project is not enough. Both downloads are pinned by hash. The versions are those of native-libs.json, and the
build fails when the shipped libraries are another version (native_libs.py).
"""
from __future__ import annotations

import hashlib
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

GEOS = ("geos-3.14.1.tar.bz2", "https://github.com/libgeos/geos/releases/download/3.14.1/geos-3.14.1.tar.bz2",
        "3c20919cda9a505db07b5216baa980bacdaa0702da715b43f176fb07eff7e716")
# libquadmath 8.5.0 is a folder of GCC: fetched alone (the GCC archive is 60 times larger). The commit pins every byte.
GCC = ("https://github.com/gcc-mirror/gcc", "releases/gcc-8.5.0", "eafe83f2f20ef0c1e7703c361ba314b44574523c")
README = """Source code of the LGPL-2.1 libraries that CopperEM ships, unmodified:

  geos-3.14.1.tar.bz2      GEOS, in the shapely wheel (engine/_internal/shapely.libs)
  gcc-8.5.0-libquadmath/   libquadmath, in the scipy wheel for Linux (engine/_internal/scipy.libs); it builds as part of
                           GCC 8.5.0 (https://gcc.gnu.org/gcc-8/), whose top-level files are included

THIRD_PARTY_NOTICES.txt in the installation says how to replace them.
"""


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    with tempfile.TemporaryDirectory(prefix="lgpl-sources-") as tmp:
        work = Path(tmp)
        name, url, digest = GEOS
        with urllib.request.urlopen(url, timeout=120) as r:
            data = r.read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f"{url}: the download does not match its pinned sha256")
        (work / name).write_bytes(data)
        repo, tag, commit = GCC
        gcc = work / "gcc"
        subprocess.run(["git", "clone", "--quiet", "--depth", "1", "--filter=blob:none", "--sparse", "--branch", tag, repo, str(gcc)], check=True)
        head = subprocess.run(["git", "-C", str(gcc), "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
        if head != commit:
            raise SystemExit(f"{repo} {tag} is {head}, not the pinned {commit}")
        subprocess.run(["git", "-C", str(gcc), "sparse-checkout", "set", "libquadmath"], check=True)
        (work / "README.txt").write_text(README, encoding="utf-8")
        with tarfile.open(argv[0], "w:gz") as tar:
            tar.add(work / "README.txt", "README.txt")
            tar.add(work / name, name)
            tar.add(gcc, "gcc-8.5.0-libquadmath", filter=lambda t: None if "/.git" in t.name else t)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
