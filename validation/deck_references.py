"""The FastHenry reference of a recorded deck, as the local field solve's gates read it (design
2026-12-23-plate-field-solve §8.2; plate-field-solve plan Task 4 Step 8): the deck's own value, or its convergence
deck's. A deck that a solve misses is drawn again at fh_scale 0.5 (tools/fasthenry/make_cases.py, <name>_fine); once
that deck is recorded and moved FastHenry by more than FINE_MOVE against the deck's own value, its value is the case's
reference. Otherwise the deck's own stands: the deck had converged, and a miss against it stays a miss.

Read by engine/tests/test_local_peec.py (the via pair against the pair decks) and validation/test_local_cases.py (the
field solver on the path decks).
"""

from __future__ import annotations

from collections.abc import Mapping

FINE_MOVE = 0.02  # design §8.2: the deck's own convergence, fh_scale 0.5


def reference(refs: Mapping[str, float], name: str) -> tuple[float, str]:
    """(FastHenry's L of deck `name`, the deck it comes from), refs the recorded values by deck name: `<name>_fine`'s
    where that is recorded and differs from `name`'s by more than FINE_MOVE of it, `name`'s otherwise."""
    base = refs[name]
    fine = refs.get(f"{name}_fine")
    if fine is not None and abs(fine / base - 1) > FINE_MOVE:
        return fine, f"{name}_fine"
    return base, name
