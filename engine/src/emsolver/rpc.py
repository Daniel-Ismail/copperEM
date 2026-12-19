"""The engine's JSON-RPC 2.0 server over stdio (`emsolver serve`), one JSON object per line, for the desktop app.

The transport (jsonrpc.Endpoint) runs requests on worker threads so a long DC job never blocks the reader;
responses and notifications are written under one lock. Units on the wire: mm for geometry, SI elsewhere,
except drop maps (mV) and current density (A/mm), which are what the UI displays.
Method reference: docs/rpc.md.
"""

from __future__ import annotations

import base64
import itertools
from dataclasses import replace
import math
import os
import re
import threading
import traceback
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

import numpy as np
import shapely
from shapely import get_coordinates
from shapely.ops import unary_union

from . import __version__
from .classify import classify
from .dc import DcSetupError
from .findings import (RAIL_RETURN, Finding, band_note, budget_mode, budget_passed, dc_findings, gnd_combined_findings,
                       load_totals, pdn_findings, segment_limits_a)
from .arcs import arc_points
from .geometry import layer_copper, pad_polygon
from .io.kicad import KicadFormatError, load_kicad_pcb
from .jsonrpc import INTERNAL, INVALID_PARAMS, Endpoint, RpcError, need as _need
from .model import Board, Pad
from .stackup_compare import compare_stackup
from .notes import UNVALIDATED, Note, concerns, note_dict, severity_of
from .pdn.decap_detect import mount_dicts
from .pdn.mounting import mount_l_validated
from .pdn.plane import run as plane_run
from .pdn.plane.network import F_LEFF, effectiveness, z_elements
from .pdn.plane.run import curve_for
from .pdn.plane.threads import capped
from .pdn.plane.touchstone import write_touchstone
from .pdn.planemap import PlaneMap, current_shares, element_impedances, plane_element_impedances, plane_maps
from .pipeline import check_spec, pdn_models, rail_of, run_pdn_rail
from .report import assess, render_report
from .project import (ProjectError, RailSpec, board_ref, load_project, project_to_dict, rail_spec_from_dict,
                      save_project)
from .dc.combined import combine_returns, compact
from .dc.return_net import ReturnResult, run_return
from .dc.run import DcResult, run_dc
from .pdn.run import PdnResult

SETUP_ERROR = 1001
FILE_ERROR = 1002
RESULT_GONE = 1004
SCENE_TOO_LARGE = 1006
MM = 1e3
KEEP_RESULTS = 2  # completed DC jobs kept, most recently finished or fetched; running jobs are always kept; the same
# for PDN jobs (pdn.start), kept apart: neither kind evicts the other
RETURN_SNAPS = 6  # kept GND returns per open board (least recently used rail dropped; tens of MB each)
KEEP_TRANSIENT = 2  # finished, never-fetched transient DC jobs kept (oldest dropped)
PLANEMAP_N, PLANEMAP_N_MAX = 96, 1024  # pdn.planemap cells across the plane's longer side: default, largest


def _json_default(o):
    """numpy scalars and arrays become JSON numbers and lists; anything else is a bug, not null."""
    if isinstance(o, np.generic):
        return o.item()
    if isinstance(o, np.ndarray):
        return o.tolist()
    raise TypeError(f"Object of type {type(o).__name__} is not JSON serializable")


def _b64(a: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(a, dtype=np.float32).tobytes()).decode("ascii")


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
                    "at_mm": [ax, ay], "angle_deg": f.angle_deg, "bbox_mm": bbox, "uuid": f.uuid})
    return out


def _rings_mm(geoms: dict[str, Any], decimals: int | None = None) -> dict[str, list[dict]]:
    """Each net's polygons as {outer, holes} rings in mm without the closing duplicate point; nets with no copper are
    left out. One vectorised coordinate fetch for the whole layer: numpy multiplies each float64 exactly as `x * MM`
    does, so the numbers equal a Python loop over every point, which was most of board.geometry's time on large boards.
    decimals: round the mm values to this many decimals (view3d.scene: 6, i.e. 1 nm); None keeps them as they are."""
    nets = list(geoms)
    if not nets:
        return {}
    arr = np.empty(len(nets), dtype=object)
    arr[:] = [geoms[n] for n in nets]
    parts, part_net = shapely.get_parts(arr, return_index=True)
    keep = ~shapely.is_empty(parts)
    parts, part_net = parts[keep], part_net[keep]
    rings, ring_part = shapely.get_rings(parts, return_index=True)
    xy = get_coordinates(rings) * MM
    if decimals is not None:
        xy = np.round(xy, decimals)
    counts = shapely.get_num_coordinates(rings).tolist()
    out: dict[str, list[dict]] = {}
    start, poly = 0, None
    for n, k, net_i in zip(counts, ring_part.tolist(), part_net[ring_part].tolist()):
        pts = xy[start:start + n - 1].tolist()
        start += n
        if k != poly:  # a polygon's first ring is its exterior
            poly = k
            out.setdefault(nets[net_i], []).append({"outer": pts, "holes": []})
        else:
            out[nets[net_i]][-1]["holes"].append(pts)
    return out


@dataclass
class _PdnJob:
    """A finished PDN run (pdn.start's job, pdn.run, report.export): the engine's result, the rail it was solved for,
    its wire form (pdn.result's result), and the board and rail settings it was solved on (report.export checks a
    pdn_job_id against them, as a dc_job_id)."""
    result: PdnResult
    spec: RailSpec
    wire: dict
    board_id: str
    settings: dict  # spec.settings()


class _ReturnAborted(Exception):
    """Raised in the return's progress callback once the rail solve of its job has failed."""


@dataclass
class _DcJob:
    """A finished DC job: the rail result and its GND return, solved beside it in the same job."""
    dc: DcResult
    findings: list[dict]
    limits: list[float | None]  # per rail via segment
    notes: list[Note]
    ret: ReturnResult | None
    return_error: str | None  # why the return was not solved (None when it was)
    ret_limits: list[float | None]  # per return via segment
    ret_notes: list[Note]  # the return's own notes beyond its solve's warnings (e.g. via limits unavailable)
    budget_mode: str  # "rail" | "rail+return"
    load_total_v: dict[str, float] | None  # rail drop + own GND rise per load (switch on, return solved)
    passed: bool | None  # the budget check of budget_mode
    rail_notes: list[dict]  # the board's unvalidated input notes that count against this rail (_rail_notes)


