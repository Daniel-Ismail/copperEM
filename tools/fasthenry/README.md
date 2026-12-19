# FastHenry reference cases for the decap mounting inductance and the plane model

The engine computes each decap's mounting inductance with a closed-form loop model
(`engine/src/emsolver/pdn/mounting.py`, `mount_inductance`, spec 6.4). These cases check it against an independent
3D magnetoquasistatic solve with FastHenry. The computed mounting L counts as confirmed for the sign-off verdict only
while every case is within 20 % (`mount_l_validated`, `validation/test_mount_l.py`).

Three more sets check the 2D plane model's port inductance (spec 8 cases 5 and 5b, rulings R11.1, R11.11;
`validation/test_plane_mount.py`, the run-time gate `plane_model_validated` in `engine/src/emsolver/pdn/plane/
validated.py`): the six decap cases drawn again with a barrel-tied far closure (`TIED_CASES`, "tied_cases" in the
JSON, named `<case>_tied`) for case 5, three BGA via fields (`BGA_CASES`, "multi_pin_cases": two via-in-pad, one with
dogbone escapes, R11.9) for case 5b, and two via pairs across a plane pair (`PAIR_CASES`, "pair_cases"), the
independent check of the close-pair proximity term in the plane model's via near-field correction. See "Plane-model
cases" below.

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
python3 tools/fasthenry/make_cases.py --run --only via_in_pad short_escape long_escape via_in_pad_thick \
    short_escape_thick two_vias_short_escape --jobs 3   # the decap cases: 19 min on 4 cores, < 3 GB RAM per job
for c in via_in_pad short_escape long_escape via_in_pad_thick short_escape_thick two_vias_short_escape; do
    python3 tools/fasthenry/make_cases.py --run --only ${c}_tied   # the tied cases, one at a time: 4-7 min, <= 3.4 GB
