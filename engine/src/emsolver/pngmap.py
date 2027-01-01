"""PNG writing, the Turbo colormap and the maps drawn in KiCad: numpy only, so that the link process
(which must start fast) can use it as well as the report."""

from __future__ import annotations

import math
import struct
import zlib

import numpy as np

# Google's published polynomial approximation of the Turbo colormap (Anton Mikhailov, Apache-2.0).
_TURBO_R4 = (0.13572138, 4.61539260, -42.66032258, 132.13108234)
_TURBO_G4 = (0.09140261, 2.19418839, 4.84296658, -14.18503333)
_TURBO_B4 = (0.10667330, 12.64194608, -60.58204836, 110.36276771)
_TURBO_R2 = (-152.94239396, 59.28637943)
_TURBO_G2 = (4.27729857, 2.82956604)
_TURBO_B2 = (-89.90310912, 27.34824973)


def png_rgba(a: np.ndarray, software: str | None = None) -> bytes:
    """(h, w, 4) uint8 to PNG bytes, with zlib and struct only (fixed compression level: deterministic). `software`: an
    ASCII name written in the file (a tEXt chunk), so a reader can tell whose image it is."""
    a = np.ascontiguousarray(a, dtype=np.uint8)
    if a.ndim != 3 or a.shape[2] != 4:
        raise ValueError("png_rgba needs an (h, w, 4) uint8 array")
    h, w, _ = a.shape

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + a[y].tobytes() for y in range(h))  # filter type 0 on every row
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + (chunk(b"tEXt", b"Software\x00" + software.encode("ascii")) if software else b"")
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def turbo(x: np.ndarray) -> np.ndarray:
    """Turbo colormap at x in [0, 1] (clamped): (..., 3) uint8."""
    x = np.clip(np.asarray(x, dtype=np.float64), 0.0, 1.0)
    v4 = np.stack([np.ones_like(x), x, x * x, x * x * x], axis=-1)
    v2 = v4[..., 2:] * v4[..., 2:3]
    out = np.stack([v4 @ np.array(c4) + v2 @ np.array(c2)
                    for c4, c2 in ((_TURBO_R4, _TURBO_R2), (_TURBO_G4, _TURBO_G2), (_TURBO_B4, _TURBO_B2))], axis=-1)
    return np.rint(np.clip(out, 0.0, 1.0) * 255).astype(np.uint8)


MAP_SOFTWARE = "CopperEM map"  # in every map drawn in KiCad: how the link knows its own images
MAX_MAP_PX = 2000  # the longer side of a map drawn in KiCad
RING_PX_MM = 0.15  # a coarser map with rings is drawn with several pixels per cell, so that a ring is round
OUTLINE_PX_MM = 0.02
OUTLINE_MM = 0.08  # the white line around a suggested via or piece of copper
RING_MM, RING_LINE_MM = 1.5, 0.3  # a finding's ring: radius and white line, with a dark line on each side of it


def _shrink(a: np.ndarray, k: int) -> np.ndarray:
    """`a` with k x k cells as one, each the largest value among them (NaN: no copper), so no peak is lost."""
    ny, nx = -(-a.shape[0] // k), -(-a.shape[1] // k)
    full = np.full((ny * k, nx * k), -np.inf)
    full[:a.shape[0], :a.shape[1]] = np.where(np.isfinite(a), a, -np.inf)
    out = full.reshape(ny, k, nx, k).max(axis=(1, 3))
    return np.where(np.isfinite(out), out, np.nan)


def value_map_png(values: np.ndarray, top: float, h_mm: float, rings: list[tuple[float, float]] = (),
                 max_px: int = MAX_MAP_PX, outlines: list[list[tuple[float, float]]] = ()) -> tuple[bytes, float, int, int]:
    """A map (voltage drop or impedance per cell, NaN where there is no copper) as a PNG marked `MAP_SOFTWARE`: Turbo from 0 to
    `top`, transparent without copper, with a ring at each (x, y) of `rings` (mm from the map's corner) that is not inside an earlier one, and each closed line of
    `outlines`. A map longer
    than `max_px` is drawn with several cells per pixel. Returns (png, mm per pixel, width, height); the image's corner is
    the map's, and on its far sides it may reach less than a pixel further."""
    k = max(1, -(-max(values.shape) // max_px))
    a = _shrink(values, k) if k > 1 else values
    px = h_mm * k
    finest = OUTLINE_PX_MM if len(outlines) else RING_PX_MM
    fine = max(1, min(math.ceil(px / finest), max_px // max(a.shape))) if len(rings) or len(outlines) else 1
    if fine > 1:
        a, px = a.repeat(fine, axis=0).repeat(fine, axis=1), px / fine
    ok = np.isfinite(a)
    rgba = np.zeros(a.shape + (4,), np.uint8)
    rgba[..., :3] = turbo(np.where(ok, a, 0.0) / top)
    rgba[..., :3][~ok] = 0
    rgba[..., 3] = np.where(ok, 255, 0)
    line = max(RING_LINE_MM, px)
    drawn: list[tuple[float, float]] = []
    for x, y in rings:
        if any(math.hypot(x - u, y - v) < RING_MM for u, v in drawn):
            continue  # inside a ring already there: one place to look at
        drawn.append((x, y))
        r_out = RING_MM + 1.5 * line
        i0, i1 = (int(np.clip(v, 0, a.shape[1])) for v in ((x - r_out) // px, (x + r_out) // px + 2))
        j0, j1 = (int(np.clip(v, 0, a.shape[0])) for v in ((y - r_out) // px, (y + r_out) // px + 2))
        cx, cy = (np.arange(i0, i1) + 0.5) * px, (np.arange(j0, j1) + 0.5) * px
        off = np.abs(np.hypot(cx[None, :] - x, cy[:, None] - y) - RING_MM)
        part = rgba[j0:j1, i0:i1]
        part[off <= 1.5 * line] = (0, 0, 0, 255)
        part[off <= 0.5 * line] = (255, 255, 255, 255)
    line = max(OUTLINE_MM, px)
    for shape in outlines:
        p = np.array([*shape, shape[0]], dtype=float)
        (x0, y0), (x1, y1) = p.min(axis=0) - 2 * line, p.max(axis=0) + 2 * line
        i0, i1 = (int(np.clip(v, 0, a.shape[1])) for v in (x0 // px, x1 // px + 2))
        j0, j1 = (int(np.clip(v, 0, a.shape[0])) for v in (y0 // px, y1 // px + 2))
        cx, cy = np.meshgrid((np.arange(i0, i1) + 0.5) * px, (np.arange(j0, j1) + 0.5) * px)
        off = np.full(cx.shape, np.inf)
        for (ax, ay), (bx, by) in zip(p[:-1], p[1:]):
            dx, dy = bx - ax, by - ay
            t = np.clip(((cx - ax) * dx + (cy - ay) * dy) / max(dx * dx + dy * dy, 1e-12), 0, 1)
            off = np.minimum(off, np.hypot(cx - ax - t * dx, cy - ay - t * dy))
        part = rgba[j0:j1, i0:i1]
        part[off <= 1.5 * line] = (0, 0, 0, 255)
        part[off <= 0.5 * line] = (255, 255, 255, 255)
    return png_rgba(rgba, MAP_SOFTWARE), px, a.shape[1], a.shape[0]
