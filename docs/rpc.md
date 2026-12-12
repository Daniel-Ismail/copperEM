# Engine JSON-RPC interface

`emsolver serve` speaks JSON-RPC 2.0 over stdin/stdout, one JSON object per line. The desktop
app starts it as a sidecar; the KiCad bridge talks to the app, not to the engine.

Units: geometry in **mm**, drop maps in **mV**, current density in **A/mm**, everything else SI.
Arrays of map data are base64-encoded little-endian float32, row-major `(ny, nx)`; NaN = no copper.
`dc.result.delta` is the change of the worst drop at the last genuine refinement (h → h/2); it is `null`
when the cell limit stopped refinement before any such step, and `converged` is then `false`.

## Methods

| Method | Params | Result |
|---|---|---|
| `engine.version` | — | `{version}` |
| `board.open` | `{path}` | `{board_id, layers, nets, warnings, outline_mm, stackup, footprints: [{ref, value, lib_id, layer, at_mm, angle_deg, bbox_mm}]}` (`bbox_mm` = `[x0, y0, x1, y1]`, pad bounds + 0.25 mm; no pads: `at_mm` ± 0.5) |
| `project.open` | `{path}` | `{path, board: <board.open result>, rails: [<rail>], overrides: {net: cls}}` (the board path in the project file is resolved relative to it; `rail` is the same shape `dc.run` takes: `net, ref_net, voltage, ripple_pct, budget_pct, load_step_a, fmax_hz, temp_c, source: {ref}, sinks: [{ref, current_a}], port: {ref}`, plus `vrm: {r_ohm, l_h, source}` and `decap: [...]` when present). Missing file: 1002; invalid project: -32602 |
| `project.save` | `{path, board, rails, overrides}` | `{path, sha256}`. `board` is the path written into the file (relative to it). Every rail is validated first (-32602 on failure, an existing file is left untouched); the file is written atomically |
| `board.geometry` | `{board_id, layer}` | `{layer, nets: {net: [{outer, holes}]}, tracks, vias, pads: [{ref, number, net, poly}], zones: [{net, rings}], arcs: [{net, points, width}]}` (mm; `pads` have copper on the layer, one entry per polygon part so a custom pad with disjoint parts appears once per part, `zones` are the filled rings, `arcs` are tessellated to 1 µm) |
| `nets.classify` | `{board_id, overrides?}` | `[{net, cls, rule, reason, confirmed}]` |
| `dc.run` | `{board_id, rail}` | `{job_id}`, then `dc.progress` notifications `{job_id, step, steps, h}` |
| `dc.result` | `{job_id}` (waits for the job) | `{converged, delta, h_mm, max_drop_v, band_v, budget_v, passed, load_drops, pad_drops, grid: {x0_mm, y0_mm, h_mm, nx, ny, layers}, drop_mv: [b64 per layer], j_a_per_mm: [b64 per layer], warnings, via_current_max_a, vias: [{name, at_mm, net, from_layer, to_layer, current_a, connected}]}` |
| `pdn.run` | `{board_id, rail}` | `{f, z, z_lo, z_hi, z_target, f_max, markers: {M1, M2, M3}, unconfirmed, warnings, decaps: [{name, n, c, esr, esl, derate, source, confirmed, unconfirmed_fields, refs}]}` |

The server keeps the results of the **2** most recently finished or fetched DC jobs, plus every
job still running; older results are dropped (each holds full-resolution maps) and `dc.result`
for them returns error 1004. Fetch a result before starting two more runs if it is still needed.

`pdn.run.f` is the 80-per-decade grid from 100 kHz to 1 GHz plus points added around every local
maximum of |Z| and of `z_hi` until the step there is 0.01 % in frequency, so its length varies.
`markers.M1` is the worst point `[f, |Z|]` of the first band (up to `f_max`) where |Z| exceeds
`z_target`, or `null`; `M2` is |Z| at `f_max`; `M3` is the first cavity mode (`null` with no plane).

`dc.result.vias` has one entry per barrel segment of every via and plated hole of the net, between
two consecutive layers it connects (`from_layer` is the upper one in the stackup). `name` is
`via <k>` (k = index of the via in the board file) or `pad <ref>.<number>`. `current_a` is in
**A**, positive from `from_layer` to `to_layer`; a segment on copper not connected to the source
has `connected: false` and `current_a: 0`. `via_current_max_a` is the largest |current| over the
connected segments (0 when there are none). The same records are in `results.npz` as parallel
arrays `<net>/dc/vias/{name, x_m, y_m, from_layer, to_layer, current_a, connected}`.

Every `warnings` list holds objects `{text, severity, net?}`. `severity` is `info` (no effect on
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
| 1001 | setup error: the rail does not match the board: net, `ref_net`, source, sink or port refdes not found, or a part with no pad on the net (message names the problem and close matches). `dc.run` and `pdn.run` check the whole rail on the call itself. |
| 1002 | file error: missing, unreadable or not a KiCad board |
| 1004 | `dc.result` for a job whose result is no longer kept: run `dc.run` again |
