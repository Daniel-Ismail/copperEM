"""Find a toolbar icon on an X screen by its pixels: PNG/PNM reading and template matching in numpy (no Pillow).

Dev/test tooling only (never bundled). Used by engine/tests/test_plugin_contract.py to press KiCad's "Open in CopperEM"
button wherever KiCad drew it: no fixed coordinates.

Matching, for an RGBA icon drawn by the toolkit as `alpha * icon + (1 - alpha) * background`:
1. candidates: the mean squared error over the icon's opaque pixels, at every screen position (FFT correlation);
2. each candidate is checked whole: the background is the median of the screen under the icon's transparent pixels, the
   icon is composited over it and compared with the screen everywhere, and that background must differ from the icon's
   own colour (a solid block of the icon's colour is not the icon).
"""

from __future__ import annotations

import os
import re
import struct
import subprocess
import zlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np

OPAQUE = 250  # alpha at or above: an opaque icon pixel (stage 1)
CLEAR = 8  # alpha at or below: a transparent icon pixel (the background estimate)
STAGE1_RMS = 24.0  # opaque pixels may differ by this much (RMS, 0..255) to be a candidate
MAX_MEAN_ERROR = 10.0  # composited icon vs screen, mean absolute difference over every pixel and channel
MIN_CONTRAST = 40.0  # background vs the icon's opaque colour (RGB distance)
MAX_CANDIDATES = 64


# ---- image files ---------------------------------------------------------------------------------------------------------


