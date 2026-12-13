"""JSON-RPC 2.0 over stdio, one JSON object per line. Used by the desktop app and the KiCad bridge.

Requests run on worker threads so a long DC job never blocks the reader; responses and
notifications are written under one lock. Units on the wire: mm for geometry, SI elsewhere,
except drop maps (mV) and current density (A/mm), which are what the UI displays.
Method reference: docs/rpc.md.
"""

from __future__ import annotations

import base64
import json
import math
import os
import threading
import traceback
import uuid
from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

import numpy as np
from shapely.ops import unary_union

from . import __version__
from .classify import classify
from .dc import DcSetupError
from .findings import dc_findings, pdn_findings, segment_limits_a
from .arcs import arc_points
from .geometry import copper, pad_polygon
from .io.kicad import KicadFormatError, load_kicad_pcb
from .model import Board, Pad
from .notes import UNVALIDATED, Note, note_dict
from .pdn import detect_decaps, run_pdn
from .pdn.planemap import current_shares, element_impedances, plane_map
from .pipeline import DEFAULT_VRM, apply_decap_overrides, check_spec, rail_of
from .report import assess, render_report
from .project import ProjectError, RailSpec, load_project, project_to_dict, rail_spec_from_dict, save_project
from .dc.run import run_dc
from .pdn import Decap, Vrm
from .pdn.run import PdnResult

INVALID_REQUEST = -32600
INVALID_PARAMS = -32602
METHOD_NOT_FOUND = -32601
PARSE_ERROR = -32700
INTERNAL = -32603
SETUP_ERROR = 1001
FILE_ERROR = 1002
RESULT_GONE = 1004
MM = 1e3
KEEP_RESULTS = 2  # completed DC jobs kept, most recently finished or fetched; running jobs are always kept
PLANEMAP_N, PLANEMAP_N_MAX = 96, 1024  # pdn.planemap cells across the plane's longer side: default, largest


class RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _json_default(o):
    """numpy scalars and arrays become JSON numbers and lists; anything else is a bug, not null."""
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(f"Object of type {type(o).__name__} is not JSON serializable")


def _b64(a: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(a, dtype=np.float32).tobytes()).decode("ascii")


def _need(params: dict, key: str, typ=str):
    if key not in params:
        raise RpcError(INVALID_PARAMS, f"missing parameter '{key}'")
    v = params[key]
    if typ is not None and not isinstance(v, typ):
        raise RpcError(INVALID_PARAMS, f"parameter '{key}' has the wrong type")
    return v


def _ring_mm(pts) -> list[list[float]]:
    """A ring in metres as [[x, y], ...] in mm; a closing duplicate of the first point is dropped."""
    out = [[x * MM, y * MM] for x, y in pts]
    if len(out) > 1 and out[0] == out[-1]:
        out.pop()
    return out


def _pad_rings_mm(p: Pad) -> list[list[list[float]]]:
    """Outline ring of each polygon part of a pad, in mm. A custom pad whose copper is disjoint
    has one ring per part; empty geometry gives none."""
    g = pad_polygon(p)
    return [_ring_mm(part.exterior.coords) for part in getattr(g, "geoms", [g]) if not part.is_empty]


def _footprints_mm(b: Board) -> list[dict]:
    """Footprints with a pick box: the pad polygons' bounds grown 0.25 mm (at +-0.5 mm without pads)."""
    polys: dict[str, list] = {}
    for p in b.pads:
        polys.setdefault(p.ref, []).append(pad_polygon(p))
    out = []
    for f in b.footprints:
        ax, ay = f.position[0] * MM, f.position[1] * MM
        if f.ref in polys:
            x0, y0, x1, y1 = unary_union(polys[f.ref]).bounds
            bbox = [x0 * MM - 0.25, y0 * MM - 0.25, x1 * MM + 0.25, y1 * MM + 0.25]
        else:
            bbox = [ax - 0.5, ay - 0.5, ax + 0.5, ay + 0.5]
        out.append({"ref": f.ref, "value": f.value, "lib_id": f.lib_id, "layer": f.layer,
                    "at_mm": [ax, ay], "angle_deg": f.angle_deg, "bbox_mm": bbox})
    return out


