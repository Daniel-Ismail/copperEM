"""Signal integrity on the Kria K26 devboard (examples/kria-k26): a real board's pairs and buses. The example's tolerances and
limits are assumptions, so the numbers here are what the copper gives, not a statement about the board."""
from dataclasses import replace
from math import hypot

import pytest

from emsolver.io.kicad import load_kicad_pcb
from emsolver.io.kicad_pro import net_classes
from emsolver.project import load_project
from emsolver.si.judge import judge
from emsolver.si.run import run_si
from emsolver.si.suggest import suggest_si
from test_kria_k26 import KRIA, unpack


@pytest.fixture(scope="module")
def project():
    return load_project(KRIA / "kria-k26-signals.project.toml")


@pytest.fixture(scope="module")
def board(project):
    unpack.ensure_board()
    return load_kicad_pcb(project.board_path)


def test_the_example_is_what_the_board_suggests(board, project):
    s = suggest_si(board, {}, net_classes(project.board_path, board.nets))
    found = {t["label"]: t for t in s["targets"]}
    clocks = project.si.targets[0]
    assert found["Clocks_100Ohm pairs"]["ohm"] == clocks.ohm == 100
    assert {tuple(p) for p in found["Clocks_100Ohm pairs"]["pairs"]} == set(clocks.pairs)
    assert set(project.si.targets[1].pairs) <= {tuple(p) for p in s["pairs"]}
    assert ("/Ethernet/MIO[64..77]", "J_SOM240_1", "U30") in {(g["name"], g["start"], g["end"]) for g in s["groups"]}
    assert not any(x.confirmed for x in (*project.si.targets, *project.si.groups))


def test_an_inner_clock_pair_misses_its_100_ohm_and_two_bus_lines_match(board, project):
    clocks, ethernet = project.si.targets[0], project.si.groups[0]
    pair = next(p for p in clocks.pairs if "REFCLK1_C2M" in p[0])
    spec = replace(project.si, targets=(replace(clocks, pairs=(pair,)),),
                   groups=(replace(ethernet, nets=("/Ethernet/MIO64", "/Ethernet/MIO65")),))
    res = run_si(board, spec, {}, net_classes(project.board_path, board.nets), lambda p: None)
    v = judge(board, res)
    clock, bus = v.checks
    assert clock.status == "fail" and clock.z_mean == pytest.approx(120, abs=3)
    assert clock.skew * 1e12 < 1
    assert bus.passed and bus.status == "held"  # inside the limit, but the example confirms nothing
    for r in bus.rows:  # the same length as the plain sum of the net's tracks, less what a path cuts short inside its pads
        t = next(x for x in res.signals if x.nets == r.nets).travels[0]
        tracks = sum(hypot(x.end[0] - x.start[0], x.end[1] - x.start[1]) for x in board.tracks if x.net == r.nets[0])
        assert 0 <= tracks - (t.path.length - t.via_length) < 0.1e-3
    assert all(s.converged for s in res.solved)
