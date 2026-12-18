# PDN Plane Solver (2D + openEMS full-wave) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the lumped-decap + rectangular-cavity PDN model with an ADS-style multi-port model on the real plane
shapes (2D plane-pair field solver on every run), plus an on-demand openEMS full-wave check on the same ports.

**Architecture:** A new engine package `emsolver.pdn.plane` finds cavities (rail/reference plate overlaps), ports
(every decap part, every load, the VRM) and their attached vias, meshes the cavities on the existing cut-cell grid,
solves the via-level impedance with a modal fast sweep guarded by direct sparse solves, lifts it to pad ports through
per-port branch inductance networks, and attaches decaps/VRM as circuits. A second package `emsolver.pdn.fullwave`
writes openEMS XML, runs the `openEMS` executable as a child process and post-processes port voltages/currents into
the same port matrix. The app gets job-based PDN runs, the legacy/full-wave curves, a decap effectiveness table and a
full-wave panel.

**Tech Stack:** Python 3.11-3.13, NumPy, SciPy (sparse, SuperLU, ARPACK), Shapely; openEMS (external executable,
GPLv3, never imported); FastHenry 3.0.1 (references only); Tauri 2 + React 19 + TypeScript + Vitest + Playwright.

**Spec:** `docs/superpowers/specs/2026-12-18-pdn-plane-solver-design.md` (approved by Daniel 2026-12-18 13:07Z).
Section numbers below (§x.y) refer to it.

## Global Constraints

- Commits authored and committed as `Daniel-Ismail <57634463+Daniel-Ismail@users.noreply.github.com>`; no
  Co-Authored-By, no Claude-Session trailer, no "Generated with Claude Code" anywhere (commits, PR body, comments).
- openEMS and CSXCAD are never imported or linked; no openEMS source copied into the repo (§6.1).
- No new runtime dependency for the 2D solver: scipy only (§9). Ruled out: UMFPACK (GPL), Triangle, gmsh.
- Legacy model (`pdn/cavity.py`, `pdn/run.py` `_z_total` path) numerically unchanged when `plane_model = "cavity"`.
- Plane model default for every rail: `plane_model = "2d"` (§10).
- With `"2d"`, mounting is always computed from geometry with the via closed in the **near** plane; flat 0.3 nH
  (`MOUNTING_L`) only as the per-part fallback with the existing CAUTION note (§4.3).
- Sweep: 1e5-1e9 Hz, 80 points/decade, peaks refined to `PEAK_RTOL = 1e-4`, corners ESL (0.8, 1.2), derate
  (0.8, 1.1), εr (0.95, 1.05) (unchanged from `pdn/run.py`).
- Convergence: max Δ|Z_in| ≤ 3 % up to f_max and peak shift ≤ 1 % between h and h/2 (§5.6).
- Modal-sweep guard: Z_in with elements attached (and Z_board with its constant mode removed) within 0.5 % of a
  direct solve at every check frequency (§5.4).
- h floor 5 × the largest attached via radius; typical 0.5-1 mm (§5.2).
- Full-wave comparison thresholds: resonance frequencies 3 %, |Z| 2 dB, over [f_lo, min(top, 3·f_max)] (§6.6).
- Sign-off with a current full check: point-by-point max of 2D and full-wave |Z_in| (and bands) over [f_lo, top]; 2D
  below f_lo; quick check only → 2D + WARN on disagreement; stale full-wave never affects the verdict (§7.3).
- Performance: demo board full 2D run ≤ 5 s; 8-layer 100 × 80 mm, ~60 decaps ≤ 30 s on 4 cores; element-only re-run
  ≤ 0.5 s; plane map ≤ 0.5 s (§9).
- Touchstone: `# Hz Z RI R 1`, 15 significant digits, port names and positions in `!` comments (§5.5).
- Units: SI (m, H, F, Ω, Hz) inside the engine; mm only on the RPC wire where existing methods already use `_mm`.
- Repo conventions: line length 120, `from __future__ import annotations`, notes as `emsolver.notes.Note` with
  `UNVALIDATED`/`CAUTION` levels, dataclasses frozen where the existing code does.

## Review Focus

1. **A rail plane that overlaps its reference only partly, or in several islands** (a split GND under the rail): each
   island is its own connected region; a port over no cavity must say so, not crash or attach to the nearest island.
   Pinned in Task 2 (`test_islands_and_partial_overlap`) and Task 3 (`test_port_outside_cavity_noted`).
2. **A decap or load with no via reaching the plane pair** (pour-connected only, or tracks only): the existing
   "not locally connected" fallback with CAUTION, never a silent zero-inductance short. Task 4
   (`test_fallback_branch_flat_l`).
3. **Boards where the rail has no plane at all** (trace-only rails): the legacy lumped path, unchanged, with the
   existing note. Task 12 (`test_no_cavity_falls_back_to_lumped`).
4. **Huge via counts** (thousands of GND stitching vias, a 1000-ball BGA): must stay sparse; run time and memory
   bounded. Task 5 (`test_ten_thousand_stitching_vias_sparse`) and Task 12 perf test.
5. **openEMS missing, crashing, or cancelled mid-run**: a clear message, no stuck job, the partial per-excitation
   cache kept and resumable. Task 18 (`test_cancel_keeps_finished_runs`, `test_crash_reports_stderr_tail`).

---

## File Structure

Engine (`engine/src/emsolver/`):

| File | Responsibility |
|---|---|
| `pdn/plane/__init__.py` | public names of the package |
| `pdn/plane/physics.py` | Z_s(f), Z′(f), Y′(f) per cavity |
| `pdn/plane/cavities.py` | `Cavity`, `find_cavities` |
| `pdn/plane/ports.py` | `Port`, `ViaNode`, `Stitch`, `find_ports` |
| `pdn/plane/branch.py` | multi-pin pad-to-near-plane branch inductance (generalised `mount_inductance`) |
| `pdn/plane/mesh.py` | rasterise cavities, assemble C, K, port incidence, couplings → `PlaneSystem` |
| `pdn/plane/nearfield.py` | lattice Green's function, via near-field correction |
| `pdn/plane/direct.py` | complex sparse solve at one frequency → via-level Z |
| `pdn/plane/modal.py` | static + modal fast sweep with loss perturbation and εr scaling |
| `pdn/plane/network.py` | pad-port Z_board, element attach, terminations, effectiveness |
| `pdn/plane/run.py` | `run_pdn_plane`: h choice, convergence, sweep, markers, cache |
| `pdn/plane/touchstone.py` | `.sNp` writer/reader |
| `pdn/plane/validated.py` | `plane_model_validated()` fail-closed gate |
| `pdn/plane/planemap.py` | plane voltage map per cavity from the plane model |
| `pdn/fullwave/__init__.py` | public names |
| `pdn/fullwave/locate.py` | find/verify the openEMS executable, engine settings file |
| `pdn/fullwave/geometry.py` | board → boxes/polygons/vias/ports for openEMS (rail + ref copper only) |
| `pdn/fullwave/mesh.py` | rectilinear graded mesh lines |
| `pdn/fullwave/csx.py` | openEMS/CSX XML writer |
| `pdn/fullwave/runner.py` | child process, calibration, estimate, progress, cancel |
| `pdn/fullwave/post.py` | probe files → V(f), I(f) → Z |
| `pdn/fullwave/cache.py` | per-excitation result cache by hash |
| `pdn/fullwave/compare.py` | 2D vs full-wave comparison, sign-off envelope |
| `pdn/mounting.py` | (modify) `mount_inductance(..., closure="far"\|"near")` |
| `pdn/cavity.py` | (modify) optional `full_zs` for validation |
| `pdn/run.py` | (modify) `PdnResult` new fields; sweep helpers take a z-function |
| `project.py`, `pipeline.py` | (modify) `plane_model` per rail; dispatch |
| `findings.py`, `report.py`, `rpc.py`, `results.py` | (modify) port model, new RPC, report sections |

