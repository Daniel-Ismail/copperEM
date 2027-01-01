"""KiCad .kicad_pcb importer (file formats of KiCad 6 to 10).

Conventions taken from KiCad's own writer (pcb_io_kicad_sexpr.cpp) and checked against
pcbnew in tests/test_kicad_import.py:

* pad `(at x y a)`: x, y are footprint-relative in the footprint's unrotated frame;
  `a` is the pad's absolute orientation.
* world = footprint position + RotatePoint(local, footprint angle), with KiCad's
  RotatePoint (y down): x' = x cos a + y sin a, y' = y cos a - x sin a.
* a footprint flipped to B.Cu is stored already flipped (B.* layers, mirrored local
  coordinates), so no extra mirroring is applied here.
* KiCad <= 9 references nets by number with a top-level `(net N "name")` table;
  KiCad 10 writes `(net "name")` everywhere and has no table.
"""

from __future__ import annotations

import hashlib
import io
import math
import re
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import polygonize, unary_union

from ..arcs import arc_points
from ..fills import fill_notes
from ..geometry import QUAD_SEGS
from ..model import Arc, Board, CopperLayer, Dielectric, Footprint, Keepout, Pad, SolderMask, Stackup, Track, Via, Zone, ZoneConnect
from ..notes import CAUTION, INFO, UNVALIDATED, Note
from .sexpr import QStr, find, find_all, parse_sexpr

MM = 1e-3
DEFAULT_BOARD_T = 1.6e-3
DEFAULT_OUTER_CU = 35e-6
DEFAULT_INNER_CU = 17.5e-6
DEFAULT_EPS_R = 4.5
DEFAULT_TAN_D = 0.02
MASK_EPS_R = 3.3  # KiCad's DEFAULT_EPSILON_R_SOLDERMASK: it writes the mask's value only where it differs
DIE_DELAY_AS_LENGTH = 20250926  # the last board format with a pad's die_delay written in a length unit, not in ps
_INNER = re.compile(r"^In(\d+)\.Cu$")
# KiCad's pad connection words: a zone's `(connect_pads <word> ...)` (no word: thermal reliefs, the default) and a pad's
# or footprint's `(zone_connect <n>)` (ZONE_CONNECTION; -1, inherit, is never written)
_ZONE_MODE = {"yes": "solid", "no": "none", "thru_hole_only": "thermal_tht"}
_PAD_MODE = {"0": "none", "1": "thermal", "2": "solid", "3": "thermal_tht"}


class KicadFormatError(ValueError):
    pass


def _f(node: list | None, i: int = 1, default: float | None = None) -> float:
    if node is None or len(node) <= i:
        if default is None:
            raise KicadFormatError(f"missing value in {node!r}")
        return default
    return float(node[i])


def _uuid(node: list) -> str:
    """The item's own `(uuid "...")` child, else the `(tstamp ...)` of older files, else ""."""
    for key in ("uuid", "tstamp"):
        u = find(node, key)
        if u is not None and len(u) > 1:
            return str(u[1])
    return ""


def _xy(node: list) -> tuple[float, float]:
    return float(node[1]) * MM, float(node[2]) * MM


def _req(node: list, key: str, what: str, n: int = 1) -> list:
    """Sub-token (key v1 .. vn) of node, or a KicadFormatError naming the item."""
    sub = find(node, key)
    if sub is None or len(sub) <= n:
        raise KicadFormatError(f"{what}: missing ({key} ...) or too few values in it")
    return sub


@contextmanager
def _item(what: str):
    """Turn a malformed item (a value missing or of the wrong kind deep inside it) into a
    KicadFormatError that says which item, instead of a TypeError or IndexError."""
    try:
        yield
    except KicadFormatError:
        raise
    except (TypeError, IndexError, ValueError, AttributeError) as e:
        raise KicadFormatError(f"{what}: malformed ({type(e).__name__}: {e}); check it in KiCad and save again") from e


def _cu_order(name: str) -> int:
    if name == "F.Cu":
        return 0
    if name == "B.Cu":
        return 10_000
    m = _INNER.match(name)
    return int(m.group(1)) if m else 20_000


def kicad_rotate(x: float, y: float, angle_deg: float) -> tuple[float, float]:
    if angle_deg == 0:
        return x, y
    a = math.radians(angle_deg)
    c, s = math.cos(a), math.sin(a)
    return x * c + y * s, y * c - x * s


