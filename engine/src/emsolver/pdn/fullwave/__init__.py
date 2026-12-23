"""openEMS full-wave cross-check. openEMS runs as a separate process and is never imported or linked."""

from __future__ import annotations


class FullwaveError(RuntimeError):
    """Every full-wave failure the user sees (missing executable, crash, cancel, bad result)."""


__all__ = ["FullwaveError"]
