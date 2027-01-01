# Engine JSON-RPC interface

`emsolver serve` speaks JSON-RPC 2.0 over stdin/stdout, one JSON object per line. The desktop
app starts it as a sidecar; the KiCad bridge talks to the app, not to the engine. The link to a
running KiCad is a separate process, `emsolver link` (see [Link process](#link-process)).

Units: geometry in **mm**, drop maps in **mV**, current density in **A/mm**, everything else SI.
Arrays of map data are base64-encoded little-endian float32, row-major `(ny, nx)`; NaN = no copper.
`dc.result.delta` is the change of the worst drop at the last genuine refinement (h → h/2); it is `null`
when the cell limit stopped refinement before any such step, and `converged` is then `false`. When that change stays at
2 % or more after h/4 and the fine-grid check (engine `dc/local.py`) settles the drop, `converged` is `true`, `delta` is
the check's, and a `caution` warning gives both figures. `dc.progress` then has a step 4 of 4.

## Methods

| Method | Params | Result |
|---|---|---|
| `engine.version` | — | `{version}` |
| `board.open` | `{path, live?: bool}` | `{board_id, live, sha256, layers, nets, warnings, outline_mm, stackup: [{name, thickness_mm}] (copper layers, F.Cu first, same order as layers), footprints: [{ref, value, lib_id, layer, at_mm, angle_deg, bbox_mm, uuid}]}` (`path` is a `.kicad_pcb` or a zstd-compressed `.kicad_pcb.zst` (text, at most 512 MiB decompressed; a corrupt or oversized one is 1002); `sha256` is the full hash of the board text (UTF-8), `board_id` is its first 12 hex digits. `live: true` (default false; a non-boolean is -32602) marks a board read from a running KiCad that may hold unsaved edits, and a compressed board (a name ending `.zst`, as `.kicad_pcb.zst`: snapshots are the only compressed boards CopperEM writes) is always live, whatever `live` says and also when `project.open` opens it: its `board_id` is `live-` + the 12 digits, so a file open and a live open of the same text are two boards; a result solved on it is never signed off (verdict `NOT SIGNED OFF`, reason `solved live from KiCad (board not saved)`, unless `FAIL`) and its report's `Source` row reads `LIVE from KiCad (unsaved edits possible), snapshot <file name>`, else `KiCad board file`) (`uuid` on footprints, tracks, vias, pads and arcs is the item's KiCad uuid, `""` when the file has none, `tstamp` of older files counts; `bbox_mm` = `[x0, y0, x1, y1]`, pad bounds + 0.25 mm; no pads: `at_mm` ± 0.5) |
| `board.close` | `{board_id}` | `{closed}`: drops the parsed board; `closed` is false when the id was not open (unknown or already closed) |
| `project.open` | `{path}` | `{path, board: <board.open result>, board_path (absolute, the value `project.save` takes as `board`), rails: [<rail>], overrides: {net: cls}}` (the board path in the project file is resolved relative to it; `rail` is the same shape `dc.run` takes: `net, ref_net, voltage, ripple_pct, budget_pct, load_step_a, fmax_hz, temp_c, source: {ref}, sinks: [{ref, current_a, min_a?, assumed?}] (`assumed`: see "Assumed load currents" below; `min_a`: the lowest current, read by the power tree only; absent = 0), port: {ref}`, plus `vrm: {r_ohm, l_h, source}` and `decap: [...]` when present, `return_source: {ref}` when given, `gnd_in_budget: true` / `computed_mount_l: true` when on (absent = off), and `local_two_pad: false` on every rail when the project's `[pdn]` table sets `local_two_pad = false` (absent = on; a `[[rail]]` table holding the key, a `[pdn]` key other than it or a value that is not true or false is an invalid project)), `view3d: {rail?, region_mm?, z_scale?, show?: {current, return, loops}, return_mode?: "rail"\|"all", peeled?, ...}` or `null` (the project's `[view3d]` table; keys the engine does not know are kept as they are), `tree` (see "Power tree" below) only when the project has a `[tree]` table, and `si` (see "Signal integrity" below) only when it has an `[si]` table, and `jumpers` only when it has a `[jumpers]` table. Missing file: 1002; invalid project: -32602 |
| `project.save` | `{path, board, rails, overrides, view3d?, tree?, si?, jumpers?, create?}` | `{path, sha256}`. With `create: true` a file already at `path` is never overwritten (1002). `board` is the board file: an absolute path (as `project.open` returns it) is written relative to the project file with forward slashes (`boards/main.kicad_pcb`, `../main.kicad_pcb`), and stays absolute only when no relative path exists (another Windows drive); a relative path is taken as relative to the project file and written with forward slashes. `view3d` (optional, the shape `project.open` returns; null or absent writes no `[view3d]` table) is validated and written with its unknown keys. `tree` (optional, the shape `project.open` returns) is written as the `[tree]` table and makes the file `version = 2`, which a CopperEM without the power tree refuses to open instead of ignoring the tree; without it the file stays `version = 1`. `si` (optional, the shape `project.open` returns) is written as the `[si]` table and makes the file `version = 3`, with or without a tree. A sink with `assumed` makes it `version = 4`. `jumpers` is written as the `[jumpers]` table and does not change the version. A rail's `local_two_pad: false` (a boolean, as `project.open` returns it) is a project setting: when any rail has it, the file gets a `[pdn]` table with `local_two_pad = false` after `[classify.overrides]` (so every rail is off when it is opened again), and no `[pdn]` table otherwise. Every rail (and `view3d`) is validated first (-32602 on failure, an existing file is left untouched); the file is written atomically |
| `board.geometry` | `{board_id, layer}` | `{layer, nets: {net: [{outer, holes}]}, tracks: [{net, start: [x, y], end: [x, y], width, uuid}], vias: [{net, at: [x, y], d, drill, layers: [from, to], uuid}], pads: [{ref, number, net, poly, uuid}], zones: [{net, rings}], arcs: [{net, points, width, uuid}]}` (mm; `tracks` are the ones on this layer, `vias` are every via on the board (not filtered by layer; `layers` are its two end layers), `pads` have copper on the layer, one entry per polygon part so a custom pad with disjoint parts appears once per part, `zones` are the filled rings, `arcs` are tessellated to 1 µm) |
| `nets.classify` | `{board_id, overrides?, netclasses?}` | `[{net, cls, rule, reason, confirmed}]` (`netclasses` is `{net: KiCad net class name}`; a non-object or non-string value is -32602. Rule 7 maps the class name, case-insensitively, to the first matching class of `power` `(pwr\|power\|supply\|vcc\|vdd\|rail\|^\+?\d+v)`, `switching` `(^sw\|switch)`, `rf` `(^rf\|antenna)`, `high_speed` `(ddr\|usb\|pcie\|eth\|mipi\|hdmi\|lvds\|diff\|hs\|\d+\s*r?ohm\|imped)`, `analog` `(analog\|^an_\|adc\|sense\|vref)`, with reason `KiCad net class '<name>'`; it runs after overrides and before rules 1 to 6, and `Default` or a non-matching name falls through) |
| `rails.suggest` | `{board_id, overrides?, netclasses?, jumpers?}` (as `nets.classify`; `jumpers`: see "Jumpers" below) | `{rails: [{net, ref_net, voltage, voltage_reason, source, source_reason, sources: [{ref, value, reason, on_ref_net, return_ref, return_reason}], loads: [{ref, value, kind, reason, pads, on_ref_net, likely, current, feeds, switching}], returns: [{ref, value, reason}], jumpers: [{ref, value, other, drawn, state, set_by_user, conflict, ways, board}]}], skipped: [{net, reason}]}`: suggested setups for the nets of class `power` (grounds aside), for the user to check; nothing in it is confirmed. A load's `current` is a starting value, `{amps, basis: "datasheet"\|"assumed", why}`, never a confirmed one (`amps` `null`: no safe number, `why` says what to look up; `current` `null`: nothing to go by); a sink made from it must carry `assumed` (see "Assumed load currents" below). `feeds`: the nets the part passes the supply on to or makes from it, whose loads are its current; `switching`: it converts (power in = power out / efficiency). `voltage` is `null` when the net name gives none or more than one, `source` is `null` when several parts could feed the net none looks like a supply, or the board does not show whether a converter's inductor feeds the net (buck) or draws from it (boost) (the `_reason` says which), `ref_net` is `null` when no part of the net is on a ground. `sources` is best first; `loads` is best impedance port first and still lists the source; `kind` is `chip`, `regulator`, `connector`, `link` (a bead, 0R link, ... that passes the supply on) or `other`; `likely` is false for a part that probably draws no supply current there; `on_ref_net`: the part has a pad on `ref_net` (a load without one stops the GND return solve; a source without one needs a `return_source`). `return_ref`: for a source without one, the part suggested as `return_source` (the regulator behind the inductor or series part, or the connector the supply enters at), `null` when the board does not decide (`return_reason` says why). `returns`: the parts to choose a return source from, regulators and connectors with a pad on `ref_net`, suggested ones first. `skipped`: power nets with no suggestion |
| `board.compare_stackup` | `{board_id, stackup}` | `{same, differences: [string]}`: `stackup` is the `layers` list of `link.stackup`, KiCad order, each `{name, type: "copper"\|"dielectric"\|"other", thickness_mm, parts: [{thickness_mm, epsilon_r, loss_tangent}]}` (`thickness_mm` needed for copper, `parts` for dielectric; bad shape is -32602). Copper layers are matched by name and order (a different list is one difference, `copper layers differ: F.Cu, In1.Cu, In2.Cu, B.Cu in the board file, F.Cu, B.Cu in KiCad`, and nothing else is compared); then copper thickness (±0.5 µm, `B.Cu: thickness 35.0 µm in the board file, 18.0 µm in KiCad`) and each dielectric between two copper layers, combined with the importer's own rule (thickness ±0.5 µm, εr ±0.005, tan δ ±1e-4, e.g. `dielectric between F.Cu and In1.Cu: εr 4.30 in the board file, 4.10 in KiCad`) |
| `dc.run` | `{board_id, rail, transient?}` | `{job_id}`, then `dc.progress` notifications `{job_id, phase, step, steps, h}` (`h`: the next solve's cell size, in metres). Every job solves the rail and, beside it in the same job, the rail's GND return (`phase`: `"rail"` or `"return"`; each phase counts its own `step` of `steps`, and the two phases' notifications interleave) |
| `dc.result` | `{job_id}` (waits for the job) | `{converged, delta, h_mm, max_drop_v, band_v, budget_v, passed, load_drops, pad_drops, grid: {x0_mm, y0_mm, h_mm, nx, ny, layers}, drop_mv: [b64 per layer], j_a_per_mm: [b64 per layer], warnings, via_current_max_a, vias: [{name, at_mm, net, from_layer, to_layer, current_a, connected, limit_a, uuid}], findings: [<finding>], return, return_error, budget_mode, load_total_v, current_layers}` (see "GND return" and "Current maps" below) |
| `fix.start` | `{job_id}` (a finished DC job, or the tree's job for a power tree) | `{job_id}`, then `fix.progress` notifications `{job_id, step, steps, text}` |
| `fix.result` | `{job_id}` (waits for the job) | `{fixes, left_out, together}` (see "Suggested fixes" below) |
| `cap.start` | `{job_id}` (a kept PDN job of the plane model, else 1001) | `{job_id}`, then `fix.progress` notifications `{job_id, step, steps, text}` (`step` 0 while it looks for room) |
| `cap.result` | `{job_id}` (waits for the job) | `{load, worst_ohm, target_ohm, caps, fixes, together}` (see "Capacitor help" below) |
| `dc.layer_map` | `{job_id, layer, kind: "current" \| "rise", of?: "rail" \| "return"}` (a finished DC or tree job) | `{kind, layer, x0_mm, y0_mm, h_mm, nx, ny, values: b64, max}` (see "Current maps" below) |
| `dc.gnd_combined` | `{board_id, job_ids: [str]}` (waits for running jobs) | `{included: [rail net], skipped: [{rail, reason}], load_rise_v: {ref: V}, grid: {x0_mm, y0_mm, h_mm, nx, ny, layers} \| null, j_a_per_mm: [b64 per layer], rise_mv: [b64 per layer], ref_part: str \| null, vias: [{name, from_layer, to_layer, current_a, connected}], findings: [<finding>]}`: the GND returns of the given DC jobs added together, for information only (see "Combined GND rise" below). Evicted, failed and unknown job ids are listed in `skipped`, never an error |
| `tree.detect` | `{board_id, overrides?, netclasses?, supply_ref?}` | `{tree: <tree> \| null, supplies: [{ref, net, voltage, reaches}], reasons: {"<ref>\|<net it feeds>": str}, questions: [str], alternatives: [str]}`: the power tree read from the board, for the user to check (see "Power tree" below). Nothing in it is confirmed, and an efficiency or a resistance is never filled in. `supplies`: the parts that could be the supply, the one most of the board hangs on first (`reaches`: nets behind it); `supply_ref` picks another. `tree` is `null` when none looks like one |
| `tree.check` | `{board_id, tree, rails, overrides?, netclasses?}` | `{error: str \| null, missing: [str], idle: [{ref, net}], open: [{ref, net, label, reason}], fingerprints: {"<ref>\|<net it feeds>": str}, changed: [{ref, net}]}`: what keeps the tree from being solved (`error`, `missing`) or signed off (`open`, `changed`, and any part with `confirmed: false`). `open`: converter outputs and likely loads on this ground, on nets of the tree or not; nothing is solved |
| `tree.run` | `{board_id, tree, rails, overrides?, netclasses?}` | `{job_id}`, then `tree.progress` notifications `{job_id, step, steps, text}`. The set-up is checked on the call itself (1001) |
| `tree.result` | `{job_id}` (waits for the job) | `{tree, temp_c, supply_a, converters, links, rails, warnings, dc_job_ids: {net: job_id}, layers, findings}`; each of `dc_job_ids` is a DC job for `dc.result`, `view3d.scene` and `report.export` |
| `pdn.start` | `{board_id, rail}` | `{job_id}`, then `pdn.progress` notifications `{job_id, phase, step, steps}` while the plane model runs (`phase`: `"mesh"`, `"modes"`, `"sweep"`, `"converge"`, each counting its own `step` of `steps`; a phase may come again, e.g. `modes` and `converge` for a refined mesh; a run on the legacy model or a cache hit sends fewer or none). The rail is checked on the call itself (1001 as `pdn.run`). The job is kept as DC jobs are, apart from them (see "PDN jobs and the plane model" below) |
| `pdn.result` | `{job_id, fw_job_id?}` (waits for the job) | the `pdn.run` result of the job. Evicted: 1004; unknown: -32602; a job that failed returns its error. With `fw_job_id` (a kept full-wave check, waited for; one that failed or was cancelled returns its error, 1007 or 1008), the result with that check applied (spec §7.3: compared, and a current full check signing off with the 2D model; see "Full-wave check" below) |
| `pdn.run` | `{board_id, rail}` | `{f, z, z_lo, z_hi, z_target, f_max, markers: {M1, M2, M3}, unconfirmed, warnings, decaps: [{name, n, c, esr, esl, derate, source, confirmed, unconfirmed_fields, refs, esl_body, mounts}], mounts: [<mount>], mount_validated: [bool, reason], share: {name: [\|share\| per f]}, z_elem: {name: [\|Z\| per f]}, findings: [<finding>], hold: [string], model, ports: [{name, kind, ref, at_mm, layer, n_vias, connection, relief, plate_pads?, path_mm?, path_r_ohm?, path_l_h?, entries?, shared_with?, local_h?, local?}], effectiveness: [{ref, dist_mm, l_eff_h \| null, share, dz_removed_ohm}], quality: {h_mm, h2_mm, delta, peak_shift, converged, modes, guard_err, solve_s, unknowns} \| null, legacy_z: [\|Z\| per f] \| null, other_loads: {ref: [\|Z\| per f]}, plane_validated: [bool, reason] \| null, fullwave: null}` (`fullwave` is an object only in a result with a full-wave check applied: `pdn.result` with `fw_job_id`): `pdn.start` and `pdn.result` in one call (the same run and result) whose job is not kept: it evicts no kept PDN job, and `pdn.effectiveness`, `pdn.touchstone` and `report.export` cannot name it. `hold` is described below the table of markers; the fields from `model` on in "PDN jobs and the plane model" |
| `pdn.effectiveness` | `{job_id, f_hz}` | `{f_hz, effectiveness, note}`: the kept job's `effectiveness` rows with `share` at another cursor frequency `f_hz` (`l_eff_h` at 1 MHz as in the job; `dz_removed_ohm` the job's own: it does not depend on the cursor). From the job's cached plane model, no plane solve (at most 0.5 s). `f_hz` must not lie below the job's first frequency (else -32602); above the job's top (e.g. the cursor on an applied full check's longer sweep) the rows are at the top, returned as `f_hz`, and `note` says so. On a run swept with direct solves Z_board is at hand only at the frequencies the run evaluated and kept: the rows are at the nearest of them, returned as `f_hz`, and `note` says which frequency, how far it is from the one asked for (in %), and, when the run kept Z_board at only some of its frequencies (see below), how many (both notes joined by "; "; with neither, `note` is `null`); when Z_board at 1 MHz (`l_eff_h`) was not kept: -32602 saying so (running it again keeps the same frequencies). A legacy-model job: -32602; evicted job, or its plane model no longer cached: 1004 |
| `pdn.touchstone` | `{job_id, path}` | `{path, ports}`: writes the kept job's port matrix Z_board on its frequencies `f` as a Touchstone file (`# Hz Z RI R 1`, 15 significant digits, one `! port <i> <name> <kind> <x_mm> <y_mm> <layer>` comment line per port) and returns the path written and the job's `ports`, in the file's (and the matrix's) order. The extension is `.s<P>p` for `P` ports: a `.s<n>p` extension in `path` is set to it, any other name gets it added (`z` gives `z.s8p` for 8 ports). Parent directories are created; the file is written atomically (a temporary file in the same directory, then rename); a path that cannot be written: 1002 naming it. A run swept with direct solves that kept Z_board at only some of its frequencies (see below) gets no file: -32602 `... only <n> of its <m> frequencies are held ...` (a file on a subset of `f` is never written; running it again keeps the same frequencies). A legacy-model job: -32602; evicted job, or its plane model no longer cached: 1004 |
| `view3d.scene` | `{board_id, rail, region_mm?: [x0, y0, x1, y1], dc_job_id?}` (waits for a running job) | `{stackup, region_mm, layers, vias, decaps, findings, empty_reason, dc_status, stale_keys: {dc_job_id}, bytes}`: the focused 3D scene of one rail and its `ref_net` in a board region, coloured by the kept DC job `dc_job_id` when given (see "Focused 3D scene" below). Bad `region_mm`: -32602; evicted job: 1004; over 25 MB: 1006 |
| `pdn.planemap` | `{board_id, rail, f_hz, n?}` | `{f_hz, x0_mm, y0_mm, h_mm, nx, ny, z_ohm: <b64 float32 (ny, nx)>, port_mm, z_port_ohm, maps: [{cavity, x0_mm, y0_mm, h_mm, nx, ny, z_ohm, port_mm, z_port_ohm, ports_mm: [{name, at_mm}]}]}`: \|V\| over the plane per 1 A into the port at `f_hz` (`n` cells across the longer side, default 96, 1 to 1024), on the rail's `plane_model`. `maps` has one map per cavity (the legacy model: one, `cavity` `""`, `ports_mm` `[]`); the top-level fields are those of `maps[0]`. No plane pair: 1001 `no plane pair for <net>/<ref_net>` |
| `report.export` | `{board_id, rail, dc_job_id, pdn_job_id?, fw_job_id?, path, project_name?, overrides?}` | `{path, verdict, warn_findings}`: writes the sign-off report (one self-contained HTML page, A4 print layout) to `path`. Uses the kept DC result of `dc_job_id` (1004 if it was evicted, as `dc.result`) and the kept PDN job `pdn_job_id` (a `pdn.start` job: its result as `pdn.result` gives it, waited for when still running, nothing solved again; 1004 if it was evicted, -32602 if unknown, of another board or of a rail whose settings differ, as `dc_job_id`). Without `pdn_job_id` it runs the PDN of `rail` as `pdn.run` does (on its `plane_model`) and keeps no job. `verdict` is `PASS`, `FAIL` or `NOT SIGNED OFF`; `warn_findings` counts the findings of severity `warn`. `overrides` are the project's class overrides (`{net: cls}`, default none): the rail net's class is confirmed only by an override. `project_name` defaults to the board file's name without extension. With `fw_job_id` (a kept full-wave check) the PDN result is the one with that check applied, as `pdn.result` with `fw_job_id` gives it: the report's full-wave section names which engine set each part of the sign-off curve (spec §7.3) |
| `pdn.fullwave.locate` | `{path?, remember?: bool, reset?: bool}` | `{found, path, version, builtin, builtin_available}`: finds openEMS (see "Full-wave check" below) |
| `pdn.fullwave.estimate` | `{job_id, mode: "quick"\|"full", region_mm?, time_limit_s?}` (waits for the PDN job; may take a minute the first time) | `{job_id, mode, time_limit_s, default, why, presets: [<row>], cells, steps, runs, seconds, f_lo_hz, cached_runs}`: the check's estimate per mesh preset and the preselected one |
| `pdn.fullwave.run` | `{job_id, mode, preset?, time_limit_s?, region_mm?}` | `{fw_job_id}`, then `pdn.fullwave.progress` notifications `{fw_job_id, preset, phase, run, runs, excite, step, steps, eta_s, cached}`. One check at a time per engine: a second is -32602 `a full-wave check is already running (<fw_job_id>): ...` |
| `pdn.fullwave.cancel` | `{fw_job_id}` | `{cancelled}`: true when the check was still running (its result is then the error 1008 `cancelled`), false when it had finished. Answered at once, never queued behind other requests |
| `pdn.fullwave.result` | `{fw_job_id}` (waits for the check) | `{fw_job_id, job_id, mode, preset, time_limit_s, capped, rung_down, f_lo_hz, f_top_hz, ports, runs, cells, r_t, f, z_fw, comparison, signoff: {f, z, z_lo, z_hi, source}, validated, used, notes, seconds}`. Evicted: 1004; unknown: -32602; a check that failed returns its error (1007), a cancelled one 1008 |

Opened boards stay in the engine (each holds the parsed board and its geometry index) until `board.close`. The app
closes the board it replaced once the new one is loaded (the same file re-opened after it changed on disk, or another
project or board opened); a later call naming a closed board fails with -32602
`board_id '<id>' was closed (board.close): open the board again`. Opening the same content again gives the id back.

`board.geometry` builds each net's copper from that net's own shapes (indexed by layer and net once per board), so
opening a board is linear in its size; on a 4000-net, 50 000-track, 8-layer board the geometry of all layers is about
320 MB of JSON, so a transport must not assume small lines.

The server keeps the results of the **2** most recently finished or fetched DC jobs, plus every
job still running; older results are dropped (each holds full-resolution maps) and `dc.result`
for them returns error 1004. Fetch a result before starting two more runs if it is still needed.
PDN jobs (`pdn.start`) are kept by the same rule, apart from the DC jobs: the **2** most recently finished or fetched
(`pdn.result`, `pdn.effectiveness`, `pdn.touchstone`, `report.export` as its `pdn_job_id`) plus every job still
running; each of these for an evicted one returns 1004. A DC run never evicts a PDN job, nor the other way round;
`pdn.run`, and `report.export` without `pdn_job_id`, keep no job.

`dc.run` with `transient: true` (boolean, default `false`; anything else: -32602) starts a job whose result is for
one `dc.result` call only (a read-only comparison): the job never takes one of the 2 kept slots, so it evicts no
kept result, and its GND return never replaces the rail's latest return used by `dc.gnd_combined`. Once `dc.result`
has returned it (or its error), later `dc.result` calls for it answer 1004; `view3d.scene`, `report.export` and
`dc.gnd_combined` do not serve a transient job (unknown before that fetch, evicted after it). At most 2 finished,
never-fetched transient jobs are kept; older ones are dropped and answer 1004.

### GND return (`dc.result`)

Each DC job also solves the rail's reference net (`ref_net`) as a DC network with the same solver and mesh loop: the
source's pads on the reference net held at 0 V, each load's pads on the reference net drawing that load's current.
With `return_source: {ref}` in the rail, that part's pads are the 0 V instead of the source's: a buck's output inductor or
a 0R link has no pad there. It is normally the regulator that makes the supply. All of the load current is taken back into
it, which reads the rise slightly high, never low (`dc/return_net.py` has the argument). A `return_source` that is not on
the board, has no pad on `ref_net`, is a capacitor (no direct current) or is a sink of the rail is a setup error (1001).
`return.source_ref` below names the part used.

- `return`: `null` when not solved, else `{net, source_ref, converged, delta, h_mm, grid: {x0_mm, y0_mm, h_mm, nx, ny, layers},
  j_a_per_mm: [b64 per layer], load_rise_v: {ref: V}, pad_rise_v: {"U1.B2": V}, vias: [same shape as the rail's
  vias], warnings}`. Rises are magnitudes (>= 0). Via `current_a` is signed in the **physical return direction**
  (positive from `from_layer` to `to_layer`). Its warnings are the solver's, worded for the return
  (`GND return: mesh not converged: max GND rise changed ...`), then the return's own notes (e.g.
  `GND return: findings unavailable: ...` when its via limits cannot be computed; such a note never goes into the
  rail's top-level `warnings`).
- Top-level `warnings` with `"rail+return"` and a solved return: after the rail's own warnings, the return's
  `unvalidated` notes (worded `GND return: ...`; a non-converged return always has one), so a client reading only the
  top-level `converged`/`warnings` sees that the budget rests on an unvalidated return. With `"rail"` the top level
  is the rail's alone.
- `return_error`: `null`, or why the return was not solved (a source or load with no pad on the reference net, naming
  the part; reference copper not connected; an internal error as `<Type>: <message>`). The rail result is always
  returned whole.
- `budget_mode`: `"rail"` (the rail's `gnd_in_budget` is off or absent: every number, `passed` and `findings` are
  exactly as without the return) or `"rail+return"` (on).
- `load_total_v`: `{ref: rail drop + GND rise from this rail's own return}` with `"rail+return"` and a solved return;
  `null` otherwise.
- `passed` with `"rail+return"`: every load's `load_total_v` within `budget_v`; `false` when the rail drop alone
  already exceeds it; otherwise, without a solved return, `null` (not evaluated, never the rail drop alone).
- Findings with `"rail+return"` and a solved return: `GND-RISE` (fail, prefix `IR`) for each load that passes on its
  rail drop alone but fails with its own GND rise (`why` gives both parts and the total, `net` is the reference
  net), and `VIA-CURRENT` on the return's vias with `(return)` at the end of the title.

### Current maps (`dc.layer_map`)

`kind: "current"`: per cell, the current as a share of what IPC-2221 allows the copper there for a 10 K rise (1 is the limit, NaN
is no copper), with a disc at each via for its barrel's own share. The width is that of the widest circle that fits in the copper
around the cell, and the current is the mean density over it times that width. A tree job: every net of the tree on one map.
`kind: "rise"`: the voltage (V) of the return net above its reference: the source's ground pads, or the supply's for a tree job.
`of: "return"` takes the rail's ground instead of the rail; a tree job ignores it. `max` is the highest value.

`current_layers: {rail: [{layer, max_share}], return: [...]}` in `dc.result`, and `layers: [{layer, max_share}]` in `tree.result`, give the
highest share per layer without fetching a map. `tree.result.findings` are the `VIA-CURRENT` and `COPPER-CURRENT` findings of the
tree's nets that are no rail of the project; the other nets' are in their rail's `dc.result`.

`COPPER-CURRENT` (always `warn`): a neck that carries more than its limit, one finding per place, at most 10 per net with the worst first.
IPC-2221 is a rule for long tracks, so a short neck runs cooler than it says.

### Suggested fixes (`fix.start`)

For each place over a current limit, the 8 worst (`left_out`: how many more), a change made on a copy of the board and solved again on the
same mesh with the same currents. `fixes: [{id, kind: "vias" | "copper", text, net, layers, at_mm, fits, partial, share_before,
share_after, load, drop_before_v, drop_after_v, takes_from, vias: [{at_mm, diameter_mm, drill_mm}], copper: [{layer, ring_mm}], items}]`.
`share_*`: of the limit at that place; `drop_*`: at `load`, the net's worst load, on that net alone. No room: `fits` false and the `after`
values null; `partial`: less than was wanted fits. `takes_from`: nets whose pour is pushed back, only ever the ground.
`together: {over_before, over_after, loads: [{net, ref, before_v, after_v, budget_v}]}` is one run with every fix that fits (`null`: none
does); its loads are the totals that count against the budget. Clearance: 0.2 mm to other nets and between holes, 0.5 mm to the board
edge. Other nets are solved as they are, without the pushed-back pour or the holes new vias make in them. The 2 latest results are kept.

### Capacitor help (`cap.start`)

`caps`: every capacitor of the result, the longest loop first: `{ref, dist_mm, loop_h, mount_h, planes_h, dominant, error, why_not}`. `loop_h`
is `l_eff_h` of `pdn.result` (`null`: no copper joins it to the load); `mount_h` the computed mounting (pads to planes, at most the loop) and
`planes_h` the rest: a reading aid, as the mounting is a closed form for one plane pair. `why_not`: why nothing is suggested, `"stays"` (within
10 mm of the source or 5 mm of another part of more than two pads on the rail, so it is not moved, and more vias do not fit or do not help),
`"no room"`, `"no gain"` (under 1 %), `"not solved"` (others promise more), or `null`.

`fixes`, the best first: `{id, kind: "mount" | "move", ref, text, layers, at_mm, dist_mm: [before, after], mount_h: [before | null, after],
before_ohm, after_ohm, others: [{ref, before_ohm, after_ohm}], vias: [{net, at_mm, diameter_mm, drill_mm}], copper: [{layer, ring_mm}]}`. A
capacitor gets one or two vias beside a pad (`mount`), or a place at least 30 % closer to the load, on its own side, with such vias (`move`).
At most 4 are tried, picked by an estimate on the solved port matrix; each is then solved whole on a copy of the board. `*_ohm`: the highest
|Z| at the load up to `f_max`. `others`: other loads that get worse by over 1 %. Every fix has a place of its own; `together: {before_ohm,
after_ohm}` is one solve with all of them (`null` with fewer than two). Clearance as for the suggested fixes, 0.3 mm between the pad areas of
two parts: courtyards are not in the board model. The results share the 2 kept places of `fix.start`.

### Combined GND rise (`dc.gnd_combined`)

Information only: the combined rise is never part of any rail's budget, finding or verdict (a rail's budget uses only
its own return). Each job's return is a linear network driven by its loads' currents, so the returns add. Each solve
holds its **own** source's reference pads at 0 V, so rises from different solves are not added as they are: the
potentials are summed in one common gauge (each resampled by bilinear interpolation onto the **finest** grid among
the included jobs), and each load of rail k reports the summed potential at its pads minus the mean summed potential
over rail k's own source pads on the reference net (its own VRM's GND). With one shared source that is the plain sum
of the rises. Caveat: each solve ties its own source's reference pads into one equipotential terminal, so the sum is
exact only while those pads are local (one part, close together). `j_a_per_mm` adds the solves' signed current
components (the solver's own face currents, pad-edge correction included) and takes the magnitude after the sum:
one job alone gives exactly its `return.j_a_per_mm`.
`vias` adds the via segment currents the same way (signed, physical return direction, matched by via name and
layer pair), for each segment found in every included return (others are left out); one job alone gives its
`return.vias` currents. An older engine has no `vias`: the app then labels the return vias as this rail's own.

- `included`: the rail nets combined, in the order of `job_ids`. `skipped`: `{rail, reason}` for each job left out:
  `result evicted: run DC again` (neither in the kept results nor its rail's latest return, below), `DC job failed:
  <error>`, `unknown job id` (`rail` is then the id), `superseded by a more recent job of this rail` (one job per rail:
  the most recently started one given wins), its return was not solved (the reason carries `return_error`), it
  belongs to another board, it returns through a different net than the first included job (rails on different
  reference nets are never combined), or it was solved at a different copper temperature. With nothing to combine:
  `included: []`, `grid: null`, `ref_part: null`.
- `load_rise_v`: per load ref of every included rail, the worst combined rise at its pads on the reference net above
  its own rail's source, V.
- `rise_mv`: per layer, the combined potential of the reference net above the source pads of `ref_part` (the first
  included rail's source), mV; NaN off copper (as `drop_mv`).
- `findings`: `GND-RISE-COMBINED` (severity `warn`, prefix `GND`) for each load of each included rail whose combined
  rise exceeds 50 % of that rail's budget (`voltage * budget_pct / 100` of the job's rail settings); its why names the
  included rails and those left out. It appears only here, never in `dc.result` / `pdn.run` findings, and the verdict
  and its warning count ignore it.

Kept returns: besides the KEEP_RESULTS cache, the server keeps the return of the latest DC job (by start) of each rail
net on each open board, compact (node potentials, node index, grid geometry, current components; no |J| map, vias or
cell coverage; node ids int32, potentials and current components float32, about 40 MB per rail on a 100 mm 4-layer
board), so "all rails" can be combined with more rails than KEEP_RESULTS. One per rail per open board, at most 6 per
board: beyond that the least recently used rail (kept or combined) is dropped, and its job is then `result evicted`
unless it is still one of the kept results; `board.close` drops them. A job id of an older job of a rail whose result
was evicted is `result evicted`.

`report.export.verdict` with `"rail+return"`: the DC check is the total per load; if the return was not solved the
verdict is `NOT SIGNED OFF` with the reason `GND return not solved: <return_error>` (or `FAIL` if something fails,
with that reason added). The report states the budget mode, gives a per-load table (Load, Current, Rail drop, GND
rise, Total), the return's mesh convergence and its warnings. Its rail-settings check includes `gnd_in_budget` and
`computed_mount_l`: a DC job run with one setting is rejected for a report with the other (the message names the
key).

`report.export.verdict`: `FAIL` if any finding has severity `fail`; `PASS` only if the DC budget passed, no `PDN-TARGET` or `PDN-FMAX` finding exists, no decap group or VRM model is pending confirmation, the validation status is `validated` and the rail net's class is confirmed (an entry in `overrides`, as the app's status rule); otherwise `NOT SIGNED OFF` (the report states why). A `PASS` with `warn` findings (`VIA-CURRENT`, `DC-BAND`, ...) reads `PASS · N warnings` in the report, as in the app. The report lists the assumptions, model sources, convergence, validation status with every unvalidated warning, findings with why and fix, and warnings. `report.export` rejects with -32602 a `dc_job_id` that was solved on another board, or for a rail whose settings differ from the supplied `rail` (the message names the differing keys, e.g. `budget_pct`): pass the same `rail` that produced the DC job. A `pdn_job_id` is checked the same way after the DC job (`pdn_job_id '<id>' was solved on board '<b>', not '<board_id>'`, `pdn_job_id '<id>' was solved for a different rail: plane_model differ; ...`), so the report never pairs a PDN result with another rail's settings. It creates missing parent directories of `path` and writes atomically (temporary file in the same directory, then rename); a path that cannot be created or written returns 1002 naming the path and the OS reason.

`pdn.run.f` is the 80-per-decade grid from 100 kHz to 1 GHz plus points added around every local
maximum of |Z| and of `z_hi` until the step there is 0.01 % in frequency, so its length varies.
`markers.M1` is the worst point `[f, |Z|]` of the first band (up to `f_max`) where |Z| exceeds
`z_target`, or `null`; `M2` is the point `[f_max, |Z|]` at `f_max`; `M3` is the point `[f, |Z|]` of the first cavity mode (`null` with no plane).

`pdn.run.hold` (both models; also in `pdn.result`) is the list of reasons that keep this PDN result from a sign-off,
in the words and order of the report's verdict (`report.export.verdict`, `NOT SIGNED OFF ... Checks pass, but ...`),
`[]` when there is none: a board read live from KiCad (`solved live from KiCad (board not saved)`), a port in the
relief form (`<refs> reaches its plate through a thermal relief, a form the 2D model reads low against FastHenry
(<case> <error> %, ...)`: see `relief` in "PDN jobs and the plane model"), a port in the plate-pad form (`<ref> has a
pad on its plate, a form the 2D model reads low against FastHenry (<case> <error> %, ...)`, or
`<refs> have pads on their plates, ...` for two or more parts: see `plate_pads`), models
pending confirmation (`pending confirmation: <names>`) and a result that is not validated (`unvalidated: <reasons>`,
the rail's validation status: its unvalidated warnings, the board's notes on its nets, its unconfirmed models, its
relief ports and its plate-pad ports). A port in the relief or plate-pad form holds the rail only when it is not
corrected by the local field solve (its `local` is not `"corrected"`: see `local`); a corrected one keeps `relief` /
`plate_pads` as its classification and holds nothing, in `hold` and the validation status alike. The DC check and the rail net's class are not among them: the app holds a
rail on those itself (the class is confirmed by the user's override), and on any `hold` reason, so its status cannot
read Pass where the report reads NOT SIGNED OFF.

### Power tree (`tree.*`)

One supply, the converters and the series parts behind it, solved together with one ground. A `<tree>` is the project's
`[tree]` table:

- `supply: {ref, net, voltage?}`. The supply's ground pads are the 0 V of the result.
- `ground`: the net all of it returns through (default `GND`).
- `converters: [{ref, kind, in_net, out_net, voltage?, eff_min?, eff_max?, iq_a?, in_ref?, out_ref?, ground_ref?,
  reference_ref?, sense_ref?, confirmed?, fingerprint?}]`. `kind` is `ldo`, `buck`, `boost` or `buck-boost`; efficiencies are 0.01 to 1.
  The `_ref` keys name the part at whose pads the input current enters, the output current leaves (a buck's inductor), the
  difference returns to the ground, the 0 V reference is taken, and the output is sensed; absent: the converter itself
  (`reference_ref`: `ground_ref`; `sense_ref`: the output part).
- `links: [{ref, from_net, to_net, r_ohm?, kind?, vf_v?, confirmed?, fingerprint?}]`. `kind` is `link` (0R part, fuse, ferrite, load
  switch, ideal diode) or `diode`, which also takes its forward voltage at its highest current.
- `ignored: [str]`: parts that draw too little to matter, `"U9"` everywhere or `"U17 (PS_3V3)"` on one net (the `label` of
  `tree.check`, with the full net name where two nets share the short one). The report lists them.
- `fingerprint`: what the board said about the part (value, footprint, pad nets) when it was confirmed, as `fingerprints` of
  `tree.check` gave it. When the board says something else, the part is in `changed` and no rail is signed off until it is
  confirmed again. Absent (a project written by hand): taken as confirmed for the board as it is.

The loads are the `sinks` of the `rails` given; send every rail of the project that has a load. A rail that is not on the tree is
not solved, but its loads on the same ground are listed in `open`. A value not given yet is
absent, and `missing` names it. A branch without a load needs no values (`idle` lists its converters).

**Model.** An LDO takes in its output current plus `iq_a`; the others take in `V_out x I_out / (efficiency x V_in) + iq_a`,
with `V_in` from the solve itself. Input minus output current flows out of the converter's ground pads into the shared
ground (negative: into the converter). The rails are solved with 1 A per part and combined, so every load combination between
`min_a` and `current_a` and every efficiency in the range is covered: a load's `total_v` is an upper bound over all of them.

`tree.result`:

- `converters: [{ref, kind, out_net, v_in, i_in, i_out, ground_a, loss_w, v_in_min, v_in_max}]` and `links: [{ref, to_net, i,
  drop_v}]`: the operating point with every load at its highest current (`v_in_min`/`v_in_max`: over all loads). `supply_a`:
  the supply's current there.
- `rails: {net: {feeder, set_v, reference, budget_v, passed, loads, problems, ignored}}`; `loads: [{ref, total_v, copper_v, links_v,
  ground_v, offset_v, above_v, thin_copper_v, delta, calculated, at_min}]`. `total_v` = supply copper + series parts +
  ground rise above `reference` + `offset_v` (the set voltage below the rail's nominal). A negative `ground_v` (the ground at
  the load below the reference) is shown and not credited. `above_v`: how far the load can sit above the nominal voltage.
  `thin_copper_v`: the total with copper 10 % thinner, `null` when the supply collapses then. `calculated`: a converter, whose
  current comes from its own loads. `at_min`: the loads at their lowest current in this worst case. `problems`: a converter of
  the rail that cannot hold its output over its input range (the drop inside its sense loop counted; an LDO's dropout voltage
  is not known and not counted).
- `delta`: the change of the load's supply drop plus the change of its ground rise at the last refinement, over its total;
  converged at 2 % or less. The two changes are added as sizes, so they never cancel.

`dc.result` of a rail's job has the shape of a `dc.run` job plus `tree` (the rail's entry of `rails`): `load_total_v`, `passed`
and `findings` are those of the worst case, and the maps show every load at its highest current. Findings: `DC-DROP`, `DC-BAND`,
`VIA-CURRENT`, and `TREE-HEADROOM` (a converter cannot hold its output) and `TREE-RISE` (a load can sit further above the
nominal than the budget). An unconfirmed or changed part, every `open` part, and a missing or stale zone fill on any net of the tree put an `unvalidated` warning on each rail, so none is
signed off.

The rails of the latest tree run of a board are kept apart from the 2 DC jobs above; the next tree run drops them (1004).
`dc.gnd_combined` skips a rail solved in a tree: its ground already has every rail's current.

### Signal integrity (`si.*`)

| Method | Params | Result |
|---|---|---|
| `si.suggest` | `{board_id, overrides?, netclasses?}` | `{targets: [{label, kind, ohm (null when no name states it), nets \| pairs, reason}], groups: [{name, nets, pairs, start, end, reason}], series: [{ref, value, nets, reason}], pairs, signals, references, netclasses}`: what names and net classes suggest. No tolerance and no limit is ever suggested |
| `si.run` | `{board_id, si, overrides?, netclasses?}` | `{job_id}` at once; `si.progress` `{job_id, step: "copper"\|"cuts"\|"fields"\|"spread", done, total}` follow. Settings that do not fit the board: 1001 on this call |
| `si.cancel` | `{job_id}` | `{cancelled}`: false when it had finished. Its `si.result` answers 1009; the result before it is kept |
| `si.result` | `{job_id}` | waits, then the result below |
| `si.trace` | `{board_id, net, item?, si?, overrides?, netclasses?}` | `{job_id}`, then `si.progress` notifications. The signal of one net, as clicked in KiCad (`item`: the uuid of the clicked track or arc). A target of `si` that names the net, or a net behind its series parts, judges it. Without one, a net whose name has a partner is calculated as a pair, any other alone, and nothing is judged. A ground or supply net, or a net without tracks, is 1001 on the call. A new `si.trace` replaces the one before, whose result answers 1009 |
| `si.trace_result` | `{job_id}` | waits, then `{net, nets, kind: "single"\|"diff", by: "target"\|"name"\|"", target: {label, ohm, tol_pct, confirmed, status, inside} \| null, z_min, z_max, z_mean, here: {layer, width_mm, length_mm, z_min, z_max, delay_ps, broken_mm} \| null, layers: [{layer, length_mm, z_min, z_max, planes}], path: {from, to, delay_ps, length_mm} \| null, skew_ps, skew_limit_ps, breaks: [{net, layer, at_mm, length_mm, accepted: reason \| null}], held, findings, drawing: [[x0, y0, x1, y1, width, layer, broken]], board_layers}`. `here` is the clicked item; `layer` in `drawing` is an index into `board_layers` |
| `si.crosstalk` | `{job_id, rise_ps?}` | of the latest `si.trace`: waits (the first call calculates, with `si.progress` step `neighbours`), then `{rise_ps, neighbours: [{nets, layers, gap_mm, length_mm, near_pct, far_pct \| null, full_rise_ps, at_mm, pieces}], left_out_mm, crowded_mm, rough}`, the strongest first. Per cent of the neighbour's swing (of a pair: on each wire), lines matched at both ends, at most. `rise_ps` is the neighbours' rise time, 0 to 100 %; without it `near_pct` holds for any edge, is reached by edges of `full_rise_ps` or faster, and `far_pct` is null. `pieces`: indices into `drawing`. `left_out_mm`: trace without a plane, not calculated |
| `si.emission` | `{job_id, swing_v?, rise_ps?, freq_mhz?}` | of the latest `si.trace`: `{exposed_mm, shielded_mm, loop_mm2, breaks: [{at_mm, loop_mm2 \| null, why}], estimate: {status: "over"\|"close"\|"below", f_mhz, field_dbuv, limit_dbuv, distance_m, over_db, detour_share} \| null, why_not: "cut"\|"no_plane"\|"shielded"\|"no_harmonic"\|null}`. With all three values the estimate is the harmonic nearest to or farthest over CISPR 32 class B; `close` is less than 20 dB under it. It covers the trace's own loop only and is never a pass |
| `si.report` | `{job_id, path, project_name?, data?}` | `{path, verdict: "PASS"\|"FAIL"\|"NOT SIGNED OFF", data}`: writes the page; with `data: true` also `<path without .html>.signals.json` ([format](signals-json.md)), whose path is `data`, else null |

`si` is the project's `[si]` table: `{targets: [{label, kind: "single"|"diff", ohm, tol_pct, nets | pairs, rise_ps?, skew_ps?, confirmed?}],
groups: [{name, limit, unit: "ps"|"mm", nets?, pairs?, start?, end?, reference?, confirmed?}], accepted: [{net, layer, x_mm, y_mm, length_mm, reason}],
series?, etch_um?, mask_eps_r?}`. `netclasses` is KiCad's class of each net (`link.netclasses`); without it the engine reads the
`.kicad_pro` beside the board.

The last finished run of each board is kept (an older one: 1004). A run whose nets, parts and settings equal the kept one's, and that
differs only in values, limits, names, confirmations or accepted breaks, is judged again without a new calculation.

`si.result`: `{signed, checks, findings, layers, nets, fields, paths, sections, layer_delay_ps_mm, references, accepted,
unused_accepted, warnings}`, described in [signals-json.md](signals-json.md); each finding also has `items`, as in `dc.result`.
Rules: `SI-IMPEDANCE`, `SI-SKEW`, `SI-MATCH` (fail), `SI-PLANE` (a broken plane, which holds the sign-off until it is accepted),
`SI-PLANE-CHANGE`, `SI-OPEN`, `SI-FAB`, `SI-NEIGHBOUR`, `SI-OVERLAP`, `SI-FOLD` (warn), `SI-POWER-REF`, `SI-STUB` (info).

### PDN jobs and the plane model (`pdn.*`, rail switch `plane_model`)

The rail key `plane_model` picks the PDN model: `"2d"` (the default, also for a rail without the key, as in every
project saved before it) is the plane model: a 2D field solve of each plane pair of the rail over its real outline,
with one port per decap part, load and VRM at their vias, the elements attached at their ports, and |Z| the input
impedance at the rail's sign-off port (`port`). `"cavity"` is the legacy model (one rectangular cavity, every element
on one lumped node), every number, warning and finding as before. Anything else is -32602. `project.open` returns
each rail with its `plane_model` and also `plane_model_defaulted: [net]`, the rails whose file has no `plane_model`
(they now run on the plane model); `project.save` writes the key only when it is `"cavity"`. A rail on `"2d"` with no
plane pair, or whose sign-off port is not on the planes, gets the legacy result, with a warning saying why. So does a
rail whose regulator (`source`, when it is not also a decap or load of the rail) has no port on the planes: no via
from its pads into the planes, no pad on a plate, and copper outside the plates (traces, pours) that reaches no plate
of one of its nets (`unvalidated` warning `<ref>, the VRM, is not connected to the planes in the plane model (see the
notes before): legacy lumped model used`, after the warnings that name the copper searched). A regulator fed through
traces to a via into the planes has a port: its path is a series R and L (below).

`model` is the model of the result: `"2d"` or `"cavity"`. On `"cavity"` the plane model's fields are empty:
`ports` and `effectiveness` `[]`, `other_loads` `{}`, `quality`, `legacy_z` and `plane_validated` `null`. On `"2d"`:

- `ports`: the port matrix Z_board's ports in its order (the order `pdn.touchstone` writes): `name`, `kind`
  (`"decap"`, `"load"` or `"vrm"`), `ref`, `at_mm` (`[x, y]`, the centroid of its rail pads), `layer` (its mounting
  layer), `n_vias` (its vias into the planes), `relief` (the numbers of its pads that reach their plate only
  through a thermal relief, `[]` when none: the relief form, which the 2D model reads about 30 % low against
  FastHenry, so the rail is never signed off on it and `hold` names the part; a `caution` warning `<ref> (<kind>):
  its <net> pad <n> reaches the <net> plate on <layer> only through a thermal relief (<why>): ...` gives the pads and
  how the relief was found: the board file's pad connection, the plate copper round the pad, or copper within 1 mm
  of the plate), `plate_pads` (only on a port in the plate-pad form: the numbers of its pads of the rail or its
  reference that lie on their plate on its mounting layer, whatever their vias or plated hole (no measured via clears
  the form), a pad in `relief` aside, on a part with no body strip, one with more than two pads such as an IC, a
  connector or a regulator with GND pins; the
  2D model has no term for the plate copper from such a pad to where the return current enters the planes and reads
  that form 15 to 55 % low against FastHenry, with or without a via in the pad, so the rail is never signed off on it
  and `hold` names the part; a `caution` warning `<ref> (<kind>): its <net> pad <n> lies on the <net> plate on <layer>
  and the part has no body strip: ...` gives the pads; a part with exactly two pads, one on each net, carries its body
  strip, which covers the form, and a part with no pad on the reference net, a 0R link, is never in it), `local_h`
  and `local` (only on a port of the local correction set: a part with a pad of the rail and one of its reference
  whose pad of either net lies on its plate on its mounting layer, or a port in the relief form; `local_h`, H, is the
  series correction ΔL = L_field(W) - L_2D(W) of a field solve of a window W round the part, placed on the port's
  tie as its body strip is, `0.0` unless corrected; `local` is `"corrected"` or `"not corrected: <reason>"`, the
  reason one of `the decap correction is off ([pdn] local_two_pad = false)`, `the local correction has not passed
  its FastHenry validation for multi-pin parts` or `... for two-pad parts` (the recorded FastHenry gate of the
  correction's kind, `local_cases.json`, has not passed; the report's plane model section gives the gate's own reason,
  "Local field solve validation"; both kinds are recorded as not passed, so no port is corrected), `outside the
  validated envelope: <what>` (or `window too large for the local
  solve`), `the local solve did not converge`, `the local solve failed: <why>`, `the port has no branch network`,
  `its branch fell back to the flat mounting L` and `the correction would make its branch non-passive`; a port not
  corrected reads exactly as without the correction. An `info` warning `<ref> (<kind>): its pad on the plate is
  corrected by a local field solve: <±x.x> pH` or `... is not corrected by a local field solve: <reason>` goes with
  each; a corrected port's relief or plate-pad `caution` warning is dropped and `hold` does not name it. The rail key
  `local_two_pad` (a boolean, default true, from the project's `[pdn]` table) set false leaves two-pad parts (one pad
  on each net) out of the set, a part in the relief form aside, which is then not corrected with that reason) and
  `connection`, how it reaches the planes: `"vias"` (its own vias), `"on_plate"` (its rail pad lies on a plate: a
  regulator's 0R link on an outer-layer pour; an `info` warning `<ref> reaches the <upper>/<lower> plate on its pad`)
  or `"path"` (no via of its own: copper outside the plates, traces, pours and vias, carries its current to the
  plates, a path island reduced to R and L in series with the port). A `"path"` port also has `path_mm` (the path's
  length, mm, weighted by its current), `path_r_ohm` (Ω, DC) and `path_l_h` (H) of its path (with an island on each
  net, both in series: their sums), `entries` (the keys of the via columns or plate-edge strips where its islands meet
  the plates, `"V<n>"`, `"H<ref>.<pad>"` or `"E<island>.<k>"`) and `shared_with` (the refs of the other ports whose
  copper it shares: one island carries them all, reduced together); an `info` warning `<ref> reaches the
  <upper>/<lower> plate through <mm> mm of copper: <R> mΩ, <L> nH` (with an island on each net: `through <mm_a> mm of
  <net_a> copper and <mm_b> mm of <net_b> copper`), and a `caution` warning where the path is longer than λ/10 at
  `f_max` (its lumped R and L are approximate there). A part with no via, pad or path reaching the planes on each of
  its nets has no port, and a warning names the copper searched (`caution` for a decap, `unvalidated` for a load or
  the regulator).
- `effectiveness`: one row per decap port, in `ports` order, against the sign-off port: `dist_mm` its centre
  distance, `l_eff_h` the loop inductance between the two ports through the planes (H, from Z_board at 1 MHz:
  `Im(Z_LL - Z_LD - Z_DL + Z_DD) / ω`; `null` where that is not positive: the part has no conductive path to the
  load in the plane model, e.g. its plane island reaches the rail only through traces, and couples to it only
  through the plane capacitance; one `caution` warning names all such parts), `share` |current through it| per 1 A
  into the load at the cursor (M1, else
  `f_max`; `pdn.effectiveness` gives it at another frequency), `dz_removed_ohm` the change of the worst |Z| in band
  when the part is removed (Ω): the largest |Z_in| up to `f_max` without the part less the largest with it, evaluated
  at every frequency of the 2D sweep up to `f_max` where Z_board is kept (positive: the part helps; the same with or
  without a full-wave check applied; `null` only when no Z_board up to `f_max` was kept).
- `quality`: `h_mm` the coarser mesh of the convergence pair and `h2_mm` its finer mesh, the sign-off one (with no
  pair: `h_mm` the sign-off mesh, `h2_mm` `null`); `delta` the largest relative change of |Z| from one to the other
  up to `f_max` and `peak_shift` the largest relative shift of a peak of |Z| (`null` when not computed or not
  finite); `converged`; `modes` the sign-off mesh's modal model's mode count and `guard_err` its worst relative
  difference against direct solves at the check frequencies (both 0 when the sweep used direct solves); `solve_s`
  the run's wall time (s); `unknowns` the sign-off mesh's.
- `legacy_z`: |Z| of the legacy model on the same `f`, for an A/B comparison.
- `other_loads`: |Z| on `f` at each other load port of the rail, by `ref`.
- `plane_validated`: `[ok, reason]` from the plane model's validation cases (cases 1-8 and 9a, a pad on its own
  plate against FastHenry; in a run with path ports or bridges also case 9, the copper paths against FastHenry: `ok`
  only when both pass, `reason` the failing gate's, else both summaries); `fullwave`: `null`, except in a result
  with a full-wave check applied (`pdn.result` or `report.export` with `fw_job_id`, see "Full-wave check" below).
- `decaps`: the groups as the plane model attaches them: a group with parts on the board uses its body ESL
  (`esl_body`, the package's unless the project gives `esl_body_h`, whatever `computed_mount_l` says), the mounting
  being part of the port's own network; `unconfirmed_fields` lists `esl_body` in place of `esl` and `mount`. `esl` and
  `mounts` are those of the legacy model (shown for comparison). A group with a typed total ESL (`esl_h` and no
  `esl_body_h`) and project banks with no parts are attached as they are.
- `share` and `z_elem`: one entry per element, `VRM`, each decap group by `name` and `Plane C` (the planes' static
  capacitance, all cavities together). `z_elem[name]` is |Z| of the element alone (a group's `n` parts in parallel
  with their body ESL); `share[name]` is |current through it| per 1 A into the load, from the plane model's port
  currents (the complex values sum to 1). So the cursor panel and the curve come from one model.
- Findings: `PDN-TARGET`, `PDN-FMAX` and `PDN-CAVITY` judge the plane model's curve (M3: its first resonance at the
  load; the plane size: its largest cavity's bounding box). `DECAP-LOOP-HIGH` is not given (each part's mounting is
  in its loop to the load); `DECAP-FAR` takes its place, and `PLANE-NOT-ADJACENT` is given whatever
  `computed_mount_l` says.

`DECAP-FAR` (severity `warn`, prefix `PDN`, plane model only): a decap part whose `l_eff_h` is 3 x or more the median
`l_eff_h` of the 3 other decap parts nearest the load (by `dist_mm`; none with no other part; a part whose `l_eff_h`
is `null` is neither flagged nor counted). `title`
`<ref>'s loop to <load> is high`; `why` gives its distance, its loop and the ratio to the nearest parts, and the path
of that loop (the load's pads and vias, the planes, the part's vias and pads); `fix` `Move it closer or add vias at
<load>.`; `value` its `l_eff_h`, `limit` `3 × <median>`; `at_mm` the part's port, `parts` `[ref]`.

PDN jobs: `pdn.start` runs `pdn.run` as a background job, `pdn.result` waits for it and returns the same result.
Kept jobs (see the retention rule above) also serve `report.export` (`pdn_job_id`: the report is written from the
job's own result, so it shows the curve the app shows, without a second solve), `pdn.effectiveness` and
`pdn.touchstone`. The last two read Z_board from
the plane model the job's run left in the engine's cache, which holds the last 4 plane models (by board content, rail
net, reference net, ports and top frequency): they never solve the planes. When it is gone (four other plane models
used since) or no longer gives the job's own curve (a later run on the same planes refined its mesh's model) they
return 1004: run again. A run whose plane model was swept with direct solves (`quality.modes` 0: the modal sweep missed
its guard twice, or was not passive) has Z_board only at the frequencies it evaluated, and the engine keeps at most
128 MB of them per mesh (past about 70 ports at the full sweep some are not kept); a later call never solves the
planes, and running it again keeps the same ones. So there `pdn.touchstone` answers -32602 rather than write a file
on part of `f`, and `pdn.effectiveness` takes the nearest frequency kept (its `note` says how many are) or, without
1 MHz or M1, answers -32602. There is no cancel; a started job runs to its end.

`pdn.planemap` evaluates the rail's model (as `pdn.run`) at `f_hz`. On the plane model each map is one cavity (its
plates' copper layers `upper/lower` in `cavity`): |V| between its plates per 1 A into the sign-off port with every
element attached, NaN outside the cavity's copper; `ports_mm` the ports whose current enters the planes in that cavity
(`name`, `at_mm`), `port_mm` the sign-off port and `z_port_ohm` |Z| of `pdn.run` at `f_hz` (in each map). It reuses
the rail's cached plane model (at most 0.5 s after a run of the rail), else it builds it first, as a run does.

`manifest.json` of `emsolver solve` (`rails.<net>.pdn`): a result on the plane model adds `plane_model` (`"2d"`),
`h_m` (the sign-off mesh's cell size, m: the finer mesh of the pair), `converged`, `plane_validated` (`[ok, reason]`)
and `fullwave` (`null`). They appear only for model `"2d"`: an entry without `plane_model` is the legacy model's
(`"cavity"`), with every field as before. `settings.rails[]` holds each rail's `plane_model`.

### Full-wave check (`pdn.fullwave.*`, spec §6.4-§6.7, §7.3)

An on-demand openEMS check of a kept PDN job's rail (a `pdn.start` job on the plane model, `model` `"2d"`; a
legacy-model job or one whose board was closed is -32602) on the same ports, run as a background job. openEMS is a
program of its own, started as a child process (never linked); a check runs it on every core the engine may use
(`os.sched_getaffinity`, else the CPU count), for its set-ups, its timing of openEMS and its runs.

`pdn.fullwave.locate {path?, remember?, reset?}`: finds openEMS: `path` when given, else the path this engine was given
before, else `EMSOLVER_OPENEMS`, the remembered setting, the one installed with CopperEM (`openems/` beside `engine/`),
`PATH`. A candidate counts only if it runs and prints openEMS's banner. `{found: true, path (absolute), version (e.g.
"v0.37.0"), builtin, builtin_available}`, or the same with `found: false` and `path` and `version` null; `builtin` is true
when the one found is the one installed with CopperEM, `builtin_available` when there is such a one. `reset: true` (alone) forgets the path given and the one remembered. A `path`
that is found is the one this engine checks with from then on; with `remember: true` the path found is stored in the
settings file (`copperem/settings.json` under `XDG_CONFIG_HOME` or `~/.config`; `%APPDATA%` on Windows) for the next
engine (a path not found is never stored). `path` not a non-empty string or `remember` not a boolean: -32602; the
settings not writable: 1002. `pdn.fullwave.estimate` and `pdn.fullwave.run` without an openEMS: 1007 `openEMS not found:
...`.

The check's settings: `mode` `"quick"` (one run, the sign-off port `port` excited, every other port terminated in R_t)
or `"full"` (one run per port: the full-wave port matrix, which signs off, §7.3); R_t near the plane pair's
characteristic impedance (0.1-1 Ω); a pulse up to `f_top_hz` 1 GHz; each run bounded by the simulated time that a
low-frequency limit of 10 MHz needs, and stopped earlier once its ports have rung down 50 dB. `region_mm` (`[x0, y0, x1,
y1]`, as `view3d.scene`) crops the model to a box (ports not wholly inside are left out; the sign-off port must stay in
it; a part the full-wave model cannot draw refuses the check only when the box holds it). Mesh presets, coarse to
fine: `"fast"`, `"standard"`, `"fine"` (§6.7; each validated on its own: `validated` is
`fullwave_validated(preset)`, `[ok, reason]`). `time_limit_s` (default 2700, 45 min; at least 90 s, else -32602 naming
that minimum: the 30 s below and 60 s for the runs, which hold a stopped run's 37 s tail and its openEMS set-up) is a
hard wall-clock limit for the whole check from the `pdn.fullwave.run` call (a wait for its PDN job, or for openEMS while
an estimate uses it, counts): the runs get it less 30 s (kept for the comparison and the sign-off after them), each run
its share of what is left, and a run still going at its share (less the time openEMS needs to stop) is stopped cleanly:
`capped`, trusted only above the f_lo its simulated time reached (`f_lo_hz`), and said so in `notes`. Running past the
limit needs a larger `time_limit_s`. The 30 s are a reserve, not a stop: the work after the runs (the records read and
compared, the PDN job's rail run again with the check) is not interrupted, and it fits them because it uses the PDN
job's own 2D model (its cached mesh and field model, see `pdn.result` with `fw_job_id` below): 2-3 s for a quick or a
full check on a 100 x 80 mm 8-layer board with 60 decaps (63 ports) on 4 cores, its sweep extended. A running check
keeps that model cached until it ends, so other PDN runs meanwhile (the engine caches the 2D models of the 4 most
recently used rails and ports) do not evict it; a model evicted before the check started (by other runs or plane maps
since the PDN job) is built again at the check's start, in the runs' time (34 s on that board), not after them. That
build checks the check's cancel and its time limit at each of its phases (mesh, modes, sweep, convergence): a cancel
(1008) or the runs' time used up (1007, naming the limit) stops it at the next phase, never within one (one modal solve
or sweep runs to its end: minutes on a 300-column BGA rail), and nothing is cached half-built: the model is cached
once built whole and its extra convergence refinement once built (a stop within the refinement leaves it to the next
run of the rail), and a convergence check under way is waited for.

`pdn.fullwave.estimate {job_id, mode, region_mm?, time_limit_s?}` (waits for the PDN job) estimates the check on each
preset: a row `{preset, validated: [ok, reason], cells, steps, runs, cached_runs, seconds, fits, capped, f_lo_hz, note}`
in `presets`, coarse to fine: `cells` its mesh's, `steps` per run (the longest: to the ring-down predicted from the 2D
model taken 1.2 x longer, as the full-wave may ring longer than the 2D model predicts (the demo board's records up to
1.17 x, cases 6 and 7 shorter); at most the run's bound), `runs` 1 (quick) or one per port (full), `cached_runs` of them
already in the engine's run cache (free: an earlier check of the same model, mesh, settings and openEMS; a quick check's
run is the full check's run of the sign-off port), `seconds` the wall time of the others (their openEMS set-ups
included; no margin), `fits` whether every run, 1.25 x its estimate, fits its share of the limit, `capped` its opposite
(a run may be stopped by the limit), `f_lo_hz` the lowest frequency the check is trusted at within the limit (of each
run's ring-down as the 2D model predicts it, without the 1.2 x, which is for the time only: the run may ring down that
soon, and that f_lo is the higher; the time-capped one where a run may be capped; `null` when none is reachable; at or
above `f_top` 1 GHz it leaves nothing to compare), `note` `null`, or why the row stands on each run's bound instead of a
predicted ring-down (`no ring-down predicted (<why>): each run's steps are its bound ...`: the PDN job's 2D model no
longer cached, swept with direct solves, or without a full-wave port), `seconds` then an upper bound; `why` then says so
too. A preset whose model or mesh is refused (e.g. a short its coarser mesh would make: pick a finer preset) is
`{preset, refused: reason}`. `default` is the preset preselected: the finest validated one that fits; `null` when none
fits (or none can run), and `why` says so with each preset's over-limit estimate; `why` names the default otherwise. The
top-level `cells`, `steps`, `runs`, `seconds`, `f_lo_hz` and `cached_runs` are the default's row's, all `null` when
`default` is `null`. The estimate times openEMS on this machine (per preset, openEMS stepping the XML of the check's
first run for about 16 s after its set-up, its time step read from the same run; speed and time step kept for later
estimates and runs: about 75 s for the three presets of the demo board the first time) in its own request, so other
methods are not blocked; it is bounded: after 300 s its openEMS is killed and it fails with 1007 `the estimate took
longer than 300 s ...` (timing openEMS and its set-ups), or `the estimate waited 300 s for openEMS ...` when it spent
them waiting for another estimate to finish with openEMS (one user of openEMS at a time). While a check runs it is
-32602 `a full-wave check is already running (<fw_job_id>): ...` (its timing would measure openEMS against the
running check). The speed is taken as measured on every preset.

