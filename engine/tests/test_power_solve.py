import math
import random
from dataclasses import replace

import numpy as np
import pytest
from tree_board import ohm, tree_board

from emsolver.dc import solve_dc_once
from emsolver.dc.network import Rail, Terminal
from emsolver.dc.return_net import run_return
from emsolver.model import Footprint
from emsolver.notes import UNVALIDATED, Note, severity_of
from emsolver.power import Converter, Link, PowerTree, Supply, TreeError, changed_parts, fingerprint
from emsolver.power import solve as power_solve
from emsolver.power.solve import TreeCollapse, run_tree
from emsolver.project import RailSpec
from emsolver.results import validation_status

MM = 1e-3


def _rail(net, volts, sinks, src="X", **kw):
    return RailSpec(net=net, voltage=volts, source_ref=src, sinks=sinks, **{"budget_pct": 5.0, **kw})


def _one(kind, v_in, v_out, amps, load_x=30 * MM, eff=None, iq=0.0, **kw):
    """J1 at 0 mm, the converter U1 at 40 mm, its load U2 at load_x on the same ground strip."""
    b = tree_board({"VIN": [("J1", 0), ("U1", 40 * MM)], "VOUT": [("U1", 40 * MM), ("U2", load_x)]},
                   sorted([("J1", 0), ("U1", 40 * MM), ("U2", load_x)], key=lambda t: t[1]))
    c = Converter("U1", kind, "VIN", "VOUT", v_out, eff, eff, iq, confirmed=True)
    return b, PowerTree(Supply("J1", "VIN", v_in), "GND", [c]), [_rail("VOUT", v_out, [("U2", amps)], **kw)]


def _load(res, net="VOUT", ref="U2"):
    return res.rails[net][0].tree.loads[ref]


@pytest.mark.parametrize("kind, v_in, v_out, eff", [("ldo", 5.0, 3.3, None), ("buck", 12.0, 3.3, 0.9),
                                                    ("boost", 5.0, 12.0, 0.9)])
def test_one_converter_matches_the_hand_calculation(kind, v_in, v_out, eff):
    b, tree, rails = _one(kind, v_in, v_out, 1.0, eff=eff)
    res = run_tree(b, tree, rails)
    r_in, r_out = ohm(0, 40 * MM), ohm(40 * MM, 30 * MM)
    r_far, r_near = ohm(0, 30 * MM), ohm(30 * MM, 40 * MM)  # ground strip J1..U2..U1
    # the load is between J1 and U1: the current from U1 to J1 through the plane is I_in - I_out, from U2 it is I_out
    v = v_in
    for _ in range(200):  # the operating point by hand
        i_in = 1.0 if kind == "ldo" else v_out / (eff * v)
        gnd_u1 = r_far * i_in + r_near * (i_in - 1.0)
        v = v_in - r_in * i_in - gnd_u1
    assert res.converters[0].i_in == pytest.approx(i_in, rel=0.01)
    assert res.converters[0].v_in == pytest.approx(v, rel=0.01)
    assert res.supply_a == pytest.approx(i_in, rel=0.01)
    assert res.converters[0].ground_a == pytest.approx(i_in - 1.0, abs=0.01)
    rise = -r_near * (i_in - 1.0)
    _, ret = res.rails["VOUT"]
    assert ret.load_rise_v["U2"] == pytest.approx(rise, abs=0.01 * abs(r_near))
    # a rise counts, a ground below the converter's own does not
    assert _load(res).total_v == pytest.approx(r_out * 1.0 + max(rise, 0.0), rel=0.01)


