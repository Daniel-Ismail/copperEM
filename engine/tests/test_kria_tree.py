"""The power tree on the Kria K26 devboard (examples/kria-k26): nine bucks read from a real board, and rails that share a
ground solved together. The efficiencies, resistances and currents are assumptions of the example, so the numbers show how
the rails act on each other; they are no statement about the real board."""
import math

import pytest

from emsolver.io.kicad import load_kicad_pcb
from emsolver.pipeline import run_power_tree
from emsolver.power import tree_from_dict, tree_to_dict
from emsolver.power.detect import detect_tree, open_parts
from emsolver.project import load_project
from test_kria_k26 import KRIA, unpack

THREE = ("SOM_5V0", "PS_3V3", "PS_1V2")


@pytest.fixture(scope="module")
def project():
    return load_project(KRIA / "kria-k26-power-tree.project.toml")


@pytest.fixture(scope="module")
def board(project):
    unpack.ensure_board()  # the board is stored compressed
    return load_kicad_pcb(project.board_path)


def test_example_tree_is_the_one_read_from_the_board(board, project):
    found = detect_tree(board).tree
    parts = lambda t: {(c.ref, c.kind, c.in_net, c.out_net, c.voltage, c.out_ref, c.sense_ref) for c in t.converters}  # noqa: E731
    assert found.supply.ref == "J11"
    assert parts(found) == parts(project.tree)
    assert sum(c.kind == "buck" for c in found.converters) == 9
    assert {k.ref for k in project.tree.links} <= {k.ref for k in found.links}
    assert all(c.eff_min is None and not c.confirmed for c in found.converters)  # never guessed
    assert tree_from_dict(tree_to_dict(project.tree)) == project.tree
    assert open_parts(board, project.tree, project.rails) == []


def test_rails_that_share_the_ground_lift_each_other(board, project):
    rails = [r for r in project.rails if r.net in THREE]
    res, _ = run_power_tree(board, project.tree, rails)
    alone, _ = run_power_tree(board, project.tree, [r for r in rails if r.net == "PS_1V2"])
    for net in THREE:
        dc, _ = res.rails[net]
        assert dc.converged and dc.passed, net
    rise = res.rails["PS_1V2"][0].tree.loads["U17"].ground_v
    rise_alone = alone.rails["PS_1V2"][0].tree.loads["U17"].ground_v
    assert 1.5e-3 < rise < 1.9e-3
    assert 1.0e-3 < rise_alone < 1.25e-3
    # Kirchhoff: what the converters and the loads put into the ground leaves it at the supply
    loads = sum(a for r in rails for _, a in r.sinks)
    assert math.isclose(res.supply_a, loads + sum(c.ground_a for c in res.converters), rel_tol=1e-6)
