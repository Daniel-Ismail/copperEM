"""The power tree read from the board (emsolver.power.detect)."""
from dataclasses import replace

import pytest
from test_suggest import BUCK, kria_board, make  # noqa: F401 - kria_board is a fixture

from emsolver.power import in_use, missing
from emsolver.power.detect import detect_tree, open_parts, shunt_ohms
from emsolver.project import RailSpec

DC = "/Power Supply/DC/DC conventers/"


def convs(p):
    return {(c.ref, c.kind, c.in_net, c.input_part, c.out_net, c.output_part, c.sense_ref) for c in p.tree.converters}


def links(p):
    return {(k.ref, k.kind, k.from_net, k.to_net) for k in p.tree.links}


def test_buck_from_a_connector():
    p = detect_tree(make(*BUCK))
    assert (p.tree.supply.ref, p.tree.supply.net, p.tree.ground) == ("J1", "+VIN", "GND")
    assert convs(p) == {("U1", "buck", "+VIN", "U1", "+3V3", "L1", "U1")}  # its VOUT pin senses the output
    c = p.tree.converters[0]
    assert c.voltage == 3.3 and c.eff_min is None and not c.confirmed
    assert missing(p.tree) == ["J1: supply voltage", "U1 (+3V3): efficiency"]


def test_boost_ldo_fuse_and_shunt():
    p = detect_tree(make(
        ("J1", "Conn_01x02", {"1": "+VBAT", "2": "GND"}), ("F1", "2A", {"1": "+VBAT", "2": "+BATT_F"}),
        ("L1", "4u7", {"1": "+BATT_F", "2": "SW"}),
        ("U1", "TPS61023", {"1": ("+BATT_F", "VIN"), "2": ("SW", "SW"), "3": ("GND", "GND"), "4": ("+5V", "VOUT")}),
        ("R1", "R010", {"1": "+5V", "2": "+5V_S"}),
        ("U2", "AP2112", {"1": ("+5V_S", "VIN"), "2": ("GND", "GND"), "3": ("+1V8", "VOUT")}),
        ("U3", "STM32", {"1": ("+1V8", "VDD"), "2": ("GND", "VSS")})))
    assert convs(p) == {("U1", "boost", "+BATT_F", "L1", "+5V", "U1", ""),
                        ("U2", "ldo", "+5V_S", "U2", "+1V8", "U2", "")}
    assert links(p) == {("F1", "link", "+VBAT", "+BATT_F"), ("R1", "link", "+5V", "+5V_S")}
    assert {k.ref: k.r_ohm for k in p.tree.links} == {"F1": None, "R1": 0.01}  # a fuse's resistance is not on the board


def test_ideal_diode_and_load_switch_are_series_parts():
    p = detect_tree(make(
        ("J1", "Conn_01x02", {"1": "+12V_IN", "2": "GND"}),
        ("U1", "LTC4358", {"1": ("+12V_IN", "IN"), "2": ("+12V", "OUT"), "3": ("GND", "GND")}),
        ("U2", "STM32", {"1": ("+12V", "VDD"), "2": ("GND", "VSS")})))
    assert links(p) == {("U1", "link", "+12V_IN", "+12V")} and not p.tree.converters


def test_nothing_that_looks_like_a_supply():
    p = detect_tree(make(("U1", "STM32", {"1": ("+3V3", "VDD"), "2": ("GND", "VSS")})))
    assert p.tree is None and p.supplies == []


@pytest.mark.parametrize("value, ohms", [("10m", 0.01), ("R010", 0.01), ("0R005", 0.005), ("0.02R", 0.02), ("0R", None),
                                         ("10k", None), ("0", None), ("100R", None)])
def test_only_a_printed_shunt_value_is_used(value, ohms):
    assert shunt_ohms(value) == pytest.approx(ohms) if ohms else shunt_ohms(value) is None


def test_kria_chain(kria_board):  # noqa: F811
    p = detect_tree(kria_board)
    assert (p.tree.supply.ref, p.tree.supply.net) == ("J11", "/Power Supply/DC Input/DC_IN")
    bucks = {c.ref: c for c in p.tree.converters if c.kind == "buck"}
    assert set(bucks) == {f"U{n}" for n in range(47, 56)}
    assert {c.in_net for c in bucks.values()} == {DC + "DC_MAIN_BUS"}
    u48 = bucks["U48"]
    assert (u48.out_net, u48.output_part, u48.sense_ref, u48.voltage) == (DC + "SOM_5V_OUT", "L2", "R165", 5.0)
    assert {(c.ref, c.kind) for c in p.tree.converters} - {(r, "buck") for r in bucks} == {("U11", "ldo")}
    by_net = {k.to_net: k for k in p.tree.links}
    assert by_net["SOM_5V0"].ref == "R161" and by_net[DC + "DC_MAIN_BUS"].ref == "U58"
    assert all(k.r_ohm is None for k in p.tree.links if k.kind == "link")
    assert p.alternatives == ["U56 can also feed DC_MAIN_BUS", "U57 can also feed DC_MAIN_BUS"]
    assert {s.ref for s in p.supplies} == {"J11", "PS1", "J8", "J10"}
    poe = detect_tree(kria_board, supply_ref="PS1")  # the isolated converter's output is a supply of its own
    assert poe.tree.supply.net == "/Power Supply/PoE/POE_12V"
    assert {k.ref for k in poe.tree.links if k.to_net == DC + "DC_MAIN_BUS"} == {"U56"}


