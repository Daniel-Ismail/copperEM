"""Suggestions from names and net classes: each with its reason, nothing filled in that the board does not say."""

import json
from dataclasses import replace

from si_boards import board, pad, track

from emsolver.io.kicad_pro import net_classes
from emsolver.model import Footprint
from emsolver.si.suggest import pairs_of, resistance, suggest_si


def test_pairs_by_name():
    assert pairs_of(["A_P", "A_N", "USB_DP", "USB_DM", "D+", "D-", "CLKP", "CLKN", "STOP", "/x/TX_C_P", "/x/TX_C_N"]) == [
        ("A_P", "A_N"), ("USB_DP", "USB_DM"), ("D+", "D-"), ("CLKP", "CLKN"), ("/x/TX_C_P", "/x/TX_C_N")]


def test_resistance():
    got = [resistance(v) for v in ("22", "22R", "4R7", "0R", "33 ohm", "R_22R_0402", "49.9", "10k", "4k7", "R_10k_0402", "100n", "")]
    assert got == [22, 22, 4.7, 0, 33, 22, 49.9, None, None, None, None, None]


def test_net_classes_from_the_kicad_project(tmp_path):
    f = tmp_path / "b.kicad_pro"
    f.write_text(json.dumps({"net_settings": {"netclass_assignments": {"X": "Fixed", "Y": ["A", "B"]}, "netclass_patterns": [
        {"netclass": "DDR_50R", "pattern": "DDR_*"}, {"netclass": "Late", "pattern": "DDR_D?"}, {"netclass": "Odd", "pattern": "N[0]"}]}}))
    nets = ["DDR_D0", "X", "Y", "N[0]", "N0", "Z"]
    assert net_classes(tmp_path / "b.kicad_pcb", nets) == {"DDR_D0": "DDR_50R", "X": "Fixed", "Y": "A", "N[0]": "Odd"}
    f.write_text("{ not json")
    assert net_classes(tmp_path / "b.kicad_pcb", nets) == {} == net_classes(tmp_path / "none.kicad_pcb", nets)


def bus(n=4):
    pads = [pad(r, x, k, f"D{k}", number=str(k)) for k in range(n) for r, x in (("U1", 0), ("U2", 20))]
    return board([*pads, pad("U1", 0, 9, "GND", number="99")], [track(0, k, 20, k, f"D{k}") for k in range(n)])


def test_a_bus_is_a_group_without_a_limit():
    (g,) = suggest_si(bus())["groups"]
    assert g["name"] == "D[0..3]" and g["nets"] == ["D0", "D1", "D2", "D3"] and (g["start"], g["end"]) == ("U1", "U2")
    assert "limit" not in g and "U1 to U2" in g["reason"]


def test_an_impedance_only_where_the_class_name_states_it():
    b = bus()
    t = suggest_si(b, None, {"D0": "Bus_50Ohm", "D1": "Bus_50Ohm", "D2": "Fast", "D3": "Clocks_100Ohm"})["targets"]
    assert [(x["label"], x["ohm"], x["nets"]) for x in t] == [
        ("Bus_50Ohm", 50, ["D0", "D1"]), ("Fast", None, ["D2"]), ("Clocks_100Ohm", None, ["D3"])]  # 100 ohm means a pair
    assert "50 ohm" in t[0]["reason"] and all("tol_pct" not in x for x in t)


def with_part(value, ref="C1", far="U2", pads=()):
    p = [pad("U1", 0, 0, "A_P"), pad("U1", 0, 1, "X", number="2"), pad("U1", 0, 2, "Y", number="3"), pad(ref, 9, 0, "A_P"),
         pad(ref, 10, 0, "B", number="2"), pad(far, 20, 0, "B"), pad(far, 20, 1, "X", number="2"), pad(far, 20, 2, "Y", number="3")]
    b = board([*p, *pads], [track(0, 0, 9, 0, "A_P"), track(10, 0, 20, 0, "B")])
    return replace(b, footprints=[Footprint(ref, value, "", "F.Cu", (0, 0), 0.0)])


def test_series_parts():
    assert [s["ref"] for s in suggest_si(with_part("100nF"))["series"]] == ["C1"]
    assert [s["ref"] for s in suggest_si(with_part("22R", "R1"))["series"]] == ["R1"]
    assert suggest_si(with_part("10k", "R1"))["series"] == []


def test_a_termination_across_a_pair_is_no_series_part():
    p = [pad(r, x, y, n, number=str(k)) for r, x in (("U1", 0), ("U2", 20)) for k, (y, n) in enumerate(((0, "A_P"), (1, "A_N"), (2, "X")))]
    b = board([*p, pad("R1", 10, 0, "A_P"), pad("R1", 10, 1, "A_N", number="2")], [track(0, 0, 20, 0, "A_P"), track(0, 1, 20, 1, "A_N")])
    s = suggest_si(replace(b, footprints=[Footprint("R1", "50", "", "F.Cu", (0, 0), 0.0)]))
    assert s["series"] == [] and s["pairs"] == [["A_P", "A_N"]]
