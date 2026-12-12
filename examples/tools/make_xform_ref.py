"""Build a reference board with KiCad's own pcbnew API (system python + KiCad >= 7).

Writes engine/tests/data/xform_ref.kicad_pcb and xform_ref.expected.json, where the
expected pad centres, angles and copper layers come from pcbnew itself. This makes the
importer's footprint transforms (rotation, flip to B.Cu) checkable against KiCad rather
than against our own reading of the format.

Run:  /usr/bin/python3 examples/tools/make_xform_ref.py
"""

import json
import os
import sys

import pcbnew

OUT = os.path.join(os.path.dirname(__file__), "..", "..", "engine", "tests", "data")
MM = pcbnew.FromMM


def add_fp(board, ref, x, y, angle, flip, net):
    fp = pcbnew.FOOTPRINT(board)
    fp.SetReference(ref)
    fp.SetValue("TEST")
    board.Add(fp)
    specs = [  # number, local x, local y, w, h, shape, own angle
        ("1", -1.5, -0.75, 0.8, 0.5, pcbnew.PAD_SHAPE_RECT, 0),
        ("2", 1.5, -0.75, 0.8, 0.5, pcbnew.PAD_SHAPE_ROUNDRECT, 0),
        ("3", 0.0, 1.25, 1.2, 0.6, pcbnew.PAD_SHAPE_RECT, 30),
    ]
    for num, lx, ly, w, h, shape, own in specs:
        p = pcbnew.PAD(fp)
        p.SetNumber(num)
        p.SetShape(shape)
        p.SetAttribute(pcbnew.PAD_ATTRIB_SMD)
        p.SetLayerSet(pcbnew.PAD.SMDMask())
        p.SetSize(pcbnew.VECTOR2I(MM(w), MM(h)))
        p.SetPos0(pcbnew.VECTOR2I(MM(lx), MM(ly))) if hasattr(p, "SetPos0") else None
        p.SetPosition(pcbnew.VECTOR2I(MM(lx), MM(ly)))
        p.SetOrientationDegrees(own)
        p.SetNet(net)
        fp.Add(p)
    fp.SetPosition(pcbnew.VECTOR2I(MM(x), MM(y)))
    fp.SetOrientationDegrees(angle)
    if flip:
        fp.Flip(fp.GetPosition(), False)
    return fp


def main():
    board = pcbnew.BOARD()
    net = pcbnew.NETINFO_ITEM(board, "N1")
    board.Add(net)
    cases = [("U1", 20, 10, 0, False), ("U2", 40, 10, 90, False), ("U3", 60, 10, 37.5, False),
             ("U4", 20, 30, 0, True), ("U5", 40, 30, 90, True), ("U6", 60, 30, -120, True)]
    for c in cases:
        add_fp(board, *c, net)
    path = os.path.join(OUT, "xform_ref.kicad_pcb")
    pcbnew.SaveBoard(path, board)
    exp = {}
    for fp in board.GetFootprints():
        for p in fp.Pads():
            pos = p.GetPosition()
            cu = [board.GetLayerName(l) for l in p.GetLayerSet().CuStack()]
            exp[f"{fp.GetReference()}.{p.GetNumber()}"] = {
                "center_mm": [pcbnew.ToMM(pos.x), pcbnew.ToMM(pos.y)],
                "angle_deg": p.GetOrientationDegrees(),
                "layers": cu,
            }
    with open(os.path.join(OUT, "xform_ref.expected.json"), "w") as f:
        json.dump({"kicad_version": pcbnew.Version(), "pads": exp}, f, indent=1, sort_keys=True)
    print("wrote", path, len(exp), "pads, KiCad", pcbnew.Version())


if __name__ == "__main__":
    sys.exit(main())