`pdn.fullwave.run {job_id, mode, preset?, time_limit_s?, region_mm?}` checks its parameters, the PDN job and openEMS on
the call and returns `{fw_job_id}`; the check runs in the background. Any preset may be run (the hard limit applies).
Without `preset` it runs the `default` of the last `pdn.fullwave.estimate` with the same `job_id`, `mode`, `region_mm`
and `time_limit_s`; with none, or when that default was `null`, -32602 (`pass 'preset' ...`, with the estimate's `why`).
An unknown `preset` or `mode`: -32602. One check at a time per engine: a second `pdn.fullwave.run` while one runs is
-32602 `a full-wave check is already running (<fw_job_id>): ...`.

`pdn.fullwave.progress` notifications `{fw_job_id, preset, phase, run, runs, excite, step, steps, eta_s, cached}` (every
key present, `null` where it does not apply): `phase` `"estimate"` (the model, then openEMS timed on the board; the
second one has `run` 0, `runs`, `steps` (the estimate's per run) and `eta_s` the estimate's `seconds`), `"setup"` (run
`run` of `runs`, the port `excite` excited, before openEMS steps: `eta_s` the runs still to make at the estimate's
speed), `"run"` (openEMS stepping, each time it reports its progress, every few seconds: `step` of `steps`, the run's
bound, which a run that rings down never reaches; or `cached: true` for a run the cache served, which costs nothing),
`"compare"` (the records read, compared and signed off). `eta_s` (s) is the time to the end of the runs still to make:
this run's steps to go and, for each later run the cache does not serve, its steps and its openEMS set-ups, at openEMS's
own pace (its readings averaged over the run, as they jump from one progress line to the next), a run's steps the
estimate's (to its predicted ring-down); never past the time limit; `null` while a run is past the estimate's steps (it
runs on to its ring-down, its bound or its share of the time limit, none known ahead).

`pdn.fullwave.cancel {fw_job_id}` stops a running check: openEMS (its whole process group) is killed, whether it is
stepping, setting up or being timed, and `pdn.fullwave.result` returns 1008 `cancelled`. It is answered at once, never
queued behind other requests (the engine serves it as it reads it: every request worker may be waiting for the check, in
`pdn.fullwave.result` or `pdn.result` with its `fw_job_id`). When the engine closes (its input ends, or reading it
fails) it cancels every check and estimate, killing their openEMS, and a `pdn.fullwave.run` or `pdn.fullwave.estimate`
still being served then is not started: 1008 `cancelled: the engine is shutting down`. `{cancelled: true}` when it was
running, `false` when it had already finished (its result stands). The runs finished before a cancel or a failure stay
in the run cache, so the next check of the same model runs only the others (`cached_runs`).

`pdn.fullwave.result {fw_job_id}` waits for the check and returns:
- `fw_job_id`, `job_id` (its PDN job), `mode`, `preset`, `time_limit_s`; `capped` (a run was stopped by the limit),
  `rung_down` (every run's record ends 10 dB or more below its peak), `f_lo_hz` (reached: the full-wave is trusted from
  there up, §6.5), `f_top_hz`, `ports` (the full-wave ports, by name), `runs`, `cells`, `r_t` (Ω), `seconds` (the
  check's wall time from the `pdn.fullwave.run` call, as its time limit: a wait for its PDN job or for openEMS counts);
- `f`, `z_fw`: the full-wave curve on the PDN job's frequencies from `f_lo_hz` up to its top: a quick check's |Z| at the
  sign-off port with every other port in its termination (what it is compared on); a full check's |Z_in| with the
  elements attached (what signs off); both `[]` when it was not compared (or, a full check, not used);
- `comparison` (§6.6): `{peaks: [[f_2d, f_fw, rel]] (null where a peak has no partner), max_db, at_hz, passed, causes:
  [str] (likely causes, most likely first, when it failed), band: [lo, hi], judged: [lo, hi], worst, peak_tol, db_tol,
  compared, reason}`, or `null` when it could not be compared (the notes say why);
- `signoff`: `{f, z, z_lo, z_hi, source}`, the sign-off curve with the check applied (§7.3): a current full check, the
  point-by-point maximum of the 2D and full-wave |Z_in| (and bands) from `f_lo_hz` up, `source` per frequency `"2d"` or
  `"fullwave"` (the engine that sets it there); a quick check, the 2D curve (`source` all `"2d"`; a disagreement is a
  warning finding telling to run the full check);
- `validated`: `[ok, reason]` of the preset (§6.7: a preset not validated is labelled so wherever it is used); `used`
  whether the full-wave signs off (a current, compared full check); `notes` ([str]): the check's own notes (time-capped
  runs with their f_lo, runs that did not ring down, ports left out, why it was not compared).

The engine keeps the **2** most recently finished or fetched checks (a running one always); an evicted `fw_job_id` is
1004. Errors of a check: 1007 with the reason (openEMS crashed: its last 20 lines; a model refused; the time limit used
up before a run could start, the runs before it kept), 1008 `cancelled`.

`pdn.result` and `report.export` with `fw_job_id` (waits for the check) apply it to a PDN result of the same rail net
and reference net (another: -32602): the check's own PDN job gets the result the check computed; another PDN job (a
later run, or another sign-off port) is run again with the check, which is current there only while its run cache key
matches the model rebuilt from that job's board and rail (geometry, stackup, mesh, ports, R_t, and openEMS: the version
of the openEMS this engine checks with now, `pdn.fullwave.locate`'s, looked up at most every 10 s (a lookup starts
openEMS; `pdn.fullwave.locate` with a `path` makes the next one at once); the check's own when none is found), else
stale (`fullwave.stale` true, not used, shown as stale; §7.3). The result's `fullwave` is then `{fw_job_id, key, mode,
preset, stale, used, capped, f_lo, f_top, r_t, ports, runs, cells, rung_down, validated, comparison, source, f_fw, z_fw,
notes}` (`source` per `f` as in `signoff.source`, `null` when not used; `f_fw`, `z_fw` as `f`, `z_fw` above, `null` when
not compared), and `f`, `z`, `z_lo`, `z_hi`, the markers and the findings are those of the sign-off curve. With a
current (not stale) full-wave check applied the 2D sweep reaches at least 1.15 x min(f_top, 3 f_max) (the comparison
judges a peak at the band's top against one up to 15 % past it): the extra frequencies are evaluated on the PDN job's
own 2D model (its cached plane model, mesh and field model, which keeps modes to several times its top), with no new
mesh and no new cache entry, so `pdn.effectiveness` and `pdn.touchstone` on the job keep working. A failed or cancelled
check gives its error (1007, 1008) here too. The report's full-wave section gives the check, its comparison and which
engine set each part of the sign-off curve.

### Focused 3D scene (`view3d.scene`)

One call returns everything the 3D tab draws for one rail; the app combines no arrays itself. Every value traces to
the board or to the DC job: nothing is drawn that the engine did not compute.

- `region_mm`: `[x0, y0, x1, y1]` in board mm (KiCad axes, y down), four finite numbers with `x0 <= x1` and
  `y0 <= y1`, else -32602 (an inverted region). Absent or `null`: the bounding box of the rail net's copper on every layer. The result's `region_mm`
  is the region used (rounded to 1 nm). A region that holds no rail copper (off the board, between pours, or of zero area: a line
  or a point, `x0 == x1` or `y0 == y1`) is not an error: the result has `empty_reason` (a sentence naming the rail and the region), `stackup` and `region_mm`, and
  empty `layers`, `vias`, `decaps` and `findings`. Otherwise `empty_reason` is `null`.
- `dc_job_id` (optional): a kept DC job (`dc.run`) of this board and of a rail with the same `net` and `ref_net`
  (-32602 otherwise, naming what differs; other settings may differ: the app greys a stale result as in the Board
  tab). Evicted: 1004 as `dc.result`; unknown: -32602; a job that failed returns its error. Without it, or for the
  return when the job has none (`return_error`), every `current_a` and `j` is `null` and the geometry still shows.
- `stackup`: `{copper: [{name, z_top_mm, thickness_mm}], dielectrics: [{thickness_mm, material, eps_r}]}` in
  stackup order, F.Cu first; `dielectrics[i]` lies between `copper[i]` and `copper[i + 1]`. **`z_top_mm` is the depth
  of the layer's top surface below the top surface of F.Cu, positive down** (F.Cu is 0; the app flips the sign for
  its up axis); `path_mm` of the mount records and the via `z0_mm` / `z1_mm` use the same convention. `material` is
  the stackup's material name (sub-layers' distinct names joined by ` / `), `null` when the board file names none.
- `layers`: `[{name, nets: {net: {rings: [{outer, holes}], j}}}]`, only the copper layers on which the rail or
  its reference has copper in the region, in stackup order; `nets` has the rail first, then `ref_net`, each only when
  it has copper there. `rings` are the net's copper (tracks, arcs, pads, fills and via discs, as the DC solve meshes
  it) cut to the region box (shapely `intersection`), then simplified with the topology kept, tolerance
  `min(0.05 mm, region diagonal / 4000)`, in mm rounded to 6 decimals (1 nm); `{outer, holes}` as `board.geometry`
  gives them (no closing duplicate point). `j` is `null` without a solve of that net on that layer, else
  `{grid: {x0_mm, y0_mm, h_mm, nx, ny}, a_per_mm: <b64 float32 (ny, nx)>}`: the solver's |J| (A/mm; the rail's from
  the job's rail solve, the reference's from its return solve, on that solve's own grid) cropped to the cells that
  overlap the region and block-averaged (k x k cells, k the smallest that leaves at most 512 cells per axis; the mean
  is over the cells with copper) so `nx, ny <= 512`; NaN = no copper. When the cropped cells are not a whole number
  of blocks across, the crop is widened on the solve grid (first past its far edge, then before its near edge) so
  every block holds k x k solved cells and the coarse grid ends on solved data. Only where the solve grid itself is
  narrower than the blocks (a crop that spans the whole grid) does the last block reach past the solve grid's edge,
  by less than one block; the solve grid covers all of the net's copper, so there is no copper there and that block
  averages the cells it has. Cell (j, i) has its centre at
  `x0_mm + (i + 0.5) h_mm`, as in `dc.result.grid`.
- `vias`: `[{name, net, at_mm, drill_mm, segments: [{from, to, z0_mm, z1_mm, current_a, connected, limit_a}]}]`: every via
  (board order, `name` `via <k>`) and then every plated hole (pad order, `pad <ref>.<number>`) of the rail or its
  reference whose centre lies in the region (edges included). With a solve of the via's net, `segments` are that
  solve's barrel segments (as `dc.result.vias`: `from` is the upper layer, `current_a` in A positive from `from` to
  `to`; the reference's are the return's, already in the physical return direction, as `dc.result.return.vias`;
  `connected` as there: false for a barrel on a floating island); otherwise one segment per pair of consecutive
  layers of the via's span on which the net has copper, with `current_a: null` and `connected: null`. `z0_mm` / `z1_mm` are the mid-planes of `from` and `to` (the barrel length the solver uses);
  `limit_a` is the barrel's IPC-2221 limit, as `dc.result.vias.limit_a` (board geometry, so also without a job).
- `decaps`: `[{ref, pads: [{number, net, layers, rings: [[[x, y], ...]]}], mount}]`: the rail's decoupling
  capacitors (as `pdn.run` detects them) with a pad in the region, in natural ref order (C2 before C10); `pads` are
  the part's pads on the rail and the reference (pad outlines in mm, one ring per polygon part); `mount` is the part's
  `<mount>` record (see "Split ESL" below), always computed for display whatever `computed_mount_l` is, with
  `used_in_pdn` saying whether `pdn.run` uses it (false for every part with the switch off), plus `group_best_h`
  (scene only): the lowest `mount_h` among the parts of the record's `group` with no `error`, over the **whole rail**
  (also the parts outside the region), `null` when the group has none; the app grades each loop against it.
- `findings`: `VIA-CURRENT` for each via in the region over its limit, from the rail's and (title ending
  `(return)`) the return's solve, and `PLANE-NOT-ADJACENT` when the rail plane's nearest reference plane
  (`pdn.run`'s plane pair) is not the adjacent copper layer; numbered and sorted as in `dc.result`. Unlike `pdn.run`,
  the scene reports `PLANE-NOT-ADJACENT` with either switch setting (the 3D view draws the gap).
- `dc_status`: `null` without `dc_job_id`; else the job's run status, each value exactly as `dc.result` gives it,
  so the tab shows unvalidated, unconverged or return-less states as the Board tab does without a second call:
  `{converged, warnings, return: {converged, warnings} | null, return_error, budget_mode}` (`warnings` are
  `dc.result`'s top-level `warnings`, `return.warnings` are `dc.result.return.warnings`; `return` is `null` when the
  job has no return solve, with `return_error` saying why). It is the job's whatever the region, also with
  `empty_reason`.
- `stale_keys`: `{dc_job_id}`: the job the currents come from (`null` for none), for the app's staleness check.
- `bytes`: the length of the result's UTF-8 JSON encoding (as sent, with `bytes` itself). Above 25 MB the call fails
  with 1006 `scene is <n> MB, over the 25 MB limit: pick a smaller region` (`<n>` rounded up to 0.01 MB, so it is
  always above the limit as printed).

Deterministic: the same board, rail, region and job give the same bytes (stable order everywhere: layers in stackup
order, the rail before the reference, vias by board index, decaps by natural ref). Both nets' copper is built on the
first call for a rail and kept with the open board, so a new region of the same rail costs only the clipping.

### Split ESL (`pdn.run`, rail switch `computed_mount_l`)

With `computed_mount_l` off or absent (projects saved before it) every number, warning and finding of `pdn.run` is
exactly as before: each decap's `esl_body` is `null`, `mounts` is `[]` and the top-level `mounts` is `[]`. With it on,
a detected group's ESL is split: `esl_body` is the body ESL of one part: the project's `esl_body_h` override for the
group when given (see below), else the package table (an unconfirmed default),
`mounts` the mounting inductance (H) of each part in `refs` order, computed from its pads, escapes and vias to the
plane pair (spec 6.4), and the group is evaluated as its `n` parts exactly in parallel, each
`ESR + jw(esl_body + mounts[i]) + 1/(jwC derate)`. `esl` is then the effective per-part value,
`n / sum(1 / (esl_body + mounts[i]))`. `unconfirmed_fields` lists `esl_body` and `mount` in place of `esl`:
`esl_body` is confirmed only by an `esl_body_h` override whose source counts as confirmed (the same rule as every
override field: its `confirmed` key, else `source` user / vendor / datasheet, default user); `mount` is
unconfirmed while the mounting-L validation cases fail (`mount_validated[0]` false) or when any part of the group fell
back to the flat 0.3 nH default. So a group with C from the board, confirmed ESR, derate and `esl_body_h`, and
validated mounts with no fallback, is `confirmed`. A project override with a total `esl_h` wins (also over
`esl_body_h`): that group keeps its total ESL, `esl_body: null` and `mounts: []`, and its parts' records stay in `mounts`
with `used_in_pdn: false` for comparison. An override of only C, ESR, derate, `esl_body_h` or n keeps the computed
mounts. An `n` other than the parts on the board gives every part the group's mean mount: those parts' records carry
`used_in_pdn: true` and `mean_of_group: true` (their own `mount_h` is still the part's computed value). Banks added by
the project (no `refs`) are unchanged.

Body-ESL override: a `[[rail.decap]]` table (the rail's `decap` list over RPC) may give `esl_body_h` (H, a positive
finite number; anything else is rejected by `project.open` / `project.save` / the rail check with -32602 naming the
group), with `source` / `confirmed` as for the other override fields. It is used only with `computed_mount_l` on;
with the switch off it is ignored and every result is as without it (an override that gives nothing but
`esl_body_h` does not even change the group's `source`). It is kept on save as written.

`<mount>`: `{ref, group, mount_h, surface_h, via_h, dominant, formula, path_mm: {rail: [[x, y, z]...], ret: [...]},
error, used_in_pdn, mean_of_group?}` (`mean_of_group: true` only as described above). Inductances in H (`mount_h = surface_h + via_h`), `dominant` is `"escape length"`, `"via count"`
or `"depth"`, `formula` the closed form with its sources; `path_mm` the pad centre -> via -> plane polyline of each pad
(mm, z down from the board top; `null` when no geometry was found). With `error` (`no plane pair for this rail`,
`not locally connected: ...`, `rail and return vias coincide (short?)`: a rail and a return via barrel touch or overlap, centres no further apart
than the sum of their radii, ...) the inductances are `null`, the part uses
the flat 0.3 nH default and a `caution` warning names it (one warning for the rail when it has no plane pair).
`mount_validated` is `[ok, reason]` from the mounting-L self-check (it is reported with the switch off as well).

New findings, only with `computed_mount_l` on (severity `warn`, prefix `PDN`):
- `DECAP-LOOP-HIGH`: a part's computed mounting L is over 2 x the lowest computed part of its group (parts with an
  `error` or `used_in_pdn: false` are neither judged nor the best; a group of one never triggers). `why` gives both values, the surface and
  via parts and the dominant one; `fix` by the dominant part: move the via into or next to the pad, add a second via,
  or mount on the side nearer the plane pair. `at_mm` is the rail pad's centre.
- `PLANE-NOT-ADJACENT`: another copper layer lies between the rail plane and its reference plane (`layer` is the rail
  plane's); `why` gives the insulation distance between them (`Stackup.z_between`), which is also `value`.

`pdn.planemap` uses the same decap models as `pdn.run` (split with the switch on). With the switch on, the report's
model-sources table adds `body ESL` and `mount L` per group (a group with a total ESL given shows the computed mount it
does not use), the mounting-L validation state, the formula sources, the spreading limit and the parts on the flat
default.

On the legacy model `pdn.run.share` and `z_elem` have one entry per element of the lumped network, in this order:
`VRM`, each decap group by its `name` (as in `decaps`), and `Plane C` (the static plane capacitance;
absent when the rail has no plane model). `z_elem[name]` is |Z| of that element alone (a decap group
with its `n` parts in parallel), in Ω. `share[name]` is |I_element / I_port|: the port current
passes the plane spreading term in series and then divides between the elements in proportion to
their admittances. The complex shares sum to 1, their magnitudes do not: near an anti-resonance
current circulates between capacitive and inductive elements and a share can far exceed 1 (on the
demo, `Plane C` carries 92 × the port current at 427 MHz). Both are aligned with `f`.

On the legacy model (`plane_model` `"cavity"`), `pdn.planemap` evaluates the `pdn.run` model at one frequency on a
square grid over the plane:
the value of a cell is |V| at its centre per 1 A into the port (Ω), i.e. the lumped network's
impedance plus the cavity transfer impedance from the port to the cell (averaged over the cell's
width). It is the **rectangular approximation** of the plane: the cavity is the bounding box of the
rail's largest fill (`x0_mm`, `y0_mm` is its min corner, also the grid's), so the map is qualitative
where the fill is irregular. Cells whose centre is not in the rail net's zone fill on the plane
layer are NaN. `h_mm` = longer side / `n`; `nx`, `ny` cover the box (centres at
`x0_mm + (i + 0.5) h_mm`, as in `dc.result.grid`). `port_mm` is the port (the mean of the port
part's pads on the net) and `z_port_ohm` is |V| there over the port's own width: it equals |Z| of
`pdn.run` at `f_hz`. Nothing is cached between calls; one takes a few ms on the demo, so the app can
call it as the cursor moves. Its one map is `maps[0]`, with `cavity` `""` and `ports_mm` `[]`.

`dc.result.vias` has one entry per barrel segment of every via and plated hole of the net, between
two consecutive layers it connects (`from_layer` is the upper one in the stackup). `name` is
`via <k>` (k = index of the via in the board file) or `pad <ref>.<number>`. `uuid` is the KiCad uuid of that via or pad (several pads may share one `pad <ref>.<number>` name; the uuid tells them apart). `current_a` is in
**A**, positive from `from_layer` to `to_layer`; a segment on copper not connected to the source
has `connected: false` and `current_a: 0`. `via_current_max_a` is the largest |current| over the
connected segments (0 when there are none). The same records are in `results.npz` as parallel
arrays `<net>/dc/vias/{name, x_m, y_m, from_layer, to_layer, current_a, connected}`.

`limit_a` is the IPC-2221 current limit of that barrel (external-conductor formula on the plating
annulus, 10 °C rise, 25 µm plating; `pad <ref>.<number>` segments use the pad's drill): 1.80 A for a
0.3 mm drill. Show via current against it; do not recompute it client side.

`findings` (in `dc.result` and `pdn.run`) is generated by the engine, sorted `fail`, `warn`, `info`:
`{id, severity, rule, title, why, fix, net, layer, at_mm, f_hz, value, limit, parts, vias, items}`. `id` is a rule prefix
and a running number per result (`IR-001`, `VIA-001`, `PDN-001`, `MODEL-001`). `rule` is one of
`DC-DROP`, `DC-BAND`, `GND-RISE`, `VIA-CURRENT` (one per via over its limit), `COPPER-CURRENT` from `dc.result`, and `PDN-TARGET`,
`PDN-FMAX`, `PDN-CAVITY`, `MODEL-UNCONFIRMED` (one per unconfirmed decap group), `DECAP-LOOP-HIGH`, `PLANE-NOT-ADJACENT` and `DECAP-FAR` (plane model; see above) from `pdn.run`. `dc.result` also carries `ZONE-FILL` (id prefix `FILL`, severity `warn`): one per `ZONE-STALE` / `ZONE-UNFILLED` warning whose net is the rail's `net` or `ref_net`; `title` `Zone fill of <net> on <layer> is stale` or `… is missing`, `layer` set, `at_mm` the centroid of the overlap with the other net's copper, or of the largest piece of fill past the outline or inside the keepout (stale), or `null` (missing), `value` and `limit` empty.
With `budget_mode` `"rail+return"` and a return solved, `DC-BAND` (and the `caution` warning "the budget lies inside the copper-thickness tolerance band of rail drop + GND rise") checks the worst load's rail drop + GND rise at -10 % copper (`total / 0.9`; both nets scale as 1/t); no `DC-BAND` when a total already fails (`GND-RISE`).
`parts` (reference designators), `vias` (barrel names as in `dc.result.vias[].name`) and `items` (KiCad uuids) are always present, empty lists when none. `VIA-CURRENT`: `vias` is its barrel. `DC-DROP` / `DC-BAND`: `parts` is the worst sink, `vias` the rail's connected barrels within 2 mm (centre distance) of the finding's hotspot, nearest first, at most 8, plus the most loaded barrel if not listed (at most 9; with no hotspot, just the most loaded). `MODEL-UNCONFIRMED`: the group's `refs`. `PDN-TARGET` / `PDN-FMAX`: the refs of every capacitor group the `fix` text names. `GND-RISE` and `GND-RISE-COMBINED` (in `dc.gnd_combined`): `parts` is the load. With `budget_mode` `"rail+return"`, `DC-BAND` names the worst load by rail drop + GND rise, its `vias` as above. `DECAP-LOOP-HIGH` and `DECAP-FAR`: `parts` is its capacitor. VIA-CURRENT findings on the return (title ending ` (return)`) and those of `view3d.scene` name their barrel as above. `ZONE-FILL`, `PLANE-NOT-ADJACENT` and `PDN-CAVITY`: none. `items` is resolved by the RPC layer: the footprint uuids of `parts`, then the uuids of `vias` (`via <k>`: that via; `pad <ref>.<number>`: every plated pad with that ref and number), in that order, without repeats; empty uuids are skipped, so a board file without uuids gives `[]`.
`findings` has one `PDN-TARGET` per over-target interval: each contiguous run of the result's
frequency grid up to `f_max` (with `f_max` itself) where `|Z| > z_target`, in frequency order. Its
`title` names the interval by its first and last grid point over the target (`|Z| exceeds target from
4.10 to 17.3 MHz`); `f_hz` and `value` are the interval's worst point. An interval whose worst point is
`f_max` itself is reported by `PDN-FMAX` alone (its `why` says where that interval starts), so the two
never repeat a point. `markers.M1` is unchanged: the worst point of the first interval.
If computing findings (or via limits) fails, the result is still returned with `findings: []` (`limit_a: null` for limits) and a warning `findings unavailable: <Type>: <message>` of severity `unvalidated`.
`why` is the mechanism, `fix` a concrete change naming layers, positions and parts. `at_mm` is
`[x, y]` in mm or `null`, `layer` and `f_hz` may be `null`; `value` and `limit` are display strings
with 3 significant digits (`35.5 mV`, `8.50 mΩ`, `990 kHz`; for `MODEL-UNCONFIRMED`: the unconfirmed
fields and `confirmed`).

Every `warnings` list holds objects `{text, severity, net?, code?}`. `code` is a stable identifier when the warning has one: `ZONE-STALE` (on a layer, a zone's stored fill overlaps another net's pads, tracks, arcs or vias, reaches past the zone's outline, or lies inside a rule area whose `keepout` has `copperpour not_allowed`, each by more than 0.01 mm² after a 5 µm edge tolerance (outline grown, keepout shrunk): the fill is older than the last edit; one warning per cause; a fill stale only from a larger clearance is not detected) and `ZONE-UNFILLED` (a zone layer has no stored fill), both `unvalidated`. The `warnings` of `dc.result` and `pdn.run` begin with the board's `unvalidated` warnings that count against the rail, by the report's rule (validation status): those whose `net` is the rail's `net` or `ref_net`, and those with no `net`; these also carry `layer` and `at_mm` (`[x, y]` mm) when known. So a stale or missing fill of the rail tags the result `UNVALIDATED` in the app as it makes the report NOT SIGNED OFF. `severity` is `info` (no effect on
the result), `caution` (the result holds; read it with this in mind, e.g. copper islands ignored)
or `unvalidated` (the result rests on an assumption outside the validated range: default stackup,
unfilled zones on a solved net, cell cap, mesh not converged, padstack / backdrill / custom-pad
approximations, no plane cavity model). `net` is set when the warning concerns one net.
A decap group is `confirmed` only when C (board value or user), ESR, ESL and DC-bias derating
all come from confirmed sources; `unconfirmed_fields` lists the rest.

`rail` has the same shape as a `[[rail]]` table of the project file, for example:

```json
{"net": "+0V85_CORE", "voltage": 0.85, "source": {"ref": "U3"},
 "sinks": [{"ref": "U1", "current_a": 9.0}], "budget_pct": 3.0, "load_step_a": 3.0,
 "vrm": {"r_ohm": 0.0005, "l_h": 8e-10}}
