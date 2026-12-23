"""Path islands: the copper between a port's pads and the plane model that the plates do not hold, reduced jointly to
R and L at its terminals (design addendum 2026-12-21 "Ports fed through copper outside the plane model", approach B;
base design §4.2, §4.3); and bridge islands, the copper outside the plates that joins plate pieces the plane model
leaves apart (ruling R2.5; Bridges, below).

Which ports. A port with no node after find_ports (not locally connected, or its vias meet the planes where they do
not overlap) gets one island search per net of the pair it has pads on (spec.net, then spec.ref_net). Its pads of a
net that lie on a plate of that net (the pad's copper within PAD_ON_PLATE_TOL_M of a cavity's poly, on that cavity's
plate layer of the net) are that plate's copper: no series term, no search. Its other pads of the net start the
search. A port with via nodes of one net whose pads of the other net reach no via of it toward its near plate (the
mounting's "not locally connected" fallback: branch.unreturned) gets a search on that other net alone (ruling R8.2,
a mixed port: network.py, Path islands); a port with nodes on both nets gets none. Ports whose copper on one net is
connected (outside the plates, inside the window of the search) share one
island, reduced with all its ports at once: the shared copper is in series with every one of them, where one port at
a time with the others floating would give each its own copy of it. path_nets gives each such port's nets with pads
off the plates: the plane run keeps a port only with an island on each of them (ruling R4.8; plane/run.py).

Relief form (rulings R8.7, R8.11, R10.2; find_reliefs). A port is in the relief form where one of its pads reaches its
own plate on the pad's layer only through a thermal relief, whatever its connection form:
- a pad off the plates on a path island of its net (a mixed port, or a port with no node): the pad's connected copper
  of the net on that layer outside the plate touches the plate, lies wholly within RELIEF_MAX_M of it and holds no via
  of the net (_relief, ruling R8.5's detection kept as a classifier: spokes drawn as tracks, Kria's J_SOM240_1);
- a pad on a plate of its net on the port's mounting layer (a vias port's pad on its near plate, a rule-A pad node, an
  island port's pad on a plate): its joint to the plate is a relief by the board file's pad connection (a KiCad zone's
  thermal-relief mode, or the pad's own override: model.ZoneConnect) or by the copper (the plate covers under
  RELIEF_COVER_MAX of a RELIEF_RING_M ring just outside the pad, relative to RELIEF_MAX_M out) (_joint). KiCad stores a
  relief's spokes in the zone's fill, so such a pad touches its plate and the plane model takes it as on the plate.
The 2D model reads that form low against FastHenry (RELIEF_MISS: path_mixed_rail_spokes, path_mixed_rail_spokes_far
with the spokes as tracks, path_rail_spokes_in_fill and path_rail_spokes_far_in_fill with the same copper's spokes in
the fill; the known-limit rows of the path table), the optimistic side, and no physical fix was found: such a port
keeps its nodes and its islands, carries Port.relief (its relief pads) and a CAUTION, and its rail is not signed off
(report.verdict: NOT SIGNED OFF, FAIL stays FAIL). One relief pad is enough: that pad's share of the current is in
the form. A pad with no plate of its net on its layer (the gnd_trace form: Kria's C46, C56) is no relief, nor is a
pad at a pour's edge (the plate's edge through the pad covers the ring at least as the plate farther out does).

Plate-pad form (find_plate_pads). A pad lying on its plate (rule A) is that plate's copper: the plane model has no
term for the plate copper between such a pad and where the return current enters the planes (the other net's vias), so
it reads the same at every distance between them. FastHenry 3.0.1 at 100 MHz on a decap's copper, its VDD pad lying in
the F.Cu VDD plate with no via and its GND pad's two vias into the In1 GND plate, the pads 1.12, 2, 3 and 4 mm apart
(PLATE_PAD_MISS: path_plate_pad_p112, _p2, _p3, _p4, known-limit rows of the path table): 384.24, 462.39, 588.20 and
729.21 pH, against 327.4 pH at every pitch from the 2D chain with no body strip, -14.8 to -55.1 %, the optimistic side
(a relief's spokes are not the cause: path_mixed_rail_spokes, 474.20 pH in FastHenry, is 462.39 pH with its pad solid
in the plate, the pitch-2 row). A via in the pad does not clear the miss: one that ends in no other plate of its net is
a dead end and changes nothing (path_plate_pad_p2 and _p4 with a VDD via in the VDD pad: 327.6 and 327.5 pH against
327.4 pH with none), and path_plate_pad_p4 with a VDD via in the VDD pad into an In2 VDD plate, and a second one by the
far short (path_plate_pad_p4_via_in2, held out, the fifth row), is 522.0 pH in FastHenry against the 2D chain's 293.9,
-43.7 %. No measured via clears it. A two-pad part (exactly two pads, one on the rail, one on its reference:
branch.is_two_pad) carries its body strip in every run (branch._body_h, L'(w, h_s) x pad pitch), which more than covers
the form: with the strip kept (validated.path_l_with_body) the 2D chain reads 511.7, 656.5, 821.1, 985.7 and 952.2 pH
on the five rows, 33 to 82 % above FastHenry; such a part is never flagged. A part with more than two pads (an IC, a
connector, a regulator with GND pins) has no body strip (its pins are tied ideally, the FastHenry multi-pin
convention) and reads low. The misses that the notes and the verdict quote are the two-pad deck's chain read with no
body strip; a part with more pins reads its own figure (path_plate_pad_p4 with a third SW pad reads 368.6 pH, -49 %).
A local field solve is to replace these figures. So a port is in the form where its part has a pad on spec.net and one
on spec.ref_net, is not a two-pad part, and has a pad of either net on the port's mounting layer that lies on a plate
of its net there, whatever its vias or plated hole. That plate is taken with the pad's own via antipads filled back:
the copper within PAD_ON_PLATE_TOL_M of _Ctx.plate (every hole that holds a via or plated hole of the net filled), not
of Cavity.poly, which carries the antipad the facing plate cuts round the pad's own via or barrel. A part with pads of one net alone (a 0R link on its
plate, rule A: Kria's R161, R162, R156) takes its return under its pad and is not in the form; one rail pin on its plate
is enough (that pin's share of the current is in the form: conservative). A pad in Port.relief is the relief form's
alone, named once. Such a port keeps its nodes and islands, carries Port.plate_pads and a CAUTION, and its rail is not
signed off (report.verdict: NOT SIGNED OFF, FAIL stays FAIL).

Local correction set (local_ports; design 2026-12-23-plate-field-solve §7, §10). The ports a local field solve of a
window round the part corrects (pdn/plane/local): the plate-pad rule without its two-pad exemption, relief pads
counted, plus every relief port. A port is in the set where its part has a pad on spec.net and one on spec.ref_net
and a pad of either net on the port's mounting layer lies on that net's plate there (within PAD_ON_PLATE_TOL_M of
_Ctx.plate, its own via holes filled back, as find_plate_pads has it: _on_its_plate), whatever its vias, a pad in
Port.relief included; or where it has Port.relief (find_reliefs), whatever its part. A two-pad part (branch.is_two_pad)
is of kind "two_pad": on its own plate its body strip overstates the loop (FastHenry with a body drawn, design §2:
path_plate_pad_p112 +31.7 %, path_plate_pad_p4 +134.9 %), and the correction replaces it. Any other part is
"multi_pin". The project's switch for two-pad parts (two_pad=False) leaves a two-pad part out of the set unless it is
a relief port.

Copper. The island's net on every copper layer (tracks, arcs, pads, fills and via pads, as geometry.copper) inside the
window, less the plate region of each cavity whose plate of that net lies on that layer: Cavity.poly with its holes
that hold a via or plated hole of the net filled back (the antipads the other plate cuts around the net's own vias,
which the mesh fills back for attached vias). The island is what connects to the ports' pads through that copper and
the net's via barrels.
- Reference-net islands (ruling R3.2) are made of the layers from each port's mounting layer inward to the first
  layer that holds a plate of the net (a cavity's plate of it, anywhere on the board), that layer included; rail-net
  islands of every layer. The loop closes on that plate: reference copper reached deeper only adds parallel paths of
  larger loop area, and dropping them can only raise L (Thomson: the conservative side), where full-board reference
  fills would otherwise make the island the whole board. Copper on the other layers still faces the island's (h_ret).
- A via's pad is copper of a layer only where other copper of its net on that layer touches it, directly or through
  such pads (ruling R3.4): a ring alone in its antipad is not a current path, the barrel carries the current past it
  (and it is no facing copper, and no antipad copper of the barrel term, either).

Window. The box around the island's port pads grown by PATH_WINDOW0_M, doubled while some port reaches no entry, or
while some port's L (port_l_h: its own path, the other ports open, all entries shorted) changes by more than
max(PATH_WINDOW_RTOL L, PATH_WINDOW_ATOL_H) (ruling R3.1), up to PATH_WINDOW_MAX_M; the island is the last window's
(PathIsland.window_m). Removing copper can only raise the minimum-energy L (Thomson), so a truncated window errs on
the conservative side, by about its last change: 5 pH is under 2 % of an 0402 decap's loop.
- Cell budget (rulings R3.5, R3.7): a doubling whose window holds more than PATH_MAX_CELLS copper cells (counted as
  its layers are rasterized, before any network) is not taken. The island keeps the last window, with an INFO note
  "search stopped at <W> mm: cell budget" (conservative, as above). The first window is always built; every other
  build obeys the budget (ruling R3.10): the other net's island of a pair (below), over it, is not known (its pairs
  keep their own weights, conservative), and a port's lone build after a joint search, over it, leaves the port out.
- A port whose pads overlap another's at the path grid stops the search at the first window (no larger window clears
  it; ruling R3.10): both are left out with a CAUTION note.
- A port whose copper reaches no plate at the cap (or where the budget stopped the search) has no island: a note
  names its net, the layers of the copper searched and the window (and the budget, where it stopped the search).

Network: the DC solver's cut-cell network (dc/grid.py, dc/network.py, dc/vias.py) on a PATH_H_M grid, one node per
copper cell of each layer, links between neighbours from the copper on their shared face (L_face): its node rule and
in-plane links are dc.network's own (node_mask, inplane_links), not copies.
- R: sigma t L_face / h (sigma = 1 / RHO_CU_20, t the layer's copper) and the DC solver's via attachments: barrel
  segments (via_segment_conductance) and its spreading terms for a barrel in solid copper (discs, boosted links,
  Peaceman nodes).
- L, on the same links: the parallel-plate stack energy (ruling R3.11, which replaces R3.8 for copper of one island).
  The grid is every layer's, so the links at one lattice edge position (x or y, cell) on several layers stack: they
  are that position's column (dc.vias' Peaceman terms are columns of their own; a boost is a parallel conductor of its
  in-plane link, its width added to the link's). A column's energy is I^T M I / 2 (I its links' currents), M the mean
  of its two half cells' stack matrices (each cell holds half of each link). M is block diagonal over the columns,
  each block symmetric positive definite; w_l = M^-1 and the L Laplacian is B w_l B^T (sparse: it couples only
  stacked links).
  * One half cell. Return copper is rail or reference copper (coverage >= 1/2) at the cell on another layer that is
    not this island's (its plates and its port ties are return copper). Return copper between two links of the column
    splits it into runs. A run closes on the nearer of the nearest return copper above it and below it (equal: the one
    above); with none, on the farthest copper layer (the side where that is farther), the run noted (h_ret below). Its
    energy is the sum over its gaps (between two consecutive links of the run, and between its link nearest the
    return and the return) of mu0 g F h / (2 f) |the current of the run's links on the gap's far side from the
    return|^2, h / f = 1 / phi: g the gap (Stackup.z_between); phi its copper width over h (a link's: its face, edge
    corrected (below); between two links, the narrower's; the return's gap, its near link's); F its fringing (the
    return's gap: the microstrip factor at (w, g), w the near link's cell's local width; between two links: F_pair
    of their widths at g, below). It is the exact 1D energy of any current through the stack. One link alone (one
    layer, the common case) is mu0 h_ret F per square, h_ret the distance to its return: a link the mean of its two
    cells, the plan's weight (a narrow trace over a plane: microstrip). Out and back (A over B, I and -I): all of it
    in their gap, at the twin strip's factor; their return's distance holds none. The same way (stitched pours): the
    sum goes to the return, and the least energy is the near layer's alone (it shields the far one): never below one
    layer's, never above the equal split's (Thomson).
  * F_pair of two facing conductors at distance g, widths w_n <= w_w: the microstrip factor at (w_n, g) where w_w >=
    3 w_n (a plane-like return), else the twin strip's by image theory, L' = 2 L'_ms(w_n, g / 2) (exact for equal
    widths; mu0 g / w for wide pairs); 1 where w_n is inf (a cell holding no copper).
  * Pairs (ruling R3.8, kept here): where a run's return is a cell of the other net's island of these ports (R3.3: a
    rail trace over its port's GND pour) or of one of this island's port ties (a pad: an equipotential terminal, no
    link of the network), each the other's nearest copper (the other island's cell past that island's own copper: its
    run's return, as its own build finds it, so a pour stacked over a partner cell does not hide the pair; Task 5's
    path_stacked_parallel charged the gap twice, +59 %), the return's gap is the pair's: the narrower of the two takes
    mu0 g F_pair, the other none (PATH_PAIR_FLOOR of it, a zero kept finite); of equal widths, the one on the layer
    with the lower stackup index, nearer the top (ruling R3.15: the pair's own, so both partner builds agree, whatever
    their ports' order). Against one of this island's port ties the island's cell takes it, whatever the widths: a
    port on an island has no mounting branch (network.z_board), so nothing else holds the gap under its pads (Task 5's
    path_pad_over_own_pour read 29 % low with the pad's side taking it). The other net's island is its copper outside
    its plates joined to these ports' pads of that net (layers as above), found in this island's window.
  * h_ret: the island gets a CAUTION note when the return gaps of its runs with no copper facing them hold at least
    PATH_NO_FACING_SHARE of its inductive energy in the share solve (below; ruling R3.4): the rims of via pads in
    their antipads hold next to none, a trace with no plane under it nearly all, an out-and-back pair with nothing
    beyond it none.
  * Local width w: a cell's nearest track's or arc's width where tracks hold most of its copper; else (pours, pads
    and via pads) its copper's chord through it, the smaller of the copper's x and y runs through the cell (_chord):
    a pour strip w wide is the microstrip of its width, as a track of that width (F = 1 read a 5 mm pour at h_ret
    0.435 mm, F = 0.79, 30 % high: Task 5's path_pour_4via).
  * Via barrels, the mounting model's barrel term: between two layers it connects, the barrel's flux is the cells'
    (the sheets' L hold the field down to the barrel, as the near closure's strips: mount_inductance, R20.5); each
    plate of copper it passes in an antipad (copper within its pad radius + ANTIPAD_REACH_M) adds
    mu0 t / (2 pi) ln(r_a / r) (ports._plate_segment_l: r the barrel radius, r_a the distance to that copper). A
    segment with none is mu0 z / (2 pi) PATH_BARREL_LN_MIN (z its length): a short kept finite.
- Terminal edges: a link from a terminal (a pad, a plate) into the island is shortened by its part inside the
  terminal's copper, (c_t + c_o - 1/2) h from the two cells' coverages of that copper (dc.network's terminal edge
  correction, read from the raster), in both networks.

Terminals. A port's tie: the cells under its pads of the net (dc.network._pad_cells), one equipotential group. An
entry: plate cells that island cells meet (a link) or that a barrel of the island lands on (a via entry).
- A plate-edge contact run (contact cells joined on one layer) is first split into chains of cells adjacent along the
  plate's outline (ruling R3b.2: each cell placed on the outline ring nearest it, in order along that ring; a chain
  breaks where the next cell is not a neighbour, diagonals included, or lies on another ring, and a ring's last and
  first chains join across its start), then each chain into segments of at most PATH_EDGE_SEG_M of contact length
  along it, each one entry: its cells at one potential, its node at their centre weighted by the inductive current,
  inside the cavity's poly; r = contact length / 4 (a strip's equivalent radius), key "E<island key>.<k>" (k its
  place in entries), ViaNode.edge (a contact strip, not a barrel: nearfield.py, ruling R4.4), plate_l 0. No entry
  ties cells farther apart than PATH_EDGE_SEG_M plus one cell (a run round a plate's corner or along both sides of a
  slot is not one strip).
- A via entry: the barrel's plate cells, the via's key ("V<board index>", "H<ref>.<pad>"), its node at the via, r the
  barrel radius; plate_l the barrel through the cavity's near plate (ports._plate_segment_l) where it passes that
  plate in its antipad, 0 where the island's copper holds it there. That plate's term is left out of the barrel.
- Each attaches in the cavity whose plate it touches on the side facing the mounting layer of the island's first
  port (a plate two cavities share: the one toward the parts; Review Focus 5). A bridge has no port: Bridges.
- Shares: the inductive solve with every port tie at 1 and every entry at 0. An entry under PATH_MIN_SHARE is folded
  into the nearest kept one (nodes' distance, stackup z included; cells merged into its terminal: every entry is at
  0 in that solve, so shares add exactly); with none kept, the smallest into its nearest until all are. Then the
  PATH_MAX_NODES largest are kept and every other one is folded into its nearest kept one (ruling R3.10; not the
  smallest into its nearest one at a time, which can keep a merged pair in place of a larger entry). Entries are in
  descending share: entries[0] has the largest.

Reduction. Each network's interior cells are eliminated by a Schur complement onto the terminals (ports, then
entries; one sparse LU and one solve per terminal), entries[0]'s row and column dropped and the rest inverted: r_dc
and l, V_i - V(entries[0]) = sum_j Z_ij I_j, I_j the current into the island at terminal j (out at entries[0]). With
no port (a bridge, below) the terminals are entries[1:] alone. A reduced matrix that is not symmetric positive
definite (SPD_RTOL) drops the island with a CAUTION note and the ports' own notes.

Outputs per port: port_r_ohm and port_l_h its driving-point R and L with the other ports open and the entries
shorted; port_mm its path length weighted by that inductive solve's current (the integral of |K| over the copper
over the port current, K the sheet current, plus each barrel's length times its current). t_eff is the copper
thickness weighted the same way in the share solve: z_island scales r_dc by the plates' skin rule at that
thickness. window_m is the search window the island was built in, cells its copper cells there (port ties included),
main_layer the copper layer holding most of that copper (by covered area).
CAUTION where a path is longer than lambda/10 at f_max is the run's (plane/run.py), which knows f_max.

Bridges (ruling R2.5; find_bridges). A plate piece is a part of a cavity's polygon as mesh.py makes it (attached vias'
antipads filled back; a node lies in the part mesh._nearest_part gives, the mesh's own rule: ruling R3b.8). The plane
model joins two pieces only where they are one part, through a stitch run with two or more nodes on them, through one
port's nodes (its tie), or through a path island (its entries, and the ties of its ports: the islands of one port, of
either net, are one tie). Pieces so joined are a group. The sign-off group holds spec.port_ref's nodes or its islands'
entries; a floating group holds some port's node or island entry and is not the sign-off group. Pieces of no such
group (joined to no port) are not plates in a bridge build: copper a bridge may pass. Without a bridge a floating
group's ports couple to the rest only through the planes' capacitance (Kria: PS_1V2's R156, PS_3V3's C39). Where no
group holds the sign-off port's nodes or entries there is nothing to join the others to: a CAUTION "<net> sign-off
port <ref> has no node on the planes: plate pieces were not checked for bridges" (R3b.8), no bridge.
- The bridge's nets (rulings R3b.7, R3b.9): (a) pieces whose plate of a net N lies on one connected polygon of N's
  zone fills on that layer (fills within 2 HAIRLINE of one another are one) are joined on N, of one cavity or not, as
  are the pieces of one group; (b) a floating group apart from the sign-off group on exactly one net so gets that
  net's bridge; (c) a group apart on both nets, or on neither, gets both nets' bridges in series (assembly, below).
  (b') A net on which a plate of the group's pieces overlaps a sign-off piece's plate of it on the same layer by at
  least one cell of area (PATH_H_M^2) is joined at zero length (one sheet of copper): no crossing on it, and no
  CAUTION for it; (c') so a group with one net at zero length gets the other net's crossing alone, with the one-net
  INFO, and one with both at zero length is joined, no bridge. A bridge stamps as a loop element between entry
  columns whatever its net: one per group, its other net's crossing in its terminal block. Kria's floating groups
  are apart on neither net: PS_1V2's R156 and PS_3V3's C39 get (c); PS_1V2's C44, whose In6 plate lies on the
  sign-off piece's In6 plate, gets its GND crossing alone (c').
- The island: the net's copper outside the plates of the live pieces (the sign-off group's, every floating group's;
  holes filled back as Copper), joined to the floating group's plates without passing a plate of the sign-off group.
  Its copper is every layer's (R3.2 does not apply: a bridge has no port). On a net on which the build's groups are
  all joined under (a), that holds where the every-layer build's first window fits PATH_MAX_CELLS (its cells outside
  the plates; ruling R3b.10: copper left out only raises L, Thomson, so every layer's is the nearer the truth wherever
  it is affordable). Where it does not, the build falls back (ruling R3b.9 (a')) to the plate polygons that join the
  groups to the sign-off group alone, on their layers, in every window: those on a shortest chain from a group to the
  sign-off group of polygons and the groups whose plates meet them (the polygons both groups' plates meet, where there
  are any; one polygon's fills closed as Copper). The copper they hold is the copper joining the pieces on that net,
  where every layer's would spend the budget on copper that carries little of the crossing (Kria: every GND layer
  around R156's 123 mm^2 F.Cu piece, 234,535 cells in the first window). A shortcut through other copper is then left
  out (the conservative side), and an INFO note says so (Notes). On a net on which a group is apart, and in a build
  holding a group apart on it (merged, below), every layer's, whatever the first window holds. Either way the stack
  energy sees all the copper facing the island (return coverage from every layer's copper of both nets). Plate cells
  are terminals, not unknowns (ruling R3b.6): the raster leaves out a live plate's interior farther than 2 cells from
  its outline and from every barrel of the net through the layer (pad radius plus 2 cells), where no copper outside
  the plates can meet it; the copper under it still faces the island (return coverage from the copper itself). A plate
  cell belongs to one piece (of the live pieces covering at least half of it: the sign-off group's first, then the
  build's floating groups', then the others', pieces holding a node first; a piece narrower than a cell, a sliver,
  makes the copper cell it covers most a plate cell of its own). Copper that reaches another floating group merges the
  two into one build, restarted at PATH_WINDOW0_M (as ports merge). Builds are spec.net's first, then spec.ref_net's,
  each over the groups that need that net; the sign-off side of a net's builds is the sign-off group, the groups that
  do not need the net (their plate of it lies on the sign-off's polygon, (a), or on its plate, (b')) and the groups a
  bridge of the net has joined to it.
- Window: the floating groups' pieces (their outlines, holes filled) buffered by w (ruling R3b.6: not their box, so a
  large piece's window is its rim), doubled as Window while some group reaches no sign-off piece, or while the L of
  some group (its entries tied together, the sign-off group's grounded, the other groups open) changes by more than
  max(PATH_WINDOW_RTOL L, PATH_WINDOW_ATOL_H) (R3.1). The budget as Window, counting only copper cells outside the
  plates, and the first window too (R3b.6): a first window over it stops the search with nothing found (where the
  polygons' fallback applies, R3b.10, the fallback's first window). A group not joined on a net it needs at the cap
  (or where the budget stopped the search) gets no bridge: its entries are open in every island, and a CAUTION note
  per net it is not joined on, "<plate layer> plate piece at (x, y) mm of <net> reaches no other piece of its planes
  within <W> mm[ (search stopped at <W> mm: cell budget)]: its ports couple to the rest only through the planes'
  capacitance" (its largest piece holding a node, on its plate of the net, at the piece's centroid). So do the groups
  joined only through such a group.
- Entries as Terminals, a plate-edge run split where it passes from one piece to another. Each attaches in the cavity
  of the piece it joins (the group[0][0] carry: a port island's first port's mounting layer picks the cavity of a
  shared plate; a bridge's entry takes its piece's, where a shared plate holds a cell in a piece of each cavity the
  piece the cell rule gives: one holding a node). Shares: the inductive solve with the floating groups' entries at 1
  and the sign-off group's at 0, each side's normalised to 1 (they sum to 2). Folding keeps each piece's largest
  entry whatever its share, folds the others of a piece only into kept entries of the same piece (every entry of a
  piece is at one potential, so shares add exactly), and keeps those first under PATH_MAX_NODES (a bridge over more
  pieces than that keeps one entry per piece).
- Reduction as Reduction onto the kept entries. Island copper that joins some of the entries apart from the others (a
  separate piece of copper) is a bridge of its own, kept where it joins two groups; entries[0] is its largest share.
  ports, port_r_ohm, port_l_h and port_mm are (); key f"B<net>.<n>"; cells its copper cells; t_eff the copper
  thickness weighted by its first floating group's solve below.
- Assembly, two nets (R3b.7 (c)): per group, each net's group-tied R and L (its entries tied, every other entry at 0;
  over several islands of a net, in parallel). The island stamped is the one of the larger L (of the net's islands,
  the largest L's); the group's entries are opened in the others. It is re-referenced to an entry on the sign-off
  group where it has one (else on the sign-off side, else another group's), and the other net's R and L are added to
  every element of the group's terminal block: the crossings in series, so the group-tied R and L are the sums. This
  reads about 6 % low against FastHenry (path_bridge_two_nets: 0.940 x, a gated row, ruling R10.1), the optimistic
  side for sign-off, flagged by a CAUTION. Where moving the reference leaves a matrix that is not symmetric positive
  definite (_Made.in_series None), the group gets no bridge, as one not joined: its entries are open in every island
  (so are the groups joined only through it), with a CAUTION "<plate layer> plate piece at (x, y) mm joins the rest
  of its planes through its <net_a> and <net_b> crossings, but their series reduction is not positive definite: the
  bridge is left out, and its ports couple to the rest only through the planes' capacitance" (the stamped net's
  plate layer) in place of the not-joined one.
- Notes: one INFO per floating group of a bridge, "<plate layer> plate piece at (x, y) mm joins the rest of the <net>
  planes through <mm> mm of copper: <R> mOhm, <L> nH": R and L of the group's entries tied together, every other entry
  of the bridge at 0 (1 / the sum of the group's block of the reduced conductance and inverse-L matrices); mm the
  path length of that inductive solve at 1 A (as port_mm). A group of two nets has in its place "<plate layer> plate
  piece at (x, y) mm joins the rest of its planes through <mm_a> mm of <net_a> copper and <mm_b> mm of <net_b> copper
  in series: <R> mOhm, <L> nH" (spec.net first; R and L the sums) and a CAUTION "path island <key> (<plate layer>
  plate piece at (x, y) mm): its <net_a> and <net_b> crossings are summed in series; their loop is approximate" (the
  plate layer of the stamped net). A build on the polygons' fallback (R3b.10) has an INFO "path island <key> (<plate
  layer> plate piece at (x, y) mm): its <net> crossing uses only the shared <net> plate copper; the full <net> copper
  within <W> mm exceeds the cell budget" (W the first window). It, the no-facing CAUTION and the budget INFO are an
  island's, of every build whose crossing the island holds (its own and the ones it carries in series).

Units: m, ohm, H.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass, field, replace

import numpy as np
import scipy.sparse as sp
import shapely
from scipy import ndimage
from scipy.sparse.csgraph import connected_components, shortest_path
from scipy.sparse.linalg import splu
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box
from shapely.ops import nearest_points, unary_union

from ...arcs import arc_points
from ...constants import MU0, PLATING_DEFAULT_M, RHO_CU_20
from ...dc.grid import _column_lengths, _edges, _intervals, grid_shape, rasterize
from ...dc.network import (
    _X_LINKS,
    _Y_LINKS,
    _pad_cells,
    choose_sub,
    inplane_links,
    node_mask,
)
from ...dc.vias import via_attachments
from ...geometry import (
    HAIRLINE,
    QUAD_SEGS,
    _as_multi,
    _disc,
    _pad_poly,
    _shapes,
    pad_polygon,
)
from ...model import Board, Pad
from ...notes import CAUTION, INFO, UNVALIDATED, Note
from ...project import RailSpec
from ..mounting import microstrip_l_per_m
from .branch import SPD_RTOL, is_two_pad, unreturned
from .cavities import Cavity
from .mesh import _attached_polys, _mm, _nearest_part
from .physics import z_surface
from .ports import (
    ANTIPAD_REACH_M,
    PAD_ON_PLATE_TOL_M,
    Port,
    Stitch,
    ViaNode,
    _Copper,
    _plate_net,
    _plate_segment_l,
)

PATH_H_M = 0.1e-3  # cut-cell size of path networks (faces carry narrow tracks exactly, as the DC solver)
PATH_WINDOW0_M = 4e-3  # first window: this far beyond the island's port pads' bounding box
PATH_WINDOW_MAX_M = 32e-3  # the window doubles up to this
PATH_WINDOW_RTOL = 0.02  # doubling stops when every port's path L changes by less than this
PATH_WINDOW_ATOL_H = 5e-12  # or by less than this (ruling R3.1)
PATH_MAX_CELLS = 200_000  # a doubling whose window holds more copper cells than this is not taken (R3.5, R3.7)
PATH_EDGE_SEG_M = 1e-3  # a run of plate-edge contact is split into entries at most this long
PATH_MIN_SHARE = 0.05  # an entry carrying less of the inductive current is folded into its nearest kept one
PATH_MAX_NODES = 8  # entries per island
PATH_BARREL_LN_MIN = 1e-3  # a barrel segment with no antipad term: mu0 z / (2 pi) times this (a short kept finite)
PATH_NO_FACING_SHARE = 0.01  # the no-facing CAUTION: from this share of the island's inductive energy (ruling R3.4)
PATH_PAIR_FLOOR = 1e-3  # the cell of a facing pair that takes none of its energy: this much, a zero kept finite (R3.8)
RELIEF_MAX_M = 1.0e-3  # a thermal relief's copper lies wholly this close to its plate (_relief; rulings R8.5, R8.7)
# A pad's joint to its plate from the copper (_joint, ruling R10.2): the plate copper in a ring this wide just outside
# the pad. Narrower than any relief gap a board draws (KiCad's default 0.5 mm, Kria's 0.254 and 0.508 mm, the FastHenry
# decks' 0.12 mm), so on a relief the ring holds the spokes alone; as wide as PAD_ON_PLATE_TOL_M, the reach of a pad
# on its plate.
RELIEF_RING_M = 0.05e-3
# The joint is a relief where the plate copper covers less than this share of that ring, relative to the share it
# covers of a ring as wide RELIEF_MAX_M out (the plate round the pad beyond any relief's reach). Spokes cover their
# widths' share of the pad's edge: four 0.3 mm spokes 0.28 of a 1 mm pad's ring, two 0.14, against about 0.9 beyond
# (path_rail_spokes_in_fill). A pad on solid copper has the ring covered as the plate is; a pad at a pour's edge
# (Kria's C245, R156, C122, C123, C31: 0.22 to 0.64 of the ring) has it covered at least as much as the plate farther
# out, since the edge runs past the pad. A relief whose spokes cover more of the edge than this is not caught by the
# copper; the board file's pad connection still catches it on a KiCad board.
RELIEF_COVER_MAX = 0.5
# The relief form's FastHenry cases and the 2D chain's error on each at h = 0.5 mm (validated.path_rows; the
# known-limit rows of validation/test_path_cases.py, which pin these values): its notes and the verdict quote them.
# The first two draw the spokes as tracks (C1 a mixed port), the last two the same copper with the spokes in the
# plate's fill, as KiCad stores a thermal relief (C1 a vias port on its near plate; ruling R10.2)
RELIEF_MISS = {"path_mixed_rail_spokes": -0.3141, "path_mixed_rail_spokes_far": -0.3011,
               "path_rail_spokes_in_fill": -0.3072, "path_rail_spokes_far_in_fill": -0.3122}
# The plate-pad form's FastHenry cases (tools/fasthenry/make_cases.py PATH_PLATE_PAD: C1's VDD pad lying in the F.Cu
# VDD plate with no via, its centre 1.12, 2, 3 and 4 mm from its GND pad's, whose two vias enter the In1 GND plate; and
# PATH_PLATE_PAD_VIA: the 4 mm copper with a via in the VDD pad into an In2 VDD plate) and the 2D chain's error on each
# with no body strip at h = 0.5 mm (validated.path_rows; the known-limit rows of validation/test_path_cases.py, which
# pin these values): the 2D chain has no term for the plate copper between such a pad and where the return enters the
# planes. A two-pad part's body strip more than covers it (validated.path_l_with_body: above FastHenry on each); a part
# with no body strip reads low.
PLATE_PAD_MISS = {"path_plate_pad_p112": -0.1478, "path_plate_pad_p2": -0.2918, "path_plate_pad_p3": -0.4433,
                  "path_plate_pad_p4": -0.5510, "path_plate_pad_p4_via_in2": -0.4369}
# The path model's version (port islands and bridges alike): the plane run's cache key holds it (plane/run.py), so a
# changed island or bridge model never reuses an entry built with the old one. Change it with the model.
PATH_MODEL_VERSION = "paths 2: port islands, mixed ports and bridges (copper-path plan Tasks 3-5, 8b)"
_SIGMA = 1.0 / RHO_CU_20
_INPLANE, _EXTRA, _BARREL = 0, 1, 2


@dataclass(frozen=True)
class PathIsland:
    key: str  # f"I{net}.{n}"; a bridge's f"B{net}.{n}"
    net: str  # spec.net or spec.ref_net
    ports: tuple[str, ...]  # Port.name of each port whose pads of `net` sit on it (ports order); () for a bridge
    entries: tuple[ViaNode, ...]  # entry columns; entries[0] is the reference terminal
    plate_l: tuple[float, ...]  # per entry: its barrel through the near plate (as Port.plate_l); 0 at a plate edge
    r_dc: np.ndarray  # (T, T) ohm, T = len(ports) + len(entries) - 1: terminals = ports, then entries[1:],
    # referenced to entries[0]; symmetric positive definite, read-only
    l: np.ndarray  # (T, T) H, same terminals; symmetric positive definite, read-only
    t_eff: float  # m, current-weighted copper thickness of the inductive solve (skin scaling)
    port_r_ohm: tuple[float, ...]  # per port: its own path, the others open, all entries shorted together
    port_l_h: tuple[float, ...]
    port_mm: tuple[float, ...]  # per port: inductive-current-weighted path length
    notes: tuple[Note, ...]
    shares: tuple[float, ...] = ()  # per entry: its share of the inductive current, every port tie at 1 (descending);
    # a bridge's: the floating groups' entries at 1, the sign-off group's at 0, each side's summing to 1
    window_m: float = 0.0  # the window of the search the island was built in (module docstring: Window)
    cells: int = 0  # its copper cells in that window (port ties included)
    main_layer: str = ""  # the layer holding most of its copper there (covered area); "" for a bridge


def z_island(isl: PathIsland, f: np.ndarray) -> np.ndarray:
    """(F, T, T) terminal impedance of the island: r_dc s(f) + j w l, s(f) = Re z_surface(f, RHO_CU_20, t_eff) /
    (RHO_CU_20 / t_eff), the plates' skin rule at the island's current-weighted thickness (1 at DC)."""
    f = np.asarray(f, dtype=np.float64).reshape(-1)
    t = isl.t_eff
    s = z_surface(f, RHO_CU_20, t).real / (RHO_CU_20 / t)
    return isl.r_dc[None] * s[:, None, None] + 1j * (2 * np.pi * f)[:, None, None] * isl.l[None]


# ---- copper inside a window ------------------------------------------------------------------------------------------

def _near(b, bx) -> bool:
    return b[0] <= bx[2] and b[2] >= bx[0] and b[1] <= bx[3] and b[3] >= bx[1]


def _coverage(poly, bounds, h: float, sub: int) -> np.ndarray:
    """(ny, nx) copper fraction of each cell of the grid of `bounds` (dc.grid.rasterize's coverage, no faces)."""
    nx, ny = grid_shape(bounds, h)
    if poly is None or poly.is_empty:
        return np.zeros((ny, nx))
    dy = h / sub
    k, xa, xb = _intervals(_edges(poly), bounds[1] + 0.5 * dy, dy, ny * sub)
    return np.clip(_column_lengths(k // sub, xa, xb, bounds[0], h, ny, nx) / sub, 0.0, 1.0)


def _filled_back(geom, pts: np.ndarray):
    """`geom` with every hole that holds one of the points `pts` filled back (module docstring: Copper)."""
    parts = [g for g in getattr(geom, "geoms", [geom]) if g.geom_type == "Polygon" and not g.is_empty]
    holes = [(i, k, Polygon(r)) for i, g in enumerate(parts) for k, r in enumerate(g.interiors)]
    if not holes or not len(pts):
        return geom
    _, hit = shapely.STRtree([h for _, _, h in holes]).query(shapely.points(pts), predicate="within")
    drop: dict[int, set[int]] = {}
    for n in set(hit.tolist()):
        drop.setdefault(holes[n][0], set()).add(holes[n][1])
    return MultiPolygon([Polygon(g.exterior, [r for k, r in enumerate(g.interiors) if k not in drop[i]])
                         if i in drop else g for i, g in enumerate(parts)])


def _touching(discs: list, others: list) -> list:
    """The via pads of `discs` that other copper of their net on the layer (`others`) touches, directly or through
    such pads (within 2 HAIRLINE, the gap window() closes). A pad alone in its antipad is not a sheet: the barrel
    carries the current past it (ruling R3.4)."""
    if not discs or not others:
        return []
    arr = np.empty(len(discs), dtype=object)
    arr[:] = discs
    oth = np.empty(len(others), dtype=object)
    oth[:] = others
    tree, keep = shapely.STRtree(arr), np.zeros(len(discs), dtype=bool)
    keep[tree.query(oth, predicate="dwithin", distance=2 * HAIRLINE)[1]] = True  # each large polygon prepared once
    new = np.flatnonzero(keep)
    while len(new):
        near = np.unique(tree.query(arr[new], predicate="dwithin", distance=2 * HAIRLINE)[1])
        new = near[~keep[near]]
        keep[new] = True
    return [d for d, k in zip(discs, keep) if k]


class _Ctx:
    """One find_islands call: the board, its cavities and the rail, with the copper looked up once."""

    def __init__(self, board: Board, spec: RailSpec, cavities: list[Cavity], ports: list[Port]):
        self.board, self.st, self.cavities = board, board.stackup, cavities
        self.net, self.ref_net = spec.net, spec.ref_net
        self.order = {p.name: k for k, p in enumerate(ports)}
        self.copper = _Copper(board)
        self.idx = _shapes(board)
        self._zones: dict = {}
        self._plates: dict = {}
        self._subs: dict = {}
        self._off_plate: dict = {}
        self._searched: dict = {}  # searched()'s results, by port name
        self._windows: dict = {}  # window()'s results, by window (the last two)

    def other(self, net: str) -> str:
        return self.ref_net if net == self.net else self.net

    def plate_layer(self, c: Cavity, net: str) -> str:
        return c.rail_layer if net == self.net else c.ref_layer

    def searched(self, port: Port) -> tuple[str, ...]:
        """The nets an island of `port` is searched on (module docstring: Which ports): with no node, each net of the
        pair it has pads off the plates of; with via nodes of one net, the other net where its mounting finds no
        return there (branch.unreturned) and it has pads off that net's plates; else none."""
        if port.name not in self._searched:
            nets = (self.net, self.ref_net) if not port.nodes else (unreturned(self.board, port, self.net,
                                                                               self.ref_net, self.cavities),)
            self._searched[port.name] = tuple(n for n in dict.fromkeys(nets) if n and self.pads_off_plate(port, n))
        return self._searched[port.name]

    def pads_off_plate(self, port: Port, net: str) -> list[Pad]:
        """The port's pads of `net` that do not lie on a plate of it (module docstring: Which ports)."""
        key = (port.name, net)
        if key not in self._off_plate:
            self._off_plate[key] = [p for p in self.board.pads
                                    if p.ref == port.ref and p.net == net and not _on_plate(self, p, net)]
        return self._off_plate[key]

    def layers_for(self, net: str, ports: list[Port]) -> set[str] | None:
        """The copper layers an island of `net` holding these ports is made of (module docstring: Copper, ruling R3.2):
        for the reference net each port's mounting layer and the layers inward from it to the first plate of the net
        (included); None, every layer, for the rail."""
        if net == self.net:
            return None
        names = [c.name for c in self.st.copper]
        plates = {self.plate_layer(c, net) for c in self.cavities}
        out: set[str] = set()
        for p in ports:
            k = self.st.index(p.layer)
            step = 1 if 2 * k < len(names) - 1 else -1  # inward: toward the far side of the stackup
            while 0 <= k < len(names):
                out.add(names[k])
                if names[k] in plates:
                    break
                k += step
        return out

    def sub(self, net: str) -> int:
        if net not in self._subs:
            self._subs[net] = choose_sub(self.board, net, PATH_H_M)
        return self._subs[net]

    def _zone_polys(self, layer: str, net: str) -> list:
        key = (layer, net)
        if key not in self._zones:
            polys = []
            for z in self.idx.zones.get(key, ()):
                for ring in z.filled:
                    if len(ring) >= 3:
                        p = Polygon(ring)
                        polys.append(p if p.is_valid else p.buffer(0))
            self._zones[key] = polys
        return self._zones[key]

    def outlines(self, layer: str, net: str) -> list:
        """(outline polygon, model.ZoneConnect) of each zone of `net` on `layer` whose pad connection the board gives
        (Zone.connects; none for a board built in code)."""
        key = ("outline", layer, net)
        if key not in self._zones:
            out = []
            for z in self.idx.zones.get((layer, net), ()):
                for rings, zc in zip(z.outlines, z.connects):
                    if len(rings[0]) >= 3:
                        p = Polygon(rings[0], [r for r in rings[1:] if len(r) >= 3])
                        out.append((p if p.is_valid else p.buffer(0), zc))
            self._zones[key] = out
        return self._zones[key]

    def fill_near(self, layer: str, net: str, bounds) -> object:
        """The union of the net's fills on `layer` clipped to the box `bounds` (x0, y0, x1, y1)."""
        parts = [shapely.clip_by_rect(p, *bounds) for p in self._zone_polys(layer, net) if _near(p.bounds, bounds)]
        return unary_union(parts) if parts else Polygon()

    def window(self, layer: str, net: str, bx) -> tuple:
        """The net's copper on `layer` inside the box bx (as geometry.copper: tracks, arcs, pads, fills, and via pads;
        gaps under 2 HAIRLINE closed), its pads, fills and via pads alone, and its tracks and arcs as (centre lines,
        widths). A via's pad is copper only where other copper of the net touches it (ruling R3.4; _touching)."""
        b = bx.wkb  # a window is a box (a port island's) or a polygon (a bridge's)
        if b not in self._windows:
            if len(self._windows) >= 2:
                del self._windows[next(iter(self._windows))]
            self._windows[b] = {}
        got = self._windows[b]
        if (layer, net) not in got:
            got[(layer, net)] = self._window(layer, net, bx)
        return got[(layer, net)]

    def _window(self, layer: str, net: str, bx) -> tuple:
        key, b = (layer, net), bx.bounds
        lines, widths, wide = [], [], []
        for t in self.idx.tracks.get(key, ()):
            r = t.width / 2
            if _near((min(t.start[0], t.end[0]) - r, min(t.start[1], t.end[1]) - r, max(t.start[0], t.end[0]) + r,
                      max(t.start[1], t.end[1]) + r), b):
                lines.append(LineString([t.start, t.end]) if t.start != t.end else Point(t.start))
                widths.append(t.width)
        for a in self.idx.arcs.get(key, ()):
            pts = np.asarray(arc_points(a.start, a.mid, a.end))
            r = a.width / 2
            if _near((pts[:, 0].min() - r, pts[:, 1].min() - r, pts[:, 0].max() + r, pts[:, 1].max() + r), b):
                lines.append(LineString(pts))
                widths.append(a.width)
        for p in self.idx.pads.get(key, ()):
            g = _pad_poly(self.idx, p)
            if _near(g.bounds, b):
                wide.append(g)
        for z in self._zone_polys(layer, net):
            if _near(z.bounds, b):
                wide.append(z.intersection(bx))
        arr = np.empty(len(lines), dtype=object)
        arr[:] = lines
        tracks = list(shapely.buffer(arr, np.asarray(widths) / 2, quad_segs=QUAD_SEGS)) if lines else []
        if tracks or wide:
            li = self.st.index(layer)
            discs = []
            for v in self.idx.vias.get(net, ()):
                lo, hi = sorted((self.st.index(v.layers[0]), self.st.index(v.layers[1])))
                r = v.diameter / 2
                if lo <= li <= hi and _near((v.center[0] - r, v.center[1] - r, v.center[0] + r, v.center[1] + r), b):
                    discs.append(_disc(self.idx, v))
            wide += _touching(discs, [*tracks, *wide])
        if not lines and not wide:
            return MultiPolygon(), MultiPolygon(), ([], [])
        full = unary_union([*tracks, *wide])
        full = full.buffer(HAIRLINE, join_style="mitre").buffer(-HAIRLINE, join_style="mitre").intersection(bx)
        return _as_multi(full), _as_multi(unary_union(wide).intersection(bx)) if wide else MultiPolygon(), (
            lines, widths)

    def plate(self, layer: str, net: str):
        """The plate region of `net` on `layer`: the poly of every cavity whose plate of `net` is that layer, with
        the holes that hold a via or plated hole of the net filled back (module docstring: Copper)."""
        key = (layer, net)
        if key not in self._plates:
            self._plates[key] = self.filled([c.poly for c in self.cavities if self.plate_layer(c, net) == layer],
                                            layer, net)
        return self._plates[key]

    def filled(self, polys: list, layer: str, net: str):
        """The union of `polys` (plate copper of `net` on `layer`) with every hole that holds a via or plated hole of
        the net filled back (module docstring: Copper)."""
        if not polys:
            return MultiPolygon()
        li = self.st.index(layer)
        pts = [v.center for v in self.idx.vias.get(net, ())
               if min(self.st.index(x) for x in v.layers) <= li <= max(self.st.index(x) for x in v.layers)]
        pts += [p.center for p in self.idx.pads.get((layer, net), ()) if p.drill > 0]
        return _filled_back(unary_union(polys), np.asarray(pts, dtype=float).reshape(-1, 2))


def _on_plate(ctx: _Ctx, pad: Pad, net: str) -> bool:
    """Whether the pad lies on a plate of its net: its copper within PAD_ON_PLATE_TOL_M of the poly of a cavity whose
    plate of `net` is one of the pad's layers (ports.py, rule A)."""
    g = None
    for c in ctx.cavities:
        if ctx.plate_layer(c, net) in pad.layers:
            g = pad_polygon(pad) if g is None else g
            if shapely.distance(c.poly, g) <= PAD_ON_PLATE_TOL_M:
                return True
    return False


# ---- the network of one window ---------------------------------------------------------------------------------------

@dataclass
class _Entry:  # an entry candidate: plate groups held at one potential
    groups: list[int]
    li: int  # its plate's layer (index into _Build.layers)
    key: str | None  # a via entry's key; None: a plate-edge segment
    xy: tuple[float, float] | None  # a via entry's centre (an edge segment's comes from the share solve)
    r: float  # a via entry's barrel radius; an edge segment's contact length / 4
    via: tuple | None = None  # a via entry: (drill, the layer indices of its island attachments)
    cells: np.ndarray | None = None  # an edge segment's plate cells
    part: int = -1  # a bridge's entry: the plate piece it joins (_Pieces index; module docstring: Bridges)


class _Build:
    """The R and L networks of one group of ports (one net) in one window, and their reduction (module docstring)."""

    def __init__(self, ctx: _Ctx, net: str, group: list[tuple[Port, list[Pad]]], w: float, *,
                 budget: int | None = None, bx=None, component_only: bool = False):
        """budget: PATH_MAX_CELLS for a doubling (over it the build stops at over_budget, ruling R3.5); bx: the
        window's box when given (a partner build, _partner), else the ports' pads' box grown by w; component_only:
        the island's copper alone, no entries, weights or reduction (_partner)."""
        self.ctx, self.net, self.group, self.w = ctx, net, group, w
        self.budget, self.component_only = budget, component_only
        self.over_budget = False
        self.budget_stop = False  # set by _grow: the next doubling was over the budget (ruling R3.5)
        self.reached = False
        self.entries: list[_Entry] = []
        self.island_layers: list[str] = []
        self.error: str | None = None
        self.port_l: np.ndarray | None = None
        self._width_cov: dict = {}  # _local_width's coverages of copper not on this build's grids
        self._chords: dict = {}  # _local_width's chords per (layer, net)
        self.ok = self._grid(bx)
        if self.ok:
            self._links()
            self._groups()
            if self.error is None:
                self._component()
                if self.reached:
                    self._weights()
                    self._reduce_l()

    # -- geometry and nodes
    def _grid(self, bx) -> bool:
        ctx, h = self.ctx, PATH_H_M
        pads = [p for _, ps in self.group for p in ps]
        polys = [pad_polygon(p) for p in pads]
        if bx is None:
            bx = box(min(g.bounds[0] for g in polys) - self.w, min(g.bounds[1] for g in polys) - self.w,
                     max(g.bounds[2] for g in polys) + self.w, max(g.bounds[3] for g in polys) + self.w)
        self.bx = bx
        self.bounds = self.bx.bounds
        nx, ny = grid_shape(self.bounds, h)
        sub = ctx.sub(self.net)
        allowed = self._layers_allowed()
        self.layers, self.grids, self.wide_cov, self.plate_cov, self.lines, self.pad_cov = [], [], [], [], [], []
        self.plate_geoms: list = []  # per layer: the plate region in the window (its outline orders contact runs)
        self._outlines: dict = {}
        pad_layers = {}
        for p, g in zip(pads, polys):
            for layer in p.layers:
                pad_layers.setdefault(layer, []).append(g)
        masks, n = [], 0
        self.n_free = 0  # the cells counted against the budget (_counted)
        for c in ctx.st.copper:
            if allowed is not None and c.name not in allowed:
                continue
            full, wide, lines = ctx.window(c.name, self.net, self.bx)
            if full.is_empty:
                continue
            pl = self._plate_geom(c.name)
            pl = pl.intersection(self.bx) if not pl.is_empty else pl
            g = rasterize(self._raster_geom(c.name, full, pl), self.bounds, h, sub, c.name)
            m = node_mask(g)  # the DC solver's nodes
            plate_cov = _coverage(pl, self.bounds, h, sub)
            n += int(m.sum())
            self.n_free += self._counted(m, plate_cov)
            if self.budget is not None and self.n_free > self.budget:
                self.over_budget = True
                return False
            masks.append(m)
            self.layers.append(c.name)
            self.grids.append(g)
            self.plate_geoms.append(pl)
            self.plate_cov.append(plate_cov)
            if self.component_only:
                continue
            self.wide_cov.append(_coverage(wide, self.bounds, h, sub))
            self.pad_cov.append(_coverage(unary_union(pad_layers[c.name]), self.bounds, h, sub)
                                if c.name in pad_layers else np.zeros((ny, nx)))
            self.lines.append(lines)
        if not self.layers:
            return False
        self.node_index = np.full((len(self.layers), ny, nx), -1, dtype=np.int64)
        k = 0
        for li, m in enumerate(masks):
            cnt = int(m.sum())
            self.node_index[li][m] = np.arange(k, k + cnt)
            k += cnt
        self.n_cells = n
        nl = len(self.layers)
        li_, jj, ii = np.nonzero(self.node_index >= 0)  # raw-major order: the k-th is node k
        self.c_li, self.c_j, self.c_i = li_, jj, ii
        self.c_cov = np.array([0.0]) if n == 0 else np.concatenate(
            [self.grids[k].coverage[jj[li_ == k], ii[li_ == k]] for k in range(nl)]).astype(np.float64)
        self.c_plate = np.zeros(n, dtype=bool)
        for k in range(nl):
            sel = li_ == k
            self.c_plate[sel] = self.plate_cov[k][jj[sel], ii[sel]] >= 0.5
        return n > 0

    def _layers_allowed(self) -> set[str] | None:
        """The copper layers of the build (None: every layer): ruling R3.2's for a port island."""
        return self.ctx.layers_for(self.net, [p for p, _ in self.group])

    def _plate_geom(self, layer: str):
        """The plate region of the build's net on `layer` (module docstring: Copper)."""
        return self.ctx.plate(layer, self.net)

    def _raster_geom(self, layer: str, full, plate):
        """The copper of `layer` the network is made of: `full`, the net's copper in the window (a bridge leaves out
        its plates' interiors)."""
        return full

    @staticmethod
    def _counted(mask: np.ndarray, plate_cov: np.ndarray) -> int:
        """The cells of a layer (its node mask, its plate coverage) counted against PATH_MAX_CELLS: every copper cell
        (rulings R3.5, R3.7; a bridge counts its copper outside the plates)."""
        return int(mask.sum())

    def _links(self) -> None:
        st = self.ctx.st
        a, b, face, li = [], [], [], []
        self.inplane = []  # (layer index, direction, mask, start, stop) per face array, for the current densities
        off = 0
        for q, (k, m, ia, ib, f) in enumerate(inplane_links(self.grids, self.node_index)):  # the DC solver's links
            cnt = len(ia)
            a.append(ia)
            b.append(ib)
            face.append(f)
            li.append(np.full(cnt, k))
            self.inplane.append((k, q % 2, m, off, off + cnt))
            off += cnt
        self.n_inplane = off
        att = via_attachments(self.ctx.board, self.net, self.layers, self.grids, self.node_index, self.n_cells,
                              _SIGMA, RHO_CU_20)
        self.n = self.n_cells + att.n_aux
        self.cell_of = np.concatenate([np.arange(self.n_cells), np.full(att.n_aux, -1)])
        for x, y, _ in att.extra:
            if x >= self.n_cells:
                self.cell_of[x] = y
        self.node_plate = self.c_plate[self.cell_of]
        self.discs = att.discs
        a_in, b_in = np.concatenate(a), np.concatenate(b)
        t_in = np.array([st.layer(self.layers[k]).thickness for k in range(len(self.layers))])[np.concatenate(li)]
        self.face = np.concatenate(face)
        ex = np.array(att.extra, dtype=np.float64).reshape(-1, 3)
        br = np.array(att.barrel, dtype=np.float64).reshape(-1, 3)
        self.barrel_info = att.barrel_info
        self.a = np.concatenate([a_in, ex[:, 0].astype(np.int64), br[:, 0].astype(np.int64)])
        self.b = np.concatenate([b_in, ex[:, 1].astype(np.int64), br[:, 1].astype(np.int64)])
        self.kind = np.concatenate([np.full(len(a_in), _INPLANE), np.full(len(ex), _EXTRA), np.full(len(br), _BARREL)])
        self.g_r = np.concatenate([_SIGMA * t_in * self.face, ex[:, 2], br[:, 2]])
        self.link_li = np.concatenate([np.concatenate(li), self.c_li[self.cell_of[ex[:, 1].astype(np.int64)]]
                                       if len(ex) else np.zeros(0, np.int64), np.full(len(br), -1)]).astype(np.int64)
        # the plates are the plane model's: no link between two plate nodes
        self.live = ~(self.node_plate[self.a] & self.node_plate[self.b])

    def _groups(self) -> None:
        """Equipotential groups: each via disc (dc.vias), each port's pads (a disc touching a pad joins it)."""
        ea, eb = [], []
        for cells, _ in self.discs:
            ea.append(cells[:-1])
            eb.append(cells[1:])
        self.port_cells = []
        for _, pads in self.group:
            got = [_pad_cells(p, self.layers, self.grids, self.node_index) for p in pads]
            cells = np.unique(np.concatenate(got)) if got else np.zeros(0, np.int64)
            cells = cells[~self.c_plate[cells]]
            self.port_cells.append(cells)
            ea.append(cells[:-1])
            eb.append(cells[1:])
        ea = np.concatenate(ea) if ea else np.zeros(0, np.int64)
        eb = np.concatenate(eb) if eb else np.zeros(0, np.int64)
        merge = sp.coo_matrix((np.ones(len(ea)), (ea, eb)), shape=(self.n, self.n))
        self.n_groups, self.grp = connected_components(merge, directed=False)
        self.port_group = np.full(len(self.group), -1)
        for k, cells in enumerate(self.port_cells):
            if len(cells):
                self.port_group[k] = self.grp[cells[0]]
        pg = self.port_group[self.port_group >= 0]
        if len(set(pg.tolist())) < len(pg):
            names = [p.name for (p, _), g in zip(self.group, self.port_group) if g >= 0]
            self.error = (f"the {self.net} pads of {', '.join(names)} overlap at the path grid "
                          f"({PATH_H_M * 1e3:.2g} mm)")
            return
        self.g_plate = np.zeros(self.n_groups, dtype=bool)
        np.logical_or.at(self.g_plate, self.grp, self.node_plate)
        self.g_plate[pg] = False  # a pad whose via disc reaches the plate: the port touches it
        self.g_port = np.full(self.n_groups, -1)
        for k, g in enumerate(self.port_group):
            if g >= 0:
                self.g_port[g] = k

    def _component(self) -> None:
        """The island: the groups joined to the ports' pads without passing a plate; its contact plate groups."""
        ga, gb = self.grp[self.a], self.grp[self.b]
        free = ~self.g_plate
        m = self.live & free[ga] & free[gb] & (ga != gb)
        adj = sp.coo_matrix((np.ones(int(m.sum())), (ga[m], gb[m])), shape=(self.n_groups,) * 2)
        _, comp = connected_components(adj, directed=False)
        pg = self.port_group[self.port_group >= 0]
        self.g_island = free & np.isin(comp, comp[pg]) if len(pg) else np.zeros(self.n_groups, dtype=bool)
        isl_layers = set(self.c_li[self.cell_of[np.flatnonzero(self.g_island[self.grp])]].tolist()) \
            if self.g_island.any() else set()
        self.island_layers = [self.layers[k] for k in sorted(isl_layers)]
        ci = self.live & ((self.g_island[ga] & self.g_plate[gb]) | (self.g_plate[ga] & self.g_island[gb]))
        self.contact = ci  # links from the island into a plate
        if not ci.any() or self.component_only:
            return
        reach = set(np.where(self.g_island[ga[ci]], comp[ga[ci]], comp[gb[ci]]).tolist())
        self.reached = bool(len(pg) == len(self.group) and all(comp[g] in reach for g in pg))
        self._entries(ga, gb)

    def _entries(self, ga, gb) -> None:
        h = PATH_H_M
        ci = self.contact
        plate_g = np.where(self.g_plate[ga], ga, gb)
        plate_node = np.where(self.g_plate[ga], self.a, self.b)
        isl_node = np.where(self.g_plate[ga], self.b, self.a)
        entries: list[_Entry] = []
        via_of: dict[int, int] = {}
        nb = len(self.barrel_info)
        first_barrel = len(self.a) - nb
        for k in np.flatnonzero(ci & (self.kind == _BARREL)):
            g = int(plate_g[k])
            name, x, y, _, _, _ = self.barrel_info[k - first_barrel]
            isl_li = int(self.c_li[self.cell_of[isl_node[k]]])
            if g in via_of:
                entries[via_of[g]].via[1].add(isl_li)
                continue
            key, drill = _via_key(self.ctx.board, name)
            via_of[g] = len(entries)
            entries.append(_Entry([g], int(self.c_li[self.cell_of[plate_node[k]]]), key, (x, y),
                                  drill / 2 + PLATING_DEFAULT_M, (drill, {isl_li})))
        # plate-edge contact: per plate cell, the copper length of its in-plane links into the island
        edge = ci & (self.kind == _INPLANE) & ~np.isin(plate_g, list(via_of))
        cells = self.cell_of[plate_node[edge]]
        contact = np.zeros(self.n_cells)
        face = np.concatenate([self.face, np.zeros(len(self.a) - self.n_inplane)])
        np.add.at(contact, cells, face[edge] * h)
        edge_g = set(plate_g[ci & ~np.isin(plate_g, list(via_of))].tolist())
        for li in range(len(self.layers)):
            mine = np.flatnonzero(np.isin(self.grp[:self.n_cells], list(edge_g)) & (self.c_li == li))
            if not len(mine):
                continue
            mask = np.zeros(self.node_index.shape[1:], dtype=bool)
            mask[self.c_j[mine], self.c_i[mine]] = True
            lab, n_run = ndimage.label(mask, structure=np.ones((3, 3), dtype=bool))
            run_of = lab[self.c_j[mine], self.c_i[mine]]
            for r in range(1, n_run + 1):
                for cells in self._split_run(mine[run_of == r]):
                    for chain in self._chains(cells, li):
                        entries.extend(self._segments(chain, contact, li))
        self.entries = entries

    def _split_run(self, cells: np.ndarray) -> list[np.ndarray]:
        """A plate-edge contact run's cells as the runs segmented into entries: the run itself (a bridge splits it
        where it passes from one plate piece to another)."""
        return [cells]

    def _outline(self, li: int):
        """The outline of layer li's plate region in the window, as its segments: (an STRtree of them, each one's ring,
        its distance from its ring's start, its start point, its unit direction, its length); None for no plate."""
        if li not in self._outlines:
            geom = self.plate_geoms[li]
            rings = [r for g in getattr(geom, "geoms", [geom]) if g.geom_type == "Polygon" and not g.is_empty
                     for r in (g.exterior, *g.interiors)]
            parts = []
            for k, r in enumerate(rings):
                xy = np.asarray(r.coords, dtype=np.float64)
                a, b = xy[:-1], xy[1:]
                length = np.hypot(*(b - a).T)
                ok = length > 0
                start = np.concatenate([[0.0], np.cumsum(length)[:-1]])
                parts.append((np.full(int(ok.sum()), k), start[ok], a[ok], b[ok], length[ok]))
            if not parts or not sum(len(x[0]) for x in parts):
                self._outlines[li] = None
            else:
                ring, start, a, b, length = (np.concatenate(x) for x in zip(*parts))
                tree = shapely.STRtree(shapely.linestrings(np.stack([a, b], axis=1)))
                self._outlines[li] = (tree, ring, start, a, (b - a) / length[:, None], length)
        return self._outlines[li]

    def _chains(self, cells: np.ndarray, li: int) -> list[np.ndarray]:
        """A plate-edge contact run's cells as chains along the plate's outline (ruling R3b.2): each cell at the point
        of the outline nearest its centre (its ring, and its distance along the ring), in that order; a chain ends
        where the next cell is no neighbour of it (8-connected) or lies on another ring, and a ring's last chain and
        its first are one where they meet across the ring's start."""
        outline = self._outline(li)
        if outline is None or len(cells) < 2:
            return [cells]
        tree, ring, start, a, u, length = outline
        h = PATH_H_M
        pts = np.stack([self.bounds[0] + (self.c_i[cells] + 0.5) * h, self.bounds[1] + (self.c_j[cells] + 0.5) * h], 1)
        inp, hit = tree.query_nearest(shapely.points(pts), all_matches=False)
        seg = np.empty(len(cells), dtype=np.int64)
        seg[inp] = hit
        pos = start[seg] + np.clip(((pts - a[seg]) * u[seg]).sum(axis=1), 0.0, length[seg])
        rid = ring[seg]
        order = np.lexsort((cells, pos, rid))
        cells, rid = cells[order], rid[order]
        jj, ii = self.c_j[cells], self.c_i[cells]

        def touch(p: int, q: int) -> bool:
            return max(abs(int(jj[p]) - int(jj[q])), abs(int(ii[p]) - int(ii[q]))) <= 1

        cut = [0, *(k for k in range(1, len(cells)) if rid[k] != rid[k - 1] or not touch(k - 1, k)), len(cells)]
        spans = [(p, q) for p, q in itertools.pairwise(cut)]
        by_ring: dict[int, list[int]] = {}
        for k, (p, _) in enumerate(spans):
            by_ring.setdefault(int(rid[p]), []).append(k)
        chains = []
        for ks in by_ring.values():
            first, last = spans[ks[0]], spans[ks[-1]]
            if len(ks) > 1 and touch(last[1] - 1, first[0]):  # across the ring's start: one chain
                chains.append(np.concatenate([cells[last[0]:last[1]], cells[first[0]:first[1]]]))
                ks = ks[1:-1]
            chains += [cells[spans[k][0]:spans[k][1]] for k in ks]
        return chains

    def _segments(self, cells: np.ndarray, contact: np.ndarray, li: int) -> list[_Entry]:
        """A chain of plate-edge contact cells (_chains, in its order) split into segments of at most PATH_EDGE_SEG_M
        of contact along it."""
        h = PATH_H_M
        lens = contact[cells]
        total = float(lens.sum())
        n_seg = max(1, math.ceil(total / PATH_EDGE_SEG_M - 1e-9))
        mid = np.cumsum(lens) - lens / 2
        seg = np.minimum((mid / (total / n_seg)).astype(np.int64), n_seg - 1) if total > 0 else np.zeros(len(cells),
                                                                                                    np.int64)
        out, seen = [], set()
        for s in range(n_seg):
            mine = cells[seg == s]
            groups = [g for g in dict.fromkeys(self.grp[mine].tolist()) if g not in seen]
            seen.update(groups)
            if groups:
                length = float(lens[seg == s].sum())
                out.append(_Entry(groups, li, None, None, max(length, h) / 4, cells=mine))
        return out

    # -- weights
    def _weights(self) -> None:
        """The L network (module docstring: L): the stack energy of each lattice edge position's column of island
        links, inverted per column into w_l (sparse, links x links: B w_l B^T is the L Laplacian), the barrels'
        inductances on its diagonal; the terminal edge correction of both networks."""
        ctx, st = self.ctx, self.ctx.st
        self._names = [c.name for c in st.copper]
        self._pos = {x: q for q, x in enumerate(self._names)}
        self._zb = np.array([[st.z_between(x, y) for y in self._names] for x in self._names])
        self._covs: dict = {}
        self._rets: dict = {}
        self._pair_maps: dict = {}
        self._pairs = self._partner()
        self.w_cell = np.full(self.n_cells, np.inf)  # each cell's local copper width (module docstring: F)
        for k, layer in enumerate(self.layers):
            sel = np.flatnonzero(self.c_li == k)
            self.w_cell[sel] = self._local_width(layer, self.net, self.c_j[sel], self.c_i[sel])
        cg = self.grp[:self.n_cells]
        self._interior = self.g_island[cg] & (self.g_port[cg] < 0)  # island copper that is no port's tie
        self._tie = self.g_port[cg] >= 0
        corr = self._edge_correction()
        self.g_r = self.g_r.copy()
        self.g_r[:self.n_inplane] *= corr
        n_l = len(self.a)
        in_net = self.g_island.copy()
        for e in self.entries:
            in_net[e.groups] = True
        ga, gb = self.grp[self.a], self.grp[self.b]
        member = self.live & in_net[ga] & in_net[gb] & (ga != gb) & (self.kind != _BARREL)
        t_li = np.array([st.layer(x).thickness for x in self.layers])
        phi = np.zeros(n_l)  # a link's copper width over h, for its L: its face times the edge correction
        phi[:self.n_inplane] = self.face * corr
        ex = np.flatnonzero(self.kind == _EXTRA)
        phi[ex] = self.g_r[ex] / (_SIGMA * t_li[self.link_li[ex]])
        boost = ex[(self.a[ex] < self.n_cells) & (self.b[ex] < self.n_cells)]  # dc.vias' boosts: on in-plane links
        if len(boost) and self.n_inplane:
            key = np.minimum(self.a, self.b) * self.n + np.maximum(self.a, self.b)
            order = np.argsort(key[:self.n_inplane], kind="stable")
            sk = key[:self.n_inplane][order]
            at = np.minimum(np.searchsorted(sk, key[boost]), len(sk) - 1)
            hit = sk[at] == key[boost]
            np.add.at(phi, order[at[hit]], phi[boost[hit]])  # a parallel conductor of its link: one member
            member[boost[hit]] = False
        rows, cols, vals, self._nf = self._columns(np.flatnonzero(member), phi)
        first = n_l - len(self.barrel_info)
        near_of = self._entry_near_plates()
        g_br = [1.0 / self._barrel_l((x, y), _via_key(ctx.board, name)[1], la, lb, near_of.get((name, la, lb)))
                for name, x, y, la, lb, _ in self.barrel_info]
        br = np.arange(first, n_l)
        self.w_l = sp.csr_matrix((np.concatenate([vals, g_br]), (np.concatenate([rows, br]),
                                                                  np.concatenate([cols, br]))), shape=(n_l, n_l))

    def _columns(self, links: np.ndarray, phi: np.ndarray):
        """(rows, cols, values) of M^-1 over the L network's links, and the runs with no copper facing them (rows of
        their links, their gap's weight, their layer), module docstring: L (ruling R3.11). links: the island's
        in-plane links, which form a column per lattice edge position, and its other spreading terms (dc.vias' Peaceman
        links), each a column of its own; phi their copper widths over h. M of a column is the mean of its two half
        cells' stack matrices (_stack)."""
        ny, nx = self.node_index.shape[1:]
        d = np.zeros(len(self.a), dtype=np.int64)
        for _, q, _, s0, s1 in self.inplane:
            d[s0:s1] = q
        ca, cb = self.cell_of[self.a[links]], self.cell_of[self.b[links]]
        key = np.where(self.kind[links] == _INPLANE, d[links] * ny * nx + self.c_j[ca] * nx + self.c_i[ca],
                       2 * ny * nx + links)
        s = np.array([self._pos[x] for x in self.layers], dtype=np.int64)[self.link_li[links]]
        order = np.lexsort((s, key))
        links, ca, cb, key, s = (x[order] for x in (links, ca, cb, key, s))
        start = np.flatnonzero(np.r_[True, key[1:] != key[:-1]]) if len(key) else np.zeros(0, np.int64)
        size = np.diff(np.r_[start, len(key)])
        rows, cols, vals = [], [], []
        nf_rows, nf_cols, nf_c, nf_layer = [], [], [], []
        n_runs = 0
        for n in np.unique(size).tolist():
            idx = start[size == n][:, None] + np.arange(n)
            lk, sn = links[idx], s[idx]
            ph = phi[lk]
            m = np.zeros((len(idx), n, n))
            for cells in (ca, cb):
                c0 = cells[idx[:, 0]]
                mh, (none, rid, c_ret, near) = self._stack(sn, ph, self.w_cell[cells[idx]], self.c_j[c0],
                                                           self.c_i[c0])
                m += 0.5 * mh
                if none.any():  # the runs of this half with no copper facing them (_no_face_energy)
                    gid = np.arange(len(idx))[:, None] * n + rid
                    uniq, inv = np.unique(gid[none], return_inverse=True)
                    nf_rows.append(n_runs + inv.reshape(-1))
                    nf_cols.append(lk[none])
                    at = np.searchsorted(uniq, gid[none & near])
                    c = np.zeros(len(uniq))
                    c[at] = 0.5 * c_ret[none & near]
                    lay = np.zeros(len(uniq), dtype=np.int64)
                    lay[at] = sn[none & near]
                    nf_c.append(c)
                    nf_layer.append(lay)
                    n_runs += len(uniq)
            w = 1.0 / m if n == 1 else np.linalg.inv(m)
            w = 0.5 * (w + np.swapaxes(w, 1, 2))
            rows.append(np.repeat(lk, n, axis=1).reshape(-1))
            cols.append(np.tile(lk, (1, n)).reshape(-1))
            vals.append(w.reshape(-1))
        nf = (sp.csr_matrix((np.ones(sum(len(x) for x in nf_rows)), (_cat(nf_rows, np.int64), _cat(nf_cols, np.int64))),
                            shape=(n_runs, len(self.a))), _cat(nf_c), _cat(nf_layer, np.int64))
        return _cat(rows, np.int64), _cat(cols, np.int64), _cat(vals), nf

    def _stack(self, s: np.ndarray, phi: np.ndarray, w: np.ndarray, jj: np.ndarray, ii: np.ndarray):
        """The stack matrices (N, n, n) of one half cell (jj, ii) of N columns of n links each: s their layers (stackup
        positions, ascending), phi their copper widths over h, w their cells' local copper widths (module docstring:
        L). A column is split into runs where return copper lies between two of its links; a run closes on the nearer
        of the nearest return copper above it and below it (equal: the one above; none: the farthest copper layer,
        and the run is noted). The gap between a run and its return holds the current of all its links, the gap
        between two of its links the current of those on the far side from the return: the matrix is the sum over the
        gaps of c u u^T, c = mu0 g F / phi of the gap, u the links on its far side. Also (none, run, c_ret, near) per
        link: whether its run has no copper facing it, its run's label, its return gap's c (on the run's link nearest
        the return), and whether it is that link."""
        big, n = s.shape
        nl, zb = len(self._names), self._zb
        rows = np.arange(big)[:, None]
        dn = np.stack([self._nearest(s[:, a], 1, jj, ii) for a in range(n)], 1)  # nl: none below
        split = dn[:, :-1] < s[:, 1:]  # return copper between two links: two runs
        is_top = np.ones((big, n), dtype=bool)
        is_top[:, 1:] = split
        is_bot = np.ones((big, n), dtype=bool)
        is_bot[:, :-1] = split
        rid = np.cumsum(is_top, axis=1) - 1
        top = np.zeros((big, n), dtype=np.int64)
        bot = np.full((big, n), n - 1, dtype=np.int64)
        for a in range(1, n):
            top[:, a] = np.where(is_top[:, a], a, top[:, a - 1])
        for a in range(n - 2, -1, -1):
            bot[:, a] = np.where(is_bot[:, a], a, bot[:, a + 1])
        up = np.full((big, n), -1, dtype=np.int64)
        for a in range(n):
            t = np.flatnonzero(is_top[:, a])
            up[t, a] = self._nearest(s[t, a], -1, jj[t], ii[t])
        s_top, s_bot = s[rows, top], s[rows, bot]
        r_up, r_dn = up[rows, top], dn[rows, bot]
        d_up = np.where(r_up >= 0, zb[s_top, np.maximum(r_up, 0)], np.inf)
        d_dn = np.where(r_dn < nl, zb[s_bot, np.minimum(r_dn, nl - 1)], np.inf)
        none = np.isinf(d_up) & np.isinf(d_dn)
        f_up = np.where(s_top > 0, zb[s_top, 0], 0.0)  # the farthest copper layer above, below
        f_dn = np.where(s_bot < nl - 1, zb[s_bot, nl - 1], 0.0)
        side_up = np.where(none, f_up > f_dn, d_up <= d_dn)
        g = np.where(none, np.maximum(f_up, f_dn), np.where(side_up, d_up, d_dn))
        g = np.where(g > 0, g, max(float(zb.max()), PATH_H_M))  # a column through every layer: kept finite
        near = np.where(side_up, top, bot) == np.arange(n)
        r_lay = np.where(side_up, r_up, r_dn)
        c_ret = np.zeros((big, n))
        q = np.nonzero(near)
        c_ret[q] = self._return_gap(s[q], phi[q], w[q], g[q], np.where(none[q], -1, r_lay[q]), jj[q[0]], ii[q[0]])
        c_below = np.where(near & ~side_up, c_ret, 0.0)
        c_above = np.where(near & side_up, c_ret, 0.0)
        for a in range(n - 1):  # the gap between two links of a run
            gap = zb[s[:, a], s[:, a + 1]]
            c = MU0 * gap * _f_pair(np.minimum(w[:, a], w[:, a + 1]), np.maximum(w[:, a], w[:, a + 1]), gap)
            c = np.where(split[:, a], 0.0, c / np.minimum(phi[:, a], phi[:, a + 1]))
            c_below[:, a] += c
            c_above[:, a + 1] += c
        s_dn, s_up = c_below.copy(), c_above.copy()  # within a run: below, the sum from a link down; above, up to it
        for a in range(n - 2, -1, -1):
            s_dn[:, a] += np.where(is_bot[:, a], 0.0, s_dn[:, a + 1])
        for a in range(1, n):
            s_up[:, a] += np.where(is_top[:, a], 0.0, s_up[:, a - 1])
        x = np.arange(n)
        lo, hi = np.minimum.outer(x, x), np.maximum.outer(x, x)
        m = np.where(side_up[:, :, None], s_up[:, lo], s_dn[:, hi])
        m = np.where(rid[:, :, None] == rid[:, None, :], m, 0.0)
        return m, (none, rid, c_ret, near)

    def _return_gap(self, s, phi, w, g, r, jj, ii) -> np.ndarray:
        """c = mu0 g F / phi of the gap between a run's link nearest its return (layer s, width w) and the return
        (layer r, g away; r = -1: none, g the farthest layer's): F the microstrip factor at (w, g); where the return is
        a cell of a pair (_pair_map) facing the link, R3.8's pair rule: the narrower of the two takes mu0 g F_pair /
        phi, the other PATH_PAIR_FLOOR of it (equal widths: the one on the layer of lower stackup index takes it,
        ruling R3.15); where the return is one of this island's port ties, the link takes it."""
        c = MU0 * g * _f_strip(w, g) / phi
        for lay in np.unique(r[r >= 0]).tolist():
            pm = self._pair_map(lay)
            if pm is None:
                continue
            k = np.flatnonzero((r == lay) & pm[jj, ii])
            if not len(k):
                continue
            mine = self._tie_at(lay, jj[k], ii[k])
            face = self._facing(lay, jj[k], ii[k])
            if (~mine).any():  # a partner cell's return: beyond its own island's copper (its run's, R3.11)
                face[~mine] = self._facing(lay, jj[k][~mine], ii[k][~mine], skip=self._pairs)
            keep = face == s[k]  # each facing the other
            k, mine = k[keep], mine[keep]
            if not len(k):
                continue
            name = self._names[lay]
            wp = np.full(len(k), np.inf)
            if (~mine).any():
                wp[~mine] = self._local_width(name, self.ctx.other(self.net), jj[k][~mine], ii[k][~mine])
            if mine.any():
                wp[mine] = self._local_width(name, self.net, jj[k][mine], ii[k][mine])
            wc = w[k]
            upper = s[k] < lay  # R3.15: stackup positions, the same from either side of the pair
            take = np.where(np.isclose(wc, wp, rtol=1e-6) | (np.isinf(wc) & np.isinf(wp)), upper, wc < wp)
            take |= mine  # a tie never takes it: its port, on an island, has no mounting branch to hold it
            full = MU0 * g[k] * _f_pair(np.minimum(wc, wp), np.maximum(wc, wp), g[k]) / phi[k]
            c[k] = np.where(take, full, PATH_PAIR_FLOOR * full)
        return c

    def _cov(self, name: str, net: str) -> np.ndarray:
        """Coverage of `net`'s copper on layer `name` over this build's grid (the build's own grid where it has one)."""
        key = (name, net)
        if key not in self._covs:
            if net == self.net and name in self.layers:
                self._covs[key] = self.grids[self.layers.index(name)].coverage.astype(np.float64)
            else:
                self._covs[key] = _coverage(self.ctx.window(name, net, self.bx)[0], self.bounds, PATH_H_M,
                                            self.ctx.sub(net))
        return self._covs[key]

    def _ret_map(self, lay: int) -> np.ndarray:
        """(ny, nx) where layer `lay` holds return copper (module docstring: L): rail or reference copper, coverage
        >= 1/2, that is not this island's own (its ports' ties are: terminal copper, as the plates)."""
        if lay not in self._rets:
            name = self._names[lay]
            own = self._cov(name, self.net)
            if name in self.layers:
                k = self.layers.index(name)
                cells = np.flatnonzero((self.c_li == k) & self._interior)
                own = own.copy()
                own[self.c_j[cells], self.c_i[cells]] = 0.0
            self._rets[lay] = own + self._cov(name, self.ctx.other(self.net)) >= 0.5
        return self._rets[lay]

    def _tie_at(self, lay: int, jj: np.ndarray, ii: np.ndarray) -> np.ndarray:
        """Per cell of layer `lay` at (jj, ii): whether it is a cell of one of this island's port ties."""
        name = self._names[lay]
        if name not in self.layers:
            return np.zeros(len(jj), dtype=bool)
        nid = self.node_index[self.layers.index(name)][jj, ii]
        return (nid >= 0) & self._tie[np.maximum(nid, 0)]

    def _pair_map(self, lay: int) -> np.ndarray | None:
        """(ny, nx) the cells of layer `lay` that a run's return pairs with (ruling R3.8): the other net's island of
        these ports, and this island's port ties (module docstring: L); None for none."""
        name = self._names[lay]
        if name not in self._pair_maps:
            out = self._pairs.get(name)
            if name in self.layers:
                k = self.layers.index(name)
                cells = np.flatnonzero((self.c_li == k) & self._tie)
                tie = np.zeros(self.node_index.shape[1:], dtype=bool)
                tie[self.c_j[cells], self.c_i[cells]] = True
                out = tie if out is None else out | tie
            self._pair_maps[name] = out
        return self._pair_maps[name]

    def _nearest(self, s0: np.ndarray, step: int, jj: np.ndarray, ii: np.ndarray) -> np.ndarray:
        """Per (s0, jj, ii): the nearest layer above (step -1) or below (step 1) s0 holding return copper at the cell;
        -1 above, len(stackup) below, for none."""
        nl = len(self._names)
        out = np.full(len(s0), -1 if step < 0 else nl, dtype=np.int64)
        todo = np.ones(len(s0), dtype=bool)
        for t in range(1, nl):
            cand = s0 + step * t
            ok = todo & (cand >= 0) & (cand < nl)
            if not ok.any():
                break
            for lay in np.unique(cand[ok]).tolist():
                sel = np.flatnonzero(ok & (cand == lay))
                hit = sel[self._ret_map(lay)[jj[sel], ii[sel]]]
                out[hit] = lay
                todo[hit] = False
        return out

    def _facing(self, lay: int, jj: np.ndarray, ii: np.ndarray, skip: dict | None = None) -> np.ndarray:
        """Per cell of layer `lay` at (jj, ii): the stackup position of the nearest other layer holding rail or
        reference copper there (coverage >= 1/2, any island's included), -1 for none (ruling R3.8's facing). With
        `skip` (per layer name, (ny, nx) cells of the other net's island: _partner), that island's copper is passed
        over: a partner cell's run is its island's copper stacked with it, and the run faces what lies beyond it."""
        out = np.full(len(jj), -1, dtype=np.int64)
        other = self.ctx.other(self.net)
        for o in sorted((x for x in range(len(self._names)) if x != lay), key=lambda x: (self._zb[lay, x], x)):
            todo = out < 0
            if not todo.any():
                break
            name = self._names[o]
            theirs = self._cov(name, other)[jj, ii]
            if skip is not None and name in skip:
                theirs = np.where(skip[name][jj, ii], 0.0, theirs)
            out[todo & (self._cov(name, self.net)[jj, ii] + theirs >= 0.5)] = o
        return out

    def _currents(self, v: np.ndarray) -> np.ndarray:
        """The L network's link currents for its node potentials v (NaN off the island: no current)."""
        dv = v[self.a] - v[self.b]
        return self.w_l @ np.where(self.live & np.isfinite(dv), dv, 0.0)

    def _partner(self) -> dict[str, np.ndarray]:
        """Per layer, the cells (this window's grid) of the other net's islands that share a port with this one: the
        other net's copper outside its plates joined to these ports' pads of that net, as an island of their own would
        hold it in this window (ruling R3.3); {} where that build passes PATH_MAX_CELLS (ruling R3.10)."""
        ctx = self.ctx
        other = ctx.other(self.net)
        group = [(p, pads) for p, _ in self.group if other != self.net and (pads := ctx.pads_off_plate(p, other))]
        if not group:
            return {}
        b = _Build(ctx, other, group, self.w, budget=PATH_MAX_CELLS, bx=self.bx, component_only=True)
        if not b.ok or b.error is not None or not b.g_island.any():  # over the budget too: no pair known (R3.10)
            return {}
        cells = np.flatnonzero(b.g_island[b.grp[:b.n_cells]])
        out = {}
        for k, layer in enumerate(b.layers):
            mine = cells[b.c_li[cells] == k]
            mask = np.zeros(b.node_index.shape[1:], dtype=bool)
            mask[b.c_j[mine], b.c_i[mine]] = True
            out[layer] = mask
        return out

    def _local_width(self, layer: str, net: str, jj: np.ndarray, ii: np.ndarray) -> np.ndarray:
        """Per cell of `net` on `layer` at (jj, ii): the local copper width (module docstring: L), the width of its
        nearest track or arc where tracks hold most of its copper, else its copper's chord through it (_chord: pours,
        pads, via pads); inf where it holds none."""
        h = PATH_H_M
        key = (layer, net)
        if net == self.net and layer in self.layers and not self.component_only:
            k = self.layers.index(layer)
            cov, wide, (lines, widths) = self.grids[k].coverage, self.wide_cov[k], self.lines[k]
        else:
            if key not in self._width_cov:
                full, wide_g, lw = self.ctx.window(layer, net, self.bx)
                sub = self.ctx.sub(net)
                self._width_cov[key] = (_coverage(full, self.bounds, h, sub), _coverage(wide_g, self.bounds, h, sub),
                                        lw)
            cov, wide, (lines, widths) = self._width_cov[key]
        if key not in self._chords:
            self._chords[key] = _chord(np.asarray(cov, dtype=np.float64), h)
        chord = self._chords[key][jj, ii]
        out = np.where(chord > 0, chord, np.inf)
        track = wide[jj, ii] < 0.5 * np.maximum(cov[jj, ii], 1e-12)
        if lines and track.any():
            pts = shapely.points(np.stack([self.bounds[0] + (ii[track] + 0.5) * h,
                                           self.bounds[1] + (jj[track] + 0.5) * h], 1))
            out[track] = np.asarray(widths)[shapely.STRtree(lines).query_nearest(pts, all_matches=False)[1]]
        return out

    def _edge_correction(self) -> np.ndarray:
        """Per in-plane link: h / (h - d), d its part inside the terminal's copper where exactly one end is a terminal
        cell (a port's pad, an entry's plate), from the two cells' coverages of that copper."""
        h = PATH_H_M
        a, b = self.a[:self.n_inplane], self.b[:self.n_inplane]
        g_term = self.g_plate | (self.g_port >= 0)
        ta, tb = g_term[self.grp[a]], g_term[self.grp[b]]
        corr = np.ones(self.n_inplane)
        one = np.flatnonzero(ta ^ tb)
        if not len(one):
            return corr
        t = np.where(ta[one], a[one], b[one])
        o = np.where(ta[one], b[one], a[one])
        plate_t = self.g_plate[self.grp[t]]
        cov_t = np.zeros(len(one))
        cov_o = np.zeros(len(one))
        for k in range(len(self.layers)):
            sel = self.c_li[t] == k
            if not sel.any():
                continue
            for cov, pl in ((self.plate_cov[k], True), (self.pad_cov[k], False)):
                s = sel & (plate_t == pl)
                cov_t[s] = cov[self.c_j[t[s]], self.c_i[t[s]]]
                cov_o[s] = cov[self.c_j[o[s]], self.c_i[o[s]]]
        d = np.clip((cov_t + cov_o - 0.5) * h, 0.0, 0.9 * h)
        corr[one] = h / (h - d)
        return corr

    def _entry_near_plates(self) -> dict:
        """(via name, from layer, to layer) of each barrel segment that ends on a via entry's plate: the near plate's
        layer of that entry's cavity, whose term goes to the entry's plate_l (module docstring: Terminals)."""
        out = {}
        for e in self.entries:
            if e.key is None:
                continue
            c = self._cavity_of(e, e.xy)
            if c is None:
                continue
            near = c.upper if self.layers[e.li] == c.lower else c.lower
            for name, _, _, la, lb, _ in self.barrel_info:
                if _via_key(self.ctx.board, name)[0] == e.key and self.layers[e.li] in (la, lb):
                    out[(name, la, lb)] = near
        return out

    def _barrel_l(self, xy, drill: float, la: str, lb: str, skip: str | None) -> float:
        """A barrel segment's inductance (module docstring: L, via barrels)."""
        st = self.ctx.st
        r = drill / 2 + PLATING_DEFAULT_M
        lo, hi = sorted((st.index(la), st.index(lb)))
        z = st.z_center(la, lb)
        out = MU0 * z / (2 * math.pi) * PATH_BARREL_LN_MIN
        pt = Point(xy)
        for c in st.copper[lo + 1:hi]:
            if c.name == skip:
                continue
            near = [self.ctx.window(c.name, n, self.bx)[0] for n in (self.net, self.ctx.other(self.net))]
            d = min((shapely.distance(g, pt) for g in near if not g.is_empty), default=math.inf)  # none: no term
            if d <= drill / 2 + ANTIPAD_REACH_M:
                out += MU0 * c.thickness / (2 * math.pi) * math.log(max(d, r + 0.2e-3) / r)
        return out

    # -- reduction
    def _lap(self, w, entries: list[list[int]]) -> tuple[sp.csc_matrix, np.ndarray]:
        """The Laplacian B w B^T over the reduced nodes (interior groups, the ports, then one terminal per list of plate
        groups in `entries`) and each group's reduced index (-1: not in the island). w: the links' weights (the R
        network), or a sparse links x links matrix (the L network's w_l, which couples the links of a column)."""
        red = np.full(self.n_groups, -1, dtype=np.int64)
        interior = np.flatnonzero(self.g_island & (self.g_port < 0))
        red[interior] = np.arange(len(interior))
        n_i, k = len(interior), len(self.group)
        red[self.port_group] = n_i + np.arange(k)
        for e, groups in enumerate(entries):
            red[groups] = n_i + k + e
        n = n_i + k + len(entries)
        ra, rb = red[self.grp[self.a]], red[self.grp[self.b]]
        m = self.live & (ra >= 0) & (rb >= 0) & (ra != rb)
        if sp.issparse(w):
            c = w.tocoo()
            ok = m[c.row] & m[c.col]
            p, q, v = c.row[ok], c.col[ok], c.data[ok]
            return sp.coo_matrix((np.concatenate([v, -v, -v, v]), (np.concatenate([ra[p], ra[p], rb[p], rb[p]]),
                                                                    np.concatenate([ra[q], rb[q], ra[q], rb[q]]))),
                                 shape=(n, n)).tocsc(), red
        ra, rb, wg = ra[m], rb[m], w[m]
        off = sp.coo_matrix((np.concatenate([-wg, -wg]), (np.concatenate([ra, rb]), np.concatenate([rb, ra]))),
                            shape=(n, n)).tocsc()
        return (off + sp.diags(-np.asarray(off.sum(axis=1)).ravel())).tocsc(), red

    @staticmethod
    def _factor(lap: sp.csc_matrix, n_i: int):
        """Sparse LU of the interior block. The block is symmetric positive definite (every interior cell is joined to
        a port's tie): a symmetric ordering and no pivoting, SuperLU's symmetric mode (on Kria's largest islands ten
        times faster than its default threshold pivoting, the same fill)."""
        if not n_i:
            return None
        return splu(lap[:n_i, :n_i].tocsc(), permc_spec="MMD_AT_PLUS_A", diag_pivot_thresh=0.0,
                    options={"SymmetricMode": True})

    @staticmethod
    def _schur(lap, lu, n_i: int) -> tuple[np.ndarray, np.ndarray]:
        """(S, X): the Schur complement of lap onto its nodes from n_i on, and X = lap_II^-1 lap_IT."""
        lt = lap[:n_i, n_i:].toarray()
        tt = lap[n_i:, n_i:].toarray()
        if not n_i:
            return tt, lt
        x = lu.solve(lt)
        return tt - lap[n_i:, :n_i] @ x, x

    def _reduce_l(self) -> None:
        """Port L with every entry shorted (the window's convergence measure): the interior factorised once, one
        solve per port."""
        lap, red = self._lap(self.w_l, [[g for e in self.entries for g in e.groups]])
        k = len(self.group)
        n_i = int(lap.shape[0]) - k - 1
        lu = self._factor(lap, n_i)
        s, x = self._schur(lap[:n_i + k, :n_i + k].tocsc(), lu, n_i)
        self.z_pp = np.linalg.inv(s)
        self.port_l = np.diag(self.z_pp).copy()
        self._lu_l, self._n_i, self._x_p, self._red_all = lu, n_i, x, red

    def touches(self, others: list[tuple[Port, list[Pad]]]) -> list[tuple[Port, list[Pad]]]:
        """The other ports (of the same net) whose pads sit on this island's copper."""
        if not self.ok or self.error is not None or not hasattr(self, "g_island"):
            return []
        out = []
        for port, pads in others:
            cells = np.concatenate([_pad_cells(p, self.layers, self.grids, self.node_index) for p in pads])
            if len(cells) and self.g_island[self.grp[cells.astype(np.int64)]].any():
                out.append((port, pads))
        return out

    def _potentials(self, red: np.ndarray, v_red: np.ndarray) -> np.ndarray:
        r = red[self.grp]
        return np.where(r >= 0, v_red[np.maximum(r, 0)], np.nan)

    def _flow(self, v: np.ndarray) -> tuple[float, float, float]:
        """(the integral of |K| over the island's cells plus each barrel's |I| z, the cells' part alone, the cells' part
        weighted by their copper thickness) for the node potentials v of the L network (module docstring: Outputs)."""
        h, st = PATH_H_M, self.ctx.st
        i_link = self._currents(v)
        total = thick = 0.0
        isl_cell = self.g_island[self.grp[:self.n_cells]] & (self.g_port[self.grp[:self.n_cells]] < 0)
        for k, g in enumerate(self.grids):
            t = st.layer(self.layers[k]).thickness
            jxy = []
            for d in (0, 1):
                _, _, m, s0, s1 = self.inplane[2 * k + d]
                (a_sl, b_sl) = _X_LINKS if d == 0 else _Y_LINKS
                cur = np.zeros(m.shape)
                cur[m] = i_link[s0:s1]
                length = np.where(m, (g.fx if d == 0 else g.fy).astype(np.float64) * h, 0.0)
                i_sum, l_sum = np.zeros((g.ny, g.nx)), np.zeros((g.ny, g.nx))
                for sl in (a_sl, b_sl):
                    i_sum[sl] += cur
                    l_sum[sl] += length
                jxy.append(np.divide(i_sum, l_sum, out=np.zeros_like(i_sum), where=l_sum > 0))
            jm = np.hypot(*jxy)
            sel = np.flatnonzero((self.c_li == k) & isl_cell)
            w = jm[self.c_j[sel], self.c_i[sel]] * self.c_cov[sel] * h * h
            total += float(w.sum())
            thick += float(w.sum()) * t
        cells = total
        first = len(self.a) - len(self.barrel_info)
        for k in np.flatnonzero(self.kind == _BARREL):
            _, _, _, la, lb, _ = self.barrel_info[k - first]
            total += abs(i_link[k]) * st.z_center(la, lb)
        return total, cells, thick

    def _cavity_of(self, e: _Entry, xy) -> Cavity | None:
        """The cavity an entry attaches in (module docstring: Terminals)."""
        ctx = self.ctx
        layer = self.layers[e.li]
        cands = [c for c in ctx.cavities if ctx.plate_layer(c, self.net) == layer]
        if not cands:
            return None
        tol = PATH_H_M if e.key is None else e.r + ANTIPAD_REACH_M
        pt = Point(xy)
        dist = {c.index: shapely.distance(c.poly, pt) for c in cands}
        touching = [c for c in cands if dist[c.index] <= tol] or [min(cands, key=lambda c: (dist[c.index], c.index))]
        side = ctx.st.index(self.group[0][0].layer) - ctx.st.index(layer)
        facing = [c for c in touching if (side < 0 and c.lower == layer) or (side > 0 and c.upper == layer)]
        return min(facing or touching, key=lambda c: (dist[c.index], c.index))

    def _no_face_energy(self, v: np.ndarray) -> dict[str, float]:
        """Per layer (stackup order), the share of the island's inductive energy in the gaps between its runs with no
        copper facing them and the farthest layer (_stack), for the L network's node potentials v; {} when they hold
        under PATH_NO_FACING_SHARE in all (ruling R3.4). A run's is c (sum of its links' currents)^2 of its half cell,
        on the layer of its link nearest that gap; the island's is the sum of I^T M I over its columns and barrels."""
        i = self._currents(v)
        dv = v[self.a] - v[self.b]
        total = float(np.where(self.live & np.isfinite(dv), dv, 0.0) @ i)
        runs, c, lay = self._nf
        mine = c * (runs @ i) ** 2
        if total <= 0 or mine.sum() < PATH_NO_FACING_SHARE * total:
            return {}
        per = np.bincount(lay, weights=mine, minlength=len(self._names)) / total
        return {self._names[k]: float(x) for k, x in enumerate(per) if x > 0}

    def finish(self, key: str) -> tuple[PathIsland | None, list[Note]]:
        """The island of this window (module docstring: Terminals, Reduction, Outputs), or None and a note."""
        st = self.ctx.st
        k = len(self.group)
        names = [p.name for p, _ in self.group]
        notes: list[Note] = []
        if self.budget_stop:
            notes.append(Note(f"path island {key} ({', '.join(names)}): search stopped at {self.w * 1e3:.0f} mm: "
                              f"cell budget", INFO))
        # share solve: every port tie at 1, every entry at 0
        n_i, x_p = self._n_i, self._x_p
        v_i = -x_p @ np.ones(k) if n_i else np.zeros(0)
        lap_e, red = self._lap(self.w_l, [e.groups for e in self.entries])
        v_red = np.concatenate([v_i, np.ones(k), np.zeros(len(self.entries))])
        out = -(lap_e[n_i + k:, :] @ v_red)
        shares = out / out.sum() if out.sum() > 0 else np.full(len(out), 1.0 / len(out))
        v_raw = self._potentials(red, v_red)
        no_face = self._no_face_energy(v_raw)
        if no_face:
            share = sum(no_face.values())
            notes.append(Note(f"path island {key} ({', '.join(names)}): {self.net} copper on {', '.join(no_face)} "
                              f"has no plane facing it ({share * 100:.0f} % of the island's inductive energy): its "
                              f"inductance is approximate", CAUTION))
        folds = _fold(shares, self._entry_xyz(v_raw))
        kept = [self.entries[q] for q, _, _ in folds]
        groups = [[g for m in members for g in self.entries[m].groups] for _, members, _ in folds]
        f_shares = tuple(float(s) for _, _, s in folds)
        # final reduction of both networks onto the ports and the kept entries
        mats = []
        for w, lu in ((self.g_r, None), (self.w_l, self._lu_l)):  # the interior is the same: L's LU is reused
            lap_f, _ = self._lap(w, groups)
            s, _ = self._schur(lap_f, self._factor(lap_f, n_i) if lu is None else lu, n_i)
            mats.append(0.5 * (s + s.T))
        keep = [q for q in range(len(mats[0])) if q != k]  # entries[0] is the reference terminal
        z = [_ref_inv(s[np.ix_(keep, keep)]) for s in mats]
        if any(zz is None for zz in z):
            own = "; ".join(n for p, _ in self.group for n in p.notes)
            notes.append(Note(f"{', '.join(names)}: the {self.net} copper path to the planes (path island {key}) is "
                              f"singular (not positive definite): {_failed_all([q for q, _ in self.group])}"
                              + (f"; {own}" if own else ""),
                              CAUTION))
            return None, notes
        r_dc, l_mat = z
        z_r = np.linalg.inv(mats[0][:k, :k])
        port_mm = []
        for q in range(k):
            v_p = self.z_pp[:, q]
            v_red1 = np.concatenate([-x_p @ v_p if n_i else np.zeros(0), v_p, np.zeros(1)])
            port_mm.append(float(self._flow(self._potentials(self._red_all, v_red1))[0] * 1e3))
        _, cells, thick = self._flow(v_raw)  # a path of barrels alone: its ports' copper
        t_eff = thick / cells if cells > 0 else st.layer(self.group[0][1][0].layers[0]).thickness
        nodes, plate_l = [], []
        for q, e in enumerate(kept):
            cav = self._cavity_of(e, e.xy)
            if e.key is None:
                xy = _inside(cav.poly, e.xy)
                nodes.append(ViaNode(f"E{key}.{q}", self.net, cav.index, xy, e.r, 1, edge=True))
                plate_l.append(0.0)
            else:
                nodes.append(ViaNode(e.key, self.net, cav.index, (float(e.xy[0]), float(e.xy[1])), e.r, 1))
                plate_l.append(self._via_plate_l(e, cav))
        for arr in (r_dc, l_mat):
            arr.setflags(write=False)
        isl_cell = self.g_island[self.grp[:self.n_cells]]
        area = np.bincount(self.c_li[isl_cell], weights=self.c_cov[isl_cell], minlength=len(self.layers))
        return PathIsland(key, self.net, tuple(names), tuple(nodes), tuple(plate_l), r_dc, l_mat, float(t_eff),
                          tuple(float(x) for x in np.diag(z_r)), tuple(float(x) for x in self.port_l),
                          tuple(port_mm), tuple(notes), f_shares, self.w,
                          int(isl_cell.sum()), self.layers[int(np.argmax(area))]), notes

    def _entry_xyz(self, v_raw: np.ndarray) -> np.ndarray:
        """(E, 3) each entry's node position and its plate's z: an edge entry's centre is its plate cells' weighted by
        the inductive current into them (the potentials v_raw), and is set on the entry."""
        h = PATH_H_M
        i_link = self._currents(v_raw)
        into = np.zeros(self.n_cells)
        c = self.contact
        plate_end = np.where(self.g_plate[self.grp[self.a]], self.a, self.b)
        np.add.at(into, self.cell_of[plate_end[c]], np.abs(np.nan_to_num(i_link[c])))
        xyz = []
        for e in self.entries:
            if e.key is None:
                cx = self.bounds[0] + (self.c_i[e.cells] + 0.5) * h
                cy = self.bounds[1] + (self.c_j[e.cells] + 0.5) * h
                wt = into[e.cells]
                wt = wt if wt.sum() > 0 else np.ones(len(wt))
                e.xy = (float(wt @ cx / wt.sum()), float(wt @ cy / wt.sum()))
            xyz.append((*e.xy, self.ctx.st.z_mid(self.layers[e.li])))
        return np.asarray(xyz, dtype=np.float64).reshape(-1, 3)

    def _via_plate_l(self, e: _Entry, cav: Cavity) -> float:
        """A via entry's plate_l: its barrel through the near plate of its cavity (the cavity's other plate) where it
        passes that plate in an antipad between the island's copper and the entry's plate; 0 where the island's
        copper holds the barrel on that layer, or reaches the plate from outside the cavity (module docstring:
        Terminals)."""
        ctx, st = self.ctx, self.ctx.st
        layer = self.layers[e.li]
        near = cav.upper if layer == cav.lower else cav.lower
        p, n = st.index(layer), st.index(near)
        isl = [st.index(self.layers[k]) for k in e.via[1]]
        if n in isl or not any(min(i, p) < n < max(i, p) for i in isl):
            return 0.0
        return _plate_segment_l(st, ctx.copper, near, _plate_net(cav, near, ctx.net, ctx.ref_net), e.xy, e.r)


def _via_key(board: Board, name: str) -> tuple[str, float]:
    """(key, drill) of a dc.vias barrel name: "via <k>" -> "V<k>", "pad <ref>.<number>" -> "H<ref>.<number>"."""
    kind, rest = name.split(" ", 1)
    if kind == "via":
        return f"V{rest}", board.vias[int(rest)].drill
    ref, num = rest.rsplit(".", 1)
    pad = next(p for p in board.pads if p.ref == ref and p.number == num and p.drill > 0)
    return f"H{rest}", pad.drill


def _ref_inv(sub: np.ndarray) -> np.ndarray | None:
    """The inverse of a reduced matrix with its reference terminal's row and column dropped, symmetrized; None where
    it is not symmetric positive definite (SPD_RTOL; module docstring: Reduction)."""
    try:
        zz = np.linalg.inv(sub)
    except np.linalg.LinAlgError:
        return None
    zz = 0.5 * (zz + zz.T)
    ev = np.linalg.eigvalsh(zz) if len(zz) else np.ones(1)
    return zz if np.all(np.isfinite(zz)) and ev.min() > SPD_RTOL * max(ev.max(), 0.0) else None


def _full(z: np.ndarray) -> np.ndarray:
    """(E, E) terminal admittance of a reduced matrix referenced to its first entry ((E - 1, E - 1), module docstring:
    Reduction): every entry's row, the reference's included; rows sum to 0."""
    y = np.linalg.inv(z)
    out = np.empty((len(z) + 1,) * 2)
    out[1:, 1:], out[0, 1:], out[1:, 0], out[0, 0] = y, -y.sum(axis=0), -y.sum(axis=1), y.sum()
    return out


def _ref_to(z: np.ndarray, keep: list[int]) -> np.ndarray | None:
    """The reduced matrix over the entries `keep` (positions; keep[0] the reference), the others open (no current in
    them), from z referenced to entry 0; None where it is not symmetric positive definite (_ref_inv)."""
    if keep[0] != 0:
        rest = [q for q in range(len(z) + 1) if q != keep[0]]
        y = _full(z)
        z = _ref_inv(y[np.ix_(rest, rest)])
        if z is None:
            return None
        at = {q: k for k, q in enumerate(rest)}
    else:
        at = {q: q - 1 for q in range(1, len(z) + 1)}
    rows = [at[q] for q in keep[1:]]
    return np.ascontiguousarray(z[np.ix_(rows, rows)])


@dataclass
class _Made:
    """A bridge island under assembly (find_bridges, module docstring: Bridges): as one build made it, and changed by
    _assemble (entries opened, its reference moved, a two-net group's other crossing in series)."""
    net: str
    build: int  # index of its build (its budget and no-facing notes)
    entries: list[ViaNode]  # an edge entry's key is "" until the island has one
    plate_l: list[float]
    shares: list[float]
    group: list[int]  # per entry: the group of the piece it joins (_Pieces.mg)
    sign: list[bool]  # per entry: on the sign-off's side in its build (the sign-off's group or one joined to it)
    path: dict[int, float]  # per floating group it joins: its path length (m) at 1 A, its entries tied, the rest at 0
    r: np.ndarray  # as PathIsland.r_dc and l: referenced to entries[0]
    l: np.ndarray
    t_eff: float
    window: float
    cells: int
    series: dict[int, dict[str, float]] = field(default_factory=dict)  # a two-net group it carries: path per net
    also: tuple[int, ...] = ()  # the builds of the crossings it carries in series (their budget and no-facing notes)

    def tied(self, g: int) -> tuple[float, float]:
        """(R, L) of group g's entries tied together, every other entry at 0."""
        idx = [q for q, x in enumerate(self.group) if x == g]
        return tuple(1.0 / float(_full(z)[np.ix_(idx, idx)].sum()) for z in (self.r, self.l))

    def select(self, keep: list[int]) -> _Made | None:
        """The island over the entries `keep` (positions; keep[0] the reference), the others open."""
        r, lm = _ref_to(self.r, keep), _ref_to(self.l, keep)
        if r is None or lm is None:
            return None
        left = {self.group[q] for q in keep}
        return replace(self, entries=[self.entries[q] for q in keep], plate_l=[self.plate_l[q] for q in keep],
                       shares=[self.shares[q] for q in keep], group=[self.group[q] for q in keep],
                       sign=[self.sign[q] for q in keep], path={g: v for g, v in self.path.items() if g in left},
                       series={g: v for g, v in self.series.items() if g in left}, r=r, l=lm)

    def without(self, drop: set[int]) -> _Made | None:
        """The island with the entries `drop` (positions) open, referenced to its largest-share entry on the sign-off's
        side where entries[0] is one of them; None where fewer than two groups are left."""
        if not drop:
            return self
        keep = [q for q in range(len(self.entries)) if q not in drop]
        if len({self.group[q] for q in keep}) < 2:
            return None
        ref = 0 if 0 in keep else max(keep, key=lambda q: (self.sign[q], self.shares[q], -q))
        return self.select([ref, *(q for q in keep if q != ref)])

    def in_series(self, g: int, sign: int, r: float, lh: float, path: dict[str, float], builds: tuple[int, ...]
                  ) -> _Made | None:
        """The island with R r and L lh added to every element of group g's terminal block (ruling R3b.7 (c)), once
        referenced to an entry on the sign-off's group where it has one (else on its side, else another group's):
        the other net's crossing (made by `builds`) in series with g's. None where that reference leaves a matrix that
        is not symmetric positive definite (select): _assemble then leaves the group out."""
        ref = max(range(len(self.entries)), key=lambda q: (self.group[q] != g, self.group[q] == sign, self.sign[q],
                                                             self.shares[q], -q))
        m = self.select([ref, *(q for q in range(len(self.entries)) if q != ref)]) if ref else self
        if m is None:
            return None
        gi = [q - 1 for q, x in enumerate(m.group) if x == g]
        rr, ll = m.r.copy(), m.l.copy()
        rr[np.ix_(gi, gi)] += r
        ll[np.ix_(gi, gi)] += lh
        also = tuple(dict.fromkeys((*m.also, *(k for k in builds if k != m.build))))
        return replace(m, r=rr, l=ll, series={**m.series, g: path}, also=also)


def _cat(parts: list, dtype=np.float64) -> np.ndarray:
    return np.concatenate(parts) if parts else np.zeros(0, dtype)


def _inside(poly, xy) -> tuple[float, float]:
    """xy if it lies inside poly, else the nearest point a quarter cell inside it."""
    if shapely.contains_xy(poly, *xy):
        return float(xy[0]), float(xy[1])
    inner = poly.buffer(-PATH_H_M / 4)
    p = nearest_points(inner if not inner.is_empty else poly, Point(xy))[0]
    return float(p.x), float(p.y)


def _chord(cov: np.ndarray, h: float) -> np.ndarray:
    """(ny, nx) per cell of a coverage grid: its copper's chord through it, the smaller of the copper's x and y runs
    through the cell (a run: cells in a row (column) holding copper, unbroken; its length the sum of their coverages
    times h); 0 where the cell holds none."""

    def runs(c: np.ndarray) -> np.ndarray:  # along x (axis 1)
        m = c > 0
        start = m & ~np.pad(m, ((0, 0), (1, 0)))[:, :-1]
        label = np.cumsum(start.reshape(-1)) - 1  # a row's first copper cell starts a run: no run spans two rows
        on = m.reshape(-1)
        out = np.zeros(c.size)
        out[on] = np.bincount(label[on], weights=c.reshape(-1)[on])[label[on]]
        return out.reshape(c.shape)

    return np.minimum(runs(cov), runs(cov.T).T) * h


def _f_strip(w: np.ndarray, h) -> np.ndarray:
    """The microstrip fringing factor microstrip_l_per_m(w, h) w / (mu0 h) per element; 1 where w is inf (wide
    copper). Evaluated once per distinct (w, h)."""
    w = np.asarray(w, dtype=np.float64).reshape(-1)
    h = np.broadcast_to(np.asarray(h, dtype=np.float64), w.shape)
    out = np.ones(len(w))
    fin = np.flatnonzero(np.isfinite(w))
    if len(fin):
        pairs, inv = np.unique(np.stack([w[fin], h[fin]], 1), axis=0, return_inverse=True)
        f = np.array([microstrip_l_per_m(x, y) * x / (MU0 * y) for x, y in pairs])
        out[fin] = f[inv.reshape(-1)]
    return out


def _f_pair(w_n: np.ndarray, w_w: np.ndarray, h) -> np.ndarray:
    """F_pair of two facing conductors (rulings R3.8, R3.11), w_n the narrower local width, w_w the wider, h their
    distance: the microstrip factor at (w_n, h) where w_w >= 3 w_n (a plane-like return), else the twin strip's by
    image theory, L' = 2 L'_ms(w_n, h / 2): 2 microstrip_l_per_m(w_n, h / 2) w_n / (mu0 h), the microstrip factor at
    (w_n, h / 2). 1 where w_n is inf."""
    w_n = np.asarray(w_n, dtype=np.float64).reshape(-1)
    h = np.broadcast_to(np.asarray(h, dtype=np.float64), w_n.shape)
    out = _f_strip(w_n, h)
    twin = np.flatnonzero(np.isfinite(w_n) & (np.asarray(w_w).reshape(-1) < 3 * w_n))
    if len(twin):
        out[twin] = _f_strip(w_n[twin], h[twin] / 2)
    return out


def _fold(shares: np.ndarray, xyz: np.ndarray, parts: list[int] | None = None) -> list[tuple[int, list[int], float]]:
    """Entries folded (module docstring: Terminals, shares): [(kept entry, its members, share)], descending share.
    Every entry is at 0 in the share solve, so a merged terminal's share is its members' sum, exactly. With `parts` (a
    bridge's: each entry's plate piece; module docstring: Bridges), each piece's largest entry is kept whatever its
    share, and an entry is folded only into one of its own piece (every entry of a piece is at one potential in the
    bridge's share solve, so the sums stay exact)."""
    s = {i: float(x) for i, x in enumerate(shares)}
    members = {i: [i] for i in s}

    def nearest(i: int, among: list[int]) -> int:
        if parts is not None:
            among = [j for j in among if parts[j] == parts[i]]
        return min(among, key=lambda j: (float(np.linalg.norm(xyz[i] - xyz[j])), j))

    def merge(i: int, j: int) -> None:
        members[j] += members.pop(i)
        s[j] += s.pop(i)

    if parts is not None:
        first: dict[int, int] = {}
        for q in sorted(s, key=lambda q: (-s[q], q)):
            first.setdefault(parts[q], q)
        own = sorted(first.values())
        kept = [j for j in s if s[j] >= PATH_MIN_SHARE or j in own]
        for j in sorted((j for j in s if j not in kept), key=lambda j: (s[j], j)):
            merge(j, nearest(j, kept))
        if len(s) > PATH_MAX_NODES:  # each piece's own, then the largest others up to PATH_MAX_NODES
            rest = [q for q in sorted(s, key=lambda q: (-s[q], q)) if q not in own]
            top = own + rest[:max(0, PATH_MAX_NODES - len(own))]
            for j in [q for q in s if q not in top]:
                merge(j, nearest(j, top))
        return [(q, members[q], s[q]) for q in sorted(s, key=lambda q: (-s[q], q))]
    kept = [j for j in s if s[j] >= PATH_MIN_SHARE]
    if kept:
        for j in sorted((j for j in s if s[j] < PATH_MIN_SHARE), key=lambda j: (s[j], j)):
            merge(j, nearest(j, kept))
    while len(s) > 1 and min(s.values()) < PATH_MIN_SHARE:  # none kept: the smallest into its nearest, until all are
        j = min(s, key=lambda q: (s[q], q))
        merge(j, nearest(j, [q for q in s if q != j]))
    if len(s) > PATH_MAX_NODES:  # the PATH_MAX_NODES largest kept, every other into its nearest kept one (R3.10)
        top = sorted(s, key=lambda q: (-s[q], q))[:PATH_MAX_NODES]
        for j in [q for q in s if q not in top]:
            merge(j, nearest(j, top))
    return [(q, members[q], s[q]) for q in sorted(s, key=lambda q: (-s[q], q))]


# ---- islands of a rail ---------------------------------------------------------------------------------------------

def _grow(ctx: _Ctx, net: str, group, others) -> tuple[_Build | None, float, list]:
    """The window doubling (module docstring: Window) for one group of ports; stops early, returning the other
    ports whose pads the island's copper reaches, when there are any (the caller merges them). A doubling over
    PATH_MAX_CELLS is not taken: the last window's build is returned, its budget_stop set (ruling R3.5)."""
    w, prev, b = PATH_WINDOW0_M, None, None
    while True:
        nb = _Build(ctx, net, group, w, budget=None if b is None else PATH_MAX_CELLS)
        if nb.over_budget:
            b.budget_stop = True
            return b, b.w, []
        b = nb
        if b.error is not None:  # a pad overlap: no larger window clears it (ruling R3.10)
            break
        hit = b.touches(others)
        if hit:
            return b, w, hit
        if b.reached and b.error is None:
            if prev is not None and np.all(np.abs(b.port_l - prev)
                                           <= np.maximum(PATH_WINDOW_RTOL * np.abs(prev), PATH_WINDOW_ATOL_H)):
                break
            prev = b.port_l
        if w >= PATH_WINDOW_MAX_M * (1 - 1e-9):
            break
        w = min(2 * w, PATH_WINDOW_MAX_M)
    return b, w, []


def _failed(port: Port) -> str:
    """How a port whose island search failed stays (the addendum's "When it fails": today's handling): a mixed port
    (via nodes) keeps its mounting's flat fallback branch, a port with no node leaves the plane model."""
    return "its flat mounting branch kept" if port.nodes else "not in the plane model"


def _failed_all(ports: list[Port]) -> str:
    """_failed for the ports of one island: the mixed ones named where the island also holds ports with no node."""
    kept = [p.name for p in ports if p.nodes]
    if len(kept) == len(ports):
        return _failed(ports[0])
    return "not in the plane model" + (f" ({', '.join(kept)}: the flat mounting branch kept)" if kept else "")


def _no_plate_note(port: Port, net: str, layers: list[str], w: float, budget: bool = False) -> Note:
    severity = CAUTION if port.kind == "decap" else UNVALIDATED  # as find_ports: a decap left out is conservative
    searched = ", ".join(layers) if layers else "its pads' layers"
    stop = f" (search stopped at {w * 1e3:.0f} mm: cell budget)" if budget else ""
    return Note(f"{port.name} ({port.kind}): its {net} copper outside the plates ({searched}) meets no {net} plate "
                f"within {w * 1e3:.0f} mm of its pads{stop}: {_failed(port)}", severity)


def _net_islands(ctx: _Ctx, net: str, cands: list[tuple[Port, list[Pad]]]) -> tuple[list[_Build], list[Note]]:
    """The final builds of the ports of one net (module docstring: Which ports), merging ports whose copper joins."""
    order = ctx.order
    pending = [[c] for c in cands]
    done: list[tuple[list, _Build]] = []
    notes: list[Note] = []
    while pending:
        g = pending.pop(0)
        others = [c for grp in pending for c in grp] + [c for grp, _ in done for c in grp]
        b, w, hit = _grow(ctx, net, g, others)
        if hit:
            names = {p.name for p, _ in hit}
            joined = [c for grp in pending for c in grp if c[0].name in names]
            joined += [c for grp, _ in done for c in grp if c[0].name in names]
            pending = [grp for grp in pending if not any(c[0].name in names for c in grp)]
            done = [(grp, x) for grp, x in done if not any(c[0].name in names for c in grp)]
            pending.insert(0, sorted(g + joined, key=lambda c: order[c[0].name]))
            continue
        stop = b is not None and b.budget_stop
        if b is None or not b.ok or b.error is not None or not b.entries:
            for port, _ in g:
                notes.append(_no_plate_note(port, net, b.island_layers if b is not None and b.ok else [], w, stop)
                             if b is None or b.error is None
                             else Note(f"{port.name} ({port.kind}): {b.error}: {_failed(port)}", CAUTION))
            continue
        if not b.reached:  # at the cap some of its ports reach no plate: those leave (noted), the rest restarts
            keep = []
            for port, pads in g:
                lone = _Build(ctx, net, [(port, pads)], w, budget=PATH_MAX_CELLS)  # (ruling R3.10)
                if lone.reached and lone.error is None and len(g) > 1:
                    keep.append((port, pads))
                else:
                    notes.append(_no_plate_note(port, net, lone.island_layers, w, stop or lone.over_budget))
            if len(keep) == len(g):  # each reaches a plate alone but not together: none can be placed
                notes.extend(_no_plate_note(port, net, b.island_layers, w, stop) for port, _ in keep)
            elif keep:
                pending.insert(0, keep)
            continue
        done.append((g, b))
    done.sort(key=lambda d: order[d[0][0][0].name])
    return [b for _, b in done], notes


def find_islands(board: Board, spec: RailSpec, cavities: list[Cavity], ports: list[Port]
                 ) -> tuple[list[PathIsland], list[Note]]:
    """Path islands of the rail (module docstring): for every port of `ports` (find_ports) with no node, and every
    mixed port (module docstring: Which ports), the copper outside the plates from its pads of each net it is searched
    on (_Ctx.searched: spec.net and spec.ref_net with no node, the other net alone for a mixed port; those pads not on
    a plate of their net) to the plates, reduced jointly per island. Islands of spec.net first, then of spec.ref_net,
    each in the order of their first port; notes for the ports left out (no plate within PATH_WINDOW_MAX_M, a
    singular network) and the islands' own CAUTIONs, never an exception."""
    ctx = _Ctx(board, spec, cavities, ports)
    islands: list[PathIsland] = []
    notes: list[Note] = []
    for net in dict.fromkeys((spec.net, spec.ref_net)):
        cands = [(p, ctx.pads_off_plate(p, net)) for p in ports if net in ctx.searched(p)]
        builds, net_notes = _net_islands(ctx, net, cands)
        notes.extend(net_notes)
        n = 0
        for b in builds:
            isl, isl_notes = b.finish(f"I{net}.{n}")
            notes.extend(isl_notes)
            if isl is not None:
                islands.append(isl)
                n += 1
    return islands, notes


def path_nets(board: Board, spec: RailSpec, cavities: list[Cavity], ports: list[Port]) -> dict[str, tuple[str, ...]]:
    """Per port of `ports` that find_islands searches (module docstring: Which ports), and every port with no node:
    the nets (spec.net, then spec.ref_net) on which it has pads off the plates that the search starts from (with no
    node, both nets' pads; a mixed port, the other net's alone; () for a port with no node and no pad off a plate). A
    port with no node is in the plane model only with an island of each of these nets (ruling R4.8: the plane run
    leaves out a port find_islands left out on either); a mixed port left out keeps its flat fallback (run._paths)."""
    ctx = _Ctx(board, spec, cavities, ports)
    return {p.name: nets for p in ports if (nets := ctx.searched(p)) or not p.nodes}


def find_reliefs(board: Board, spec: RailSpec, cavities: list[Cavity], ports: list[Port], islands: list[PathIsland]
                 ) -> tuple[list[Port], list[Note]]:
    """The relief form (module docstring; rulings R8.7, R8.11, R10.2): `ports` (the plane run's kept ports, connection
    "path" on `islands`) with Port.relief set on each port with a pad that reaches its plate only through a thermal
    relief, and one CAUTION per such port naming those pads, the FastHenry cases of the form and the 2D model's miss
    on each (relief_miss); a port with no via node (a pad on a plate, rule A, or no node at all) is flagged by the same
    rules, its note saying it has no FastHenry case of its own. A pad is in the form where
    - it is a pad of an island's net of a port on that island (a mixed port: via nodes, an island of the other net; or
      a port with no node: an island on each net it has pads off the plates of), off the plates, and its copper reaches
      its plate through a relief island (_relief: the copper outside the plate, all within RELIEF_MAX_M of it);
    - or it is a pad of spec.net or spec.ref_net on the port's mounting layer that lies on a plate of its net there (any
      connection form: a vias port's pad on its near plate, a rule-A pad node, an island port's pad on a plate), and its
      joint to the plate is a relief (_joint: by the board file's pad connection, or by the plate copper round it:
      KiCad stores a relief's spokes in the zone's fill, so the pad touches its plate).
    Any other port is returned as given. A classifier only: no port's nodes, branches or islands change."""
    ctx = _Ctx(board, spec, cavities, ports)
    out: list[Port] = []
    notes: list[Note] = []
    for port in ports:
        found: dict[str, dict[str, tuple[str, str]]] = {}  # net -> pad number -> (layer, why)
        for net in dict.fromkeys(isl.net for isl in islands if port.name in isl.ports):
            for q in ctx.pads_off_plate(port, net):
                if layer := _relief(ctx, q, net):
                    why = f"copper within {RELIEF_MAX_M * 1e3:g} mm of the plate, no {net} via"
                    found.setdefault(net, {})[q.number] = (layer, why)
        for net in dict.fromkeys((spec.net, spec.ref_net)):
            for q in board.pads:
                if (q.ref == port.ref and q.net == net and port.layer in q.layers
                        and _plate_at(ctx, q, net, port.layer) and (why := _joint(ctx, q, net, port.layer))):
                    found.setdefault(net, {}).setdefault(q.number, (port.layer, why))
        if not found:
            out.append(port)
            continue
        found = {net: found[net] for net in dict.fromkeys((spec.net, spec.ref_net)) if net in found}
        out.append(replace(port, relief=tuple(n for f in found.values() for n in f)))
        unmeasured = ("" if any(not n.pad for n in port.nodes) else
                      "; a part with no via is flagged by the same rules, without a FastHenry case of its own")
        clauses = []
        for net, f in found.items():
            for why in dict.fromkeys(w for _, w in f.values()):
                nums = [n for n, (_, w) in f.items() if w == why]
                layers = ", ".join(dict.fromkeys(f[n][0] for n in nums))
                clauses.append(f"its {net} {'pad' if len(nums) == 1 else 'pads'} {', '.join(nums)} "
                               f"{'reaches' if len(nums) == 1 else 'reach'} the {net} plate on {layers} only through "
                               f"a thermal relief ({why})")
        notes.append(Note(f"{port.name} ({port.kind}): {' and '.join(clauses)}: the 2D model reads that form low "
                          f"against FastHenry ({relief_miss()}){unmeasured}, so the rail is not signed off on it",
                          CAUTION))
    return out, notes


def find_plate_pads(board: Board, spec: RailSpec, cavities: list[Cavity], ports: list[Port]
                    ) -> tuple[list[Port], list[Note]]:
    """The plate-pad form (module docstring): `ports` (the plane run's kept ports, as find_reliefs returns them) with
    Port.plate_pads set on each port in the form, and one CAUTION per such port naming those pads, that the part has
    no body strip, the form's FastHenry cases and the 2D model's miss on each (plate_pad_miss). A port is in the form
    where its part (the board's pads of port.ref)
    - has a pad on spec.net and one on spec.ref_net (a part with pads of one net alone, a 0R link on its plate, rule A,
      takes its return under its pad);
    - is not a two-pad part (branch.is_two_pad, _body_h's rule: such a part carries its body strip);
    - and has a pad of spec.net or spec.ref_net on the port's mounting layer that lies on a plate of its net there,
      whatever its vias or plated hole, and that is not in Port.relief (a relief pad is the relief form's, named once,
      by its note). That plate is _Ctx.plate's, with the holes that hold a via or plated hole of the net filled back:
      the pad's own via antipads are no holes of its plate, however wide (Cavity.poly, _plate_at's, has the facing
      plate's).
    Any other port is returned as given. A classifier only: no port's nodes, branches or islands change."""
    ctx = _Ctx(board, spec, cavities, ports)
    out: list[Port] = []
    notes: list[Note] = []
    for port in ports:
        pads = [q for q in board.pads if q.ref == port.ref]
        found: dict[str, list[str]] = {}  # net -> pad numbers
        if {spec.net, spec.ref_net} <= {q.net for q in pads} and not is_two_pad(pads, spec.net, spec.ref_net):
            for net in dict.fromkeys((spec.net, spec.ref_net)):
                plate = ctx.plate(port.layer, net)
                nums = [q.number for q in pads if q.net == net and port.layer in q.layers
                        and q.number not in port.relief
                        and shapely.distance(plate, pad_polygon(q)) <= PAD_ON_PLATE_TOL_M]
                if nums:
                    found[net] = list(dict.fromkeys(nums))
        if not found:
            out.append(port)
            continue
        out.append(replace(port, plate_pads=tuple(n for f in found.values() for n in f)))
        clauses = [f"its {net} {'pad' if len(f) == 1 else 'pads'} {', '.join(f)} {'lies' if len(f) == 1 else 'lie'} "
                   f"on the {net} plate on {port.layer}"
                   for net, f in found.items()]
        notes.append(Note(f"{port.name} ({port.kind}): {' and '.join(clauses)} and the part has no body strip: the 2D "
                          "model leaves out the plate copper from such a pad to where the return current enters the "
                          "planes and reads that form low against FastHenry, with or without a via in the pad "
                          f"({plate_pad_miss()}), so the rail is not signed off on it", CAUTION))
    return out, notes


def _on_its_plate(ctx: _Ctx, port: Port, pads: list[Pad]) -> list[Pad]:
    """The pads of `pads` (a part's) of spec.net or spec.ref_net on the port's mounting layer that lie on their net's
    plate there: within PAD_ON_PLATE_TOL_M of _Ctx.plate (the net's via and plated holes filled back), find_plate_pads'
    test, a pad in Port.relief included (module docstring: Local correction set). In `pads` order."""
    plates = {net: ctx.plate(port.layer, net) for net in dict.fromkeys((ctx.net, ctx.ref_net))}
    return [q for q in pads if q.net in plates and port.layer in q.layers
            and shapely.distance(plates[q.net], pad_polygon(q)) <= PAD_ON_PLATE_TOL_M]


def local_ports(board: Board, spec: RailSpec, cavities: list[Cavity], ports: list[Port], two_pad: bool = True
                ) -> dict[str, str]:
    """The local correction set (module docstring): port name -> "two_pad" (branch.is_two_pad) or "multi_pin", in
    `ports` order (the plane run's kept ports, as find_reliefs returns them). A port is in it where its part (the
    board's pads of port.ref) has a pad on spec.net and one on spec.ref_net and a pad of either net on the port's
    mounting layer lying on its plate there (_on_its_plate), or where it has Port.relief. With two_pad False a
    two-pad part is left out unless it has Port.relief."""
    ctx = _Ctx(board, spec, cavities, ports)
    out: dict[str, str] = {}
    for port in ports:
        pads = [q for q in board.pads if q.ref == port.ref]
        both = {spec.net, spec.ref_net} <= {q.net for q in pads}
        if not port.relief and not (both and _on_its_plate(ctx, port, pads)):
            continue
        two = is_two_pad(pads, spec.net, spec.ref_net)
        if two and not two_pad and not port.relief:
            continue
        out[port.name] = "two_pad" if two else "multi_pin"
    return out


def relief_miss() -> str:
    """The relief form's FastHenry cases with the 2D model's error on each (RELIEF_MISS), as its notes and the
    verdict quote them: "path_mixed_rail_spokes -31.4 %, ..."."""
    return ", ".join(f"{case} {100 * err:+.1f} %" for case, err in RELIEF_MISS.items())


def plate_pad_miss() -> str:
    """The plate-pad form's FastHenry cases with the 2D model's error on each (PLATE_PAD_MISS), as relief_miss formats
    them: "path_plate_pad_p112 -14.8 %, ..."."""
    return ", ".join(f"{case} {100 * err:+.1f} %" for case, err in PLATE_PAD_MISS.items())


def _relief(ctx: _Ctx, pad: Pad, net: str) -> str | None:
    """The layer on which `pad` (off the plates of `net`) reaches the plate of its net only through a thermal relief
    (module docstring, Relief form; ruling R8.5's detection), else None: on that layer, the connected copper of the net
    outside the plate that holds the pad (inside a window of the pad's bounds grown by 2 RELIEF_MAX_M) touches the
    plate (within 2 HAIRLINE), lies wholly within RELIEF_MAX_M of it (so it does not reach the window's edge) and holds
    no via of the net through the layer."""
    g = pad_polygon(pad)
    x0, y0, x1, y1 = g.bounds
    m = 2 * RELIEF_MAX_M
    bx = box(x0 - m, y0 - m, x1 + m, y1 + m)
    for layer in pad.layers:
        plate = ctx.plate(layer, net)
        if plate.is_empty:
            continue
        plate = plate.intersection(bx.buffer(RELIEF_MAX_M))
        off = _as_multi(ctx.window(layer, net, bx)[0].difference(plate))
        comp = next((q for q in off.geoms if q.intersects(g)), None)
        if comp is None or comp.distance(plate) > 2 * HAIRLINE or comp.intersects(bx.exterior):
            continue
        if not plate.buffer(RELIEF_MAX_M).covers(comp):
            continue
        li = ctx.st.index(layer)
        if any(_disc(ctx.idx, v).intersects(comp) for v in ctx.idx.vias.get(net, ())
               if min(ctx.st.index(x) for x in v.layers) <= li <= max(ctx.st.index(x) for x in v.layers)):
            continue
        return layer
    return None


def _plate_at(ctx: _Ctx, pad: Pad, net: str, layer: str) -> bool:
    """Whether `pad` lies on a plate of `net` on `layer`: its copper within PAD_ON_PLATE_TOL_M of the poly of a cavity
    whose plate of `net` is that layer (as _on_plate, on one layer)."""
    g = pad_polygon(pad)
    return any(ctx.plate_layer(c, net) == layer and shapely.distance(c.poly, g) <= PAD_ON_PLATE_TOL_M
               for c in ctx.cavities)


def _joint(ctx: _Ctx, pad: Pad, net: str, layer: str) -> str | None:
    """Why the joint of `pad` (on a plate of `net` on `layer`: _plate_at) to that plate is a thermal relief (ruling
    R10.2), else None. Either signal flags it:
    - the board file: every zone of `net` on `layer` whose outline meets the pad and that joins it at all joins it by a
      thermal relief (model.ZoneConnect.for_pad: the pad's own override first; a zone that joins it solidly makes the
      joint solid, one of mode "none" does not join it): "the board file's pad connection" (with the zones' relief
      gap and spokes where the file gives them);
    - the copper (for a board without the mode, a Gerber or a board built in code, and on every board): the plate
      copper (the net's fills on `layer`) covers less than RELIEF_COVER_MAX of a ring RELIEF_RING_M wide just outside
      the pad, relative to what it covers of a ring as wide RELIEF_MAX_M out: "the plate covers <a> % of a <w> mm ring
      round the pad, <b> % <d> mm out"."""
    g = pad_polygon(pad)
    zones = [zc for poly, zc in ctx.outlines(layer, net) if poly.intersects(g)]
    modes = {zc.for_pad(pad) for zc in zones} - {"none"}
    if modes == {"thermal"}:
        thermal = [zc for zc in zones if zc.for_pad(pad) == "thermal" and zc.gap > 0 and zc.spoke > 0]
        spec = ", ".join(dict.fromkeys(f"{zc.gap * 1e3:g} mm gap, {zc.spoke * 1e3:g} mm spokes" for zc in thermal))
        return f"the board file's pad connection{f': {spec}' if spec else ''}"
    inner = g.buffer(RELIEF_RING_M, quad_segs=QUAD_SEGS).difference(g)
    outer = g.buffer(RELIEF_MAX_M + RELIEF_RING_M, quad_segs=QUAD_SEGS).difference(
        g.buffer(RELIEF_MAX_M, quad_segs=QUAD_SEGS))
    fill = ctx.fill_near(layer, net, outer.bounds)
    c_in = fill.intersection(inner).area / inner.area
    c_out = fill.intersection(outer).area / outer.area
    if c_in < RELIEF_COVER_MAX * c_out:
        return (f"the plate covers {100 * c_in:.0f} % of a {RELIEF_RING_M * 1e3:g} mm ring round the pad, "
                f"{100 * c_out:.0f} % {RELIEF_MAX_M * 1e3:g} mm out")
    return None


# ---- bridge islands (ruling R2.5) ------------------------------------------------------------------------------------

def _labels(n: int, pairs: list[tuple[int, int]]) -> np.ndarray:
    """(n,) the connected component of each of n nodes joined by `pairs`."""
    a = np.array([x for x, _ in pairs], dtype=np.int64)
    b = np.array([y for _, y in pairs], dtype=np.int64)
    return connected_components(sp.coo_matrix((np.ones(len(a)), (a, b)), shape=(n, n)), directed=False)[1]


class _Pieces:
    """The plate pieces of the rail's cavities, how the plane model joins them, the sign-off's group, the floating
    groups and each one's bridge net (module docstring: Bridges)."""

    def __init__(self, ctx: _Ctx, spec: RailSpec, ports: list[Port], stitches: list[Stitch],
                 islands: list[PathIsland]):
        self.ctx = ctx
        nodes = [v for p in ports for v in p.nodes] + [v for st in stitches for v in st.nodes]
        nodes += [v for isl in islands for v in isl.entries]
        pos = {c.index: q for q, c in enumerate(ctx.cavities)}
        at: list[dict] = [{} for _ in ctx.cavities]
        for v in nodes:
            at[pos[v.cavity]].setdefault(v.key, v.xy)
        polys = _attached_polys(ctx.cavities, [list(xy.values()) for xy in at])  # the mesh's parts
        self.parts = [(c, k, g) for c, poly in zip(ctx.cavities, polys) for k, g in enumerate(poly.geoms)]
        self._geoms, first = {}, 0
        for c, poly in zip(ctx.cavities, polys):
            self._geoms[c.index] = (list(poly.geoms), first)
            first += len(poly.geoms)
        self._at: dict = {}
        for c in ctx.cavities:  # every node placed at once per cavity, by the mesh's own rule
            xys = list(dict.fromkeys(v.xy for v in nodes if v.cavity == c.index))
            if xys and self._geoms[c.index][0]:
                home = _nearest_part(self._geoms[c.index][0], np.asarray(xys, dtype=float))
                self._at.update({(c.index, xy): self._geoms[c.index][1] + int(k) for xy, k in zip(xys, home)})
        n = len(self.parts)
        pairs: list[tuple[int, int]] = []
        tie: dict[str, list[int]] = {}
        for p in ports:
            tie.setdefault(p.name, []).extend(self.at(v) for v in p.nodes)
        for st in stitches:
            runs: dict[int, list[int]] = {}
            for v, r in zip(st.nodes, st.run or (0,) * len(st.nodes)):
                runs.setdefault(r, []).append(self.at(v))
            pairs += [(ps[0], q) for ps in runs.values() if len(ps) > 1 for q in ps[1:]]
        for isl in islands:
            ps = [self.at(v) for v in isl.entries]
            pairs += [(ps[0], q) for q in ps[1:]]
            for name in isl.ports:
                tie.setdefault(name, []).extend(ps)
        self.holder = np.zeros(n, dtype=bool)
        for ps in tie.values():
            pairs += [(ps[0], q) for q in ps[1:]]
            self.holder[ps] = True
        self.mg = _labels(n, pairs)  # each piece's group: the pieces the plane model joins
        self.ref = ref = spec.port_ref or (spec.sinks[0][0] if spec.sinks else "")
        sign = [q for p in ports if ref and ref in (p.ref, p.name) for q in tie.get(p.name, [])]
        self.sign = int(self.mg[sign[0]]) if sign else -1  # the sign-off port's group
        self.main: set[int] = {self.sign} if sign else set()  # it and the groups bridges have joined to it
        self.floating = sorted({int(self.mg[i]) for i in np.flatnonzero(self.holder)} - self.main,
                               key=lambda g: int(np.flatnonzero(self.mg == g)[0]))
        self._plates: dict = {}
        self._fills: dict = {}  # per net: _fill_polys's polygons and the pieces on them
        self._joined: dict = {}  # per net: _plate_joined's labels
        self._shared: dict = {}  # per (group, net): shared's polygons
        self._only: dict = {}  # per (net, groups): only's copper

    def at(self, v: ViaNode) -> int:
        """The piece holding a node: the part of its cavity that contains it, else the nearest (ties: the first), by
        mesh.py's own rule (mesh._nearest_part; ruling R3b.8)."""
        key = (v.cavity, v.xy)
        if key not in self._at:
            geoms, first = self._geoms[v.cavity]
            self._at[key] = first + int(_nearest_part(geoms, np.asarray([v.xy], dtype=float))[0])
        return self._at[key]

    def members(self, g: int) -> list[int]:
        return [int(i) for i in np.flatnonzero(self.mg == g)]

    def layer(self, i: int, net: str) -> str:
        return self.ctx.plate_layer(self.parts[i][0], net)

    def where(self, g: int, net: str) -> str:
        """A group named in notes: its largest piece holding a port's node or an island's entry, on its plate of
        `net`, at its centroid."""
        cands = self.members(g)
        hold = [i for i in cands if self.holder[i]] or cands
        i = max(hold, key=lambda q: (self.parts[q][2].area, -q))
        p = self.parts[i][2].centroid
        return f"{self.layer(i, net)} plate piece at ({_mm(p.x)}, {_mm(p.y)}) mm"

    def live(self) -> set[int]:
        """The pieces that are plates in a bridge build: the sign-off's group's and every floating group's (a piece
        of neither, joined to no port, is copper a bridge may pass)."""
        groups = self.main | set(self.floating)
        return {i for i in range(len(self.parts)) if int(self.mg[i]) in groups}

    def plate(self, layer: str, net: str, live: set[int]):
        """The plate region of `net` on `layer` of the live pieces (as _Ctx.plate)."""
        mine = tuple(sorted(i for i in live if self.layer(i, net) == layer))
        key = (layer, net, mine)
        if key not in self._plates:
            self._plates[key] = self.ctx.filled([self.parts[i][2] for i in mine], layer, net)
        return self._plates[key]

    def rank(self, live: set[int], gids: list[int]) -> list[int]:
        """The live pieces in the order a plate cell several of them hold is given to one: the sign-off's group's
        first, then the build's floating groups', then the other floating groups'; pieces holding a port's node or an
        island's entry first; then by cavity and polygon."""
        def key(i: int) -> tuple:
            g = int(self.mg[i])
            role = 0 if g in self.main else 1 if g in gids else 2
            return role, not self.holder[i], self.parts[i][0].index, self.parts[i][1]
        return sorted(live, key=key)

    def choose(self, spec: RailSpec) -> dict[int, tuple[str, ...]]:
        """Each floating group's bridge nets (module docstring: Bridges, rulings R3b.7, R3b.9): with the pieces whose
        plate of a net lies on one connected polygon of that net's copper joined on it (_plate_joined), the one net on
        which it is apart from the sign-off's group; both nets, their crossings in series, where it is apart on both or
        on neither; less a net on which its plate overlaps a sign-off piece's (zero: joined at zero length). No net:
        joined, no bridge."""
        nets = tuple(dict.fromkeys((spec.net, spec.ref_net)))
        out = {}
        for g in self.floating:
            apart = [net for net in nets if not self.joined(g, net)]
            out[g] = tuple(net for net in ((apart[0],) if len(apart) == 1 else nets) if not self.zero(g, net))
        return out

    def joined(self, g: int, net: str) -> bool:
        """Whether group g is joined to the sign-off's group on `net` by its plate polygons (ruling R3b.7 (a))."""
        if net not in self._joined:
            self._joined[net] = self._plate_joined(net)
        lab = self._joined[net]
        return bool(lab[self.members(g)[0]] == lab[self.members(self.sign)[0]])

    def zero(self, g: int, net: str) -> bool:
        """Whether a plate of `net` of group g's pieces overlaps a sign-off piece's on the same layer by at least one
        path cell of area (ruling R3b.9 (b'): one sheet of copper, joined at zero length)."""
        sign = self.members(self.sign)
        return any(self.layer(i, net) == self.layer(j, net) and _near(self.parts[i][2].bounds, self.parts[j][2].bounds)
                   and self.parts[i][2].intersection(self.parts[j][2]).area >= PATH_H_M ** 2
                   for i in self.members(g) for j in sign)

    def _fill_polys(self, net: str) -> tuple[list[tuple[str, list]], list[tuple[int, int]]]:
        """The connected polygons of `net`'s zone fills on the pieces' plate layers of it, each as (layer, its fills;
        fills within 2 HAIRLINE of one another are one, as cavities._fill closes them), and (piece, polygon) for each
        piece whose plate of `net` meets one."""
        if net not in self._fills:
            comps: list[tuple[str, list]] = []
            hits: list[tuple[int, int]] = []
            by_layer: dict[str, list[int]] = {}
            for i in range(len(self.parts)):
                by_layer.setdefault(self.layer(i, net), []).append(i)
            for layer, ids in by_layer.items():
                polys = self.ctx._zone_polys(layer, net)
                if not polys:
                    continue
                tree = shapely.STRtree(polys)
                a, b = tree.query(polys, predicate="dwithin", distance=2 * HAIRLINE)
                comp = _labels(len(polys), list(zip(a.tolist(), b.tolist())))
                first = len(comps)
                comps += [(layer, [polys[k] for k in np.flatnonzero(comp == c)]) for c in range(int(comp.max()) + 1)]
                x, k = tree.query([self.parts[i][2] for i in ids], predicate="intersects")
                hits += [(ids[p], first + int(comp[q])) for p, q in zip(x.tolist(), k.tolist())]
            self._fills[net] = (comps, hits)
        return self._fills[net]

    def _plate_joined(self, net: str) -> np.ndarray:
        """Per piece, its group joined further on `net` (ruling R3b.7 (a)): pieces whose plate of `net` lies on one
        connected polygon of the net's zone fills on that layer (_fill_polys), of one cavity or not."""
        pairs = [(i, j) for g in set(self.mg.tolist()) for i, j in itertools.pairwise(self.members(g))]
        first: dict[int, int] = {}
        for i, c in self._fill_polys(net)[1]:
            if c in first:
                pairs.append((first[c], i))
            else:
                first[c] = i
        return _labels(len(self.parts), pairs)

    def shared(self, g: int, net: str) -> dict[str, list] | None:
        """The plate polygons of `net` that join group g to the sign-off's group (ruling R3b.9 (a')), per layer: those
        on a shortest chain from g to the sign-off's group of polygons and the groups whose plates meet them (the
        polygons both groups' plates meet, where there are any); None where g is apart from it on `net`."""
        if (g, net) not in self._shared:
            comps, hits = self._fill_polys(net)
            n_g = int(self.mg.max()) + 1
            edges = sorted({(int(self.mg[i]), n_g + c) for i, c in hits})
            adj = sp.coo_matrix((np.ones(len(edges)), tuple(np.array(edges, dtype=np.int64).reshape(-1, 2).T)),
                                shape=(n_g + len(comps),) * 2)
            d_g, d_s = shortest_path(adj, directed=False, unweighted=True, indices=[g, self.sign])
            out = None
            if np.isfinite(d_g[self.sign]):
                out = {}
                for c in np.flatnonzero(d_g[n_g:] + d_s[n_g:] == d_g[self.sign]).tolist():
                    out.setdefault(comps[c][0], []).extend(comps[c][1])
            self._shared[(g, net)] = out
        return self._shared[(g, net)]

    def only(self, net: str, gids: list[int]) -> dict | None:
        """The copper a bridge build of `net` for the groups `gids` is made of (ruling R3b.9 (a')): per layer, the
        plate polygons that join them to the sign-off's group (shared), closed as _Ctx.window closes copper; None,
        every layer's copper, where one of them is apart from it on `net`."""
        key = (net, tuple(sorted(gids)))
        if key not in self._only:
            out: dict[str, list] = {}
            for g in gids:
                s = self.shared(g, net)
                if s is None:
                    out = None
                    break
                for layer, polys in s.items():
                    out.setdefault(layer, []).extend(polys)
            self._only[key] = None if out is None else {
                layer: unary_union(polys).buffer(HAIRLINE, join_style="mitre") for layer, polys in out.items()}
        return self._only[key]


class _BridgeBuild(_Build):
    """The R and L networks of a bridge (module docstring: Bridges) from the floating groups `gids` of `pieces`, on
    one net, in one window: the net's copper outside the live pieces, from the groups' pieces to the sign-off's."""

    def __init__(self, ctx: _Ctx, pieces: _Pieces, net: str, gids: list[int], w: float, *, budget: int | None = None,
                 fallback: float | None = None):
        """fallback: the first window (m) in which every layer's copper of `net` exceeded PATH_MAX_CELLS, where the
        groups are joined on it by plate polygons: the build is made of those polygons' copper alone (rulings R3b.9
        (a'), R3b.10); None: every layer's."""
        self.pieces, self.gids, self.fallback = pieces, list(gids), fallback
        self.hit: list[int] = []  # other floating groups the island's copper reaches (the caller merges them)
        self.f_groups: list[int] = []  # the groups of gids the island joins to the sign-off's
        self.all_reached = False
        self._live = pieces.live()
        self.only = None if fallback is None else pieces.only(net, self.gids)  # the plate polygons joining them
        outline = shapely.union_all([Polygon(pieces.parts[i][2].exterior) for g in gids for i in pieces.members(g)])
        super().__init__(ctx, net, [], w, budget=budget, bx=outline.buffer(w))

    def _layers_allowed(self) -> set[str] | None:
        """Every layer (a bridge has no port: ruling R3.2 does not apply), or, in the fallback, the layers of the plate
        polygons that join its groups to the sign-off's (rulings R3b.9 (a'), R3b.10)."""
        return None if self.only is None else set(self.only)

    def _plate_geom(self, layer: str):
        return self.pieces.plate(layer, self.net, self._live)

    def _raster_geom(self, layer: str, full, plate):
        """The net's copper (in the fallback, of the plate polygons joining the groups to the sign-off's alone: rulings
        R3b.9 (a'), R3b.10) less its plates' interiors: the plate region farther than 2 cells from its outline and
        from every barrel of the net through the layer (a via's or plated hole's pad radius, 2 cells more), where no
        copper outside the plates can meet it (ruling R3b.6: plate cells are terminals, not unknowns)."""
        if self.only is not None:
            full = full.intersection(self.only[layer])
        if plate.is_empty:
            return full
        h, ctx = PATH_H_M, self.ctx
        deep = plate.buffer(-2 * h, join_style="mitre")
        if deep.is_empty:
            return full
        li, (x0, y0, x1, y1) = ctx.st.index(layer), self.bounds
        keep = [(v.center, v.diameter / 2) for v in ctx.idx.vias.get(self.net, ())
                if min(ctx.st.index(x) for x in v.layers) <= li <= max(ctx.st.index(x) for x in v.layers)]
        keep += [(p.center, max(max(p.size), p.drill) / 2) for p in ctx.idx.pads.get((layer, self.net), ())
                 if p.drill > 0]
        keep = [Point(xy).buffer(r + 2 * h, quad_segs=4) for xy, r in keep
                if x0 - r <= xy[0] <= x1 + r and y0 - r <= xy[1] <= y1 + r]
        if keep:
            deep = deep.difference(shapely.union_all(keep))
        return full.difference(deep)

    @staticmethod
    def _counted(mask: np.ndarray, plate_cov: np.ndarray) -> int:
        return int((mask & (plate_cov < 0.5)).sum())  # ruling R3b.6: the copper outside the plates alone

    def _cov(self, name: str, net: str) -> np.ndarray:
        """As _Build._cov, from the copper itself: the build's grid leaves out its plates' interiors (_raster_geom),
        which are return copper all the same."""
        key = (name, net)
        if key not in self._covs:
            self._covs[key] = _coverage(self.ctx.window(name, net, self.bx)[0], self.bounds, PATH_H_M,
                                        self.ctx.sub(net))
        return self._covs[key]

    def _grid(self, bx) -> bool:
        ok = super()._grid(bx)
        if ok:
            self._cell_parts()
        return ok

    def _cell_parts(self) -> None:
        """Each plate cell's piece (self.cell_part, -1 off the plates; module docstring: Bridges): of the live pieces
        covering at least half of it, the first in rank order (_Pieces.rank); else the one covering most of it; else
        (a hole filled back) the nearest. A live piece that holds no cell so (a sliver narrower than a cell) makes the
        copper cell it covers most a plate cell of its own."""
        pc, h, sub = self.pieces, PATH_H_M, self.ctx.sub(self.net)
        order = pc.rank(self._live, self.gids)
        self.cell_part = np.full(self.n_cells, -1, dtype=np.int64)
        for k, layer in enumerate(self.layers):
            cand = [i for i in order if pc.layer(i, self.net) == layer and _near(pc.parts[i][2].bounds, self.bounds)]
            if not cand:
                continue
            sel = np.flatnonzero(self.c_li == k)
            jj, ii, plate = self.c_j[sel], self.c_i[sel], self.c_plate[sel]
            got = np.full(len(sel), -1, dtype=np.int64)
            most, arg = np.zeros(len(sel)), np.full(len(sel), -1, dtype=np.int64)
            off = {}  # per piece: (its largest coverage of a cell off the plates, that cell)
            for i in cand:
                cov = _coverage(pc.parts[i][2].intersection(self.bx), self.bounds, h, sub)[jj, ii]
                got[plate & (got < 0) & (cov >= 0.5)] = i
                better = plate & (cov > most)
                most[better], arg[better] = cov[better], i
                free = np.where(plate, 0.0, cov)
                q = int(np.argmax(free)) if len(free) else 0
                off[i] = (float(free[q]) if len(free) else 0.0, q)
            got = np.where(got < 0, arg, got)
            rest = np.flatnonzero(plate & (got < 0))  # a filled-back hole: the nearest piece
            if len(rest):
                pts = shapely.points(np.stack([self.bounds[0] + (ii[rest] + 0.5) * h,
                                               self.bounds[1] + (jj[rest] + 0.5) * h], 1))
                near = shapely.STRtree([pc.parts[i][2] for i in cand]).query_nearest(pts, all_matches=False)
                got[rest[near[0]]] = np.asarray(cand)[near[1]]
            for i in sorted(set(cand) - set(got.tolist()), key=order.index):  # slivers
                c, q = off[i]
                if c > 0 and got[q] < 0:
                    got[q] = i
                    self.c_plate[sel[q]] = True
            self.cell_part[sel] = got

    def _label_plates(self) -> None:
        """Each plate group's piece and group (self.g_part, self.g_mg; -1 off the plates): of its cells' pieces, the
        first in rank order."""
        pc = self.pieces
        order = pc.rank(self._live, self.gids)
        rank = np.full(len(pc.parts) + 1, len(order), dtype=np.int64)
        rank[order] = np.arange(len(order))
        node_part = np.where(self.node_plate, self.cell_part[self.cell_of], -1)
        g_rank = np.full(self.n_groups, len(order), dtype=np.int64)
        np.minimum.at(g_rank, self.grp, rank[node_part])
        first = np.asarray([*order, -1], dtype=np.int64)
        self.g_part = first[g_rank]
        self.g_mg = np.where(self.g_part >= 0, pc.mg[np.maximum(self.g_part, 0)], -1)

    def _component(self) -> None:
        """The island: the copper outside the live pieces that the groups' plates meet, and whatever it joins short
        of the sign-off's group (other floating groups: self.hit); its contact with the plates; its entries."""
        self._label_plates()
        ga, gb = self.grp[self.a], self.grp[self.b]
        free = ~self.g_plate
        m = self.live & free[ga] & free[gb] & (ga != gb)
        adj = sp.coo_matrix((np.ones(int(m.sum())), (ga[m], gb[m])), shape=(self.n_groups,) * 2)
        _, comp = connected_components(adj, directed=False)
        self.comp = comp
        ci = self.live & ((free[ga] & self.g_plate[gb]) | (self.g_plate[ga] & free[gb]))
        c_of = comp[np.where(free[ga[ci]], ga[ci], gb[ci])]
        mg_of = self.g_mg[np.where(free[ga[ci]], gb[ci], ga[ci])]
        main = self.pieces.main
        by_mg: dict[int, set[int]] = {}
        by_c: dict[int, set[int]] = {}
        for c, g in set(zip(c_of.tolist(), mg_of.tolist())):
            if g < 0:
                continue
            g = -2 if g in main else g  # the sign-off's group (with every group already joined to it): one node
            by_mg.setdefault(g, set()).add(c)
            by_c.setdefault(c, set()).add(g)
        connected, todo, comps = set(self.gids), list(self.gids), set()
        while todo:  # from the build's groups, never through the sign-off's
            for c in by_mg.get(todo.pop(), ()):
                if c not in comps:
                    comps.add(c)
                    new = by_c[c] - connected - {-2}
                    connected |= new
                    todo += sorted(new)
        self.hit = sorted(connected - set(self.gids))
        cl = sorted(comps)
        nodes = {g: len(cl) + q for q, g in enumerate(sorted({g for c in cl for g in by_c[c]}))}
        lab = _labels(len(cl) + len(nodes), [(q, nodes[g]) for q, c in enumerate(cl) for g in by_c[c]])
        joined = lab[nodes[-2]] if -2 in nodes else -1
        keep = [c for q, c in enumerate(cl) if lab[q] == joined]
        self.f_groups = [g for g in self.gids if g in nodes and lab[nodes[g]] == joined]
        self.g_island = free & np.isin(comp, keep)
        isl_layers = set(self.c_li[self.cell_of[np.flatnonzero(self.g_island[self.grp])]].tolist()) \
            if self.g_island.any() else set()
        self.island_layers = [self.layers[k] for k in sorted(isl_layers)]
        self.contact = self.live & ((self.g_island[ga] & self.g_plate[gb]) | (self.g_plate[ga] & self.g_island[gb]))
        if self.hit or not self.f_groups:
            return
        self.reached, self.all_reached = True, len(self.f_groups) == len(self.gids)
        self._entries(ga, gb)
        for e in self.entries:
            e.part = int(self.g_part[e.groups[0]])

    def _split_run(self, cells: np.ndarray) -> list[np.ndarray]:
        part = self.cell_part[cells]
        return [cells[part == i] for i in dict.fromkeys(part.tolist())]

    def _mg(self, e: _Entry) -> int:
        """An entry's group: the sign-off's (-2, with every group joined to it) or a floating one."""
        g = int(self.pieces.mg[e.part])
        return -2 if g in self.pieces.main else g

    def _cavity_of(self, e: _Entry, xy) -> Cavity | None:
        """A bridge's entry attaches in the cavity of the piece it joins (the carry of a port island's first-port
        rule; module docstring: Bridges)."""
        return self.pieces.parts[e.part][0]

    def _reduce_l(self) -> None:
        """L of each floating group's entries tied together, the sign-off's grounded (the window's convergence
        measure; module docstring: Bridges)."""
        lists = [[q for e in self.entries if self._mg(e) == g for q in e.groups] for g in [*self.f_groups, -2]]
        lap, _ = self._lap(self.w_l, lists)
        nf = len(self.f_groups)
        n_i = int(lap.shape[0]) - nf - 1
        lu = self._factor(lap, n_i)
        s, _ = self._schur(lap[:n_i + nf, :n_i + nf].tocsc(), lu, n_i)
        self.z_pp = np.linalg.inv(s)
        self.port_l = np.diag(self.z_pp).copy()
        self._lu_l, self._n_i = lu, n_i

    def finish_bridges(self, build: int) -> tuple[list[_Made], list[Note], set[int]]:
        """The bridges of this window (module docstring: Bridges) as islands under assembly (_Made, of build index
        `build`), a CAUTION for each singular one, and the floating groups they join to the sign-off's group. Sets
        no_face, the share solve's no-facing energy per layer (_no_face_energy)."""
        pc, st, net, n_i = self.pieces, self.ctx.st, self.net, self._n_i
        mg = np.array([self._mg(e) for e in self.entries])
        flo = mg != -2
        # share solve: the floating groups' entries at 1, the sign-off's at 0; shares per side
        lap_e, red = self._lap(self.w_l, [e.groups for e in self.entries])
        v_t = flo.astype(np.float64)
        v_red = np.concatenate([-self._lu_l.solve(lap_e[:n_i, n_i:] @ v_t) if n_i else np.zeros(0), v_t])
        out = np.abs(-(lap_e[n_i:, :] @ v_red))
        shares = np.zeros(len(out))
        for side in (flo, ~flo):
            tot = out[side].sum()
            shares[side] = out[side] / tot if tot > 0 else 1.0 / max(int(side.sum()), 1)
        v_raw = self._potentials(red, v_red)
        self.no_face = self._no_face_energy(v_raw)
        folds = _fold(shares, self._entry_xyz(v_raw), [e.part for e in self.entries])
        kept = [self.entries[q] for q, _, _ in folds]
        groups = [[g for m in members for g in self.entries[m].groups] for _, members, _ in folds]
        mats, x_l = [], None
        for w, lu in ((self.g_r, None), (self.w_l, self._lu_l)):
            lap_f, red_f = self._lap(w, groups)
            s, x_l = self._schur(lap_f, self._factor(lap_f, n_i) if lu is None else lu, n_i)
            mats.append(0.5 * (s + s.T))
        # clusters: the terminals the island's copper joins (a separate piece of copper is a bridge of its own)
        nt = len(groups)
        ga, gb = self.grp[self.a], self.grp[self.b]
        c = self.contact
        t = red_f[np.where(self.g_plate[ga[c]], ga[c], gb[c])] - n_i
        cu, c_inv = np.unique(self.comp[np.where(self.g_plate[ga[c]], gb[c], ga[c])], return_inverse=True)
        ok = t >= 0
        lab = _labels(nt + len(cu), list(zip(t[ok].tolist(), (nt + c_inv.reshape(-1)[ok]).tolist())))
        cell_comp = self.comp[self.grp[:self.n_cells]]
        isl_cell = self.g_island[self.grp[:self.n_cells]]
        t_mg = [self._mg(e) for e in kept]
        made, notes, joins = [], [], []
        for cl in dict.fromkeys(lab[:nt].tolist()):
            idx = [q for q in range(nt) if lab[q] == cl]
            sides = sorted({t_mg[q] for q in idx if t_mg[q] != -2})
            if len({t_mg[q] for q in idx}) < 2:
                continue  # copper that joins pieces of one group only: no bridge
            sr, sl = (m[np.ix_(idx, idx)] for m in mats)
            r_dc, l_mat = _ref_inv(sr[1:, 1:]), _ref_inv(sl[1:, 1:])
            if r_dc is None or l_mat is None:
                notes.append(Note(f"{'; '.join(pc.where(g, net) for g in sides)}: the {net} copper joining it to the "
                                  f"rest of the planes is singular (not positive definite): not in the plane model",
                                  CAUTION, net=net))
                continue
            path, t_eff = {}, None
            for g in sides:  # 1 A into the group's entries tied together, the rest grounded: its path length
                gi = [p for p, q in enumerate(idx) if t_mg[q] == g]
                v_t = np.zeros(nt)
                v_t[[idx[p] for p in gi]] = 1.0 / float(sl[np.ix_(gi, gi)].sum())
                total, cells, thick = self._flow(self._potentials(red_f, np.concatenate([-x_l @ v_t, v_t])))
                if t_eff is None and cells > 0:
                    t_eff = thick / cells
                path[g] = total
            nodes, plate_l = [], []
            for q in idx:
                e = kept[q]
                cav, _, poly = pc.parts[e.part]
                if e.key is None:  # its key, E<island key>.<k>, once the island has one (_assemble)
                    nodes.append(ViaNode("", net, cav.index, _inside(poly, e.xy), e.r, 1, edge=True))
                    plate_l.append(0.0)
                else:
                    nodes.append(ViaNode(e.key, net, cav.index, (float(e.xy[0]), float(e.xy[1])), e.r, 1))
                    plate_l.append(self._via_plate_l(e, cav))
            if t_eff is None:  # a path of barrels alone
                t_eff = st.layer(self.layers[kept[idx[0]].li]).thickness
            comps = cu[lab[nt:] == cl]
            made.append(_Made(net, build, nodes, plate_l, [float(folds[q][2]) for q in idx],
                              [int(pc.mg[kept[q].part]) for q in idx], [t_mg[q] == -2 for q in idx], path, r_dc,
                              l_mat, float(t_eff), self.w, int((isl_cell & np.isin(cell_comp, comps)).sum())))
            joins.append({t_mg[q] for q in idx})
        # the floating groups now joined to the sign-off's: through the bridges, directly or through each other
        names = sorted({g for j in joins for g in j})
        pos = {g: q for q, g in enumerate(names)}
        lab_g = _labels(len(names), [(pos[min(j)], pos[g]) for j in joins for g in j])
        done = {g for g in names if g != -2 and -2 in pos and lab_g[pos[g]] == lab_g[pos[-2]]}
        return made, notes, done


def _grow_bridge(ctx: _Ctx, pieces: _Pieces, net: str, gids: list[int]) -> tuple[_BridgeBuild, float, list[int]]:
    """The window doubling (module docstring: Bridges, Window) of one bridge build; stops early, returning the other
    floating groups the island's copper reaches, when there are any (the caller merges them). Every layer's copper;
    where the groups are joined on `net` by plate polygons and that build's first window exceeds PATH_MAX_CELLS, those
    polygons' copper alone, in every window (ruling R3b.10: the build's fallback)."""
    w, prev, b, fallback = PATH_WINDOW0_M, None, None, None
    while True:
        nb = _BridgeBuild(ctx, pieces, net, gids, w, budget=PATH_MAX_CELLS, fallback=fallback)  # R3b.6: the first too
        if nb.over_budget and b is None and fallback is None and pieces.only(net, gids) is not None:
            fallback = w  # ruling R3b.10: the first window of every layer's copper is over the budget
            continue
        if nb.over_budget:
            b = b or nb
            b.budget_stop = True
            return b, b.w, []
        b = nb
        if b.hit:
            return b, w, b.hit
        if b.all_reached:
            if prev is not None and len(prev) == len(b.port_l) and np.all(
                    np.abs(b.port_l - prev) <= np.maximum(PATH_WINDOW_RTOL * np.abs(prev), PATH_WINDOW_ATOL_H)):
                break
            prev = b.port_l
        if w >= PATH_WINDOW_MAX_M * (1 - 1e-9):
            break
        w = min(2 * w, PATH_WINDOW_MAX_M)
    return b, w, []


def find_bridges(board: Board, spec: RailSpec, cavities: list[Cavity], ports: list[Port], stitches: list[Stitch],
                 islands: list[PathIsland]) -> tuple[list[PathIsland], list[Note]]:
    """Bridge islands of the rail (module docstring: Bridges, rulings R2.5, R3b.6-R3b.10): the copper outside the
    plates that joins the plate pieces holding ports' nodes or islands' entries (find_ports, find_islands) that the
    plane model leaves apart from the sign-off port's, reduced per piece of copper; ports == (), key f"B{net}.{n}",
    T = len(entries) - 1 terminals. Bridges of spec.net first, then of spec.ref_net; a CAUTION note for each group no
    copper joins within PATH_WINDOW_MAX_M (on each net it needs), never an exception."""
    if not any(len(c.poly.geoms) for c in cavities):
        return [], []
    ctx = _Ctx(board, spec, cavities, ports)
    pieces = _Pieces(ctx, spec, ports, stitches, islands)
    if pieces.sign < 0:  # no group to join the others to (ruling R3b.8)
        return [], [Note(f"{spec.net} sign-off port {pieces.ref} has no node on the planes: plate pieces were not "
                         f"checked for bridges", CAUTION, net=spec.net)] if pieces.floating else []
    if not pieces.floating:
        return [], []
    nets = pieces.choose(spec)
    order = tuple(dict.fromkeys((spec.net, spec.ref_net)))
    made: list[_Made] = []
    # per build that reached: (net, its floating groups, window, budget stop, no-facing, fallback: the first window
    # in which every layer's copper exceeded PATH_MAX_CELLS, or None; ruling R3b.10)
    builds: list[tuple] = []
    notes: list[Note] = []
    last: dict[tuple[int, str], tuple[float, bool]] = {}  # (group, net): its last search's window and budget stop
    joined: dict[str, set[int]] = {net: set() for net in order}  # the groups a bridge of the net joins
    for net in order:
        # the sign-off's side: its group, the one-net groups of the other net (their plate of this net lies on the
        # sign-off's polygon) and the groups a bridge of this net has joined to it
        pieces.main = {pieces.sign} | {g for g in pieces.floating if net not in nets[g]}
        pending = [[g] for g in pieces.floating if net in nets[g]]
        while pending:
            gids = [g for g in pending.pop(0) if g not in pieces.main]
            if not gids:
                continue
            b, w, hit = _grow_bridge(ctx, pieces, net, gids)
            if hit:
                pending = [grp for grp in pending if not set(grp) & set(hit)]
                pending.insert(0, sorted(set(gids) | set(hit), key=pieces.floating.index))
                continue
            for g in gids:
                last[(g, net)] = (w, b.budget_stop)
            if b.ok and b.reached:
                got, sing, done = b.finish_bridges(len(builds))
                builds.append((net, list(b.f_groups), b.w, b.budget_stop, b.no_face, b.fallback))
                made += got
                notes += sing
                joined[net] |= done
                pieces.main |= done
    return _assemble(pieces, nets, order, made, builds, joined, last, notes)


def _assemble(pieces: _Pieces, nets: dict[int, tuple[str, ...]], order: tuple[str, ...], made: list[_Made],
              builds: list[tuple], joined: dict[str, set[int]], last: dict, notes: list[Note]
              ) -> tuple[list[PathIsland], list[Note]]:
    """The bridges and their notes from every build's islands (module docstring: Bridges, assembly): groups left apart
    on a net they need (or joined only through groups left apart) have their entries opened; each group of two nets
    has its crossings put in series on one island; keys and notes last."""
    sign, n_g = pieces.sign, int(pieces.mg.max()) + 1
    zero = [(sign, g) for g in pieces.floating if not nets[g]]  # joined at zero length on both nets (R3b.9 (c'))

    def settle(made: list[_Made], bad: set[int]) -> tuple[list[_Made], set[int]]:
        while True:
            made = [m for m in (x.without({q for q, g in enumerate(x.group) if g in bad}) for x in made) if m]
            lab = _labels(n_g, [*zero, *((m.group[0], g) for m in made for g in m.group)])
            new = bad | {g for g in pieces.floating if lab[g] != lab[sign]}
            if new == bad:
                return made, bad
            bad = new

    made, bad = settle(made, {g for g in pieces.floating if not all(g in joined[n] for n in nets[g])})
    unreduced: dict[int, str] = {}  # a two-net group whose series step failed (in_series None): its stamped net
    for g in pieces.floating:  # two nets: the larger L's island carries the other net's R and L in series
        if g in bad or len(nets[g]) < 2:
            continue
        on = {net: [k for k, m in enumerate(made) if m and m.net == net and g in m.path] for net in nets[g]}
        if not all(on.values()):
            bad.add(g)
            continue
        vals = {}
        for net, ks in on.items():
            tied = [(made[k].tied(g), made[k].path[g], k) for k in ks]
            y_r, y_l = sum(1 / rl[0] for rl, _, _ in tied), sum(1 / rl[1] for rl, _, _ in tied)
            vals[net] = (1 / y_r, 1 / y_l, sum(p / rl[1] for rl, p, _ in tied) / y_l,
                         max(tied, key=lambda x: (x[0][1], -x[2]))[2])  # in parallel; the largest L's island
        stamped = max(nets[g], key=lambda n: vals[n][1])
        other = next(n for n in nets[g] if n != stamped)
        carrier = vals[stamped][3]
        carried = tuple(k for i in on[other] for k in (made[i].build, *made[i].also))
        for ks in on.values():
            for k in ks:
                if k != carrier:
                    made[k] = made[k].without({q for q, x in enumerate(made[k].group) if x == g})
        joined_up = made[carrier].in_series(g, sign, vals[other][0], vals[other][1],
                                            {n: vals[n][2] for n in nets[g]}, carried)
        if joined_up is None:  # its entries are opened with the bad groups' below
            bad.add(g)
            unreduced[g] = stamped
            continue
        made[carrier] = joined_up
    made, bad = settle([m for m in made if m], bad)
    # keys, notes
    count = dict.fromkeys(order, 0)
    final = []
    for m in made:
        key = f"B{m.net}.{count[m.net]}"
        count[m.net] += 1
        own = []
        for g in sorted(m.path, key=pieces.floating.index):
            r, lh = m.tied(g)
            where = pieces.where(g, m.net)
            if g in m.series:
                (na, nb), mm = order, m.series[g]
                own.append(Note(f"{where} joins the rest of its planes through {mm[na] * 1e3:.3g} mm of {na} copper "
                                f"and {mm[nb] * 1e3:.3g} mm of {nb} copper in series: {r * 1e3:.3g} mOhm, "
                                f"{lh * 1e9:.3g} nH", INFO, net=m.net))
                own.append(Note(f"path island {key} ({where}): its {na} and {nb} crossings are summed in series; their "
                                f"loop is approximate", CAUTION, net=m.net))
            else:
                own.append(Note(f"{where} joins the rest of the {m.net} planes through {m.path[g] * 1e3:.3g} mm of "
                                f"copper: {r * 1e3:.3g} mOhm, {lh * 1e9:.3g} nH", INFO, net=m.net))
        final.append((m, key, own))
    keys: dict[int, list[str]] = {}
    for m, key, _ in final:
        for k in (m.build, *m.also):
            keys.setdefault(k, []).append(key)
    common = {}
    for k, ks in keys.items():  # a build's notes, over the islands left that it made or that carry its crossing
        net, f_groups, w, stop, no_face, fallback = builds[k]
        label = "; ".join(pieces.where(g, net) for g in f_groups)
        common[k] = [Note(f"path island {', '.join(ks)} ({label}): its {net} crossing uses only the shared {net} plate "
                          f"copper; the full {net} copper within {fallback * 1e3:.3g} mm exceeds the cell budget", INFO,
                          net=net)] if fallback is not None else []
        if stop:
            common[k].append(Note(f"path island {', '.join(ks)} ({label}): search stopped at {w * 1e3:.0f} mm: cell "
                                  f"budget", INFO))
        if no_face:
            common[k].append(Note(f"path island {', '.join(ks)} ({label}): {net} copper on {', '.join(no_face)} has no "
                                  f"plane facing it ({sum(no_face.values()) * 100:.0f} % of the island's inductive "
                                  f"energy): its inductance is approximate", CAUTION))
    out, seen = [], set()
    for m, key, own in final:
        mine = [x for k in (m.build, *m.also) for x in common[k]]
        for k in (m.build, *m.also):
            if k not in seen:
                seen.add(k)
                notes += common[k]
        notes += own
        for arr in (m.r, m.l):
            arr.setflags(write=False)
        entries = tuple(replace(v, key=f"E{key}.{q}") if not v.key else v for q, v in enumerate(m.entries))
        out.append(PathIsland(key, m.net, (), entries, tuple(m.plate_l), m.r, m.l, m.t_eff, (), (), (),
                              (*mine, *own), tuple(m.shares), m.window, m.cells))
    for g in pieces.floating:
        if g in unreduced:
            na, nb = order
            notes.append(Note(f"{pieces.where(g, unreduced[g])} joins the rest of its planes through its {na} and {nb} "
                              f"crossings, but their series reduction is not positive definite: the bridge is left "
                              f"out, and its ports couple to the rest only through the planes' capacitance", CAUTION,
                              net=unreduced[g]))
        elif g in bad:
            for net in [n for n in nets[g] if g not in joined[n]] or nets[g]:
                w, stop = last.get((g, net), (PATH_WINDOW_MAX_M, False))
                budget = f" (search stopped at {w * 1e3:.0f} mm: cell budget)" if stop else ""
                notes.append(Note(f"{pieces.where(g, net)} of {net} reaches no other piece of its planes within "
                                  f"{w * 1e3:.0f} mm{budget}: its ports couple to the rest only through the planes' "
                                  f"capacitance", CAUTION, net=net))
    return out, notes
