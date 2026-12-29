"""Suggested rail setups (emsolver.suggest): what is read from the board, and what is left for the user to say."""
import importlib.util
from dataclasses import replace
from pathlib import Path

import pytest
from cases import board_with

from emsolver.io.kicad import load_kicad_pcb
from emsolver.model import Footprint, Pad
from emsolver.project import load_project
from emsolver.rpc import Server
from emsolver.classify import classify
from emsolver.suggest import _Parts, is_ground_name, suggest_rails, voltage_from_name

EXAMPLES = Path(__file__).resolve().parents[2] / "examples"


def make(*parts):
    """A board of parts: (ref, value, {pad number: net or (net, pin function)})."""
    pads, fps = [], []
    for ref, value, nets in parts:
        fps.append(Footprint(ref, value, "lib:part", "F.Cu", (0, 0), 0.0))
        for number, n in nets.items():
            net, pin = n if isinstance(n, tuple) else (n, "")
            pads.append(Pad(ref, number, net, ("F.Cu",), "rect", (0, 0), (1e-3, 1e-3), 0.0, pin_function=pin))
    return board_with(pads=pads, footprints=fps)


@pytest.fixture(scope="module")
def kria_board():
    spec = importlib.util.spec_from_file_location("kria_unpack_suggest", EXAMPLES / "kria-k26" / "unpack.py")
    unpack = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(unpack)
    return load_kicad_pcb(unpack.ensure_board())


@pytest.fixture(scope="module")
def kria_parts(kria_board):
    return _Parts(kria_board, classify(kria_board))


def rails_of(board, **kw):
    return {r.net: r for r in suggest_rails(board, **kw)[0]}


# Daniel's case: a connector feeds +VIN, a buck makes +3V3 of it through an inductor, a chip uses it.
BUCK = [("J1", "Conn_01x02", {"1": "+VIN", "2": "GND"}),
        ("U1", "AP62301", {"1": ("+VIN", "VIN"), "2": ("SW", "SW"), "3": ("GND", "GND"), "4": ("+3V3", "VOUT")}),
        ("L1", "2u2", {"1": "SW", "2": "+3V3"}),
        ("C1", "10uF", {"1": "+VIN", "2": "GND"}), ("C2", "22uF", {"1": "+3V3", "2": "GND"}),
        ("R1", "10k", {"1": "+3V3", "2": "NRST"}),
        ("U2", "STM32G431", {"1": ("+3V3", "VDD"), "2": ("+3V3", "VDDA"), "3": ("GND", "VSS"), "4": ("NRST", "NRST")})]


def test_input_rail_is_fed_by_the_connector_and_loaded_by_the_regulator():
    r = rails_of(make(*BUCK))["+VIN"]
    assert (r.source, r.ref_net) == ("J1", "GND")
    assert [(o.ref, o.kind) for o in r.loads if o.ref != r.source] == [("U1", "regulator")]
    assert r.voltage is None and "does not give" in r.voltage_reason


def test_buck_output_comes_from_its_inductor_not_from_the_vout_sense_pin():
    r = rails_of(make(*BUCK))["+3V3"]
    assert (r.source, r.voltage) == ("L1", 3.3)
    assert r.source_reason == "output inductor of regulator U1 (buck: its output pin is on this net, its input pin is on another net)"
    first = r.loads[0]
    assert (first.ref, first.pads, first.likely) == ("U2", 2, True)
    assert not {"C2", "R1", "L1"} & {o.ref for o in r.loads}  # decaps, pull-ups and the inductor are no loads
    assert next(o for o in r.loads if o.ref == "U1").likely is False  # the buck senses its output, it does not load it


def test_a_source_without_a_ground_pad_says_so():
    r = rails_of(make(*BUCK))["+3V3"]
    assert next(o for o in r.sources if o.ref == "L1").on_ref_net is False
    assert next(o for o in rails_of(make(*BUCK))["+VIN"].sources if o.ref == "J1").on_ref_net is True


