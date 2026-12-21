"""Rule-based net classification. Every rule result is unconfirmed until the user accepts it;
user overrides win and count as confirmed. Rules run in order; the first match decides."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from .model import Board

NetClass = Literal["power", "switching", "high_speed", "rf", "analog", "low_speed"]

PLANE_AREA_MIN_M2 = 50e-6  # a net owning more zone fill than this is treated as a supply/reference net
_REGULATOR = re.compile(r"(?i)(buck|reg|tps|lt|lm|mp|rt)\d")
_SW_PIN = re.compile(r"(?i)(^|[^A-Z])(SW|LX|PH)\d*([^A-Z]|$)")
_INDUCTOR_REF = re.compile(r"^L\d+$")
_POWER_NAME = re.compile(r"(?i)(^\+?\d+V\d*)|((^|[^A-Z])(VDD|VCC|VBAT|VIN|VSYS|VBUS)([^A-Z]|$))")
_RF_LIB = re.compile(r"(?i)u\.?fl|sma|ipex|antenna")
_RF_NAME = re.compile(r"(?i)^RF_")
_HS_NAME = re.compile(r"(?i)DDR|USB|PCIE|ETH|MIPI|HDMI|LVDS|_D[PN]$|_[PN]$")
_ANALOG_NAME = re.compile(r"(?i)ADC|VREF|SENSE|AIN")
# rule 7: KiCad net class names, first matching class wins
_NETCLASS_RULES: list[tuple[NetClass, re.Pattern]] = [
    ("power", re.compile(r"(pwr|power|supply|vcc|vdd|rail|^\+?\d+v)", re.IGNORECASE)),
    ("switching", re.compile(r"(^sw|switch)", re.IGNORECASE)),
    ("rf", re.compile(r"(^rf|antenna)", re.IGNORECASE)),
    ("high_speed", re.compile(r"(ddr|usb|pcie|eth|mipi|hdmi|lvds|diff|hs|\d+\s*r?ohm|imped)", re.IGNORECASE)),
    ("analog", re.compile(r"(analog|^an_|adc|sense|vref)", re.IGNORECASE)),
]


@dataclass(frozen=True)
class Classification:
    net: str
    cls: NetClass
    rule: int  # 0 = user override, 1..7 = rule number (7 = KiCad net class)
    reason: str
    confirmed: bool = False


def _shoelace(ring) -> float:
    s = 0.0
    for (x0, y0), (x1, y1) in zip(ring, ring[1:] + ring[:1]):
        s += x0 * y1 - x1 * y0
    return abs(s) / 2


def classify(board: Board, overrides: dict[str, NetClass] | None = None,
             netclasses: dict[str, str] | None = None) -> dict[str, Classification]:
    overrides = overrides or {}
    netclasses = netclasses or {}
    fp_by_ref = {f.ref: f for f in board.footprints}
    pads_by_net: dict[str, list] = {}
    for p in board.pads:
        pads_by_net.setdefault(p.net, []).append(p)
    pad_count: dict[str, int] = {}
    for p in board.pads:
        pad_count[p.ref] = pad_count.get(p.ref, 0) + 1
    fill_area: dict[str, float] = {}
    for z in board.zones:
        fill_area[z.net] = fill_area.get(z.net, 0.0) + sum(_shoelace(r) for r in z.filled)

    out: dict[str, Classification] = {}
    for net in board.nets:
        if net in overrides:
            out[net] = Classification(net, overrides[net], 0, "set by user", True)
            continue
        kc = netclasses.get(net)
        c: Classification | None = None
        for cls, rx in _NETCLASS_RULES if kc else ():  # rule 7
            if rx.search(kc):
                c = Classification(net, cls, 7, f"KiCad net class '{kc}'")
                break
        if c is not None:
            out[net] = c
            continue
        pads = pads_by_net.get(net, [])
        for p in pads:  # rule 1: switch node of a regulator
            fp = fp_by_ref.get(p.ref)
            pin = p.pin_function or p.number
            if fp and _SW_PIN.search(pin) and (_REGULATOR.search(fp.value) or _REGULATOR.search(fp.lib_id)):
                c = Classification(net, "switching", 1, f"pin {p.ref}.{p.number} ({pin}) of regulator {fp.value}")
                break
        if c is None:  # rule 1, whatever the regulator is called: a switch pin that feeds an inductor
            sw = next((p for p in pads if _SW_PIN.search(p.pin_function or p.number)), None)
            ind = next((p.ref for p in pads if _INDUCTOR_REF.match(p.ref) and pad_count.get(p.ref) == 2), None)
            if sw is not None and ind is not None and sw.ref != ind:
                c = Classification(net, "switching", 1, f"pin {sw.ref}.{sw.number} ({sw.pin_function or sw.number}) "
                                                        f"feeds inductor {ind}")
        if c is None and _POWER_NAME.search(net):
            c = Classification(net, "power", 2, "name looks like a supply rail")
        if c is None and fill_area.get(net, 0.0) > PLANE_AREA_MIN_M2:
            c = Classification(net, "power", 2, f"owns {fill_area[net] * 1e6:.0f} mm^2 of zone fill (plane)")
        if c is None:
            for p in pads:
                fp = fp_by_ref.get(p.ref)
                if fp and _RF_LIB.search(fp.lib_id):
                    c = Classification(net, "rf", 3, f"connects to RF footprint {fp.ref} ({fp.lib_id})")
                    break
        if c is None and _RF_NAME.search(net):
            c = Classification(net, "rf", 3, "name starts with RF_")
        if c is None:
            m = _HS_NAME.search(net)
            if m:
                c = Classification(net, "high_speed", 4, f"name matches high-speed pattern '{m.group(0)}'")
        if c is None:
            m = _ANALOG_NAME.search(net)
            if m:
                c = Classification(net, "analog", 5, f"name matches analog pattern '{m.group(0)}'")
        out[net] = c or Classification(net, "low_speed", 6, "no rule matched")
    return out
