"""The engine's JSON-RPC 2.0 server over stdio (`emsolver serve`), one JSON object per line, for the desktop app.

The transport (jsonrpc.Endpoint) runs requests on worker threads so a long DC job never blocks the reader;
responses and notifications are written under one lock. Units on the wire: mm for geometry, SI elsewhere,
except drop maps (mV) and current density (A/mm), which are what the UI displays.
Method reference: docs/rpc.md.
"""

from __future__ import annotations

import base64
import itertools
from dataclasses import asdict, replace
import math
import os
import re
import threading
import time
import traceback
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from concurrent.futures import Future, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

import numpy as np
import shapely
from shapely import LineString, get_coordinates
from shapely.ops import unary_union

from . import __version__, capfix
from .classify import classify
from .dc import DcSetupError
from .findings import (RAIL_RETURN, Finding, band_note, budget_mode, budget_passed, current_findings, dc_findings, gnd_combined_findings,
                       load_totals, pdn_findings, segment_limits_a)
from .arcs import arc_points
from .geometry import layer_copper, pad_polygon
from .io.kicad import KicadFormatError, load_kicad_pcb
from .jsonrpc import INTERNAL, INVALID_PARAMS, Endpoint, RpcError, need as _need
from .model import Board, Pad
from .stackup_compare import compare_stackup
from .suggest import suggest_rails
from .notes import UNVALIDATED, Note, concerns, note_dict, severity_of
from .pdn.decap_detect import mount_dicts
from .pdn.fullwave import FullwaveError
from .pdn.fullwave import runner as fw_runner
from .pdn.fullwave.cache import FwCache
from .pdn.fullwave.compare import BAND_FMAX, FwResult, fw_result
from .pdn.fullwave.csx import F_LO_RATIO
from .pdn.fullwave.geometry import FwModel, build_fw_model
from .pdn.fullwave.locate import OpenEms, bundled_path, is_bundled, locate_openems, remember_openems
from .pdn.fullwave.mesh import FwMesh, build_mesh
from .pdn.fullwave.presets import PRESET_NAMES
from .pdn.mounting import mount_l_validated
from .pdn.plane import run as plane_run
from .pdn.plane.cavities import find_cavities
from .pdn.plane.ports import find_ports
from .pdn.plane.validated import fullwave_validated
from .pdn.plane.network import F_LEFF, effectiveness, z_elements
from .pdn.plane.run import curve_for
from .pdn.plane.threads import capped
from .pdn.plane.touchstone import write_touchstone
from .pdn.planemap import PlaneMap, current_shares, element_impedances, plane_element_impedances, plane_maps
from .pipeline import assumed_note, check_spec, pdn_models, rail_of, run_pdn_rail, run_power_tree
from .report import assess, pdn_hold_reasons, render_report
from .results import validation_status
from .power import Converter, TreeError, changed_parts, check_tree, fingerprint, in_use, missing, tree_to_dict
from .power.detect import detect_tree, open_parts
from .power.findings import outcome_dict, tree_dict
from .io.kicad_pro import net_classes
from .si.crosstalk import crosstalk
from .si.emission import Antenna, antenna, emission
from .si.judge import judge
from .si.report import now, overall, render_si_report, save_signals, si_dict
from .si.run import check_si, read_copper, run_si
from .si.spec import SiError
from .si.suggest import suggest_si
from .si.trace import answer, crosstalk_dict, emission_dict, question
from .project import (ProjectError, RailSpec, board_ref, load_project, parse_si, parse_jumpers, parse_tree, project_to_dict, rail_spec_from_dict,
                      save_project)
from .dc.combined import combine_returns, compact
from .dc.loading import LayerMap, copper_share, current_maps, drop_maps, layer_peaks, merge_maps, via_discs
from .dc.network import solve_dc_once
from .dc.return_net import ReturnResult, return_rail, run_return
from .fixes import Fix, Solved, count_over, suggest, together, with_fixes
from .dc.run import DcResult, run_dc
from .pdn.run import PdnResult

SETUP_ERROR = 1001
FILE_ERROR = 1002
RESULT_GONE = 1004
SCENE_TOO_LARGE = 1006
MM = 1e3
PATH_FIELDS = ("path_mm", "path_r_ohm", "path_l_h", "entries", "shared_with")  # a "path" port's, pdn.result ports[]
KEEP_RESULTS = 2  # completed DC jobs kept, most recently finished or fetched; running jobs are always kept; the same
# for PDN jobs (pdn.start), kept apart: neither kind evicts the other
RETURN_SNAPS = 6  # kept GND returns per open board (least recently used rail dropped; tens of MB each)
KEEP_FIXES = 2  # finished fix.start jobs kept
KEEP_TRANSIENT = 2  # finished, never-fetched transient DC jobs kept (oldest dropped)
# the full-wave check (pdn.fullwave.*, spec §6.7; docs/rpc.md)
FULLWAVE_ERROR = 1007  # openEMS missing or failing, a model refused, a time limit used up, an estimate past its bound
FULLWAVE_CANCELLED = 1008  # a check stopped by pdn.fullwave.cancel: its error is "cancelled"
SI_CANCELLED = 1009  # a signal integrity run stopped by si.cancel
FW_F_TOP = 1e9  # Hz: the check's pulse top (the 2D sweep's default top); its runs bounded for f_lo f_top / F_LO_RATIO
FINISH_S = 30.0  # s of a check's time limit kept for its comparison and sign-off after the runs (estimate and run):
# a reserve, not enforced; the finishing work fits it (it evaluates the PDN job's cached plane model: test_perf.py)
LIMIT_SPARE_S = 120.0  # s: in a row's limit_s beside the runs and FINISH_S: the check's model and its timing of openEMS
FW_RUNS_MIN_S = 60.0  # s: the least time limit less FINISH_S a check is given (pdn.fullwave.estimate / run refuse
# a shorter limit, naming FINISH_S + this): a run stopped at its deadline keeps its tail inside its share
# (runner.tail_s(), 37 s) and its openEMS set-up (seconds on the presets), so a shorter one could not stop one run
ESTIMATE_LIMIT_S = 300.0  # pdn.fullwave.estimate: its timings of openEMS (once per preset, cached) stopped then
KEEP_FW = 2  # finished full-wave checks kept, most recently finished or fetched; a running one is always kept
KEEP_APPLIED = 4  # per kept check: the PDN results it was applied to (pdn.result / report.export with its fw_job_id)
FW_VERSION_TTL_S = 10.0  # s: _fw_version looks openEMS up again (a probe: a process started) at most this often
# why a kept PDN job has the legacy model's result: the end of its refusals by what needs the plane model
LEGACY_WHY = ('plane_model "cavity", no plane pair for the rail, or a fallback to the legacy model '
              "(see the job's warnings)")
KEEP_DEFAULTS = 16  # the latest estimates' default presets kept for pdn.fullwave.run without a preset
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


@dataclass
class _FwSetup:
    """A check's model for one PDN job on one mesh preset (Server._fw_setup): the model, its mesh, the settings, the
    full-wave ports' names (FwModel.ports order), the sign-off load's index among them and the run cache's key."""
    m: FwModel
    mesh: FwMesh
    s: fw_runner.FwSettings
    names: list[str]
    load: int
    key: str


@dataclass
class _FwJob:
    """A full-wave check (pdn.fullwave.run): what it was asked for, its cancel, and once it has finished its
    FwResult, cache key and executable version (for staleness on other PDN jobs), its wire form (pdn.fullwave.result's
    result) and the PDN results it was applied to (pdn.result / report.export with its fw_job_id): its own PDN job's,
    and others' by PDN job and openEMS version."""
    fw_job_id: str
    pdn_job_id: str
    board_id: str
    spec: RailSpec
    mode: str
    preset: str
    region: tuple[float, float, float, float] | None
    time_limit_s: float
    cancel: threading.Event
    started: float  # runner._clock() at pdn.fullwave.run: its time limit and its result's seconds run from then
    future: Future | None = None
    fw: FwResult | None = None
    key: str = ""
    version: str = ""
    wire: dict | None = None
    own: _PdnJob | None = None  # the check's own PDN job with the check applied (what the check computed)
    # (another PDN job's id, the openEMS version its currency was judged with) -> the result applied there
    applied: OrderedDict[tuple[str, str], _PdnJob] = field(default_factory=OrderedDict)
    done: bool = False  # set under Server.jobs_lock as it finishes: a cancel after it is too late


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
    spec: RailSpec | None = None  # of a rail solved in the power tree: the rail as the tree solved it (tree_spec)
    peaks: dict = field(default_factory=dict)  # {"rail" | "return": loading.layer_peaks}


@dataclass
class _TreeJob:
    """A finished power tree run: its wire form, and the DC job id of each of its rails."""
    wire: dict
    rails: dict[str, str]
    current: list[LayerMap]  # share of the current limit, every net of the tree and the ground
    rise: list[LayerMap]  # the ground above the supply's ground pads, V
    vias: list  # ViaSegment of every net, with their limits
    limits: list[float | None]
    solved: list[Solved]  # every net at full load, for fix.start
    ground: str
    again: Callable[[Board], object]  # the same run on another board: its power.solve.TreeResult


