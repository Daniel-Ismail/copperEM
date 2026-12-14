"""Text-level edits of a .kicad_pcb for the rig fixtures (importable from tests: conftest names clash)."""

IN1_GND_ZONE = "6d453fd4-4e74-41a9-9cf9-8c37330b4a1e"  # the demo's GND plane on In1.Cu (1..99 x 1..39 mm)


def _block_end(text, start):
    """Index just past the s-expression that opens at text[start] (parentheses inside quoted strings ignored)."""
    depth, quoted, i = 0, False, start
    while i < len(text):
        c = text[i]
        if quoted:
            i += 2 if c == "\\" else 1
            quoted = c != '"' if c != "\\" else True
            continue
        if c == '"':
            quoted = True
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("unbalanced board text")


def strip_zone_fill(text, zone_uuid):
    """The board text with the stored `(filled_polygon ...)` blocks of the one zone with this uuid removed."""
    at = text.find(f'(uuid "{zone_uuid}")')
    start = text.rfind("(zone", 0, at) if at >= 0 else -1
    if start < 0:
        raise ValueError(f"no zone {zone_uuid}")
    end = _block_end(text, start)
    zone = text[start:end]
    while (i := zone.find("(filled_polygon")) >= 0:
        j = _block_end(zone, i)
        k = i
        while k > 0 and zone[k - 1] in " \t":
            k -= 1
        zone = zone[:k].rstrip("\n") + zone[j:] if zone[k - 1:k] == "\n" else zone[:k] + zone[j:]
    return text[:start] + zone + text[end:]

