# FastHenry reference cases for the decap mounting inductance

The engine computes each decap's mounting inductance with a closed-form loop model
(`engine/src/emsolver/pdn/mounting.py`, `mount_inductance`, spec 6.4). These cases check it against an independent
3D magnetoquasistatic solve with FastHenry. The computed mounting L counts as confirmed for the sign-off verdict only
while every case is within 20 % (`mount_l_validated`, `validation/test_mount_l.py`).

Committed here: this README, the generator `make_cases.py` and the generated inputs `cases/*.inp`. The solved values
are in `engine/src/emsolver/pdn/mount_l_cases.json` (inside the engine package so the frozen sidecar ships it; see
"Where the JSON lives"). The FastHenry source and binary are not committed (`.gitignore`).

## Build FastHenry (Linux, gcc 13 checked)

```sh
cd tools/fasthenry
git clone https://github.com/ediloren/FastHenry2 FastHenry2
git -C FastHenry2 checkout 363e43ed57ad3b9affa11cba5a86624fad0edaa9   # master, 2015-09-08
make -C FastHenry2 fasthenry CFLAGS="-O -DFOUR -m64 -fcommon"
FastHenry2/bin/fasthenry </dev/null 2>&1 | grep Running   # "Running FastHenry 3.0.1 (28May12)"
```

`-fcommon` is needed with gcc >= 10 (the sources define the same globals in several files; gcc 10 changed the
default to `-fno-common` and the link fails with "multiple definition of `timestuff`"). The other flags are the
repository Makefile's own `CFLAGS`. Implicit-declaration warnings are expected.

## Regenerate the references

```sh
python3 tools/fasthenry/make_cases.py --run --jobs 3   # 19 min on 4 cores, under 3 GB RAM per job
```

This rewrites `cases/*.inp` and `engine/src/emsolver/pdn/mount_l_cases.json` (geometry of each case, the solved
L, the FastHenry version, frequency and mesh). Without `--run` it only writes the inputs. `--closure rail-via`
(comparison only, see "How the loop is drawn") prints the solved L and writes nothing. Then run
`pytest validation/test_mount_l.py` and update the table in `validation/README.md`.

## How the loop is drawn (make_cases.py)

Units mm, z up, the bottom surface of the mounting copper at z = 0.

- **Planes**: the two planes of the pair are FastHenry uniform ground planes 10 x 6 mm, 35 um thick, meshed at
  0.05 mm, 3 filaments through the thickness (`nhinc=3 rh=2`), so the current can crowd to the facing surface.
  Each via passes through the other net's plane in a 0.8 mm antipad (`hole circle`). Mesh convergence (same
  closure, plane 10 x 6 mm), 0.1 mm -> 0.05 mm: via_in_pad 255.7 -> 259.8 pH (+1.6 %), short_escape 662.1 -> 663.2,
  long_escape 1493.1 -> 1495.1, via_in_pad_thick 954.2 -> 969.8 (+1.6 %), short_escape_thick 1942.8 -> 1953.7 pH.
  Plane size, at 0.1 mm with an earlier port placement: 6 x 4 mm -> 10 x 6 mm changed L by -1.3 %.
- **Vias**: each barrel is 8 plating strips (25 um thick) on a circle of radius drill/2 + plating/2, from the
  mounting copper's centre line to its plane's centre line; the strip ends are tied to the plane nodes under them.
- **Pads, body, escapes**: 35 um strips on the mounting layer (`nhinc=3`, `nwinc=5..7`, ratio 2 to resolve edge
  crowding). The body is a strip of pad width between the pad centres: the loop under the part. The part's own
  loop above its pads is its body ESL (package table or datasheet), not the mounting L, as in the model.
- **Closure** (spec 6.4: via pair to "the far plane of the pair"): the loop closes in the far plane. The via(s) of
  the net whose plane is nearer are continued through the cavity to the far plane, and the port is the small gap at
  the far plane between the end of that continuation and the edge of its antipad. The cavity's own spreading
  inductance from the decap to the load is not part of the mounting L (the PDN lumps decaps at one node).
  This is a definitional boundary, not a solver result (controller ruling R6: keep it). On thick cores most of
  the computed L is the via through the cavity (via_in_pad_thick: 861 of 1094 pH in the model), so whether that
  term belongs to the mounting L or to the plane-pair spreading decides the number. The comparison closure
  `--closure rail-via` stops the near-plane net's via at the near plane and puts the port across the cavity at the
  rail via (between the far and the near plane, at the edge of the rail via's antipad facing the other pad); it
  prints L and writes neither `cases/` nor the JSON. Numbers: see the closure table in `validation/README.md`.
- **Frequency**: 100 MHz, where decaps of 10 nF..1 uF with 0.5..2 nH resonate or are inductive; skin depth in
  copper 6.6 um, below every conductor thickness, so this is the high-frequency (external) inductance.
  Copper sigma 5.8e7 S/m.

L = imag(Z) / (2 pi f) at the single port.

Cases (`CASES`): an 0402-size part (pads 0.6 x 0.6 mm, 1.0 mm apart), 0.25 mm escapes, 0.3 mm drill, on a thin
stack like `examples/demo` (0.1 mm to the near plane, 0.075 mm cavity) and on a 1.6 mm 4-layer stack (0.2 mm
prepreg, 1.0 mm core): via-in-pad, 0.5 mm and 2.0 mm escapes, and two vias per pad. A mirrored case with the rail
plane nearer gave the same L as long_escape (1493.2 vs 1493.1 pH at 0.1 mm) and was dropped as redundant.

## Where the JSON lives

The engine has no other runtime data files. `mount_l_validated()` must work in a source checkout and in the
PyInstaller one-file sidecar, so the JSON is package data of `emsolver.pdn`, read with `importlib.resources`,
listed in `engine/pyproject.toml` (`package-data`) and passed to PyInstaller with `--add-data`
(`DATA` in `engine/packaging/build_sidecar.py`). `validation/test_mount_l.py` reads the same file through
`emsolver.pdn.mounting.load_cases()`, so there is a single copy.
