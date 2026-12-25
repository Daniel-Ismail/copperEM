"""Kria, information only (docs/kria-k26-plane-model.md): each rail's worst |Z| up to f_max, verdict and port rows
with the local correction's gates as recorded (closed) and forced open (local_validated (True, ""), an envelope that
holds every window), the DC result shared. Nothing here is applied by the product and no test reads it.

    python validation/kria_local_whatif.py > validation/kria_local_whatif.txt
"""
import os

for k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(k, "1")
import functools
import importlib.util
from pathlib import Path

import numpy as np
from emsolver.io.kicad import load_kicad_pcb
from emsolver.pdn.plane import run as pr
from emsolver.pdn.plane.local import correct
from emsolver.pipeline import run_pdn_rail, run_rail
from emsolver.project import load_project
from emsolver.report import assess

ROOT = Path(__file__).resolve().parents[1]
KRIA = ROOT / "examples" / "kria-k26"
s = importlib.util.spec_from_file_location("kria_unpack", KRIA / "unpack.py")
unpack = importlib.util.module_from_spec(s)
s.loader.exec_module(unpack)
board = load_kicad_pcb(unpack.ensure_board())
project = load_project(KRIA / "kria-k26.project.toml")
wide = {"schema": 1, "version": "test", "rows": [],
        "envelope": {k: {"layers": [1, 64], "d_m": [0.0, 1.0]} for k in correct.KINDS}}
real_v, real_l = correct.local_validated, correct.load_local_cases


def worst(r):
    band = r.f <= r.f_max
    k = int(np.argmax(np.where(band, r.z, -np.inf)))
    return r.z[k] * 1e3, r.f[k] / 1e6


for spec in project.rails:
    pr.clear_cache(); correct.clear_cache()
    correct.local_validated, correct.load_local_cases = real_v, real_l
    dc, shut = run_rail(board, spec)
    pr.clear_cache(); correct.clear_cache()
    correct.local_validated = functools.cache(lambda kind: (True, ""))
    correct.load_local_cases = lambda: wide
    opened = run_pdn_rail(board, spec)
    for label, r in (("closed", shut), ("forced open", opened)):
        z, f = worst(r)
        v = assess(board, spec, dc, r, project.overrides)[2]
        fixed = {p["ref"]: p["local_h"] * 1e12 for p in r.ports if p.get("local") == "corrected"}
        print(f"{spec.net} {label}: worst {z:.2f} mOhm at {f:.2f} MHz, verdict {v}, corrected {fixed}", flush=True)
        if label == "forced open":
            for p in r.ports:
                if "local" in p:
                    print(f"  {p['ref']}: {p['local']}", flush=True)
