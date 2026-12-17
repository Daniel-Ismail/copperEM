"""KiCad -> launcher on real KiCad 10.0.9: the "Open in CopperEM" toolbar button runs the installed add-on's launcher, which
hands KiCad's socket and token to the app through a private file. (Task 9's tests prove launcher -> app.)

`test_toolbar_button_runs_the_launcher` needs the rig (marker `kicad`, EMSOLVER_KICAD_RIG=1). The add-on folder is written
as the app writes it (app/src-tauri/src/kicad.rs `write_folder`: `dev.copperem.kicad` in KiCad's user plugins folder, with
the icons, the launcher, launch.json and plugin.json) before KiCad starts, which is what an install plus a KiCad restart
gives. launch.json's `app` is a POSIX sh stub in a mounted folder that records how it was started. The button is found by
matching the icon's pixels in a screenshot (tools/kicad-rig/screen.py), never by fixed coordinates, and pressed with xdotool.

The other tests need no KiCad: the PNG reader, the icon matcher on synthetic screens, screen capture and pointer moves on a
private Xvfb, and the stub started by the real launcher binary (skipped when it is not built).

KiCad's token is never printed: the tests reduce a hand-off file to a summary that holds the token's length only.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import secrets
import shutil
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[2]
PLUGIN_SRC = ROOT / "app" / "kicad-plugin"
ICONS = ["light-24.png", "light-48.png", "dark-24.png", "dark-48.png"]  # kicad.rs ICONS
LAUNCHER_CRATE = ROOT / "app" / "kicad-launcher"
SOCKET = "ipc:///tmp/kicad/api.sock"  # KiCad's API socket inside the rig's container
HANDOFF_DIR_IN_KICAD = "/tmp/copperem-handoff"
STUB_DIR_IN_KICAD = "/copperem-stub"
HANDOFF_NAME = re.compile(r"kicad-\d+-\d+\.json")
ERROR_TITLE = re.compile(r"(?i)error|warning|fail|problem|cannot|unable")

STUB = r"""#!/bin/sh
# Stand-in for CopperEM (engine/tests/test_plugin_contract.py): records how the KiCad launcher started it, in
# <this folder>/out: handoff.json (a copy of the hand-off file, owner-only: it holds KiCad's token), env.txt (whether
# KiCad's variables reached this process) and argv.txt (one argument per line, written last: its presence means done).
# It prints nothing and leaves the hand-off file where it is (the app reads it and deletes it).
out="${0%/*}/out"
umask 077
if [ "$1" = "--kicad-handoff" ] && [ -f "$2" ]; then
  cat "$2" > "$out/handoff.json.tmp" && mv "$out/handoff.json.tmp" "$out/handoff.json"
fi
umask 022
{
  if [ -n "${KICAD_API_TOKEN+x}" ]; then echo "KICAD_API_TOKEN=present"; else echo "KICAD_API_TOKEN=absent"; fi
  if [ -n "${KICAD_API_SOCKET+x}" ]; then echo "KICAD_API_SOCKET=present"; else echo "KICAD_API_SOCKET=absent"; fi
} > "$out/env.txt"
: > "$out/argv.tmp"
for a in "$@"; do printf '%s\n' "$a" >> "$out/argv.tmp"; done
mv "$out/argv.tmp" "$out/argv.txt"
"""


def _load(name: str, path: Path):
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, path)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[name] = mod  # dataclasses need the module registered
        spec.loader.exec_module(mod)
    return sys.modules[name]


screen = _load("kicad_rig_screen", ROOT / "tools" / "kicad-rig" / "screen.py")


def _rig():
    return _load("kicad_rig_mod", ROOT / "tools" / "kicad-rig" / "rig.py")  # the module conftest loads


# ---- the add-on, the stub and the hand-off --------------------------------------------------------------------------------


def launcher_builds() -> list[Path]:
    """Launcher binaries to test: EMSOLVER_KICAD_LAUNCHER, else the static musl build and the host build, where built."""
    if os.environ.get("EMSOLVER_KICAD_LAUNCHER"):
        return [Path(os.environ["EMSOLVER_KICAD_LAUNCHER"])]
    target = LAUNCHER_CRATE / "target"
    found = [target / "x86_64-unknown-linux-musl" / "release" / "copperem-kicad", target / "release" / "copperem-kicad"]
    return [p for p in found if p.is_file()]


def write_stub(folder: Path) -> Path:
    """`folder/copperem` (the stub, 0755) and `folder/out` (world-writable: KiCad's container user writes there)."""
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o777)
    stub = folder / "copperem"
    stub.write_bytes(STUB.encode())
    stub.chmod(0o755)
    (folder / "out").mkdir(exist_ok=True)
    (folder / "out").chmod(0o777)
    return stub