Validation (`validation/`): `segmentation.py`, `test_plane_rect.py`, `test_plane_viapair.py`,
`test_plane_segmentation.py`, `test_plane_multicavity.py`, `test_plane_mount.py`, `test_plane_legacy.py`,
`test_plane_determinism.py`, `test_fullwave_rect.py`, `test_fullwave_vs_2d.py`; `cases.py` gains plane-pair board
builders. Tools: `tools/fasthenry/make_cases.py` (BGA cases), `tools/openems/{README.md,build.sh}`.
CI: `.github/workflows/ci.yml` gains an `openems` job.

App (`app/src/`): `engine/types.ts`, `engine/fakeTransport.ts`, `store/store.ts`, `views/PdnView.tsx`,
new `views/pdn/DecapTable.tsx`, `views/pdn/FullwavePanel.tsx`, `views/pdn/RunQuality.tsx`, `plots/` (curve styles).

Shared test fixtures: `validation/cases.py` gains

```python
def plane_pair_board(*, a: float, b: float, d: float, eps_r: float = 4.3, tan_d: float = 0.02,
                     outline: list[tuple[float, float]] | None = None, holes: list[list[tuple[float, float]]] = (),
                     layers: int = 4, rail_layer: str = "In2.Cu", ref_layer: str = "In1.Cu",
                     parts: list[dict] = (), vias: list[Via] = (), t_cu: float = 35e-6) -> Board
```

(4-layer F.Cu/In1/In2/B.Cu by default; `parts` are `{"ref", "kind": "decap"|"load"|"vrm", "at": (x, y),
"pins": [(dx, dy, net, via: bool)], "pkg"}`; it creates pads, footprints, escapes of zero length (via-in-pad) and
through vias as requested). Task 2 adds it; later tasks reuse it.

---

### Task 1: Plate surface impedance and the full-Z′ cavity reference

**Files:**
- Create: `engine/src/emsolver/pdn/plane/__init__.py`, `engine/src/emsolver/pdn/plane/physics.py`
- Modify: `engine/src/emsolver/pdn/cavity.py`
- Test: `engine/tests/test_plane_physics.py`

**Interfaces:**
- Produces:
  - `z_surface(f: np.ndarray, rho: float, t: float) -> np.ndarray` — (ρ/δ)(1+j)coth((1+j)t/δ), exact DC limit ρ/t
    at f = 0.
  - `z_series(f: np.ndarray, d: float, zs_upper: np.ndarray, zs_lower: np.ndarray) -> np.ndarray` — jωµ₀d + Z_s,u +
    Z_s,l (per square, Ω).
  - `y_shunt(f: np.ndarray, eps_r: float, tan_d: float, d: float) -> np.ndarray` — jωε₀εr(1 − j tanδ)/d (S/m²).
  - `cavity.z_cavity(p, f, eps_scale=1.0, *, full_zs: bool = False)` and `transfer_map(..., full_zs=False)`: with
    `full_zs=True` use k² = −Z′Y′ from `physics` (plates of thickness `p.t_cu`, ρ = `RHO_CU_20`) and the prefactor
    Z′/(a b) in place of jωµ₀d/(a b); default unchanged.

- [ ] **Step 1: Write the failing tests**

```python
def test_zs_dc_limit():
    assert z_surface(np.array([0.0]), RHO_CU_20, 35e-6)[0] == pytest.approx(RHO_CU_20 / 35e-6, rel=1e-9)

def test_zs_skin_limit():
    f = np.array([1e9]); d = np.sqrt(RHO_CU_20 / (np.pi * f * MU0))
    assert z_surface(f, RHO_CU_20, 35e-6)[0] == pytest.approx((RHO_CU_20 / d[0]) * (1 + 1j), rel=1e-6)

def test_cavity_default_unchanged():  # bit-identical to main for the demo plane
    assert np.array_equal(z_cavity(P_DEMO, F), Z_MAIN)  # Z_MAIN captured from f7aa82b into tests/data/cavity_main.npy

def test_full_zs_shifts_first_resonance_down_by_about_delta_over_2d():
    p = CavityPlane(0.093, 0.034, 75e-6, 4.2, 0.0, (0.2 * 0.093, 0.3 * 0.034), 4e-3)
    f = np.linspace(700e6, 900e6, 20001)
    f0 = f[np.argmax(abs(z_cavity(p, f)))]; f1 = f[np.argmax(abs(z_cavity(p, f, full_zs=True)))]
    delta = np.sqrt(RHO_CU_20 / (np.pi * f0 * MU0))
    assert (f0 - f1) / f0 == pytest.approx(delta / (2 * 75e-6), rel=0.25)
```

- [ ] **Step 2: Run to verify they fail** — `python -m pytest engine/tests/test_plane_physics.py -v` → ImportError.
- [ ] **Step 3: Implement** `physics.py` and the `full_zs` switch in `cavity.py`. Capture `tests/data/cavity_main.npy`
  from the unmodified function first (commit it in this task).
- [ ] **Step 4: Run tests** — PASS; also `python -m pytest engine/tests/test_pdn.py validation -q` unchanged.
- [ ] **Step 5: Commit** — `pdn.plane: plate surface impedance; full-Z' option for the cavity reference`.

### Task 2: Cavity finder

**Files:**
- Create: `engine/src/emsolver/pdn/plane/cavities.py`
- Modify: `validation/cases.py` (add `plane_pair_board`, see File Structure)
- Test: `engine/tests/test_plane_cavities.py`

**Interfaces:**
- Consumes: `Board`, `Stackup.z_between`, `Stackup.index`, `run._shoelace`.
- Produces:

```python
@dataclass(frozen=True)
class Cavity:
    index: int
    upper: str          # copper layer nearer F.Cu
    lower: str
    rail_layer: str     # one of upper/lower
    ref_layer: str
    d: float            # Stackup.z_between(upper, lower), m
    eps_r: float        # series average of the dielectrics between
    tan_d: float        # thickness-weighted
    t_upper: float      # plate thicknesses, m
    t_lower: float
    poly: MultiPolygon  # overlap of the rail fill (rail_layer) and ref fill (ref_layer), board coords, m
    area: float
    between_copper: tuple[str, ...]  # copper layers between upper and lower (ignored; noted)

def find_cavities(board: Board, net: str, ref_net: str) -> tuple[list[Cavity], list[Note]]
```