def returns_of(board, net):
    r = rails_of(board)[net]
    return {o.ref: (o.return_ref, o.return_reason) for o in r.sources}, [o.ref for o in r.returns]


def test_the_return_source_of_a_buck_is_its_regulator():
    sources, options = returns_of(make(*BUCK), "+3V3")
    assert sources["L1"] == ("U1", "regulator that makes this supply")
    assert options == ["U1", "J1"]  # the suggested one first; never a capacitor, a resistor or the load chip
    assert returns_of(make(*BUCK), "+VIN")[0]["J1"] == (None, "")  # J1 has its own ground pad


def test_the_return_source_is_found_behind_links_beads_and_fuses():
    b = make(*BUCK, ("R9", "0R", {"1": "+3V3", "2": "VDD_A"}), ("FB1", "600R", {"1": "VDD_A", "2": "VDD_B"}),
             ("U3", "ADC", {"1": ("VDD_B", "AVDD"), "2": ("GND", "GND")}),
             ("F1", "2A", {"1": "+VIN", "2": "VCC_IN"}), ("U7", "IC", {"1": ("VCC_IN", "VCC"), "2": ("GND", "GND")}))
    assert returns_of(b, "VDD_B")[0]["FB1"][0] == "U1"
    assert returns_of(b, "VCC_IN")[0]["F1"] == ("J1", "the supply enters the board here")


def test_the_return_source_of_a_boost_is_its_regulator():
    b = make(("J1", "Conn", {"1": "+VIN", "2": "GND"}), ("L1", "10uH", {"1": "+VIN", "2": "SW"}),
             ("U1", "TPS61040", {"1": ("SW", "SW"), "2": ("GND", "GND"), "3": ("+VIN", "VIN")}),
             ("D1", "SS34", {"1": ("+12V", "K"), "2": ("SW", "A")}),
             ("U2", "AMP", {"1": ("+12V", "VCC"), "2": ("GND", "GND")}))
    assert returns_of(b, "+12V")[0]["D1"][0] == "U1"


# A boost draws from its input net through the inductor; a buck feeds its output net through it.
def boost(regulator, *more):
    return [("J1", "Conn", {"1": "+VIN", "2": "GND"}), ("L1", "10uH", {"1": "+VIN", "2": "SW"}),
            ("U1", "MT3608", {"1": ("SW", "SW"), "2": ("GND", "GND"), "3": ("FB", "FB"), **regulator}),
            ("U2", "AMP", {"1": ("+12V", "VCC"), "2": ("GND", "GND")}), *more]


D_OUT = ("D1", "SS34", {"1": ("+12V", "K"), "2": ("SW", "A")})


@pytest.mark.parametrize("parts", [
    boost({"5": ("+VIN", "IN")}, D_OUT),
    boost({"5": "+VIN"}, D_OUT),  # no name on the input pin: the diode tells
    boost({"5": ("+VIN", "VIN"), "6": ("+12V", "VOUT")}),  # synchronous: no diode, the input pin tells
    boost({"5": ("VIN_F", "VIN"), "6": ("+12V", "VOUT")}, ("FB1", "600R", {"1": "+VIN", "2": "VIN_F"}))])
def test_the_input_inductor_of_a_boost_is_a_load_and_not_the_source(parts):
    r = rails_of(make(*parts))["+VIN"]
    assert r.source == "J1"
    option = next(o for o in r.sources if o.ref == "L1")
    assert "a load of this net" in option.reason and option.return_ref is None
    loads = {o.ref: o for o in r.loads}
    assert loads["L1"].likely and "input inductor of boost regulator U1" in loads["L1"].reason
    if "U1" in loads:
        assert loads["U1"].likely is False and "flows through L1" in loads["U1"].reason


def test_a_boost_output_is_fed_by_its_diode_or_its_output_pin():
    assert rails_of(make(*boost({"5": ("+VIN", "IN")}, D_OUT)))["+12V"].source == "D1"
    assert rails_of(make(*boost({"5": ("+VIN", "VIN"), "6": ("+12V", "VOUT")})))["+12V"].source == "U1"


