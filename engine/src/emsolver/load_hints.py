"""Starting values for load currents the board file does not hold: a maximum from a datasheet for the few parts listed here,
otherwise an assumption made on the high side.

None of them is a measurement of the user's board. A sink set from one carries `assumed` in the project until the user
confirms it, and until then its rail is never signed off: a current guessed too low would pass a rail that fails."""

from __future__ import annotations

import re
from dataclasses import dataclass

DATASHEET, ASSUMED = "datasheet", "assumed"
PIN_A = 0.1  # the limit of one supply pin of ordinary logic and microcontrollers (TI TXS0108E, ST STM32F412, STM32H757)
CONNECTOR_A = 0.5
LED_A = 0.02


@dataclass(frozen=True)
class CurrentHint:
    amps: float | None  # None: no useful starting value; `why` says what to look up
    basis: str  # DATASHEET | ASSUMED
    why: str


@dataclass(frozen=True)
class _Known:
    part: re.Pattern
    amps: float
    why: str
    per_pin: bool = False  # `amps` is for all supply pins together; on this net no more than PIN_A a pin


def _k(part: str, amps: float, why: str, per_pin: bool = False) -> _Known:
    return _Known(re.compile(part, re.I), amps, why, per_pin)


# Checked against the datasheets on 2027-01-01. Add a part only with the document and the line its number comes from.
_KNOWN = (
    _k(r"TXS0108E", 0.1, "TI TXS0108E datasheet: limit of the current through a supply pin; its own need is microamps, the rest "
                         "goes to what its outputs drive"),
    _k(r"PCA9615", 0.091, "NXP PCA9615 datasheet: maximum while driving two terminated channels"),
    _k(r"TCAN1042", 0.08, "TI TCAN1042 datasheet: maximum while driving the bus (50 Ω); a shorted bus takes more"),
    _k(r"STM32F412", 0.16, "ST STM32F412 datasheet: limit for all supply pins together, 100 mA a pin", True),
    _k(r"STM32H7[45]\d", 0.62, "ST STM32H757 datasheet: limit for all supply pins together, 100 mA a pin; taken for the "
                               "whole H74x/H75x family", True),
    _k(r"ESP32-?(WROOM|WROVER)", 0.5, "Espressif ESP32-WROOM-32 datasheet: what the supply must be able to deliver"),
    _k(r"ESP32-?C3", 0.5, "Espressif ESP32-C3 design guide: what the supply must be able to deliver"),
)
_CARD = re.compile(r"(?i)(micro|µ|\b)[-_ ]?sd[-_ ]?(card|hc|xc)|microsd|502570|memory.?card")
# parts that can draw far more than a supply pin of a logic part: no number is better than one that looks safe
_POWER_PART = re.compile(r"(?i)motor|driver|amplifier|\bamp\b|relay|solenoid|heater|fan\b|laser|charger|half.?bridge|"
                         r"h-?bridge|load.?switch|fpga|\bsoc\b|processor")

# logic called a driver or a processor bus part: it drives signals, not loads
_LOGIC = re.compile(r"(?i)\b(sn)?74|nc7|\b(sn)?65lv|lvds|buffer|transceiver|translator|level.?shift|\bfin10")


# a whole board fitted as one part; its name often holds its chip's, whose limits say nothing about the rest of it
_BOARD = re.compile(r"(?i)nucleo|discovery|arduino|raspberry|\b(eval(uation)?|dev(elopment)?)[-_ ]?(brd|board|kit)\b")
BOARD_A = 0.5  # ST UM2408 (Nucleo-144) allows it 500 mA from its external 5 V input


def is_board(text: str) -> bool:
    return bool(_BOARD.search(text))


def chip(text: str, pins: int, analog: bool = False) -> CurrentHint:
    """For a chip whose value, footprint and description are `text`, with `pins` supply pins on the net; `analog`: they feed only
    its analog part or its reference."""
    if is_board(text) and not analog:
        return CurrentHint(BOARD_A, ASSUMED, "a whole board, not one chip: 500 mA, as much as its 5 V input is often rated for; "
                                             "add what its own pins feed")
    for k in () if is_board(text) else _KNOWN:
        if k.part.search(text):
            return CurrentHint(min(k.amps, PIN_A * pins) if k.per_pin else k.amps, DATASHEET, k.why)
    if _POWER_PART.search(text) and not _LOGIC.search(text):
        return CurrentHint(None, ASSUMED, "this kind of part can draw a lot: take the maximum from its datasheet")
    return CurrentHint(round(PIN_A * pins, 6), ASSUMED,
                       f"{pins} supply pin{'' if pins == 1 else 's'} at 100 mA, the usual limit of a pin; not read from its "
                       "datasheet")


def connector(text: str) -> CurrentHint:
    if _CARD.search(text):
        return CurrentHint(0.2, DATASHEET, "SD specification: maximum of a card in high-speed mode at 3.3 V; UHS-I modes take "
                                           "up to 0.8 A")
    return CurrentHint(CONNECTOR_A, ASSUMED, "500 mA for what is plugged in; only you know what that is")
