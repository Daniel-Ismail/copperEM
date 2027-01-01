"""The project's signal integrity settings: the [si] table (project file version 3)."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace


class SiError(ValueError):
    """The settings do not fit together or do not fit the board; the message says what to change."""


@dataclass(frozen=True)
class Target:
    """An impedance some nets must have. kind "single": each net of `nets` against its planes; "diff": each pair of `pairs`."""
    label: str
    kind: str
    ohm: float
    tol_pct: float
    nets: tuple[str, ...] = ()
    pairs: tuple[tuple[str, str], ...] = ()
    rise_ps: float | None = None  # full rise time of the signal; None: no short stretch is excused
    skew_ps: float | None = None  # largest delay difference inside each pair; None: shown, not checked
    confirmed: bool = False

    def members(self) -> tuple[tuple[str, ...], ...]:
        return self.pairs if self.kind == "diff" else tuple((n,) for n in self.nets)


@dataclass(frozen=True)
class Group:
    """Signals whose delays (or lengths) must agree. A pair counts as one signal, the mean of its halves."""
    name: str
    limit: float
    unit: str  # "ps" | "mm"
    nets: tuple[str, ...] = ()
    pairs: tuple[tuple[str, str], ...] = ()
    start: str = ""  # the part every signal starts at, "" to choose
    end: str = ""
    reference: str = ""  # a member net: every other one is compared with it, not with each other
    confirmed: bool = False

    def members(self) -> tuple[tuple[str, ...], ...]:
        return (*((n,) for n in self.nets), *self.pairs)


@dataclass(frozen=True)
class Accepted:
    """A broken reference plane the user accepts, at one place of one net."""
    net: str
    layer: str
    x_mm: float
    y_mm: float
    length_mm: float  # of the break when it was accepted: a longer one asks again
    reason: str


@dataclass(frozen=True)
class SiSpec:
    targets: tuple[Target, ...] = ()
    groups: tuple[Group, ...] = ()
    series: tuple[str, ...] = ()  # two-pad parts a signal passes through
    accepted: tuple[Accepted, ...] = ()
    etch_um: float = 0.0
    mask_eps_r: float | None = None

    def nets(self) -> list[str]:
        """Every net named in a target or a group, once."""
        return list(dict.fromkeys(n for x in (*self.targets, *self.groups) for m in x.members() for n in m))

    def calculation(self) -> SiSpec:
        """What the calculation depends on: the same signals judged by other limits need no new one."""
        return SiSpec(tuple(replace(t, label="", ohm=1.0, tol_pct=1.0, rise_ps=None, skew_ps=None, confirmed=False)
                            for t in self.targets),
                      tuple(replace(g, name="", limit=1.0, unit="ps", reference="", confirmed=False) for g in self.groups),
                      self.series, (), self.etch_um, self.mask_eps_r)


def _num(d: dict, key: str, where: str, *, required=True, zero=False) -> float | None:
    v = d.get(key)
    if v is None:
        if required:
            raise SiError(f"{where}: missing '{key}'")
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 or (v == 0 and not zero):
        raise SiError(f"{where}: '{key}' must be a number {'of 0 or more' if zero else 'above 0'}, got {v!r}")
    return float(v)


def _text(d: dict, key: str, where: str, required=True) -> str:
    v = d.get(key, "")
    if not isinstance(v, str) or (required and not v.strip()):
        raise SiError(f"{where}: '{key}' must be a text" + (" that is not empty" if required else ""))
    return v


def _texts(d: dict, key: str, where: str) -> tuple[str, ...]:
    v = d.get(key, [])
    if not isinstance(v, (list, tuple)) or any(not isinstance(x, str) or not x for x in v):
        raise SiError(f"{where}: '{key}' must be a list of names")
    return tuple(dict.fromkeys(v))


def _pairs(d: dict, where: str) -> tuple[tuple[str, str], ...]:
    v = d.get("pairs", [])
    if not isinstance(v, (list, tuple)) or any(
            not isinstance(p, (list, tuple)) or len(p) != 2 or p[0] == p[1] or any(not isinstance(x, str) or not x for x in p)
            for p in v):
        raise SiError(f"{where}: 'pairs' must be a list of two different net names each")
    return tuple(dict.fromkeys((p[0], p[1]) for p in v))


def _flag(d: dict, where: str) -> bool:
    v = d.get("confirmed", False)
    if not isinstance(v, bool):
        raise SiError(f"{where}: 'confirmed' must be true or false")
    return v


def _known(d: dict, keys: set[str], where: str) -> None:
    if extra := sorted(set(d) - keys):
        raise SiError(f"{where}: unknown setting {extra[0]!r}")


def _tables(d: dict, key: str) -> list[dict]:
    v = d.get(key, [])
    if not isinstance(v, (list, tuple)) or any(not isinstance(x, dict) for x in v):
        raise SiError(f"[si]: '{key}' must be a list of tables")
    return list(v)


def _target(d: dict, i: int) -> Target:
    where = f"impedance target {i} ({d.get('label', '?')})"
    _known(d, {"label", "kind", "ohm", "tol_pct", "nets", "pairs", "rise_ps", "skew_ps", "confirmed"}, where)
    kind = d.get("kind")
    if kind not in ("single", "diff"):
        raise SiError(f"{where}: 'kind' must be \"single\" or \"diff\", got {kind!r}")
    t = Target(_text(d, "label", where), kind, _num(d, "ohm", where), _num(d, "tol_pct", where), _texts(d, "nets", where),
               _pairs(d, where), _num(d, "rise_ps", where, required=False), _num(d, "skew_ps", where, required=False),
               _flag(d, where))
    if t.tol_pct >= 100:
        raise SiError(f"{where}: 'tol_pct' must be below 100")
    if kind == "single" and (t.pairs or t.skew_ps is not None):
        raise SiError(f"{where}: a single-ended target takes 'nets', not 'pairs' or 'skew_ps'")
    if kind == "diff" and t.nets:
        raise SiError(f"{where}: a differential target takes 'pairs', not 'nets'")
    if not t.members():
        raise SiError(f"{where}: names no {'net' if kind == 'single' else 'pair'}")
    return t


def _group(d: dict, i: int) -> Group:
    where = f"matching group {i} ({d.get('name', '?')})"
    _known(d, {"name", "limit", "unit", "nets", "pairs", "start", "end", "reference", "confirmed"}, where)
    if d.get("unit") not in ("ps", "mm"):
        raise SiError(f"{where}: 'unit' must be \"ps\" or \"mm\", got {d.get('unit')!r}")
    g = Group(_text(d, "name", where), _num(d, "limit", where), d["unit"], _texts(d, "nets", where), _pairs(d, where),
              _text(d, "start", where, False), _text(d, "end", where, False), _text(d, "reference", where, False),
              _flag(d, where))
    if len(g.members()) < 2:
        raise SiError(f"{where}: needs at least two signals to compare")
    twice = _twice(n for m in g.members() for n in m)
    if twice:
        raise SiError(f"{where}: {twice} is in it twice")
    if g.reference and not any(g.reference in m for m in g.members()):
        raise SiError(f"{where}: the reference {g.reference} is not in the group")
    return g


def _twice(names) -> str | None:
    seen = set()
    for n in names:
        if n in seen:
            return n
        seen.add(n)
    return None


def si_from_dict(d) -> SiSpec:
    if not isinstance(d, dict):
        raise SiError("[si]: must be a table")
    _known(d, {"targets", "groups", "series", "accepted", "etch_um", "mask_eps_r"}, "[si]")
    targets = tuple(_target(t, i) for i, t in enumerate(_tables(d, "targets"), start=1))
    groups = tuple(_group(g, i) for i, g in enumerate(_tables(d, "groups"), start=1))
    if n := _twice(n for t in targets for m in t.members() for n in m):
        raise SiError(f"{n} has two impedance targets: keep one")
    if n := _twice(g.name for g in groups):
        raise SiError(f"two matching groups are called {n}: rename one")
    if n := _twice(t.label for t in targets):
        raise SiError(f"two impedance targets are called {n}: rename one")
    acc = []
    for i, a in enumerate(_tables(d, "accepted"), start=1):
        where = f"accepted break {i}"
        _known(a, {"net", "layer", "x_mm", "y_mm", "length_mm", "reason"}, where)
        for k in ("x_mm", "y_mm"):
            if isinstance(a.get(k), bool) or not isinstance(a.get(k), (int, float)) or not math.isfinite(a[k]):
                raise SiError(f"{where}: '{k}' must be a number")
        if not isinstance(a.get("reason"), str) or not a["reason"].strip():
            raise SiError(f"{where}: write the reason for accepting the broken plane under {a.get('net', '?')}")
        acc.append(Accepted(_text(a, "net", where), _text(a, "layer", where), float(a["x_mm"]), float(a["y_mm"]),
                            _num(a, "length_mm", where), a["reason"].strip()))
    eps = _num(d, "mask_eps_r", "[si]", required=False)
    if eps is not None and eps < 1:
        raise SiError("[si]: 'mask_eps_r' must be 1 or more")
    return SiSpec(targets, groups, _texts(d, "series", "[si]"), tuple(acc),
                  _num(d, "etch_um", "[si]", required=False, zero=True) or 0.0, eps)


def si_to_dict(s: SiSpec) -> dict:
    """The table as it is written and sent: what is not set is left out."""
    def clean(d: dict) -> dict:
        return {k: v for k, v in d.items() if v not in (None, "", [])}
    out: dict = {}
    if s.series:
        out["series"] = list(s.series)
    if s.etch_um:
        out["etch_um"] = s.etch_um
    if s.mask_eps_r is not None:
        out["mask_eps_r"] = s.mask_eps_r
    out["targets"] = [clean({"label": t.label, "kind": t.kind, "ohm": t.ohm, "tol_pct": t.tol_pct, "rise_ps": t.rise_ps,
                             "skew_ps": t.skew_ps, "confirmed": t.confirmed, "nets": list(t.nets),
                             "pairs": [list(p) for p in t.pairs]}) for t in s.targets]
    out["groups"] = [clean({"name": g.name, "limit": g.limit, "unit": g.unit, "start": g.start, "end": g.end,
                            "reference": g.reference, "confirmed": g.confirmed, "nets": list(g.nets),
                            "pairs": [list(p) for p in g.pairs]}) for g in s.groups]
    out["accepted"] = [{"net": a.net, "layer": a.layer, "x_mm": a.x_mm, "y_mm": a.y_mm, "length_mm": a.length_mm, "reason": a.reason}
                       for a in s.accepted]
    return out