@dataclass
class _ReturnSnap:
    """The latest DC job's return of one rail on one open board, kept outside the KEEP_RESULTS cache for
    dc.gnd_combined (compact: see dc.combined.compact). At most RETURN_SNAPS per board, least recently used (kept
    or combined) dropped first; all dropped by board.close."""
    job_id: str
    seq: int  # submission order of the job: a later job of the rail replaces this one
    settings: dict
    ret: ReturnResult | None
    return_error: str | None


class Server(Endpoint):
    def __init__(self, out: TextIO):
        super().__init__(out, workers=4, json_default=_json_default)  # self.pool: requests
        self.boards: dict[str, Board] = {}
        self.closed: set[str] = set()  # ids dropped by board.close (a few bytes each), to tell them from typos
        self.boards_lock = threading.Lock()
        self.jobs: OrderedDict[str, Future] = OrderedDict()  # least recently finished or fetched first
        self.job_meta: dict[str, tuple[str, dict]] = {}  # job_id -> (board_id, rail settings); lives and dies with the job
        self.gone: dict[str, str] = {}  # evicted job id -> its rail net (a few bytes each), to tell them from typos
        self.job_seq: dict[str, int] = {}  # job_id -> submission order; lives and dies with the job
        self.seq = itertools.count()
        # (board_id, rail net) -> the latest job's return, for dc.gnd_combined; only for open boards (boards_lock)
        self.returns: OrderedDict[tuple[str, str], _ReturnSnap] = OrderedDict()  # least recently used first
        # transient DC jobs (dc.run transient: true): served once by dc.result, never kept (no KEEP_RESULTS slot, no
        # kept return), so a read-only comparison cannot evict the results the app holds
        self.transient: OrderedDict[str, Future] = OrderedDict()  # oldest first; KEEP_TRANSIENT finished ones
        # PDN jobs (pdn.start), kept as the DC jobs are (KEEP_RESULTS) but apart from them; evicted ids in pdn_gone
        self.pdn_jobs: OrderedDict[str, Future] = OrderedDict()  # least recently finished or fetched first
        self.pdn_gone: set[str] = set()
        self.jobs_lock = threading.Lock()
        self.job_pool = ThreadPoolExecutor(max_workers=2)  # long solves: separate, so waits cannot starve them
        self.return_pool = ThreadPoolExecutor(max_workers=2)  # each DC job's return solve, beside its rail solve

    def classify_error(self, e: Exception) -> tuple[int, str]:
        return _classify_error(e)

    # ---- helpers ----------------------------------------------------------------------
    def board(self, params: dict) -> Board:
        bid = _need(params, "board_id")
        b = self.boards.get(bid)
        if b is None:
            if bid in self.closed:
                raise RpcError(INVALID_PARAMS, f"board_id {bid!r} was closed (board.close): open the board again")
            raise RpcError(INVALID_PARAMS, f"unknown board_id {bid!r}: call board.open first")
        return b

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
        live = params.get("live", False)
        if not isinstance(live, bool):
            raise RpcError(INVALID_PARAMS, "live must be a boolean")
        return self._open_board(_need(params, "path"), live)

    def m_board_close(self, params: dict) -> dict:
        """Drops a parsed board (the app closes the one it replaced once the new one is loaded)."""
        bid = _need(params, "board_id")
        with self.boards_lock:
            closed = self.boards.pop(bid, None) is not None
            if closed:
                self.closed.add(bid)
            for key in [k for k in self.returns if k[0] == bid]:
                del self.returns[key]
        return {"closed": closed}

    def m_project_open(self, params: dict) -> dict:
        path = _need(params, "path")
        p = load_project(path)
        d = project_to_dict(p)
        return {"path": str(p.path), "board": self._open_board(str(p.board_path)), "board_path": str(p.board_path),
                "rails": d["rails"], "overrides": d["overrides"], "view3d": d["view3d"],
                "plane_model_defaulted": p.plane_model_defaulted}

    def m_project_save(self, params: dict) -> dict:
        path = Path(_need(params, "path"))
        board = _need(params, "board")
        if isinstance(board, str) and board:
            # The format: the board path is relative to the project file, with forward slashes (movable, shareable
            # between Windows and Linux); absolute only when there is no relative path (another Windows drive).
            board = board_ref(Path(board), path.resolve().parent) if Path(board).is_absolute() else Path(board).as_posix()
        sha = save_project(path, board, _need(params, "rails", list), params.get("overrides") or {},
                           params.get("view3d"))
        return {"path": str(path), "sha256": sha}

    def _open_board(self, path: str, live: bool = False) -> dict:
        """Parses and keeps a board. A compressed board (`.zst`, as `.kicad_pcb.zst`) is always live, whatever `live`
        says and whichever call opens it: snapshots of KiCad's board are the only compressed boards this tool writes,
        and a snapshot is never signed off."""
        live = live or _is_snapshot(path)
        b = load_kicad_pcb(path)
        if live:
            b = replace(b, live=True)
        bid = ("live-" if live else "") + b.sha256[:12]
        with self.boards_lock:
            self.boards[bid] = b
            self.closed.discard(bid)
        return {"board_id": bid, "live": live, "sha256": b.sha256, "layers": [c.name for c in b.stackup.copper], "nets": b.nets,
                "warnings": [note_dict(w) for w in b.warnings], "outline_mm": [[x * MM, y * MM] for x, y in b.outline],
                "stackup": [{"name": c.name, "thickness_mm": c.thickness * MM} for c in b.stackup.copper],
                "footprints": _footprints_mm(b)}

    def m_board_geometry(self, params: dict) -> dict:
        b = self.board(params)
        layer = _need(params, "layer")
        if layer not in [c.name for c in b.stackup.copper]:
            raise RpcError(INVALID_PARAMS, f"no copper layer {layer!r}")
        nets = _rings_mm(layer_copper(b, layer))
        return {"layer": layer, "nets": nets,
                "tracks": [{"net": t.net, "start": [t.start[0] * MM, t.start[1] * MM],
                            "end": [t.end[0] * MM, t.end[1] * MM], "width": t.width * MM, "uuid": t.uuid}
                           for t in b.tracks if t.layer == layer],
                "vias": [{"net": v.net, "at": [v.center[0] * MM, v.center[1] * MM], "d": v.diameter * MM,
                          "drill": v.drill * MM, "layers": list(v.layers), "uuid": v.uuid} for v in b.vias],
                "pads": [{"ref": p.ref, "number": p.number, "net": p.net, "poly": ring, "uuid": p.uuid}
                         for p in b.pads if layer in p.layers for ring in _pad_rings_mm(p)],
                "zones": [{"net": z.net, "rings": [_ring_mm(r) for r in z.filled]}
                          for z in b.zones if z.layer == layer],
                "arcs": [{"net": a.net, "points": [[x * MM, y * MM] for x, y in arc_points(a.start, a.mid, a.end, max_err=1e-6)],
                          "width": a.width * MM, "uuid": a.uuid}
                         for a in b.arcs if a.layer == layer]}

    def m_board_compare_stackup(self, params: dict) -> dict:
        b = self.board(params)
        layers = _need(params, "stackup", list)
        try:
            diffs = compare_stackup(b, layers)
        except ValueError as e:
            raise RpcError(INVALID_PARAMS, f"stackup: {e}") from None
        return {"same": not diffs, "differences": diffs}

    def m_nets_classify(self, params: dict) -> list[dict]:
        b = self.board(params)
        netclasses = params.get("netclasses") or {}
        if not isinstance(netclasses, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                       for k, v in netclasses.items()):
            raise RpcError(INVALID_PARAMS, "netclasses must be an object of net name to class name")
        res = classify(b, params.get("overrides") or {}, netclasses)
        return [{"net": c.net, "cls": c.cls, "rule": c.rule, "reason": c.reason, "confirmed": c.confirmed}
                for c in res.values()]

    def m_dc_run(self, params: dict) -> dict:
        b = self.board(params)
        spec = self.spec(b, params)  # setup errors come back on this call, not later
        transient = params.get("transient", False)
        if not isinstance(transient, bool):
            raise RpcError(INVALID_PARAMS, "parameter 'transient' must be a boolean")
        job_id = uuid.uuid4().hex[:12]
        board_id, seq = params["board_id"], next(self.seq)
        rail_notes = _rail_notes(b, spec)

        def work():
            def progress(phase):
                return lambda p: self.notify("dc.progress", {"job_id": job_id, **p, "phase": phase})
            # The return is always solved (the 3D view shows it; it is in the budget only with gnd_in_budget), in its
            # own thread beside the rail: the solvers spend most of their time outside the GIL, so the job takes about
            # the longer of the two solves instead of their sum (spec 6.1: at most 2x the rail alone).
            abort = threading.Event()
            report_return = progress("return")

            def return_progress(p):
                if abort.is_set():  # the rail failed: stop the return at its next step instead of orphaning it
                    raise _ReturnAborted()
                report_return(p)
            ret_fut = self.return_pool.submit(run_return, b, spec, None, return_progress)
            try:
                r = run_dc(b, rail_of(spec), budget_v=spec.voltage * spec.budget_pct / 100, progress=progress("rail"))
            except BaseException:
                abort.set()
                ret_fut.cancel()
                wait([ret_fut])  # the job ends only once its return thread has stopped
                raise
            # board and spec are not kept; a failure from here on must not lose the completed solve
            try:
                ret, return_error = ret_fut.result()
            except Exception as e:
                ret, return_error = None, f"{type(e).__name__}: {e}"
            notes, ret_notes = [], []
            limits = _limits(b, r.solution.vias, notes)
            ret_limits = _limits(b, ret.dc.solution.vias, ret_notes, f"{ret.net} return: ") if ret else []
            try:
                findings = [_with_items(b, f) for f in dc_findings(b, spec, r, ret)]
            except Exception as e:
                findings = []
                notes.append(_findings_unavailable(e))
            mode, totals = budget_mode(spec), load_totals(spec, r, ret)
            if (n := band_note(spec, r, totals)) is not None:
                notes.append(n)
            if not transient:  # a transient job never replaces the rail's kept return
                self._keep_return(board_id, _ReturnSnap(job_id, seq, spec.settings(), compact(ret) if ret else None,
                                                        return_error))
            return _DcJob(r, findings, limits, list(dict.fromkeys(notes)), ret, return_error, ret_limits, ret_notes,
                          mode, totals, budget_passed(r, mode, totals), rail_notes)

        fut = self.job_pool.submit(work)
        if transient:
            with self.jobs_lock:
                self.transient[job_id] = fut
            fut.add_done_callback(lambda _: self._bound_transient())  # after registering: may run right here
            return {"job_id": job_id}
        with self.jobs_lock:
            self.jobs[job_id] = fut
            self.job_meta[job_id] = (board_id, spec.settings())
            self.job_seq[job_id] = seq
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
                meta = self.job_meta.pop(j, None)
                self.job_seq.pop(j, None)
                self.gone[j] = meta[1].get("net", "") if meta else ""

    def _bound_transient(self) -> None:
        """Drop the oldest finished transient jobs beyond KEEP_TRANSIENT (the app fetches each right after dc.run,
        so these were never fetched); a later fetch answers 1004."""
        with self.jobs_lock:
            done = [j for j, f in self.transient.items() if f.done()]
            for j in done[:max(0, len(done) - KEEP_TRANSIENT)]:
                del self.transient[j]
                self.gone[j] = ""

    def m_dc_result(self, params: dict) -> dict:
        job_id = _need(params, "job_id")
        with self.jobs_lock:
            fut = self.jobs.get(job_id)
            one_shot = fut is None and job_id in self.transient
            if one_shot:
                fut = self.transient[job_id]
            if fut is None and job_id in self.gone:
                raise RpcError(RESULT_GONE, f"job {job_id!r}: result no longer available; run again")
        if fut is None:
            raise RpcError(INVALID_PARAMS, f"unknown job_id {job_id!r}")
        if one_shot:
            try:
                job: _DcJob = fut.result()
            finally:  # served once (or failed): dropped, later fetches answer 1004
                with self.jobs_lock:
                    if self.transient.pop(job_id, None) is not None:
                        self.gone[job_id] = ""
        else:
            job = fut.result()
            self._used(job_id)
        r, findings, limits = job.dc, job.findings, job.limits
        s = r.solution
        g = s.grids[0]
        return {"converged": r.converged, "delta": _finite(r.delta), "h_mm": r.h_used * MM, "max_drop_v": s.max_drop,
                "band_v": list(r.band), "budget_v": r.budget_v, "passed": job.passed, "load_drops": s.load_drops,
                "pad_drops": s.pad_drops,
                "grid": _grid(s),
                "drop_mv": [_b64(s.drop_map(i) * 1e3) for i in range(len(s.grids))],
                "j_a_per_mm": [_b64(j * 1e-3) for j in s.j],
                "warnings": _job_warnings(job),
                "via_current_max_a": s.via_current_max,
                "vias": _vias(s.vias, limits),
                "findings": findings,
                "return": _return(job.ret, job.ret_limits, job.ret_notes) if job.ret else None,
                "return_error": job.return_error,
                "budget_mode": job.budget_mode,
                "load_total_v": job.load_total_v}

    def _kept_job(self, job_id: str) -> tuple[Future, tuple[str, dict]]:
        """The future and (board_id, rail settings) of a kept DC job: 1004 if it was evicted, -32602 if unknown."""
        with self.jobs_lock:
            fut = self.jobs.get(job_id)
            meta = self.job_meta.get(job_id)
            if fut is None and job_id in self.gone:
                raise RpcError(RESULT_GONE, f"job {job_id!r}: result no longer available; run again")
        if fut is None or meta is None:
            raise RpcError(INVALID_PARAMS, f"unknown job_id {job_id!r}")
        return fut, meta

    def _keep_return(self, board_id: str, snap: _ReturnSnap) -> None:
        """Keep `snap` as its rail's latest return on `board_id`, unless the board was closed or a later job of the
        rail already finished."""
        with self.boards_lock:
            if board_id not in self.boards:
                return
            key = (board_id, snap.settings["net"])
            cur = self.returns.get(key)
            if cur is None or cur.seq < snap.seq:
                self.returns[key] = snap
                self.returns.move_to_end(key)
                self._cap_returns(board_id)

    def _cap_returns(self, board_id: str) -> None:
        """Drop `board_id`'s least recently used kept returns beyond RETURN_SNAPS (boards_lock held). A dropped
        rail's job is then "result evicted" in dc.gnd_combined (once its full result is gone too)."""
        keys = [k for k in self.returns if k[0] == board_id]
        for k in keys[:max(0, len(keys) - RETURN_SNAPS)]:
            del self.returns[k]

    def m_dc_gnd_combined(self, params: dict) -> dict:
        """Combined GND rise of the returns of several DC jobs (information only, never in a verdict). A job is read
        from the kept results while it is there, else from its rail's latest return (kept per open board)."""
        b = self.board(params)
        bid = params["board_id"]
        job_ids = _need(params, "job_ids", list)
        if not all(isinstance(j, str) for j in job_ids):
            raise RpcError(INVALID_PARAMS, "parameter 'job_ids' must hold strings")
        cands: list[tuple[str, _ReturnSnap, str]] = []  # (job_id, its return, its board) in input order
        skipped: list[dict] = []
        for job_id in dict.fromkeys(job_ids):
            with self.jobs_lock:
                fut, meta, seq = self.jobs.get(job_id), self.job_meta.get(job_id), self.job_seq.get(job_id)
                gone_rail = self.gone.get(job_id)
            if fut is not None and meta is not None:
                try:
                    job: _DcJob = fut.result()
                except Exception as e:  # noqa: BLE001 - a failed job is named, the others still combine
                    skipped.append({"rail": meta[1].get("net", job_id), "reason": f"DC job failed: {e}"})
                    continue
                cands.append((job_id, _ReturnSnap(job_id, seq, meta[1], job.ret, job.return_error), meta[0]))
                continue
            with self.boards_lock:
                hit = next(((k[0], v) for k, v in self.returns.items() if v.job_id == job_id), None)
            if hit is not None:
                cands.append((job_id, hit[1], hit[0]))
            elif gone_rail is not None:
                skipped.append({"rail": gone_rail or job_id, "reason": "result evicted: run DC again"})
            else:
                skipped.append({"rail": job_id, "reason": "unknown job id"})
        latest: dict[str, int] = {}  # rail net -> seq of its most recent job given (this board)
        for _, snap, board_id in cands:
            if board_id == bid:
                latest[snap.settings["net"]] = max(latest.get(snap.settings["net"], -1), snap.seq)
        picked: list[_ReturnSnap] = []
        for job_id, snap, board_id in cands:
            st, rail = snap.settings, snap.settings["net"]
            if board_id != bid:
                skipped.append({"rail": rail, "reason": "the job belongs to another board"})
            elif snap.seq != latest[rail]:
                skipped.append({"rail": rail, "reason": "superseded by a more recent job of this rail"})
            elif snap.ret is None:
                skipped.append({"rail": rail, "reason": f"no GND return result: {snap.return_error or 'not solved'}"})
            elif picked and snap.ret.net != picked[0].ret.net:
                skipped.append({"rail": rail, "reason": f"returns through '{snap.ret.net}', not '{picked[0].ret.net}': "
                                                        "rails on different reference nets are not combined"})
            elif picked and st["temp_c"] != picked[0].settings["temp_c"]:
                skipped.append({"rail": rail, "reason": "solved at a different copper temperature than the first job"})
            else:
                picked.append(snap)
        if not picked:
            return {"included": [], "skipped": skipped, "load_rise_v": {}, "grid": None, "j_a_per_mm": [],
                    "rise_mv": [], "ref_part": None, "vias": [], "findings": []}
        with self.boards_lock:  # a combined rail counts as used: its kept return moves to the back of the LRU
            for p in picked:
                key = (bid, p.settings["net"])
                if key in self.returns and self.returns[key].job_id == p.job_id:
                    self.returns.move_to_end(key)
        comb = combine_returns({p.settings["net"]: p.ret for p in picked}, b)
        budgets = [{"rail": p.settings["net"], "budget_v": p.settings["voltage"] * p.settings["budget_pct"] / 100,
                    "loads": list(p.ret.load_rise_v)} for p in picked]
        findings = [_with_items(b, f) for f in gnd_combined_findings(b, picked[0].ret.net, budgets, comb.load_rise_v,
                                                                 comb.included, skipped)]
        return {"included": comb.included, "skipped": skipped, "load_rise_v": comb.load_rise_v, "grid": _grid(comb),
                "j_a_per_mm": [_b64(j * 1e-3) for j in comb.j],
                "rise_mv": [_b64(r * 1e3) for r in comb.rise], "ref_part": comb.ref_part,
                "vias": [{"name": v.name, "from_layer": v.from_layer, "to_layer": v.to_layer, "current_a": v.current,
                          "connected": v.connected} for v in comb.vias],
                "findings": findings}

    def _pdn_job(self, board_id: str, b: Board, spec: RailSpec, progress=None) -> _PdnJob:
        """The rail's PDN run on its plane_model (pipeline.run_pdn_rail: "2d" the plane model, "cavity" the legacy
        one), its findings and its wire form: what pdn.start's job, pdn.run and report.export without a pdn_job_id
        compute. progress: the plane model's phase reports."""
        r = run_pdn_rail(b, spec, progress)
        try:
            findings, notes = [_with_items(b, f) for f in pdn_findings(spec, r)], []
        except Exception as e:  # keep the completed sweep
            findings, notes = [], [_findings_unavailable(e)]
        return _PdnJob(r, spec, _pdn_wire(b, spec, r, findings, notes), board_id, spec.settings())

    def m_pdn_start(self, params: dict) -> dict:
        b = self.board(params)
        spec = self.spec(b, params)  # setup errors come back on this call, not later
        job_id = uuid.uuid4().hex[:12]

        def progress(p: dict) -> None:
            self.notify("pdn.progress", {"job_id": job_id, "phase": p["phase"], "step": p["step"], "steps": p["steps"]})

        fut = self.job_pool.submit(self._pdn_job, params["board_id"], b, spec, progress)
        with self.jobs_lock:
            self.pdn_jobs[job_id] = fut
        fut.add_done_callback(lambda _: self._pdn_used(job_id))  # after registering: may run right here
        return {"job_id": job_id}

    def _pdn_used(self, job_id: str) -> None:
        """Mark a PDN job as just finished or fetched and drop the least recently used completed ones beyond
        KEEP_RESULTS (as _used does for the DC jobs)."""
        with self.jobs_lock:
            if job_id in self.pdn_jobs:
                self.pdn_jobs.move_to_end(job_id)
            done = [j for j, f in self.pdn_jobs.items() if f.done()]
            for j in done[:max(0, len(done) - KEEP_RESULTS)]:
                del self.pdn_jobs[j]
                self.pdn_gone.add(j)

    def _pdn_future(self, job_id: str) -> Future:
        """The future of a kept PDN job: 1004 if it was evicted, -32602 if unknown."""
        with self.jobs_lock:
            fut = self.pdn_jobs.get(job_id)
            gone = fut is None and job_id in self.pdn_gone
        if gone:
            raise RpcError(RESULT_GONE, f"job {job_id!r}: result no longer available; run again")
        if fut is None:
            raise RpcError(INVALID_PARAMS, f"unknown job_id {job_id!r}")
        return fut

    def _pdn_kept(self, params: dict) -> tuple[str, _PdnJob]:
        """(job_id, job) of the kept PDN job params["job_id"], waited for and marked used: 1004 if it was evicted,
        -32602 if unknown; a job that failed raises its error."""
        job_id = _need(params, "job_id")
        job: _PdnJob = self._pdn_future(job_id).result()
        self._pdn_used(job_id)
        return job_id, job

    def m_pdn_result(self, params: dict) -> dict:
        return self._pdn_kept(params)[1].wire

    def m_pdn_run(self, params: dict) -> dict:
        """pdn.start + pdn.result in one call (the same run and result), its job not kept: it evicts no kept job."""
        b = self.board(params)
        spec = self.spec(b, params)
        return self._pdn_job(params["board_id"], b, spec).wire

    def _plane_curve(self, job_id: str, job: _PdnJob):
        """The plane-model curve of a kept job (pdn.plane.run.curve_for: Z_board at its ports from the cache, no plane
        solve): -32602 for a legacy-model result, 1004 when its plane model is no longer cached."""
        if job.result.model != "2d":
            raise RpcError(INVALID_PARAMS, f"job {job_id!r} has no port matrix: its result is the legacy model's "
                                           "(plane_model \"cavity\", or no plane pair for the rail)")
        curve = curve_for(job.result, job.spec.port_ref)
        if curve is None:
            raise RpcError(RESULT_GONE, f"job {job_id!r}: its plane model is no longer cached (other rails or boards "
                                        "were solved since, or a later run of the rail changed it); run again")
        return curve

    def m_pdn_effectiveness(self, params: dict) -> dict:
        """The job's decap effectiveness rows with the share at another cursor frequency f_hz: Z_board from the run's
        cached plane model, no plane solve. On a run swept with direct solves Z_board is at hand only where the run
        evaluated and kept it: the rows are at the nearest such frequency (the note says which and how far it is), and
        without Z_board at 1 MHz or M1 (past the memo's limit, _held) there are none (-32602, saying why)."""
        f = _need(params, "f_hz", (int, float))
        if isinstance(f, bool) or not (math.isfinite(f) and f > 0):
            raise RpcError(INVALID_PARAMS, "parameter 'f_hz' must be a frequency > 0")
        job_id, job = self._pdn_kept(params)
        r = job.result
        if r.model == "2d" and not r.f[0] <= f <= r.f[-1]:
            raise RpcError(INVALID_PARAMS, f"parameter 'f_hz' must lie within the run's sweep, {r.f[0]:g} to "
                                           f"{r.f[-1]:g} Hz")
        curve = self._plane_curve(job_id, job)
        held = curve.at_hand(r.f)
        f_at, note = float(f), None
        if not curve.at_hand(np.array([f_at]))[0]:  # grid_only: Z_board only where the sweep evaluated and kept it
            grid = r.f[held]
            f_at = float(grid[np.argmin(np.abs(np.log(grid / f_at)))])
            off = f_at / float(f) - 1
            kept = "" if held.all() else f" and kept ({int(held.sum())} of its {len(r.f)}: {_memo_limit()})"
            note = (f"the run's plane model was swept with direct solves, which give Z_board only at the frequencies "
                    f"the run evaluated{kept}: the rows are at {f_at:.6g} Hz, the nearest of them to the "
                    f"{float(f):.6g} Hz asked for ({abs(off) * 100:.2g} % {'above' if off > 0 else 'below'} it; no "
                    "plane solve)")
        m1 = r.markers["M1"][0] if r.markers["M1"] else None
        need = [(F_LEFF, f"{F_LEFF / 1e6:g} MHz (l_eff_h)")]
        if m1 is not None:
            need.append((m1, f"M1, {m1:.6g} Hz (dz_removed_ohm)"))
        missing = [name for x, name in need if not curve.at_hand(np.array([x]))[0]]
        if missing:
            raise RpcError(INVALID_PARAMS, f"job {job_id!r}: its Z_board was swept with direct solves and "
                                           f"{_held(r, held)}, not at {' or '.join(missing)}, where the rows need it: "
                                           "that would be a plane solve. Running it again does not help: it keeps the "
                                           "same frequencies")
        f3 = np.unique([F_LEFF, f_at, *([m1] if m1 is not None else [])])
        with capped():
            zb = curve.zb(f3, 1.0)
        rows = effectiveness(zb, z_elements(f3, curve.ports, curve.decaps, curve.vrm), f3, curve.load, curve.ports,
                             f_at, m1)
        return {"f_hz": f_at, "effectiveness": rows, "note": note}

    def m_pdn_touchstone(self, params: dict) -> dict:
        """Writes the job's port matrix Z_board on the run's frequencies as a Touchstone file `.s<P>p`, its ports in
        Z_board's order (pdn.result's ports). A run swept with direct solves whose Z_board is held at only some of its
        frequencies (past the memo's limit, _held) gets no file: -32602, saying so."""
        path = _need(params, "path")
        if not path:
            raise RpcError(INVALID_PARAMS, "parameter 'path' must name a file")
        job_id, job = self._pdn_kept(params)
        curve = self._plane_curve(job_id, job)
        r, ports = job.result, job.wire["ports"]
        if [p.name for p in curve.ports] != [p["name"] for p in ports]:  # the matrix and the records: one order
            raise RpcError(INTERNAL, f"job {job_id!r}: its port matrix and its ports disagree")
        held = curve.at_hand(r.f)
        if not held.all():
            raise RpcError(INVALID_PARAMS, f"job {job_id!r}: its Z_board was swept with direct solves and "
                                           f"{_held(r, held)}: the others would be plane solves, so no Touchstone file "
                                           "is written. Running it again does not help: it keeps the same frequencies")
        f = r.f
        with capped():
            zb = curve.zb(f, 1.0)
        out = _touchstone_path(path, len(ports))
        tmp = out.with_name(out.name[:-len(out.suffix)] + ".tmp" + out.suffix)  # write_touchstone wants the .s<P>p
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            write_touchstone(tmp, f, zb, r.ports)
            os.replace(tmp, out)
        except OSError as e:
            raise RpcError(FILE_ERROR, f"cannot write '{out}': {e.strerror or e}") from e
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass  # e.g. the directory never existed; keep the original error
        return {"path": str(out), "ports": ports}

    def _pdn_of_rail(self, job_id: str, board_id: str, settings: dict) -> _PdnJob:
        """The kept PDN job `job_id` (report.export's pdn_job_id), waited for, checked to be of board_id and of a rail
        with these settings as a dc_job_id is (-32602 naming the board or the keys that differ; 1004 if evicted), then
        marked used."""
        job: _PdnJob = self._pdn_future(job_id).result()
        if job.board_id != board_id:
            raise RpcError(INVALID_PARAMS, f"pdn_job_id {job_id!r} was solved on board {job.board_id!r}, "
                                           f"not {board_id!r}")
        diff = sorted(k for k in settings if settings[k] != job.settings.get(k))
        if diff:
            raise RpcError(INVALID_PARAMS, f"pdn_job_id {job_id!r} was solved for a different rail: "
                                           f"{', '.join(diff)} differ; pass the rail that produced the job")
        self._pdn_used(job_id)
        return job

    def m_report_export(self, params: dict) -> dict:
        """Write the sign-off report of the rail: its kept DC result (1004 if evicted) and its kept PDN job's result
        (pdn_job_id; spec §5.7), else, with no pdn_job_id, a PDN run as pdn.run's."""
        b = self.board(params)
        spec = self.spec(b, params)
        path = _need(params, "path")
        job_id = _need(params, "dc_job_id")
        pdn_job_id = params.get("pdn_job_id")
        if pdn_job_id is not None and not isinstance(pdn_job_id, str):
            raise RpcError(INVALID_PARAMS, "parameter 'pdn_job_id' has the wrong type")
        fut, (job_board, job_settings) = self._kept_job(job_id)
        mine = spec.settings()
        if job_board != params["board_id"]:
            raise RpcError(INVALID_PARAMS, f"dc_job_id {job_id!r} was solved on board {job_board!r}, not {params['board_id']!r}")
        diff = sorted(k for k in mine if mine[k] != job_settings.get(k))
        if diff:
            raise RpcError(INVALID_PARAMS, f"dc_job_id {job_id!r} was solved for a different rail: "
                                           f"{', '.join(diff)} differ; pass the rail that produced the job")
        job: _DcJob = fut.result()
        dc, ret = job.dc, {"ret": job.ret, "return_error": job.return_error}
        self._used(job_id)
        if pdn_job_id is None:
            pdn = self._pdn_job(params["board_id"], b, spec).result  # as pdn.run solves it, not kept as a job
        else:
            pdn = self._pdn_of_rail(pdn_job_id, params["board_id"], mine).result
        name = params.get("project_name")
        name = name if isinstance(name, str) and name else Path(b.source_path).stem
        overrides = params.get("overrides") or {}
        if not isinstance(overrides, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in overrides.items()):
            raise RpcError(INVALID_PARAMS, "parameter 'overrides' must map net names to class names")
        html = render_report(b, name, spec, dc, pdn, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), overrides,
                             **ret)
        findings, _, word, _ = assess(b, spec, dc, pdn, overrides, **ret)
        out = Path(path)
        tmp = out.with_name(out.name + ".tmp")
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(html, encoding="utf-8")
            os.replace(tmp, out)
        except OSError as e:
            raise RpcError(FILE_ERROR, f"cannot write '{path}': {e.strerror or e}") from e
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass  # e.g. the directory never existed; keep the original error
        return {"path": str(path), "verdict": word, "warn_findings": sum(1 for f in findings if f.severity == "warn")}

    def m_view3d_scene(self, params: dict) -> dict:
        """The focused 3D scene of a rail (docs/rpc.md, view3d.scene): its and its reference net's copper, vias and
        decaps in a region, coloured by the kept DC job `dc_job_id` when given."""
        from . import view3d  # view3d uses this module's encoders

        b = self.board(params)
        spec = self.spec(b, params)
        region = _region_m(params.get("region_mm"))
        job_id = params.get("dc_job_id")
        dc = ret = status = None
        if job_id is not None:
            if not isinstance(job_id, str):
                raise RpcError(INVALID_PARAMS, "parameter 'dc_job_id' has the wrong type")
            fut, (job_board, job_settings) = self._kept_job(job_id)
            if job_board != params["board_id"]:
                raise RpcError(INVALID_PARAMS, f"dc_job_id {job_id!r} was solved on board {job_board!r}, "
                                               f"not {params['board_id']!r}")
            diff = [k for k in ("net", "ref_net") if job_settings.get(k) != getattr(spec, k)]
            if diff:
                raise RpcError(INVALID_PARAMS, f"dc_job_id {job_id!r} was solved for a different rail: "
                                               f"{', '.join(diff)} differ")
            job: _DcJob = fut.result()
            self._used(job_id)
            dc, ret, status = job.dc, job.ret, _dc_status(job)
        decaps, _, mounts, _ = pdn_models(b, spec)
        if mounts is None:  # switch off: the loops are still computed for display, none used by the PDN (ruling P3)
            mounts = mount_dicts(b, spec.net, spec.ref_net, decaps)
        scene = view3d.build_scene(b, spec, dc, ret, mounts, region)
        scene["findings"] = [_add_items(b, f) for f in scene["findings"]]  # KiCad uuids, as dc.result's findings
        scene["dc_status"] = status
        scene["stale_keys"] = {"dc_job_id": job_id}
        n, cap = view3d.encoded_size(scene), view3d.SCENE_CAP_BYTES
        if n > cap:
            raise RpcError(SCENE_TOO_LARGE, f"scene is {math.ceil(n / 1e4) / 100:.2f} MB, over the {cap / 1e6:g} MB limit: pick a "
                                            "smaller region")
        return scene

    def m_pdn_planemap(self, params: dict) -> dict:
        b = self.board(params)
        f = _need(params, "f_hz", (int, float))
        if isinstance(f, bool) or not (math.isfinite(f) and f > 0):
            raise RpcError(INVALID_PARAMS, "parameter 'f_hz' must be a frequency > 0")
        n = PLANEMAP_N if params.get("n") is None else params["n"]
        if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= PLANEMAP_N_MAX:
            raise RpcError(INVALID_PARAMS, f"parameter 'n' must be an integer from 1 to {PLANEMAP_N_MAX}")
        spec = self.spec(b, params)
        decaps, vrm, _, _ = pdn_models(b, spec)
        maps = [_map(m) for m in plane_maps(b, spec, decaps, vrm, float(f), n)]  # the model pdn.run's curve is from
        return {"f_hz": float(f), **{k: v for k, v in maps[0].items() if k not in ("cavity", "ports_mm")}, "maps": maps}