def test_a_buck_keeps_its_output_inductor():
    catch = ("D1", "SS34", {"1": ("SW", "K"), "2": ("GND", "A")})
    assert rails_of(make(*BUCK, catch))["+3V3"].source == "L1"
    # a power chip that feeds its own LDO from the rail its buck makes
    pmic = [p if p[0] != "U1" else ("U1", p[1], {**p[2], "5": ("+3V3", "VIN2")}) for p in BUCK]
    assert rails_of(make(*pmic))["+3V3"].source == "L1"


# ---- buck or boost: read from the circuit, asked when the circuit does not say ----------------------------------
def converter(pins, *more, about=""):
    """L1 between +5V and the switch node of U1, whose other pins are given; J1 and U2 are on +5V as well."""
    b = make(("J1", "Conn", {"1": "+5V", "2": "GND"}), ("L1", "10uH", {"1": "+5V", "2": "SW"}),
             ("U1", "XYZ", {"1": ("SW", "SW"), "2": ("GND", "GND"), **pins}),
             ("U2", "MCU", {"1": ("+5V", "VDD"), "2": ("GND", "GND")}),
             ("U3", "AMP", {"1": ("+12V", "VCC"), "2": ("GND", "GND")}), *more)
    return replace(b, footprints=[replace(f, description=about) if f.ref == "U1" else f for f in b.footprints])


def divider(top):
    return [("R1", "100k", {"1": top, "2": "FB"}), ("R2", "10k", {"1": "FB", "2": "GND"})]


FB = {"3": ("FB", "FB")}


@pytest.mark.parametrize("kind,board", [
    ("buck", converter(FB, *divider("+5V"))),
    ("boost", converter(FB, *divider("+12V"))),
    ("buck", converter(FB, ("R1", "100k", {"1": "SENSE", "2": "FB"}), ("R2", "10k", {"1": "FB", "2": "GND"}),
                       ("R3", "0R", {"1": "SENSE", "2": "+5V"}))),  # as the Kria board's U48: a link before the divider
    ("buck", converter({"3": ("+5V", "FB")})),  # fixed output voltage: no divider
    ("buck", converter({}, about="DC-DC Switching Buck Step Down Regulator")),
    ("boost", converter({}, about="2A step-up converter, SOT-23-6")),
    ("buck", converter({}, ("D1", "SS34", {"1": ("SW", "K"), "2": ("GND", "A")}))),
    ("boost", converter({"4": ("VIN_F", "VIN")}, ("R5", "10", {"1": "+5V", "2": "VIN_F"}))),  # RC input filter
    ("boost", converter({"4": ("+5V", "EN"), **FB}, *divider("+12V"))),
])
def test_buck_or_boost_is_read_from_the_circuit(kind, board):
    r = rails_of(board)["+5V"]
    assert r.source == ("L1" if kind == "buck" else "J1")
    assert next(o for o in r.loads if o.ref == "L1").likely is True if kind == "boost" else f"({kind}: " in r.source_reason


@pytest.mark.parametrize("why,board", [
    ("the board does not show it", converter({})),
    ("the board does not show it", converter({"4": ("+12V", "VIN")})),  # may be a boost's separate bias supply
    ("the board does not show it", converter({}, about="Buck-Boost converter")),
    ("the clues disagree", converter({"4": ("+5V", "VIN"), **FB}, *divider("+5V"))),
    ("the clues disagree", converter(FB, *divider("+12V"), about="synchronous buck")),
])
def test_buck_or_boost_is_asked_when_the_circuit_does_not_say(why, board):
    r = rails_of(board)["+5V"]
    assert r.source is None and r.source_reason.startswith(f"is U1 a buck or a boost? ({why}")
    assert r.sources[0].ref == "L1" and r.sources[0].return_ref == "U1"  # the answer "buck" is one pick away
    load = next(o for o in r.loads if o.ref == "L1")
    assert load.likely is False and "only if U1 is a boost" in load.reason


GND2 = {"2": ("GND", "GND")}
LOAD = ("U2", "MCU", {"1": ("+5V", "VDD"), **GND2})