def install_addon(plugins_dir: Path, launcher: Path, app: str, handoff_dir: str) -> Path:
    """The add-on folder as kicad.rs `write_folder` writes it on Linux: icons/, the launcher (0755), launch.json, then
    plugin.json (the shipped file, which a Rust test holds equal to kicad.rs `plugin_json`). Readable by any user."""
    target = plugins_dir / "dev.copperem.kicad"
    (target / "icons").mkdir(parents=True)
    for icon in ICONS:
        shutil.copyfile(PLUGIN_SRC / "icons" / icon, target / "icons" / icon)
        (target / "icons" / icon).chmod(0o644)
    shutil.copyfile(launcher, target / "copperem-kicad")
    (target / "copperem-kicad").chmod(0o755)
    (target / "launch.json").write_text(json.dumps({"app": app, "handoff_dir": handoff_dir}, indent=2) + "\n", encoding="utf-8")
    shutil.copyfile(PLUGIN_SRC / "plugin.json", target / "plugin.json")
    for f in ("launch.json", "plugin.json"):
        (target / f).chmod(0o644)
    for d in (target, target / "icons"):
        d.chmod(0o755)
    return target


def read_recording(out: Path, timeout: float) -> dict | None:
    """The stub's argv and env lines once argv.txt exists (within `timeout` s), else None."""
    deadline = time.monotonic() + timeout
    while not (out / "argv.txt").exists():
        if time.monotonic() > deadline:
            return None
        time.sleep(0.2)
    env = dict(line.split("=", 1) for line in (out / "env.txt").read_text().splitlines())
    return {"argv": (out / "argv.txt").read_text().splitlines(), "env": env}


def handoff_summary(text: str) -> dict:
    """A hand-off file's fields with the token replaced by its length. Never raises with the file's text."""
    try:
        doc = json.loads(text)
    except ValueError:
        raise AssertionError("the hand-off file is not JSON") from None
    if not isinstance(doc, dict):
        raise AssertionError("the hand-off file is not a JSON object")
    token = doc.pop("token", None)
    summary = {"keys": sorted([*doc, "token"] if token is not None else doc), "socket": doc.get("socket"),
               "written_at_ms": doc.get("written_at_ms"), "token_len": len(token) if isinstance(token, str) else None}
    del token
    return summary


def token_is(text: str, expected: str) -> bool:
    """Whether the hand-off file holds `expected` as its token (compared here, so no assertion shows either)."""
    try:
        return json.loads(text).get("token") == expected
    except ValueError:
        return False


def token_accepted(socket: str, text: str) -> str:
    """'ok' when KiCad answers a client that sends the hand-off file's token, else the error's type name (never its text)."""
    from kipy import KiCad

    try:
        kc = KiCad(socket_path=socket, kicad_token=json.loads(text)["token"], timeout_ms=10000)
        kc.get_version()
        return "ok"
    except Exception as e:  # noqa: BLE001  the type is the report: a message could quote the request
        return type(e).__name__


def _mode(p: Path) -> int:
    return p.stat().st_mode & 0o777


# ---- no KiCad: the PNG reader ---------------------------------------------------------------------------------------------


def _png(rgba: np.ndarray, filters: list[int]) -> bytes:
    """An RGBA PNG whose rows use the given filter types in turn (to test every filter the reader undoes)."""
    h, w, _ = rgba.shape
    bpp, stride = 4, w * 4
    prev = np.zeros(stride, np.int32)
    raw = bytearray()
    for y in range(h):
        cur = rgba[y].reshape(-1).astype(np.int32)
        f = filters[y % len(filters)]
        left = np.concatenate([np.zeros(bpp, np.int32), cur[:-bpp]])
        ul = np.concatenate([np.zeros(bpp, np.int32), prev[:-bpp]])
        if f == 0:
            pred = np.zeros(stride, np.int32)
        elif f == 1:
            pred = left
        elif f == 2:
            pred = prev
        elif f == 3:
            pred = (left + prev) // 2
        else:
            p = left + prev - ul
            pa, pb, pc = abs(p - left), abs(p - prev), abs(p - ul)
            pred = np.where((pa <= pb) & (pa <= pc), left, np.where(pb <= pc, prev, ul))
        raw += bytes([f]) + ((cur - pred) & 0xFF).astype(np.uint8).tobytes()
        prev = cur

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw))) + chunk(b"IEND", b""))