def test_inverting_converter_ground_current():
    """|V| lost at the load of a negative output: its current leaves the ground at the load and comes back at U1."""
    b, tree, rails = _one("buck-boost", 12.0, -5.0, 1.0, eff=0.9)
    case = power_solve._Model(b, tree, rails)
    assert case.sign == [1.0, -1.0]
    assert case.injected(np.array([1.0, 0.5])) == {"U2": -1.0, "U1": 1.5}
    units = {n: power_solve._unit(b, n, tree.feeder_ref(n), case.terminals(n), 0.1 * MM, 20.0, None)[0]
             for n in case.nets}
    g = power_solve._unit(b, "GND", "J1", case.ground_terminals(), 0.1 * MM, 20.0, None)[0]
    _, _, ground, _ = power_solve._Copper(case, units, g).loss("VOUT", "U2", "U2")
    # 1 A of load: 1 A along the 10 mm from U1 to U2, so U2 is below U1, and a negative rail loses that much
    assert ground[0, 0] == pytest.approx(ohm(30 * MM, 40 * MM), rel=0.01)


def test_current_balance_at_the_supply():
    b, tree, rails = _two_bucks()
    res = run_tree(b, tree, rails)
    into = 2.0 + 1.0 + sum(c.ground_a for c in res.converters)
    assert into == pytest.approx(res.supply_a, rel=1e-4)
    assert abs(res.ground.i_source) == pytest.approx(res.supply_a, rel=1e-4)


def test_own_rail_with_no_input_current_is_todays_return():
    b, tree, rails = _one("buck", 1e9, 1.0, 2.0, eff=1.0, gnd_in_budget=True)
    res = run_tree(b, tree, rails)
    alone, why = run_return(b, replace(rails[0], source_ref="U1"))
    assert why is None
    assert res.rails["VOUT"][1].load_rise_v["U2"] == pytest.approx(alone.load_rise_v["U2"], rel=1e-3)


def _two_bucks(**kw):
    """Two bucks: UA at 30 mm with its load LA at 10 mm, UB at 50 mm with its load LB at 40 mm, J1 at 0."""
    b = tree_board({"VIN": [("J1", 0), ("UA", 30 * MM), ("UB", 50 * MM)],
                    "VA": [("LA", 10 * MM), ("UA", 30 * MM)], "VB": [("LB", 40 * MM), ("UB", 50 * MM)]},
                   [("J1", 0), ("LA", 10 * MM), ("UA", 30 * MM), ("LB", 40 * MM), ("UB", 50 * MM)])
    cs = [Converter("UA", "buck", "VIN", "VA", 1.8, 0.85, 0.95, confirmed=True),
          Converter("UB", "buck", "VIN", "VB", 3.3, 0.85, 0.95, confirmed=True)]
    return b, PowerTree(Supply("J1", "VIN", 5.0), "GND", cs), [
        _rail("VA", 1.8, [("LA", 2.0)], **kw), _rail("VB", 3.3, [("LB", 1.0)], **kw)]


def _exact(b, tree, rails, amps, eff):
    """One operating point solved on its own (no unit solves): {(net, load): loss with the ground's help}."""
    v = {c.ref: 5.0 for c in tree.converters}
    out = {}
    for _ in range(6):
        i_in = {c.ref: c.voltage * amps[c.out_net] / (eff[c.ref] * v[c.ref]) for c in tree.converters}
        vin = solve_dc_once(b, Rail("VIN", Terminal("J1", voltage=0.0), [Terminal(r, i) for r, i in i_in.items()]), 0.1 * MM)
        load = {"VA": "LA", "VB": "LB"}
        sinks = [Terminal(load[n], a) for n, a in amps.items()]
        sinks += [Terminal(c.ref, i_in[c.ref] - amps[c.out_net]) for c in tree.converters]
        g = solve_dc_once(b, Rail("GND", Terminal("J1", voltage=0.0), sinks), 0.1 * MM)
        v = {r: 5.0 - vin.load_drops[r] - g.load_drops[r] for r in v}
    for c in tree.converters:
        n = c.out_net
        s = solve_dc_once(b, Rail(n, Terminal(c.ref, voltage=0.0), [Terminal(load[n], amps[n])]), 0.1 * MM)
        out[n] = s.load_drops[load[n]] + max(0.0, g.load_drops[load[n]] - g.load_drops[c.ref])
    return out