@pytest.mark.parametrize("source,why,parts", [
    # LDO, and a module with its inductor inside: no inductor on the board
    ("U1", "output pin", [("U1", "LDO", {"1": ("+12V", "VIN"), "3": ("+5V", "VOUT"), **GND2})]),
    # 4-switch buck-boost: the inductor sits between two switch pins
    ("U1", "output pin", [("U1", "BB", {"1": ("+12V", "VIN"), "3": ("+5V", "VOUT"), "4": ("A", "SW1"), "5": ("B", "SW2"),
                                        **GND2}), ("L1", "2u2", {"1": "A", "2": "B"})]),
    # the same with external transistors: the controller only senses its output
    ("Q4", "output transistor of regulator U1", [
        ("U1", "BB", {"1": ("+12V", "VIN"), "3": ("+5V", "VOUT"), "4": ("A", "SW1"), "5": ("B", "SW2"), **GND2}),
        ("L1", "2u2", {"1": "A", "2": "B"}), ("Q1", "FET", {"1": "G1", "2": "A", "3": "+12V"}),
        ("Q4", "FET", {"1": "G4", "2": "+5V", "3": "B"})]),
    # SEPIC, flyback
    ("D1", "SEPIC", [("U1", "SEP", {"1": ("+12V", "VIN"), "4": ("A", "SW"), **GND2}), ("L1", "10u", {"1": "+12V", "2": "A"}),
                     ("C1", "1u", {"1": "A", "2": "B"}), ("L2", "10u", {"1": "B", "2": "GND"}),
                     ("D1", "SS34", {"1": ("+5V", "K"), "2": ("B", "A")})]),
    ("D1", "flyback", [("T1", "XFMR", {"1": "+12V", "2": "A", "3": "B", "4": "GND"}),
                       ("D1", "SS34", {"1": ("+5V", "K"), "2": ("B", "A")})]),
])
def test_the_source_of_other_converter_types(source, why, parts):
    r = rails_of(make(("J1", "Conn", {"1": "+12V", "2": "GND"}), ("J2", "Conn", {"1": "+5V", "2": "GND"}), LOAD, *parts))["+5V"]
    assert r.source == source and why in r.source_reason


def test_an_inverting_converter_feeds_its_negative_rail_through_the_diode():
    r = rails_of(make(("J1", "Conn", {"1": "+12V", "2": "GND"}), ("L1", "10u", {"1": "SW", "2": "GND"}),
                      ("U1", "INV", {"1": ("+12V", "VIN"), "3": ("SW", "SW"), **GND2}),
                      ("D1", "SS34", {"1": ("SW", "K"), "2": ("VDD_NEG", "A")}),
                      ("J2", "Conn", {"1": "VDD_NEG", "2": "GND"}),
                      ("U2", "AMP", {"1": ("VDD_NEG", "VEE"), "3": ("VDD_NEG", "V-"), **GND2})))["VDD_NEG"]
    assert r.source == "D1" and "inverting" in r.source_reason
    assert r.sources[0].return_ref == "U1"


def test_each_channel_of_a_dual_buck_is_read_by_its_own_pins():
    b = make(("J1", "Conn", {"1": "+12V", "2": "GND"}), LOAD, ("U3", "IC", {"1": ("+3V3", "VDD"), **GND2}),
             ("U1", "DUAL", {"1": ("+12V", "VIN"), **GND2, "3": ("SA", "SW1"), "4": ("SB", "SW2"), "5": ("+5V", "FB1"),
                             "6": ("+3V3", "FB2")}),
             ("L1", "2u2", {"1": "SA", "2": "+5V"}), ("L2", "2u2", {"1": "SB", "2": "+3V3"}))
    assert (rails_of(b)["+5V"].source, rails_of(b)["+3V3"].source) == ("L1", "L2")