@dataclass
class _SiJob:
    """A signal integrity run, kept while it is its board's latest."""
    board_id: str
    cancel: threading.Event
    inputs: tuple = ()  # what the calculation depends on: a run with the same reuses it and only judges again
    future: Future | None = None
    solved: tuple | None = None  # of a clicked trace: (board, SiResult, its nets, read_copper, the pair's skew in s)
    crosstalk: Future | None = None  # calculated when first asked for
    antenna: Antenna | None = None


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
    inline = frozenset({"pdn.fullwave.cancel"})  # never queued behind waits for a check (jsonrpc.Endpoint.inline)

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
        # power tree runs (tree.run). Each rail of a run is a finished DC job of its own; those of a board's latest run
        # are kept as long as the run is, outside KEEP_RESULTS: they share one ground solution, and the user reads them
        # as one result
        self.fix_jobs: OrderedDict[str, Future] = OrderedDict()  # the KEEP_FIXES latest
        self.tree_jobs: dict[str, Future] = {}
        self.tree_board: dict[str, str] = {}  # tree job -> its board
        self.tree_of: dict[str, str] = {}  # DC job -> the tree job it belongs to
        self.trace_job: tuple[str, _SiJob] | None = None  # the trace clicked last
        self.si_copper: tuple | None = None  # (what it is of, read_copper) of the board a trace was clicked on last
        self.si_jobs: OrderedDict[str, _SiJob] = OrderedDict()  # the latest finished one of each open board, and any running
        # PDN jobs (pdn.start), kept as the DC jobs are (KEEP_RESULTS) but apart from them; evicted ids in pdn_gone
        self.pdn_jobs: OrderedDict[str, Future] = OrderedDict()  # least recently finished or fetched first
        self.pdn_gone: set[str] = set()
        self.jobs_lock = threading.Lock()
        self.job_pool = ThreadPoolExecutor(max_workers=2)  # long solves: separate, so waits cannot starve them
        self.return_pool = ThreadPoolExecutor(max_workers=2)  # each DC job's return solve, beside its rail solve
        # full-wave checks (pdn.fullwave.run): one at a time (fw_active, its id), on their own worker; kept as the PDN
        # jobs are (KEEP_FW finished ones), evicted ids in fw_gone. fw_lock: one user of openEMS at a time (a check,
        # or an estimate's timing of openEMS). fw_cancels: every running check's and estimate's cancel (close).
        self.fw_jobs: OrderedDict[str, _FwJob] = OrderedDict()  # least recently finished or fetched first
        self.fw_gone: set[str] = set()
        self.fw_active: str | None = None
        self.fw_lock = threading.Lock()
        self.fw_cancels: set[threading.Event] = set()
        self.fw_closing = False  # set by close() (jobs_lock): no check or estimate starts from then on
        self.fw_pool = ThreadPoolExecutor(max_workers=1)
        self.fw_path: str | None = None  # the openEMS pdn.fullwave.locate was given a path to (this engine's)
        # _fw_version's last lookup: (time.monotonic() then, the version found, None for none); reused for
        # FW_VERSION_TTL_S, dropped when pdn.fullwave.locate is given another path
        self.fw_seen: tuple[float, str | None] | None = None
        # (pdn job, mode, region, time limit) -> estimate's (default preset, why): pdn.fullwave.run without a preset
        # (the KEEP_DEFAULTS latest estimates)
        self.fw_defaults: OrderedDict[tuple, tuple[str | None, str]] = OrderedDict()

    def classify_error(self, e: Exception) -> tuple[int, str]:
        return _classify_error(e)

    def close(self) -> None:
        """Stop every full-wave check and estimate (their openEMS killed: no process outlives the engine), then wait
        for the requests and jobs (serve(), at the end of its input). From then on no check or estimate starts: one
        still in the request pool (waiting for its PDN job, say) is refused (FULLWAVE_CANCELLED, "the engine is
        shutting down"), so the wait for the requests is never one for a check."""
        with self.jobs_lock:
            self.fw_closing = True
            for ev in [*self.fw_cancels, *(j.cancel for j in self.si_jobs.values())]:
                ev.set()
        self.pool.shutdown(wait=True)
        self.fw_pool.shutdown(wait=True)
        self.job_pool.shutdown(wait=True)
        self.return_pool.shutdown(wait=True)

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
                if self.si_copper and self.si_copper[0][0] == bid:
                    self.si_copper = None
                if self.trace_job and self.trace_job[1].board_id == bid:
                    self.trace_job[1].solved = None
            for key in [k for k in self.returns if k[0] == bid]:
                del self.returns[key]
        return {"closed": closed}

    def m_project_open(self, params: dict) -> dict:
        path = _need(params, "path")
        p = load_project(path)
        d = project_to_dict(p)
        return {"path": str(p.path), "board": self._open_board(str(p.board_path)), "board_path": str(p.board_path),
                "rails": d["rails"], "overrides": d["overrides"], "view3d": d["view3d"], **({"tree": d["tree"]} if "tree" in d else {}),
                **({"si": d["si"]} if "si" in d else {}), **({"jumpers": d["jumpers"]} if "jumpers" in d else {}),
                "plane_model_defaulted": p.plane_model_defaulted}

    def m_project_save(self, params: dict) -> dict:
        path = Path(_need(params, "path"))
        board = _need(params, "board")
        if params.get("create") is True and path.exists():
            raise RpcError(FILE_ERROR, f"{path} already exists")
        if isinstance(board, str) and board:
            # The format: the board path is relative to the project file, with forward slashes (movable, shareable
            # between Windows and Linux); absolute only when there is no relative path (another Windows drive).
            board = board_ref(Path(board), path.resolve().parent) if Path(board).is_absolute() else Path(board).as_posix()
        sha = save_project(path, board, _need(params, "rails", list), params.get("overrides") or {},
                           params.get("view3d"), params.get("tree"), params.get("si"), params.get("jumpers"))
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
        res = classify(b, params.get("overrides") or {}, _netclasses(params))
        return [{"net": c.net, "cls": c.cls, "rule": c.rule, "reason": c.reason, "confirmed": c.confirmed}
                for c in res.values()]

    def m_rails_suggest(self, params: dict) -> dict:
        rails, skipped = suggest_rails(self.board(params), params.get("overrides") or {}, _netclasses(params), _jumpers(params))
        return {"rails": [asdict(r) for r in rails], "skipped": [asdict(s) for s in skipped]}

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
                r = replace(r, warnings=[*r.warnings, *assumed_note(spec)])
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
                          mode, totals, budget_passed(r, mode, totals), rail_notes,
                          peaks=_peaks(b, r, limits, ret, ret_limits))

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
            done = [j for j, f in self.jobs.items() if f.done() and j not in self.tree_of]
            for j in done[:max(0, len(done) - KEEP_RESULTS)]:
                self._drop_job(j)

    def _drop_job(self, job_id: str) -> None:
        """Forget a DC job but for its rail (jobs_lock held)."""
        del self.jobs[job_id]
        meta = self.job_meta.pop(job_id, None)
        self.job_seq.pop(job_id, None)
        self.gone[job_id] = meta[1].get("net", "") if meta else ""

    # ---- power tree -----------------------------------------------------------------------------------------------
    def m_tree_detect(self, params: dict) -> dict:
        """The power tree read from the board, unconfirmed (power.detect.detect_tree)."""
        p = detect_tree(self.board(params), params.get("overrides") or {}, _netclasses(params),
                        params.get("supply_ref") or "", _jumpers(params))
        return {"tree": tree_to_dict(p.tree) if p.tree else None, "supplies": [asdict(s) for s in p.supplies],
                "reasons": p.reasons, "questions": p.questions, "alternatives": p.alternatives}

    def m_tree_check(self, params: dict) -> dict:
        """What still keeps a tree from being solved or signed off; no solve."""
        b = self.board(params)
        rails = [rail_spec_from_dict(r, i) for i, r in enumerate(_need(params, "rails", list), start=1)]
        tree = parse_tree(_need(params, "tree", dict))
        error = None
        try:
            check_tree(b, tree)
        except TreeError as e:
            error = str(e)
        left = [] if error else open_parts(b, tree, rails, params.get("overrides") or {}, _netclasses(params), _jumpers(params))
        used, idle = in_use(tree, rails)
        parts = [] if error else [*tree.converters, *tree.links]
        return {"error": error, "missing": missing(used),
                "fingerprints": {f"{x.ref}|{_fed(x)}": fingerprint(b, x) for x in parts},
                "changed": [] if error else [{"ref": x.ref, "net": _fed(x)} for x in changed_parts(b, tree)], "idle": [{"ref": c.ref, "net": c.out_net} for c in idle],
                "open": [{"ref": x.ref, "net": x.net, "label": x.label, "reason": x.reason} for x in left]}

    def m_tree_run(self, params: dict) -> dict:
        """Solve the power tree with the project's rails; what is wrong with the set-up comes back on this call."""
        b = self.board(params)
        rails = [rail_spec_from_dict(r, i) for i, r in enumerate(_need(params, "rails", list), start=1)]
        tree = parse_tree(_need(params, "tree", dict))
        check_tree(b, tree)
        if gaps := missing(in_use(tree, rails)[0]):
            raise TreeError("values are missing: " + "; ".join(gaps))
        on_tree = set(tree.nets())
        for r in rails:
            if r.net in on_tree:
                check_spec(b, r)
        overrides, netclasses, jumpers = params.get("overrides") or {}, _netclasses(params), _jumpers(params)
        job_id, board_id = uuid.uuid4().hex[:12], params["board_id"]

        def work() -> _TreeJob:
            res, solved = run_power_tree(b, tree, rails, overrides, netclasses,
                                         lambda p: self.notify("tree.progress", {"job_id": job_id, **p}), jumpers)
            by_net = {r.net: r for r in rails}
            ids = {}
            for net, spec in solved.items():
                fut: Future = Future()
                fut.set_result(self._tree_rail(b, spec, *res.rails[net]))
                ids[net] = uuid.uuid4().hex[:12]
                with self.jobs_lock:
                    self.jobs[ids[net]] = fut
                    self.job_meta[ids[net]] = (board_id, by_net[net].settings())  # as the project has the rail
                    self.job_seq[ids[net]] = next(self.seq)
                    self.tree_of[ids[net]] = job_id
            return self._tree_job(b, tree, res, ids,
                                  lambda other: run_power_tree(other, tree, rails, overrides, netclasses, jumpers=jumpers)[0])

        with self.jobs_lock:
            fut = self.tree_jobs[job_id] = self.job_pool.submit(work)
            self.tree_board[job_id] = board_id
        fut.add_done_callback(lambda _: self._keep_latest_tree(board_id, job_id))
        return {"job_id": job_id}

    @staticmethod
    def _tree_job(b: Board, tree, res, ids: dict[str, str], again) -> _TreeJob:
        """The run's wire form and maps. findings: the current limits on the tree's nets that are no rail of the project. A
        rail's own are in its result, the ground's in every rail's."""
        solved = [*res.nets.values(), res.ground]
        vias = [v for s in solved for v in s.vias]
        limits = _limits(b, vias, [])
        try:
            found = [_with_items(b, f) for net, s in res.nets.items() if net not in res.rails
                     for f in current_findings(b, s, net)]
        except Exception as e:
            found, res.warnings = [], [*res.warnings, _findings_unavailable(e)]
        for k, f in enumerate(found, start=1):
            f["id"] = f"TREE-{f['id'].split('-')[0]}-{k:03d}"
        current = [m for s in solved for m in current_maps(s)]
        wire = {**tree_dict(res), "warnings": [note_dict(w) for w in res.warnings], "findings": found,
                "layers": layer_peaks(b, current, vias, limits)}
        return _TreeJob(wire, ids, current, drop_maps(res.ground), vias, limits, _tree_solved(res), tree.ground, again)

    def m_dc_layer_map(self, params: dict) -> dict:
        """One layer of a finished DC job or tree run as one map: `kind` "current" (share of the current limit of copper and
        vias; 1 is the limit), or "rise" (the return net above its 0 V, V). `of`, for "current" of a DC job: "rail" (default)
        or "return"; a tree run's holds every net of the tree and the ground."""
        job_id, layer = _need(params, "job_id"), _need(params, "layer")
        kind, of = params.get("kind", "current"), params.get("of", "rail")
        if kind not in ("current", "rise") or of not in ("rail", "return"):
            raise RpcError(INVALID_PARAMS, "parameter 'kind' must be 'current' or 'rise', 'of' 'rail' or 'return'")
        with self.jobs_lock:
            tree_fut, board_id = self.tree_jobs.get(job_id), self.tree_board.get(job_id)
        if tree_fut is not None:
            job = tree_fut.result()
            maps, vias, limits = job.current if kind == "current" else job.rise, job.vias, job.limits
        else:
            fut, (board_id, _) = self._kept_job(job_id)
            job = fut.result()
            self._used(job_id)
            ret = job.ret
            if ret is None and (kind == "rise" or of == "return"):
                raise RpcError(SETUP_ERROR, f"the return was not solved: {job.return_error or 'no return result'}")
            s = ret.dc.solution if kind == "rise" or of == "return" else job.dc.solution
            maps = drop_maps(s) if kind == "rise" else current_maps(s)
            vias, limits = s.vias, job.ret_limits if of == "return" else job.limits
        with self.boards_lock:
            b = self.boards.get(board_id)
        if b is None:
            raise RpcError(RESULT_GONE, f"job {job_id!r}: its board is closed")
        discs = via_discs(b, vias, limits, layer) if kind == "current" else []
        m = merge_maps([x for x in maps if x.layer == layer], discs)
        if m is None:
            raise RpcError(SETUP_ERROR, f"no copper of this result on {layer}")
        ny, nx = m.values.shape
        return {"kind": kind, "layer": layer, "x0_mm": m.x0 * MM, "y0_mm": m.y0 * MM, "h_mm": m.h * MM, "nx": nx, "ny": ny,
                "values": _b64(m.values), "max": float(np.nanmax(m.values))}

    def _tree_rail(self, b: Board, spec: RailSpec, dc: DcResult, ret: ReturnResult) -> _DcJob:
        notes, ret_notes = [], []
        limits = _limits(b, dc.solution.vias, notes)
        ret_limits = _limits(b, ret.dc.solution.vias, ret_notes, f"{ret.net} return: ")
        try:
            findings = [_with_items(b, f) for f in dc_findings(b, spec, dc, ret)]
        except Exception as e:
            findings = []
            notes.append(_findings_unavailable(e))
        mode, totals = budget_mode(spec), load_totals(spec, dc, ret)
        return _DcJob(dc, findings, limits, notes, ret, None, ret_limits, ret_notes, mode, totals,
                      budget_passed(dc, mode, totals), _rail_notes(b, spec, dc.tree.nets), spec,
                      _peaks(b, dc, limits, ret, ret_limits))

    def _keep_latest_tree(self, board_id: str, job_id: str) -> None:
        """Drop the finished tree runs of this board, and of closed boards, before `job_id`, with their rails."""
        with self.jobs_lock:
            earlier = list(self.tree_jobs)[:list(self.tree_jobs).index(job_id)] if job_id in self.tree_jobs else []
            old = [j for j in earlier if self.tree_jobs[j].done()
                   and (self.tree_board[j] == board_id or self.tree_board[j] not in self.boards)]
            for j in old:
                del self.tree_jobs[j], self.tree_board[j]
                self.gone[j] = ""
                for d in [d for d, t in self.tree_of.items() if t == j]:
                    del self.tree_of[d]
                    self._drop_job(d)

    def m_tree_result(self, params: dict) -> dict:
        job_id = _need(params, "job_id")
        with self.jobs_lock:
            fut = self.tree_jobs.get(job_id)
            gone = job_id in self.gone
        if fut is None:
            if gone:
                raise RpcError(RESULT_GONE, f"job {job_id!r}: result no longer available; run again")
            raise RpcError(INVALID_PARAMS, f"unknown job_id {job_id!r}")
        job: _TreeJob = fut.result()
        return {**job.wire, "dc_job_ids": job.rails}

    def m_fix_start(self, params: dict) -> dict:
        """Work out what to change where a finished DC job or tree run is over a current limit, and solve each change."""
        job_id = _need(params, "job_id")
        with self.jobs_lock:
            tree_fut, board_id = self.tree_jobs.get(job_id), self.tree_board.get(job_id)
            if job_id in self.tree_of:
                raise RpcError(INVALID_PARAMS, f"job {job_id!r} is one rail of a power tree: give the tree's job")
        if tree_fut is None:
            fut, (board_id, settings) = self._kept_job(job_id)
            job = fut.result()
            self._used(job_id)
        else:
            job = tree_fut.result()
        with self.boards_lock:
            b = self.boards.get(board_id)
        if b is None:
            raise RpcError(RESULT_GONE, f"job {job_id!r}: its board is closed")
        fix_id = uuid.uuid4().hex[:12]

        def tell(step, steps, text):
            self.notify("fix.progress", {"job_id": fix_id, "step": step, "steps": steps, "text": text})

        def work() -> dict:
            if tree_fut is not None:
                solved, ground, measure = job.solved, job.ground, lambda other: _tree_measure(other, job.again(other))
                before = {(net, x["ref"]): x["total_v"] for net, r in job.wire["rails"].items() for x in r["loads"]}
                budget = {net: r["budget_v"] for net, r in job.wire["rails"].items()}
            else:
                spec = rail_spec_from_dict(settings, 1)
                solved, ground, budget = _rail_solved(b, spec, job), spec.ref_net, {spec.net: job.dc.budget_v}
                measure = lambda other: _rail_measure(other, spec, job, solved)  # noqa: E731
                before = {(spec.net, ref): v for ref, v in _rail_totals(job, {s.net: s.sol for s in solved}, spec).items()}
            fixes, left = suggest(b, solved, ground, tell)
            fit = together(fixes)
            out = {"fixes": [_fix_dict(b, f, k) for k, f in enumerate(fixes, start=1)], "left_out": left, "together": None}
            if fit:
                tell(len(fixes) + 1, len(fixes) + 1, "all of them together")
                after, over = measure(with_fixes(b, fit))
                out["together"] = {
                    "over_before": sum(count_over(b, s.sol) for s in solved), "over_after": over,
                    "loads": [{"net": n, "ref": ref, "before_v": v, "after_v": after[n, ref], "budget_v": budget[n]}
                              for (n, ref), v in before.items() if (n, ref) in after]}
            return out

        return self._keep_fix(fix_id, work)

    def m_cap_start(self, params: dict) -> dict:
        """The loops of the capacitors of a kept PDN job, and what moving or mounting them better does, each solved."""
        job_id, job = self._pdn_kept(params)
        if job.result.model != "2d":
            raise RpcError(SETUP_ERROR, "capacitor help needs the plane model: this result is the legacy model's")
        with self.boards_lock:
            b = self.boards.get(job.board_id)
        if b is None:
            raise RpcError(RESULT_GONE, f"job {job_id!r}: its board is closed")
        self._plane_curve(job_id, job)
        cap_id = uuid.uuid4().hex[:12]

        def tell(step, steps, text):
            self.notify("fix.progress", {"job_id": cap_id, "step": step, "steps": steps, "text": text})

        def work() -> dict:
            fixes, all_, why = capfix.suggest(b, job.spec, job.result, lambda x: run_pdn_rail(x, job.spec), tell)
            return {"load": job.spec.port_ref, "worst_ohm": capfix.worst_z(job.result), "target_ohm": job.result.z_target,
                    "caps": [_loop_dict(x, why.get(x.ref)) for x in capfix.loops(b, job.spec, job.result)],
                    "fixes": [_cap_dict(f, k) for k, f in enumerate(fixes, start=1)],
                    "together": all_ and {"before_ohm": all_[0], "after_ohm": all_[1]}}
        return self._keep_fix(cap_id, work)

    def m_cap_result(self, params: dict) -> dict:
        return self.m_fix_result(params)

    def _keep_fix(self, job_id: str, work: Callable[[], dict]) -> dict:
        with self.jobs_lock:
            self.fix_jobs[job_id] = self.job_pool.submit(work)
            for old in [j for j, f in self.fix_jobs.items() if f.done()][:max(0, len(self.fix_jobs) - KEEP_FIXES)]:
                del self.fix_jobs[old]
                self.gone[old] = ""
        return {"job_id": job_id}

    def m_fix_result(self, params: dict) -> dict:
        job_id = _need(params, "job_id")
        with self.jobs_lock:
            fut, gone = self.fix_jobs.get(job_id), job_id in self.gone
        if fut is None:
            raise RpcError(RESULT_GONE, f"job {job_id!r}: result no longer available; run again") if gone \
                else RpcError(INVALID_PARAMS, f"unknown job_id {job_id!r}")
        return fut.result()

    # ---- signal integrity --------------------------------------------------------------------------------------------
    def _classes(self, b: Board, params: dict) -> dict[str, str]:
        """The net classes given (a running KiCad's), else those of the KiCad project next to the board."""
        return _netclasses(params) or net_classes(b.source_path, b.nets)

    def m_si_suggest(self, params: dict) -> dict:
        """What the board's names say about its signals (si.suggest.suggest_si); nothing is confirmed."""
        b = self.board(params)
        return suggest_si(b, params.get("overrides") or {}, self._classes(b, params))

    def m_si_run(self, params: dict) -> dict:
        """Calculate and judge the project's signals; what is wrong with the set-up comes back on this call."""
        b = self.board(params)
        spec = parse_si(_need(params, "si", dict))
        check_si(b, spec)
        overrides, classes = params.get("overrides") or {}, self._classes(b, params)
        job_id, board_id = uuid.uuid4().hex[:12], params["board_id"]
        job = _SiJob(board_id, threading.Event(), (spec.calculation(), overrides, classes))
        with self.jobs_lock:
            same = next((j for j in reversed(self.si_jobs.values()) if j.board_id == board_id and j.inputs == job.inputs
                         and j.future.done() and not j.future.cancelled() and j.future.exception() is None), None)

        def progress(p: dict) -> None:
            if job.cancel.is_set():
                raise RpcError(SI_CANCELLED, "cancelled")
            self.notify("si.progress", {"job_id": job_id, **p})

        def work() -> tuple:
            progress({"step": "copper", "done": 0, "total": 1})
            res = replace(same.future.result()[1], spec=spec) if same else run_si(b, spec, overrides, classes, progress)
            return b, res, judge(b, res)

        with self.jobs_lock:
            self.si_jobs[job_id] = job
            job.future = self.job_pool.submit(work)
        job.future.add_done_callback(lambda _: self._keep_latest_si(job_id))
        return {"job_id": job_id}

    def m_si_trace(self, params: dict) -> dict:
        """Calculate the signal of one net, as clicked in KiCad. It replaces the one before, which is stopped if it still runs."""
        b, net, item = self.board(params), _need(params, "net"), params.get("item") or ""
        overrides, classes = params.get("overrides") or {}, self._classes(b, params)
        q = question(b, net, parse_si(params["si"]) if params.get("si") else None, overrides, classes)
        job_id, board_id = uuid.uuid4().hex[:12], params["board_id"]
        job = _SiJob(board_id, threading.Event(), (q, overrides, classes))

        def progress(p: dict) -> None:
            if job.cancel.is_set():
                raise RpcError(SI_CANCELLED, "cancelled")
            self.notify("si.progress", {"job_id": job_id, **p})

        def copper(refs: list[str]) -> tuple:
            key = (board_id, tuple(refs), q.spec.etch_um, q.spec.mask_eps_r)
            kept = self.si_copper
            if kept is None or kept[0] != key:
                kept = key, read_copper(b, refs, q.spec)
                with self.boards_lock:
                    if board_id in self.boards:
                        self.si_copper = kept
            return kept[1]

        def work() -> dict:
            progress({"step": "copper", "done": 0, "total": 1})
            kept = []
            res = run_si(b, q.spec, overrides, classes, progress, lambda refs: kept.append(copper(refs)) or kept[0])
            d, findings = answer(b, q, res, item)
            with self.boards_lock:
                if board_id in self.boards:
                    job.solved = (b, res, q.target.members()[0], kept[0], d["skew_ps"] and d["skew_ps"] * 1e-12)
            return {**d, "findings": [_add_items(b, f.to_dict()) for f in findings]}

        with self.jobs_lock:
            if self.trace_job:
                self.trace_job[1].cancel.set()
                self.gone[self.trace_job[0]] = ""
            self.trace_job = job_id, job
            job.future = self.job_pool.submit(work)
        return {"job_id": job_id}

    def m_si_trace_result(self, params: dict) -> dict:
        return self._trace_job(params).future.result()

    def m_si_crosstalk(self, params: dict) -> dict:
        """What the neighbours of the clicked trace couple into it. rise_ps, when known, is the neighbours' rise time."""
        job, rise = self._trace_job(params), _positive(params, "rise_ps")
        job.future.result()

        def progress(p: dict) -> None:
            if job.cancel.is_set():
                raise RpcError(SI_CANCELLED, "another trace was asked for")
            self.notify("si.progress", {"job_id": params["job_id"], **p})

        b, res, nets, copper, _ = self._solved(job)
        with self.jobs_lock:
            if job.crosstalk is None:
                job.crosstalk = self.job_pool.submit(crosstalk, b, res, nets, *copper, progress)
        return crosstalk_dict(job.crosstalk.result(), rise and rise * 1e-12)

    def m_si_emission(self, params: dict) -> dict:
        """What the clicked trace radiates by itself: its loop, and with the signal's three values an estimate of the field."""
        job = self._trace_job(params)
        given = [_positive(params, k) for k in ("swing_v", "rise_ps", "freq_mhz")]
        job.future.result()
        if job.antenna is None:
            b, res, nets, copper, skew = self._solved(job)
            job.antenna = antenna(b, res, nets, copper[0], skew)
        a = job.antenna
        return emission_dict(a, emission(a, given[0], given[1] * 1e-12, given[2] * 1e6) if all(given) else None)

    @staticmethod
    def _solved(job: _SiJob) -> tuple:
        if (kept := job.solved) is None:
            raise RpcError(RESULT_GONE, "the board of this trace is closed: calculate the trace again")
        return kept

    def _trace_job(self, params: dict) -> _SiJob:
        job_id = _need(params, "job_id")
        with self.jobs_lock:
            kept, gone = self.trace_job, job_id in self.gone
        if kept is None or kept[0] != job_id:
            raise RpcError(SI_CANCELLED, "another trace was asked for") if gone \
                else RpcError(INVALID_PARAMS, f"unknown job_id {job_id!r}")
        return kept[1]

    def _keep_latest_si(self, job_id: str) -> None:
        """After a run that worked: drop the finished runs of this board, and of closed boards, before it."""
        with self.jobs_lock:
            new = self.si_jobs.get(job_id)
            if new is not None and (new.future.cancelled() or new.future.exception() is not None):
                return  # a cancelled or failed run leaves the result before it in place
            ids = list(self.si_jobs)
            mine = self.si_jobs[job_id].board_id if job_id in self.si_jobs else None
            for j in ids[:ids.index(job_id)] if mine is not None else []:
                x = self.si_jobs[j]
                if x.future.done() and (x.board_id == mine or x.board_id not in self.boards):
                    del self.si_jobs[j]
                    self.gone[j] = ""

    def _si_job(self, params: dict) -> _SiJob:
        job_id = _need(params, "job_id")
        with self.jobs_lock:
            job, gone = self.si_jobs.get(job_id), job_id in self.gone
        if job is None:
            if gone:
                raise RpcError(RESULT_GONE, f"job {job_id!r}: result no longer available; run again")
            raise RpcError(INVALID_PARAMS, f"unknown job_id {job_id!r}")
        return job

    def m_si_cancel(self, params: dict) -> dict:
        job = self._si_job(params)
        running = not job.future.done()
        job.cancel.set()
        return {"cancelled": running}

    def m_si_result(self, params: dict) -> dict:
        b, res, v = self._si_job(params).future.result()
        d = si_dict(b, res, v)
        for f in d["findings"]:
            _add_items(b, f)
        return d

    def m_si_report(self, params: dict) -> dict:
        """Write the sign-off page of a kept run and, next to it, its cross-sections and paths (signals.json) when asked."""
        path = Path(_need(params, "path"))
        b, res, v = self._si_job(params).future.result()
        name = params.get("project_name")
        name = name if isinstance(name, str) and name else Path(b.source_path).stem
        tmp = path.with_name(path.name + ".tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(render_si_report(b, name, res, v, now()), encoding="utf-8")
            os.replace(tmp, path)
            data = str(save_signals(path.with_suffix(".signals.json"), b, res, v)) if params.get("data") is True else None
        except OSError as e:
            raise RpcError(FILE_ERROR, f"cannot write '{path}': {e.strerror or e}") from e
        finally:
            tmp.unlink(missing_ok=True)
        return {"path": str(path), "verdict": overall(v)[0], "data": data}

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
                "band_v": [_finite(x) for x in r.band], "budget_v": r.budget_v, "passed": job.passed, "load_drops": s.load_drops,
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
                "load_total_v": job.load_total_v,
                "current_layers": job.peaks,
                **({"tree": outcome_dict(r.tree)} if r.tree is not None else {})}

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
                if job.dc.tree is not None:
                    skipped.append({"rail": meta[1].get("net", job_id), "reason": "solved in the power tree: its ground "
                                    "already carries the current of every rail"})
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
        return self._pdn_job_of(board_id, b, spec, run_pdn_rail(b, spec, progress))

    @staticmethod
    def _pdn_job_of(board_id: str, b: Board, spec: RailSpec, r: PdnResult) -> _PdnJob:
        """The _PdnJob of a finished PDN run r: its findings (none, and a note saying why, when they fail: the sweep
        is kept) and its wire form."""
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
        """The kept PDN job's result; with fw_job_id, the result with that full-wave check applied (spec §7.3:
        _with_fullwave)."""
        job_id, job = self._pdn_kept(params)
        fw_job_id = _fw_job_param(params)
        return job.wire if fw_job_id is None else self._with_fullwave(job_id, job, fw_job_id).wire

    def m_pdn_run(self, params: dict) -> dict:
        """pdn.start + pdn.result in one call (the same run and result), its job not kept: it evicts no kept job."""
        b = self.board(params)
        spec = self.spec(b, params)
        return self._pdn_job(params["board_id"], b, spec).wire

    def _plane_curve(self, job_id: str, job: _PdnJob):
        """The plane-model curve of a kept job (pdn.plane.run.curve_for: Z_board at its ports from the cache, no plane
        solve): -32602 for a legacy-model result, 1004 when its plane model is no longer cached."""
        if job.result.model != "2d":
            raise RpcError(INVALID_PARAMS, f"job {job_id!r} has no port matrix: its result is the legacy model's: "
                                           f"{LEGACY_WHY}")
        curve = curve_for(job.result, job.spec.port_ref)
        if curve is None:
            raise RpcError(RESULT_GONE, f"job {job_id!r}: its plane model is no longer cached (other rails or boards "
                                        "were solved since, or a later run of the rail changed it); run again")
        return curve

    def m_pdn_effectiveness(self, params: dict) -> dict:
        """The job's decap effectiveness rows with the share at another cursor frequency f_hz: Z_board from the run's
        cached plane model, no plane solve; dz_removed_ohm (the change of the band's worst |Z|, independent of the
        cursor) is the run's own. An f_hz above the 2D sweep's top (the cursor on an applied full check's longer
        sweep) gives the rows at the top, with a note; below its start it is refused (-32602). On a run swept with
        direct solves Z_board is at hand only where the run evaluated and kept it: the rows are at the nearest such
        frequency (the note says which and how far it is), and without Z_board at 1 MHz (past the memo's limit,
        _held) there are none (-32602, saying why)."""
        f = _need(params, "f_hz", (int, float))
        if isinstance(f, bool) or not (math.isfinite(f) and f > 0):
            raise RpcError(INVALID_PARAMS, "parameter 'f_hz' must be a frequency > 0")
        job_id, job = self._pdn_kept(params)
        r = job.result
        if r.model == "2d" and not r.f[0] <= f:
            raise RpcError(INVALID_PARAMS, f"parameter 'f_hz' must not lie below the run's sweep, which starts at "
                                           f"{r.f[0]:g} Hz (above its top, the rows are at the top)")
        curve = self._plane_curve(job_id, job)
        held = curve.at_hand(r.f)
        f_at, notes = float(f), []
        if f_at > r.f[-1]:  # e.g. the cursor on an applied full check's sweep, which runs past the 2D one
            f_at = float(r.f[-1])
            notes.append(f"the run's 2D sweep ends below the {float(f):.6g} Hz asked for: the rows are at its top, "
                         f"{f_at:.6g} Hz")
        if not curve.at_hand(np.array([f_at]))[0]:  # grid_only: Z_board only where the sweep evaluated and kept it
            grid = r.f[held]
            ask, f_at = f_at, float(grid[np.argmin(np.abs(np.log(grid / f_at)))])
            off = f_at / ask - 1
            kept = "" if held.all() else f" and kept ({int(held.sum())} of its {len(r.f)}: {_memo_limit()})"
            notes.append(f"the run's plane model was swept with direct solves, which give Z_board only at the "
                         f"frequencies the run evaluated{kept}: the rows are at {f_at:.6g} Hz, the nearest of them to "
                         f"the {ask:.6g} Hz asked for ({abs(off) * 100:.2g} % {'above' if off > 0 else 'below'} it; "
                         "no plane solve)")
        note = "; ".join(notes) or None
        if not curve.at_hand(np.array([F_LEFF]))[0]:
            raise RpcError(INVALID_PARAMS, f"job {job_id!r}: its Z_board was swept with direct solves and "
                                           f"{_held(r, held)}, not at {F_LEFF / 1e6:g} MHz (l_eff_h), where the rows "
                                           "need it: that would be a plane solve. Running it again does not help: it "
                                           "keeps the same frequencies")
        f3 = np.unique([F_LEFF, f_at])
        with capped():
            zb = curve.zb(f3, 1.0)
        rows = effectiveness(zb, z_elements(f3, curve.ports, curve.decaps, curve.vrm), f3, curve.load, curve.ports,
                             f_at, None)
        own = {e["ref"]: e["dz_removed_ohm"] for e in r.effectiveness}
        rows = [dict(e, dz_removed_ohm=own.get(e["ref"])) for e in rows]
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
        diff = sorted(k for k in {*settings, *job.settings} if settings.get(k) != job.settings.get(k))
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
        fw_job_id = _fw_job_param(params)
        fut, (job_board, job_settings) = self._kept_job(job_id)
        mine = spec.settings()
        if job_board != params["board_id"]:
            raise RpcError(INVALID_PARAMS, f"dc_job_id {job_id!r} was solved on board {job_board!r}, not {params['board_id']!r}")
        diff = sorted(k for k in {*mine, *job_settings} if mine.get(k) != job_settings.get(k))
        if diff:
            raise RpcError(INVALID_PARAMS, f"dc_job_id {job_id!r} was solved for a different rail: "
                                           f"{', '.join(diff)} differ; pass the rail that produced the job")
        job: _DcJob = fut.result()
        dc, ret = job.dc, {"ret": job.ret, "return_error": job.return_error}
        solved = job.spec or spec  # the PDN run below is the project's rail either way
        self._used(job_id)
        if pdn_job_id is None:
            pj = self._pdn_job(params["board_id"], b, spec)  # as pdn.run solves it, not kept as a job
        else:
            pj = self._pdn_of_rail(pdn_job_id, params["board_id"], mine)
        pdn = pj.result if fw_job_id is None else self._with_fullwave(pdn_job_id, pj, fw_job_id).result
        name = params.get("project_name")
        name = name if isinstance(name, str) and name else Path(b.source_path).stem
        overrides = params.get("overrides") or {}
        if not isinstance(overrides, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in overrides.items()):
            raise RpcError(INVALID_PARAMS, "parameter 'overrides' must map net names to class names")
        html = render_report(b, name, solved, dc, pdn, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), overrides,
                             **ret)
        findings, _, word, _ = assess(b, solved, dc, pdn, overrides, **ret)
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
        scene = view3d.build_scene(b, job.spec if job_id is not None and job.spec else spec, dc, ret, mounts, region)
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

    # ---- the full-wave check (pdn.fullwave.*, spec §6.7, §7.3; docs/rpc.md) ------------------------------------
    def _openems(self) -> OpenEms:
        """The openEMS this engine checks with: the one pdn.fullwave.locate was given a path to, else the first that
        locate_openems finds; FULLWAVE_ERROR when there is none."""
        exe = (locate_openems(self.fw_path) if self.fw_path else None) or locate_openems()
        if exe is None:
            raise RpcError(FULLWAVE_ERROR, "openEMS not found: give its path with pdn.fullwave.locate (or set "
                                           "EMSOLVER_OPENEMS); tools/openems/README.md says how to build it")
        return exe

    def m_pdn_fullwave_locate(self, params: dict) -> dict:
        """Find openEMS (locate_openems: the path given, else EMSOLVER_OPENEMS, the remembered setting, the built-in one,
        PATH); a path given is the one this engine checks with from then on, and with remember the path found is stored
        in the settings. reset drops both, which goes back to the built-in one."""
        path = params.get("path")
        reset = params.get("reset", False)
        if not isinstance(reset, bool) or (reset and (path is not None or params.get("remember"))):
            raise RpcError(INVALID_PARAMS, "parameter 'reset' must be true or false, and comes without 'path' or 'remember'")
        if path is not None and (not isinstance(path, str) or not path):
            raise RpcError(INVALID_PARAMS, "parameter 'path' must be a non-empty string")
        remember = params.get("remember", False)
        if not isinstance(remember, bool):
            raise RpcError(INVALID_PARAMS, "parameter 'remember' must be true or false")
        if reset:
            try:
                remember_openems(None)
            except OSError as e:
                raise RpcError(FILE_ERROR, f"cannot store the openEMS path in the settings: {e.strerror or e}") from e
            with self.jobs_lock:
                self.fw_path = self.fw_seen = None
        if path is not None:
            exe = locate_openems(path)
        else:
            exe = (locate_openems(self.fw_path) if self.fw_path else None) or locate_openems()
        ours = bundled_path()
        available = ours is not None and ours.is_file()
        if exe is None:
            return {"found": False, "path": None, "version": None, "builtin": False, "builtin_available": available}
        if path is not None:
            with self.jobs_lock:
                self.fw_path = str(exe.path)
                self.fw_seen = None  # _fw_version: the openEMS this engine checks with may be another now
        if remember:
            try:
                remember_openems(exe.path)
            except OSError as e:
                raise RpcError(FILE_ERROR, f"cannot store the openEMS path in the settings: {e.strerror or e}") from e
        return {"found": True, "path": str(exe.path), "version": exe.version, "builtin": is_bundled(exe),
                "builtin_available": available}

    def _fw_board(self, job_id: str, job: _PdnJob) -> Board:
        """The open board of a kept PDN job the check is for: -32602 for a legacy-model result (the check compares
        with the 2D plane model) or a board closed since."""
        if job.result.model != "2d":
            raise RpcError(INVALID_PARAMS, f"job {job_id!r} is the legacy model's and the full-wave check compares "
                                           f"with the 2D plane model: {LEGACY_WHY}")
        b = self.boards.get(job.board_id)
        if b is None:
            raise RpcError(INVALID_PARAMS, f"the board of job {job_id!r} was closed: open it and run the rail again")
        return b

    @staticmethod
    def _fw_ports(board: Board, job: _PdnJob) -> list:
        """The 2D model's ports of the job's result (find_ports with its decaps, those the run kept, by name, each with
        the connection the run gave it: "path" for a port it reaches through traces or pours, which refuses the check,
        geometry._refusal): the full-wave model's, as the validation builds it (validation/test_fullwave_vs_2d.py)."""
        spec, r = job.spec, job.result
        cavities, _ = find_cavities(board, spec.net, spec.ref_net)
        kept = {p["name"]: p["connection"] for p in r.ports}
        return [replace(p, connection=kept[p.name])
                for p in find_ports(board, spec, cavities, [ref for d in r.decaps for ref in d.refs])[0]
                if p.name in kept]

    @staticmethod
    def _fw_setup(board: Board, job: _PdnJob, ports: list, preset: str, region, version: str) -> _FwSetup:
        """The check's model on `preset` (build_fw_model, build_mesh up to FW_F_TOP: FullwaveError when refused), its
        settings (default_r_t, f_lo FW_F_TOP / F_LO_RATIO, the ring-down stop) and run cache key."""
        spec = job.spec
        m = build_fw_model(board, spec, ports, region, preset=preset)
        mesh = build_mesh(m, FW_F_TOP)
        s = fw_runner.FwSettings(r_t=fw_runner.default_r_t(m), f_top=FW_F_TOP, f_lo=FW_F_TOP / F_LO_RATIO)
        names = [n for n, _, _ in m.ports]
        if spec.port_ref not in names:
            raise FullwaveError(f"{spec.port_ref}, the sign-off load, is not in the full-wave model (outside "
                                "region_mm?): nothing to excite")
        key = FwCache.key(m, mesh, s.r_t, s.f_top, f_lo=s.f_lo, end_db=s.end_db, debye=s.debye, version=version,
                          stop_db=s.stop_db)
        return _FwSetup(m, mesh, s, names, names.index(spec.port_ref), key)

    @staticmethod
    def _zb_2d(job: _PdnJob, names: list[str]) -> tuple[Callable[[np.ndarray], np.ndarray] | None, str | None]:
        """(the 2D Z_board at the full-wave ports `names` (their order) for the ring-down prediction: f -> (F, P, P),
        from the job's cached curve (curve_for), None) when there is one; else (None, why not): the curve no longer
        at hand, swept with direct solves (no new frequencies), or without a port. The estimate then takes each run's
        bound (runner.estimate_check) and says so (_bound_note)."""
        curve = curve_for(job.result, job.spec.port_ref)
        if curve is None:
            return None, ("the PDN job's 2D model is no longer at hand (evicted from the engine's plane model cache, "
                          "or changed since by another run): run the PDN analysis again for a prediction")
        if curve.grid_only:
            return None, "the PDN job's 2D model was swept with direct solves: it has no Z_board at new frequencies"
        have = [p.name for p in curve.ports]
        missing = [n for n in names if n not in have]
        if missing:
            return None, f"the PDN job's 2D model has no port at {', '.join(missing)}"
        idx = [have.index(n) for n in names]
        return (lambda f: curve.zb(np.asarray(f, dtype=np.float64), 1.0)[:, idx][:, :, idx]), None

    def _fw_refuse_if_running(self, what: str) -> None:
        with self.jobs_lock:
            active = self.fw_active
        if active is not None:
            raise RpcError(INVALID_PARAMS, f"a full-wave check is already running ({active}): {what}")

    def _fw_acquire(self, cancel: threading.Event, refuse: bool) -> None:
        """Take fw_lock (one user of openEMS at a time), waiting while another holds it; FullwaveError(CANCELLED)
        once `cancel` is set, and with `refuse` (an estimate) -32602 once a check is running."""
        while not self.fw_lock.acquire(timeout=0.05):
            if cancel.is_set():
                raise FullwaveError(fw_runner.CANCELLED)
            if refuse:
                self._fw_refuse_if_running("estimate when it has ended")
        if cancel.is_set():  # cancelled before it got the lock (close(), a check queued behind another)
            self.fw_lock.release()
            raise FullwaveError(fw_runner.CANCELLED)

    def m_pdn_fullwave_estimate(self, params: dict) -> dict:
        """The check's estimate per preset before it runs (spec §6.7; docs/rpc.md): runner.estimate_check of each
        preset's model (a row {preset, refused} when it is refused), runner.default_preset over them, the default's
        fields at the top level. It times openEMS on the board in this request (bounded by ESTIMATE_LIMIT_S, its
        openEMS killed then); -32602 while a check runs."""
        mode, limit, region = _fw_mode(params), _fw_limit(params), _region_m(params.get("region_mm"))
        job_id, job = self._pdn_kept(params)
        board = self._fw_board(job_id, job)
        exe = self._openems()
        self._fw_refuse_if_running("estimate when it has ended, or cancel it (pdn.fullwave.cancel)")
        cancel = threading.Event()
        timer = threading.Timer(ESTIMATE_LIMIT_S, cancel.set)
        timer.daemon = True
        with self.jobs_lock:
            if self.fw_closing:
                raise _shutting_down()
            self.fw_cancels.add(cancel)
        timer.start()
        rows, ests = [], {}
        waited = True  # still waiting for openEMS (fw_lock): the timer's message says so
        try:
            self._fw_acquire(cancel, refuse=True)
            waited = False
            try:
                ports = self._fw_ports(board, job)
                zbs: dict[tuple[str, ...], Any] = {}
                for preset in PRESET_NAMES:
                    try:
                        st = self._fw_setup(board, job, ports, preset, region, exe.version)
                    except FullwaveError as e:
                        rows.append({"preset": preset, "refused": str(e)})
                        ests[preset] = str(e)
                        continue
                    names = tuple(st.names)
                    if names not in zbs:
                        zbs[names] = self._zb_2d(job, st.names)
                    zb, no_zb = zbs[names]
                    e = fw_runner.estimate_check(exe, fw_runner.cores(), st.m, st.mesh, st.s, mode, load=st.load,
                                                 zb=zb, time_limit_s=limit - FINISH_S, cache=FwCache(),
                                                 cancel=cancel)
                    ests[preset] = e
                    rows.append(_estimate_row(e, None if no_zb is None else _bound_note(no_zb)))
            finally:
                self.fw_lock.release()
        except FullwaveError as e:
            if str(e) == fw_runner.CANCELLED and cancel.is_set():
                with self.jobs_lock:
                    closing = self.fw_closing
                if closing:
                    raise _shutting_down() from None
                if waited:
                    raise RpcError(FULLWAVE_ERROR, f"the estimate waited {ESTIMATE_LIMIT_S:g} s for openEMS, which "
                                                   "another estimate was using (a running check is refused at once): "
                                                   "stopped before timing openEMS itself; estimate again when that one "
                                                   "has ended") from None
                raise RpcError(FULLWAVE_ERROR, f"the estimate took longer than {ESTIMATE_LIMIT_S:g} s (timing "
                                               "openEMS and its set-ups): stopped, its openEMS killed") from None
            raise RpcError(*_classify_error(e)) from None
        finally:
            timer.cancel()
            with self.jobs_lock:
                self.fw_cancels.discard(cancel)
        default, why = fw_runner.default_preset(ests)
        bounded = [r["preset"] for r in rows if r.get("note")]
        if bounded:  # the steps of these presets are bounds, not predictions: the why says so with its rows
            why = f"{why}; {', '.join(bounded)}: {next(r['note'] for r in rows if r.get('note'))}"
        with self.jobs_lock:
            self.fw_defaults[(job_id, mode, region, limit)] = (default, why)
            self.fw_defaults.move_to_end((job_id, mode, region, limit))
            while len(self.fw_defaults) > KEEP_DEFAULTS:
                self.fw_defaults.popitem(last=False)
        top = next((r for r in rows if r["preset"] == default), None)
        return {"job_id": job_id, "mode": mode, "time_limit_s": limit, "f_top_hz": _fw_band_top(job.spec),
                "default": default, "why": why,
                "presets": rows, **{k: None if top is None else top[k]
                                    for k in ("cells", "steps", "runs", "seconds", "f_lo_hz", "cached_runs")}}

    def m_pdn_fullwave_run(self, params: dict) -> dict:
        """Start a full-wave check of a kept PDN job's rail (docs/rpc.md): its preset (else the default of an
        estimate of the same check; -32602 when that is none), checked here; one check at a time per engine. Its time
        limit runs from this call (docs/rpc.md): a wait for its PDN job or for openEMS (an estimate using it) counts."""
        started = fw_runner._clock()
        mode, limit, region = _fw_mode(params), _fw_limit(params), _region_m(params.get("region_mm"))
        preset = params.get("preset")
        if preset is not None and preset not in PRESET_NAMES:
            raise RpcError(INVALID_PARAMS, f"parameter 'preset' must be one of {', '.join(PRESET_NAMES)}")
        job_id, job = self._pdn_kept(params)
        board = self._fw_board(job_id, job)
        exe = self._openems()
        if preset is None:
            with self.jobs_lock:
                got = self.fw_defaults.get((job_id, mode, region, limit))
            if got is None:
                raise RpcError(INVALID_PARAMS, "pass 'preset' (fast, standard or fine), or call pdn.fullwave.estimate "
                                               "with the same job_id, mode, region_mm and time_limit_s first: its "
                                               "default is then run")
            if got[0] is None:
                raise RpcError(INVALID_PARAMS, f"pass 'preset' to run one anyway: {got[1]}")
            preset = got[0]
        fw_job_id = uuid.uuid4().hex[:12]
        fj = _FwJob(fw_job_id, job_id, job.board_id, job.spec, mode, preset, region, limit, threading.Event(), started)
        with self.jobs_lock:
            if self.fw_closing:
                raise _shutting_down()
            if self.fw_active is not None:
                raise RpcError(INVALID_PARAMS, f"a full-wave check is already running ({self.fw_active}): cancel it "
                                               "(pdn.fullwave.cancel) or wait for its result")
            self.fw_active = fw_job_id
            self.fw_jobs[fw_job_id] = fj
            self.fw_cancels.add(fj.cancel)
        try:
            fj.future = self.fw_pool.submit(self._fw_check, fj, exe, board, job)
        except RuntimeError:  # the engine is shutting down: nothing of the check is left behind
            with self.jobs_lock:
                self.fw_active = None
                del self.fw_jobs[fw_job_id]
                self.fw_cancels.discard(fj.cancel)
            raise _shutting_down() from None
        fj.future.add_done_callback(lambda _: self._fw_used(fw_job_id))
        return {"fw_job_id": fw_job_id}

    def _fw_progress(self, fj: _FwJob, **kw) -> None:
        """A pdn.fullwave.progress notification of the check (docs/rpc.md: every field, null where unknown)."""
        if fj.cancel.is_set():
            return
        self.notify("pdn.fullwave.progress", {"fw_job_id": fj.fw_job_id, "preset": fj.preset, "phase": kw["phase"],
                                              "run": kw.get("run"), "runs": kw.get("runs"),
                                              "excite": kw.get("excite"), "step": kw.get("step"),
                                              "steps": kw.get("steps"), "eta_s": _finite_or_none(kw.get("eta_s")),
                                              "cached": bool(kw.get("cached", False))})

    def _fw_check(self, fj: _FwJob, exe: OpenEms, board: Board, job: _PdnJob) -> None:
        """The check (pdn.fullwave.run's job): its model, its estimate (the expected steps and speed for the ETA;
        openEMS's speed and time step usually cached by the estimate before), the runs within the time limit less
        FINISH_S, counted from pdn.fullwave.run (fj.started: the wait for openEMS counts), then the FwResult, applied
        to its PDN job (run_pdn_rail with fullwave=: compared, a full check signing off) and its wire form; done in
        _fw_checked. Cancelled: FullwaveError(CANCELLED). Its PDN job's plane model is kept cached until it ends
        (plane_run.pinned: other PDN runs meanwhile do not evict it), so the finishing evaluates that model, no
        re-mesh: FINISH_S is a reserve it fits, not a stop. A model evicted before the check started is built again
        at its start (_fw_checked), in the runs' time."""
        try:
            with plane_run.pinned(job.result.z_board_key):
                self._fw_checked(fj, exe, board, job)
        finally:
            with self.jobs_lock:
                fj.done = True
                if self.fw_active == fj.fw_job_id:
                    self.fw_active = None
                self.fw_cancels.discard(fj.cancel)

    def _fw_checked(self, fj: _FwJob, exe: OpenEms, board: Board, job: _PdnJob) -> None:
        """_fw_check's work, its PDN job's plane model pinned: that model built again first when it is no longer
        cached (evicted before the check started, e.g. by plane maps of other rails; the PDN job's own run, so the
        finishing does not build it), then the estimate, the runs, the FwResult applied and the wire form."""
        self._fw_progress(fj, phase="estimate")
        if not fj.cancel.is_set() and not plane_run.cached(job.result.z_board_key):
            run_pdn_rail(board, job.spec, lambda _: self._fw_rebuilding(fj))  # in the runs' time, not FINISH_S
        self._fw_acquire(fj.cancel, refuse=False)
        try:
            started = fj.started
            limit = fj.time_limit_s - FINISH_S
            st = self._fw_setup(board, job, self._fw_ports(board, job), fj.preset, fj.region, exe.version)
            excite = [st.load] if fj.mode == "quick" else list(range(len(st.names)))
            cache = FwCache()
            threads = fw_runner.cores()
            est = fw_runner.estimate_check(exe, threads, st.m, st.mesh, st.s, fj.mode, load=st.load,
                                           zb=self._zb_2d(job, st.names)[0], time_limit_s=limit, cache=cache,
                                           started=started, cancel=fj.cancel)
            top = _fw_band_top(job.spec)
            if est.capped and est.f_lo >= top:  # the whole limit spent for an empty band (or half a pulse): not started
                raise FullwaveError(f"the time limit of {fj.time_limit_s / 60:.4g} min is too short for this check on "
                                    f"the {fj.preset} mesh: it would be stopped with nothing to compare below "
                                    f"{top / 1e6:.4g} MHz; it needs about {_limit_needed(est) / 60:.0f} min, or a "
                                    "coarser mesh")
            left = max(0.0, limit - (fw_runner._clock() - started))
            self._fw_progress(fj, phase="estimate", run=0, runs=len(excite), steps=est.steps,
                              eta_s=min(est.seconds, left))

            def progress(ev: dict) -> None:
                phase = "run" if ev.get("cached") else ev.get("phase", "run")
                self._fw_progress(fj, **{**ev, "phase": phase})

            runs = fw_runner.run_excitations(exe, st.m, st.mesh, st.s, excite, cache=cache, threads=threads,
                                             progress=progress, cancel=fj.cancel, time_limit_s=limit,
                                             started=started, estimate=est)
        finally:
            self.fw_lock.release()
        self._fw_progress(fj, phase="compare", run=len(excite), runs=len(excite))
        f_lo = max(r.f_lo for r in runs)
        grid = np.geomspace(min(f_lo, FW_F_TOP / 1.01), FW_F_TOP, 201)
        fw = fw_result(runs, key=st.key, mode=fj.mode, f=grid, r_t=st.s.r_t, f_top=st.s.f_top,
                       strap_l=st.m.strap_l, preset=fj.preset, cells=st.mesh.cells, notes=st.m.notes)
        pj = self._apply_fullwave(job.board_id, board, job.spec, fw, fj.fw_job_id)
        with self.jobs_lock:
            if fj.cancel.is_set():  # cancelled while it compared: a cancel is never a result
                raise FullwaveError(fw_runner.CANCELLED)
            fj.fw, fj.key, fj.version = fw, st.key, exe.version
            fj.own = pj
            fj.wire = _fw_wire(fj, pj.result, fw_runner._clock() - fj.started)  # from the run call
            fj.done = True

    @staticmethod
    def _fw_rebuilding(fj: _FwJob) -> None:
        """The progress callback of a check's warm-up rebuild (_fw_checked): the plane build reports at each of its
        phases (mesh, modes, sweep, convergence), so a cancel, or the runs' share of the time limit (the limit less
        FINISH_S) used up, stops it at the next one (FullwaveError: CANCELLED, or one naming the limit) and nothing is
        cached half-built: the plane model is cached once built whole, its extra convergence refinement once built
        (a stop within it leaves it to the next run), and a convergence check under way is waited for (plane.run's
        module docstring, Progress). A phase itself (one meshing, one modal solve, one sweep) is not interrupted: it
        holds no cancel point (scipy's eigensolver and LU run to their end), so a cancel waits for the phase under
        way."""
        if fj.cancel.is_set():
            raise FullwaveError(fw_runner.CANCELLED)
        spent = fw_runner._clock() - fj.started
        if spent > fj.time_limit_s - FINISH_S:
            raise FullwaveError(f"the time limit of {fj.time_limit_s:.0f} s is used up building the PDN job's plane "
                                f"model again ({spent:.0f} s; it was no longer cached): no run is left time; raise "
                                "the limit, or run the PDN analysis again and then the check")

    def _apply_fullwave(self, board_id: str, b: Board, spec: RailSpec, fw: FwResult, fw_job_id: str) -> _PdnJob:
        """The rail's PDN run with the check applied (run_pdn_rail with fullwave=: spec §7.3), its findings and wire
        form (its fullwave block with the fw_job_id), as _pdn_job's."""
        pj = self._pdn_job_of(board_id, b, spec, run_pdn_rail(b, spec, fullwave=fw))
        if pj.wire["fullwave"] is not None:
            pj.wire["fullwave"]["fw_job_id"] = fw_job_id
        return pj

    def _fw_used(self, fw_job_id: str) -> None:
        """Mark a check as just finished or fetched and drop the least recently used finished ones beyond KEEP_FW."""
        with self.jobs_lock:
            if fw_job_id in self.fw_jobs:
                self.fw_jobs.move_to_end(fw_job_id)
            done = [j for j, x in self.fw_jobs.items() if x.future is not None and x.future.done()]
            for j in done[:max(0, len(done) - KEEP_FW)]:
                del self.fw_jobs[j]
                self.fw_gone.add(j)

    def _fw_job(self, fw_job_id: str) -> _FwJob:
        """A kept check: 1004 if it was evicted, -32602 if unknown."""
        with self.jobs_lock:
            fj = self.fw_jobs.get(fw_job_id)
            gone = fj is None and fw_job_id in self.fw_gone
        if gone:
            raise RpcError(RESULT_GONE, f"fw_job_id {fw_job_id!r}: result no longer available; run the check again")
        if fj is None:
            raise RpcError(INVALID_PARAMS, f"unknown fw_job_id {fw_job_id!r}")
        return fj

    def _fw_finished(self, fw_job_id: str) -> _FwJob:
        """A kept check, waited for (its error raised: FULLWAVE_ERROR, or FULLWAVE_CANCELLED "cancelled") and
        marked used."""
        fj = self._fw_job(fw_job_id)
        try:
            fj.future.result()
        except FullwaveError as e:
            raise RpcError(*_classify_error(e)) from None
        self._fw_used(fw_job_id)
        return fj

    def m_pdn_fullwave_cancel(self, params: dict) -> dict:
        """Cancel a check: {cancelled: true} when it was still running (its result is then the error "cancelled"),
        false when it had finished."""
        fj = self._fw_job(_need(params, "fw_job_id"))
        with self.jobs_lock:
            if fj.done or (fj.future is not None and fj.future.done()):
                return {"cancelled": False}
            fj.cancel.set()
        return {"cancelled": True}

    def m_pdn_fullwave_result(self, params: dict) -> dict:
        """A check's result (docs/rpc.md), waited for."""
        return self._fw_finished(_need(params, "fw_job_id")).wire

    def _fw_version(self, fj: _FwJob) -> str:
        """The openEMS version a check's currency is judged against: the openEMS this engine checks with now
        (_openems: pdn.fullwave.locate's); the check's own when none is found (nothing could run it again). The lookup
        starts openEMS (locate_openems's probe), so it is reused for FW_VERSION_TTL_S: a run of pdn.result or
        report.export calls (memo hits) starts nothing, and an upgrade is seen within that time."""
        now = time.monotonic()
        with self.jobs_lock:
            seen, path = self.fw_seen, self.fw_path
        if seen is None or now - seen[0] >= FW_VERSION_TTL_S:
            try:
                version = self._openems().version
            except RpcError:
                version = None
            seen = (now, version)
            with self.jobs_lock:
                if self.fw_path == path:  # not another openEMS given meanwhile (pdn.fullwave.locate)
                    self.fw_seen = seen
        return fj.version if seen[1] is None else seen[1]

    def _fw_current(self, fj: _FwJob, board: Board, job: _PdnJob, version: str) -> bool:
        """Whether the check is current for another PDN job (spec §7.3): its model rebuilt for that job's board and
        rail on the check's preset and region, with openEMS `version` (_fw_version), has the check's key (geometry,
        stackup, mesh, ports, R_t, openEMS); False when it cannot be built there."""
        try:
            st = self._fw_setup(board, job, self._fw_ports(board, job), fj.preset, fj.region, version)
        except FullwaveError:
            return False
        return st.key == fj.key

    def _with_fullwave(self, job_id: str | None, job: _PdnJob, fw_job_id: str) -> _PdnJob:
        """The PDN job's result with the check applied (pdn.result / report.export with fw_job_id; spec §7.3): the
        check's own PDN job its stored one; another of the same rail net, re-run with the check, stale (not used)
        unless it is current there (_fw_current). -32602 for a check of another net or a legacy-model job."""
        fj = self._fw_finished(fw_job_id)
        if (fj.spec.net, fj.spec.ref_net) != (job.spec.net, job.spec.ref_net):
            raise RpcError(INVALID_PARAMS, f"fw_job_id {fw_job_id!r} is a check of {fj.spec.net} over "
                                           f"{fj.spec.ref_net}, not of this rail ({job.spec.net} over "
                                           f"{job.spec.ref_net})")
        if job_id == fj.pdn_job_id and fj.own is not None:  # the check's own PDN job: what the check computed
            return fj.own
        version = self._fw_version(fj)
        memo = (job_id, version)  # another PDN job: its currency with the openEMS found now
        with self.jobs_lock:
            hit = fj.applied.get(memo) if job_id is not None else None
            if hit is not None:
                fj.applied.move_to_end(memo)
                return hit
        board = self._fw_board(job_id or "(pdn.run)", job)
        current = self._fw_current(fj, board, job, version)
        pj = self._apply_fullwave(job.board_id, board, job.spec, replace(fj.fw, stale=not current), fw_job_id)
        if job_id is not None:
            with self.jobs_lock:
                fj.applied[memo] = pj
                while len(fj.applied) > KEEP_APPLIED:
                    fj.applied.popitem(last=False)
        return pj


