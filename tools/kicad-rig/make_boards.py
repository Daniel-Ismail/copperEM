"""Generate the KiCad-10-saved test boards (run with EMSOLVER_KICAD_RIG=1 semantics: needs Docker).

  examples/demo-kicad10/demo.kicad_pcb        the synthetic demo upgraded by `kicad-cli pcb upgrade`
  engine/tests/data/kicad10_cmts.kicad_pcb    the same board with User.Comments enabled, saved by KiCad

Dev/test only. The rig may call set_enabled_layers and save; product code never does.
"""

from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "examples" / "demo"
OUT = ROOT / "examples" / "demo-kicad10"
CMTS = ROOT / "engine" / "tests" / "data" / "kicad10_cmts.kicad_pcb"


def _load_rig():
    spec = importlib.util.spec_from_file_location("kicad_rig_mod", Path(__file__).with_name("rig.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["kicad_rig_mod"] = mod
    spec.loader.exec_module(mod)
    return mod


def upgrade(rig, work: Path) -> Path:
    """Copy the demo without its deliberate `(future_token 1)` token and let KiCad 10 rewrite it."""
    board = work / "demo.kicad_pcb"
    text = (SRC / "demo.kicad_pcb").read_text()
    # The token sits on the line that also closes `(setup`, so drop the token and keep the paren.
    assert text.count("(future_token 1))") == 1
    board.write_text(text.replace("(future_token 1))", ")"))
    work.chmod(0o777)
    board.chmod(0o666)
    subprocess.run(
        ["docker", "run", "--rm", "--user", "1000:1000", "-e", "HOME=/tmp", "-v", f"{work}:/work", rig.DEFAULT_IMAGE_USED,
         "kicad-cli", "pcb", "upgrade", "--force", "/work/demo.kicad_pcb"],
        check=True,
    )  # fmt: skip
    return board


def with_comments_layer(rig, board: Path) -> Path:
    from kipy import KiCad
    from kipy.proto.board.board_types_pb2 import BoardLayer

    with rig.KicadRig(board) as r:
        b = KiCad(socket_path=r.socket, timeout_ms=15000).get_board()
        non_copper = [la for la in b.get_enabled_layers() if not BoardLayer.Name(la).endswith("_Cu")]
        b.set_enabled_layers(b.get_copper_layer_count(), non_copper + [BoardLayer.BL_Cmts_User])
        b.save_as("/work/cmts.kicad_pcb")  # a path inside the container: the board dir is mounted at /work
        out = board.with_name("cmts.kicad_pcb")
    return out


def main() -> None:
    if os.environ.get("EMSOLVER_KICAD_RIG") != "1":
        sys.exit("set EMSOLVER_KICAD_RIG=1 to confirm you want to start the Docker rig")
    rig = _load_rig()
    rig.DEFAULT_IMAGE_USED = os.environ.get("KICAD_IMAGE") or rig.DEFAULT_IMAGE
    with tempfile.TemporaryDirectory(prefix="copperem-boards-") as t:
        work = Path(t) / "up"
        work.mkdir()
        up = upgrade(rig, work)
        OUT.mkdir(exist_ok=True)
        shutil.copyfile(up, OUT / "demo.kicad_pcb")
        shutil.copyfile(SRC / "demo.project.toml", OUT / "demo.project.toml")
        cmts_dir = Path(t) / "cmts"
        cmts_dir.mkdir()
        shutil.copyfile(up, cmts_dir / "demo.kicad_pcb")
        saved = with_comments_layer(rig, cmts_dir / "demo.kicad_pcb")
        CMTS.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(saved, CMTS)
    print("wrote", OUT / "demo.kicad_pcb", CMTS)


if __name__ == "__main__":
    main()