def _imagemagick_convert() -> str | None:
    """`convert` when it is ImageMagick's. Never on Windows: `convert` there is the FAT-to-NTFS tool in System32."""
    if sys.platform == "win32":
        return None
    path = shutil.which("convert")
    if not path:
        return None
    try:
        out = subprocess.run([path, "-version"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return path if "ImageMagick" in out else None


def test_convert_is_never_run_on_windows_or_unless_imagemagick(monkeypatch):
    calls = []

    def fake_run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "Microsoft FAT to NTFS converter\n", "")

    monkeypatch.setattr(shutil, "which", lambda name: r"C:\Windows\System32\convert.exe")
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(sys, "platform", "win32")
    assert _imagemagick_convert() is None and calls == []  # the FAT-to-NTFS tool is not even started
    monkeypatch.setattr(sys, "platform", "linux")
    assert _imagemagick_convert() is None and len(calls) == 1  # some other `convert`: asked, then skipped
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "Version: ImageMagick 6.9\n", ""))
    assert _imagemagick_convert() == r"C:\Windows\System32\convert.exe"


def test_png_reader_undoes_every_filter():
    rng = np.random.default_rng(7)
    img = rng.integers(0, 256, (13, 11, 4), dtype=np.uint8)
    for filters in ([0], [1], [2], [3], [4], [0, 1, 2, 3, 4]):
        assert np.array_equal(screen.read_png(_png(img, filters)), img), filters


def test_png_reader_reads_the_shipped_icons():
    for icon in ICONS:
        px = screen.read_png(PLUGIN_SRC / "icons" / icon)
        size = int(icon.split("-")[1].split(".")[0])
        assert px.shape == (size, size, 4) and px.dtype == np.uint8
        assert (px[..., 3] == 0).any() and (px[..., 3] >= screen.OPAQUE).sum() >= 16  # a mark on a transparent ground
    if _imagemagick_convert():  # ImageMagick decodes them the same way
        for icon in ICONS:
            ref = subprocess.run(["convert", str(PLUGIN_SRC / "icons" / icon), "-depth", "8", "rgba:-"],
                                 capture_output=True, check=True).stdout
            px = screen.read_png(PLUGIN_SRC / "icons" / icon)
            assert np.array_equal(px, np.frombuffer(ref, np.uint8).reshape(px.shape)), icon


def test_pnm_reader():
    img = np.arange(2 * 3 * 3, dtype=np.uint8).reshape(2, 3, 3)
    assert np.array_equal(screen.read_pnm(b"P6\n# by test\n3 2\n255\n" + img.tobytes()), img)
    with pytest.raises(ValueError):
        screen.read_pnm(b"P3\n3 2\n255\n")


# ---- no KiCad: the icon matcher on synthetic screens ----------------------------------------------------------------------


def _icons() -> dict[str, np.ndarray]:
    return {Path(i).stem: screen.read_png(PLUGIN_SRC / "icons" / i) for i in ICONS}


def _toolbar(bg=(246, 245, 244), seed=1) -> np.ndarray:
    """A 1600 x 1000 screen like KiCad's: a toolbar row of other 24 px icons, a canvas, and decoys in the icon's own copper
    colour (a solid block, a ring) that must not be taken for it."""
    rng = np.random.default_rng(seed)
    s = np.zeros((1000, 1600, 3), np.uint8)
    s[:] = bg
    s[100:660, 340:1000] = (0, 16, 32)  # the board canvas
    for x in range(10, 1180, 32):  # other toolbar icons: random colours in 24 x 24 cells with transparent corners
        icon = np.zeros((24, 24, 4), np.uint8)
        icon[..., :3] = rng.integers(0, 256, 3)
        yy, xx = np.mgrid[:24, :24]
        icon[..., 3] = np.where((yy - 11.5) ** 2 + (xx - 11.5) ** 2 < rng.integers(40, 140), 255, 0)
        screen.composite(s, icon, x, 32)
    copper = _icons()["light-24"][..., :3][_icons()["light-24"][..., 3] == 255][0]
    s[700:740, 100:140] = copper  # a solid block of the icon's colour
    yy, xx = np.mgrid[:30, :30]
    ring = (np.abs(np.hypot(yy - 14.5, xx - 14.5) - 11) < 2)
    s[700:730, 200:230][ring] = copper  # a full ring: like the "C" but closed
    return s


