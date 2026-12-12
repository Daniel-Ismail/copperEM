"""Three-point arc discretisation shared by the importer and the geometry builder."""

from __future__ import annotations

import math

Pt = tuple[float, float]


def arc_points(start: Pt, mid: Pt, end: Pt, max_err: float = 1e-6) -> list[Pt]:
    """Points from start through mid to end on the circle through all three, with chord
    sagitta <= max_err (metres). Collinear input returns [start, end]."""
    (x1, y1), (x2, y2), (x3, y3) = start, mid, end
    d = 2.0 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-30:
        return [start, end]
    s1, s2, s3 = x1 * x1 + y1 * y1, x2 * x2 + y2 * y2, x3 * x3 + y3 * y3
    cx = (s1 * (y2 - y3) + s2 * (y3 - y1) + s3 * (y1 - y2)) / d
    cy = (s1 * (x3 - x2) + s2 * (x1 - x3) + s3 * (x2 - x1)) / d
    r = math.hypot(x1 - cx, y1 - cy)
    a1 = math.atan2(y1 - cy, x1 - cx)
    a2 = math.atan2(y2 - cy, x2 - cx)
    a3 = math.atan2(y3 - cy, x3 - cx)
    two_pi = 2.0 * math.pi
    sweep = (a3 - a1) % two_pi  # counter-clockwise sweep in math sense
    if (a2 - a1) % two_pi > sweep:  # mid not on the ccw path: go the other way
        sweep -= two_pi
    if r <= max_err:
        n = 2
    else:
        step = 2.0 * math.acos(max(-1.0, 1.0 - max_err / r))
        n = max(2, int(math.ceil(abs(sweep) / step)) + 1)
    pts = [(cx + r * math.cos(a1 + sweep * k / (n - 1)), cy + r * math.sin(a1 + sweep * k / (n - 1))) for k in range(n)]
    pts[0], pts[-1] = start, end
    return pts