def test_an_open_question_is_also_asked_behind_a_link():
    """J2 may be a load of the converter: neither net may name it as the source."""
    b = converter({}, ("R9", "0R", {"1": "+5V", "2": "+5V_USB"}), ("J2", "USB_A", {"1": "+5V_USB", "2": "GND"}),
                  ("U4", "HUB", {"1": ("+5V_USB", "VDD"), "2": ("GND", "GND")}))
    r = rails_of(b)
    assert r["+5V"].source is None and r["+5V_USB"].source is None
    assert "the part that leads to L1" in r["+5V_USB"].source_reason


def test_an_enable_divider_is_not_taken_for_feedback():
    b = converter({"4": ("EN", "EN"), **FB}, ("R3", "100k", {"1": "+5V", "2": "EN"}), ("R4", "20k", {"1": "EN", "2": "GND"}),
                  *divider("+12V"))
    assert rails_of(b)["+5V"].source == "J1"


def test_the_converters_of_the_kria_board_are_all_bucks(kria_parts):
    """Nine real bucks: the input pin, the feedback divider and the symbol's description say so independently."""
    found = {ref: why for s in kria_parts.fed.values() for ref, (_, why) in s.items() if "output inductor" in why}
    assert len(found) == 9 and not kria_parts.unclear and not kria_parts.drawn
    for ref, why in found.items():
        assert all(c in why for c in ("feedback is taken from this net", "described as a buck", "on another net")), (ref, why)


def test_no_return_source_is_guessed():
    two = make(("J1", "Conn", {"1": "+5V", "2": "GND"}), ("J2", "Conn", {"1": "+5V", "2": "GND"}),
               ("FB1", "600R", {"1": "+5V", "2": "VDD"}), ("U1", "MCU", {"1": ("VDD", "VDD"), "2": ("GND", "GND")}))
    ref, why = returns_of(two, "VDD")[0]["FB1"]
    assert ref is None and "J1, J2" in why
    parts = [p if p[0] != "U1" else ("U1", p[1], {**p[2], "3": ("PGND", "GND")}) for p in BUCK]
    ref, why = returns_of(make(*parts), "+3V3")[0]["L1"]
    assert ref is None and "U1 makes this supply but has no pad on GND" in why


def test_no_current_is_ever_suggested():
    load = rails_of(make(*BUCK))["+3V3"].loads[0]
    assert not any("current" in k or k.endswith("_a") for k in vars(load))


def test_ldo_and_ferrite_bead_are_followed_in_the_direction_of_the_supply():
    b = make(*BUCK, ("FB1", "600R", {"1": "+3V3", "2": "VDD_ANA"}),
             ("U3", "ADC", {"1": ("VDD_ANA", "AVDD"), "2": ("GND", "GND")}),
             ("U4", "AP7340", {"1": ("+3V3", "VIN"), "2": ("+1V8", "VOUT"), "3": ("GND", "GND"), "4": ("+3V3", "EN")}),
             ("U5", "FPGA", {"1": ("+1V8", "VCCAUX"), "2": ("GND", "GND")}))
    r = rails_of(b)
    assert r["VDD_ANA"].source == "FB1" and r["VDD_ANA"].source_reason == "series part from +3V3"
    assert r["+1V8"].source == "U4"
    kinds = {o.ref: o.kind for o in r["+3V3"].loads if o.likely}
    assert kinds == {"U2": "chip", "U4": "regulator", "FB1": "link"}


def test_a_diode_passes_a_supply_only_from_its_anode():
    parts = [("J1", "Conn", {"1": "+VIN", "2": "GND"}), ("U1", "IC", {"1": ("VSYS", "VDD"), "2": ("GND", "GND")})]
    fwd = make(*parts, ("D1", "SS34", {"1": ("VSYS", "K"), "2": ("+VIN", "A")}))
    rev = make(*parts, ("D1", "SS34", {"1": ("+VIN", "K"), "2": ("VSYS", "A")}))
    assert rails_of(fwd)["VSYS"].source == "D1"
    assert rails_of(rev)["VSYS"].source is None