Rule (§4.1): for every layer holding a filled zone of `net`, the nearest layer above and the nearest below holding a
filled zone of `ref_net` each give a cavity with the overlap polygon (empty overlap: no cavity). Notes: rail copper
area with no reference facing it ("x % of VDD copper has no GND plane facing it: not in the plane model"),
`between_copper` non-empty (one note per cavity), a rail plate shared by two cavities ("plate resistance below ~15 MHz
is overestimated up to 1.5× where VDD In2.Cu is shared by two cavities", §5.1), no cavity at all ("no plane pair:
lumped model").

- [ ] **Step 1: Write the failing tests**

```python
def test_four_layer_one_cavity():        # GND In1, VDD In2, 0.2 mm between
    cs, _ = find_cavities(plane_pair_board(a=0.05, b=0.04, d=0.2e-3), "VDD", "GND")
    assert len(cs) == 1 and cs[0].area == pytest.approx(0.05 * 0.04, rel=1e-9) and cs[0].d == pytest.approx(0.2e-3)

def test_six_layer_two_cavities_share_rail_plate():   # GND In1, VDD In2, GND In3
    cs, _ = find_cavities(six_layer_gnd_vdd_gnd(), "VDD", "GND")
    assert {(c.upper, c.lower) for c in cs} == {("In1.Cu", "In2.Cu"), ("In2.Cu", "In3.Cu")}

def test_islands_and_partial_overlap():  # GND split under VDD: two islands, 60 % overlap
    cs, notes = find_cavities(split_gnd_board(), "VDD", "GND")
    assert len(cs[0].poly.geoms) == 2 and any("40 %" in n for n in notes)

def test_shared_plate_note():
    _, notes = find_cavities(six_layer_gnd_vdd_gnd(), "VDD", "GND"); assert any("shared by two cavities" in n for n in notes)

def test_no_reference_plane():
    cs, notes = find_cavities(rail_only_board(), "VDD", "GND")
    assert cs == [] and any("no plane pair" in n for n in notes)
```

- [ ] **Step 2: Verify fail.** - [ ] **Step 3: Implement** with Shapely `unary_union` of each net's filled rings per
  layer, `intersection`. - [ ] **Step 4: Verify pass.** - [ ] **Step 5: Commit** `pdn.plane: cavities from rail/reference fill overlaps`.

### Task 3: Ports, attached vias and stitching couplings

**Files:**
- Create: `engine/src/emsolver/pdn/plane/ports.py`
- Test: `engine/tests/test_plane_ports.py`

**Interfaces:**
- Consumes: `Cavity`, `find_cavities`, `Board.vias/pads`, `RailSpec` (`sinks`, `source_ref`, `port_ref`), decap refs
  from `Decap.refs`.
- Produces:

```python
@dataclass(frozen=True)
class ViaNode:
    key: str            # "V<board via index>" or "H<ref>.<pad number>" (plated hole)
    net: str
    cavity: int
    xy: tuple[float, float]
    r: float            # drill/2 + plating (PLATING from dc.vias)
    sign: int           # +1 / -1: direction of its vertical current in this cavity for +1 A into its port

@dataclass(frozen=True)
class Port:
    name: str           # ref, e.g. "C30", "U1", "U5"
    kind: str           # "decap" | "load" | "vrm"
    ref: str
    xy: tuple[float, float]   # centroid of its rail pads, m
    layer: str          # mounting layer
    nodes: tuple[ViaNode, ...]  # attached vias of this port, every cavity
    notes: tuple[str, ...]

@dataclass(frozen=True)
class Stitch:           # a via attached to >= 2 cavities, not part of any port
    key: str
    nodes: tuple[ViaNode, ...]  # one per cavity, stackup order
    plate_l: tuple[float, ...]  # plate-thickness segment inductances between consecutive cavities, H

def find_ports(board: Board, spec: RailSpec, cavities: list[Cavity], decap_refs: list[str]
               ) -> tuple[list[Port], list[Stitch], list[Note]]
```

Attachment rule (§4.2): a via of `net` or `ref_net` is attached to a cavity when its span covers both cavity layers
and it connects to the plate on the far side from the component (for a port's vias: the side away from the port's
mounting layer; for a stitch: connected at both its outermost touched plates). Which vias belong to a port: the
vias found by the mounting search from that port's pads (reuse `mounting._search` / `_targets` per pad). `sign`: +1
when the via delivers port current to the rail plate, −1 when it takes it from the reference plate; the
two-sided-mounting test fixes the convention. Plate segment L: µ₀·t/(2π)·ln(r_antipad/r) with the plate's antipad
radius from the fill hole around the via (fallback r + 0.2 mm).

- [ ] **Step 1: Write the failing tests**

```python
def test_decap_ports_one_per_part():   # two 0402 caps in one group -> two ports
    ports, _, _ = find_ports(B2, SPEC, CAV, ["C1", "C2"])
    assert [p.name for p in ports if p.kind == "decap"] == ["C1", "C2"]

def test_load_and_vrm_ports(): ...    # one per sink, one for source_ref; kinds right

def test_top_decap_attaches_rail_via_only():  # GND In1 near, VDD In2 far
    p = port(B_TOP, "C1"); assert [n.net for n in p.nodes] == ["VDD"]

def test_bottom_decap_mirror_sign():   # same part mirrored to B.Cu: VDD In2 near, GND In1 far -> GND via attached
    p = port(B_BOT, "C1"); assert [n.net for n in p.nodes] == ["GND"] and p.nodes[0].sign == -port(B_TOP, "C1").nodes[0].sign

def test_gnd_stitch_through_rail_plate_couples_two_cavities():
    _, st, _ = find_ports(six_layer_gnd_vdd_gnd(stitch=[(0.01, 0.01)]), SPEC6, CAV6, [])
    assert len(st) == 1 and len(st[0].nodes) == 2 and st[0].plate_l[0] > 0

def test_port_outside_cavity_noted():  # decap placed where there is no overlap
    ports, _, notes = find_ports(...); assert ports_by_name["C9"].nodes == () and any("C9" in n for n in notes)
```

- [ ] **Step 2: Verify fail.** - [ ] **Step 3: Implement.** - [ ] **Step 4: Verify pass.**
- [ ] **Step 5: Commit** `pdn.plane: ports at true positions, attached vias, stitching couplings`.

### Task 4: Branch inductance from pads to the near plane (multi-pin)

**Files:**
- Modify: `engine/src/emsolver/pdn/mounting.py` (add `closure: str = "far"` to `mount_inductance`; `"near"` uses
  h_v = `depth_m` for the via term)
- Create: `engine/src/emsolver/pdn/plane/branch.py`
- Test: `engine/tests/test_plane_branch.py`

**Interfaces:**
- Consumes: `mounting._search`, `_targets`, `microstrip_l_per_m`, `_via_network` mutual form, `Port`.
- Produces:

```python
@dataclass(frozen=True)
class Branches:
    port: str
    l: np.ndarray        # (k, k) loop inductance matrix of the port's k attached-via branches, H, symmetric PD
    fallback: bool       # True: no geometry; l = [[MOUNTING_L]] on a single node, CAUTION note
    note: str | None

def port_branches(board: Board, port: Port, net: str, ref_net: str, cavities: list[Cavity]) -> Branches
```

Model (§4.3): every rail pad and every reference pad of the part with its escape and its via segment from the
mounting layer to the near plate; return branches (vias that stop at the near plate) tied in parallel at both ends;
the matrix is over the attached-via branches. Partial inductances: microstrip L′ for pads/escapes over the near
plate (height `depth_m`), via segments (µ₀h/2π)·ln terms with mutuals as `_via_network`.

- [ ] **Step 1: Write the failing tests**

```python
def test_two_pad_one_via_each_equals_mount_inductance_near():
    for case in ("via_in_pad", "short_escape", "long_escape"):
        g, _ = reference_case(load_cases()[case]["geometry"])
        b = branches_for_case(case)            # synthetic board from the case geometry
        assert b.l.shape == (1, 1)
        assert b.l[0, 0] == pytest.approx(mount_inductance(g, pad_pitch_m(g), closure="near").total_h, rel=1e-9)

def test_far_closure_default_unchanged():   # mount_inductance(g, L) == mount_inductance(g, L, closure="far")

def test_multi_pin_symmetric_pd():          # 4x4 BGA field: (8, 8) when 8 rail vias attached
    b = port_branches(...); assert b.l.shape == (8, 8) and np.allclose(b.l, b.l.T) and np.all(np.linalg.eigvalsh(b.l) > 0)

def test_fallback_branch_flat_l():          # decap with no via reaching the pair
    b = port_branches(...); assert b.fallback and b.l[0, 0] == MOUNTING_L and "not locally connected" in b.note
```

- [ ] **Step 2: Verify fail.** - [ ] **Step 3: Implement.** - [ ] **Step 4: Verify pass; `validation/test_mount_l.py`
  unchanged.** - [ ] **Step 5: Commit** `pdn.plane: multi-pin branch inductance closed in the near plane`.

### Task 5: Mesh and sparse assembly

**Files:**
- Create: `engine/src/emsolver/pdn/plane/mesh.py`
- Test: `engine/tests/test_plane_mesh.py`

**Interfaces:**
- Consumes: `dc.grid.rasterize`, `Cavity`, `Port`, `Stitch`.
- Produces:

```python
@dataclass
class PlaneSystem:
    h: float
    cavities: list[Cavity]
    grids: list[LayerGrid]          # one per cavity
    offsets: np.ndarray             # first unknown of each cavity, len = n_cav + 1
    c_geom: np.ndarray              # (N,) cell area × coverage / d  (multiply by ε0 εr(1 - j tanδ) per cavity)
    k_geom: sp.csr_matrix           # (N, N) Σ face_len/h links, Laplacian per cavity (divide by Z′ per cavity)
    couplings: sp.csr_matrix        # (N, N) Σ (e_a + s e_b)(e_a + s e_b)^T / L_plate over stitches (×1/(jω))
    node_of: dict[tuple[str, int], int]   # (via key, cavity) -> unknown index
    vias: list[ViaNode]             # every attached via node (ports first, port order, then stitches)
    b: sp.csr_matrix                # (N, V) incidence: via node j injects into unknown node_of[...] with its sign

def build_system(cavities, ports, stitches, h: float) -> PlaneSystem
def auto_h(cavities, ports, f_top: float) -> float     # §5.2 rule
```

Antipads of attached vias are filled back into that cavity's polygon before rasterising (disk of the fill hole that
contains the via, §4.1); holes of non-attached vias stay.