```


## Assumed load currents

A sink with `assumed: "<why>"` holds a suggested current that the user has not confirmed. It is solved like any other, and every result
of its rail carries the unvalidated warning `load currents of <net> not confirmed: <refs>`, so the rail is never signed off: a guess that
is too low would pass a rail that fails. (The PDN carries it only while the load step is the default, which comes from those currents.)
Confirming means sending the sink without `assumed`.

## Jumpers

`jumpers: {ref: state}` says how jumpers are on the real board; the board file is not changed. `state` is `"open"` or `"bridged"`, for a
jumper between three nets `"open"`, `"1-2"` or `"2-3"` (its pads); anything else is -32602. `rails.suggest`, `tree.detect`, `tree.check`
and `tree.run` take it. Without an entry a jumper is as drawn, and a two-pad one drawn open is taken as bridged unless both of its nets
have a supply of their own (`conflict`); a three-way one that is not drawn bridged is undecided (`state: ""`). In `rails.suggest`,
`other` is the net the jumper joins this one to (`""`: none), `ways` the nets each position of a three-way jumper joins, and `board` a
whole board (such as a Nucleo) on it, which may drive that supply itself.

## Errors

| Code | Meaning |
|---|---|
| -32700 | line is not JSON |
| -32600 | invalid request: the line is JSON but not an object, or `method` is not a string (`id` is `null` when the request has none) |
| -32601 | unknown method |
| -32602 | missing or invalid parameter (including project-shape errors in `rail`); also a PDN job that cannot serve the request: `pdn.effectiveness` or `pdn.touchstone` on a legacy-model job, or on a run swept with direct solves that kept Z_board at only some of its frequencies (the message says how many); `pdn.fullwave.estimate` / `pdn.fullwave.run` on a legacy-model job or a closed board, `pdn.fullwave.run` without a `preset` and no estimate default to take (`pass 'preset' ...`), and either while a check runs (`a full-wave check is already running (<fw_job_id>): ...`); a `fw_job_id` of another rail net |
| -32603 | internal error (a bug: message carries a short traceback) |
| 1001 | setup error: the rail does not match the board: net, `ref_net`, source, return source, sink or port refdes not found, or a part with no pad on the net (message names the problem and close matches). `dc.run`, `tree.run`, `pdn.run`, `pdn.start` and `pdn.planemap` check the whole rail on the call itself; `tree.run` also names a missing value, a net fed twice, a loop, and (on `tree.result`) a supply that collapses under its load; `pdn.planemap` also returns `no plane pair for <net>/<ref_net>` when the rail net or its reference net has no zone fill to form a plane pair. |
| 1002 | file error: missing, unreadable or not a KiCad board; a file that cannot be written (`report.export`, `pdn.touchstone`) |
| 1004 | `dc.result` (also `report.export`, `view3d.scene`) for a job whose result is no longer kept: run `dc.run` again. `pdn.result`, `pdn.effectiveness`, `pdn.touchstone` (and `report.export` for its `pdn_job_id`) for a PDN job no longer kept, or (`pdn.effectiveness`, `pdn.touchstone`) whose plane model is no longer cached: run `pdn.start` again. `pdn.fullwave.result`, `pdn.fullwave.cancel` (and `pdn.result`, `report.export` for its `fw_job_id`) for a check no longer kept: run it again |
| 1006 | `view3d.scene`: the scene's encoded result is over 25 MB (`scene is <n> MB, over the 25 MB limit: pick a smaller region`) |
| 1007 | full-wave check failed (`pdn.fullwave.*`): openEMS not found (`openEMS not found: ...`), openEMS failed (exit code and its last 20 lines of output), its timing or set-up failed or took too long, the model refused (e.g. the sign-off port outside `region_mm`), the time limit used up before a run could start (the runs before it kept), an estimate past its 300 s bound (`the estimate took longer than 300 s ...`, or `the estimate waited 300 s for openEMS ...` while another estimate used it); `pdn.result` and `report.export` with the `fw_job_id` of a check that failed: its error |
| 1008 | full-wave check cancelled (`pdn.fullwave.cancel`): the message is `cancelled` (also from `pdn.result` and `report.export` with its `fw_job_id`); a check or estimate the engine stopped, or did not start, because it is closing: `cancelled: the engine is shutting down` |
| 1009 | signal integrity run cancelled (`si.cancel`): the message is `cancelled` |

## Link process

`emsolver link` (the same binary, its own process, so a hung or crashed KiCad never blocks solving) connects to a
running KiCad 10 PCB Editor and speaks JSON-RPC 2.0 on stdin/stdout with the same framing and error shape as
`emsolver serve`. Requests run one at a time in the order they arrive, so of several `link.select` the last one wins.
stdout carries only the protocol; log lines go to stderr. When stdin ends (the app went away) the link disconnects and
exits within about a second (a request's KiCad call already under way finishes first, at most its timeout: 3 s, 30 s
for the board text or for selecting nets, about 60 s for a refill). It connects only
to KiCad's local API socket (`ipc://…`, a named pipe on Windows). It reads and selects; it changes the board only in two
ways, each only when the app asks from a user's button press: `link.refill`, and the marker items and the map on
User.Comments (`link.markers.place`, `link.markers.clear`, `link.map.show`, `link.map.clear`). The snapshot and the board hash
leave CopperEM's own maps out. It never enables a layer, saves, reverts or edits any other item.