def _map(m: PlaneMap) -> dict:
    """One entry of pdn.planemap's maps (a cavity's map; the legacy model's one map)."""
    return {"cavity": m.cavity, "x0_mm": m.x0_mm, "y0_mm": m.y0_mm, "h_mm": m.h_mm, "nx": m.nx, "ny": m.ny,
            "z_ohm": _b64(m.z_ohm), "port_mm": list(m.port_mm), "z_port_ohm": m.z_port_ohm,
            "ports_mm": [{"name": name, "at_mm": [x, y]} for name, x, y in m.ports_mm]}


def _pdn_wire(b: Board, spec: RailSpec, r: PdnResult, findings: list[dict], notes: list[Note]) -> dict:
    """pdn.run's and pdn.result's result for r (docs/rpc.md): the fields of either model, then the plane model's (empty
    or null for the legacy model). share and z_elem are the result's model's: the plane model's elements and its own
    current shares (PdnResult.shares), or the legacy lumped network's."""
    if r.model == "2d":
        share = r.shares
        z_elem = plane_element_impedances(r.f, r.decaps, r.vrm, r.cavities)
    else:
        share = current_shares(r.f, r.decaps, r.vrm, r.plane)
        z_elem = element_impedances(r.f, r.decaps, r.vrm, r.plane)
    q = r.quality
    return {"f": r.f.tolist(), "z": r.z.tolist(), "z_lo": r.z_lo.tolist(), "z_hi": r.z_hi.tolist(),
            "z_target": r.z_target, "f_max": r.f_max, "markers": r.markers, "unconfirmed": r.unconfirmed,
            "warnings": _rail_notes(b, spec) + [note_dict(w) for w in r.warnings] + [note_dict(w) for w in notes],
            "decaps": [{"name": d.name, "n": d.n, "c": d.c, "esr": d.esr, "esl": d.esl, "derate": d.derate,
                        "source": d.source, "confirmed": d.confirmed, "unconfirmed_fields": list(d.unconfirmed_fields),
                        "refs": list(d.refs), "esl_body": d.esl_body, "mounts": list(d.mounts)} for d in r.decaps],
            "mounts": r.mounts, "mount_validated": list(r.mount_validated or mount_l_validated()),
            "share": {k: np.abs(v).tolist() for k, v in share.items()},
            "z_elem": {k: np.abs(v).tolist() for k, v in z_elem.items()},
            "findings": findings,
            "model": r.model,
            "ports": [{"name": p["name"], "kind": p["kind"], "ref": p["ref"], "at_mm": list(p["xy_mm"]),
                       "layer": p["layer"], "n_vias": p["n_vias"]} for p in r.ports],
            "effectiveness": [dict(e) for e in r.effectiveness],
            "quality": None if q is None else {
                "h_mm": q.h * MM, "h2_mm": None if q.h2 is None else q.h2 * MM,
                "delta": None if q.delta is None else _finite(q.delta),
                "peak_shift": None if q.peak_shift is None else _finite(q.peak_shift),
                "converged": q.converged, "modes": q.modes, "guard_err": q.guard_err, "solve_s": q.solve_s,
                "unknowns": q.unknowns},
            "legacy_z": None if r.legacy_z is None else r.legacy_z.tolist(),
            "other_loads": {k: np.asarray(v).tolist() for k, v in r.other_loads.items()},
            "plane_validated": None if r.validated is None else list(r.validated),
            "fullwave": None}


