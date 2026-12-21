"""Unpack the Kria K26 devboard's .kicad_pcb next to this file, checked against its pinned SHA-256.

The board text is 52 MB, so the repository keeps it zstd-compressed (7 MB). The engine reads a .kicad_pcb.zst
directly, but the app treats every compressed board as a live KiCad snapshot (never signed off), so the project file
names the plain .kicad_pcb and this script writes it (git-ignored). Run it once after cloning:

    python examples/kria-k26/unpack.py            # writes kria-k26-devboard.kicad_pcb, or checks the one there
    python examples/kria-k26/unpack.py --force    # overwrite a .kicad_pcb that differs (e.g. edited in KiCad)

The tests call ensure_board(). The write is atomic (temp file + rename), so parallel callers never see half a board.
"""
from __future__ import annotations

import hashlib
import os
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PACKED = HERE / "kria-k26-devboard.kicad_pcb.zst"
BOARD = HERE / "kria-k26-devboard.kicad_pcb"
# SHA-256 of the board text as published (antmicro/kria-k26-devboard, commit 9ead4dfc5b29fa9308206ccdfe013dd8f6d93b67).
# It is also the board_id the engine gives this board.
BOARD_SHA256 = "9af35d1d14843ddbd92c07785cb08615d4ef0ff47af4b278eb5c67d6c92b8602"
MAX_BYTES = 128 * 1024 * 1024


class BoardMismatch(RuntimeError):
    pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _decompress() -> bytes:
    import zstandard  # an engine dependency

    with PACKED.open("rb") as f, zstandard.ZstdDecompressor().stream_reader(f) as r:
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise BoardMismatch(f"{PACKED.name} decompresses to more than {MAX_BYTES} bytes")
    got = hashlib.sha256(data).hexdigest()
    if got != BOARD_SHA256:
        raise BoardMismatch(f"{PACKED.name} decompresses to SHA-256 {got}, expected {BOARD_SHA256}")
    return data


def ensure_board(force: bool = False) -> Path:
    """The path of the unpacked board, writing it first when missing. A .kicad_pcb that differs from the pinned board
    raises BoardMismatch unless `force` (then it is replaced)."""
    if BOARD.exists():
        if _sha256(BOARD) == BOARD_SHA256:
            return BOARD
        if not force:
            raise BoardMismatch(f"{BOARD} differs from the pinned Kria K26 board (SHA-256 {BOARD_SHA256}); "
                                f"run `python {Path(__file__).as_posix()} --force` to restore it")
    data = _decompress()
    fd, tmp = tempfile.mkstemp(prefix=".kria-", suffix=".tmp", dir=BOARD.parent)  # same volume: os.replace is atomic
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, BOARD)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return BOARD


if __name__ == "__main__":
    try:
        print(ensure_board(force="--force" in sys.argv[1:]))
    except BoardMismatch as e:
        sys.exit(f"error: {e}")
