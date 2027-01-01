"""Format-neutral board model. All lengths in metres; x right, y down (KiCad screen axes)."""

from __future__ import annotations

from dataclasses import InitVar, dataclass, field

Pt = tuple[float, float]


def _keep(obj, **values) -> None:
    """Stores what only the signal integrity checks read, declared as InitVar and so no field: dataclasses.fields, equality
    and repr leave it out. The power checks' window digests and recorded cases hash every field, and none of this changes
    their results. dataclasses.replace carries it over."""
    for k, v in values.items():
        object.__setattr__(obj, k, v)


@dataclass(frozen=True)
class CopperLayer:
    name: str  # canonical KiCad name, e.g. "In2.Cu"
    index: int  # 0 = top
    thickness: float


@dataclass(frozen=True)
class Dielectric:
    thickness: float
    eps_r: float
    loss_tangent: float
    material: str = ""  # the stackup's material name(s), "" when the file gives none
    kind: InitVar[str] = ""  # "core" | "prepreg" as the stackup says, "" when it does not (or has both between these layers)
    assumed: InitVar[bool] = False  # eps_r is not in the file (of one sub-layer at least)

    def __post_init__(self, kind, assumed):
        _keep(self, kind=kind, assumed=assumed)


@dataclass(frozen=True)
class SolderMask:
    thickness: float
    eps_r: float
    assumed: bool = False  # eps_r is not in the file: KiCad's default


@dataclass(frozen=True)
class Stackup:
    copper: list[CopperLayer]
    dielectrics: list[Dielectric]  # dielectrics[i] sits between copper[i] and copper[i + 1]
    mask_top: InitVar[SolderMask | None] = None  # None: the stackup has none on that side
    mask_bottom: InitVar[SolderMask | None] = None
    assumed: InitVar[bool] = False  # the file has no stackup: thicknesses and dielectrics are defaults

    def __post_init__(self, mask_top, mask_bottom, assumed):
        _keep(self, mask_top=mask_top, mask_bottom=mask_bottom, assumed=assumed)

    def index(self, name: str) -> int:
        for c in self.copper:
            if c.name == name:
                return c.index
        raise KeyError(f"copper layer {name!r} not in stackup")

    def layer(self, name: str) -> CopperLayer:
        return self.copper[self.index(name)]

    def z_between(self, a: str, b: str) -> float:
        """Insulation distance between the facing surfaces of copper layers a and b:
        all dielectrics in between plus any intermediate copper layers."""
        i, j = sorted((self.index(a), self.index(b)))
        if i == j:
            return 0.0
        z = sum(d.thickness for d in self.dielectrics[i:j])
        z += sum(c.thickness for c in self.copper[i + 1 : j])
        return z

    def z_center(self, a: str, b: str) -> float:
        """Distance between the mid-planes of copper layers a and b (via barrel length)."""
        if a == b:
            return 0.0
        return self.z_between(a, b) + 0.5 * (self.layer(a).thickness + self.layer(b).thickness)

    def z_top(self, layer: str) -> float:
        """Depth of the layer's top surface below the top surface of the top copper layer (m, positive down)."""
        i = self.index(layer)
        return sum(self.copper[k].thickness + self.dielectrics[k].thickness for k in range(i))

    def z_mid(self, layer: str) -> float:
        """Depth of the layer's mid-plane, same convention as z_top. z_mid(b) - z_mid(a) == z_center(a, b)."""
        return self.z_top(layer) + self.layer(layer).thickness / 2


@dataclass(frozen=True)
class Pad:
    ref: str
    number: str
    net: str
    layers: tuple[str, ...]  # copper layers only, stackup order
    shape: str  # circle | rect | oval | roundrect | trapezoid | custom
    center: Pt
    size: Pt
    angle_deg: float  # absolute pad orientation, KiCad convention
    roundrect_ratio: float = 0.0
    drill: float = 0.0  # 0 for SMD
    pin_function: str = ""
    # custom pads: the copper as polygons in the pad's own frame (unrotated, origin at the pad
    # centre), anchor included; each polygon is (exterior ring, *hole rings). Empty otherwise.
    custom: tuple[tuple[tuple[Pt, ...], ...], ...] = ()
    uuid: str = ""  # KiCad item uuid ("" when the file has none)
    # how the pad joins zones of its net, overriding theirs (KiCad's zone_connect, the pad's own else its
    # footprint's): "thermal", "solid", "none" or "thermal_tht" (ZoneConnect); "" takes the zone's
    zone_connect: str = ""
    die_length: InitVar[float] = 0.0  # from the pad to the die inside the package (m), 0 when the file gives none
    die_delay: InitVar[float] = 0.0  # the same as a time (s)

    def __post_init__(self, die_length, die_delay):
        _keep(self, die_length=die_length, die_delay=die_delay)