def _memo_limit() -> str:
    return f"the engine keeps at most {plane_run.ZB_MEMO_BYTES / 2**20:g} MB of Z_board per mesh"


def _held(r: PdnResult, held: np.ndarray) -> str:
    """How many of the run's frequencies the curve of a run swept with direct solves holds Z_board at (held: its
    at_hand on r.f), and why not all: run_pdn_plane keeps at most ZB_MEMO_BYTES of Z_board per mesh, and a finished
    run's curve evaluates none (that would be a plane solve), so a run again holds the same ones."""
    return f"only {int(held.sum())} of its {len(r.f)} frequencies are held ({_memo_limit()})"


def _touchstone_path(path: str, ports: int) -> Path:
    """The Touchstone file for `path` with `ports` ports: a `.s<n>p` extension set to `.s<ports>p`, added when the
    name has none."""
    out = Path(path)
    if re.fullmatch(r"\.s\d+p", out.suffix, re.IGNORECASE):
        return out.with_suffix(f".s{ports}p")
    return out.with_name(f"{out.name}.s{ports}p")


def _region_m(v) -> tuple[float, float, float, float] | None:
    """view3d.scene's region_mm ([x0, y0, x1, y1], mm, x0 <= x1 and y0 <= y1: zero area is an empty region, not an
    error) in metres; None when not given."""
    if v is None:
        return None
    if (not isinstance(v, list) or len(v) != 4
            or not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in v)):
        raise RpcError(INVALID_PARAMS, "parameter 'region_mm' must be [x0, y0, x1, y1]: four finite numbers in mm")
    x0, y0, x1, y1 = (float(x) for x in v)
    if not (x0 <= x1 and y0 <= y1):
        raise RpcError(INVALID_PARAMS, f"parameter 'region_mm' must have x0 <= x1 and y0 <= y1 (got {v})")
    return x0 / MM, y0 / MM, x1 / MM, y1 / MM