def test_matcher_finds_the_toolbar_button():
    icons = _icons()
    s = _toolbar()
    screen.composite(s, icons["light-24"], 1213, 32)
    t = time.monotonic()
    m = screen.find_icon(s, icons)
    took = time.monotonic() - t
    assert m is not None and (m.template, m.centre) == ("light-24", (1225, 44))
    assert m.error < 1.0
    assert took < 20.0  # four templates on a 1600 x 1000 screen


def test_matcher_finds_the_button_hovered_and_anywhere():
    icons = _icons()
    for seed, (x, y) in enumerate([(5, 3), (1571, 970), (777, 411)]):
        s = _toolbar(seed=seed)
        s[y - 3:y + 27, x - 3:x + 27] = (204, 224, 247)  # the hover highlight behind the button
        s[y - 3, x - 3:x + 27] = (53, 132, 228)
        screen.composite(s, icons["light-24"], x, y)
        m = screen.find_icon(s, icons)
        assert m is not None and (m.template, m.x, m.y) == ("light-24", x, y), seed


def test_matcher_finds_the_dark_and_the_large_icon():
    icons = _icons()
    s = _toolbar(bg=(46, 52, 54))
    screen.composite(s, icons["dark-24"], 1300, 30)
    m = screen.find_icon(s, icons)
    assert m is not None and (m.template, m.x, m.y) == ("dark-24", 1300, 30)
    s = _toolbar()
    screen.composite(s, icons["light-48"], 1400, 20)
    m = screen.find_icon(s, icons)
    assert m is not None and (m.template, m.x, m.y) == ("light-48", 1400, 20)


def test_matcher_finds_nothing_when_the_button_is_absent():
    s = _toolbar()
    assert screen.find_icon(s, _icons()) is None  # decoys in the copper colour do not match
    s[:] = _icons()["light-24"][..., :3][_icons()["light-24"][..., 3] == 255][0]
    assert screen.find_icon(s, _icons()) is None  # nor does a screen of nothing but that colour


# ---- no KiCad: capture and pointer on a private X server ------------------------------------------------------------------


def _ppm(img: np.ndarray) -> bytes:
    h, w, _ = img.shape
    return f"P6\n{w} {h}\n255\n".encode() + img.tobytes()