def _map(m: PlaneMap) -> dict:
    """One entry of pdn.planemap's maps (a cavity's map; the legacy model's one map)."""
    return {"cavity": m.cavity, "x0_mm": m.x0_mm, "y0_mm": m.y0_mm, "h_mm": m.h_mm, "nx": m.nx, "ny": m.ny,
            "z_ohm": _b64(m.z_ohm), "port_mm": list(m.port_mm), "z_port_ohm": m.z_port_ohm,
            "ports_mm": [{"name": name, "at_mm": [x, y]} for name, x, y in m.ports_mm]}


def _pdn_wire(b: Board, spec: RailSpec, r: PdnResult, findings: list[dict], notes: list[Note]) -> dict:
    """pdn.run's and pdn.result's result for r (docs/rpc.md): the fields of either model, then the plane model's (empty
    or null for the legacy model). share and z_elem are the result's model's: the plane model's elements and its own
    current shares (PdnResult.shares), or the legacy lumped network's. `hold` is report.pdn_hold_reasons of r on the
    board (the report's own reasons and words, ruling R10.3), each port's `relief` its pads in the relief form and, on
    a port in the plate-pad form only (as its PdnResult row), `plate_pads` those pads."""
    if r.model == "2d":
        share = r.shares
        z_elem = plane_element_impedances(r.f, r.decaps, r.vrm, r.cavities)
    else:
        share = current_shares(r.f, r.decaps, r.vrm, r.plane)
        z_elem = element_impedances(r.f, r.decaps, r.vrm, r.plane)
    q = r.quality
    return {"f": r.f.tolist(), "z": r.z.tolist(), "z_lo": r.z_lo.tolist(), "z_hi": r.z_hi.tolist(),
            "z_target": r.z_target, "f_max": r.f_max, "markers": r.markers, "unconfirmed": r.unconfirmed,
            "hold": pdn_hold_reasons(r, validation_status({}, {spec.net: r}, b.warnings), live=b.live),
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
                       "layer": p["layer"], "n_vias": p["n_vias"], "connection": p["connection"],
                       "relief": list(p.get("relief", ())), **{k: p[k] for k in PATH_FIELDS if k in p},
                       **({"plate_pads": list(p["plate_pads"])} if p.get("plate_pads") else {}),
                       **{k: p[k] for k in ("local_h", "local") if k in p}}
                      for p in r.ports],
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
            "fullwave": None if r.fullwave is None else _json_safe(dict(r.fullwave))}