def test_no_load_combination_exceeds_the_bound():
    b, tree, rails = _two_bucks()
    res = run_tree(b, tree, rails)
    bound = {n: res.rails[n][0].tree.worst.total_v for n in ("VA", "VB")}
    rng = random.Random(1)
    cases = [({"VA": rng.choice([0, 2.0, rng.uniform(0, 2)]), "VB": rng.choice([0, 1.0, rng.uniform(0, 1)])},
              {"UA": rng.uniform(0.85, 0.95), "UB": rng.uniform(0.85, 0.95)}) for _ in range(12)]
    seen = {"VA": 0.0, "VB": 0.0}
    for amps, eff in cases + [({"VA": 2.0, "VB": 0.0}, {"UA": .95, "UB": .95}), ({"VA": 2.0, "VB": 1.0}, {"UA": .85, "UB": .85})]:
        for n, loss in _exact(b, tree, rails, amps, eff).items():
            assert loss <= bound[n] * (1 + 2e-3), (n, amps, eff)
            seen[n] = max(seen[n], loss)
    assert all(bound[n] <= seen[n] * 1.05 for n in bound)  # and it is not a loose one


def test_worst_case_is_not_always_full_load():
    """LA is between the supply and both bucks: UB's current out of the plane passes LA the other way, so LA's ground is
    worst with LB off."""
    b, tree, rails = _two_bucks()
    x = _load(run_tree(b, tree, rails), "VA", "LA")
    alone = _load(run_tree(b, tree, [rails[0], replace(rails[1], sinks=[("LB", 0.0)])]), "VA", "LA")
    held = _load(run_tree(b, tree, [rails[0], replace(rails[1], sink_min={"LB": 1.0})]), "VA", "LA")
    assert x.total_v == pytest.approx(alone.total_v, rel=2e-3) or x.total_v == pytest.approx(held.total_v, rel=2e-3)
    assert max(alone.total_v, held.total_v) <= x.total_v * (1 + 1e-6)
    if alone.total_v > held.total_v:
        assert x.at_min == ("LB (VB)",)


def test_constant_power_matches_the_quadratic_formula():
    """A resistor R in front of a converter asking for P: V_in = (V0 + sqrt(V0^2 - 4 R P)) / 2."""
    b, tree, rails = _fused("buck", 5.0, 1.0, 5.0, eff=0.8)
    res = run_tree(b, tree, rails)
    r = 0.4 + ohm(0, 5 * MM) + ohm(5 * MM, 40 * MM)
    # ground: U1 sits I_in * R(0..40) - I_out * R(30..40) above J1
    v0 = 5.0 + 5.0 * ohm(30 * MM, 40 * MM)
    r += ohm(0, 40 * MM, between=1)
    p = 5.0 / 0.8
    assert res.converters[0].v_in == pytest.approx((v0 + math.sqrt(v0 * v0 - 4 * r * p)) / 2, rel=2e-3)
    assert res.links == [{"ref": "F1", "to_net": "VSYS", "i": pytest.approx(res.converters[0].i_in),
                          "drop_v": pytest.approx(0.4 * res.converters[0].i_in)}]


def _with_link(tree, r, **kw):
    c = replace(tree.converters[0], in_net="VSYS")
    return replace(tree, converters=[c], links=[Link("F1", "VIN", "VSYS", r, confirmed=True, **kw)])


def _fused(*a, r=0.4, link=None, **kw):
    """_one with a fuse F1 at 5 mm between J1 (VIN) and U1 (VSYS)."""
    _, tree, rails = _one(*a, **kw)
    b = tree_board({"VIN": [("J1", 0), ("F1", 5 * MM)], "VSYS": [("F1", 5 * MM), ("U1", 40 * MM)],
                    "VOUT": [("U2", 30 * MM), ("U1", 40 * MM)]}, [("J1", 0), ("U2", 30 * MM), ("U1", 40 * MM)])
    return b, _with_link(tree, r, **(link or {})), rails


