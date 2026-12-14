"""Warnings with a severity.

* info: worth knowing, no effect on the result (e.g. no board outline);
* caution: the result holds, but read it with this in mind (e.g. copper islands ignored, budget
  inside the copper tolerance band);
* unvalidated: the result rests on an assumption or approximation outside the validated range
  (default stackup, unfilled zones, cell cap, mesh not converged, padstack/backdrill/custom-pad
  approximations, no plane cavity model). Any such warning keeps a run from being "validated".

A Note is a str, so message handling elsewhere is unchanged. Text without a Note's severity
(a plain str) is treated as unvalidated: a warning nobody classified never lets a run pass as
validated.
"""

from __future__ import annotations

INFO, CAUTION, UNVALIDATED = "info", "caution", "unvalidated"
SEVERITIES = (INFO, CAUTION, UNVALIDATED)


class Note(str):
    """A warning message with a severity and, for an input problem that concerns one net, that net.

    code: a stable identifier for a class of warning (e.g. ZONE-STALE), on the wire. layer and at_mm (x, y in mm) are
    internal, for callers that turn a note into a finding; they are not sent."""

    severity: str
    net: str
    code: str
    layer: str
    at_mm: tuple[float, float] | None

    def __new__(cls, text: str, severity: str, net: str = "", code: str = "", layer: str = "",
                at_mm: tuple[float, float] | None = None) -> Note:
        if severity not in SEVERITIES:
            raise ValueError(f"unknown severity {severity!r}")
        obj = super().__new__(cls, text)
        obj.severity = severity
        obj.net = net
        obj.code = code
        obj.layer = layer
        obj.at_mm = at_mm
        return obj


def severity_of(w: str) -> str:
    return getattr(w, "severity", UNVALIDATED)


def note_dict(w: str) -> dict:
    """JSON shape of a warning: {text, severity} plus net when it concerns one net, and code when it has one."""
    d = {"text": str(w), "severity": severity_of(w)}
    if getattr(w, "net", ""):
        d["net"] = w.net
    if getattr(w, "code", ""):
        d["code"] = w.code
    return d