def _finite(x: float) -> float | None:
    return x if math.isfinite(x) else None


def _grid(s) -> dict:
    g = s.grids[0]
    return {"x0_mm": g.x0 * MM, "y0_mm": g.y0 * MM, "h_mm": g.h * MM, "nx": g.nx, "ny": g.ny,
            "layers": [x.layer for x in s.grids]}


def _vias(vias, limits) -> list[dict]:
    return [{"name": v.name, "at_mm": [v.x * MM, v.y * MM], "net": v.net, "from_layer": v.from_layer,
             "to_layer": v.to_layer, "current_a": v.current, "connected": v.connected, "limit_a": lim, "uuid": v.uuid}
            for v, lim in zip(vias, limits)]


def _return(ret: ReturnResult, limits: list[float | None], notes: list[Note]) -> dict:
    """dc.result's "return" block: the return net's solve, via currents in the physical return direction."""
    r = ret.dc
    s = r.solution
    return {"net": ret.net, "converged": r.converged, "delta": _finite(r.delta), "h_mm": r.h_used * MM,
            "grid": _grid(s), "j_a_per_mm": [_b64(j * 1e-3) for j in s.j], "load_rise_v": ret.load_rise_v,
            "pad_rise_v": ret.pad_rise_v, "vias": _vias(s.vias, limits), "warnings": _return_warnings(ret, notes)}