def test_collapse_is_named_and_gives_no_voltage():
    b, tree, rails = _fused("buck", 5.0, 1.0, 5.0, eff=0.8, r=2.0)
    with pytest.raises(TreeCollapse, match=r"U1 \(VSYS\) is too resistive"):
        run_tree(b, tree, rails)


def test_missing_values_are_all_named():
    b, tree, rails = _fused("buck", 5.0, 1.0, 1.0, r=None)
    with pytest.raises(TreeError, match=r"U1 \(VOUT\): efficiency; F1 \(VSYS\): resistance"):
        run_tree(b, tree, rails)


def test_diode_and_fuse_count_in_the_rail_behind_them():
    """A rail behind a fuse and one behind a diode, no converter: loss = copper + R I + Vf, the ground's 0 V is J1."""
    b = tree_board({"VIN": [("J1", 0), ("D1", 5 * MM)], "VSYS": [("D1", 5 * MM), ("U2", 30 * MM)]},
                   [("J1", 0), ("U2", 30 * MM)])
    tree = PowerTree(Supply("J1", "VIN", 5.0), "GND",
                     links=[Link("D1", "VIN", "VSYS", 0.01, "diode", 0.35, confirmed=True)])
    x = _load(run_tree(b, tree, [_rail("VSYS", 5.0, [("U2", 2.0)])]), "VSYS")
    copper = 2 * (ohm(0, 5 * MM) + ohm(5 * MM, 30 * MM))
    assert x.links_v == pytest.approx(0.37)
    assert x.copper_v == pytest.approx(copper, rel=0.01)
    assert x.ground_v == pytest.approx(2 * ohm(0, 30 * MM), rel=0.01)
    assert x.total_v == pytest.approx(x.copper_v + x.links_v + x.ground_v)
    assert x.thin_copper_v == pytest.approx(0.37 + (x.copper_v + x.ground_v) / 0.9)  # copper only, not the diode


def test_sense_point_takes_its_part_of_the_drop_off():
    """Feedback taken at R1, 10 mm down the output strip: only the copper behind it counts. With the sense at the far load,
    the near one sits above the set voltage and that fails too when it is more than the budget."""
    def solve(sense, budget_pct=5.0):
        b = tree_board({"VIN": [("J1", 0), ("U1", 40 * MM)],
                        "VOUT": [("U1", 40 * MM), ("R1", 50 * MM), ("U2", 70 * MM), ("R2", 80 * MM), ("U3", 90 * MM)]},
                       [("J1", 0), ("U1", 40 * MM), ("U2", 70 * MM), ("U3", 90 * MM)], w_gnd=200 * MM)
        c = Converter("U1", "buck", "VIN", "VOUT", 1.0, 0.9, 0.9, sense_ref=sense, confirmed=True)
        return run_tree(b, PowerTree(Supply("J1", "VIN", 5.0), "GND", [c]),
                        [_rail("VOUT", 1.0, [("U2", 0.5), ("U3", 1.0)], budget_pct=budget_pct)])
    at_pads, near = _load(solve("")), _load(solve("R1"))
    assert at_pads.copper_v - near.copper_v == pytest.approx(1.5 * ohm(40 * MM, 50 * MM), rel=0.03)
    far = solve("R2", budget_pct=0.2)
    x = _load(far)
    assert x.total_v < 0.002 < x.above_v  # U3 alone at 1 A: R2 is 10 mm of 1 A below U2
    assert x.above_v == pytest.approx(ohm(70 * MM, 80 * MM), rel=0.05)
    assert not far.rails["VOUT"][0].passed


def test_converter_without_headroom_fails_its_rail():
    b, tree, rails = _fused("ldo", 3.4, 3.3, 1.0, r=0.2)
    dc, _ = run_tree(b, tree, rails).rails["VOUT"]
    assert dc.passed is False and "cannot hold its output" in dc.tree.problems[0]


