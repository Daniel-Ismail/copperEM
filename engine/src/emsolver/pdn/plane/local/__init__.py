"""Local field solve of a port whose pad lies on its plate (design docs/superpowers/specs/
2026-12-23-plate-field-solve-design.md).

Why. The 2D plane-pair model takes a port's voltage at its via columns and leaves out the plate copper between a pad
lying on its own net's plate on the mounting layer and where the return current enters the planes (§1). FastHenry
reads that form far from the 2D chain at 100 MHz: a multi-pin part and a relief low (-14.8 to -55.1 % on the
plate-pad decks, -31.4 % on path_mixed_rail_spokes), a two-pad decap with its body strip high (+31.7 % and +134.9 % on
path_plate_pad_p112 and _p4: §2). The miss is local to the part.

What. Each port of the correction set (paths.local_ports) gets one series inductance on its tie, ΔL = L_field(W) -
L_2D(W): two solves of one window problem W round the part (window.py: a clipped Board and its WindowSpec), one by a
quasi-static field solver of our own (peec.py: the grid, the network and the solve; kernels.py: the partial-inductance
kernels and their FFT operator; krylov.py: the iterative solve and its preconditioners), one by the existing 2D chain
on the same window (correct.py). ΔL is applied only where the recorded gates pass and the port lies in the validated
envelope (correct.py; §7, §8).

Method. Partial-element equivalent circuit (PEEC), as FastHenry solves it: the copper cut into filaments of uniform
current along their length, their partial self and mutual inductances and resistances, the circuit solved by mesh
(loop) analysis at one frequency, the port across an open gap (M. Kamon, M. J. Tsuk and J. K. White, "FASTHENRY: a
multipole-accelerated 3-D inductance extraction program", IEEE Trans. Microwave Theory Tech. 42(9), 1994, pp.
1750-1758). Here the filaments lie on uniform per-layer grids, so every partial-inductance kernel is
translation-invariant and is applied by FFT in place of FastHenry's multipole expansion. The partial inductances
(the formulation of A. E. Ruehli, "Inductance calculations in a complex integrated circuit environment", IBM J. Res.
Dev. 16(5), 1972, pp. 470-481) of two rectangular bars are exact (kernels.py): the closed form of C. Hoer and C. Love,
"Exact inductance equations for rectangular conductors with applications to more complicated geometries", J. Res.
Natl. Bur. Stand. 69C(2), 1965, pp. 127-137, for bars less than 2 cross-section sizes apart (QUAD_GAP), the same
integral by exact quadrature of Grover's filament form over both cross-sections beyond (F. W. Grover, Inductance
Calculations, 1946); from K_NEAR cells apart, Grover's filament formula between the bars' centre lines.

Conventions, the FastHenry decks' (tools/fasthenry/make_cases.py), so that a window and a deck describe one problem:
- units: m, ohm and H in the engine; the window JSON (window.window_json, the deck writer's input) in mm;
- frame: the board's x and y (KiCad axes, y down); z up, the bottom of the top copper layer at z = 0;
- one frequency, F_FASTHENRY = 1e8 Hz, and copper of sigma 5.8e7 S/m (the decks' SIGMA_PER_MM, 5.8e4 S/mm);
- the port open-gap: every pad of one net of the part inside W tied ideally (one node), the port between the two
  nodes; a two-pad part drawn with its body across the cut at the body strip's middle;
- the closure: on each cavity of W a ring of shorts along W's edge joining its two plates (window.py), the same in
  both solvers, in place of the decks' far short.

LOCAL_SOURCES: this package's modules. The gate's stamp (correct.py, §7) hashes their source, constants included, so
that recorded gate rows are read only by the code that recorded them: an edit of any of them fails the gate closed.
"""

LOCAL_SOURCES = ("__init__.py", "window.py", "kernels.py", "krylov.py", "peec.py", "correct.py")