- [ ] **Step 1: Write the failing tests**

```python
def test_total_capacitance():          # Σ C = ε0 εr A / d within 0.5 % on a 50 x 40 mm pair at h = 1 mm
def test_laplacian_nullspace_per_island():  # k_geom @ ones == 0 per island; rank N - n_islands
def test_rotated_rectangle_cut_cell():  # 30° rotated 40 x 4 mm strip: two-port DC inductance vs mu0 d L / w within 2 %
def test_attached_antipad_filled_others_kept()
def test_auto_h_floor():               # largest attached via r = 0.2 mm -> h >= 1.0 mm
def test_ten_thousand_stitching_vias_sparse():  # 100 x 80 mm, 10 000 stitches: nnz(couplings) <= 4 * 10_000, build < 5 s
```

- [ ] **Step 2: Verify fail.** - [ ] **Step 3: Implement.** - [ ] **Step 4: Verify pass.**
- [ ] **Step 5: Commit** `pdn.plane: cut-cell mesh and sparse assembly of coupled cavities`.

### Task 6: Via near-field correction

**Files:**
- Create: `engine/src/emsolver/pdn/plane/nearfield.py`
- Test: `engine/tests/test_plane_nearfield.py`

**Interfaces:**
- Produces:
  - `lattice_green(i: int, j: int) -> float` — infinite square-lattice Green's function difference
    G(0,0) − G(i,j) of the 5-point Laplacian (unit spacing); exact table for |i|,|j| ≤ 8 (computed once by the
    standard integral, cached), asymptotic (1/2π)(ln r + γ + 1.5 ln 2) beyond.
  - `near_correction(sys: PlaneSystem, radius_cells: float = 3.0) -> sp.csr_matrix` — (V, V) ΔL in H/(µ₀·d) units per
    cavity: for via pairs within `radius_cells·h` in the same cavity, (1/2π)·ln(1/s_true) − lattice term (self:
    ln(r_e/r) with r_e from the lattice); scaled by µ₀d of the cavity.

- [ ] **Step 1: Write the failing tests**

```python
def test_lattice_green_asymptote():    # |G(i,j) - (ln r + γ + 1.5 ln2)/2π| < 1e-3 at r = 8
def test_equivalent_radius():          # r_e / h == pytest.approx(exp(-γ) / (2 * sqrt(2)), rel=1e-3)  (≈ 0.1985)
def test_correction_zero_beyond_radius()
def test_correction_symmetric()
```

- [ ] **Step 2: Verify fail.** - [ ] **Step 3: Implement.** - [ ] **Step 4: Verify pass.**
- [ ] **Step 5: Commit** `pdn.plane: via near-field correction (lattice Green's function)`.

### Task 7: Direct solver and validation cases 1 and 2

**Files:**
- Create: `engine/src/emsolver/pdn/plane/direct.py`, `validation/test_plane_rect.py`, `validation/test_plane_viapair.py`
- Test: those two plus `engine/tests/test_plane_direct.py`

**Interfaces:**
- Consumes: `PlaneSystem`, `near_correction`, `physics`.
- Produces: `z_vias_direct(sys: PlaneSystem, f: float, eps_scale: float = 1.0, *, full_zs: bool = True) -> np.ndarray`
  — (V, V) complex via-level impedance, constant (plane-capacitance) mode included, near-field correction added
  (ΔL·jω·µ₀d terms), `scipy.sparse.linalg.splu` on the complex system.

- [ ] **Step 1: Write the failing validation tests** (§8 cases 1, 2)

```python
@pytest.mark.parametrize("full_zs", [False, True])
@pytest.mark.parametrize("port_w", [1e-3, 4e-3, 10e-3])
def test_rect_matches_modal_sum(full_zs, port_w):
    # 93 x 34 mm, d = 75 um, εr 4.2, tanδ 0.02; port = square via cluster of width port_w at (0.2a, 0.3b)
    # self and transfer Z at 10 MHz..1 GHz (41 pts): |Z| within 1 % off resonance (> 5 % away from any peak),
    # peak frequencies within 0.5 %, after h -> h/2 convergence

@pytest.mark.parametrize("s_over_r", [2.5, 5, 10, 30, 60])
def test_via_pair_inductance(s_over_r):
    # 60 x 60 mm pair, d = 0.1 mm, r = 0.15 mm; L = Im(Z11 + Z22 - 2 Z12)/ω at 1 MHz (static regime)
    # reference (µ0 d / π) acosh(s / 2r); within 3 % for h in (s/4, s/2, s, 2s); includes both vias in one cell
```

- [ ] **Step 2: Verify fail.** - [ ] **Step 3: Implement `z_vias_direct`.** - [ ] **Step 4: Verify pass**
  (`python -m pytest validation/test_plane_rect.py validation/test_plane_viapair.py -v`).
- [ ] **Step 5: Commit** `pdn.plane: direct solve; validation vs analytic cavity and two-cylinder via pair`.

### Task 8: Modal fast sweep with guard

**Files:**
- Create: `engine/src/emsolver/pdn/plane/modal.py`
- Test: `engine/tests/test_plane_modal.py`

**Interfaces:**
- Consumes: `PlaneSystem`, `near_correction`, `z_vias_direct` (guard), `physics`.
- Produces:

```python
@dataclass
class ModalModel:
    static_l: np.ndarray     # (V, V) real, H: K⁺ part (constant mode removed), incl. near-field ΔL
    c_total: np.ndarray      # (n_islands,) F per connected region; island_of_via: np.ndarray (V,)
    k2: np.ndarray           # (M,) modal eigenvalues of the lossless pencil
    phi: np.ndarray          # (V, M) mode values at via nodes (C-normalised)
    loss_w: np.ndarray       # (M, n_cav) energy fraction of each mode per cavity
    def z_vias(self, f: np.ndarray, eps_scale: float = 1.0) -> np.ndarray   # (F, V, V) complex

def build_modal(sys: PlaneSystem, f_top: float, tol: float = 1e-3) -> ModalModel
def guard(model: ModalModel, sys: PlaneSystem, f_check: np.ndarray, attach: Callable[[np.ndarray, float], np.ndarray],
          eps_scales=(0.95, 1.0, 1.05)) -> float   # worst relative error of attach(z) vs attach(direct)
```

Approach (§5.4): static part from one real `splu` of K (grounded one node per island) for the V via excitations;
modes by `eigsh(K, M=C, sigma=0, which="LM")` up to k² ≤ k_ref²/tol; losses by first-order perturbation per mode
weighted by `loss_w`; plate resistance in the static part; εr scales C. `guard` is used by Task 12; on failure the
run adds modes (tol /10) once, then falls back to direct solves at every frequency.

- [ ] **Step 1: Write the failing tests**

```python
def test_modal_matches_direct_rect()       # guard() < 5e-3 at 12 check freqs incl. 3 resonances
def test_modal_matches_direct_l_shape()
def test_modal_matches_direct_two_cavities()
def test_eps_scale_matches_direct()        # eps_scale 0.95 and 1.05
def test_constant_mode_is_plane_capacitance()   # c_total == Σ C within 1e-12 rel
```

- [ ] **Step 2: Verify fail.** - [ ] **Step 3: Implement.** - [ ] **Step 4: Verify pass.**
- [ ] **Step 5: Commit** `pdn.plane: modal fast sweep with direct-solve guard`.

### Task 9: Pad-port network, element attach and effectiveness; validation case 8

**Files:**
- Create: `engine/src/emsolver/pdn/plane/network.py`, `validation/test_plane_legacy.py`
- Test: `engine/tests/test_plane_network.py`

**Interfaces:**
- Consumes: via-level Z (F, V, V), `Branches` per port, `Decap`, `Vrm`, `z_decap`, `z_vrm`.
- Produces:

```python
def z_board(z_vias: np.ndarray, f: np.ndarray, ports: list[Port], branches: list[Branches]) -> np.ndarray  # (F, P, P)
def z_elements(f, ports, decaps: list[Decap], vrm: Vrm, esl_s=1.0, der_s=1.0) -> np.ndarray   # (F, P) diag, inf for loads
def z_in(zb: np.ndarray, z_el: np.ndarray, load: int) -> np.ndarray            # (F,) Z_LL - Z_LE (Z_EE + Z_el)^-1 Z_EL
def z_terminated(zb: np.ndarray, r_t: float, excite: int) -> tuple[np.ndarray, np.ndarray]  # (F,) Z_in, (F, P) V/I
def effectiveness(zb, z_el, f, load: int, ports, f_cursor: float, f_m1: float | None) -> list[dict]
    # per decap port: {"ref", "dist_mm", "l_eff_h", "share", "dz_removed_ohm"}
```

Decap element per part: ESR + jω·ESL_body·esl_s + 1/(jωC·derate·der_s) (ESL_body from `Decap.esl_body`, or from
`ESL_BY_PKG` when the group has no split; a user-typed total ESL is used whole, with the §4.3 note). L_eff at
f = 1 MHz (static regime) per §5.5. `dz_removed_ohm` by a rank-1 update at M1.

- [ ] **Step 1: Write the failing tests**

```python
def test_legacy_equivalence_uniform_spread():   # validation case 8, 1 %
    # rectangle, every decap spread uniformly over all cells (weights ∝ coverage·h²), far-closure ESL, no branches:
    # |z_in| vs legacy run.py _z_total within 1 % over 1e5..1e9

def test_decaps_at_load_differ_from_legacy():   # documented: spreading no longer in series

def test_removed_rank1_equals_recompute():
def test_z_board_reciprocal():                 # zb == zb.transpose(0, 2, 1) within 1e-12 rel
def test_terminated_matches_closed_form_one_port()
```

- [ ] **Step 2: Verify fail.** - [ ] **Step 3: Implement.** - [ ] **Step 4: Verify pass.**
- [ ] **Step 5: Commit** `pdn.plane: pad ports, element attach, decap effectiveness; legacy-equivalence case`.

### Task 10: Segmentation and multi-cavity references (cases 3, 4, 4b)

**Files:**
- Create: `validation/segmentation.py`, `validation/test_plane_segmentation.py`, `validation/test_plane_multicavity.py`

**Interfaces:**
- Consumes: `cavity.CavityPlane`/modal sum (extended in this file to edge ports: a port along an edge segment uses
  the sinc of the segment length along the edge and the edge position), `z_vias_direct`, `run_dc` (4b).
- Produces (validation only): `segment_z(rects: list[Rect], joints: list[Joint], ports: list[tuple[float, float, float]],
  f: np.ndarray, n_edge: int) -> np.ndarray` — Chadha & Gupta 1981 segmentation; `n_edge` edge ports per joint
  doubled until the result moves < 0.2 %.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("shape", ["L", "T", "notched"])
def test_shape_vs_segmentation(shape):   # Z11, Z21 within 2 % off resonance; resonances within 1 %

def test_two_cavities_stitched_vs_analytic():   # case 4, 3 %: two equal rect cavities sharing a plate,
    # 4 corner stitches; reference = analytic cavity Z matrices joined with plate-segment L

def test_low_frequency_resistance_vs_dc_solver():   # case 4b, 15 %: Re(Z12-ish loop) at 100 kHz vs run_dc resistance
```

- [ ] **Step 2: Verify fail (2D side exists; references new).** - [ ] **Step 3: Implement `segmentation.py`.**
- [ ] **Step 4: Verify pass.** - [ ] **Step 5: Commit** `validation: segmentation and multi-cavity references for the plane model`.

### Task 11: FastHenry composite and multi-pin cases (5, 5b); validation gate

**Files:**
- Modify: `tools/fasthenry/make_cases.py` (cases `bga_2x2`, `bga_4x4`: rail/GND checkerboard via fields at 1.0 mm
  pitch, via-in-pad, 0.3 mm drill, straps tying all rail pads and all GND pads at the pad level, far closure,
  planes 10 × 10 mm), `tools/fasthenry/README.md`, `engine/src/emsolver/pdn/mount_l_cases.json` (generated)
- Create: `validation/test_plane_mount.py`, `engine/src/emsolver/pdn/plane/validated.py`
- Modify: `validation/README.md` (new rows: cases 1-5b, 8)

**Interfaces:**
- Produces: `plane_model_validated() -> tuple[bool, str]` — fail-closed like `mount_l_validated()`: runs (cached per
  process) the small fixed versions of cases 1, 2, 3, 4, 5, 5b and 8 and returns `(False, "<case>: <reason>")` on
  the first failure or any exception; tolerances fixed in code.

Composite (§8 case 5): synthetic board = case geometry (10 × 6 mm planes, 0.8 mm antipads), decap port plus a
zero-impedance short across the cavity at the near-net via (the reference's far closure); L = Im(Z_port)/ω at
100 MHz vs FastHenry; `REQUIRED_CASES` gate, all six reported.

- [ ] **Step 1: Build FastHenry** per `tools/fasthenry/README.md`; generate the two BGA cases
  (`python3 tools/fasthenry/make_cases.py --run --only bga_2x2 bga_4x4`) and record the values in the JSON and README.
- [ ] **Step 2: Write the failing tests** `test_composite_required_cases` (20 %, REQUIRED_CASES),
  `test_composite_all_cases_reported`, `test_bga_fields` (20 %), `test_plane_model_validated_true`,
  `test_gate_fails_closed_on_exception` (monkeypatch a case to raise).
- [ ] **Step 3: Implement `validated.py`.** - [ ] **Step 4: Verify pass.**
- [ ] **Step 5: Commit** `validation: FastHenry composite and BGA cases; plane_model_validated gate`.

### Task 12: `run_pdn_plane`, project setting and pipeline dispatch

**Files:**
- Create: `engine/src/emsolver/pdn/plane/run.py`
- Modify: `engine/src/emsolver/pdn/run.py` (`PdnResult` new fields; `_refine_peaks`/`_sweep` take a
  `z_of(f, esl_s, der_s, eps_s) -> complex array` callable so both models share them; legacy path bit-identical),
  `engine/src/emsolver/project.py` (`RailSpec.plane_model: str = "2d"`, parse/save `plane_model = "cavity"` only
  when not default; `project.open`'s rail carries `plane_model` and the result gains `plane_model_defaulted: [rail
  net]` for rails whose file has no key, which the app uses for its one-time note), `engine/src/emsolver/pipeline.py` (dispatch), `examples/demo/demo.project.toml` untouched
- Test: `engine/tests/test_plane_run.py`, `engine/tests/test_perf.py` (new perf case)

**Interfaces:**
- Consumes: Tasks 2-9, `plane_model_validated`.
- Produces:

```python
@dataclass
class PlaneQuality:
    h: float; h2: float | None; delta: float | None; peak_shift: float | None; converged: bool
    modes: int; guard_err: float; solve_s: float; unknowns: int

# PdnResult gains (defaults keep the legacy constructor valid):
#   model: str = "cavity"                 # "2d" | "cavity"
#   ports: list[dict]                     # {name, kind, ref, xy_mm, layer, n_vias}
#   z_board_key: str | None               # cache key of Z_board (for touchstone / planemap / fullwave)
#   effectiveness: list[dict]             # Task 9 rows at the default cursor (M1 or f_max)
#   quality: PlaneQuality | None
#   legacy_z: np.ndarray | None           # legacy |Z| on the same f, for the A/B curve
#   other_loads: dict[str, np.ndarray]    # |Z| at the other load ports
#   validated: tuple[bool, str] | None    # plane_model_validated()

def run_pdn_plane(board: Board, spec: RailSpec, decaps: list[Decap], vrm: Vrm, z_target: float, f_max: float,
                  f: np.ndarray | None = None, progress: Callable[[dict], None] | None = None) -> PdnResult