def combine_dielectric(parts: list[tuple[float, float, float]] | list[tuple[float, float, float, str]]) -> Dielectric:
    """One Dielectric from the (thickness, eps_r, tan_d[, material]) sub-layers between two copper layers: thicknesses
    add, eps_r from series capacitors, tan_d thickness-weighted, material names joined (each distinct name once, in
    order). No sub-layers: 0.1 mm FR-4."""
    if not parts:
        return Dielectric(0.1 * MM, DEFAULT_EPS_R, DEFAULT_TAN_D, assumed=True)
    t = sum(p[0] for p in parts)
    eps = t / sum(p[0] / p[1] for p in parts)  # series capacitors
    tan_d = sum(p[0] * p[2] for p in parts) / t
    material = " / ".join(dict.fromkeys(p[3] for p in parts if len(p) > 3 and p[3]))
    return Dielectric(t, eps, tan_d, material, assumed=any(len(p) > 4 and p[4] for p in parts))


class _Loader:
    def __init__(self, tree: list, path: Path, sha: str):
        self.t = tree
        self.path = path
        self.sha = sha
        self.warnings: list[str] = []
        self.net_by_code: dict[int, str] = {}
        self.net_names: list[str] = []
        self._seen_nets: set[str] = set()

    # ---- nets -------------------------------------------------------------------
    def _note_net(self, name: str) -> str:
        if name and name not in self._seen_nets:
            self._seen_nets.add(name)
            self.net_names.append(name)
        return name

    def net_of(self, node: list) -> str:
        """Resolve `(net N)`, `(net N "name")` or `(net "name")` inside node."""
        n = find(node, "net")
        if n is None:
            return ""
        if len(n) >= 3:
            return self._note_net(str(n[2]))
        if len(n) == 2:
            if isinstance(n[1], QStr):
                return self._note_net(str(n[1]))
            code = int(n[1])
            if code not in self.net_by_code and code != 0:
                self.warnings.append(Note(f"net code {code} not in the net table: treated as unconnected", CAUTION))
            return self._note_net(self.net_by_code.get(code, ""))
        return ""

    # ---- stackup ----------------------------------------------------------------
    def stackup(self) -> Stackup:
        layers = find(self.t, "layers")
        file_cu = sorted({str(l[1]) for l in (layers or [])[1:] if isinstance(l, list) and len(l) > 1
                          and str(l[1]).endswith(".Cu")}, key=_cu_order)
        setup = find(self.t, "setup")
        su = find(setup, "stackup") if setup else None
        if su is not None:
            copper: list[CopperLayer] = []
            gaps: list[list[tuple[float, float, float, str]]] = []
            pending: list[tuple[float, float, float, str]] = []
            kinds: list[str] = []  # of each gap: "core" | "prepreg", "" when unknown or mixed
            seen: set[str] = set()
            masks: dict[str, SolderMask] = {}
            for item in find_all(su, "layer"):
                typ = find(item, "type")
                typ = str(typ[1]).lower() if typ else ""
                name = str(item[1])
                if typ == "copper":
                    if copper:
                        gaps.append(pending)
                        kinds.append(seen.pop() if len(seen) == 1 and seen <= {"core", "prepreg"} else "")
                    pending, seen = [], set()
                    copper.append(CopperLayer(name, len(copper), _f(find(item, "thickness"), default=0.035) * MM))
                elif "solder mask" in typ or typ == "soldermask":
                    if (mask := self._mask(item)) is not None:
                        masks["bottom" if copper else "top"] = mask
                elif copper and typ in ("core", "prepreg", "dielectric") or (copper and find(item, "epsilon_r")):
                    seen.add(typ)
                    pending.extend(self._dielectric_parts(item))
            if len(copper) >= 1:
                dielectrics = [replace(self._combine(g), kind=k) for g, k in zip(gaps, kinds)]
                if [c.name for c in copper] != file_cu and file_cu:
                    self.warnings.append(Note("stackup copper layers differ from the layer table: using the stackup", CAUTION))
                return Stackup(copper, dielectrics, masks.get("top"), masks.get("bottom"))
        # No usable stackup: defaults.
        names = file_cu or ["F.Cu", "B.Cu"]
        general = find(self.t, "general")
        total = _f(find(general, "thickness"), default=1.6) * MM if general else DEFAULT_BOARD_T
        copper = [CopperLayer(n, i, DEFAULT_OUTER_CU if i in (0, len(names) - 1) else DEFAULT_INNER_CU)
                  for i, n in enumerate(names)]
        n_d = max(1, len(names) - 1)
        d_t = max(total - sum(c.thickness for c in copper), 1e-6) / n_d
        self.warnings.append(Note(
            f"no stackup in file: assuming {total * 1e3:.3g} mm FR-4, 35 um outer / 17.5 um inner copper, "
            f"eps_r {DEFAULT_EPS_R}; enter the fab stackup in KiCad (Board Setup > Physical Stackup) for real results",
            UNVALIDATED))
        return Stackup(copper, [Dielectric(d_t, DEFAULT_EPS_R, DEFAULT_TAN_D) for _ in range(n_d)], assumed=True)

    @staticmethod
    def _mask(item: list) -> SolderMask | None:
        t = _f(find(item, "thickness"), default=0.0) * MM
        eps = _f(find(item, "epsilon_r"), default=0.0)
        return SolderMask(t, eps or MASK_EPS_R, not eps) if t > 0 else None

    @staticmethod
    def _dielectric_parts(item: list) -> list[tuple[float, float, float, str, bool]]:
        """(thickness, eps_r, tan_d, material, eps_r assumed) per sub-layer; KiCad separates sub-layers with `addsublayer`."""
        parts, cur = [], {}
        for child in item[2:]:
            if child == "addsublayer":
                parts.append(cur)
                cur = {}
            elif isinstance(child, list) and child and child[0] in ("thickness", "epsilon_r", "loss_tangent"):
                cur[child[0]] = float(child[1])
            elif isinstance(child, list) and len(child) > 1 and child[0] == "material":
                cur["material"] = str(child[1])
        parts.append(cur)
        return [(p.get("thickness", 0.0) * MM, p.get("epsilon_r", DEFAULT_EPS_R), p.get("loss_tangent", DEFAULT_TAN_D),
                 p.get("material", ""), "epsilon_r" not in p) for p in parts if p.get("thickness", 0.0) > 0]

    def _combine(self, parts: list[tuple[float, float, float, str]]) -> Dielectric:
        if not parts:
            self.warnings.append(Note("stackup has two copper layers with no dielectric between them: using 0.1 mm "
                                      "FR-4", UNVALIDATED))
        return combine_dielectric(parts)

    # ---- helpers -----------------------------------------------------------------
    def expand_layers(self, names, copper_names: list[str]) -> tuple[str, ...]:
        out: set[str] = set()
        for n in names:
            n = str(n)
            if n == "*.Cu":
                out.update(copper_names)
            elif n == "F&B.Cu":
                out.update(x for x in ("F.Cu", "B.Cu") if x in copper_names)
            elif n in copper_names:
                out.add(n)
        return tuple(sorted(out, key=copper_names.index))

    def pts(self, node: list) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        for child in node[1:]:
            if not isinstance(child, list):
                continue
            if child[0] == "xy":
                out.append(_xy(child))
            elif child[0] == "arc":
                seg = arc_points(_xy(find(child, "start")), _xy(find(child, "mid")), _xy(find(child, "end")))
                out.extend(seg if not out or out[-1] != seg[0] else seg[1:])
        return out

    # ---- main --------------------------------------------------------------------
    def load(self) -> Board:
        for n in find_all(self.t, "net"):
            if len(n) >= 3:
                self.net_by_code[int(n[1])] = str(n[2])
                self._note_net(str(n[2]))
        stack = self.stackup()
        cu = [c.name for c in stack.copper]
        pads, fps = self.footprints(cu)
        tracks, arcs, vias = [], [], []
        for k, s in enumerate(find_all(self.t, "segment")):
            what = f"segment #{k + 1}"
            with _item(what):
                layer = str(_req(s, "layer", what)[1])
                if layer in cu:
                    tracks.append(Track(layer, self.net_of(s), _xy(_req(s, "start", what, 2)),
                                        _xy(_req(s, "end", what, 2)), _f(_req(s, "width", what)) * MM,
                                        _uuid(s)))
        for k, a in enumerate(find_all(self.t, "arc")):
            what = f"arc #{k + 1}"
            with _item(what):
                layer = str(_req(a, "layer", what)[1])
                if layer in cu:
                    arcs.append(Arc(layer, self.net_of(a), _xy(_req(a, "start", what, 2)), _xy(_req(a, "mid", what, 2)),
                                    _xy(_req(a, "end", what, 2)), _f(_req(a, "width", what)) * MM,
                                    _uuid(a)))
        for k, v in enumerate(find_all(self.t, "via")):
            what = f"via #{k + 1}"
            with _item(what):
                lay = find(v, "layers")
                span = self.expand_layers(lay[1:], cu) if lay else (cu[0], cu[-1])
                if len(span) < 2:
                    span = (cu[0], cu[-1])
                if find(v, "backdrill") is not None:
                    self.warnings.append(Note("backdrilled vias found: backdrill is ignored in M1 (barrel modelled "
                                              "full span)", UNVALIDATED))
                vias.append(Via(self.net_of(v), _xy(_req(v, "at", what, 2)), _f(_req(v, "size", what)) * MM,
                                _f(_req(v, "drill", what)) * MM, (span[0], span[-1]), _uuid(v)))
        zones = self.zones(cu)
        keepouts = self.keepouts(cu)
        outline = self.outline()
        return Board(str(self.path), self.sha, outline, stack, list(self.net_names), pads, tracks, arcs, vias,
                     zones, fps, list(dict.fromkeys(self.warnings)), keepouts=keepouts)

    def footprints(self, cu: list[str]):
        pads: list[Pad] = []
        fps: list[Footprint] = []
        for k, fp in enumerate(find_all(self.t, "footprint") + find_all(self.t, "module")):
            lib = str(fp[1]) if len(fp) > 1 and not isinstance(fp[1], list) else ""
            what = f"footprint {lib or f'#{k + 1}'}"
            with _item(what):
                layer = str(_req(fp, "layer", what)[1])
                at = _req(fp, "at", what, 2)
                pos = _xy(at)
                ang = float(at[3]) if len(at) > 3 else 0.0
                ref = value = ""
                about = []
                for prop in find_all(fp, "property"):
                    if str(prop[1]) in ("Description", "ki_description", "ki_keywords") and len(prop) > 2 and str(prop[2]):
                        about.append(str(prop[2]))
                    if str(prop[1]) == "Reference":
                        ref = str(prop[2])
                    elif str(prop[1]) == "Value":
                        value = str(prop[2])
                for txt in find_all(fp, "fp_text"):
                    if txt[1] == "reference" and not ref:
                        ref = str(txt[2])
                    elif txt[1] == "value" and not value:
                        value = str(txt[2])
            fps.append(Footprint(ref, value, lib, layer, pos, ang, _uuid(fp), " ".join(about)))
            fp_connect = _pad_mode(fp)
            for p in find_all(fp, "pad"):
                what = f"pad {ref or lib}.{p[1] if len(p) > 1 else '?'}"
                with _item(what):
                    pad = self._pad(p, what, ref, pos, ang, cu, fp_connect)
                if pad is not None:
                    pads.append(pad)
        return pads, fps

    def _pad(self, p: list, what: str, ref: str, pos: tuple[float, float], ang: float, cu: list[str],
             fp_connect: str = "") -> Pad | None:
        kind = str(p[2])
        if kind == "np_thru_hole":
            return None
        pat = _req(p, "at", what, 2)
        lx, ly = float(pat[1]) * MM, float(pat[2]) * MM
        dx, dy = kicad_rotate(lx, ly, ang)
        pang = float(pat[3]) if len(pat) > 3 else 0.0
        size = _req(p, "size", what, 2)
        w, h = _f(size, 1) * MM, _f(size, 2) * MM
        drill = 0.0
        dn = find(p, "drill")
        if dn is not None:
            nums = [float(x) for x in dn[1:] if not isinstance(x, list) and x != "oval"]
            drill = min(nums) * MM if nums else 0.0
        lay = find(p, "layers")
        rr = find(p, "roundrect_rratio")
        pf = find(p, "pinfunction")
        net = self.net_of(p)
        custom = self.custom_pad(p, ref, net, (w, h)) if str(p[3]) == "custom" else ()
        if find(p, "padstack") is not None:
            self.warnings.append(Note("pads with per-layer padstacks: M1 uses the default shape on every "
                                      "layer", UNVALIDATED))
        return Pad(ref, str(p[1]), net, self.expand_layers(lay[1:] if lay else [], cu), str(p[3]),
                   (pos[0] + dx, pos[1] + dy), (w, h), pang, float(rr[1]) if rr else 0.0, drill,
                   str(pf[1]) if pf else "", custom, _uuid(p), _pad_mode(p) or fp_connect,
                   _f(find(p, "die_length"), default=0.0) * MM, self._die_delay(p))

    def _die_delay(self, p: list) -> float:
        """The pad's delay to the die in seconds. Files before TIME_VERSION wrote it in a length unit: not read."""
        version = find(self.t, "version")
        if version is None or _f(version, default=0.0) <= DIE_DELAY_AS_LENGTH:
            return 0.0
        return _f(find(p, "die_delay"), default=0.0) * 1e-12

    def custom_pad(self, p: list, ref: str, net: str, size: tuple[float, float]) -> tuple:
        """Copper of a custom pad in its own frame: the anchor (rect or circle of the pad size)
        unioned with the filled or stroked primitives. Unsupported primitives are left out with an
        unvalidated warning."""
        opts = find(p, "options")
        anchor = find(opts, "anchor") if opts else None
        w, h = size
        if anchor is not None and len(anchor) > 1 and str(anchor[1]) == "circle":
            parts = [Point(0, 0).buffer(w / 2, quad_segs=QUAD_SEGS)]
        else:
            parts = [box(-w / 2, -h / 2, w / 2, h / 2)]
        prims = find(p, "primitives")
        skipped = []
        for g in (prims or [])[1:]:
            if not isinstance(g, list) or not g:
                continue
            shape = self._primitive(g)
            if shape is None:
                skipped.append(str(g[0]))
            elif not shape.is_empty:
                parts.append(shape)
        if skipped:
            self.warnings.append(Note(
                f"custom pad {ref}.{p[1]}: primitive(s) {', '.join(sorted(set(skipped)))} not supported, pad modelled "
                "without them", UNVALIDATED, net))
        union = unary_union(parts)
        polys = [union] if union.geom_type == "Polygon" else [g for g in getattr(union, "geoms", []) if g.geom_type == "Polygon"]
        return tuple((tuple(q.exterior.coords), *(tuple(r.coords) for r in q.interiors)) for q in polys)

    @staticmethod
    def _primitive(g: list):
        """One custom-pad primitive (pad-local mm) as a Shapely geometry in metres, or None if unsupported."""
        kind = str(g[0])
        width_node = find(g, "width") or find(find(g, "stroke") or [], "width")
        half = _f(width_node, default=0.0) * MM / 2
        fill = find(g, "fill")
        filled = fill is not None and len(fill) > 1 and str(fill[1]) in ("yes", "solid")
        stroke = (lambda line: line.buffer(half, quad_segs=QUAD_SEGS)) if half > 0 else (lambda line: Polygon())
        if kind == "gr_poly":
            ring = [_xy(c) for c in find(g, "pts")[1:] if isinstance(c, list) and c[0] == "xy"]
            if len(ring) < 3:
                return Polygon()
            poly = Polygon(ring)
            poly = poly if poly.is_valid else poly.buffer(0)
            return poly.buffer(half, quad_segs=QUAD_SEGS) if half > 0 else poly  # pad polygons are always filled
        if kind == "gr_rect":
            (x0, y0), (x1, y1) = _xy(find(g, "start")), _xy(find(g, "end"))
            r = box(min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
            return unary_union([r, stroke(r.exterior)]) if filled else stroke(r.exterior)
        if kind == "gr_circle":
            (cx, cy), (ex, ey) = _xy(find(g, "center")), _xy(find(g, "end"))
            c = Point(cx, cy).buffer(math.hypot(ex - cx, ey - cy), quad_segs=QUAD_SEGS)
            return unary_union([c, stroke(c.exterior)]) if filled else stroke(c.exterior)
        if kind == "gr_line":
            a, b = _xy(find(g, "start")), _xy(find(g, "end"))
            return stroke(LineString([a, b]) if a != b else Point(a))
        if kind == "gr_arc":
            if find(g, "mid") is not None:
                pts = arc_points(_xy(find(g, "start")), _xy(find(g, "mid")), _xy(find(g, "end")))
            else:  # KiCad 6: (start = centre) (end = arc start) (angle deg)
                (cx, cy), (sx, sy) = _xy(find(g, "start")), _xy(find(g, "end"))
                r, a0 = math.hypot(sx - cx, sy - cy), math.atan2(sy - cy, sx - cx)
                sweep = math.radians(_f(find(g, "angle")))
                n = max(2, int(abs(sweep) / (math.pi / 32)) + 1)
                pts = [(cx + r * math.cos(a0 + sweep * k / (n - 1)), cy + r * math.sin(a0 + sweep * k / (n - 1)))
                       for k in range(n)]
            return stroke(LineString(pts))
        return None

    def outline_rings(self, z: list, what: str) -> list[list[tuple[float, float]]]:
        """A zone's outline as KiCad stores it: the first `polygon` is the outline, the others are its cutouts."""
        rings = []
        for poly in find_all(z, "polygon"):
            with _item(what):
                ring = self.pts(_req(poly, "pts", what, 0))
            if len(ring) >= 3:
                rings.append(ring)
        return rings

    def keepouts(self, cu: list[str]) -> list[Keepout]:
        """Rule areas, the board's and its footprints' (stored in board coordinates), that forbid zone fills."""
        out = []
        areas = find_all(self.t, "zone") + [z for fp in find_all(self.t, "footprint") + find_all(self.t, "module")
                                            for z in find_all(fp, "zone")]
        for k, z in enumerate(areas):
            ko = find(z, "keepout")
            pour = find(ko, "copperpour") if ko is not None else None
            if pour is None or len(pour) < 2 or str(pour[1]) != "not_allowed":
                continue
            lay = find(z, "layers") or find(z, "layer")
            layers = self.expand_layers(lay[1:], cu) if lay else ()
            rings = self.outline_rings(z, f"rule area #{k + 1}")
            if layers and rings:
                out.append(Keepout(layers, rings))
        return out

    def zones(self, cu: list[str]) -> list[Zone]:
        out: dict[tuple[str, str], list] = {}
        outlines: dict[tuple[str, str], list] = {}
        connects: dict[tuple[str, str], list] = {}
        teardrops: dict[tuple[str, str], set[int]] = {}  # indices into out
        for z in find_all(self.t, "zone"):
            if find(z, "keepout") is not None:
                continue
            nn = find(z, "net_name")
            net = self._note_net(str(nn[1])) if nn is not None and len(nn) > 1 else self.net_of(z)
            lay = find(z, "layers") or find(z, "layer")
            zone_layers = self.expand_layers(lay[1:], cu) if lay else ()
            fills = find_all(z, "filled_polygon")
            attr = find(z, "attr")
            teardrop = attr is not None and find(attr, "teardrop") is not None
            filled_layers = set()
            outline = self.outline_rings(z, f"zone {net}")
            if outline:
                connect = _zone_connect(z)
                for layer in zone_layers:
                    outlines.setdefault((net, layer), []).append(outline)
                    connects.setdefault((net, layer), []).append(connect)
            for fpoly in fills:
                fl = find(fpoly, "layer")
                layer = str(fl[1]) if fl and len(fl) > 1 else (zone_layers[0] if zone_layers else "")
                if layer not in cu:
                    continue
                what = f"zone {net}/{layer}"
                with _item(what):
                    ring = self.pts(_req(fpoly, "pts", what, 0))
                if len(ring) >= 3:
                    rings = out.setdefault((net, layer), [])
                    if teardrop:
                        teardrops.setdefault((net, layer), set()).add(len(rings))
                    rings.append(ring)
                    filled_layers.add(layer)
            for layer in zone_layers:
                if net and layer not in filled_layers:
                    self.warnings.append(Note(
                        f"zone {net}/{layer} has no fill: refill zones in KiCad (B) and save before solving",
                        UNVALIDATED, net, "ZONE-UNFILLED", layer))
        return [Zone(net, layer, rings, outlines.get((net, layer), []), connects.get((net, layer), []),
                     frozenset(teardrops.get((net, layer), ())))
                for (net, layer), rings in out.items()]

    def outline(self) -> list[tuple[float, float]]:
        lines = []
        for kind in ("gr_line", "gr_arc", "gr_rect", "gr_poly", "gr_circle"):
            for g in find_all(self.t, kind):
                lay = find(g, "layer")
                if not lay or str(lay[1]) != "Edge.Cuts":
                    continue
                if kind == "gr_line":
                    lines.append(LineString([_xy(find(g, "start")), _xy(find(g, "end"))]))
                elif kind == "gr_arc" and find(g, "mid") is not None:
                    lines.append(LineString(arc_points(_xy(find(g, "start")), _xy(find(g, "mid")), _xy(find(g, "end")),
                                                       max_err=1e-5)))
                elif kind == "gr_rect":
                    (x0, y0), (x1, y1) = _xy(find(g, "start")), _xy(find(g, "end"))
                    lines.append(LineString([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]))
                elif kind == "gr_poly":
                    ring = self.pts(find(g, "pts"))
                    lines.append(LineString(ring + ring[:1]))
                elif kind == "gr_circle":
                    (cx, cy), (ex, ey) = _xy(find(g, "center")), _xy(find(g, "end"))
                    r = math.hypot(ex - cx, ey - cy)
                    lines.append(LineString([(cx + r * math.cos(t * math.pi / 64), cy + r * math.sin(t * math.pi / 64))
                                             for t in range(129)]))
        if not lines:
            self.warnings.append(Note("no board outline on Edge.Cuts", INFO))
            return []
        polys = list(polygonize(unary_union(lines)))
        if not polys:
            self.warnings.append(Note("board outline on Edge.Cuts is not closed", INFO))
            return []
        best = max(polys, key=lambda p: p.area)
        return [tuple(c) for c in list(best.exterior.coords)[:-1]]


MAX_BOARD_BYTES = 512 * 1024 * 1024  # decompressed size cap: a hostile or corrupt .zst cannot exhaust memory


def _zone_connect(z: list) -> ZoneConnect:
    """A zone's pad connection (model.ZoneConnect): its `connect_pads` word (none written, or no `connect_pads` at
    all: KiCad's default, thermal reliefs) and its fill's thermal_gap and thermal_bridge_width."""
    cp = find(z, "connect_pads")
    word = next((str(x) for x in cp[1:] if not isinstance(x, list)), "") if cp is not None else ""
    fill = find(z, "fill")
    gap = find(fill, "thermal_gap") if fill is not None else None
    spoke = find(fill, "thermal_bridge_width") if fill is not None else None
    return ZoneConnect(_ZONE_MODE.get(word, "thermal"), _f(gap, 1, 0.0) * MM, _f(spoke, 1, 0.0) * MM)


def _pad_mode(node: list) -> str:
    """A pad's or footprint's own pad connection to zones (`(zone_connect <n>)`), "" where it has none."""
    zc = find(node, "zone_connect")
    return _PAD_MODE.get(str(zc[1]), "") if zc is not None and len(zc) > 1 else ""


def _read_board_text(path: Path) -> str:
    """The board text of a .kicad_pcb or .kicad_pcb.zst (zstd-compressed text, e.g. a snapshot of a live KiCad board)."""
    data = path.read_bytes()
    if path.name.lower().endswith(".zst"):
        import zstandard
        out, size = [], 0
        try:
            with zstandard.ZstdDecompressor().stream_reader(io.BytesIO(data)) as r:
                while chunk := r.read(1 << 20):
                    size += len(chunk)
                    if size > MAX_BOARD_BYTES:
                        raise KicadFormatError(f"{path.name} is too large: it decompresses to more than "
                                               f"{MAX_BOARD_BYTES >> 20} MiB")
                    out.append(chunk)
        except zstandard.ZstdError as e:
            raise KicadFormatError(f"{path.name} is not a readable compressed KiCad board: {e}") from e
        data = b"".join(out)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as e:
        raise KicadFormatError(f"{path.name} is not a readable KiCad board: {e}") from e


def load_kicad_pcb(path: str | Path) -> Board:
    """Load a .kicad_pcb (or .kicad_pcb.zst) file into a Board (SI units). `sha256` is the hash of the board text."""
    path = Path(path)
    text = _read_board_text(path)
    try:
        tree = parse_sexpr(text)
    except ValueError as e:
        raise KicadFormatError(f"{path.name} is not a readable KiCad board: {e}") from e
    if not tree or tree[0] != "kicad_pcb":
        raise KicadFormatError(f"{path.name} is not a KiCad board (root is {tree[0] if tree else 'empty'!r})")
    board = _Loader(tree, path, hashlib.sha256(text.encode("utf-8")).hexdigest()).load()
    board.warnings.extend(fill_notes(board))  # after hashing and loading: cannot change board_id
    return board