def _job_warnings(job: _DcJob) -> list[dict]:
    """dc.result's top-level warnings: the board's input notes that count against the rail (_rail_notes), the rail
    solve's, the job's notes, and the return's unvalidated ones."""
    return (job.rail_notes + [note_dict(w) for w in job.dc.warnings] + [note_dict(w) for w in job.notes]
            + [note_dict(w) for w in _return_unvalidated(job)])


def _return_warnings(ret: ReturnResult, notes: list[Note]) -> list[dict]:
    """dc.result.return's warnings: the return solve's and the return's own notes."""
    return [note_dict(w) for w in ret.dc.warnings] + [note_dict(w) for w in notes]


def _dc_status(job: _DcJob) -> dict:
    """view3d.scene's dc_status: the job's run status, each part as dc.result gives it (ruling R8b)."""
    return {"converged": job.dc.converged, "warnings": _job_warnings(job),
            "return": ({"converged": job.ret.dc.converged, "warnings": _return_warnings(job.ret, job.ret_notes)}
                       if job.ret else None),
            "return_error": job.return_error, "budget_mode": job.budget_mode}


def _return_unvalidated(job: _DcJob) -> list[Note]:
    """With the return in the budget ("rail+return") and solved: its unvalidated notes, worded "GND return: ...", for
    dc.result's top-level warnings (the app's run status reads only those). Nothing otherwise."""
    if job.budget_mode != RAIL_RETURN or job.ret is None:
        return []
    r = job.ret.dc
    out = [w for w in [*r.warnings, *job.ret_notes] if severity_of(w) == UNVALIDATED]
    if not r.converged and not any("converge" in str(w) for w in out):
        out.append(Note(f"{job.ret.net} return: mesh not converged (delta {r.delta * 100:.1f} %)", UNVALIDATED,
                        job.ret.net))
    return out


