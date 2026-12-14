# Engine JSON-RPC interface

`emsolver serve` speaks JSON-RPC 2.0 over stdin/stdout, one JSON object per line. The desktop
app starts it as a sidecar; the KiCad bridge talks to the app, not to the engine. The link to a
running KiCad is a separate process, `emsolver link` (see [Link process](#link-process)).

Units: geometry in **mm**, drop maps in **mV**, current density in **A/mm**, everything else SI.
Arrays of map data are base64-encoded little-endian float32, row-major `(ny, nx)`; NaN = no copper.
`dc.result.delta` is the change of the worst drop at the last genuine refinement (h → h/2); it is `null`
when the cell limit stopped refinement before any such step, and `converged` is then `false`.

## Methods

| Method | Params | Result |
|---|---|---|
| `engine.version` | — | `{version}` |
| `board.open` | `{path, live?: bool}` | `{board_id, live, sha256, layers, nets, warnings, outline_mm, stackup: [{name, thickness_mm}] (copper layers, F.Cu first, same order as layers), footprints: [{ref, value, lib_id, layer, at_mm, angle_deg, bbox_mm, uuid}]}` (`path` is a `.kicad_pcb` or a zstd-compressed `.kicad_pcb.zst` (text, at most 512 MiB decompressed; a corrupt or oversized one is 1002); `sha256` is the full hash of the board text (UTF-8), `board_id` is its first 12 hex digits. `live: true` (default false; a non-boolean is -32602) marks a board read from a running KiCad that may hold unsaved edits, and a compressed board (a name ending `.zst`, as `.kicad_pcb.zst`: snapshots are the only compressed boards CopperEM writes) is always live, whatever `live` says and also when `project.open` opens it: its `board_id` is `live-` + the 12 digits, so a file open and a live open of the same text are two boards; a result solved on it is never signed off (verdict `NOT SIGNED OFF`, reason `solved live from KiCad (board not saved)`, unless `FAIL`) and its report's `Source` row reads `LIVE from KiCad (unsaved edits possible), snapshot <file name>`, else `KiCad board file`) (`uuid` on footprints, tracks, vias, pads and arcs is the item's KiCad uuid, `""` when the file has none, `tstamp` of older files counts; `bbox_mm` = `[x0, y0, x1, y1]`, pad bounds + 0.25 mm; no pads: `at_mm` ± 0.5) |
| `board.close` | `{board_id}` | `{closed}`: drops the parsed board; `closed` is false when the id was not open (unknown or already closed) |
| `project.open` | `{path}` | `{path, board: <board.open result>, board_path (absolute, the value `project.save` takes as `board`), rails: [<rail>], overrides: {net: cls}}` (the board path in the project file is resolved relative to it; `rail` is the same shape `dc.run` takes: `net, ref_net, voltage, ripple_pct, budget_pct, load_step_a, fmax_hz, temp_c, source: {ref}, sinks: [{ref, current_a}], port: {ref}`, plus `vrm: {r_ohm, l_h, source}` and `decap: [...]` when present). Missing file: 1002; invalid project: -32602 |
| `project.save` | `{path, board, rails, overrides}` | `{path, sha256}`. `board` is the board file: an absolute path (as `project.open` returns it) is written relative to the project file with forward slashes (`boards/main.kicad_pcb`, `../main.kicad_pcb`), and stays absolute only when no relative path exists (another Windows drive); a relative path is taken as relative to the project file and written with forward slashes. Every rail is validated first (-32602 on failure, an existing file is left untouched); the file is written atomically |
| `board.geometry` | `{board_id, layer}` | `{layer, nets: {net: [{outer, holes}]}, tracks: [{net, start: [x, y], end: [x, y], width, uuid}], vias: [{net, at: [x, y], d, drill, layers: [from, to], uuid}], pads: [{ref, number, net, poly, uuid}], zones: [{net, rings}], arcs: [{net, points, width, uuid}]}` (mm; `tracks` are the ones on this layer, `vias` are every via on the board (not filtered by layer; `layers` are its two end layers), `pads` have copper on the layer, one entry per polygon part so a custom pad with disjoint parts appears once per part, `zones` are the filled rings, `arcs` are tessellated to 1 µm) |
| `nets.classify` | `{board_id, overrides?, netclasses?}` | `[{net, cls, rule, reason, confirmed}]` (`netclasses` is `{net: KiCad net class name}`; a non-object or non-string value is -32602. Rule 7 maps the class name, case-insensitively, to the first matching class of `power` `(pwr\|power\|supply\|vcc\|vdd\|rail\|^\+?\d+v)`, `switching` `(^sw\|switch)`, `rf` `(^rf\|antenna)`, `high_speed` `(ddr\|usb\|pcie\|eth\|mipi\|hdmi\|lvds\|diff\|hs\|\d+\s*r?ohm\|imped)`, `analog` `(analog\|^an_\|adc\|sense\|vref)`, with reason `KiCad net class '<name>'`; it runs after overrides and before rules 1 to 6, and `Default` or a non-matching name falls through) |
| `board.compare_stackup` | `{board_id, stackup}` | `{same, differences: [string]}`: `stackup` is the `layers` list of `link.stackup`, KiCad order, each `{name, type: "copper"\|"dielectric"\|"other", thickness_mm, parts: [{thickness_mm, epsilon_r, loss_tangent}]}` (`thickness_mm` needed for copper, `parts` for dielectric; bad shape is -32602). Copper layers are matched by name and order (a different list is one difference, `copper layers differ: F.Cu, In1.Cu, In2.Cu, B.Cu in the board file, F.Cu, B.Cu in KiCad`, and nothing else is compared); then copper thickness (±0.5 µm, `B.Cu: thickness 35.0 µm in the board file, 18.0 µm in KiCad`) and each dielectric between two copper layers, combined with the importer's own rule (thickness ±0.5 µm, εr ±0.005, tan δ ±1e-4, e.g. `dielectric between F.Cu and In1.Cu: εr 4.30 in the board file, 4.10 in KiCad`) |
| `dc.run` | `{board_id, rail}` | `{job_id}`, then `dc.progress` notifications `{job_id, step, steps, h}` (`h`: the next solve's cell size, in metres) |
| `dc.result` | `{job_id}` (waits for the job) | `{converged, delta, h_mm, max_drop_v, band_v, budget_v, passed, load_drops, pad_drops, grid: {x0_mm, y0_mm, h_mm, nx, ny, layers}, drop_mv: [b64 per layer], j_a_per_mm: [b64 per layer], warnings, via_current_max_a, vias: [{name, at_mm, net, from_layer, to_layer, current_a, connected, limit_a, uuid}], findings: [<finding>]}` |
| `pdn.run` | `{board_id, rail}` | `{f, z, z_lo, z_hi, z_target, f_max, markers: {M1, M2, M3}, unconfirmed, warnings, decaps: [{name, n, c, esr, esl, derate, source, confirmed, unconfirmed_fields, refs}], share: {name: [\|share\| per f]}, z_elem: {name: [\|Z\| per f]}, findings: [<finding>]}` |
| `pdn.planemap` | `{board_id, rail, f_hz, n?}` | `{f_hz, x0_mm, y0_mm, h_mm, nx, ny, z_ohm: <b64 float32 (ny, nx)>, port_mm, z_port_ohm}`: \|V\| over the plane per 1 A into the port at `f_hz` (`n` cells across the longer side, default 96, 1 to 1024). No plane pair: 1001 `no plane pair for <net>/<ref_net>` |
| `report.export` | `{board_id, rail, dc_job_id, path, project_name?, overrides?}` | `{path, verdict, warn_findings}`: writes the sign-off report (one self-contained HTML page, A4 print layout) to `path`. Uses the kept DC result of `dc_job_id` (1004 if it was evicted, as `dc.result`) and re-runs `pdn.run` for `rail`. `verdict` is `PASS`, `FAIL` or `NOT SIGNED OFF`; `warn_findings` counts the findings of severity `warn`. `overrides` are the project's class overrides (`{net: cls}`, default none): the rail net's class is confirmed only by an override. `project_name` defaults to the board file's name without extension |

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

`report.export.verdict`: `FAIL` if any finding has severity `fail`; `PASS` only if the DC budget passed, no `PDN-TARGET` or `PDN-FMAX` finding exists, no decap group or VRM model is pending confirmation, the validation status is `validated` and the rail net's class is confirmed (an entry in `overrides`, as the app's status rule); otherwise `NOT SIGNED OFF` (the report states why). A `PASS` with `warn` findings (`VIA-CURRENT`, `DC-BAND`, ...) reads `PASS · N warnings` in the report, as in the app. The report lists the assumptions, model sources, convergence, validation status with every unvalidated warning, findings with why and fix, and warnings. `report.export` rejects with -32602 a `dc_job_id` that was solved on another board, or for a rail whose settings differ from the supplied `rail` (the message names the differing keys, e.g. `budget_pct`): pass the same `rail` that produced the DC job. It creates missing parent directories of `path` and writes atomically (temporary file in the same directory, then rename); a path that cannot be created or written returns 1002 naming the path and the OS reason.

`pdn.run.f` is the 80-per-decade grid from 100 kHz to 1 GHz plus points added around every local
maximum of |Z| and of `z_hi` until the step there is 0.01 % in frequency, so its length varies.
`markers.M1` is the worst point `[f, |Z|]` of the first band (up to `f_max`) where |Z| exceeds
`z_target`, or `null`; `M2` is the point `[f_max, |Z|]` at `f_max`; `M3` is the point `[f, |Z|]` of the first cavity mode (`null` with no plane).

`pdn.run.share` and `z_elem` have one entry per element of the lumped network, in this order:
`VRM`, each decap group by its `name` (as in `decaps`), and `Plane C` (the static plane capacitance;
absent when the rail has no plane model). `z_elem[name]` is |Z| of that element alone (a decap group
with its `n` parts in parallel), in Ω. `share[name]` is |I_element / I_port|: the port current
passes the plane spreading term in series and then divides between the elements in proportion to
their admittances. The complex shares sum to 1, their magnitudes do not: near an anti-resonance
current circulates between capacitive and inductive elements and a share can far exceed 1 (on the
demo, `Plane C` carries 92 × the port current at 427 MHz). Both are aligned with `f`.

`pdn.planemap` evaluates the `pdn.run` model at one frequency on a square grid over the plane:
the value of a cell is |V| at its centre per 1 A into the port (Ω), i.e. the lumped network's
impedance plus the cavity transfer impedance from the port to the cell (averaged over the cell's
width). It is the **rectangular approximation** of the plane: the cavity is the bounding box of the
rail's largest fill (`x0_mm`, `y0_mm` is its min corner, also the grid's), so the map is qualitative
where the fill is irregular. Cells whose centre is not in the rail net's zone fill on the plane
layer are NaN. `h_mm` = longer side / `n`; `nx`, `ny` cover the box (centres at
`x0_mm + (i + 0.5) h_mm`, as in `dc.result.grid`). `port_mm` is the port (the mean of the port
part's pads on the net) and `z_port_ohm` is |V| there over the port's own width: it equals |Z| of
`pdn.run` at `f_hz`. Nothing is cached between calls; one takes a few ms on the demo, so the app can
call it as the cursor moves.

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
`DC-DROP`, `DC-BAND`, `VIA-CURRENT` (one per via over its limit) from `dc.result`, and `PDN-TARGET`,
`PDN-FMAX`, `PDN-CAVITY`, `MODEL-UNCONFIRMED` (one per unconfirmed decap group) from `pdn.run`. `dc.result` also carries `ZONE-FILL` (id prefix `FILL`, severity `warn`): one per `ZONE-STALE` / `ZONE-UNFILLED` warning whose net is the rail's `net` or `ref_net`; `title` `Zone fill of <net> on <layer> is stale` or `… is missing`, `layer` set, `at_mm` the centroid of the overlap with the other net's copper, or of the largest piece of fill past the outline or inside the keepout (stale), or `null` (missing), `value` and `limit` empty.
`parts` (reference designators), `vias` (barrel names as in `dc.result.vias[].name`) and `items` (KiCad uuids) are always present, empty lists when none. `VIA-CURRENT`: `vias` is its barrel. `DC-DROP` / `DC-BAND`: `parts` is the worst sink, `vias` the rail's connected barrels within 2 mm (centre distance) of the finding's hotspot, nearest first, at most 8, plus the most loaded barrel if not listed (at most 9; with no hotspot, just the most loaded). `MODEL-UNCONFIRMED`: the group's `refs`. `PDN-TARGET` / `PDN-FMAX`: the refs of every capacitor group the `fix` text names. `ZONE-FILL` and `PDN-CAVITY`: none. `items` is resolved by the RPC layer: the footprint uuids of `parts`, then the uuids of `vias` (`via <k>`: that via; `pad <ref>.<number>`: every plated pad with that ref and number), in that order, without repeats; empty uuids are skipped, so a board file without uuids gives `[]`.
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

## Errors

| Code | Meaning |
|---|---|
| -32700 | line is not JSON |
| -32600 | invalid request: the line is JSON but not an object, or `method` is not a string (`id` is `null` when the request has none) |
| -32601 | unknown method |
| -32602 | missing or invalid parameter (including project-shape errors in `rail`) |
| -32603 | internal error (a bug: message carries a short traceback) |
| 1001 | setup error: the rail does not match the board: net, `ref_net`, source, sink or port refdes not found, or a part with no pad on the net (message names the problem and close matches). `dc.run`, `pdn.run` and `pdn.planemap` check the whole rail on the call itself; `pdn.planemap` also returns `no plane pair for <net>/<ref_net>` when the rail net or its reference net has no zone fill to form a plane pair. |
| 1002 | file error: missing, unreadable or not a KiCad board |
| 1004 | `dc.result` for a job whose result is no longer kept: run `dc.run` again |

## Link process

`emsolver link` (the same binary, its own process, so a hung or crashed KiCad never blocks solving) connects to a
running KiCad 10 PCB Editor and speaks JSON-RPC 2.0 on stdin/stdout with the same framing and error shape as
`emsolver serve`. Requests run one at a time in the order they arrive, so of several `link.select` the last one wins.
stdout carries only the protocol; log lines go to stderr. When stdin ends (the app went away) the link disconnects and
exits within about a second (a request's KiCad call already under way finishes first, at most its timeout: 3 s, 30 s
for the board text or for selecting nets, about 60 s for a refill). It connects only
to KiCad's local API socket (`ipc://…`, a named pipe on Windows). It reads and selects; it changes the board only in two
ways, each only when the app asks from a user's button press: `link.refill` and the marker items on User.Comments
(`link.markers.place`, `link.markers.clear`). It never enables a layer, saves, reverts or edits any other item.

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