@dataclass(frozen=True)
class Track:
    layer: str
    net: str
    start: Pt
    end: Pt
    width: float
    uuid: str = ""


@dataclass(frozen=True)
class Arc:
    layer: str
    net: str
    start: Pt
    mid: Pt
    end: Pt
    width: float
    uuid: str = ""


@dataclass(frozen=True)
class Via:
    net: str
    center: Pt
    diameter: float
    drill: float
    layers: tuple[str, str]  # span ends, top first
    uuid: str = ""


@dataclass(frozen=True)
class ZoneConnect:
    """How a zone joins the pads of its net (KiCad's zone pad connection, `connect_pads`): mode "thermal" (thermal
    reliefs: KiCad's default, written with no word), "solid" (`yes`), "none" (`no`) or "thermal_tht" (`thru_hole_only`:
    reliefs for plated through-hole pads, solid for SMD pads); gap and spoke the relief's (the zone fill's thermal_gap
    and thermal_bridge_width, m; 0 where the file gives none)."""
    mode: str
    gap: float = 0.0
    spoke: float = 0.0

    def for_pad(self, pad: Pad) -> str:
        """The connection KiCad makes between this zone and `pad`: "thermal", "solid" or "none". The pad's own
        override (Pad.zone_connect) wins over the zone's mode; "thermal_tht" is a relief for a pad with a drill, solid
        for an SMD pad."""
        mode = pad.zone_connect or self.mode
        if mode == "thermal_tht":
            return "thermal" if pad.drill > 0 else "solid"
        return mode


@dataclass(frozen=True)
class Zone:
    net: str
    layer: str
    filled: list[list[Pt]]  # one ring per filled_polygon (KiCad fills are fractured: no holes)
    # the outline of each zone of this net on this layer: [outer ring, cutout rings...] (KiCad's first `polygon` is the
    # outline, the others are its holes); empty when unknown (a board built in code), which skips the outline check
    outlines: list[list[list[Pt]]] = field(default_factory=list)
    # per entry of outlines, that zone's pad connection; empty when unknown (a board built in code, a format without
    # it): the plane model then judges a pad's joint to its plate from the copper alone (pdn/plane/paths.py)
    connects: list[ZoneConnect] = field(default_factory=list)
    # the rings of `filled` that KiCad drew as teardrops: copper of the net, but the widened end of a track, not a pour.
    # An InitVar, so no field: the recorded window digests hash every field (dataclasses.replace carries it over)
    teardrops: InitVar[frozenset[int]] = frozenset()

    def __post_init__(self, teardrops):
        object.__setattr__(self, "teardrops", frozenset(teardrops))

    @property
    def pours(self) -> list[list[Pt]]:
        """The filled rings that are a pour or a plane: `filled` without the teardrops."""
        return [r for k, r in enumerate(self.filled) if k not in self.teardrops]


@dataclass(frozen=True)
class Keepout:
    """A rule area that forbids zone fills (`(keepout (copperpour not_allowed))`) on these copper layers."""
    layers: tuple[str, ...]
    rings: list[list[Pt]]  # [outer ring, cutout rings...]


@dataclass(frozen=True)
class Footprint:
    ref: str
    value: str
    lib_id: str
    layer: str
    position: Pt
    angle_deg: float
    uuid: str = ""
    description: str = ""  # the symbol's description and keywords, as KiCad copies them to the board


@dataclass(frozen=True)
class Board:
    source_path: str
    sha256: str
    outline: list[Pt]
    stackup: Stackup
    nets: list[str]
    pads: list[Pad]
    tracks: list[Track]
    arcs: list[Arc]
    vias: list[Via]
    zones: list[Zone]
    footprints: list[Footprint]
    warnings: list[str] = field(default_factory=list)
    live: bool = False  # read from a running KiCad (maybe unsaved): never signed off
    keepouts: list[Keepout] = field(default_factory=list)  # rule areas no zone fill may enter (the fill check)
