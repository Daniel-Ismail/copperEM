from pathlib import Path

import pytest
from cases import board_with, board_with_nets

from emsolver.classify import classify
from emsolver.io.kicad import load_kicad_pcb
from emsolver.model import Footprint, Pad

DEMO_B = load_kicad_pcb(Path(__file__).resolve().parents[2] / "examples" / "demo" / "demo.kicad_pcb")


@pytest.mark.parametrize("net,cls", [("+0V85_CORE", "power"), ("USB_D_P", "high_speed"), ("DDR_DQ0", "high_speed"),
                                     ("RF_ANT", "rf"), ("ADC_IN0", "analog"), ("GPIO_LED0", "low_speed"),
                                     ("+3V3", "power"), ("VBAT", "power"), ("PCIE_TX0_N", "high_speed")])
def test_rules(net, cls):
    assert classify(board_with_nets([net]))[net].cls == cls


def test_override_wins_and_is_confirmed():
    c = classify(board_with_nets(["GPIO_LED0"]), {"GPIO_LED0": "high_speed"})["GPIO_LED0"]
    assert c.cls == "high_speed" and c.confirmed and c.rule == 0


def test_rule_results_are_unconfirmed_with_reason():
    c = classify(board_with_nets(["DDR_DQ0"]))["DDR_DQ0"]
    assert not c.confirmed and c.rule == 4 and "DDR" in c.reason


def test_demo_switch_node_and_ground_plane():
    c = classify(DEMO_B)
    assert c["SW_CORE"].cls == "switching" and "U3" in c["SW_CORE"].reason
    assert c["GND"].cls == "power"
    assert c["+0V85_CORE"].cls == "power"


def test_swdio_on_mcu_is_not_switching():
    pads = [Pad("U7", "23", "SWDIO", ("F.Cu",), "rect", (0, 0), (0.3e-3, 0.3e-3), 0.0, pin_function="SWDIO")]
    fps = [Footprint("U7", "STM32G431", "Package_QFP:LQFP-48", "F.Cu", (0, 0), 0.0)]
    assert classify(board_with(pads=pads, footprints=fps))["SWDIO"].cls == "low_speed"


def test_switch_pin_into_an_inductor_is_a_switch_node_whatever_the_regulator_is_called():
    """The Kria K26 devboard's bucks (AP62301, ...) match no regulator name; their SW pin feeds an inductor."""
    pads = [Pad("U49", "2", "/PSU/SW_PS_3V3", ("F.Cu",), "rect", (0, 0), (0.3e-3, 0.3e-3), 0.0, pin_function="SW"),
            Pad("L3", "1", "/PSU/SW_PS_3V3", ("F.Cu",), "rect", (1e-3, 0), (1e-3, 1e-3), 0.0),
            Pad("L3", "2", "PS_3V3_OUT", ("F.Cu",), "rect", (3e-3, 0), (1e-3, 1e-3), 0.0)]
    fps = [Footprint("U49", "AP62301_TSOT", "lib:TSOT23-6", "F.Cu", (0, 0), 0.0),
           Footprint("L3", "L_2u2_6.1A_XEL4030", "lib:L_Coilcraft-XEL4030", "F.Cu", (2e-3, 0), 0.0)]
    c = classify(board_with(pads=pads, footprints=fps))["/PSU/SW_PS_3V3"]
    assert c.cls == "switching" and c.rule == 1 and "U49.2" in c.reason and "L3" in c.reason


def test_switch_pin_without_an_inductor_or_regulator_is_not_a_switch_node():
    pads = [Pad("U9", "4", "BTN", ("F.Cu",), "rect", (0, 0), (0.3e-3, 0.3e-3), 0.0, pin_function="SW"),
            Pad("R4", "1", "BTN", ("F.Cu",), "rect", (1e-3, 0), (1e-3, 1e-3), 0.0)]
    fps = [Footprint("U9", "AP3012", "lib:SOT-23-5", "F.Cu", (0, 0), 0.0),
           Footprint("R4", "10k", "lib:R_0402", "F.Cu", (1e-3, 0), 0.0)]
    assert classify(board_with(pads=pads, footprints=fps))["BTN"].cls != "switching"


def test_rf_by_connector_footprint():
    pads = [Pad("J3", "1", "ANT_FEED", ("F.Cu",), "rect", (0, 0), (1e-3, 1e-3), 0.0)]
    fps = [Footprint("J3", "U.FL", "Connector_Coaxial:U.FL_Hirose_U.FL-R-SMT-1_Vertical", "F.Cu", (0, 0), 0.0)]
    assert classify(board_with(pads=pads, footprints=fps))["ANT_FEED"].cls == "rf"


@pytest.mark.parametrize("kc,cls", [("Power", "power"), ("+5V_rails", "power"), ("SW_nodes", "switching"),
                                    ("RF_50ohm", "rf"), ("DDR4", "high_speed"), ("90 ohm", "high_speed"),
                                    ("Analog", "analog"), ("AN_in", "analog")])
def test_netclass_rule_7_power(kc, cls):
    c = classify(board_with_nets(["GPIO_LED0"]), netclasses={"GPIO_LED0": kc})["GPIO_LED0"]
    assert (c.cls, c.rule, c.confirmed) == (cls, 7, False)
    assert c.reason == f"KiCad net class '{kc}'"


def test_netclass_first_matching_class_wins():
    c = classify(board_with_nets(["X"]), netclasses={"X": "power_sw"})["X"]
    assert c.cls == "power"


def test_netclass_default_falls_through():
    c = classify(board_with_nets(["DDR_DQ0", "GPIO_LED0"]), netclasses={"DDR_DQ0": "Default", "GPIO_LED0": "Default"})
    assert c["DDR_DQ0"].rule == 4 and c["GPIO_LED0"].cls == "low_speed"
    assert classify(board_with_nets(["DDR_DQ0"]))["DDR_DQ0"].rule == 4  # no map at all


def test_netclass_beats_name_rules_and_override_beats_netclass():
    b = board_with_nets(["DDR_DQ0"])
    assert classify(b, netclasses={"DDR_DQ0": "Analog"})["DDR_DQ0"].cls == "analog"
    c = classify(b, {"DDR_DQ0": "rf"}, {"DDR_DQ0": "Analog"})["DDR_DQ0"]
    assert c.cls == "rf" and c.rule == 0 and c.confirmed
