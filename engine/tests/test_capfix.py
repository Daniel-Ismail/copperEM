"""Capacitor help: a changed capacitor keeps clear of everything, its effect is solved, and one that serves another part stays."""
import math

import pytest
import shapely
from shapely.geometry import LineString, Point
from shapely.ops import unary_union

from emsolver import capfix
from emsolver.fixes import CLEARANCE, EDGE
from emsolver.geometry import net_copper, pad_polygon
from emsolver.io.kicad import load_kicad_pcb
from emsolver.pipeline import run_pdn_rail
from emsolver.project import load_project


@pytest.fixture(scope="module")
def demo():
    from pathlib import Path
    p = load_project(Path(__file__).resolve().parents[2] / "examples" / "demo" / "demo.project.toml")
    board, spec = load_kicad_pcb(p.board_path), p.rails[0]
    r = run_pdn_rail(board, spec)
    steps = []
    return board, spec, r, capfix.suggest(board, spec, r, lambda b: run_pdn_rail(b, spec), lambda *a: steps.append(a)), steps


def test_the_gain_is_the_solved_one_and_the_board_is_not_touched(demo):
    board, spec, r, (fixes, together, _), steps = demo
    assert {f.kind for f in fixes} == {"mount", "move"}
    f = fixes[0]
    pads = list(board.pads)
    again = capfix.worst_z(run_pdn_rail(capfix.with_changes(board, [f]), spec))
    assert board.pads == pads
    assert f.worst == (capfix.worst_z(r), pytest.approx(again, rel=1e-9))
    assert all(g.worst[1] < g.worst[0] * (1 - capfix.MIN_GAIN) for g in fixes)
    assert [g.worst[1] for g in fixes] == sorted(g.worst[1] for g in fixes)
    assert together[1] < f.worst[1]
    assert steps[-1][0] == steps[-1][1]


def test_what_is_added_keeps_clear_and_lands_on_its_plane(demo):
    board, spec, r, (fixes, _, _), _ = demo
    planes = dict(zip((spec.net, spec.ref_net), r.plane_layers))
    edge = shapely.Polygon(board.outline)
    for f in fixes:
        new = [(p.net, pad_polygon(p)) for p in f.pads] if f.kind == "move" else []
        new += [(t.net, LineString([t.start, t.end]).buffer(t.width / 2)) for t in f.tracks]
        rings = [(v.net, Point(v.center).buffer(v.diameter / 2)) for v in f.vias]
        for net, g in new + rings:
            assert edge.contains(g.buffer(EDGE * 0.98))
            layers = {f.layer} if (net, g) in new else {c.name for c in board.stackup.copper}
            others = [pad_polygon(p) for p in board.pads
                      if p.ref != f.ref and p.net != net and (layers & set(p.layers) or p.drill)]
            others += [LineString([t.start, t.end]).buffer(t.width / 2) for t in board.tracks if t.net != net and t.layer in layers]
            others += [Point(v.center).buffer(v.diameter / 2) for v in board.vias if v.net != net]
            own = [h for n, h in new if n != net and (net, g) in new[:len(f.pads)] and (n, h) in new[:len(f.pads)] and f.kind == "move"]
            others += [h for n, h in new + rings if n != net and not any(h is o for o in own)]  # the part's own pads: its footprint
            assert unary_union(others).distance(g) >= CLEARANCE * 0.98
        cu = {net: net_copper(board, net)[layer] for net, layer in planes.items()}
        for net, g in rings:
            assert cu[net].buffer(1e-6).contains(g)
        for k, a in enumerate(f.vias):
            assert all(math.dist(a.center, b.center) >= (a.diameter + b.diameter) / 2 + CLEARANCE - 1e-9 for b in f.vias[k + 1:])


def test_a_part_moves_closer_and_off_every_other_part(demo):
    board, _, _, (fixes, _, _), _ = demo
    moved = [f for f in fixes if f.kind == "move"]
    assert moved
    for f in moved:
        assert f.dist[1] <= capfix.CLOSER * f.dist[0]
        body = unary_union([pad_polygon(p) for p in f.pads]).convex_hull
        for ref in {p.ref for p in board.pads} - {f.ref}:
            pads = [p for p in board.pads if p.ref == ref and f.layer in p.layers]
            if pads:
                assert unary_union([pad_polygon(p) for p in pads]).convex_hull.distance(body) >= capfix.BODY_GAP * 0.98


def test_the_output_capacitors_of_the_supply_stay(demo):
    _, _, _, (fixes, _, why), _ = demo
    assert why["C10"] == why["C11"] == "stays"
    assert not {f.ref for f in fixes if f.kind == "move"} & {"C10", "C11"}


def test_every_capacitor_has_a_fix_or_a_reason(demo):
    board, spec, r, (fixes, _, why), _ = demo
    loops = capfix.loops(board, spec, r)
    assert {f.ref for f in fixes} | set(why) == {x.ref for x in loops} and not {f.ref for f in fixes} & set(why)
    assert [x.total for x in loops] == sorted((x.total for x in loops), reverse=True)
    for x in loops:
        assert x.mount + x.planes == pytest.approx(x.total)


def test_no_place_on_another_part(demo):
    board, spec, r, (fixes, _, _), _ = demo
    room = capfix._Room(board, spec, r.plane_layers)
    pads = room.by_ref["C30"]
    free = next(f for f in fixes if f.kind == "move")
    assert room.fits(free.ref, free.pads, free.layer)
    on = room.by_ref["C33"]
    middle = tuple(sum(p.center[k] for p in on) / 2 for k in (0, 1))
    assert not room.fits("C30", capfix._placed(pads, middle, 0), capfix._side(board, "C30", pads))


def test_all_of_them_can_be_done_together(demo):
    _, _, _, (fixes, _, _), _ = demo
    bodies = [unary_union([pad_polygon(p) for p in f.pads]).convex_hull for f in fixes]
    vias = [(k, v) for k, f in enumerate(fixes) for v in f.vias]
    for a in range(len(fixes)):
        for b in range(a + 1, len(fixes)):
            assert bodies[a].distance(bodies[b]) >= capfix.BODY_GAP * 0.98 or {fixes[a].kind, fixes[b].kind} == {"mount"}
    for i, (a, v) in enumerate(vias):
        assert all(math.dist(v.center, w.center) >= (v.diameter + w.diameter) / 2 + CLEARANCE - 1e-9 for b, w in vias[i + 1:] if a != b)
