"""2D plane-pair PDN field solver: physics of the plate pair (surface impedance, per-square Z' and Y')."""

from __future__ import annotations

from .physics import y_shunt, z_series, z_surface

__all__ = ["y_shunt", "z_series", "z_surface"]