def test_what_is_not_complete_is_not_signed_off():
    b, tree, rails = _one("ldo", 5.0, 3.3, 1.0)
    tree = replace(tree, converters=[replace(tree.converters[0], confirmed=False)])
    dc, _ = run_tree(b, tree, rails, open_parts=["U9"]).rails["VOUT"]
    held = [str(w) for w in dc.warnings if severity_of(w) == UNVALIDATED]
    assert any("not confirmed: U1" in w for w in held) and any("U9 not entered" in w for w in held)


def test_a_typed_converter_current_is_replaced():
    b, tree, rails = _one("ldo", 5.0, 3.3, 1.0)
    res = run_tree(b, tree, [*rails, _rail("VIN", 5.0, [("U1", 7.0)], src="J1")])
    assert res.supply_a == pytest.approx(1.0)
    x = _load(res, "VIN", "U1")
    assert x.calculated and x.copper_v == pytest.approx(ohm(0, 40 * MM), rel=0.01)
    assert any("U1 on VIN" in w for w in res.warnings)


def test_part_on_two_rails_has_one_ground_terminal():
    """U2 on both outputs: its ground carries both currents and each rail sees the same rise."""
    b = tree_board({"VIN": [("J1", 0), ("U1", 10 * MM)], "VA": [("U1", 10 * MM), ("U2", 40 * MM)],
                    "VB": [("U1", 10 * MM), ("U2", 40 * MM)]}, [("J1", 0), ("U1", 10 * MM), ("U2", 40 * MM)])
    cs = [Converter("U1", "ldo", "VIN", n, v, confirmed=True) for n, v in (("VA", 1.8), ("VB", 3.3))]
    res = run_tree(b, PowerTree(Supply("J1", "VIN", 5.0), "GND", cs),
                   [_rail("VA", 1.8, [("U2", 1.0)]), _rail("VB", 3.3, [("U2", 0.5)])])
    for n in ("VA", "VB"):
        assert _load(res, n).ground_v == pytest.approx(1.5 * ohm(10 * MM, 40 * MM), rel=0.01)


def test_mesh_check_adds_the_sizes_of_both_changes():
    b, tree, rails = _one("buck", 12.0, 3.3, 1.0, eff=0.9)
    m = power_solve._Model(b, tree, rails)

    def copper(k_vout, k_gnd):
        u = lambda ref, k: power_solve._Unit(1e-4, {ref: np.array([0])}, [f"{ref}.1"], {ref: 0}, np.array([[k]]))
        g = power_solve._Unit(1e-4, {"U2": np.array([0]), "U1": np.array([1])}, ["U2.1", "U1.1"], {"U2": 0, "U1": 1},
                              np.array([[k_gnd, 0.0], [0.0, 0.0]]))
        return power_solve._Copper(m, {"VIN": u("U1", 0.0), "VOUT": u("U2", k_vout)}, g)
    x = {"i": np.array([1.0, 0.3]), "p": 0, "q": 0}
    assert power_solve._change(copper(0.010, 0.002), copper(0.011, 0.001), ("VOUT", "U2"), "U2", x) == pytest.approx(
        (0.001, 0.001))


def test_headroom_counts_the_drop_inside_the_sense_loop():
    """Sensed at the load behind 0.5 Ohm, the LDO must make 3.8 V at its pads: 3.5 V in is not enough."""
    b = tree_board({"VIN": [("J1", 0), ("U1", 20 * MM)], "VO": [("U1", 20 * MM), ("F1", 30 * MM)],
                    "VL": [("F1", 30 * MM), ("U2", 40 * MM)]}, [("J1", 0), ("U1", 20 * MM), ("U2", 40 * MM)], w_gnd=50 * MM)
    def solve(v_in):
        c = Converter("U1", "ldo", "VIN", "VO", 3.3, sense_ref="U2", confirmed=True)
        tree = PowerTree(Supply("J1", "VIN", v_in), "GND", [c], [Link("F1", "VO", "VL", 0.5, confirmed=True)])
        return run_tree(b, tree, [_rail("VL", 3.3, [("U2", 1.0)])]).rails["VL"][0]
    low = solve(3.5)
    assert low.passed is False and "up to 3.8" in low.tree.problems[0] and "3.3 V at the sense point" in low.tree.problems[0]
    assert solve(4.5).passed is True