The KiCad token comes from the environment only: `EMSOLVER_KICAD_TOKEN`, bound to the socket in `EMSOLVER_KICAD_SOCKET` (the one the hand-off named). `link.connect` sends the token only when its `socket` equals that one (compared exactly, after stripping surrounding whitespace); to any other socket it sends none, which a KiCad started by hand accepts. There is no `token` parameter (one passed is ignored).
It never appears in a result, error, notification or log line: everything the link writes is scrubbed of it. A
reconnect sends no token, because a KiCad restarted at the same socket is a new instance with a new token.

| Method | Params | Result |
|---|---|---|
| `link.connect` | `{socket}` | `{kicad_version, api_version, board: {name, path, project_dir} \| null}`. `socket` must start with `ipc://` (else -32602). `kicad_version` is KiCad's `major.minor.patch` (`10.0.9`); `api_version` is the KiCad API version kicad-python 0.9.3 was built for (`10.0.8`). `board` is the board open in the PCB Editor: `name` its file name, `path` the full path, `project_dir` its project folder; a board never saved has `name` `""`, `path` and `project_dir` `null`; `board` is `null` when none is open. KiCad older than 10.0: 2002 `KiCad 9.0.4 found: the KiCad link needs KiCad 10.0 or later; file-based solving still works`, and the link stays `off`. Nothing answering at the socket, or another KiCad instance there (its token differs): 2001. Connecting while linked replaces the connection. KiCad's selection at connect is the baseline and is not sent as `link.selection` |
| `link.status` | — | `{state: "off" \| "linked" \| "lost", kicad_version?, board?, unsupported: [feature]}` (`kicad_version` and `board` only while linked) |
| `link.select` | `{uuids?, zones?: [{net, layer}], nets?, zoom?}` | `{selected}`: replaces KiCad's selection, in one ClearSelection and one AddToSelection call, with the items of `uuids` (KiCad skips unknown ones), every copper zone of `net` that has `layer` among its layers, and every track, arc and via of each net in `nets`; `selected` counts what KiCad selected. An empty request clears the selection (0). `zoom: true` then frames KiCad's view on the selection (`common.Control.zoomFitSelection`); when this KiCad cannot zoom the selection still stands and `zoom` is listed as unsupported. Bad shapes are -32602 |
| `link.clear_selection` | — | `{selected: 0}`: the same as `link.select {}` |
| `link.disconnect` | — | `{}`: drops the connection; the state is `off` and the link does not reconnect. Fine when already off |
| `link.snapshot` | `{dir}` | `{path, sha256, bytes, ms}`: reads the open board's text from KiCad (with its unsaved edits) and writes it zstd-compressed to `<dir>/<sha256[:16]>.kicad_pcb.zst`. `dir` must be an absolute path (else -32602) and is created if missing; the file name comes from the hash only; the file is written to a temporary file in `dir` and renamed, and a file of that name already there is reused, not rewritten (a folder that cannot be written is 1002 naming it). `sha256` is the full hex of the board text encoded as UTF-8, equal to the engine's `Board.sha256` of that file; `bytes` is the compressed size. The text itself never appears in a result, log line or notification. Open it with `board.open {path, live: true}`. A snapshot also refreshes the cached hash of `link.board_hash`. The board text call has 30 s instead of 3 s (2006 after that) |
| `link.board_hash` | — | `{sha256, ms, fresh}`: the hash of the board text as `link.snapshot` computes it (`ms` is how long computing it took). It is recomputed only when the last computation is older than `max(2 s, 10 × its duration)`; otherwise the cached hash comes back with `fresh: false`. The cache is dropped when the board changes, the link is lost or disconnected, and by `link.refill` and the marker methods. For the app to notice edits while a LIVE result is shown |
| `link.refill` | — | `{ms}`: refills every zone of the open board and waits for the fill: 60 s at most in all, the refill request included (KiCad answers "busy" while it fills; the link asks again every 0.25 s and no request waits past the 60 s, so the link holds KiCad for about 60.1 s at most), then 2006 (KiCad may still finish the fill). Other link calls wait meanwhile. Changes the board (a user's button press only) |
| `link.netclasses` | — | `{classes: {net: KiCad net class name}}`: for every net of the board; feed it to `nets.classify` as `netclasses` |
| `link.stackup` | — | `{layers: [{name, type: "copper"\|"dielectric"\|"other", thickness_mm, parts: [{thickness_mm, epsilon_r, loss_tangent}]}]}` in KiCad's order (top to bottom): the shape `board.compare_stackup` takes. `name` of a copper layer is its canonical name (`F.Cu`); dielectrics are `dielectric 1`, …; `parts` is filled for dielectrics only |
| `link.markers.place` | `{markers: [{label, at_mm: [x, y], r_mm?}]}` | `{placed}`: puts a circle (radius `r_mm`, default 1.5 mm, 0.15 mm solid line, not filled) and a text (`label`, 1.0 mm high, 0.15 mm stroke, left aligned and vertically centred 0.5 mm right of the circle) per marker on User.Comments (`Cmts.User`), and removes the markers already there, grouped or not, so a second call replaces the first (an empty list just removes them: `placed: 0`). A **marker** is a text on User.Comments starting with `CopperEM ` together with the User.Comments circle laid out for it as above (within 1 µm); nothing else is ever removed. The removal and the new items are one undo step (`CopperEM: markers`); the new items are then grouped in a group named `CopperEM markers`, a second undo step (KiCad cannot group items made in the same step), so the first Ctrl+Z in KiCad ungroups the markers and the second removes them. The group holds exactly the items this call created, found on the board by label and position (texts) and centre and radius (circles); an item the user or another program adds meanwhile is not taken. An earlier `CopperEM markers` group is removed only when it holds markers and nothing else; otherwise only its markers go and the group stays with the rest (logged). When KiCad does not make the group (or does not create every item), the new items are removed again (best effort, logged) and the call fails: 2003 when KiCad refused an item or the group (markers are then listed as unsupported; the link stays linked), 2006 on a timeout; a marker that could not be removed again is still removed by `link.markers.clear`. A `label` not starting with `CopperEM ` gets that prefix. At most 500 markers; `label` a string of at most 200 characters; `at_mm` two finite numbers; `r_mm` finite, above 0 and at most 50 (else -32602). When User.Comments is not enabled on the board: 2005 `User.Comments is off on this board: enable it in Board Setup > Board Editor Layers, then place the markers again`; the link never enables it |
| `link.markers.clear` | — | `{removed}`: removes every marker (as defined for `link.markers.place`, grouped or not) and every `CopperEM markers` group that holds markers and nothing else, in one undo step; a group that holds anything else stays, with it (only its markers go), and so does an empty one. `removed` counts the items (a marker is two), not the groups. Nothing to remove: `{removed: 0}` and KiCad is not touched |
| `link.map.show` | `{x0_mm, y0_mm, h_mm, nx, ny, values: <b64 float32 (ny, nx)>, top, sha256, rings_mm?: [[x, y]], outlines_mm?: [[[x, y]]], zoom?}` | `{shown}`: draws a map (one layer of `dc.result`'s drop, or `pdn.planemap`; NaN: no copper) on User.Comments as a reference image, which KiCad never plots, with a ring at each of `rings_mm` (at most 500; one inside an earlier ring is left out) and each closed line of `outlines_mm` in white; `zoom: true` then frames KiCad's view on it and leaves nothing selected, Turbo from 0 to `top`. It replaces an earlier CopperEM map in the same undo step (`CopperEM: map`). `sha256` is the hash of the board that was solved: when KiCad's board differs, nothing is drawn and `shown` is `false`. A map longer than 2000 cells is drawn with several cells per pixel, each the largest value among them. The visible and the active layer are remembered, then only User.Comments, Edge.Cuts, the front silkscreen and the front courtyard are shown. 2005 when User.Comments is not enabled (never enabled by the link). At most 16 million cells |
| `link.map.clear` | — | `{removed}`: removes CopperEM's maps (images whose PNG carries the mark `CopperEM map`), nothing else, in one undo step, and restores the layers shown before the first map, unless the user changed them since |

Notifications:

- `link.state {state, kicad_version?, board?, reason?}` on every change: connected, disconnected, lost (`reason` is the
  2001 message), linked again, and a change of KiCad's board seen by the document poll (another board opened, a new
  board saved for the first time, the board closed: `board: null`). `kicad_version` and `board` are there while linked.
- `link.selection {items: [{kind, uuid, net, ref, layer}]}` when KiCad's selection changes. `kind` is one of
  `footprint pad track arc via zone other`; `ref` is set for footprints (pads carry `""`); `net` for pads, tracks,
  arcs, vias and zones; `layer` for footprints, tracks, arcs and zones (a zone on several layers comes once per
  layer). A selection whose set of uuids equals the one the link itself set within the last 1 s is not sent: that is
  KiCad showing `link.select`'s result. The selection KiCad has when the link connects, reconnects or first sees a
  board is that board's baseline and is not sent either. The link asks KiCad only for footprints, pads, tracks, arcs,
  vias and zones (texts, graphics and dimensions in the selection are left out); a selected item it cannot read is
  skipped (stderr names its type once) and never makes the link `lost`. `other` is a zone that is not copper (a rule
  area).

States: `off` until `link.connect` and after `link.disconnect`. `linked`: KiCad's selection is read every 250 ms and
its open board every 1 s (a call that finds the board closed or replaced reads it at once). `lost` once a KiCad call
fails with 2001 (KiCad closed, crashed, or its API was turned off; found at the next poll, or at once when a call is in flight: the socket is closed when its connection drops): every
call then fails with 2001 and that reason, and the link tries to connect again every 2 s; when KiCad answers, it sends
`link.state` `linked`. One lock serialises every KiCad call, the poller's and the requests'. A KiCad call that gets
no answer within 3 s is 2006 and changes nothing (the board text has 30 s, a `link.select` with `nets` 30 s for fetching the board's copper items and for the selection, a refill 60 s in all). A commit that was opened for the markers and then failed is dropped, so KiCad is never left with one open. Each connection to KiCad has its own client name (`CopperEM-<pid>-<n>`): KiCad keeps an open commit per client name, so one left behind by a lost connection cannot block markers after the link reconnects.

A KiCad call answered "not supported" (2003) turns off just its feature until the next connect, and
`link.status.unsupported` lists it: `select` (`link.select` and `link.clear_selection` then fail at once with 2003),
`zoom` (`link.select` still selects), `selection` (KiCad's selection is no longer read), `board` (KiCad's open board), `board_text` (`link.snapshot`, `link.board_hash`), `refill`, `netclasses`, `stackup`, `markers` (both marker methods).

| Code | Meaning |
|---|---|
| 2001 | KiCad not reachable: closed, crashed, its API turned off, nothing at the socket, or another KiCad instance there; while `lost` every KiCad call fails with it |
| 2002 | KiCad version not supported (older than 10.0) |
| 2003 | not supported by this KiCad (the feature is turned off and listed in `link.status.unsupported`) |
| 2004 | no board open in KiCad (or the board was closed or replaced since the link read it) |
| 2005 | User.Comments layer is off |
| 2006 | KiCad busy: no answer within 3 s (30 s for the board text of `link.snapshot` and `link.board_hash` and for `link.select` with `nets`, 60 s in all for `link.refill`), or KiCad not ready yet; try again |
| 2007 | not connected: call `link.connect` first |

Bad parameters are -32602 and a bug is -32603, as in the engine.
