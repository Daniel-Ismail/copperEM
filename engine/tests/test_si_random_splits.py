"""The plane check on random boards: a trace with a corner over a plane that is whole, or split along a random line."""
import math
import random

import pytest
from shapely.geometry import LineString, Point, box

from emsolver.model import Pad, Zone
from emsolver.si import run
from emsolver.si.spec import si_from_dict
from si_boards import MM, NAMES, board, pad, track

SPEC = si_from_dict({"targets": [{"label": "t", "kind": "single", "ohm": 50, "tol_pct": 10, "nets": ["A"]}]})
PLANE = box(-40, -40, 40, 40)


def outline(poly) -> list:
    """The polygon as KiCad fills it: one outline, its holes joined by slits."""
    out = list(poly.exterior.coords)
    for hole in poly.interiors:
        out += [*hole.coords, out[0]]
    return [(x * MM, y * MM) for x, y in out]


def random_board(rnd: random.Random):
    """(the board, True for a split that the trace crosses clear of its pads, False for a whole plane, else None)."""
    w, a, n = rnd.choice([0.1, 0.15, 0.3]), rnd.uniform(0, math.tau), rnd.uniform(4, 15)
    at = [(0.0, 0.0), (n * math.cos(a), n * math.sin(a))]
    a += rnd.uniform(-1.6, 1.6)
    at.append((at[1][0] + 6 * math.cos(a), at[1][1] + 6 * math.sin(a)))
    slip = rnd.choice([0, 0, 0.004, 0.02])  # the second track need not start where the first ends
    line = LineString(at)
    c, d, gap = line.interpolate(rnd.uniform(0.05, 0.95), normalized=True), rnd.uniform(0, math.pi), rnd.uniform(0.1, 1.0)
    u = (90 * math.cos(d), 90 * math.sin(d))
    slot = LineString([(c.x - u[0], c.y - u[1]), (c.x + u[0], c.y + u[1])]).buffer(gap / 2, cap_style="flat")
    halves = list(PLANE.difference(slot).geoms)
    whole, drilled = rnd.random() < 0.25, rnd.random() < 0.3
    pads = [pad(ref, *q, size=rnd.choice([0.2, 0.5, 1.0])) for ref, q in (("U1", at[0]), ("U2", at[2]))]
    clear, copper = line, [PLANE] if whole else halves
    for p, q in zip(pads, (at[0], at[2])):
        clear = clear.difference(Point(q).buffer(1.3 if drilled else 0.9))
        if drilled:
            copper = [g.difference(Point(q).buffer(p.size[0] / 2 / MM + 0.25)) for g in copper]
    if drilled:
        pads = [Pad(p.ref, p.number, p.net, NAMES, "circle", p.center, p.size, 0.0, drill=0.6 * p.size[0]) for p in pads]
    nets = ["GND", rnd.choice(["GND", "+3V3"])]
    zones = [Zone(net, "In1.Cu", [outline(q)]) for net, g in zip(nets, copper) for q in getattr(g, "geoms", [g])]
    b = board(pads, [track(*at[0], *at[1], w=w), track(at[1][0] + slip, at[1][1], *at[2], w=w)], zones=zones)
    crossed = all(clear.intersection(h).length > 0.1 for h in halves)
    return b, False if whole else True if crossed else None


@pytest.mark.parametrize("seed", range(4))
def test_no_split_is_missed_and_no_whole_plane_is_blamed(seed, monkeypatch):
    # only the plane check: no field is solved
    monkeypatch.setattr(run, "_parallel", lambda work, items, step, report: [None] * len(items))
    monkeypatch.setattr(run, "_spreads", lambda *a: {})
    monkeypatch.setattr(run, "_speeds", lambda *a: {})
    monkeypatch.setattr(run, "_finish", lambda b, sig, *a: sig.breaks.extend(run._breaks(sig.pieces)))
    rnd, seen = random.Random(seed), {True: 0, False: 0, None: 0}
    for k in range(100):
        b, split = random_board(rnd)
        breaks = run.run_si(b, SPEC).signals[0].breaks
        seen[split] += 1
        assert split is None or bool(breaks) == split, (k, breaks)
    assert seen[True] > 40 and seen[False] > 10