```

Behaviour: no cavity → legacy `run_pdn` with its notes (Review Focus 3). Else: `auto_h`, build at h and h/2 (unknown
cap 2e6; skip h/2 with a note when over it or when a branch would go non-passive), modal + guard, sweep via shared
helpers with corners, M3 = first local maximum of the nominal |Z_board| self-term at the sign-off port above 1 MHz.
Cache: module-level LRU (4 entries) of (`ModalModel`, `Branches`, ports) keyed by (board sha256, net, ref_net, h,
ports signature); an element-only change reuses it. `mounts` always computed (§4.3). Progress dicts
`{"phase": "mesh"|"modes"|"sweep"|"converge", "step", "steps"}`.

- [ ] **Step 1: Write the failing tests**

```python
def test_demo_runs_2d():          # model "2d", converged, ports include C* and the load, quality fields set
def test_legacy_switch_bit_identical():   # plane_model="cavity" -> arrays equal to run_pdn on main (golden)
def test_no_cavity_falls_back_to_lumped()
def test_element_only_rerun_uses_cache()  # second run with a changed decap C: < 0.5 s, no build_modal call
def test_project_plane_model_roundtrip()  # absent -> "2d"; "cavity" saved and read back
@pytest.mark.perf
def test_demo_2d_under_5s()
@pytest.mark.perf
def test_8layer_100x80_60_decaps_under_30s()   # synthetic board from validation/cases.py
```

- [ ] **Step 2: Verify fail.** - [ ] **Step 3: Implement.** - [ ] **Step 4: Verify pass** (`-m "perf"` separately, report
  timings in the commit body; if the 30 s case misses, stop and report unknown counts per §9 before any dependency).
- [ ] **Step 5: Commit** `pdn.plane: run_pdn_plane with convergence, cache and the plane_model setting`.

### Task 13: Touchstone export and plane map from the plane model

**Files:**
- Create: `engine/src/emsolver/pdn/plane/touchstone.py`, `engine/src/emsolver/pdn/plane/planemap.py`
- Modify: `engine/src/emsolver/pdn/planemap.py` (dispatch on model)
- Test: `engine/tests/test_plane_touchstone.py`, `engine/tests/test_plane_planemap.py`

**Interfaces:**
- Produces:
  - `write_touchstone(path: Path, f: np.ndarray, zb: np.ndarray, ports: list[dict]) -> None` (`.s{P}p`, header
    `# Hz Z RI R 1`, `! port <i> <name> <kind> x_mm y_mm layer` lines, 15 significant digits, P > 4 wrapped as the
    Touchstone 1.1 rule).
  - `read_touchstone(path: Path) -> tuple[np.ndarray, np.ndarray, list[str]]` (tests and Task 19).
  - `plane_maps(board, spec, decaps, vrm, f_hz: float, n: int) -> list[PlaneMap]` — one per cavity, V per 1 A into
    the sign-off port with elements attached, NaN outside copper; `PlaneMap` gains `cavity: str` and
    `ports_mm: list[tuple[str, float, float]]`.

- [ ] **Step 1: Write the failing tests** `test_roundtrip_15_digits`, `test_header_and_port_comments`,
  `test_wrapping_over_4_ports`, `test_planemap_peak_at_load_rect`, `test_planemap_nan_outside_l_shape`,
  `test_planemap_under_half_second` (perf).
- [ ] **Step 2-4: fail / implement / pass.** - [ ] **Step 5: Commit** `pdn.plane: Touchstone export and per-cavity plane map`.

### Task 14: Findings and report on the port model

**Files:**
- Modify: `engine/src/emsolver/findings.py`, `engine/src/emsolver/report.py`, `engine/src/emsolver/results.py`
- Test: `engine/tests/test_findings.py`, `engine/tests/test_report.py`, `engine/tests/test_results.py`

**Interfaces:**
- Consumes: `PdnResult` new fields, `network.effectiveness`, `z_in`.
- Produces: findings for `model == "2d"` computed through `network` (no `z_cavity` calls on that path):
  - far-cap finding: when a decap's `l_eff_h` ≥ 3 × the median of the three nearest: text
    `"{ref} is {dist:.0f} mm from {load}: its loop to {load} is {eng(l)}H, {ratio:.0f}× the nearest caps. Move it
    closer or add vias at {load}."`;
  - "add k parts" (`_Grown`) adds parts at the port of the group's best-placed existing part (lowest `l_eff_h`);
  - spreading/anti-resonance findings use Z_in and the plane resonances (M3).
  - Report: "Plane model" section (cavities with layers/d/εr/area, ports count, h, convergence, guard error,
    validation state, decap table) and, from Task 19, "Full-wave check" section.
  - Manifest (`results.py`): `plane_model`, `h_m`, `converged`, `plane_validated`, `fullwave` (null until Task 19).

- [ ] **Step 1: Write the failing tests** `test_far_cap_finding_text`, `test_add_parts_uses_best_port`,
  `test_report_plane_section`, `test_manifest_plane_fields`, and keep every legacy-model findings test passing with
  `plane_model="cavity"`.
- [ ] **Step 2-4.** - [ ] **Step 5: Commit** `findings/report: PDN findings and report on the port model`.

### Task 15: RPC: PDN jobs, new fields, Touchstone; goldens

**Files:**
- Modify: `engine/src/emsolver/rpc.py`, `docs/rpc.md`, `engine/tests/data/` goldens, `engine/tests/golden.py` users
- Test: `engine/tests/test_rpc.py`

**Interfaces:**
- Produces RPC methods (documented in `docs/rpc.md`):
  - `pdn.start {board_id, rail}` → `{job_id}`; notifications `pdn.progress {job_id, phase, step, steps}`.
  - `pdn.result {job_id}` (waits) → the `pdn.run` result plus `model`, `ports: [{name, kind, ref, at_mm, layer,
    n_vias}]`, `effectiveness: [{ref, dist_mm, l_eff_h, share, dz_removed_ohm}]`, `quality: {h_mm, h2_mm, delta,
    peak_shift, converged, modes, guard_err, solve_s, unknowns}`, `legacy_z`, `other_loads: {ref: [|Z|]}`,
    `plane_validated: [bool, reason]`, `fullwave: null` (Task 20 fills).
  - `pdn.run {board_id, rail}` = start + wait (unchanged shape plus the new fields; report export uses it).
  - `pdn.effectiveness {job_id, f_hz}` → rows at another cursor frequency (cache hit, ≤ 0.5 s).
  - `pdn.touchstone {job_id, path}` → `{path, ports}`.
  - `pdn.planemap` gains `maps: [...]` per cavity with `cavity` and `ports_mm`; the old top-level fields stay (first
    cavity) for compatibility.
  - PDN jobs share `KEEP_RESULTS`/eviction semantics with DC jobs but in their own `OrderedDict` (2 kept); evicted →
    1004.
- [ ] **Step 1: Write the failing tests** `test_pdn_start_result_progress`, `test_pdn_run_compat_fields`,
  `test_pdn_effectiveness_cursor`, `test_pdn_touchstone_written`, `test_planemap_maps_per_cavity`,
  `test_pdn_job_evicted_1004`.
- [ ] **Step 2-4.**
- [ ] **Step 5: Recapture goldens deliberately** with `plane_model="2d"`; write
  `docs/superpowers/plans/2026-12-18-pdn-plane-solver-goldens.md` with a before/after table (|Z| at M1, M2, M3 and
  verdict per golden board, legacy vs 2D). Commit `rpc: PDN jobs, plane-model fields, Touchstone; goldens recaptured`.

### Task 16: openEMS build tooling, locator and CI job

**Files:**
- Create: `tools/openems/README.md`, `tools/openems/build.sh` (pinned openEMS-Project commit, apt deps:
  `cmake g++ libtinyxml-dev libhdf5-dev libvtk9-dev libcgal-dev libboost-all-dev`, installs to `tools/openems/dist`,
  git-ignored), `engine/src/emsolver/pdn/fullwave/__init__.py`, `engine/src/emsolver/pdn/fullwave/locate.py`
- Modify: `.github/workflows/ci.yml` (job `openems`: ubuntu-latest, cache `tools/openems/dist` keyed on `build.sh`
  hash, build if missing, `EMSOLVER_OPENEMS=tools/openems/dist/bin/openEMS python -m pytest -m openems -v`,
  timeout 60 min), `pytest.ini` (marker `openems`, deselected by default like `perf`/`kicad`), `.gitignore`