def test_capture_and_pointer_on_a_real_x_screen(tmp_path):
    """The rig's path without KiCad: an X screen shows the icon (as the root window's picture), `capture` reads the screen,
    the matcher finds the icon and xdotool puts the pointer on its centre."""
    tools = ["Xvfb", "import", "display", "xdotool"]
    if missing := [t for t in tools if not shutil.which(t)]:
        pytest.skip(f"needs {', '.join(missing)}")
    rig = _rig()
    n = rig._free_display()
    # -noreset: with no client connected (KiCad keeps one open on the rig's screen) the server would reset after every
    # xdotool call and put the pointer back in the middle
    xvfb = subprocess.Popen(["Xvfb", f":{n}", "-screen", "0", "1600x1000x24", "-nolisten", "tcp", "-noreset"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    display = f":{n}"
    env = {**os.environ, "DISPLAY": display}
    try:
        deadline = time.monotonic() + 15
        while not Path(f"/tmp/.X11-unix/X{n}").exists():
            assert xvfb.poll() is None and time.monotonic() < deadline, "Xvfb did not start"
            time.sleep(0.1)
        icons = _icons()
        s = _toolbar()
        screen.composite(s, icons["light-24"], 1261, 37)
        (tmp_path / "screen.ppm").write_bytes(_ppm(s))
        # `display -window root` paints the root window and exits 1 even so: the capture below is the check
        subprocess.run(["display", "-window", "root", str(tmp_path / "screen.ppm")], env=env, check=False, timeout=60,
                       capture_output=True)
        shot = screen.capture(display)
        assert shot.shape == (1000, 1600, 3)
        m = screen.find_icon(shot, icons)
        assert m is not None and (m.template, m.centre) == ("light-24", (1273, 49))
        subprocess.run(["xdotool", "mousemove", "--sync", str(m.centre[0]), str(m.centre[1])], env=env, check=True,
                       timeout=30)
        where = subprocess.run(["xdotool", "getmouselocation", "--shell"], env=env, check=True, timeout=30,
                               capture_output=True, text=True).stdout
        assert re.search(r"^X=1273$", where, re.M) and re.search(r"^Y=49$", where, re.M), where
        assert screen.window_titles(display) == {}  # nothing named on a bare screen
    finally:
        xvfb.terminate()
        xvfb.wait(10)


# ---- no KiCad: the stub, started by the real launcher ---------------------------------------------------------------------


@pytest.mark.parametrize("launcher", launcher_builds() or [None], ids=lambda p: ("musl" if "musl" in str(p) else "host") if p else "none")
def test_launcher_starts_the_stub_with_a_private_handoff(tmp_path, launcher):
    """What the rig test relies on, on this machine: KiCad's environment in, the stub out with `--kicad-handoff <file>`,
    the file private and left for the app, KiCad's variables not passed on, and the stub's copy of the file intact."""
    if launcher is None:
        pytest.skip("the launcher is not built (cargo build --release --manifest-path app/kicad-launcher/Cargo.toml)")
    stub = write_stub(tmp_path / "stub")
    handoff = tmp_path / "handoff"
    target = install_addon(tmp_path / "plugins", launcher, app=str(stub), handoff_dir=str(handoff))
    token = secrets.token_hex(18)  # a stand-in for KiCad's token
    env = {**os.environ, "KICAD_API_SOCKET": SOCKET, "KICAD_API_TOKEN": token}
    r = subprocess.run([str(target / "copperem-kicad")], cwd=target, env=env, capture_output=True, text=True, timeout=30)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    rec = read_recording(stub.parent / "out", timeout=10)
    assert rec is not None, "the stub did not run"
    assert len(rec["argv"]) == 2 and rec["argv"][0] == "--kicad-handoff"
    file = Path(rec["argv"][1])
    assert file.parent == handoff and HANDOFF_NAME.fullmatch(file.name)
    assert rec["env"] == {"KICAD_API_TOKEN": "absent", "KICAD_API_SOCKET": "absent"}
    assert file.is_file() and _mode(file) == 0o600 and _mode(handoff) == 0o700  # left for the app, which deletes it
    copy = stub.parent / "out" / "handoff.json"
    assert _mode(copy) == 0o600
    s = handoff_summary(copy.read_text())
    assert s["keys"] == ["socket", "token", "written_at_ms"] and s["socket"] == SOCKET
    same = token_is(copy.read_text(), token)  # outside the assert: pytest would show the call's arguments
    assert s["token_len"] == len(token) and same
    assert abs(time.time() * 1000 - s["written_at_ms"]) < 60_000


def test_handoff_summary_never_holds_the_token():
    secret = "0f3c-not-shown"
    s = handoff_summary(json.dumps({"socket": SOCKET, "token": secret, "written_at_ms": 1}))
    assert s == {"keys": ["socket", "token", "written_at_ms"], "socket": SOCKET, "written_at_ms": 1, "token_len": len(secret)}
    with pytest.raises(AssertionError) as e:
        handoff_summary('{"token": "' + secret + '"')
    assert secret not in str(e.value)


# ---- real KiCad -----------------------------------------------------------------------------------------------------------


@pytest.fixture(scope="module")
def plugin_rig(tmp_path_factory, rig_artifacts):
    """KiCad 10.0.9 started with the add-on installed in its user plugins folder; launch.json's app is the stub."""
    builds = launcher_builds()
    if not builds:
        pytest.fail("no launcher binary: build it (cargo build --release --target x86_64-unknown-linux-musl "
                    "--manifest-path app/kicad-launcher/Cargo.toml) or set EMSOLVER_KICAD_LAUNCHER")
    work = tmp_path_factory.mktemp("pluginboard")
    board = work / "demo.kicad_pcb"
    board.write_bytes((ROOT / "examples" / "demo-kicad10" / "demo.kicad_pcb").read_bytes())
    stub_dir = tmp_path_factory.mktemp("stub")
    write_stub(stub_dir)
    rig = _rig().KicadRig(board, documents=True, mounts=((stub_dir, STUB_DIR_IN_KICAD),))
    try:
        install_addon(rig.plugins_dir, builds[0], app=f"{STUB_DIR_IN_KICAD}/copperem", handoff_dir=HANDOFF_DIR_IN_KICAD)
    except BaseException:
        rig.stop()
        raise
    with rig:
        yield rig, stub_dir
        rig.dump(rig_artifacts, "plugin-contract")


def _find_button(rig, icons: dict, timeout: float, artifacts: Path) -> object:
    """The button's match on KiCad's screen; KiCad loads add-ons after start-up, so it is looked for until `timeout`."""
    deadline = time.monotonic() + timeout
    while True:
        m = screen.find_icon(screen.capture(rig.display), icons)
        if m is not None:
            return m
        if time.monotonic() > deadline:
            rig.screenshot(artifacts / "plugin-contract-no-button.png")
            pytest.fail(f"no 'Open in CopperEM' button on KiCad's screen after {timeout:.0f} s "
                        f"(windows: {sorted(screen.window_titles(rig.display).values())})")
        time.sleep(1.0)


def _press(rig, m) -> None:
    x, y = (str(v) for v in m.centre)
    rig.xdotool("mousemove", "--sync", x, y)
    time.sleep(0.5)  # the pointer enters the button first, as a hand does
    rig.xdotool("click", "1")
    time.sleep(0.3)
    rig.xdotool("mousemove", "--sync", "5", "990")  # away again: no tooltip over the toolbar for the next look


@pytest.mark.kicad
def test_toolbar_button_runs_the_launcher(plugin_rig, rig_artifacts):
    """The launcher's exit status is not visible from outside KiCad, so exit 0 is shown by what only a successful run
    does: the stub ran (the launcher's last step before `exit(0)` is starting it) and KiCad's output, where the launcher's
    stderr goes, has no `CopperEM launcher:` line (every failing path prints one and exits 2). KiCad shows no error."""
    rig, stub_dir = plugin_rig
    out = stub_dir / "out"
    icons = _icons()
    rig_artifacts.mkdir(parents=True, exist_ok=True)
    m = _find_button(rig, icons, timeout=90, artifacts=rig_artifacts)
    rig.screenshot(rig_artifacts / "plugin-contract-toolbar.png")
    before = screen.window_titles(rig.display)
    rec, presses = None, 0
    while rec is None and presses < 3:  # a press lost to a busy UI is pressed again (the stub only records the last)
        _press(rig, m)
        presses += 1
        rec = read_recording(out, timeout=15)
        if rec is None:
            m = _find_button(rig, icons, timeout=30, artifacts=rig_artifacts)
    time.sleep(2.0)  # an error dialog, if KiCad raised one, is up by now
    rig.screenshot(rig_artifacts / "plugin-contract-after-press.png")
    after = screen.window_titles(rig.display)
    assert rec is not None, f"the stub did not run after {presses} presses on the button at {m.centre} ({m.template})"

    # KiCad -> launcher -> app: two arguments, the hand-off file in launch.json's private folder
    assert len(rec["argv"]) == 2 and rec["argv"][0] == "--kicad-handoff", rec["argv"]
    path = rec["argv"][1]
    assert path.startswith(HANDOFF_DIR_IN_KICAD + "/") and HANDOFF_NAME.fullmatch(path.rsplit("/", 1)[1]), path
    assert rig.exec("stat", "-c", "%a %u", path, HANDOFF_DIR_IN_KICAD).split() == ["600", "1000", "700", "1000"]
    assert rec["env"] == {"KICAD_API_TOKEN": "absent", "KICAD_API_SOCKET": "absent"}  # not passed on to the app

    # the file held KiCad's socket and a token KiCad accepts (read in the container: the copy is the container user's 0600)
    text = rig.exec("cat", f"{STUB_DIR_IN_KICAD}/out/handoff.json")
    s = handoff_summary(text)
    assert s["keys"] == ["socket", "token", "written_at_ms"] and s["socket"] == SOCKET
    assert s["token_len"] is not None and s["token_len"] > 0, "the hand-off file holds no token"
    assert abs(time.time() * 1000 - s["written_at_ms"]) < 120_000
    accepted = token_accepted(rig.socket, text)  # outside the assert: pytest would show the call's arguments
    del text
    assert accepted == "ok", f"KiCad refused the hand-off's token ({accepted})"

    # the launcher exited 0 and KiCad shows no error
    assert "CopperEM launcher:" not in rig.logs()
    new = {wid: t for wid, t in after.items() if wid not in before}
    assert not [t for t in new.values() if ERROR_TITLE.search(t)], f"KiCad opened {sorted(new.values())}"
