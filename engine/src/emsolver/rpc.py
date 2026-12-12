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
import threading
import traceback
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, TextIO

import numpy as np

from . import __version__
from .classify import classify
from .dc import DcSetupError
from .geometry import copper
from .io.kicad import KicadFormatError, load_kicad_pcb
from .model import Board
from .notes import note_dict
from .pdn import detect_decaps, run_pdn
from .pipeline import DEFAULT_VRM, apply_decap_overrides, check_spec, rail_of
from .project import ProjectError, rail_spec_from_dict
from .dc.run import run_dc
from .pdn import Vrm

INVALID_PARAMS = -32602
METHOD_NOT_FOUND = -32601
PARSE_ERROR = -32700
INTERNAL = -32603
SETUP_ERROR = 1001
FILE_ERROR = 1002
MM = 1e3


class RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _b64(a: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(a, dtype=np.float32).tobytes()).decode("ascii")


def _need(params: dict, key: str, typ=str):
    if key not in params:
        raise RpcError(INVALID_PARAMS, f"missing parameter '{key}'")
    v = params[key]
    if typ is not None and not isinstance(v, typ):
        raise RpcError(INVALID_PARAMS, f"parameter '{key}' has the wrong type")
    return v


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
        self.jobs: dict[str, Future] = {}
        self.pool = ThreadPoolExecutor(max_workers=4)  # requests
        self.job_pool = ThreadPoolExecutor(max_workers=2)  # long solves: separate, so waits cannot starve them

    # ---- transport ------------------------------------------------------------------
    def send(self, obj: dict) -> None:
        text = json.dumps(obj, allow_nan=False, default=lambda o: None)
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
        self.pool.submit(self._handle, msg)

    def _handle(self, msg: dict) -> None:
        rid = msg.get("id")
        try:
            fn = getattr(self, "m_" + str(msg.get("method", "")).replace(".", "_"), None)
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
        b = load_kicad_pcb(_need(params, "path"))
        bid = b.sha256[:12]
        self.boards[bid] = b
        return {"board_id": bid, "layers": [c.name for c in b.stackup.copper], "nets": b.nets,
                "warnings": [note_dict(w) for w in b.warnings], "outline_mm": [[x * MM, y * MM] for x, y in b.outline],
                "stackup": [{"name": c.name, "thickness_mm": c.thickness * MM} for c in b.stackup.copper]}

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
                          "drill": v.drill * MM, "layers": list(v.layers)} for v in b.vias]}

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
            return run_dc(b, rail_of(spec), budget_v=spec.voltage * spec.budget_pct / 100, progress=progress)

        self.jobs[job_id] = self.job_pool.submit(work)
        return {"job_id": job_id}

    def m_dc_result(self, params: dict) -> dict:
        job_id = _need(params, "job_id")
        if job_id not in self.jobs:
            raise RpcError(INVALID_PARAMS, f"unknown job_id {job_id!r}")
        r = self.jobs[job_id].result()
        s = r.solution
        g = s.grids[0]
        return {"converged": r.converged, "delta": r.delta if math.isfinite(r.delta) else None, "h_mm": r.h_used * MM, "max_drop_v": s.max_drop,
                "band_v": list(r.band), "budget_v": r.budget_v, "passed": r.passed, "load_drops": s.load_drops,
                "pad_drops": s.pad_drops,
                "grid": {"x0_mm": g.x0 * MM, "y0_mm": g.y0 * MM, "h_mm": g.h * MM, "nx": g.nx, "ny": g.ny,
                         "layers": [x.layer for x in s.grids]},
                "drop_mv": [_b64(s.drop_map(i) * 1e3) for i in range(len(s.grids))],
                "j_a_per_mm": [_b64(j * 1e-3) for j in s.j], "warnings": [note_dict(w) for w in r.warnings],
                "via_current_max_a": s.via_current_max,
                "vias": [{"name": v.name, "at_mm": [v.x * MM, v.y * MM], "net": v.net, "from_layer": v.from_layer,
                          "to_layer": v.to_layer, "current_a": v.current, "connected": v.connected} for v in s.vias]}

    def m_pdn_run(self, params: dict) -> dict:
        b = self.board(params)
        spec = self.spec(b, params)
        decaps = apply_decap_overrides(detect_decaps(b, spec.net, spec.ref_net), spec.decap_overrides)
        vrm = Vrm(*spec.vrm) if spec.vrm else DEFAULT_VRM
        r = run_pdn(b, spec.net, spec.ref_net, spec.port_ref, decaps, vrm, spec.voltage, spec.ripple_pct / 100,
                    spec.load_step_a, spec.fmax_hz)
        return {"f": r.f.tolist(), "z": r.z.tolist(), "z_lo": r.z_lo.tolist(), "z_hi": r.z_hi.tolist(),
                "z_target": r.z_target, "f_max": r.f_max, "markers": r.markers, "unconfirmed": r.unconfirmed,
                "warnings": [note_dict(w) for w in r.warnings],
                "decaps": [{"name": d.name, "n": d.n, "c": d.c, "esr": d.esr, "esl": d.esl, "derate": d.derate,
                            "source": d.source, "confirmed": d.confirmed, "unconfirmed_fields": list(d.unconfirmed_fields),
                            "refs": list(d.refs)} for d in decaps]}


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
