"""Lumped PDN elements: decoupling capacitor banks and the VRM output model."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

import numpy as np

ModelSource = Literal["vendor", "datasheet", "ai_extracted", "default", "user"]


@dataclass(frozen=True)
class Decap:
    name: str  # e.g. "C30 group 100nF 0201"
    n: int  # identical parts in parallel
    c: float  # F, nominal
    esr: float  # ohm, per part
    esl: float  # H, per part including mounting
    derate: float  # effective C / nominal C (DC bias, temperature, ageing)
    source: ModelSource
    confirmed: bool  # True only when c, esr, esl and derate all come from confirmed sources
    refs: tuple[str, ...] = ()
    unconfirmed_fields: tuple[str, ...] = ()  # which of c, esr, esl, derate are defaults / unconfirmed


@dataclass(frozen=True)
class Vrm:
    r: float  # ohm
    l: float  # H
    source: ModelSource


def z_decap(d: Decap, f: np.ndarray, esl_scale: float = 1.0, derate_scale: float = 1.0) -> np.ndarray:
    """Impedance of the bank: (ESR + jwL + 1/(jwC_eff)) / n."""
    w = 2 * np.pi * np.asarray(f, dtype=np.float64)
    z1 = d.esr + 1j * w * d.esl * esl_scale + 1.0 / (1j * w * d.c * d.derate * derate_scale)
    return z1 / d.n


def z_vrm(v: Vrm, f: np.ndarray) -> np.ndarray:
    return v.r + 1j * 2 * np.pi * np.asarray(f, dtype=np.float64) * v.l


_SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "": 1.0}
_VAL = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*([pnuµμm]?)(\d*)\s*F?(?![a-zA-Z])", re.IGNORECASE)


def parse_value(s: str) -> float | None:
    """Capacitance from a footprint value such as '100nF', '22uF', '4u7', '0.1uF/16V'; None if not a value."""
    m = _VAL.match(s or "")
    if not m:
        return None
    num, unit, frac = m.group(1).replace(",", "."), m.group(2), m.group(3)
    if frac:
        if "." in num or not unit:
            return None
        num = f"{num}.{frac}"
    unit = unit if unit in ("µ", "μ") else unit.lower()
    if unit == "" and not s.strip().upper().rstrip().split()[0].endswith("F"):
        return None  # a bare number is not a capacitance
    return float(num) * _SI[unit]
