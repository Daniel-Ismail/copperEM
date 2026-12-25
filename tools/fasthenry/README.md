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

A fourth set draws the copper as it is on the board (`PHYS_CASES`, "phys_cases", ruling R20.5). It covers the Task 11
footprints and the demo's C10, C30, U1 and U3. It gates case 5 and the near closure of the mounting L. The sets above
draw the decap the way the model draws it, so they cannot show an error in that drawing. See "Physical copper"
below.

A fifth set draws copper the plates do not hold (`PATH_CASES`, "path_cases", the copper-path plan's Tasks 5 and 8b):
traces, pours and pads that carry a part's current to the plane pair, the plane model's path islands and bridges
(`engine/src/emsolver/pdn/plane/paths.py`). It gates case 9 (`validation/test_path_cases.py`, `paths_validated`).
See "Path islands and pads on plates" below.

A sixth set holds the references of the local field solve (`LOCAL_CASES`, "local_cases", the plate-field-solve
plan's Task 2): the plate-pad path cases with the part's body strip drawn, held-out decks, and windows of whole
synthetic boards and of two Kria ports, their copper read from window JSON files (`windows/*.json`). Their inputs are
committed; their solves are recorded batch by batch. See "Local field-solve decks" below.

Committed here: this README, the generator `make_cases.py`, the generated inputs `cases/*.inp` and the window JSON
files `windows/*.json`; and solver studies 1 and 2's driver `solver_study.py`, their decks `study/*.inp` and their
results `solver_study.json` (see "Solver study 1" and "Solver study 2" below). The solved values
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
python3 tools/fasthenry/make_cases.py --run --only pair_5_fine   # plate-field-solve Task 4 (R4.3), pair_5 at a
    # 0.025 mm mesh (fh_scale 0.5; the ring contact pair_5's, 0.05 mm wide: fh_scale refines the mesh alone): four
    # times pair_5's plane cells, not run yet (in PENDING)
python3 tools/fasthenry/make_cases.py --run --jobs 2 --only via_in_pad_phys_near short_escape_phys_near \
    long_escape_phys_near via_in_pad_thick_phys_near short_escape_thick_phys_near two_vias_short_escape_phys_near \
    demo_C10_near demo_C30_near demo_U1_near demo_U3_near   # physical copper, near: 1-3 min and <= 2 GB each
python3 tools/fasthenry/make_cases.py --run --jobs 2 --only via_in_pad_phys_tied short_escape_phys_tied \
    long_escape_phys_tied via_in_pad_thick_phys_tied short_escape_thick_phys_tied two_vias_short_escape_phys_tied
    # physical copper, tied: 6-10 min and <= 3.5 GB each (45 min in all with an openEMS run beside them)
python3 tools/fasthenry/make_cases.py --run --jobs 2 --only case7_0402_tied case7_0402_near
python3 tools/fasthenry/make_cases.py --run --jobs 2 --only case7_0402_cavity0p4_tied case7_0402_depth0p05_tied \
    case7_0402_depth0p05_near case7_0402_depth0p2_tied case7_0402_depth0p2_near case7_0402_pads0p35_tied \
    case7_0402_pads0p35_near   # the via-in-pad term's fit set: 8-12 min and <= 4.1 GB per tied case
python3 tools/fasthenry/make_cases.py --run --jobs 2 --only case7_0402_antipad1p0_tied case7_0402_cavity0p1_tied \
    case7_0402_drill0p3_tied case7_0402_drill0p3_near case7_0402_half_in_pad_tied case7_0402_half_in_pad_near \
    case7_0402_abutting_tied case7_0402_abutting_near via_in_pad_0603_tied via_in_pad_0603_near   # its held-out set
python3 tools/fasthenry/make_cases.py --run --jobs 1 --only case7_0402_ramp_tied case7_0402_ramp_near \
    via_tangent_0603_tied via_tangent_0603_near   # the final review's I2 pair: about 12 min and 3.7 GB each
python3 tools/fasthenry/make_cases.py --run --jobs 4 --only path_strip_w{0.2,0.5,2}_h{0.1,0.2,0.4} path_l_via \
    path_pour_4via path_pour_4via_dc path_far_ref path_two_decaps path_trace_over_own_gnd path_twin_narrow \
    path_stacked_parallel path_out_and_back path_pad_over_own_pour path_bridge_split_plane path_both_nets \
    path_bridge_two_nets   # the path cases (bash braces): a few minutes each, 19 min in all on 4 cores
python3 tools/fasthenry/make_cases.py --run --jobs 2 --only path_mixed_gnd_trace path_mixed_rail_spokes
    # Task 8b's mixed ports: 8 min 40 s for the pair
python3 tools/fasthenry/make_cases.py --run --jobs 2 --only path_mixed_rail_spokes_far path_on_plate_gnd_vias
    # held out (ruling R8.5): 13 min 29 s for the pair
python3 tools/fasthenry/make_cases.py --run --only path_on_plate_via_in_pad   # held out (ruling R8.6): 11 min 9 s
python3 tools/fasthenry/make_cases.py --run --only path_plate_pad_p4_via_in2   # held out, three plates: about 50 min,
    # about 5 GB
```

The local field-solve decks have their own commands and schedule: see "Local field-solve decks".

This rewrites `cases/*.inp` and `engine/src/emsolver/pdn/mount_l_cases.json` (geometry of each case, the solved
L, the FastHenry version, frequency and mesh); with `--only` the solved cases are merged into the existing JSON and
the others kept. Without `--run` it only writes the inputs. Each value is printed as it is solved; the JSON is
written at the end of the run. A case FastHenry fails on (an error, or a solve that stops short of its tolerance) is
printed as FAILED and named on stderr (exit status 1); the cases solved are still written, merged into the existing
JSON. The 10 x 10 mm plane-model cases take about 6.3 GB RAM per job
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

## Physical copper (`PHYS_CASES`, "phys_cases", ruling R20.5)

Task 20a's arbitration drew each footprint's own copper and found the plane model's decap ports +34 ... +77 % high
(`.superpowers/sdd/2026-12-18-pdn-plane-solver/task-20a-fasthenry-arbitration.md`). `inp_phys` is that drawing, from
explicit copper lists (mm), with nothing taken from the engine.

**The copper.**
- Pads (rect, roundrect, circle outlines), tracks (round ends, as KiCad draws them) and through vias (annular pad and
  barrel). The Task 11 cases come from `phys_decap`: rect pads, a via pad of drill + 0.15 mm, each escape from the
  middle of the outer pad edge.
- The demo footprints are in `DEMO_FOOTPRINTS`, copied from `examples/demo/demo.kicad_pcb`.
  `validation/test_plane_mount.py::test_demo_footprints_are_the_demo_copper` checks the board still has exactly that
  copper.
- Each net's top copper is the union of its shapes, rasterised on a lattice of pitch `top_mesh_mm`, with nodes at
  (k + 1/2) p. A node is kept where at least half its cell is copper. Each connected piece is one FastHenry plane with
  hole points (`_Lattice`). The pitch is 0.025 mm; U3 uses 0.05 mm because its large pads have no tracks.
- No drill holes are cut: the via is capped, as the full-wave's PEC prism is.

**The vias.** 8 plating strips on the radius drill/2 + plating/2. Each strip's top is tied to the nearest top-copper
node of its net, and its bottom to the plane node under it.

**The planes.** The case's window, meshed at 0.05 mm with corners on the window.
- "near": both nets' vias end on the near plane (In1, solid). This is spec §4.3's mounting L, the plane model's
  branch network alone.
- "tied": the rail vias run to the far plane (In2) through an antipad in In1. The GND vias end on In1 and are
  continued, tied, to In2 at the barrel: case 5's closure, as `TIED_CASES`.

**The port.**
- A two-pad part (one rail pad, one GND pad): the gap between the pads is filled with copper over their common width
  and cut at its middle (`_two_pad_gap`). Each cut edge's nodes are tied. This is the full-wave's lumped port across
  the gap.
- Any other part (U1, U3: U3 has its SW pad as an "other" pad, not drawn): every node over its rail pads is tied, and
  every node over its GND pads (spec §4.2's ideal ties).

**Convergence on the 0201 (demo_C30_near, 285.96 pH).**

| Change | L (pH) | vs reference |
|---|---|---|
| top copper raster 0.025 → 0.0125 mm | 287.39 | +0.50 % |
| plane mesh 0.05 → 0.025 mm | 286.38 | +0.15 % |

**Studies on the drawing** (one-off, by editing the case; not in the JSON):

| Study | L (pH) | Shows |
|---|---|---|
| C30 with rect pads and no via pads | 293.86 | the arbitration's 293.8 |
| C30 with no via pads | 303.02 | the via pads take 17 pH off the 0201 |
| C30, U-shaped (GND escape mirrored to the rail side) | 268.28 | against the Z shape's 285.96 |
| C30, escapes 0.2 mm longer each | 401.89 | 290 nH/m against Hammerstad's 298 |
| C10, escapes 0.5 mm longer each | 637.31 | 228 nH/m against 233 |

The escape slope is the microstrip L'. The ends are not: an escape ends about half a barrel radius short of its via's
centre (0.47 r on short_escape, 0.56 r on the 0201 without via pads). This is the end term the plane model now draws
(`mounting.escape_strip_m`).

**Validation case 7's 0402 (`case7_0402_tied`, `case7_0402_near`, Task 20d).** The footprint of case 7's U1 and C1
(`validation/test_fullwave_vs_2d.py`): 0.5 mm square pads at ±0.5 mm, a via in each pad (0.2 mm drill, 0.4 mm pad),
F.Cu | 0.1 mm | In1 | 0.2 mm | In2, 35 µm copper, the plane model's fallback antipad (barrel radius + 0.2 mm, 0.65 mm
across) since case 7's board draws none. Tied 375.35 pH (openEMS on case 7's copper, Fine: 373.9), near 168.34 pH.

**The via-in-pad term's fit and held-out cases (`FIT_VARIANTS`, `HELD_OUT`, in "phys_cases"; Task 20d fix round 1,
ruling R20.11).** The plane model's via-in-pad term (`ports.py`) is empirical, fitted on FastHenry's physical copper
(`validation/README.md`, "The via-in-pad term"). Its fit set is via_in_pad_phys, via_in_pad_thick_phys, case7_0402
and four variants of case 7's 0402 with one parameter changed; its held-out set, declared before the fit, is three
more variants and three new geometries (the vias half out of their pads, abutting them, an 0603 via-in-pad); the
final review's fix wave (I2, M20d.13) added two more held-out geometries before choosing the escape width's hand-over
at the via/pad tangency (the vias in the strip term's ramp, the 0603's vias abutting its pads). Where
the near deck would be case 7's own (the antipad and the cavity are not drawn in it), only the tied closure is run.
pH, 100 MHz, planes 10 x 6 mm at 0.05 mm, top copper at 0.025 mm:

| Case | Set | Changed from case 7's 0402 | tied | near |
|---|---|---|---|---|
| case7_0402 | fit | (cavity 0.2, depth 0.1, antipad 0.65, drill 0.2 / via pad 0.4, 0.5 mm pads) | 375.35 | 168.34 |
| case7_0402_cavity0p4 | fit | cavity 0.4 mm | 548.26 | (168.34) |
| case7_0402_depth0p05 | fit | F.Cu to In1 0.05 mm | 313.27 | 101.61 |
| case7_0402_depth0p2 | fit | F.Cu to In1 0.2 mm | 485.18 | 282.61 |
| case7_0402_pads0p35 | fit | 0.35 mm pads | 408.77 | 197.05 |
| case7_0402_antipad1p0 | held out | antipad 1.0 mm | 388.77 | (168.34) |
| case7_0402_cavity0p1 | held out | cavity 0.1 mm | 285.88 | (168.34) |
| case7_0402_drill0p3 | held out | drill 0.3 mm, via pad 0.5 mm | 314.62 | 143.32 |
| case7_0402_half_in_pad | held out | vias at ∓0.85 mm: 0.1 mm beyond the pad edge, the via pad overlapping the pad | 555.99 | 290.23 |
| case7_0402_abutting | held out | vias at ∓0.95 mm: the via pad touching the pad edge, a 0.25 mm track joining them | 619.17 | 337.97 |
| via_in_pad_0603 | held out | 0603 (C_0603_1608Metric: 0.9 x 0.95 mm roundrect pads at ∓0.775 mm, ratio 0.25), a via in each pad (0.3 mm drill, 0.6 mm pad), antipad 0.9 mm | 390.47 | 175.26 |
| case7_0402_ramp | held out (I2) | vias at ∓1.0 mm: 0.25 mm beyond the pad edge (r_pad 0.2 < e < r_a 0.325 mm, the strip term's ramp), a 0.25 mm track joining them | 651.48 | 362.98 |
| via_tangent_0603 | held out (I2) | the 0603 above with its vias at ∓1.525 mm: each via pad tangent to its pad (e = r_pad = 0.3 mm), a 0.25 mm track joining them | 694.73 | 383.28 |

The bracketed near values are case 7's own near deck. The fit-set variants and the 1.0 mm antipad, 0.1 mm cavity and
0.3 mm drill decks are the ones Task 20d's study ran as scratch decks: their regenerated bodies are identical and
FastHenry reproduces their values. The arbitration's hole on/off decks (task-20d-cavity-arbitration.md §2) put only
4 pH of case 7's 0402 shortfall on the antipad; the rest stays with the hole filled.

## Path islands and pads on plates (`PATH_CASES`, "path_cases", copper-path plan Tasks 5 and 8b)

Each case draws a part whose current reaches the plane pair through copper the plates do not hold (traces, pours,
pads: the plane model's path islands and bridges, `engine/src/emsolver/pdn/plane/paths.py`), as the whole chain: the
plates, the path copper, its vias, the part's pads, and the loop closed across the cavity by a short at one point of
the plates (case 5's far closure, ruling R20.5: a barrel of 8 plating strips tied to both plates; the plane model's
side is a zero-impedance short of that barrel's radius). The copper is listed in `make_cases.py` (mm): zones
(rectangles on a layer, less the holes on that layer), tracks, rect pads, vias, the shorts. The plane model's harness
builds its board from the same lists (`pdn/plane/validated.path_board`); the generator reads nothing from the engine.
Stack F.Cu | h | In1 | 0.2 | In2 | 0.2 | B.Cu, 35 um copper, h 0.2 mm unless the case says otherwise. "Steer" fills are
the plane model's only: a small GND fill beside the plates that keeps a layer the rail layer's nearest reference
layer, so a pour stays a pour (the plane model pairs a rail fill layer with the nearest layer holding a reference
fill); they carry no current and FastHenry does not draw them.

**The drawing** (`inp_path`):
- Zones as FastHenry non-uniform ground planes (`file=NONE`): the zones themselves when none overlaps another or is
  cut by a hole, else the rectangles of the grid of their edges, two planes sharing an edge tied by point contacts
  every 0.05 mm (`PATH_SEAM_MM`). Cells start at 0.5 mm (`PATH_BASE_MM`) and are halved under every track within
  1 mm of the plane in z (`PATH_REACH_MM`; bands w/2 + d, 3d, 7d, 15d wide, d the dielectric between, cells from
  min(w/4, d/2) doubling band by band) and round every contact (barrels r/2; pads, track ends and entries a quarter of
  their size), decaying away.
- Tracks: one segment each between its ends outside the pads and zones of its net and layer, 35 um thick,
  `nhinc=3 rh=2`, 5-15 filaments across (`rw=2`). An end is tied to a pad's node, to the plane it enters (an
  equipotential strip its width wide along the plane's edge and 4 um deep, `PATH_ENTRY_MM`), or to another track's
  end.
- Pads: one node each (`equiv_rect` over the pad on the planes of its net), as the plane model ties a pad. A pad on no
  zone of its net is a 35 um plane of its own: pads are copper, and the copper under a pad faces it (the plane model's
  R3.13). The first run drew such pads as bare nodes: path_pad_over_own_pour read 601.11 pH there and 517.86 pH as
  copper, path_two_decaps' C1 5447.30 and 5375.87 pH (the other cases' pads lie on zones and did not change beyond
  the entry fix's 0.1-0.4 %).
- Vias and shorts: 8 plating strips (25 um) on the radius drill/2 + plating/2, between the outermost layers whose
  copper of its net touches the barrel, each strip end tied to that copper.
- The port: between the part's rail pad and its GND pad. A regulator's 0R link (no GND pad) is measured against the
  copper under its rail pad on the layer named ("under"; the plane model refers its tie to the plane under it).
- 100 MHz (`FREQ_HZ`); the DC deck at 1 Hz (`PATH_DC_HZ`, skin depth 66 mm). FastHenry runs with `-p seg -c 1000`
  (`PATH_FH_OPTS`: the per-segment preconditioner, whose default takes many minutes to form here, and up to 1000
  GMRES iterations); a solve that stops short of its tolerance fails the case.

**FastHenry's non-uniform planes, two faults worked around.**
- "get_new_x_y: Vector never hits edge of box": a refinement rectangle whose edge lies on a cell edge can make the
  mesher fail. Refinement rectangles' edges are kept 0.07-0.13 um off the cells' edges (`PATH_NUDGE_MM`, `_clip`).
- "No nodes inside equiv_rect": FastHenry clamps an `equiv_rect` to the plane's root cell, but a leaf cell's far edge
  can land an ulp beyond the root's, so a zero-depth rectangle on a plane's high edge finds no node (seen on a plane
  x -17 ... -10 mm). A track's entry is therefore the strip 4 um deep inside the edge, its cells refined to that depth.

**The references** (pH at 100 MHz; the reference column is the JSON; "cells x 1/2" halves every cell and the seam
pitch and adds filaments across the tracks, `inp_path(c, 0.5)`, a one-off study at 2.1-2.9 GB and 3-7 min per case):

| Case | reference | cells x 1/2 |
|---|---|---|
| path_strip_w0.2_h0.1 | 5961.66 | |
| path_strip_w0.2_h0.2 | 8315.50 | |
| path_strip_w0.2_h0.4 | 11025.82 | |
| path_strip_w0.5_h0.1 | 3506.29 | |
| path_strip_w0.5_h0.2 | 5397.17 | 5388.56 (−0.16 %) |
| path_strip_w0.5_h0.4 | 7860.47 | |
| path_strip_w2_h0.1 | 1287.23 | |
| path_strip_w2_h0.2 | 2226.12 | |
| path_strip_w2_h0.4 | 3752.33 | |
| path_l_via | 6974.63 | |
| path_pour_4via | 1480.29 | 1477.97 (−0.16 %) |
| path_pour_4via_dc (R, mΩ at 1 Hz, cells x 1/4) | 1.8981 | (x 1: 1.871, x 1/2: 1.887) |
| path_far_ref | 7521.65 | |
| path_two_decaps: C1, C1-C2, C2 | 5375.87, 2790.11, 2905.44 | 5359.26, 2781.44, 2894.18 (−0.31 ... −0.39 %) |
| path_trace_over_own_gnd | 4497.24 | |
| path_twin_narrow | 6577.09 | |
| path_stacked_parallel | 2348.04 | |
| path_out_and_back | 1267.22 | |
| path_pad_over_own_pour | 517.86 | 511.24 (−1.28 %) |
| path_bridge_split_plane | 3219.20 | (stopped unsolved after 47 min at 6.9 GB) |
| path_both_nets | 2491.87 | |
| path_mixed_gnd_trace | 2119.96 | |
| path_mixed_rail_spokes (known limit) | 474.20 | |
| path_mixed_rail_spokes_far (held out; known limit) | 1093.58 | |
| path_rail_spokes_in_fill (path_mixed_rail_spokes' deck; known limit) | 474.20 | |
| path_rail_spokes_far_in_fill (path_mixed_rail_spokes_far's deck; known limit) | 1093.58 | |
| path_on_plate_gnd_vias (held out) | 536.08 | |
| path_on_plate_via_in_pad (held out) | 433.79 | |
| path_bridge_two_nets | 7546.36 | |
| path_plate_pad_p112 (known limit) | 384.24 | |
| path_plate_pad_p2 (known limit) | 462.39 | |
| path_plate_pad_p3 (known limit) | 588.20 | 610.56 (+3.80 %; path_plate_pad_p3_fine, "local_cases") |
| path_plate_pad_p4 (known limit) | 729.21 | 768.69 (+5.41 %; path_plate_pad_p4_fine, "local_cases") |
| path_plate_pad_p4_via_in2 (held out; known limit) | 522.01 | |

**Mixed ports and the relief form** (copper-path plan Task 8b; rulings R8.2, R8.5-R8.7). A mixed port has vias on one
net and only copper outside the plates on the other (Kria's C46 and C56: a GND pad on a track; J_SOM240_1: rail pads
joined to the F.Cu rail fill by thermal spokes). path_mixed_gnd_trace is the track form: an 0402's VDD via in its pad
into the In2 VDD plate, its GND pad's 0.25 mm F.Cu track (5.3 mm, through R2's GND pad) to two vias into the In1 GND
plate. path_mixed_rail_spokes is the relief form: a decap's GND pad with two vias into In1 under the F.Cu VDD plate, its
VDD pad 0.12 mm inside a hole of that plate joined to it by four 0.3 mm spokes. The held-out cases were written and
solved before any fix they test was scored, and "(held out)" ends their description: path_mixed_rail_spokes_far (the
spokes case with its GND vias 2 mm along a track beyond the GND pad, in a 0.12 mm clearance of the plate),
path_on_plate_gnd_vias (an 0402-like decap whose VDD pad lies in the F.Cu VDD plate, no relief, its GND pad in a
clearance of it with two vias beside it into In1) and path_on_plate_via_in_pad (the same with the two GND vias inside
the GND pad, 0.26 mm apart: a first deck with them 0.24 mm apart read 435.04 pH, but the plane model refuses
overlapping barrels). path_rail_spokes_in_fill and path_rail_spokes_far_in_fill are the two spokes cases with the
spokes in the F.Cu VDD plate's fill instead of tracks, as KiCad stores a thermal relief (`same_deck` in
`make_cases.py`): the same copper, so their decks are the base cases' but for the title line and their references
are the base cases' (`--run` skips them). The four relief-form cases are known limits of the plane model (2D -31.41,
-30.11, -30.72 and -31.22 %: `validation/test_path_cases.py`); the plane run flags a port in that form and its rail is
not signed off.

**The plate-pad form** (known limit; `PATH_PLATE_PAD`). path_plate_pad_p112, _p2, _p3 and _p4: a decap on the F.Cu VDD
plate over the In1 GND plate (20 x 10 mm, the far short at (5, 0)), its 1 x 1 mm VDD pad lying in the plate (no hole,
no relief, no via) with its centre 1.12, 2, 3 and 4 mm left of its 1 x 1 mm GND pad at (-1, 0), which sits in a
0.12 mm clearance of the plate with two vias (drill 0.2, pad 0.4) at (-1, +-0.25) into In1. FastHenry's L grows with
the pitch (the plate copper between the rail pad and where the return enters the planes); the plane model's chain with
no body strip has no term for it and reads 327.4 pH at every pitch, -14.78, -29.18, -44.33 and -55.10 %
(`validation/test_path_cases.py`). With the two-pad body strip kept (a two-pad part carries it in every run) it reads
511.8, 656.6, 821.2 and 985.7 pH, +33 to +42 % above FastHenry: a part with more than two pads carries no strip and
reads low. A via in the pad does not clear it: path_plate_pad_p4_via_in2 (held out; `PATH_PLATE_PAD_VIA`) is p4 with a
VDD plate on In2, a via (drill 0.2, pad 0.4) in the VDD pad into it through a 0.6 mm square clearance of the In1
plate, and a second one at (5, 1), beside the far short: FastHenry 522.01 pH against the chain's 293.9, -43.7 % (with
the body strip kept 952.2 pH, +82 %), a known limit of the form, and the plane run flags a pad on its plate whatever
its vias. The thermal spokes are not what the relief form misses: path_mixed_rail_spokes with its relief removed (its
VDD pad solid in the plate) is path_plate_pad_p2, 462.39 pH against the relief's 474.20.

The cells x 1/2 deck of path_pad_over_own_pour stops FastHenry at "Contact equiv point not in plane!" (the pad
plane's `equiv_rect` centre lands on a cell edge there); the value above is that deck with the centre moved 0.13 um
off it and the rectangle widened to match. The reference deck is not affected.

**Slope and ends** (a one-off study, not in the JSON: the strip cases with a 10 mm trace, the rest unchanged): the
trace's L' is the difference between 20 and 10 mm, the ends (pad, entry, plate) what is left.

| Strip | 10 mm (pH) | 20 mm (pH) | L' (pH/mm) | Hammerstad L' (pH/mm) | ends (pH) |
|---|---|---|---|---|---|
| w 0.5, h 0.2 | 2840.57 | 5397.17 | 255.66 | 261.35 | 284.0 |
| w 0.2, h 0.4 | 5753.07 | 11025.82 | 527.28 | 556.07 | 480.3 |
| w 2, h 0.1 | 713.05 | 1287.23 | 57.42 | 53.62 | 138.9 |


## Local field-solve decks (`LOCAL_CASES`, "local_cases", plate-field-solve plan Task 2)

The references of the local field solve (`engine/src/emsolver/pdn/plane/local/`, design
`docs/superpowers/specs/2026-12-23-plate-field-solve-design.md`). Three groups, in this order:
- **Body decks** (`LOCAL_BODY`, `<case>_body`): path_plate_pad_p4_via_in2, _p112, _p2, _p3, _p4 and
  path_mixed_rail_spokes again, their copper the base case's line for line (`"body": "C1"` is the only new key), with
  C1's body strip drawn.
- **Held out** (`LOCAL_HELD_OUT`, "(held out)" in each description): path_plate_pad_p2's copper with the F.Cu/In1
  cavity 0.1 and 0.4 mm thick (`local_p2_gap0p1`, `local_p2_gap0p4`), its plate-pad copper at a 6 mm pitch
  (`local_p6`), each also with its body (`_body`); an 0402 on a four-spoke relief with its body
  (`local_0402_relief_body`); and three windows of whole synthetic boards (`validation/local_boards.py`): a 16-pin
  QFN-like part with its GND exposed pad on an F.Cu GND plate over an In1 VDD plate, its four corner GND pins joined
  solid to that plate (`local_qfn16_ep`), a 1 x 3
  through-hole header on four layers (`local_th_connector`), a three-pad part with a via in its VDD pad into an In2
  VDD plate (`local_three_pad_via_in2`). They were committed before any of them was run, and nothing is chosen on
  them.
- **Kria** (`LOCAL_KRIA`): the windows of two Kria K26 devboard ports on SOM_5V0, C115 (a two-pad decap on its plate
  reached through a path island, with its body) and J_SOM240_1 (its relief pins, no body), as the plane run finds the
  ports (`find_ports`, `run._paths`).
- **Fine** (`LOCAL_FINE`, `<case>_fine`; plate-field-solve plan Task 4 Step 8, design §8.2): the family decks the
  field solver missed by more than 5 % (`validation/test_local_cases.py`), drawn again at `fh_scale` 0.5 (every cell
  and the seam pitch halved, filaments added across the tracks: the "cells x 1/2" study's drawing; every pad, track
  entry and port contact, every segment's cross-section and every barrel node as in the base deck:
  `test_fine_path_decks_change_the_mesh_alone`): the decks' own convergence. path_mixed_rail_spokes, _far, path_plate_pad_p3, _p4, _p4_via_in2; the two fill decks are drawn as
  their spokes decks' (`same_deck`). Where FastHenry moves by more than 2 %, the finer value is the case's reference.

| Deck | Kind | Held out | Copper (plates) | FastHenry planes | Lattice nodes | Segments | Filaments | RAM (estimate) |
|---|---|---|---|---|---|---|---|---|
| path_plate_pad_p4_via_in2_body | path | no | F.Cu VDD, In1 GND, In2 VDD | 13 | (non-uniform) | | | about 5 GB, as the base |
| path_plate_pad_p112_body, _p2_body, _p3_body, _p4_body | path | no | F.Cu VDD, In1 GND | 6 | (non-uniform) | | | <= 3.5 GB |
| path_mixed_rail_spokes_body | path | no | F.Cu VDD, In1 GND | 8 | (non-uniform) | | | <= 3.5 GB |
| local_p2_gap0p1, local_p2_gap0p4, local_p6 and their _body | path | yes | F.Cu VDD, In1 GND | 6 | (non-uniform) | | | <= 3.5 GB |
| local_0402_relief_body | path | yes | F.Cu VDD, In1 GND | 8 | (non-uniform) | | | <= 3.5 GB |
| local_qfn16_ep | window | yes | F.Cu VDD and GND, In1 VDD | 4 | 45892 | 90872 | 272568 | about 3.5 GB |
| local_th_connector | window | yes | F.Cu, In1, In2, B.Cu, VDD and GND | 11 | 51176 | 100904 | 302552 | about 4 GB |
| local_three_pad_via_in2 | window | yes | F.Cu VDD and GND, In1 GND, In2 VDD | 4 | 71024 | 140944 | 422752 | about 5.5 GB |
| local_kria_c115 | window | no | F.Cu SOM_5V0 and GND, In1 GND | 34 | 155363 | 307737 | 922543 | about 12 GB |
| local_kria_j_som240_1 | window | no | F.Cu SOM_5V0 and GND, In1 GND | 18 | 45765 | 89969 | 269075 | about 3.5 GB |

The window counts are `window_counts(case)`. The RAM column of the window decks scales the BGA decks' 6.3 GB at about
482,000 filaments (13 kB a filament) and is not a measurement: Task 2 Step 9 measures local_kria_c115 under
`/usr/bin/time -v` and scales its peak by segment count. A deck estimated above 12 GB is not run.

**The body strip** (`_body`, `body_lines`; design §2 and §5, the project convention, as the measured decks drew it):
a strip as wide as the narrower pad across the pad-to-pad axis (1 mm for the 1 x 1 mm pads, 0.64 mm for the 0402,
the JSON's `w` in a window), one copper thickness thick (`nhinc=3 rh=2 rw=2 nwinc=7`), from the rail pad's centre to
the return pad's centre, insulated from the copper under it, joined to the two pad nodes at its ends (`.equiv`), the
port across a cut at its middle (`.external NcutR NcutG <ref>`). It lies at pad level on the mounting copper's outer
face, its centre half a copper thickness off that face: on top of F.Cu (z = 0.0525 mm in the path decks), below B.Cu
for a part mounted on B.Cu. A body deck is its base deck with the base's `.external` line replaced by these ten lines
(and its own title line); `validation/test_local_decks.py` checks it.

**The window writer** (`inp_window`, `_Raster`, `window_doc`). A window case names its JSON file
(`windows/<case>.json`, schema 1, written by `validation/make_local_windows.py` from the engine's
`pdn/plane/local/window.window_json`) and its sha256; the writer refuses any other file. make_cases.py reads only the
JSON, nothing from the engine.
- Copper: each (layer, net) of the JSON rasterised on a uniform lattice of 0.05 mm (`LATTICE_MM`, the field solver's
  default grid; the phys decks' U3 pitch) anchored at 0, as `_Lattice` does it (node centres at (k + 1/2) p, a node
  kept where at least half its cell is copper), as thick as its layer's copper (the JSON's `t_mm`) at the layer's
  mid-plane, adjacent kept nodes joined
  (`nhinc=3 rh=2`). One FastHenry plane per 4-connected group of two or more kept nodes, the rest of its index box as
  merged `hole rect`s (a group one node wide gets a row or column of holes beside it).
- Vias and plated holes: a barrel of 8 plating strips (`_barrel`) between each pair of successive layers of its span
  where its net's copper meets the barrel (drill/2 + 25 um), each strip tied at each end, at its own place, to the
  kept node of that copper nearest it, as `inp_path` ties each strip to the plate under it (within `TIE_REACH_P`, 2
  pitches; the farthest tie of the five decks is 0.70 pitch at 0.05 mm, 0.93 at 0.025 mm); a via whose net's copper
  it meets on fewer than two layers of the window carries no current and is left out (a comment line says so).
- The closure: each of the window's shorts a barrel between its cavity's two plates, tied alike.
- Pads: each pad an equipotential contact on its layer (every kept node under it at one node `Npad<k>`).
- The port: the part's plus pads tied together and its minus pads tied together, on its mounting layer (a plated
  hole's pad on another layer is copper its barrel joins, not the port), or across the body's cut where the JSON has
  a body; its layer must be the window's first (the body above it) or its last (below it). 100 MHz, under
  `WINDOW_FH_OPTS` (`-p off -c 1500`, no preconditioner: "The window decks' options" below).
- Refused: a deck whose conductors (its planes, segments and `.equiv` lines) do not join the port's two terminals, an
  open circuit (`open_ports`; `test_window_decks_are_closed` runs it on the committed decks).
- Node names differ case-insensitively (FastHenry folds case; `test_node_names_differ_case_insensitively`) and every
  line is under FastHenry's 1000 characters.

**Regenerate.**

```sh
python3 validation/make_local_windows.py   # the five window JSONs (about 20 s; needs the engine and examples/kria-k26)
# then put their sha256s (printed) into the window cases of make_cases.py
python3 tools/fasthenry/make_cases.py --only path_plate_pad_p4_via_in2_body path_plate_pad_p112_body \
    path_plate_pad_p2_body path_plate_pad_p3_body path_plate_pad_p4_body path_mixed_rail_spokes_body \
    local_p2_gap0p1 local_p2_gap0p4 local_p6 local_p2_gap0p1_body local_p2_gap0p4_body local_p6_body \
    local_0402_relief_body local_qfn16_ep local_th_connector local_three_pad_via_in2 local_kria_c115 \
    local_kria_j_som240_1   # the inputs only (no --run)
```

**The window decks' options** (`WINDOW_FH_OPTS`, `fh_opts`; plate-field-solve Task 2b, ruling R2b.2). Under
FastHenry's default options local_kria_j_som240_1 exited 1 after 472 s at a 2.9 GB peak, far under its 11.5 GB limit:
"Error on factor: 3", its sparse preconditioner singular. The Kria windows' mesh basis holds duplicate meshes:
FastHenry draws some plane cells beside a notch of holes twice, once as a cell and once as a tree mesh (`-d m` on the
0.1 mm form of the deck, `inp_window(case, 2)`: 8 identical and 2 opposite pairs, each a 4-filament cell;
local_kria_c115's 0.1 mm form: 7 and 1). Two equal rows make every sparse preconditioner singular. The default cube
one failed to factor at 0.05 and 0.1 mm (and on c115's 0.1 mm form), `-p seg` at 0.05 mm, `-p diag` at 0.1 mm.
On the 0.1 mm form `-p loc` had not converged
after 700 iterations, where no preconditioner (`-p off`) took 456. The system is consistent (the duplicate rows are
equal equations), so unpreconditioned GMRES solves it. The cap of 1500 iterations bounds the Krylov space FastHenry
reserves when GMRES starts: 1501 vectors of the mesh count, 5.4 GB at local_kria_j_som240_1's 225,957 meshes.
local_qfn16_ep, local_th_connector and local_three_pad_via_in2 ran under the defaults before this change. They
converged, their entries say so, and they were not rerun.

`make_local_windows.py` writes every coordinate and length rounded to 1e-6 mm. `test_window_jsons_are_the_engines`
(`validation/test_local_decks.py`) checks the committed JSONs are what the engine writes now, parsed: structure, keys,
strings and counts exact, numbers within 1e-6 mm (a shapely or GEOS build may move the last digits), and the committed
bytes against the case's sha256. The JSONs are `-text` in the repository's `.gitattributes`, so a Windows checkout
keeps them LF and their sha256.

**The runs** as planned before ruling R4.17 (batches back to back, `--only` runs in definition order). What ran is
under "Recorded" and "Recorded windows" below; the rest was superseded:

```sh
# A, body: about 60 min (the three-plate deck about 50 min, about 5 GB)
python3 tools/fasthenry/make_cases.py --run --only path_plate_pad_p4_via_in2_body path_plate_pad_p112_body \
    path_plate_pad_p2_body path_plate_pad_p3_body path_plate_pad_p4_body path_mixed_rail_spokes_body \
    --jobs 2 > out/fasthenry/local_a.log 2>&1
# B, held-out path decks: about 30 min, <= 3.5 GB each
python3 tools/fasthenry/make_cases.py --run --only local_p2_gap0p1 local_p2_gap0p4 local_p6 local_p2_gap0p1_body \
    local_p2_gap0p4_body local_p6_body local_0402_relief_body --jobs 2 > out/fasthenry/local_b.log 2>&1
# C, windows: the largest alone first, as the memory probe, then the rest (two at a time where the estimates
# sum to <= 13 GB)
/usr/bin/time -v python3 tools/fasthenry/make_cases.py --run --only local_kria_c115 > out/fasthenry/local_c115.log 2>&1
python3 tools/fasthenry/make_cases.py --run --only local_qfn16_ep local_th_connector local_three_pad_via_in2 \
    local_kria_j_som240_1 --jobs 2 > out/fasthenry/local_c.log 2>&1
# D, the fine decks (Task 4 Step 8): the "cells x 1/2" study took 2.1-2.9 GB and 3-7 min a deck; the three-plate deck
# is about twice the others' input. The fill decks need no run of their own (same_deck).
python3 tools/fasthenry/make_cases.py --run --only path_mixed_rail_spokes_fine path_mixed_rail_spokes_far_fine \
    path_plate_pad_p3_fine path_plate_pad_p4_fine path_plate_pad_p4_via_in2_fine path_rail_spokes_in_fill_fine \
    path_rail_spokes_far_in_fill_fine > out/fasthenry/local_d.log 2>&1
```

**Recorded** (pH at 100 MHz, the JSON's "local_cases"; `-p seg -c 1000`, as every path deck):

| Deck | FastHenry | Against |
|---|---|---|
| path_plate_pad_p112_body | 388.65 | the §2 throwaway deck (FastHenry's default options) 388.65: -0.001 % |
| path_plate_pad_p3_fine | 610.56 | path_plate_pad_p3 588.20: +3.80 % |
| path_plate_pad_p4_fine | 768.69 | path_plate_pad_p4 729.21: +5.41 % |

**Recorded windows** (pH at 100 MHz, the JSON's "local_cases"; plate-field-solve Task 2b, ruling R2b.2). Each ran
alone, under `ulimit -v 11500000` unless its row says otherwise. Times are on 4 cores; the peak is resident memory:

| Deck | FastHenry | Options | Seconds | Peak MB |
|---|---|---|---|---|
| local_qfn16_ep | 347.42 | FastHenry's defaults | 716 | 3,400 |
| local_th_connector | 532.42 | FastHenry's defaults | 811 | 4,745 |
| local_three_pad_via_in2 | 848.74 | FastHenry's defaults | 1,627 | 6,842 |
| local_kria_j_som240_1 | 110.01 | `WINDOW_FH_OPTS` (`-p off -c 1500`) | 4,751 | 5,849 |
| local_kria_c115 | not recorded | `WINDOW_FH_OPTS`, under `ulimit -v 14000000` | 153 (exit 1) | 8,433 |

local_kria_c115 has 922,543 filaments and 794,947 meshes after its holes. FastHenry's setup took 8.6 GB, and GMRES then
could not reserve its Krylov space: "MattAlloc: Couldn't get space", 1501 vectors of 12.7 MB, 19.1 GB. A cap that fits
in 14 GB (about 400 iterations) is under the 456 that local_kria_j_som240_1's coarser 0.1 mm form needed. Its mesh
basis holds duplicate meshes too, and its 0.1 mm form failed under the defaults as local_kria_j_som240_1 did ("Error
on factor: 3" after 565 s). It stays in `PENDING`; the two-pad correction, whose required cases include it, fails closed
(`correct.REQUIRED_CASES`, ruling R2b.2).

**Superseded** (`SUPERSEDED`, ruling R4.17, plate-field-solve Task 2b). Solver studies 1 and 2 showed the family drawing (seamed pieces, contact refinement) reads 4 to 36 % low wherever a pad lies on its plate, and creeps up only slowly on refinement, while conforming decks and the field solver agree. So the decks below are replaced, before any run, by conforming decks of the same physics (`solver_study.py`, "Conforming references of the local gate" below) and are never run; their definitions and inputs stay as committed, and the drift test still checks them:
- LOCAL_BODY's family decks but the recorded path_plate_pad_p112_body: path_plate_pad_p4_via_in2_body, _p2_body, _p3_body, _p4_body, path_mixed_rail_spokes_body;
- LOCAL_HELD_OUT's path decks: local_p2_gap0p1, local_p2_gap0p4, local_p6, their _body forms, local_0402_relief_body;
- LOCAL_FINE's unrun decks (path_mixed_rail_spokes_fine, _far_fine, path_plate_pad_p4_via_in2_fine and the two fill decks' _fine) and pair_5_fine: a family deck's fine form cannot settle its reference.

`PENDING` now holds local_kria_c115 alone ("Recorded windows" above).

Until a deck's solve is recorded its name is in `PENDING` (make_cases.py): the drift test checks its committed input
but expects no JSON entry. Recording a batch: no `FAILED` in its log; take its names out of `PENDING`; run
`python3 -m pytest -q validation/test_plane_mount.py -k drift validation/test_local_decks.py`; commit only
mount_l_cases.json, make_cases.py and this README's rows.

## Solver study 1: the field solver against FastHenry on a pad far along its plate (`solver_study.py`, ruling R4.8)

The local field solver (`engine/src/emsolver/pdn/plane/local/`, `field_l`) read above the plate-pad family decks,
more so the farther the port's two pads lie apart along the plate (path_plate_pad_p3 +14.8 %, _p4 +24.7 %,
_p4_via_in2 +59.0 %), and path_plate_pad_p4_fine moved FastHenry by +5.4 %, so the reference itself was unsettled.
The study draws two cases identically for both solvers, solves each at three levels with each solver, and
extrapolates each solver's levels. Its decision rule was fixed before any run: the two extrapolations within 5 % on
both cases means the field solver is right on this physics and the family decks' references are what is off; more
than 5 % on either case means blocked.

**The geometry** (`STUDY_CASES`, mm, the study frame: the deck frame shifted by (+7.5, +2.5)). Stack and copper as
path_plate_pad_p4: F.Cu VDD plate over the In1 GND plane, 35 um copper, mid-planes at z 0.0175 and -0.2175 (0.235 mm
apart), In2 at -0.4525; sigma 5.8e7 S/m, 100 MHz. Every copper edge lies on a 0.2 mm lattice anchored at the board's
corner, and every via and short centre at one of its vertices, so each level refines the one before exactly.

| | study_p4 | study_p4_via_in2 (adds) | the family decks |
|---|---|---|---|
| Board, each plate whole | 14 x 5 | | 20 x 10 |
| C1's VDD pad (in the F.Cu plate) | 1 x 1 at (2.5, 2.5) | | (-5, 0) |
| C1's GND pad (F.Cu GND island) | 1 x 1 at (6.5, 2.5), 4 mm on | | (-1, 0) |
| Its clearance in the F.Cu plate | 0.2 all round (5.8-7.2 x 1.8-3.2) | | 0.12 |
| GND vias, F.Cu to In1 (drill 0.2) | (6.4, 2.2), (6.4, 2.8) | | (-1, -0.25), (-1, 0.25) |
| The far short, F.Cu VDD to In1 GND (drill 0.3) | (12.6, 2.6), 6.1 mm beyond the GND pad | | (5, 0), 6 mm |
| In2 VDD plane | | 14 x 5 | 20 x 10 |
| VDD vias, F.Cu to In2 (drill 0.2) | | (2.4, 2.6) in C1's VDD pad, (12.6, 3.6) beside the short | (-5, 0), (5, 1) |
| Their In1 clearances | | 0.8 squares | 0.6 |
| The port | open gap across the two pads | | |

study_p4_via_in2 keeps path_plate_pad_p4_via_in2's second VDD via, beside the short: without it the In2 plate is a
dead end that carries no loop current.

**The decks** (`tools/fasthenry/study/<name>.inp`, written by `python3 tools/fasthenry/solver_study.py`):
- Conforming, `<case>_c0p2`, `_c0p1`, `_c0p05` (the lattice pitch 0.2, 0.1, 0.05 mm): each (layer, net) of copper one
  uniform FastHenry plane, nodes at the cell centres (`_Raster`), the clearances as holes, `nhinc=3 rh=2`; each pad
  one `.equiv` over its nodes; each via and the short a barrel of 8 plating strips (`_barrel`) tied at each end to
  the nearest node of its copper. FastHenry's defaults and `-c 300`. This is the field solver's grid and network link
  for link (`validation/test_solver_study.py` checks cells, pad cells, strip ends and filament count at every level):
  FastHenry counts the same filaments before its multipole refinement, which then splits a few barrel strips across
  its cubes (20,238 drawn, 20,262 after at 0.2 mm).
- Deck style, `<case>_deck1`, `_deck0p5`: `inp_path` on the same case at `fh_scale` 1 and 0.5 (the family decks'
  seamed pieces, 0.5 mm base cells and contact refinement), `PATH_FH_OPTS`.
- The field solver (`validation/solver_study.py <case> <g>`): the board built as `validation/test_local_cases.py`
  builds a deck's (`path_board`, `whole_board`, the far short), solved by `peec.field_solve` at g 0.1, 0.05 and
  0.025 mm.

**Running it.** One process a deck or level, each recorded under a lock into `solver_study.json` (never
mount_l_cases.json); a run that dies is run again. FastHenry runs in `out/fasthenry/study/<deck>/` under
`ulimit -v 11500000`, one at a time; nothing of its output is committed.

```sh
python3 tools/fasthenry/solver_study.py                         # the decks (and their sizes)
(ulimit -v 11500000; python3 tools/fasthenry/solver_study.py --run study_p4_c0p05 --budget-gb 6.5)
python3 validation/solver_study.py study_p4 0.025 --budget-gb 3.5
python3 tools/fasthenry/solver_study.py --status                # the tables below and the verdict
```

`--run` refuses a deck whose estimate (its filaments at the largest per-filament peak of its case's coarser levels,
x 1.25) passes the budget or the memory free, and stops one whose resident memory passes the budget (recorded under
"stopped"). FastHenry's GMRES reserves its whole Krylov space at the start (iteration cap + 1 vectors of the mesh
count, 16 bytes each): at `-c 1000` that is 6.6 GB on study_p4_via_in2_c0p05 (412,460 meshes), which passed the
11.5 GB address-space limit before the first iteration, hence `-c 300` for the conforming decks (they converge in 37 to
92 iterations).

**The runs** (L in pH; peak resident MB; seconds on 4 cores, other runs alongside; FastHenry's filaments after its
multipole refinement, the field solver's cells and filaments):

| Run | Level | Cells / filaments | Iterations | Seconds | Peak MB | L (pH) |
|---|---|---|---|---|---|---|
| FastHenry conforming, study_p4 | 0.2 mm | 20,262 filaments | 37 | 7 | 169 | 1170.84 |
| FastHenry conforming, study_p4 | 0.1 mm | 82,236 filaments | 51 | 58 | 874 | 1125.98 |
| FastHenry conforming, study_p4 | 0.05 mm | 331,320 filaments | 71 | 627 | 3,400 | 1103.20 |
| FastHenry conforming, study_p4_via_in2 | 0.2 mm | 30,301 filaments | 39 | 22 | 355 | 1018.66 |
| FastHenry conforming, study_p4_via_in2 | 0.1 mm | 122,930 filaments | 57 | 143 | 1,677 | 978.94 |
| FastHenry conforming, study_p4_via_in2 | 0.05 mm | 495,172 filaments | 92 | 1217 | 6,000 | 960.37 |
| FastHenry deck style, study_p4 | fh_scale 1 | 64,896 filaments | 45 | 43 | 784 | 923.72 |
| FastHenry deck style, study_p4 | fh_scale 0.5 | 138,603 filaments | 54 | 102 | 1,641 | 951.07 |
| FastHenry deck style, study_p4_via_in2 | fh_scale 1 | 163,723 filaments | 65 | 189 | 1,684 | 644.64 |
| FastHenry deck style, study_p4_via_in2 | fh_scale 0.5 | 330,749 filaments | 456 | 2328 | 5,607 | 647.93 |
| field, study_p4 | 0.1 mm | 13,904 cells (82,164 filaments) | 46 | 26 | 208 | 1129.51 |
| field, study_p4 | 0.05 mm | 55,616 cells (331,152 filaments) | 57 | 170 | 519 | 1107.37 |
| field, study_p4 | 0.025 mm | 222,464 cells (1,329,672 filaments) | 89 | 1038 | 1,822 | 1099.09 |
| field, study_p4_via_in2 | 0.1 mm | 20,776 cells (122,746 filaments) | 52 | 64 | 298 | 980.79 |
| field, study_p4_via_in2 | 0.05 mm | 83,104 cells (494,764 filaments) | 71 | 476 | 875 | 963.19 |
| field, study_p4_via_in2 | 0.025 mm | 332,416 cells (1,986,736 filaments) | 130 | 1904 | 3,451 | 956.86 |

At the same grid the field solver reads +0.31 % (0.1 mm) and +0.38 % (0.05 mm) over FastHenry's conforming deck on
study_p4, +0.19 % and +0.29 % on study_p4_via_in2.

**FastHenry's own settings**, checked on study_p4_c0p2 and study_p4_via_in2_c0p1 (`--extra-opts`, "fasthenry_checks"):
GMRES tolerance 1e-5 for 1e-3: no change; multipole order 3 and 4 for 2: +0.05 % and +0.07 %; the per-segment,
diagonal and local-inversion preconditioners for the default: within 2e-6.

**The extrapolation** (Richardson on the three levels, the observed order p = log2((L1 - L2) / (L2 - L3)), value
L3 + (L3 - L2) / (2^p - 1)):

| Case | Solver | Levels (pH) | Order p | Extrapolated (pH) |
|---|---|---|---|---|
| study_p4 | FastHenry conforming, 0.2 / 0.1 / 0.05 mm | 1170.84, 1125.98, 1103.20 | 0.978 | 1079.70 |
| study_p4 | field, 0.1 / 0.05 / 0.025 mm | 1129.51, 1107.37, 1099.09 | 1.421 | 1094.16 (+1.34 %) |
| study_p4_via_in2 | FastHenry conforming, 0.2 / 0.1 / 0.05 mm | 1018.66, 978.94, 960.37 | 1.098 | 944.09 |
| study_p4_via_in2 | field, 0.1 / 0.05 / 0.025 mm | 980.79, 963.19, 956.86 | 1.476 | 953.31 (+0.98 %) |

Both orders are inside 0.3 to 3. With each solver at the other's order the four values stay within 1.4 % of each
other.

**The deck style on the same geometry** (informative, outside the rule), against the extrapolations:

| Case | fh_scale | L (pH) | Against FastHenry's extrapolation | Against the field solver's |
|---|---|---|---|---|
| study_p4 | 1 | 923.72 | -14.45 % | -15.58 % |
| study_p4 | 0.5 | 951.07 (+2.96 %) | -11.91 % | -13.08 % |
| study_p4_via_in2 | 1 | 644.64 | -31.72 % | -32.38 % |
| study_p4_via_in2 | 0.5 | 647.93 (+0.51 %) | -31.37 % | -32.03 % |

The deck style converges from below, slowly; the conforming solves from above. Only the deck-style logs carry
FastHenry's warnings ("Mesh ... contains the same filament multiple times", and at fh_scale 0.5 "Filaments meeting at
a point, case 4": non-orthogonal overlapping segments); the conforming decks carry none.

**The family decks against the study's trend.** Each family deck's field-solver values on its own board
(task-4-report R7 and R8: g 0.1 and 0.05 mm) extrapolated at the study's observed field order for its case (p3: its
0.05 mm value times study_p4's ratio of extrapolation to 0.05 mm level, 0.98807, as it has no 0.1 mm level), and the
family's FastHenry values against that:

| Family deck | Field g 0.1 / 0.05 mm | Trend | Base (fh_scale 1) | Fine (fh_scale 0.5) |
|---|---|---|---|---|
| path_plate_pad_p3 | - / 675.35 | 667.30 | 588.20 (-11.85 %) | 610.56 (-8.50 %) |
| path_plate_pad_p4 | 929.97 / 909.58 | 897.42 | 729.21 (-18.74 %) | 768.69 (-14.34 %) |
| path_plate_pad_p4_via_in2 | 847.29 / 830.09 | 820.44 | 522.01 (-36.37 %) | (not run) |

The study's own deck-style offsets (above) have the same sign and about the same size: the family references read low
because of their drawing, and their fine decks' +3.8 % and +5.4 % moves are that drawing's slow convergence.

**Verdict under the rule: agree: the extrapolations differ by +1.34 % (study_p4) and +0.98 % (study_p4_via_in2), inside 5 % on both. On this physics the field solver is right, and the family decks' references (base and fine) are what is off, by the amounts above.**

## Solver study 2: the relief and the two-net bridge (`solver_study.py`, ruling R4.13)

After Task 4's fix rounds the field solver met 5 % against every buildable family deck but path_mixed_rail_spokes
(with path_rail_spokes_in_fill, the same deck: +6.32 %, 504.17 against 474.20 pH) and path_bridge_two_nets (+5.50 %,
7961.57 against 7546.36 pH), both with a pad on its plate and no fine deck. Study 2 repeats study 1's method on their
physics: two cases drawn identically for both solvers, three levels each, each solver extrapolated. Its rule was
fixed before any run: the two extrapolations within 5 % on a case means that case's family row is reference-limited;
more than 5 % on either case means blocked.

**The geometry** (`STUDY_CASES`, mm, the board's lower-left corner at 0, every copper edge on the 0.2 mm lattice and
every via and short centre at one of its vertices; the stacks, copper, sigma and frequency the decks'; what was
rounded is in the JSON's `geometry.rounded`):

| | study_spokes | path_mixed_rail_spokes |
|---|---|---|
| Board, F.Cu VDD plate over In1 GND, each whole | 12 x 5 (the deck frame shifted by (+5.5, +2.5)) | 20 x 10 |
| C1's VDD pad, in a relief of the plate (port +) | 1 x 1 at (2.5, 2.5) | (-3, 0) |
| The relief | a square ring 0.2 wide (hole 1.8-3.2 x 1.8-3.2) | 0.12 |
| Its four spokes, on the pad's axes | 0.2 wide, from 0.1 inside the pad to 0.1 into the plate | 0.3 wide; 0.1 and 0.13 |
| C1's GND pad (port -), in a clearance | 1 x 1 at (4.5, 2.5), 2 mm on; clearance 0.2 | (-1, 0); 0.12 |
| GND vias, F.Cu to In1, drill 0.2 / pad 0.4 | (4.4, 2.2), (4.4, 2.8) | (-1, -0.25), (-1, 0.25) |
| The far short, F.Cu VDD to In1 GND, drill 0.3 | (10.6, 2.6): 6.1 beyond the GND pad | (5, 0): 6 |

The deck's spokes, 0.3 mm, are 1.5 cells of the lattice: a spoke centred on a 1 mm pad there is an odd number of
0.2 mm cells wide, so 0.2 mm keeps each on its pad's axis.

| | study_bridge | path_bridge_two_nets |
|---|---|---|
| Plate A (C1's), F.Cu VDD and In1 GND alike | x 0-3.6, y 0-7.2 | F.Cu -16..-10, In1 -17..-10, \|y\| <= 4 |
| The gap, both layers | 3.6-9.6 (6 mm) | -10..0 (10 mm) |
| Plate B (the short's), F.Cu VDD and In1 GND alike | x 9.6-14 | F.Cu 0..6, In1 0..7 |
| B.Cu GND, under everything | 0-14 x 0-7.2 | -17..7, \|y\| <= 4 |
| The VDD trace (F.Cu) and the GND trace (In1), 1 wide | y 1.1 and 6.1, x 2.6 to 10.6 (1 mm into each plate) | y -2.5 and 2.5 |
| C1's VDD pad, on plate A (port +) | 0.4 x 0.4 at (1.2, 3.6) | 0.5 x 0.5 at (-13.5, 0) |
| C1's GND pad (port -), in a clearance of plate A | 0.4 x 0.4 at (2.2, 3.6); clearance 0.2 | (-12.5, 0); 0.1 |
| GND via in the GND pad, F.Cu to In1, drill 0.2 / pad 0.4 | (2.2, 3.6) | (-12.5, 0) |
| GND via In1 to B.Cu (B.Cu's one join), drill 0.3 / pad 0.6 | (13.4, 0.6) | (6.5, -3.5) |
| The far short, F.Cu VDD to In1 GND, drill 0.3 | (13, 3.6): 3.4 into plate B | (3.5, 0): 3.5 |

As in the deck, B.Cu is joined to In1's piece B by one via alone, so it carries no current between the pieces, only
the eddy currents the loop induces in it.

**The decks and runs**: as study 1 (conforming `<case>_c0p2`, `_c0p1`, `_c0p05` at `-c 300`; deck style `_deck1`,
`_deck0p5`; the field solver at 0.1, 0.05 and 0.025 mm). `validation/test_solver_study.py` checks, on these cases too,
that each conforming deck is the field solver's grid link for link at every level, that every vertex of the copper
drawn (the tracks' round ends and the via pads included) lies on the lattice, and that the relief is a square ring cut
by four one-cell spokes. The coarsest level of every solve ran first, then the middle, then the finest, one process
each, one FastHenry deck at a time under `ulimit -v 11500000` (11:13 to 12:25Z on 2026-12-24, the field solver as of
30992da):

```sh
(ulimit -v 11500000; python3 tools/fasthenry/solver_study.py --run study_bridge_c0p05 --budget-gb 11)
python3 validation/solver_study.py study_bridge 0.025 --budget-gb 6
```

| Run | Level | Cells / filaments | Iterations | Seconds | Peak MB | L (pH) |
|---|---|---|---|---|---|---|
| FastHenry conforming, study_spokes | 0.2 mm | 17,106 filaments | 26 | 7 | 190 | 702.49 |
| FastHenry conforming, study_spokes | 0.1 mm | 69,684 filaments | 37 | 41 | 841 | 668.56 |
| FastHenry conforming, study_spokes | 0.05 mm | 281,256 filaments | 53 | 449 | 3,820 | 650.03 |
| FastHenry deck style, study_spokes | fh_scale 1 | 71,589 filaments | 62 | 81 | 855 | 599.28 |
| FastHenry deck style, study_spokes | fh_scale 0.5 | 175,749 filaments | 410 | 1047 | 2,785 | 604.98 |
| FastHenry conforming, study_bridge | 0.2 mm | 33,016 filaments | 36 | 16 | 353 | 5789.40 |
| FastHenry conforming, study_bridge | 0.1 mm | 134,288 filaments | 47 | 116 | 1,432 | 5669.05 |
| FastHenry conforming, study_bridge | 0.05 mm | 541,600 filaments | 85 | 1157 | 5,510 | 5616.96 |
| FastHenry deck style, study_bridge | fh_scale 1 | 44,741 filaments | 218 | 344 | 2,019 | 5249.79 |
| FastHenry deck style, study_bridge | fh_scale 0.5 | 107,074 filaments | 250 | 750 | 3,538 | 5334.83 |
| field, study_spokes | 0.1 mm | 11,824 cells (69,660 filaments) | 47 | 2 | 192 | 670.49 |
| field, study_spokes | 0.05 mm | 47,296 cells (281,184 filaments) | 58 | 9 | 457 | 652.57 |
| field, study_spokes | 0.025 mm | 189,184 cells (1,129,896 filaments) | 98 | 94 | 1,544 | 646.91 |
| field, study_bridge | 0.1 mm | 22,752 cells (134,184 filaments) | 45 | 4 | 319 | 5702.10 |
| field, study_bridge | 0.05 mm | 91,008 cells (541,368 filaments) | 58 | 26 | 888 | 5642.53 |
| field, study_bridge | 0.025 mm | 364,032 cells (2,174,808 filaments) | 108 | 150 | 3,372 | 5613.98 |

At the same grid the field solver reads +0.29 % (0.1 mm) and +0.39 % (0.05 mm) over FastHenry's conforming deck on
study_spokes, +0.58 % and +0.46 % on study_bridge. FastHenry's multipole order explains most of the bridge's gap
("fasthenry_checks"): study_bridge_c0p2 reads +0.27 % at order 3 and +0.34 % at order 4 over the default order 2
(study_spokes_c0p2 +0.02 % at order 3), against the field solver's +0.50 % at 0.2 mm (a scratch solve, not recorded).
Only the deck-style logs carry FastHenry's warnings ("Filaments meeting at a point": 828 lines on study_spokes_deck0p5,
180 on study_bridge_deck1), none the conforming decks.

**The extrapolation** (study 1's: Richardson on the three levels, the observed order p):

| Case | Solver | Levels (pH) | Order p | Extrapolated (pH) |
|---|---|---|---|---|
| study_spokes | FastHenry conforming, 0.2 / 0.1 / 0.05 mm | 702.49, 668.56, 650.03 | 0.873 | 627.74 |
| study_spokes | field, 0.1 / 0.05 / 0.025 mm | 670.49, 652.57, 646.91 | 1.666 | 644.31 (+2.64 %) |
| study_bridge | FastHenry conforming, 0.2 / 0.1 / 0.05 mm | 5789.40, 5669.05, 5616.96 | 1.208 | 5577.21 |
| study_bridge | field, 0.1 / 0.05 / 0.025 mm | 5702.10, 5642.53, 5613.98 | 1.061 | 5587.71 (+0.19 %) |

Every order is inside 0.3 to 3. With each solver at the other's order the four values stay within 2.64 % of each other
on study_spokes (FastHenry 641.51 at p 1.666, the field 640.11 at p 0.873) and 0.42 % on study_bridge. study_spokes'
2.64 % comes from the level ranges, not the solvers: over FastHenry's own levels (0.2, 0.1, 0.05 mm, its 0.2 mm level
the scratch solve above) the field solver's order is 0.871 and its extrapolation 630.93 pH, +0.51 % over FastHenry's;
at 0.2 mm each spoke is one cell.

**The deck style on the same geometry** (informative, outside the rule):

| Case | fh_scale | L (pH) | Against FastHenry's extrapolation | Against the field solver's |
|---|---|---|---|---|
| study_spokes | 1 | 599.28 | -4.53 % | -6.99 % |
| study_spokes | 0.5 | 604.98 (+0.95 %) | -3.63 % | -6.11 % |
| study_bridge | 1 | 5249.79 | -5.87 % | -6.05 % |
| study_bridge | 0.5 | 5334.83 (+1.62 %) | -4.35 % | -4.53 % |

As in study 1, the deck style reads low and converges from below, slowly; the conforming solves from above.

**The family decks against the study's trend.** Each family deck's field-solver values on its own board (as
`validation/test_local_cases.py` builds it, at HEAD: g 0.1 and 0.05 mm) extrapolated at the study's observed field
order for its case, and the family's FastHenry value against that:

| Family deck | Field g 0.1 / 0.05 mm | Trend | FastHenry (fh_scale 1) | Field g 0.05 mm against the trend |
|---|---|---|---|---|
| path_mixed_rail_spokes | 522.34 / 504.17 | 495.81 | 474.20 (-4.36 %) | +1.69 % |
| path_bridge_two_nets | 8041.11 / 7961.57 | 7888.37 | 7546.36 (-4.34 %) | +0.93 % |

The study's own deck-style offsets (-4.5 to -7.0 % at fh_scale 1) have the same sign and about the same size.

**Verdict under the rule: agree on both cases: the extrapolations differ by +2.64 % (study_spokes) and +0.19 %
(study_bridge), inside 5 %. path_mixed_rail_spokes (and path_rail_spokes_in_fill) and path_bridge_two_nets are
reference-limited: their family references read low by about 4 %, as their drawing does on the study geometry.**

## Conforming references of the local gate (`solver_study.py` `GATE_CASES`, ruling R4.17, plate-field-solve Task 2b)

Task 7 scores the corrected 2D against FastHenry on LOCAL_BODY and the held-out decks. Their family decks read low
where a pad lies on its plate (studies 1 and 2), so each path deck of them, and pair_5, is redrawn in the studies'
conforming style as `<base>_c`: the study frame (the board's lower-left corner at 0), each (layer, net) one uniform
plane with holes on the case's own coarsest lattice, every copper edge on it, every via and short centre at one of
its vertices, the board cropped for memory (the same crop at every level), the body strip drawn as the family decks
draw it (`make_cases.body_lines` on the pads' contact nodes). Each keeps its base's pitch between C1's pads and its
stack (the cavity gap) exactly, its via in the pad, its spokes' count, width and axes; its GND pad's clearance and its
relief's gap round to the lattice (within half a coarse cell of the deck's 0.12 mm). local_p2_gap0p1's 0.1 mm cavity
sits on a 0.1 mm lattice, no coarser than its gap. Every rounded value and crop is in `ROUNDED["<base>_c"]`
(`solver_study.json` "geometry" "rounded"); the levels are in "geometry" "levels_mm".

Levels: three nested (cells halved) where the finest level's planning estimate fits 11 GB; else two, with FastHenry's
order assumed 1 (`gate_extrapolation`; the studies measured 0.87 to 1.21): the 0.1 mm cases, whose third level
(0.025 mm, about 1.0 to 1.1 M filaments) would need about 15 to 20 GB. Planning estimate (`planning_bytes`): 1.25 x
the largest per-filament peak measured on the study case the copper is like (study_p4: 13.9 kB; study_p4_via_in2:
17.9 kB; study_spokes, for the relief cases: 17.8 kB), at least 13 kB. Time: t = 1400 s x (filaments /
550,000)^1.6, which the studies' measured runs fit within -3 to +18 % at 0.05 mm and -11 to +26 % at 0.1 mm.

| Gate case | Board (mm) | Levels (mm) | Filaments | Planned peak (GB) | Planned minutes |
|---|---|---|---|---|---|
| path_plate_pad_p4_via_in2_body_c | 14 x 5 | 0.2 / 0.1 / 0.05 | 30,271 / 122,788 / 494,806 | 0.54 / 2.20 / 8.85 | 0.2 / 2.1 / 20 |
| path_plate_pad_p112_body_c | 11.06 x 4.9 | 0.14 / 0.07 / 0.035 | 32,274 / 130,458 / 524,754 | 0.45 / 1.82 / 7.31 | 0.2 / 2.3 / 22 |
| path_plate_pad_p2_body_c | 12 x 5 | 0.2 / 0.1 / 0.05 | 17,340 / 70,326 / 283,434 | 0.24 / 0.98 / 3.95 | 0.1 / 0.9 / 8.1 |
| path_plate_pad_p3_body_c | 13 x 5 | 0.2 / 0.1 / 0.05 | 18,810 / 76,266 / 307,314 | 0.26 / 1.06 / 4.28 | 0.1 / 1.0 / 9.2 |
| path_plate_pad_p4_body_c | 14 x 5 | 0.2 / 0.1 / 0.05 | 20,280 / 82,206 / 331,194 | 0.28 / 1.15 / 4.61 | 0.1 / 1.1 / 10 |
| path_mixed_rail_spokes_body_c | 12 x 4.9 | 0.1 / 0.05 | 68,844 / 277,734 | 1.23 / 4.94 | 0.8 / 7.8 |
| local_p2_gap0p1_c | 12 x 5 | 0.1 / 0.05 | 70,608 / 284,664 | 0.98 / 3.97 | 0.9 / 8.1 |
| local_p2_gap0p1_body_c | 12 x 5 | 0.1 / 0.05 | 70,650 / 284,706 | 0.98 / 3.97 | 0.9 / 8.1 |
| local_p2_gap0p4_c | 12 x 5 | 0.2 / 0.1 / 0.05 | 17,298 / 70,284 / 283,392 | 0.24 / 0.98 / 3.95 | 0.1 / 0.9 / 8.1 |
| local_p2_gap0p4_body_c | 12 x 5 | 0.2 / 0.1 / 0.05 | 17,340 / 70,326 / 283,434 | 0.24 / 0.98 / 3.95 | 0.1 / 0.9 / 8.1 |
| local_p6_c | 16 x 5 | 0.2 / 0.1 / 0.05 | 23,178 / 94,044 / 378,912 | 0.32 / 1.31 / 5.28 | 0.1 / 1.4 / 13 |
| local_p6_body_c | 16 x 5 | 0.2 / 0.1 / 0.05 | 23,220 / 94,086 / 378,954 | 0.32 / 1.31 / 5.28 | 0.1 / 1.4 / 13 |
| local_0402_relief_body_c | 10.4 x 5 | 0.1 / 0.05 | 61,090 / 246,346 | 1.09 / 4.39 | 0.7 / 6.5 |
| pair_5_c | 2.55 x 2.5 | 0.05 / 0.025 / 0.0125 | 28,846 / 116,812 / 470,152 | 0.40 / 1.63 / 6.55 | 0.2 / 2.0 / 18 |

The decks are tools/fasthenry/study/`<base>_c<p>`.inp, written and committed before any run (the held-out decks'
provenance), checked by `validation/test_solver_study.py` (written deterministically; every edge on the coarsest
lattice; the defining parameters kept; each builds as a Board through `validation/solver_study.board`, nothing solved
on it). They run under `-c 300` (`CONFORMING_OPTS`), deferred (`--run DECK --budget-gb B --defer`: each run writes
its own result file under out/fasthenry/study/results/), and one recorder merges them into `solver_study.json`
(`--record`); `--status` prints each gate case's levels and extrapolation. No 2D or field-solver value is computed on
a gate case before Task 7 scores them (held out).

**Recorded** (plate-field-solve Task 2b; `solver_study.json` "fasthenry", L in pH at 100 MHz, as `--status` prints it).
All 38 decks exited 0, each converging in 29 to 141 iterations (cap 300), with peaks of 0.16 to 6.8 GB. Richardson
gives a value only where the observed order lies in 0.3 to 3 (`ORDER_RANGE`); outside it, the bracket at the range's
two orders (with the finest level) is given instead:

| Gate case | Levels (mm) | FastHenry per level | Order p | Extrapolated |
|---|---|---|---|---|
| path_plate_pad_p4_via_in2_body_c | 0.2 / 0.1 / 0.05 | 513.06 / 487.28 / 481.15 | 2.07 | 479.25 |
| path_plate_pad_p112_body_c | 0.14 / 0.07 / 0.035 | 531.61 / 521.84 / 520.86 | 3.32 | none: bracket 516.62 to 520.86 |
| path_plate_pad_p2_body_c | 0.2 / 0.1 / 0.05 | 581.10 / 562.57 / 547.26 | 0.28 | none: bracket 481.03 to 547.26 |
| path_plate_pad_p3_body_c | 0.2 / 0.1 / 0.05 | 589.54 / 569.46 / 560.23 | 1.12 | 552.37 |
| path_plate_pad_p4_body_c | 0.2 / 0.1 / 0.05 | 598.93 / 573.21 / 569.85 | 2.94 | 569.34 |
| path_mixed_rail_spokes_body_c | 0.1 / 0.05 | 555.15 / 544.30 | 1 (assumed) | 533.46 |
| local_p2_gap0p1_c | 0.1 / 0.05 | 406.49 / 392.32 | 1 (assumed) | 378.16 |
| local_p2_gap0p1_body_c | 0.1 / 0.05 | 313.25 / 300.83 | 1 (assumed) | 288.41 |
| local_p2_gap0p4_c | 0.2 / 0.1 / 0.05 | 1043.95 / 1015.54 / 999.51 | 0.82 | 978.72 |
| local_p2_gap0p4_body_c | 0.2 / 0.1 / 0.05 | 989.47 / 965.26 / 946.96 | 0.40 | 890.33 |
| local_p6_c | 0.2 / 0.1 / 0.05 | 1878.60 / 1818.63 / 1788.92 | 1.01 | 1759.73 |
| local_p6_body_c | 0.2 / 0.1 / 0.05 | 617.29 / 603.85 / 583.79 | -0.58 | none: bracket 497.00 to 583.79 |
| local_0402_relief_body_c | 0.1 / 0.05 | 537.53 / 525.36 | 1 (assumed) | 513.18 |
| pair_5_c | 0.05 / 0.025 / 0.0125 | 76.20 / 73.85 / 75.18 | none (the differences change sign) | none: bracket 75.18 to 80.97 |

Of the three-level cases, local_p2_gap0p4_c, local_p6_c and path_plate_pad_p3_body_c converge at or near the studies'
order (0.87 to 1.21): 0.82, 1.01 and 1.12. The other body cases' orders spread from 0.40 to 2.94, and pair_5_c's finest
level turns back up. Four cases have no value; Task 7 decides how they count.

**How the local gate reads them** (plate-field-solve Task 7, rulings R7.1, R7.5; `validation/local_harness.py`
`reference`): a case with a value is scored against it (three levels by Richardson, two with order 1 assumed, the row
flagged so). A bracket-only case (path_plate_pad_p112_body_c, path_plate_pad_p2_body_c, local_p6_body_c) is scored
against its finest level, and its row records the bracket and the flag "reference not converged". pair_5_c is not a
row of the local gate (it settles the via pair's reference, Task 4). The window decks ("Recorded windows" above) are
scored against their single level, flagged as not extrapolated; the study cases (solver studies 1 and 2) against
their Richardson extrapolations. The rows are in `engine/src/emsolver/pdn/local_cases.json` (`validation/README.md`,
"The local field solve against FastHenry").

## Where the JSON lives

The engine has no other runtime data files. `mount_l_validated()` must work in a source checkout and in the
PyInstaller one-file sidecar, so the JSON is package data of `emsolver.pdn`, read with `importlib.resources`,
listed in `engine/pyproject.toml` (`package-data`) and passed to PyInstaller with `--add-data`
(`DATA` in `engine/packaging/build_sidecar.py`). `validation/test_mount_l.py` reads the same file through
`emsolver.pdn.mounting.load_cases()`, so there is a single copy.