done                                                             # each, 33 min in all
python3 tools/fasthenry/make_cases.py --run --only bga_2x2 bga_4x4 --jobs 2   # 18 min, about 6 GB RAM per job
python3 tools/fasthenry/make_cases.py --run --only bga_2x2_dogbone   # 14 min, 5.7 GB
python3 tools/fasthenry/make_cases.py --run --only pair_2p5   # 20 min, 7 GB
python3 tools/fasthenry/make_cases.py --run --only pair_5     # 19 min, 7 GB
```

This rewrites `cases/*.inp` and `engine/src/emsolver/pdn/mount_l_cases.json` (geometry of each case, the solved
L, the FastHenry version, frequency and mesh); with `--only` the solved cases are merged into the existing JSON and
the others kept. Without `--run` it only writes the inputs. Each value is printed as it is solved; the JSON is
written when every case of the run has been solved. The 10 x 10 mm plane-model cases take about 6.3 GB RAM per job
at the 0.05 mm mesh (the pairs 7 GB): two BGA jobs fit in 16 GB, two pair jobs (14 GB) were killed for lack of
memory there.

`--derived` rewrites only the JSON's "derived" entries from `make_cases.py` (no FastHenry run, the solved values
kept; a case whose geometry `make_cases.py` no longer defines is refused). `test_fasthenry_cases_json_no_drift`
(`validation/test_plane_mount.py`) checks the JSON's geometry and "derived" entries, and the inputs in `cases/`,
against `make_cases.py`.

Otherwise only the reference set-up writes anything: each case's own closure (the far closure; the tied cases'
`"tied"`), the 0.05 mm mesh (`--mesh`), each case's own planes (`--plane`) and 8 strips per barrel (`--strips`).
Anything else is a study and prints the solved L only: `--closure rail-via` (comparison, spec-6.4 decap cases only,
see "How the loop is drawn"), `--mesh 0.1`, `--plane 2.5 2.5`, `--strips 16` (pair cases only). Then run
`pytest validation/test_mount_l.py validation/test_plane_mount.py` and update the tables in `validation/README.md`.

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
  the net whose plane is nearer are continued through the cavity, inside an antipad of the far plane, and the port is
  the small gap at the far plane between the end of that continuation (all its strips tied to one node) and the far
  plane's mesh node one pitch outside the antipad, on the side facing the other pad: 0.45 mm from the via's centre,
  toward the rail via (`far_contact_xy`, recorded as "far_contact_xy" in each decap case's "derived" entry; with two
  vias per pad, beside the first). The cavity's own spreading inductance from the decap to the load is not part of
  the mounting L (the PDN lumps decaps at one node). This is a definitional boundary, not a solver result
  (controller ruling R6: keep it). On thick cores most of the computed L is the via through the cavity
  (via_in_pad_thick: 861 of 1094 pH in the model), so whether that term belongs to the mounting L or to the
  plane-pair spreading decides the number. The comparison closure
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

## Plane-model cases (make_cases.py)

Same FastHenry build, frequency, copper, plane model (uniform planes, 0.05 mm mesh, `nhinc=3 rh=2`) and barrels (8
plating strips) as the decap cases; planes 10 x 10 mm.

- **Case 5 (composite), the tied decap cases** (`TIED_CASES`, closure `"tied"` in `inp()`, ruling R11.11): each of
  the six decap cases above with the same pads, body, escapes, vias, planes and mesh, and only the far closure and the
  port drawn differently. "Tied" means the far closure is drawn as for the BGA fields (`inp_bga`): the GND via(s)
  (the near plane's net) are continued through the cavity to the far plane and each strip's end is tied to the far
  plane's node under it (`.equiv`), so the GND barrel lands on a solid far plane all round (no far-plane antipad round
  it, no port gap there). The port is at the top: the body strip is drawn in two halves, pad centre to x = 0 and x = 0
  to pad centre, and the port is across the cut between them (nodes `Nbr`, `Nbg`). The JSON's "derived" entry
  ("far_ties_xy") lists the centres of the tied vias. The plane model computes the decap's port L with its own chain
  (branch network to the near plate, the near plate's barrel segment, the cavity) and the far closure as a
  zero-impedance short across the cavity at each tied via, of its own barrel radius: the same drawing on both sides.
  The spec-6.4 entries ("cases") are not used for case 5: their port meets the far plane at a single mesh node 0.45 mm
  from the continued GND via, beside its far-plane antipad (see Closure above). No 2D short is that drawing, and the
  2D value moved by -16.7 ... +28 % with the radius chosen for it (`validation/README.md`, case 5). They still gate the
  mounting L (`mount_l_validated`) and are unchanged.
- **Case 5b, BGA via fields** (`BGA_CASES`, `inp_bga`): an n x n via-in-pad field (n = 2 and 4), 1.0 mm pitch, rail
  (VDD) and GND alternating (checkerboard, rail where i + j is even), 0.3 mm drill, 25 um plating, the thin stack
  (0.1 mm to the near GND plane, 0.075 mm cavity), a 0.8 mm antipad round each rail via in the near plane. Pads are
  not drawn: every rail via's top is tied (`.equiv`) and every GND via's top is tied, the port between the two ties:
  the port of a multi-pin part (spec 4.2) with ideal straps. Far closure: each GND via is continued through the
  cavity and tied to the far plane at its barrel (no far-plane antipad here, unlike the decap cases), so the plane
  model's short is at each GND via. The JSON's "derived" entry lists the vias.
- **Case 5b, dogbone** (`bga_2x2_dogbone`, ruling R11.9: the multi-pin branch network's escapes and pad runs): the
  bga_2x2 field with round 0.5 mm pads (`pad_d_mm`), each escaping 0.5 mm from its edge (`escape_mm`) on a 0.2 mm
  trace (`escape_w_mm`) diagonally, all the same way (+x, +y: a dogbone fan-out, the vias in the interstitial sites),
  to its via (`bga_layout`: pads and vias drawn centred on the planes). Each pad is a strip of the pad's diameter
  from its centre to its edge toward the via (as the decap cases' pads), then the trace to the via top, 35 um strips
  on the mounting layer as the decap cases'. The straps tie the pad centres. The JSON's "derived" entry lists the pads
  and the vias; the plane model draws the same round pads and traces.
- **Via pairs** (`PAIR_CASES`, `inp_pair`, ruling R11.1): barrels r = 0.15 mm (0.25 mm drill + 25 um plating),
  centres s = 2.5 r and 5 r apart, 0.1 mm cavity, 35 um plates. The return via shorts the two plates (strips
  between their centre lines, tied to both at the barrel). The port via runs from the far plane (tied) up through an
  antipad in the near plane to the near plane's top surface; the port is between its top and the antipad's rim
  (every near-plane mesh node within one mesh pitch outside the antipad, tied together). The antipad is 0.8 mm across
  at s / r = 5. At s / r = 2.5 the return barrel lies 0.225-0.525 mm from the port via's centre, inside a 0.8 mm
  antipad, so the antipad radius is s - r - 0.05 mm = 0.175 mm there (`pair_geometry`; the JSON's "derived" entry
  records it, and the plane model's plate segment uses the same radius).

Mesh and plane size, L in pH (8 strips per barrel unless stated; the reference row is the JSON):

| Set-up | bga_2x2 | bga_4x4 | bga_2x2_dogbone | pair_2p5 | pair_5 |
|---|---|---|---|---|---|
| 10 x 10 mm, mesh 0.1 mm | 56.09 | 11.61 | 229.66 | 39.12 | 68.84 |
| 10 x 10 mm, mesh 0.05 mm (reference) | 63.29 | 13.15 | 227.17 | 33.75 | 73.80 |
| 4 x 4 mm, mesh 0.05 mm | 64.40 | | 228.45 | | |
| 4 x 4 mm, mesh 0.025 mm | 64.27 | | 228.26 | | |
| 2.5 x 2.5 mm, mesh 0.05 mm | | | | 34.2 | 78.4 |
| 2.5 x 2.5 mm, mesh 0.025 mm | | | | 34.2 | 81.3 |
| 2.5 x 2.5 mm, mesh 0.025 mm, 16 strips | | | | 36.22 | 81.07 |
| 2.5 x 2.5 mm, mesh 0.025 mm, 32 strips | | | | 36.87 | |
| 2.5 x 2.5 mm, mesh 0.025 mm, 16 strips, 3 filaments across the plating | | | | 35.46 | 80.61 |
| 2.5 x 2.5 mm, mesh 0.025 mm, 32 strips, 3 filaments across the plating | | | | 36.00 | |

The strip and filament rows are one-off studies (`--strips`; the radial filaments by editing the barrel strips'
`nhinc=1` to `nhinc=3 rh=2` in the written input). The 0.1 mm mesh is too coarse for these cases: the via-in-pad BGA
values move 13 % from 0.1 to 0.05 mm, then 0.2 % from 0.05 to 0.025 mm (bga_2x2 on a 4 x 4 mm plane), and the s / r =
2.5 pair's antipad (0.175 mm radius) spans under two pitches. The dogbone, whose L is mostly its pads and escapes,
moves -1.1 % from 0.1 to 0.05 mm and -0.1 % from 0.05 to 0.025 mm (4 x 4 mm plane); 10 -> 4 mm plane: +0.6 %. Its
4 x 4 mm runs took 1.5 min (0.05 mm) and 10 min at 4.3 GB (0.025 mm). At s / r = 2.5 the gap between the barrels
(0.075 mm) is three plating thicknesses, and the barrel discretisation is not converged at 8 strips (+5.9 % to 16
strips, +1.8 % more to 32); letting the current crowd across the plating lowers L by 2.1-2.4 %. At s / r = 5 these
changes stay under 0.6 %. The decap and BGA cases have barrel gaps of 0.65 mm and more (the strip study was not run on
them).

The tied decap cases (R11.11), L in pH; the reference row is the JSON. Each run was one job at a time: 4-7 min and
2.4-3.4 GB at 10 x 6 mm and 0.05 mm, about 5 min and 2.4 GB on the 5 x 3 mm plane at 0.025 mm for the 1.0 mm core,
10 min and 4.3 GB for the thin via_in_pad_tied there.

| Set-up | via_in_pad_tied | short_escape_tied | long_escape_tied | via_in_pad_thick_tied | short_escape_thick_tied | two_vias_short_escape_tied |
|---|---|---|---|---|---|---|
| 10 x 6 mm, mesh 0.1 mm | | | | 987.07 | | |
| 10 x 6 mm, mesh 0.05 mm (reference) | 240.74 | 627.33 | 1457.44 | 1002.58 | 1964.16 | 525.68 |
| 5 x 3 mm, mesh 0.05 mm | 243.98 | | | 1021.38 | 2087.43 | |
| 5 x 3 mm, mesh 0.025 mm | 240.24 | | | 1022.19 | 2089.34 | |

On the 1.0 mm core the reference mesh is converged: from 0.05 to 0.025 mm on the 5 x 3 mm plane, via_in_pad_thick_tied
moves +0.08 % and short_escape_thick_tied +0.09 %. From 0.1 to 0.05 mm on the reference plane it moved +1.6 %. The thin
via_in_pad_tied moves -1.5 % from 0.05 to 0.025 mm, so its reference may read about 1.5 % high. Halving the plane
(10 x 6 -> 5 x 3 mm) adds +1.3 % (via_in_pad_tied), +1.9 % (via_in_pad_thick_tied) and +6.3 %
(short_escape_thick_tied, whose vias come within 1.2 mm of the small plane's edge): the reference planes stay 10 x 6 mm.

## Where the JSON lives

The engine has no other runtime data files. `mount_l_validated()` must work in a source checkout and in the
PyInstaller one-file sidecar, so the JSON is package data of `emsolver.pdn`, read with `importlib.resources`,
listed in `engine/pyproject.toml` (`package-data`) and passed to PyInstaller with `--add-data`
(`DATA` in `engine/packaging/build_sidecar.py`). `validation/test_mount_l.py` reads the same file through
`emsolver.pdn.mounting.load_cases()`, so there is a single copy.
