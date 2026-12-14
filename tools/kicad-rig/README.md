# KiCad rig (dev/test only, never bundled)

Real KiCad 10.0.9 `pcbnew` in Docker on a private Xvfb display, with the API socket in a temp dir.

Needs on the host: Docker, `Xvfb`, `xdotool`, ImageMagick `import`, and `kicad-python` in the Python
environment. The image is `kicad/kicad:10.0.9@sha256:a763…` (`DEFAULT_IMAGE`); override with
`KICAD_IMAGE` (for example `mirror.gcr.io/kicad/kicad:10.0.9`).

```python
from rig import KicadRig
with KicadRig(Path("board.kicad_pcb")) as rig:   # rig.socket, rig.display, rig.home
    kipy.KiCad(socket_path=rig.socket).get_board()
    rig.restart(); rig.exec("kicad-cli", "--version"); rig.screenshot(Path("shot.png"))
```

Tests: `EMSOLVER_KICAD_RIG=1 pytest -m kicad` (fixture `kicad_rig`; skipped without the variable).
Boards: `EMSOLVER_KICAD_RIG=1 python tools/kicad-rig/make_boards.py` regenerates
`examples/demo-kicad10/demo.kicad_pcb` and `engine/tests/data/kicad10_cmts.kicad_pcb`.

KiCad shows its "KiCad Setup" wizard on every start and refuses API calls until it is cancelled;
the rig does that with the keyboard. The rig makes the board's directory world-writable (the
container runs as uid 1000) and deletes stale `~*.lck` files there.