def _shutting_down() -> RpcError:
    """The error of a check or estimate the engine does not start because it is closing (Server.close)."""
    return RpcError(FULLWAVE_CANCELLED, "cancelled: the engine is shutting down")


def _fw_job_param(params: dict) -> str | None:
    """pdn.result's and report.export's optional fw_job_id."""
    v = params.get("fw_job_id")
    if v is not None and not isinstance(v, str):
        raise RpcError(INVALID_PARAMS, "parameter 'fw_job_id' has the wrong type")
    return v


def _fw_mode(params: dict) -> str:
    mode = _need(params, "mode")
    if mode not in ("quick", "full"):
        raise RpcError(INVALID_PARAMS, "parameter 'mode' must be \"quick\" or \"full\"")
    return mode


def _fw_limit(params: dict) -> float:
    """The check's wall-clock time limit, s (runner.TIME_LIMIT_S unless given): a number of at least FINISH_S +
    FW_RUNS_MIN_S (-32602 naming that minimum below it)."""
    v = params.get("time_limit_s")
    if v is None:
        return fw_runner.TIME_LIMIT_S
    least = FINISH_S + FW_RUNS_MIN_S
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not (math.isfinite(v) and v > 0):
        raise RpcError(INVALID_PARAMS, f"parameter 'time_limit_s' must be a number of seconds, at least {least:g} s")
    if v < least:
        raise RpcError(INVALID_PARAMS, f"parameter 'time_limit_s' must be at least {least:g} s ({FINISH_S:g} s kept "
                                       f"for the comparison after the runs and {FW_RUNS_MIN_S:g} s for the runs, "
                                       f"which stop with a tail of {fw_runner.tail_s():g} s): {v:g} s is too short")
    return float(v)