def test_open_parts_are_what_is_neither_entered_nor_ignored(kria_board):  # noqa: F811
    tree = detect_tree(kria_board).tree
    rail = RailSpec("PS_1V2", 1.2, "R156", [("U17", 0.5)])
    left = {x.label for x in open_parts(kria_board, tree, [rail])}
    assert {"U56 (DC_MAIN_BUS)", "PS1 (GND)", "U17 (PS_3V3)"} <= left and "U17 (PS_1V2)" not in left
    some = replace(tree, ignored=["U56", "U17 (PS_3V3)"])
    assert left - {x.label for x in open_parts(kria_board, some, [rail])} == {"U56 (DC_MAIN_BUS)", "U17 (PS_3V3)"}


def test_only_the_branches_with_a_load_need_values(kria_board):  # noqa: F811
    tree = detect_tree(kria_board).tree
    used, idle = in_use(tree, [RailSpec("PS_1V2", 1.2, "R156", [("U17", 0.5)])])
    assert [c.ref for c in used.converters] == ["U52"] and {k.ref for k in used.links} == {"U58", "R156"}
    assert len(idle) == 9


def _dual():
    """U1 makes +3V3 and +1V8; a ferrite takes +3V3 on to an ADC."""
    return make(("J1", "Conn_01x02", {"1": "+12V", "2": "GND"}),
                ("U1", "PMIC dual buck", {"1": ("+12V", "VIN"), "2": ("SW1", "SW1"), "3": ("SW2", "SW2"), "4": ("GND", "GND"),
                                          "5": ("+3V3", "FB1"), "6": ("+1V8", "FB2")}),
                ("L1", "2u2", {"1": "SW1", "2": "+3V3"}), ("L2", "2u2", {"1": "SW2", "2": "+1V8"}),
                ("U2", "STM32", {"1": ("+3V3", "VDD"), "2": ("GND", "VSS")}),
                ("U3", "FPGA", {"1": ("+1V8", "VDD"), "2": ("GND", "VSS")}),
                ("FB1", "600R", {"1": "+3V3", "2": "+3V3A"}), ("U4", "ADC", {"1": ("+3V3A", "VDD"), "2": ("GND", "VSS")}))


def test_what_is_taken_out_of_the_tree_stays_open():
    b = _dual()
    tree = detect_tree(b).tree
    rail = RailSpec("+3V3", 3.3, "L1", [("U2", 1.0)])
    labels = lambda t, r=(rail,): {x.label for x in open_parts(b, t, list(r))}  # noqa: E731
    assert labels(tree) == {"U3 (+1V8)", "U4 (+3V3A)"}
    one = replace(tree, converters=[c for c in tree.converters if c.out_net == "+3V3"], links=[])
    assert labels(one) == {"U1 (+1V8)", "U3 (+1V8)", "U4 (+3V3A)"}  # the second output, and the loads of nets not in the tree
    off = RailSpec("+1V8", 1.8, "L2", [("U3", 5.0)])
    assert "U3 (+1V8)" in labels(one, (rail, off))  # entered on a rail, but that rail is not solved
    assert labels(replace(one, ignored=["U1 (+1V8)", "U3 (+1V8)", "U4"]), (rail, off)) == set()


def test_a_supply_connector_that_is_also_a_load_is_open():
    b = make(("J1", "Conn_01x03", {"1": "+12V", "2": "GND", "3": "+3V3"}),
             ("U1", "buck", {"1": ("+12V", "VIN"), "2": ("SW", "SW"), "3": ("GND", "GND"), "4": ("+3V3", "VOUT")}),
             ("L1", "2u2", {"1": "SW", "2": "+3V3"}), ("U2", "STM32", {"1": ("+3V3", "VDD"), "2": ("GND", "VSS")}))
    assert {x.label for x in open_parts(b, detect_tree(b).tree, [])} == {"J1 (+3V3)", "U2 (+3V3)"}


def test_nets_with_the_same_short_name_are_ignored_one_by_one():
    b = make(("J1", "Conn_01x02", {"1": "+12V", "2": "GND"}),
             ("U1", "buck", {"1": ("+12V", "VIN"), "2": ("SW", "SW"), "3": ("GND", "GND"), "4": ("/a/VDD", "VOUT")}),
             ("L1", "2u2", {"1": "SW", "2": "/a/VDD"}), ("FB1", "0R", {"1": "/a/VDD", "2": "/b/VDD"}),
             ("U2", "STM32", {"1": ("/a/VDD", "VDD"), "2": ("GND", "VSS"), "3": ("/b/VDD", "VDD")}))
    tree = detect_tree(b).tree
    assert {x.label for x in open_parts(b, tree, [])} == {"U2 (/a/VDD)", "U2 (/b/VDD)"}
    assert [x.label for x in open_parts(b, replace(tree, ignored=["U2 (/a/VDD)"]), [])] == ["U2 (/b/VDD)"]