- Test: `engine/tests/test_fullwave_locate.py`

**Interfaces:**
- Produces:

```python
@dataclass(frozen=True)
class OpenEms:
    path: Path
    version: str          # first line of `openEMS --version` or the banner

def locate_openems(path: str | None = None) -> OpenEms | None   # explicit path > EMSOLVER_OPENEMS > settings > PATH
def remember_openems(path: Path) -> None     # engine settings file: <user config dir>/copperem/settings.json
def settings_dir() -> Path                   # %APPDATA%\copperem on Windows, $XDG_CONFIG_HOME or ~/.config/copperem
def cache_dir() -> Path                      # %LOCALAPPDATA%\copperem\cache or $XDG_CACHE_HOME/~/.cache copperem

class FullwaveError(RuntimeError): ...       # in fullwave/__init__.py; every full-wave failure the user sees
```

- [ ] **Step 1: Write the failing tests** with a fake executable script that prints an openEMS-like banner:
  `test_explicit_path_wins`, `test_env_var`, `test_remembered_setting`, `test_missing_returns_none`,
  `test_not_executable_returns_none`.
- [ ] **Step 2-4.** - [ ] **Step 5: Build openEMS locally** with `build.sh` (record the time and version in the
  README). Commit `fullwave: openEMS build tooling, locator, CI job`.

### Task 17: Full-wave geometry, mesh and XML writer

**Files:**
- Create: `engine/src/emsolver/pdn/fullwave/geometry.py`, `mesh.py`, `csx.py`
- Test: `engine/tests/test_fullwave_geometry.py`, `test_fullwave_mesh.py`, `test_fullwave_csx.py`

**Interfaces:**
- Consumes: `Board`, `Port` list (Task 3), `Stackup`.
- Produces:

```python
@dataclass
class FwModel:
    metals: list[tuple[str, MultiPolygon, float, float]]  # (layer, copper polygon of net ∪ ref_net, z0, z1), m
    vias: list[tuple[float, float, float, float, float]]  # x, y, side (square of equal perimeter), z0, z1
    dielectrics: list[tuple[float, float, float, float]]  # z0, z1, eps_r, tan_d (board outline extent)
    ports: list[tuple[str, tuple[float, float, float, float, float, float], int]]  # name, box between PEC straps, axis
    straps: list[tuple[str, MultiPolygon, float]]          # PEC straps tying each port's rail / ref pads
    region: tuple[float, float, float, float] | None
    notes: list[str]

def build_fw_model(board: Board, spec: RailSpec, ports: list[Port], region=None) -> FwModel

@dataclass(frozen=True)
class FwMesh:
    x: np.ndarray; y: np.ndarray; z: np.ndarray
    @property
    def cells(self) -> int: ...

def build_mesh(m: FwModel, f_top: float, cell_cap: int = 20_000_000, min_space: float = 20e-6) -> FwMesh
    # raises FullwaveError("... cells: pick a region or a coarser mesh") over the cap

def write_xml(path: Path, m: FwModel, mesh: FwMesh, excite: int, r_t: float, f_top: float, end_db: float = -50
              ) -> None
# FullwaveError comes from pdn/fullwave/__init__.py (Task 16)
```

XML: the structure openEMS's own Python `LumpedPort` produces (excitation box, lumped resistor `R = r_t` in each
port box, voltage and current probe boxes named `port_ut_<i>` / `port_it_<i>`), Gaussian excitation 0-f_top, MUR or
PML boundaries with an air margin, `EndCriteria = 10**(end_db/10)`. To confirm the format: in a scratch directory
outside the repo, write a 1-port case with openEMS's Python bindings and diff its XML; nothing from openEMS is copied
into the repo.

- [ ] **Step 1: Write the failing tests** `test_only_rail_and_ref_copper`, `test_three_cells_per_dielectric`,
  `test_lambda_over_20_xy`, `test_lines_merged_below_min_space`, `test_cell_cap_message`,
  `test_xml_has_ports_probes_excitation` (parse with `xml.etree`), `test_region_crop`.
- [ ] **Step 2-4.** - [ ] **Step 5: Commit** `fullwave: geometry, rectilinear mesh, openEMS XML writer`.

### Task 18: Runner, post-processing and cache

**Files:**
- Create: `engine/src/emsolver/pdn/fullwave/runner.py`, `post.py`, `cache.py`
- Test: `engine/tests/test_fullwave_runner.py`, `test_fullwave_post.py`, `test_fullwave_cache.py`

**Interfaces:**
- Produces:

```python
@dataclass(frozen=True)
class Estimate:
    cells: int; steps: int; runs: int; seconds: float; mcells_per_s: float

def calibrate(exe: OpenEms, threads: int) -> float                  # MC/s from a ~3 s run, cached per exe+threads
def estimate(mesh: FwMesh, f_top: float, runs: int, mcps: float) -> Estimate
def run_excitation(exe: OpenEms, xml: Path, workdir: Path, threads: int, progress: Callable[[dict], None],
                   cancel: threading.Event) -> Path                   # returns workdir with probe files

def read_port(workdir: Path, i: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]   # t, u(t), i(t)
def to_freq(t, u, i, f: np.ndarray) -> tuple[np.ndarray, np.ndarray]                # U(f), I(f)
def z_full(u: np.ndarray, i: np.ndarray) -> np.ndarray     # (F, P, P) Z = V · I⁻¹ from P excitations
def f_lo(t_end: float) -> float                            # 5 / t_end

class FwCache:      # cache_dir()/fullwave/<hash>/exc_<i>.npz ; hash of geometry, stackup, mesh, ports, r_t, f_top
    def key(m: FwModel, mesh: FwMesh, r_t: float, f_top: float) -> str
    def get(key: str, i: int) -> tuple[np.ndarray, np.ndarray] | None
    def put(key: str, i: int, u: np.ndarray, i_: np.ndarray) -> None
```

- [ ] **Step 1: Write the failing tests**
  - `test_to_freq_rc_network`: synthetic u(t), i(t) of a known series RC driven by a Gaussian; Z within 0.5 %.
  - `test_z_full_exact_on_synthetic`: random passive 3-port Z, generate terminated V/I per excitation, recover Z
    to 1e-9.
  - `test_cancel_keeps_finished_runs`: fake executable (sleeps, writes probe files); cancel during run 2 of 3 → run 1
    in cache, process killed within 2 s, job error `cancelled`.
  - `test_crash_reports_stderr_tail`: fake exe exits 1 with stderr → `FullwaveError` containing its last 20 lines.
  - `test_estimate_scales_with_cells_and_steps`.
- [ ] **Step 2-4.** - [ ] **Step 5: Commit** `fullwave: runner with calibration and cancel, probe post-processing, cache`.

### Task 19: Comparison, sign-off envelope, validation cases 6-7

**Files:**
- Create: `engine/src/emsolver/pdn/fullwave/compare.py`, `validation/test_fullwave_rect.py`,
  `validation/test_fullwave_vs_2d.py`, `validation/test_plane_determinism.py`
- Modify: `engine/src/emsolver/pdn/plane/run.py` (accept a full-wave result), `findings.py`, `report.py`,
  `results.py`, `validated.py` (`fullwave_validated()` = case 6 result recorded by the `openems` CI job into
  `engine/src/emsolver/pdn/fullwave/fw_cases.json`, fail-closed when absent or failing)

**Interfaces:**
- Produces:

```python
@dataclass
class FwResult:
    key: str; mode: str            # "quick" | "full"
    f: np.ndarray; f_lo: float
    z_term: np.ndarray | None      # quick: (F,) terminated Z_in at the load; (F, P) V/I
    zb: np.ndarray | None          # full: (F, P, P)
    stale: bool

@dataclass
class Comparison:
    peaks: list[tuple[float, float, float]]   # (f_2d, f_fw, rel diff)
    max_db: float; at_hz: float; passed: bool; causes: list[str]

def compare(fw: FwResult, zb_2d_on: Callable[[np.ndarray], np.ndarray], r_t: float, load: int, f_max: float
            ) -> Comparison                     # quick: 2D with the same terminations; full: Z_board and Z_in
def signoff_curve(f, z_2d, band_2d, fw_zin: np.ndarray | None, f_lo: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]
    # §7.3: max over [f_lo, top] when a current full check exists; else z_2d unchanged
```