def _finite_or_none(x) -> float | None:
    return None if x is None or not math.isfinite(x) else float(x)


def _json_safe(x):
    """x with every float that is not finite as None and numpy values as Python ones (the transport refuses NaN)."""
    if isinstance(x, dict):
        return {k: _json_safe(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_json_safe(v) for v in x]
    if isinstance(x, np.ndarray):
        return _json_safe(x.tolist())
    if isinstance(x, (bool, np.bool_)):
        return bool(x)
    if isinstance(x, (int, np.integer)):
        return int(x)
    if isinstance(x, (float, np.floating)):
        return float(x) if math.isfinite(x) else None
    return x


def _fw_band_top(spec: RailSpec) -> float:
    """The top of the band a check of this rail is compared in, Hz (compare.compare: min(f_top, BAND_FMAX f_max))."""
    return float(min(FW_F_TOP, BAND_FMAX * spec.fmax_hz))


def _limit_needed(e: fw_runner.CheckEstimate) -> float:
    """The time limit, s, in whole minutes, within which the estimated check runs to its end with its margin."""
    return 60.0 * math.ceil((e.runs_need_s + FINISH_S + LIMIT_SPARE_S) / 60.0)


def _estimate_row(e: fw_runner.CheckEstimate, note: str | None = None) -> dict:
    """pdn.fullwave.estimate's row of a preset (docs/rpc.md); f_lo_hz null when no frequency is reachable; note
    (null when none) what the row's numbers stand on when it is not the 2D model's prediction (_bound_note)."""
    return {"preset": e.preset, "validated": list(fullwave_validated(e.preset)), "cells": int(e.cells),
            "steps": int(e.steps), "runs": int(e.runs), "cached_runs": int(e.cached_runs), "seconds": float(e.seconds),
            "fits": bool(e.fits), "capped": bool(e.capped), "f_lo_hz": _finite_or_none(e.f_lo),
            "limit_s": _limit_needed(e), "note": note}


def _bound_note(why: str) -> str:
    """An estimate row's note when there is no 2D Z_board to predict the ring-down from (Server._zb_2d's why)."""
    return (f"no ring-down predicted ({why}): each run's steps are its bound, the most it may take, so seconds is an "
            "upper bound")


def _fw_wire(fj: _FwJob, r: PdnResult, seconds: float) -> dict:
    """pdn.fullwave.result's result (docs/rpc.md) from the check's PDN result r (run_pdn_rail with it applied)."""
    d, fw = r.fullwave, fj.fw
    n = len(r.f)
    return _json_safe({
        "fw_job_id": fj.fw_job_id, "job_id": fj.pdn_job_id, "mode": fj.mode, "preset": fj.preset,
        "time_limit_s": fj.time_limit_s, "capped": fw.capped, "rung_down": fw.rung_down, "f_lo_hz": fw.f_lo,
        "f_top_hz": fw.f_top, "ports": list(fw.names), "runs": fw.runs, "cells": fw.cells, "r_t": fw.r_t,
        "f": d["f_fw"] or [], "z_fw": d["z_fw"] or [], "comparison": d["comparison"],
        "signoff": {"f": r.f, "z": r.z, "z_lo": r.z_lo, "z_hi": r.z_hi,
                    "source": d["source"] if d["source"] is not None else ["2d"] * n},
        "validated": d["validated"], "used": d["used"], "notes": d["notes"], "seconds": seconds})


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


def _peaks(b: Board, dc: DcResult, limits, ret: ReturnResult | None, ret_limits) -> dict:
    """dc.result's current_layers: how close each layer of the rail, and of its return, comes to a current limit."""
    s = dc.solution
    out = {"rail": layer_peaks(b, current_maps(s), s.vias, limits)}
    if ret is not None:
        g = ret.dc.solution
        out["return"] = layer_peaks(b, current_maps(g), g.vias, ret_limits)
    return out


def _vias(vias, limits) -> list[dict]:
    return [{"name": v.name, "at_mm": [v.x * MM, v.y * MM], "net": v.net, "from_layer": v.from_layer,
             "to_layer": v.to_layer, "current_a": v.current, "connected": v.connected, "limit_a": lim, "uuid": v.uuid}
            for v, lim in zip(vias, limits)]


def _return(ret: ReturnResult, limits: list[float | None], notes: list[Note]) -> dict:
    """dc.result's "return" block: the return net's solve, via currents in the physical return direction."""
    r = ret.dc
    s = r.solution
    return {"net": ret.net, "source_ref": ret.source_ref, "converged": r.converged, "delta": _finite(r.delta), "h_mm": r.h_used * MM,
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


def _tree_solved(res) -> list[Solved]:
    return [Solved(n, res.solved[n], s, merge=True) for n, s in [*res.nets.items(), (res.tree.ground, res.ground)]]


def _tree_measure(b: Board, res) -> tuple[dict, int]:
    """({(net, load): total drop}, places over a current limit) of a tree run."""
    return ({(net, ref): x.total_v for net, (dc, _) in res.rails.items() for ref, x in dc.tree.loads.items()},
            sum(count_over(b, s.sol) for s in _tree_solved(res)))


def _rail_solved(b: Board, spec: RailSpec, job: _DcJob) -> list[Solved]:
    out = [Solved(spec.net, rail_of(spec), job.dc.solution)]
    back = return_rail(b, spec)[0] if job.ret else None
    return [*out, Solved(spec.ref_net, back, job.ret.dc.solution)] if back else out


def _rail_totals(job: _DcJob, sols: dict, spec: RailSpec) -> dict[str, float]:
    """Per load what counts against the budget: the drop, with the ground's rise when it is in the budget."""
    back = sols.get(spec.ref_net) if job.budget_mode == RAIL_RETURN else None
    return {ref: v + (back.load_drops[ref] if back else 0.0) for ref, v in sols[spec.net].load_drops.items()}


def _rail_measure(b: Board, spec: RailSpec, job: _DcJob, solved: list[Solved]) -> tuple[dict, int]:
    sols = {}
    for s in solved:
        cu = net_copper(b, s.net)
        sol = solve_dc_once(b, s.rail, s.sol.h, guess=s.sol, net_cu=cu)
        sols[s.net] = replace(sol, loading=copper_share(b, sol, cu))
    return ({(spec.net, ref): v for ref, v in _rail_totals(job, sols, spec).items()},
            sum(count_over(b, s) for s in sols.values()))


def _fix_dict(b: Board, f: Fix, k: int) -> dict:
    at = [f.at[0] * MM, f.at[1] * MM]
    where = f"at ({at[0]:.1f}, {at[1]:.1f}) mm"
    parts = [n for n in f.helps if n.startswith("via ")]
    if f.kind == "vias":
        n, dia = len(f.vias), f"{f.vias[0].diameter * MM:g}/{f.vias[0].drill * MM:g} mm " if f.vias else ""
        text = f"Add {n} {dia}via{'' if n == 1 else 's'} beside {f.helps[0]} {where}" if n else f"More vias beside {f.helps[0]} {where}"
        if n and f.copper:
            text += f", with new copper on {' and '.join(f.copper)}"
    else:
        text = f"Widen the copper on {f.layers[0]} {where} from {f.width[0] * MM:.2f} to {f.width[1] * MM:.2f} mm"
        if f.fits and f.partial:
            text += ", as far as there is room"
    return {"id": f"FIX-{k}", "kind": f.kind, "text": text, "net": f.net, "layers": list(f.layers), "at_mm": at, "fits": f.fits,
            "partial": f.partial, "share_before": f.share_before, "share_after": f.share_after, "load": f.load,
            "drop_before_v": f.drop_before, "drop_after_v": f.drop_after, "takes_from": list(f.takes_from),
            "vias": [{"at_mm": [v.center[0] * MM, v.center[1] * MM], "diameter_mm": v.diameter * MM, "drill_mm": v.drill * MM}
                     for v in f.vias],
            "copper": [{"layer": layer, "ring_mm": [[round(x * MM, 4), round(y * MM, 4)] for x, y in p.exterior.coords]}
                       for layer, g in f.copper.items() for p in g.geoms],
            "items": [u for u in ([b.vias[int(n[4:])].uuid for n in parts] or _items_near(b, f)) if u]}


def _loop_dict(x: capfix.Loop, why: str | None) -> dict:
    return {"ref": x.ref, "dist_mm": x.dist * MM, "loop_h": x.total, "mount_h": x.mount, "planes_h": x.planes,
            "dominant": x.dominant, "error": x.error, "why_not": why}


def _cap_dict(f: capfix.CapFix, k: int) -> dict:
    at = [f.at[0] * MM, f.at[1] * MM]
    where = f"({at[0]:.1f}, {at[1]:.1f}) mm"
    n = f"{len(f.vias)} new via{'' if len(f.vias) == 1 else 's'} beside its pads"
    text = f"Move {f.ref} to {where} on {f.layer}, with {n}" if f.kind == "move" else f"{f.ref} at {where}: {n}"
    shapes = [pad_polygon(p) for p in f.pads] if f.kind == "move" else []
    shapes += [LineString([t.start, t.end]).buffer(t.width / 2) for t in f.tracks]
    return {"id": f"CAP-{k}", "kind": f.kind, "ref": f.ref, "text": text, "layers": [f.layer], "at_mm": at,
            "dist_mm": [d * MM for d in f.dist], "mount_h": list(f.mount), "before_ohm": f.worst[0], "after_ohm": f.worst[1],
            "others": [{"ref": ref, "before_ohm": a, "after_ohm": z} for ref, a, z in f.others],
            "vias": [{"net": v.net, "at_mm": [v.center[0] * MM, v.center[1] * MM], "diameter_mm": v.diameter * MM,
                      "drill_mm": v.drill * MM} for v in f.vias],
            "copper": [{"layer": f.layer, "ring_mm": [[round(x * MM, 4), round(y * MM, 4)] for x, y in g.exterior.coords]}
                       for g in shapes]}


def _items_near(b: Board, f: Fix) -> list[str]:
    """What KiCad can select to show the place of a fix: the net's tracks on that layer there, else its nearest via."""
    if f.stretch is not None:
        on = [t.uuid for t in b.tracks if t.net == f.net and t.layer == f.layers[0]
              and LineString([t.start, t.end]).intersects(f.stretch)]
        if on:
            return on[:20]
    vias = [v for v in b.vias if v.net == f.net]
    return [min(vias, key=lambda v: math.dist(v.center, f.at)).uuid] if vias else []


def _positive(params: dict, key: str) -> float | None:
    """A number above 0, or None when it is not given."""
    v = params.get(key)
    if v is None:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
        raise RpcError(INVALID_PARAMS, f"{key} must be a number above 0")
    return float(v)


def _netclasses(params: dict) -> dict[str, str]:
    netclasses = params.get("netclasses") or {}
    if not isinstance(netclasses, dict) or not all(isinstance(k, str) and isinstance(v, str)
                                                   for k, v in netclasses.items()):
        raise RpcError(INVALID_PARAMS, "netclasses must be an object of net name to class name")
    return netclasses


def _jumpers(params: dict) -> dict[str, str]:
    return parse_jumpers(params.get("jumpers") or {})


def _is_snapshot(path: str) -> bool:
    """A compressed board: the loader reads any `.zst` as zstd board text, and only snapshots are written that way."""
    return Path(path).name.lower().endswith(".zst")


def _fed(x) -> str:
    """The net a converter or series part of the tree feeds."""
    return x.out_net if isinstance(x, Converter) else x.to_net


def _rail_notes(b: Board, spec: RailSpec, nets: tuple[str, ...] = ()) -> list[dict]:
    """The board's unvalidated input notes that count against this rail (a stale or missing fill of its net or its
    ref_net, of the power tree's `nets` it was solved with, or a note with no net), in wire form with layer and at_mm: the report's rule (results.validation_status),
    so the app's status and tags read the same verdict as the report."""
    return [note_dict(w, where=True) for w in b.warnings if concerns(w, {spec.net, spec.ref_net, *nets} - {""})]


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
    if isinstance(e, (DcSetupError, SiError)):
        return SETUP_ERROR, str(e)
    if isinstance(e, ProjectError):
        return INVALID_PARAMS, str(e)
    if isinstance(e, FullwaveError):
        return (FULLWAVE_CANCELLED, str(e)) if str(e) == fw_runner.CANCELLED else (FULLWAVE_ERROR, str(e))
    if isinstance(e, (FileNotFoundError, KicadFormatError, IsADirectoryError, PermissionError, UnicodeDecodeError)):
        return FILE_ERROR, str(e)
    return INTERNAL, f"{type(e).__name__}: {e}\n{traceback.format_exc(limit=3)}"


def serve(stdin: TextIO, stdout: TextIO) -> int:
    """Serve JSON-RPC on stdin/stdout until stdin ends, then close the engine (Server.close: every full-wave check
    cancelled, its openEMS killed). It closes however the input ends: an exception while reading (a line that is not
    UTF-8, say) still closes it before it leaves serve()."""
    server = Server(stdout)
    try:
        for line in stdin:
            server.submit(line)
    finally:
        server.close()
    return 0
