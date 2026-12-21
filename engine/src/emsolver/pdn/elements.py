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
    esl: float  # H, per part including mounting (split: the effective per-part value n / sum(1 / (body + mount_i)))
    derate: float  # effective C / nominal C (DC bias, temperature, ageing)
    source: ModelSource
    confirmed: bool  # True only when c, esr, esl and derate all come from confirmed sources
    refs: tuple[str, ...] = ()
    unconfirmed_fields: tuple[str, ...] = ()  # which of c, esr, esl, derate are defaults / unconfirmed; split ESL:
    # esl_body and mount in place of esl
    esl_body: float | None = None  # H, body ESL of one part (package or datasheet), when the ESL is split
    mounts: tuple[float, ...] = ()  # H, computed mounting L per part, in refs order; empty: esl is the total


def split_esl(body: float, mounts: tuple[float, ...]) -> float:
    """Effective per-part ESL of parts with ESL body + mounts[i] in parallel: the inductance n parts of this one value
    would have in parallel (exactly body + m when every mount is m)."""
    ls = [body + m for m in mounts]
    return ls[0] if len(set(ls)) == 1 else len(ls) / sum(1 / x for x in ls)


@dataclass(frozen=True)
class Vrm:
    r: float  # ohm
    l: float  # H
    source: ModelSource


def z_decap(d: Decap, f: np.ndarray, esl_scale: float = 1.0, derate_scale: float = 1.0) -> np.ndarray:
    """Impedance of the bank: (ESR + jwL + 1/(jwC_eff)) / n. With a split ESL (d.mounts), the n parts exactly in
    parallel, each ESR + jw(esl_body + mounts[i]) + 1/(jwC_eff); esl_scale scales each part's whole ESL."""
    w = 2 * np.pi * np.asarray(f, dtype=np.float64)
    if not d.mounts:
        z1 = d.esr + 1j * w * d.esl * esl_scale + 1.0 / (1j * w * d.c * d.derate * derate_scale)
        return z1 / d.n
    if len(d.mounts) != d.n or d.esl_body is None:
        raise ValueError(f"{d.name}: {len(d.mounts)} mounts for {d.n} parts (needs one per part and esl_body)")
    zc = d.esr + 1.0 / (1j * w * d.c * d.derate * derate_scale)
    ls, counts = np.unique(np.asarray(d.mounts, dtype=np.float64), return_counts=True)
    y = sum(k / (zc + 1j * w * (d.esl_body + m) * esl_scale) for m, k in zip(ls, counts))
    return 1.0 / y


def z_vrm(v: Vrm, f: np.ndarray) -> np.ndarray:
    return v.r + 1j * 2 * np.pi * np.asarray(f, dtype=np.float64) * v.l


_SI = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3, "": 1.0}
_VAL = re.compile(r"^\s*(\d+(?:[.,]\d+)?)\s*([pnuµμm]?)(\d*)\s*F?(?![a-zA-Z])", re.IGNORECASE)
_LIB_VAL = re.compile(r"^\s*C_([^_\s]+)(?:_|\s*$)")


def parse_value(s: str) -> float | None:
    """Capacitance from a footprint value such as '100nF', '22uF', '4u7', '0.1uF/16V'; None if not a value.
    A library-style value that names the part, C_<value>[_<package>...] ('C_100n_0402', 'C_4u7_0402'), gives the
    capacitance of its <value> token."""
    lib = _LIB_VAL.match(s or "")
    if lib:
        s = lib.group(1)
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