- [ ] **Step 1: Write the failing tests**
  - `test_signoff_worse_of_two_above_f_lo` / `test_signoff_2d_below_f_lo` / `test_quick_only_keeps_2d_and_warns` /
    `test_stale_ignored` / `test_disagreement_warn_finding` (WARN text names frequency, dB or % difference and the
    causes in §6.6 order) (unit, no openEMS).
  - `validation/test_fullwave_rect.py` (`@pytest.mark.openems`): 20 × 20 mm, 0.2 mm FR-4 (εr 4.3, tanδ 0.02), two
    ports; resonances within 2 %, |Z| within 1 dB off resonance vs analytic (`cavity.py`, full_zs) with the same
    terminations; writes `fw_cases.json`.
  - `validation/test_fullwave_vs_2d.py` (`@pytest.mark.openems`): L-shape 30 × 30 mm minus 15 × 15 mm, and a
    30 × 20 mm plane with a 10 × 1 mm slot: §6.6 thresholds.
  - `validation/test_plane_determinism.py`: two runs → bit-identical Z_board.
- [ ] **Step 2-4** (openEMS cases locally with the Task 16 build; record runtimes).
- [ ] **Step 5: Commit** `fullwave: comparison, worse-of sign-off, validation vs analytic and 2D`.

### Task 20: RPC for the full-wave check

**Files:**
- Modify: `engine/src/emsolver/rpc.py`, `docs/rpc.md`
- Test: `engine/tests/test_rpc_fullwave.py` (fake openEMS executable)

**Interfaces:**
- Produces:
  - `pdn.fullwave.locate {path?, remember?}` → `{found, path, version}`.
  - `pdn.fullwave.estimate {job_id (a pdn job), mode: "quick"|"full", region_mm?}` → `{cells, steps, runs, seconds,
    f_lo_hz, cached_runs}`.
  - `pdn.fullwave.run {job_id, mode, region_mm?}` → `{fw_job_id}`; notifications `pdn.fullwave.progress {fw_job_id,
    run, runs, step, steps, eta_s}`; one full-wave job at a time per engine (second → -32602 "a full-wave check is
    already running").
  - `pdn.fullwave.cancel {fw_job_id}` → `{cancelled}`.
  - `pdn.fullwave.result {fw_job_id}` (waits) → `{mode, f, f_lo_hz, z_fw, comparison: {peaks, max_db, at_hz, passed,
    causes}, signoff: {f, z, z_lo, z_hi, source: ["2d"|"fullwave" per f]}, validated: [bool, reason]}`.
  - `pdn.result` and `report.export` take an optional `fw_job_id` and apply §7.3.
- [ ] **Step 1: Write the failing tests** `test_locate_remember`, `test_estimate_counts_cached_runs`,
  `test_run_progress_and_result`, `test_second_run_rejected`, `test_cancel`, `test_report_names_sources`.
- [ ] **Step 2-4.** - [ ] **Step 5: Commit** `rpc: full-wave check methods`.

### Task 21: App: types, fake transport and store (jobs, progress, new fields)

**Files:**
- Modify: `app/src/engine/types.ts`, `app/src/engine/fakeTransport.ts`, `app/src/store/store.ts`
- Test: `app/src/store/store.test.ts` (or the existing store test file), `app/src/engine/rpc.test.ts`

**Interfaces:**
- Produces in the store: `runPdn()` uses `pdn.start` + `pdn.progress` + `pdn.result` (progress shown like DC);
  `pdn.result` keeps `job_id`; new state `fullwave: { openems?: {found, path, version}; estimate?; running?: {fwJobId,
  run, runs, step, steps, etaS}; result?; error?; stale: boolean }` with actions `locateOpenEms(path?)`,
  `estimateFullwave(mode)`, `runFullwave(mode)`, `cancelFullwave()`; full-wave result goes stale with the board like
  `pdn`. Compare (store line ~1522) keeps using `pdn.run`.
- [ ] **Step 1: Write the failing tests** `runPdn uses start/result and records progress`, `fullwave run updates
  progress and result`, `fullwave result goes stale on board change`, `cancel clears running`.
- [ ] **Step 2-4** (`npm --prefix app test`). - [ ] **Step 5: Commit** `app: PDN jobs and full-wave state`.

### Task 22: App: PDN tab curves, port selector, run quality, plane map, Touchstone

**Files:**
- Modify: `app/src/views/PdnView.tsx`, plot styles in `app/src/plots/`
- Create: `app/src/views/pdn/RunQuality.tsx`
- Test: `app/src/views/PdnView.test.tsx`, `app/e2e/app.spec.ts` (PDN section)

Requirements (§7.1): sign-off curve solid; legacy dashed (label "Legacy (lumped + rectangle)"); full-wave as a
third curve only over [f_lo, top] with that band shaded, labelled "Full-wave (openEMS)", hidden when stale with the
stale badge; port selector listing the load ports (sign-off port first, marked); run-quality block (h, h/2, Δ,
converged, guard error, unknowns, solve time; full-wave cells and f_lo when present); "Export Touchstone…" next to
report export (save dialog, `pdn.touchstone`); plane map selector per cavity with port markers (decaps hollow
circles, loads filled squares, VRM triangle), linked to the cursor. One-time note when a project opens with
`plane_model` defaulted ("PDN numbers now come from the plane model; the legacy curve is shown for comparison").
Docked layout rules unchanged (no page scroll, panels scroll internally).

- [ ] **Step 1: Write the failing tests** (Vitest): `renders legacy dashed and full-wave band`, `port selector
  switches curve`, `run quality shows h and converged`, `touchstone export calls pdn.touchstone`, `planemap cavity
  selector`; e2e: PDN tab screenshot `task-22-pdn-plane` at 1600 × 1000 with the demo board.
- [ ] **Step 2-4** (`npm --prefix app test`, `npm --prefix app run e2e -- --grep PDN`).
- [ ] **Step 5: Commit** `app: PDN plane-model curves, port selector, run quality, Touchstone`.

### Task 23: App: decap effectiveness table and full-wave panel

**Files:**
- Create: `app/src/views/pdn/DecapTable.tsx`, `app/src/views/pdn/FullwavePanel.tsx`
- Modify: `app/src/views/PdnView.tsx`
- Test: `app/src/views/pdn/DecapTable.test.tsx`, `app/src/views/pdn/FullwavePanel.test.tsx`, e2e

Requirements: decap table columns Ref, Value, Distance (mm), L_eff to load (pH), Share @ cursor (%), ΔZ if removed
(mΩ); sortable; row click cross-probes (board view select + KiCad link as existing parts do); share column follows
the cursor via `pdn.effectiveness`. Full-wave panel: openEMS status (found/version/path, "Locate…" button, install
help text naming the Windows release zip and the Linux build script), mode Quick / Full, estimate (cells, runs, wall
time, cached runs), Run, progress (run i of n, ETA), Cancel, comparison table (peaks 2D vs full-wave, max dB, verdict
PASS/FLAG with causes), sign-off source note ("Sign-off uses the worse of 2D and full-wave above 14 MHz").
- [ ] **Step 1: Write the failing tests** `sorts by L_eff`, `row click selects part`, `share follows cursor`,
  `missing openEMS shows install help`, `estimate then run then cancel`, `shows comparison verdict`; e2e with the fake
  transport.
- [ ] **Step 2-4.** - [ ] **Step 5: Commit** `app: decap effectiveness table and full-wave panel`.

### Task 24: Whole-branch verification and PR

- [ ] **Step 1:** `python -m pytest -q` (engine + validation), `python -m pytest -m perf -v`, `python -m pytest -m
  openems -v` (local openEMS build), `npm --prefix app test`, `npm --prefix app run e2e`; all green.
- [ ] **Step 2:** `python -m emsolver run examples/demo/demo.project.toml -o out/demo` and the KiCad 10 demo; attach
  the report HTML and the goldens before/after table.
- [ ] **Step 3:** Push `pdn-planes`; open PR → main with body in `/mnt/project-files/em-solver/docs/pr/pdn-planes.md`
  (no Claude attribution); Daniel merges.