def test_two_possible_supplies_leave_the_choice_to_the_user():
    b = make(("J1", "Conn", {"1": "+5V", "2": "GND"}), ("J2", "Conn", {"1": "+5V", "2": "GND"}),
             ("U1", "MCU", {"1": ("+5V", "VDD"), "2": ("GND", "GND")}))
    r = rails_of(b)["+5V"]
    assert r.source is None and "J1, J2" in r.source_reason
    assert {"J1", "J2"} <= {o.ref for o in r.sources}


def test_signal_pins_on_a_supply_are_listed_but_not_likely_loads():
    b = make(*BUCK, ("U6", "SUPERVISOR", {"1": ("+3V3", "SENSE"), "2": ("GND", "GND")}))
    u6 = next(o for o in rails_of(b)["+3V3"].loads if o.ref == "U6")
    assert u6.likely is False and "SENSE" in u6.reason


def test_a_rail_without_a_load_is_skipped_with_the_reason():
    b = make(("J1", "Conn", {"1": "+5V", "2": "GND"}), ("C1", "1uF", {"1": "+5V", "2": "GND"}))
    rails, skipped = suggest_rails(b)
    assert rails == [] and [(s.net, s.reason) for s in skipped] == [
        ("+5V", "fewer than two parts on it besides capacitors and pull-ups")]


def test_the_class_overrides_decide_which_nets_are_rails():
    b = make(*BUCK)
    assert "+3V3" not in rails_of(b, overrides={"+3V3": "analog"})
    assert "NRST" not in rails_of(b)


@pytest.mark.parametrize("net,volts", [
    ("+3V3", 3.3), ("+0V85_CORE", 0.85), ("/PSU/POE_12V", 12.0), ("VDD_3.3V", 3.3), ("5VSB", 5.0), ("VCC3V3", 3.3),
    ("+3V3A", 3.3), ("1V05", 1.05), ("+VIN", None), ("CH1VDD", None), ("VDD33", None), ("-12V", None), ("0V", None),
    ("5V_TO_3V3", None), ("/sheet_5V/VOUT", None)])
def test_voltage_from_name(net, volts):
    assert voltage_from_name(net)[0] == volts


def test_ground_names():
    assert all(is_ground_name(n) for n in ("GND", "/psu/AGND", "GNDD", "PGND_1", "VSS", "VSSA"))
    assert not any(is_ground_name(n) for n in ("+3V3", "GPIO_LED0", "VSYS"))


def test_demo_board_matches_its_project():
    r = rails_of(load_kicad_pcb(EXAMPLES / "demo" / "demo.kicad_pcb"))["+0V85_CORE"]
    assert (r.source, r.voltage, r.ref_net) == ("U3", 0.85, "GND")
    assert [o.ref for o in r.loads if o.ref != r.source] == ["U1", "U5"]


def test_kria_board_matches_the_hand_made_project(kria_board):
    """The Kria project's rails were set up by hand: every source, voltage and sink of them is found."""
    kria = EXAMPLES / "kria-k26"
    found = rails_of(kria_board)
    for want in load_project(kria / "kria-k26.project.toml").rails:
        got = found[want.net]
        assert (got.source, got.voltage, got.ref_net) == (want.source_ref, want.voltage, want.ref_net)
        assert {ref for ref, _ in want.sinks} <= {o.ref for o in got.loads if o.likely}
    main = found["/Power Supply/DC/DC conventers/DC_MAIN_BUS"]  # three ORed inputs: never guessed
    assert main.source is None and "U56, U57, U58" in main.source_reason
    assert "SH_UP" not in found and "SH_DOWN" not in found  # connector shields


def test_rpc():
    s = Server.__new__(Server)
    s.board = lambda params: make(*BUCK)
    d = s.m_rails_suggest({"board_id": "x"})
    assert {r["net"] for r in d["rails"]} == {"+VIN", "+3V3"}
    assert d["rails"][0]["loads"][0].keys() == {"ref", "value", "kind", "reason", "pads", "on_ref_net", "likely"}
    with pytest.raises(Exception, match="netclasses must be an object"):
        s.m_rails_suggest({"board_id": "x", "netclasses": [1]})