def _limits(b: Board, vias, notes: list[Note], prefix: str = "") -> list[float | None]:
    """segment_limits_a of `vias`; on failure None each, and a findings-unavailable note (text after `prefix`)."""
    try:
        return segment_limits_a(b, [v.name for v in vias])
    except Exception as e:
        n = _findings_unavailable(e)
        notes.append(Note(prefix + str(n), severity_of(n)))
        return [None] * len(vias)


def _is_snapshot(path: str) -> bool:
    """A compressed board: the loader reads any `.zst` as zstd board text, and only snapshots are written that way."""
    return Path(path).name.lower().endswith(".zst")


def _rail_notes(b: Board, spec: RailSpec) -> list[dict]:
    """The board's unvalidated input notes that count against this rail (a stale or missing fill of its net or its
    ref_net, or a note with no net), in wire form with layer and at_mm: the report's rule (results.validation_status),
    so the app's status and tags read the same verdict as the report."""
    return [note_dict(w, where=True) for w in b.warnings if concerns(w, {spec.net, spec.ref_net} - {""})]


def _with_items(b: Board, f: Finding) -> dict:
    """The finding's wire form plus `items`: KiCad uuids of its parts' footprints and of its vias (for a pad
    barrel every plated pad of that ref and number); empty uuids are skipped, no repeats, parts first."""
    return _add_items(b, f.to_dict())


def _add_items(b: Board, d: dict) -> dict:
    """`items` (see _with_items) added to a finding already in wire form (`parts`, `vias`); returns `d`."""
    fps = {fp.ref: fp.uuid for fp in b.footprints}
    items = [fps.get(ref, "") for ref in d["parts"]]
    for name in d["vias"]:
        if name.startswith("via "):
            items.append(b.vias[int(name[4:])].uuid)
        elif name.startswith("pad "):
            ref, _, number = name[4:].rpartition(".")
            items += [p.uuid for p in b.pads if p.ref == ref and p.number == number and p.drill > 0]
    d["items"] = list(dict.fromkeys(u for u in items if u))
    return d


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
    server.return_pool.shutdown(wait=True)
    return 0
