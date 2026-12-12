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


def test_rf_by_connector_footprint():
    pads = [Pad("J3", "1", "ANT_FEED", ("F.Cu",), "rect", (0, 0), (1e-3, 1e-3), 0.0)]
    fps = [Footprint("J3", "U.FL", "Connector_Coaxial:U.FL_Hirose_U.FL-R-SMT-1_Vertical", "F.Cu", (0, 0), 0.0)]
    assert classify(board_with(pads=pads, footprints=fps))["ANT_FEED"].cls == "rf"