def test_a_diode_in_the_sense_loop_is_no_credit_to_a_load_in_front_of_it():
    """5.0 V regulated behind D1: U3 in front of it is at 5.5 V with D1 loaded, and near 5.0 V when it is not."""
    b = tree_board({"VIN": [("J1", 0), ("U1", 20 * MM)], "VO": [("U1", 20 * MM), ("U3", 25 * MM), ("D1", 30 * MM)],
                    "VL": [("D1", 30 * MM), ("U2", 40 * MM)]},
                   [("J1", 0), ("U1", 20 * MM), ("U3", 25 * MM), ("U2", 40 * MM)], w=20 * MM, w_gnd=50 * MM)
    c = Converter("U1", "buck", "VIN", "VO", 5.0, 0.9, 0.9, sense_ref="U2", confirmed=True)
    tree = PowerTree(Supply("J1", "VIN", 12.0), "GND", [c], [Link("D1", "VO", "VL", 0.0, "diode", 0.5, confirmed=True)])
    dc = run_tree(b, tree, [_rail("VO", 5.5, [("U3", 0.1)]), _rail("VL", 5.0, [("U2", 1.0)])]).rails["VO"][0]
    assert dc.tree.loads["U3"].total_v >= 0.5 and dc.passed is False


def test_two_converters_at_one_input_part_do_not_depend_on_their_order():
    b = tree_board({"VIN": [("J1", 0), ("U1", 20 * MM)], "VA": [("U1", 20 * MM), ("LA", 60 * MM)],
                    "VB": [("LB", 15 * MM), ("U1", 20 * MM)]},
                   [("J1", 0), ("DB", 5 * MM), ("LB", 15 * MM), ("U1", 20 * MM), ("LA", 60 * MM), ("DA", 80 * MM)])
    a = Converter("U1", "boost", "VIN", "VA", 9.0, 0.9, 0.9, ground_ref="DA", confirmed=True)
    c = Converter("U1", "boost", "VIN", "VB", 9.0, 0.9, 0.9, ground_ref="DB", confirmed=True)
    rails = [_rail("VA", 9.0, [("LA", 0.3)]), _rail("VB", 9.0, [("LB", 0.3)]), _rail("VIN", 5.0, [("U1", 1.0)])]
    got = [_load(run_tree(b, PowerTree(Supply("J1", "VIN", 5.0), "GND", o), rails), "VIN", "U1").total_v
           for o in ([a, c], [c, a])]
    assert got[0] == pytest.approx(got[1])


def test_a_confirmed_part_that_changed_on_the_board_asks_again():
    b, tree, rails = _one("ldo", 5.0, 3.3, 1.0)
    tree = replace(tree, converters=[replace(c, fingerprint=fingerprint(b, c)) for c in tree.converters])
    held = lambda x: [str(w) for w in run_tree(x, tree, rails).rails["VOUT"][0].warnings if severity_of(w) == UNVALIDATED]  # noqa: E731
    assert held(b) == [] and changed_parts(b, tree) == []
    other = replace(b, footprints=[*b.footprints, Footprint("U1", "another LDO", "SOT23", "F.Cu", (0, 0), 0.0)])
    assert held(other) == ["changed on the board since confirmed in the power tree: U1"]


def test_a_bad_fill_anywhere_on_the_tree_holds_every_rail_of_it():
    b, tree, rails = _fused("ldo", 5.0, 3.3, 1.0, r=0.01)
    dc, ret = run_tree(b, tree, rails).rails["VOUT"]
    note = Note("zone of VSYS on F.Cu has no fill", UNVALIDATED, "VSYS")
    assert "no fill" in validation_status({"VOUT": dc}, {}, [note])
    assert validation_status({"VOUT": dc}, {}, [Note("zone of X has no fill", UNVALIDATED, "X")]) == "validated"