def read_png(data: bytes | Path) -> np.ndarray:
    """An 8-bit, non-interlaced PNG (grey, grey+alpha, RGB, RGBA or 8-bit palette) as an H x W x 4 RGBA uint8 array."""
    raw = Path(data).read_bytes() if isinstance(data, Path) else data
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG file")
    pos, idat, palette, trns, header = 8, [], None, None, None
    while pos < len(raw):
        (length,) = struct.unpack(">I", raw[pos:pos + 4])
        kind, body = raw[pos + 4:pos + 8], raw[pos + 8:pos + 8 + length]
        pos += 12 + length
        if kind == b"IHDR":
            header = struct.unpack(">IIBBBBB", body)
        elif kind == b"PLTE":
            palette = np.frombuffer(body, np.uint8).reshape(-1, 3)
        elif kind == b"tRNS":
            trns = np.frombuffer(body, np.uint8)
        elif kind == b"IDAT":
            idat.append(body)
        elif kind == b"IEND":
            break
    if header is None:
        raise ValueError("PNG without IHDR")
    w, h, depth, colour, _, _, interlace = header
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(colour)
    if depth != 8 or interlace != 0 or channels is None:
        raise ValueError(f"unsupported PNG (bit depth {depth}, colour type {colour}, interlace {interlace})")
    stride = w * channels
    data_ = np.frombuffer(zlib.decompress(b"".join(idat)), np.uint8)
    if data_.size != h * (stride + 1):
        raise ValueError("PNG data size does not match its header")
    rows = data_.reshape(h, stride + 1)
    out = np.zeros((h, stride), np.uint8)
    prev = np.zeros(stride, np.int32)
    for y in range(h):
        f, line = rows[y, 0], rows[y, 1:].astype(np.int32)
        if f == 0:
            cur = line
        elif f == 2:
            cur = (line + prev) & 0xFF
        else:  # 1 sub, 3 average, 4 Paeth: each byte depends on the reconstructed byte to its left
            cur = np.zeros(stride, np.int32)
            for i in range(stride):
                left = cur[i - channels] if i >= channels else 0
                up = prev[i]
                if f == 1:
                    cur[i] = (line[i] + left) & 0xFF
                elif f == 3:
                    cur[i] = (line[i] + (left + up) // 2) & 0xFF
                elif f == 4:
                    ul = prev[i - channels] if i >= channels else 0
                    p = left + up - ul
                    pa, pb, pc = abs(p - left), abs(p - up), abs(p - ul)
                    pred = left if pa <= pb and pa <= pc else up if pb <= pc else ul
                    cur[i] = (line[i] + pred) & 0xFF
                else:
                    raise ValueError(f"bad PNG filter {f}")
        out[y] = cur
        prev = cur
    px = out.reshape(h, w, channels)
    if colour == 6:
        return px.copy()
    rgba = np.full((h, w, 4), 255, np.uint8)
    if colour == 2:
        rgba[..., :3] = px
    elif colour == 0:
        rgba[..., :3] = px[..., :1]
    elif colour == 4:
        rgba[..., :3] = px[..., :1]
        rgba[..., 3] = px[..., 1]
    else:  # palette
        if palette is None:
            raise ValueError("palette PNG without PLTE")
        idx = px[..., 0]
        rgba[..., :3] = palette[idx]
        if trns is not None:
            alpha = np.full(256, 255, np.uint8)
            alpha[:trns.size] = trns
            rgba[..., 3] = alpha[idx]
    return rgba


def read_pnm(data: bytes) -> np.ndarray:
    """A binary PPM (P6, maxval 255), as ImageMagick writes `ppm:-`, as an H x W x 3 uint8 array."""
    m = re.match(rb"P6\s+(?:#[^\n]*\n\s*)*(\d+)\s+(?:#[^\n]*\n\s*)*(\d+)\s+(?:#[^\n]*\n\s*)*(\d+)\s", data)
    if not m:
        raise ValueError("not a binary PPM (P6)")
    w, h, maxval = (int(g) for g in m.groups())
    if maxval != 255:
        raise ValueError(f"PPM maxval {maxval} (only 255)")
    body = np.frombuffer(data, np.uint8, count=w * h * 3, offset=m.end())
    return body.reshape(h, w, 3)


def capture(display: str) -> np.ndarray:
    """The whole X screen of `display` (ImageMagick `import`), H x W x 3 uint8."""
    r = subprocess.run(["import", "-display", display, "-window", "root", "-depth", "8", "ppm:-"],
                       capture_output=True, check=True, timeout=60)
    return read_pnm(r.stdout)


def window_titles(display: str) -> dict[str, str]:
    """The visible X windows of `display` that have a name: {window id: title}."""
    env = {**os.environ, "DISPLAY": display}

    def xdo(*args: str) -> str:
        return subprocess.run(["xdotool", *args], capture_output=True, text=True, timeout=30, env=env).stdout

    titles = {}
    for wid in xdo("search", "--onlyvisible", "--name", ".").split():
        name = xdo("getwindowname", wid).strip()
        if name:
            titles[wid] = name
    return titles


# ---- matching ------------------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Match:
    x: int  # top-left corner on the screen
    y: int
    w: int
    h: int
    error: float  # mean absolute difference of the composited icon (0..255)
    template: str

    @property
    def centre(self) -> tuple[int, int]:
        return self.x + self.w // 2, self.y + self.h // 2


class _Screen:
    """The screen's FFTs, shared by every template."""

    def __init__(self, rgb: np.ndarray):
        if rgb.ndim != 3 or rgb.shape[2] < 3:
            raise ValueError("screen must be H x W x 3")
        self.rgb = rgb[..., :3]
        self.h, self.w = self.rgb.shape[:2]
        f = self.rgb.astype(np.float64)
        self.f1 = [np.fft.rfft2(f[..., c]) for c in range(3)]
        self.f2 = [np.fft.rfft2(f[..., c] ** 2) for c in range(3)]

    def correlate(self, spectrum: np.ndarray, kernel: np.ndarray) -> np.ndarray:
        """sum_ij image[y+i, x+j] * kernel[i, j] for every top-left (y, x) where the kernel fits."""
        kh, kw = kernel.shape
        k = np.fft.rfft2(kernel, s=(self.h, self.w))
        full = np.fft.irfft2(spectrum * np.conj(k), s=(self.h, self.w))
        return full[: self.h - kh + 1, : self.w - kw + 1]


def _candidates(scr: _Screen, icon: np.ndarray) -> list[tuple[float, int, int]]:
    alpha = icon[..., 3]
    mask = (alpha >= OPAQUE).astype(np.float64)
    if mask.sum() < 8:
        mask = (alpha >= 128).astype(np.float64)
    n = mask.sum()
    if n < 8:
        return []
    t = icon[..., :3].astype(np.float64)
    ssd = sum(scr.correlate(scr.f2[c], mask) - 2 * scr.correlate(scr.f1[c], mask * t[..., c]) + (mask * t[..., c] ** 2).sum()
              for c in range(3))
    mse = np.maximum(ssd, 0) / (3 * n)
    ys, xs = np.nonzero(mse <= STAGE1_RMS**2)
    order = np.argsort(mse[ys, xs])
    picked: list[tuple[float, int, int]] = []
    ih, iw = alpha.shape
    for i in order:
        y, x = int(ys[i]), int(xs[i])
        if any(abs(y - py) < ih // 2 and abs(x - px) < iw // 2 for _, py, px in picked):
            continue  # a neighbour of a better candidate
        picked.append((float(mse[y, x]), y, x))
        if len(picked) >= MAX_CANDIDATES:
            break
    return picked


def _verify(scr: _Screen, icon: np.ndarray, y: int, x: int) -> float | None:
    ih, iw = icon.shape[:2]
    win = scr.rgb[y:y + ih, x:x + iw].astype(np.float64)
    a = icon[..., 3:4].astype(np.float64) / 255.0
    t = icon[..., :3].astype(np.float64)
    clear = icon[..., 3] <= CLEAR
    opaque = icon[..., 3] >= OPAQUE
    if clear.sum() < 8 or opaque.sum() < 1:
        return None
    bg = np.median(win[clear], axis=0)
    if np.linalg.norm(bg - t[opaque].mean(axis=0)) < MIN_CONTRAST:
        return None  # the "background" is the icon's own colour: a block of that colour, not the icon
    pred = a * t + (1 - a) * bg
    err = float(np.abs(pred - win).mean())
    return err if err <= MAX_MEAN_ERROR else None


def find_icon(screen: np.ndarray, icons: dict[str, np.ndarray]) -> Match | None:
    """The best place on `screen` (H x W x 3) where one of `icons` ({name: H x W x 4 RGBA}) is drawn, or None."""
    scr = _Screen(screen)
    best: Match | None = None
    for name, icon in icons.items():
        ih, iw = icon.shape[:2]
        if ih > scr.h or iw > scr.w:
            continue
        for _, y, x in _candidates(scr, icon):
            err = _verify(scr, icon, y, x)
            if err is not None and (best is None or err < best.error):
                best = Match(x, y, iw, ih, err, name)
    return best


def composite(screen: np.ndarray, icon: np.ndarray, x: int, y: int) -> None:
    """Draw RGBA `icon` onto RGB `screen` at (x, y) in place, as a toolkit does (for tests)."""
    ih, iw = icon.shape[:2]
    a = icon[..., 3:4].astype(np.float64) / 255.0
    region = screen[y:y + ih, x:x + iw].astype(np.float64)
    screen[y:y + ih, x:x + iw] = np.rint(a * icon[..., :3] + (1 - a) * region).astype(np.uint8)