def _rings_mm(geom) -> list[dict]:
    out = []
    for g in getattr(geom, "geoms", [geom]):
        if g.is_empty:
            continue
        out.append({"outer": [[x * MM, y * MM] for x, y in g.exterior.coords[:-1]],
                    "holes": [[[x * MM, y * MM] for x, y in r.coords[:-1]] for r in g.interiors]})
    return out


class Server:
    def __init__(self, out: TextIO):
        self.out = out
        self.lock = threading.Lock()
        self.boards: dict[str, Board] = {}
        self.jobs: OrderedDict[str, Future] = OrderedDict()  # least recently finished or fetched first
        self.job_meta: dict[str, tuple[str, dict]] = {}  # job_id -> (board_id, rail settings); lives and dies with the job
        self.gone: set[str] = set()  # ids of evicted jobs (a few bytes each), to tell them from typos
        self.jobs_lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=4)  # requests
        self.job_pool = ThreadPoolExecutor(max_workers=2)  # long solves: separate, so waits cannot starve them

    # ---- transport ------------------------------------------------------------------
    def send(self, obj: dict) -> None:
        text = json.dumps(obj, allow_nan=False, default=_json_default)
        with self.lock:
            self.out.write(text + "\n")
            self.out.flush()

    def notify(self, method: str, params: dict) -> None:
        self.send({"jsonrpc": "2.0", "method": method, "params": params})

    def submit(self, line: str) -> None:
        line = line.strip()
        if not line:
            return
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as e:
            self.send({"jsonrpc": "2.0", "id": None, "error": {"code": PARSE_ERROR, "message": str(e)}})
            return
        if not isinstance(msg, dict):
            self.send({"jsonrpc": "2.0", "id": None,
                       "error": {"code": INVALID_REQUEST, "message": "a request must be a JSON object"}})
            return
        self.pool.submit(self._handle, msg)

    def _handle(self, msg: dict) -> None:
        rid = msg.get("id")
        try:
            method = msg.get("method")
            if not isinstance(method, str):
                raise RpcError(INVALID_REQUEST, "'method' must be a string")
            fn = getattr(self, "m_" + method.replace(".", "_"), None)
            if fn is None:
                raise RpcError(METHOD_NOT_FOUND, f"unknown method {msg.get('method')!r}")
            params = msg.get("params") or {}
            if not isinstance(params, dict):
                raise RpcError(INVALID_PARAMS, "params must be an object")
            result = fn(params)
            if rid is not None:
                self.send({"jsonrpc": "2.0", "id": rid, "result": result})
        except Exception as e:  # noqa: BLE001 - every failure must become an error response
            code, text = _classify_error(e)
            if rid is not None:
                self.send({"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": text}})

    # ---- helpers ----------------------------------------------------------------------
    def board(self, params: dict) -> Board:
        bid = _need(params, "board_id")
        if bid not in self.boards:
            raise RpcError(INVALID_PARAMS, f"unknown board_id {bid!r}: call board.open first")
        return self.boards[bid]

    def spec(self, board: Board, params: dict):
        """The rail of `params`, checked against the board: setup errors (1001) come back on the
        call itself, for dc.run as well as pdn.run."""
        rail = _need(params, "rail", dict)
        net = rail.get("net")
        if isinstance(net, str) and net not in board.nets:
            from .dc.run import _suggest
            raise DcSetupError(f"net '{net}' not found on the board{_suggest(net, board.nets)}")
        spec = rail_spec_from_dict(rail)
        check_spec(board, spec)
        return spec

    # ---- methods ----------------------------------------------------------------------
    def m_engine_version(self, params: dict) -> dict:
        return {"version": __version__}

    def m_board_open(self, params: dict) -> dict:
        return self._open_board(_need(params, "path"))

    def m_project_open(self, params: dict) -> dict:
        path = _need(params, "path")
        p = load_project(path)
        d = project_to_dict(p)
        return {"path": str(p.path), "board": self._open_board(str(p.board_path)), "board_path": str(p.board_path),
                "rails": d["rails"], "overrides": d["overrides"]}

    def m_project_save(self, params: dict) -> dict:
        path = _need(params, "path")
        sha = save_project(path, _need(params, "board"), _need(params, "rails", list), params.get("overrides") or {})
        return {"path": str(path), "sha256": sha}

    def _open_board(self, path: str) -> dict:
        b = load_kicad_pcb(path)
        bid = b.sha256[:12]
        self.boards[bid] = b
        return {"board_id": bid, "layers": [c.name for c in b.stackup.copper], "nets": b.nets,
                "warnings": [note_dict(w) for w in b.warnings], "outline_mm": [[x * MM, y * MM] for x, y in b.outline],
                "stackup": [{"name": c.name, "thickness_mm": c.thickness * MM} for c in b.stackup.copper],
                "footprints": _footprints_mm(b)}

    def m_board_geometry(self, params: dict) -> dict:
        b = self.board(params)
        layer = _need(params, "layer")
        if layer not in [c.name for c in b.stackup.copper]:
            raise RpcError(INVALID_PARAMS, f"no copper layer {layer!r}")
        nets = {n: _rings_mm(copper(b, layer, n)) for n in b.nets}
        return {"layer": layer, "nets": {n: r for n, r in nets.items() if r},
                "tracks": [{"net": t.net, "start": [t.start[0] * MM, t.start[1] * MM],
                            "end": [t.end[0] * MM, t.end[1] * MM], "width": t.width * MM}
                           for t in b.tracks if t.layer == layer],
                "vias": [{"net": v.net, "at": [v.center[0] * MM, v.center[1] * MM], "d": v.diameter * MM,
                          "drill": v.drill * MM, "layers": list(v.layers)} for v in b.vias],
                "pads": [{"ref": p.ref, "number": p.number, "net": p.net, "poly": ring}
                         for p in b.pads if layer in p.layers for ring in _pad_rings_mm(p)],
                "zones": [{"net": z.net, "rings": [_ring_mm(r) for r in z.filled]}
                          for z in b.zones if z.layer == layer],
                "arcs": [{"net": a.net, "points": [[x * MM, y * MM] for x, y in arc_points(a.start, a.mid, a.end, max_err=1e-6)],
                          "width": a.width * MM}
                         for a in b.arcs if a.layer == layer]}

    def m_nets_classify(self, params: dict) -> list[dict]:
        b = self.board(params)
        res = classify(b, params.get("overrides") or {})
        return [{"net": c.net, "cls": c.cls, "rule": c.rule, "reason": c.reason, "confirmed": c.confirmed}
                for c in res.values()]

    def m_dc_run(self, params: dict) -> dict:
        b = self.board(params)
        spec = self.spec(b, params)  # setup errors come back on this call, not later
        job_id = uuid.uuid4().hex[:12]

        def work():
            def progress(p):
                self.notify("dc.progress", {"job_id": job_id, **p})
            r = run_dc(b, rail_of(spec), budget_v=spec.voltage * spec.budget_pct / 100, progress=progress)
            # board and spec are not kept; a failure here must not lose the completed solve
            notes = []
            try:
                limits = segment_limits_a(b, [v.name for v in r.solution.vias])
            except Exception as e:
                limits = [None] * len(r.solution.vias)
                notes.append(_findings_unavailable(e))
            try:
                findings = [f.to_dict() for f in dc_findings(b, spec, r)]
            except Exception as e:
                findings = []
                notes.append(_findings_unavailable(e))
            return r, findings, limits, list(dict.fromkeys(notes))

        fut = self.job_pool.submit(work)
        with self.jobs_lock:
            self.jobs[job_id] = fut
            self.job_meta[job_id] = (params["board_id"], spec.settings())
        fut.add_done_callback(lambda _: self._used(job_id))  # after registering: may run right here
        return {"job_id": job_id}

    def _used(self, job_id: str) -> None:
        """Mark a job as just finished or fetched and drop the least recently used completed jobs
        beyond KEEP_RESULTS (each holds full-resolution grids and maps)."""
        with self.jobs_lock:
            if job_id in self.jobs:
                self.jobs.move_to_end(job_id)
            done = [j for j, f in self.jobs.items() if f.done()]
            for j in done[:max(0, len(done) - KEEP_RESULTS)]:
                del self.jobs[j]
                self.job_meta.pop(j, None)
                self.gone.add(j)

    def m_dc_result(self, params: dict) -> dict:
        job_id = _need(params, "job_id")
        with self.jobs_lock:
            fut = self.jobs.get(job_id)
            if fut is None and job_id in self.gone:
                raise RpcError(RESULT_GONE, f"job {job_id!r}: result no longer available; run again")
        if fut is None:
            raise RpcError(INVALID_PARAMS, f"unknown job_id {job_id!r}")
        r, findings, limits, notes = fut.result()
        self._used(job_id)
        s = r.solution
        g = s.grids[0]
        return {"converged": r.converged, "delta": r.delta if math.isfinite(r.delta) else None, "h_mm": r.h_used * MM, "max_drop_v": s.max_drop,
                "band_v": list(r.band), "budget_v": r.budget_v, "passed": r.passed, "load_drops": s.load_drops,
                "pad_drops": s.pad_drops,
                "grid": {"x0_mm": g.x0 * MM, "y0_mm": g.y0 * MM, "h_mm": g.h * MM, "nx": g.nx, "ny": g.ny,
                         "layers": [x.layer for x in s.grids]},
                "drop_mv": [_b64(s.drop_map(i) * 1e3) for i in range(len(s.grids))],
                "j_a_per_mm": [_b64(j * 1e-3) for j in s.j],
                "warnings": [note_dict(w) for w in r.warnings] + [note_dict(w) for w in notes],
                "via_current_max_a": s.via_current_max,
                "vias": [{"name": v.name, "at_mm": [v.x * MM, v.y * MM], "net": v.net, "from_layer": v.from_layer,
                          "to_layer": v.to_layer, "current_a": v.current, "connected": v.connected, "limit_a": lim}
                         for v, lim in zip(s.vias, limits)],
                "findings": findings}

    def _pdn(self, b: Board, spec: RailSpec) -> tuple[PdnResult, list[Decap]]:
        decaps, vrm = _pdn_models(b, spec)
        r = run_pdn(b, spec.net, spec.ref_net, spec.port_ref, decaps, vrm, spec.voltage, spec.ripple_pct / 100,
                    spec.load_step_a, spec.fmax_hz)
        return r, decaps

    def m_pdn_run(self, params: dict) -> dict:
        b = self.board(params)
        spec = self.spec(b, params)
        r, decaps = self._pdn(b, spec)
        try:
            findings, notes = [f.to_dict() for f in pdn_findings(spec, r)], []
        except Exception as e:  # keep the completed sweep
            findings, notes = [], [_findings_unavailable(e)]
        return {"f": r.f.tolist(), "z": r.z.tolist(), "z_lo": r.z_lo.tolist(), "z_hi": r.z_hi.tolist(),
                "z_target": r.z_target, "f_max": r.f_max, "markers": r.markers, "unconfirmed": r.unconfirmed,
                "warnings": [note_dict(w) for w in r.warnings] + [note_dict(w) for w in notes],
                "decaps": [{"name": d.name, "n": d.n, "c": d.c, "esr": d.esr, "esl": d.esl, "derate": d.derate,
                            "source": d.source, "confirmed": d.confirmed, "unconfirmed_fields": list(d.unconfirmed_fields),
                            "refs": list(d.refs)} for d in decaps],
                "share": {k: np.abs(v).tolist() for k, v in current_shares(r.f, r.decaps, r.vrm, r.plane).items()},
                "z_elem": {k: np.abs(v).tolist() for k, v in element_impedances(r.f, r.decaps, r.vrm, r.plane).items()},
                "findings": findings}

    def m_report_export(self, params: dict) -> dict:
        """Write the sign-off report of the rail: its kept DC result (1004 if evicted) and a fresh PDN run."""
        b = self.board(params)
        spec = self.spec(b, params)
        path = _need(params, "path")
        job_id = _need(params, "dc_job_id")
        with self.jobs_lock:
            fut = self.jobs.get(job_id)
            meta = self.job_meta.get(job_id)
            if fut is None and job_id in self.gone:
                raise RpcError(RESULT_GONE, f"job {job_id!r}: result no longer available; run again")
        if fut is None or meta is None:
            raise RpcError(INVALID_PARAMS, f"unknown job_id {job_id!r}")
        job_board, job_settings = meta
        mine = spec.settings()
        if job_board != params["board_id"]:
            raise RpcError(INVALID_PARAMS, f"dc_job_id {job_id!r} was solved on board {job_board!r}, not {params['board_id']!r}")
        diff = sorted(k for k in mine if mine[k] != job_settings.get(k))
        if diff:
            raise RpcError(INVALID_PARAMS, f"dc_job_id {job_id!r} was solved for a different rail: "
                                           f"{', '.join(diff)} differ; pass the rail that produced the job")
        dc = fut.result()[0]
        self._used(job_id)
        pdn, _ = self._pdn(b, spec)
        name = params.get("project_name")
        name = name if isinstance(name, str) and name else Path(b.source_path).stem
        html = render_report(b, name, spec, dc, pdn, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        word = assess(b, spec, dc, pdn)[2]
        out = Path(path)
        tmp = out.with_name(out.name + ".tmp")
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(html, encoding="utf-8")
            os.replace(tmp, out)
        except OSError as e:
            raise RpcError(FILE_ERROR, f"cannot write {str(path)!r}: {e.strerror or e}") from e
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass  # e.g. the directory never existed; keep the original error
        return {"path": str(path), "verdict": word}

    def m_pdn_planemap(self, params: dict) -> dict:
        b = self.board(params)
        f = _need(params, "f_hz", (int, float))
        if isinstance(f, bool) or not (math.isfinite(f) and f > 0):
            raise RpcError(INVALID_PARAMS, "parameter 'f_hz' must be a frequency > 0")
        n = PLANEMAP_N if params.get("n") is None else params["n"]
        if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= PLANEMAP_N_MAX:
            raise RpcError(INVALID_PARAMS, f"parameter 'n' must be an integer from 1 to {PLANEMAP_N_MAX}")
        spec = self.spec(b, params)
        decaps, vrm = _pdn_models(b, spec)
        m = plane_map(b, spec, decaps, vrm, float(f), n)
        return {"f_hz": float(f), "x0_mm": m.x0_mm, "y0_mm": m.y0_mm, "h_mm": m.h_mm, "nx": m.nx, "ny": m.ny,
                "z_ohm": _b64(m.z_ohm), "port_mm": list(m.port_mm), "z_port_ohm": m.z_port_ohm}


def _pdn_models(b: Board, spec: RailSpec) -> tuple[list[Decap], Vrm]:
    """The rail's decap groups (detected, with the project's overrides) and VRM model."""
    decaps = apply_decap_overrides(detect_decaps(b, spec.net, spec.ref_net), spec.decap_overrides)
    return decaps, (Vrm(*spec.vrm) if spec.vrm else DEFAULT_VRM)


def _findings_unavailable(e: Exception) -> Note:
    return Note(f"findings unavailable: {type(e).__name__}: {e}", UNVALIDATED)


def _classify_error(e: Exception) -> tuple[int, str]:
    if isinstance(e, RpcError):
        return e.code, e.message
    if isinstance(e, DcSetupError):
        return SETUP_ERROR, str(e)
    if isinstance(e, ProjectError):
        return INVALID_PARAMS, str(e)
    if isinstance(e, (FileNotFoundError, KicadFormatError, IsADirectoryError, PermissionError, UnicodeDecodeError)):
        return FILE_ERROR, str(e)
    return INTERNAL, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}"


def serve(stdin: TextIO, stdout: TextIO) -> int:
    server = Server(stdout)
    for line in stdin:
        server.submit(line)
    server.pool.shutdown(wait=True)
    server.job_pool.shutdown(wait=True)
    return 0
