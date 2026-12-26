#!/usr/bin/env bash
# Installs a Linux installer on a clean system and starts it: the engine's self-test, then the app on a virtual display,
# which must start its engine and keep both running. Run as root in a throwaway container (it installs packages).
#
#   tools/release/smoke_linux.sh <CopperEM_*.deb | CopperEM_*.AppImage>
set -euo pipefail
file=$(realpath "$1")
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends xvfb xauth procps dbus > /dev/null

case "$file" in
  *.deb)
    apt-get install -y -qq --no-install-recommends "$file" > /dev/null
    app=(/usr/bin/em-solver-app); engine=/usr/lib/CopperEM/engine/emsolver ;;
  *.AppImage)
    # Unpacked: containers have no FUSE. The system libraries an AppImage leaves to the desktop come from apt.
    # Ubuntu 24.04 renamed libasound2 to libasound2t64 and leaves the old name without a candidate.
    alsa=libasound2; if apt-cache show libasound2t64 > /dev/null 2>&1; then alsa=libasound2t64; fi
    apt-get install -y -qq --no-install-recommends libgl1 libegl1 libgles2 libgbm1 libfontconfig1 libfribidi0 libharfbuzz0b libgpg-error0 "$alsa" > /dev/null
    cd "$(mktemp -d)"; cp "$file" app.AppImage; chmod +x app.AppImage; ./app.AppImage --appimage-extract > /dev/null
    app=("$PWD/squashfs-root/AppRun"); engine=$PWD/squashfs-root/usr/lib/CopperEM/engine/emsolver ;;
  *) echo "not an installer: $file" >&2; exit 2 ;;
esac

for f in LICENSE.txt THIRD_PARTY_NOTICES.txt openems/COPYING.txt openems/README.txt; do
  [ -s "$(dirname "$engine")/../$f" ] || { echo "smoke: $f was not installed" >&2; exit 1; }
done
selftest=$("$engine" selftest) || { echo "$selftest"; echo "smoke: the engine self-test failed" >&2; exit 1; }
echo "$selftest"
echo "smoke: engine self-test passed"
# The self-test runs a small field simulation with the openEMS that was installed with CopperEM, and leaves it out if there is none.
[[ $selftest == *'"openems": {"ok": true}'* ]] || { echo "smoke: the engine did not find the openEMS installed with it" >&2; exit 1; }
echo "smoke: the built-in openEMS ran a simulation"

log=$(mktemp)
export WEBKIT_DISABLE_COMPOSITING_MODE=1 LIBGL_ALWAYS_SOFTWARE=1 NO_AT_BRIDGE=1
# WebKitGTK's sandbox needs user namespaces, which a container does not give
export WEBKIT_DISABLE_SANDBOX_THIS_IS_DANGEROUS=1
dbus-run-session -- xvfb-run -a -s "-screen 0 1600x960x24" "${app[@]}" > "$log" 2>&1 &
runner=$!
running() { pgrep -f "$engine serve" > /dev/null; }
for _ in $(seq 60); do running && break; kill -0 $runner 2>/dev/null || break; sleep 1; done
running || { echo "smoke: the app did not start its engine" >&2; cat "$log" >&2; exit 1; }
sleep 10  # a crash after the start shows here
running && kill -0 $runner || { echo "smoke: the app or its engine ended within 10 s" >&2; cat "$log" >&2; exit 1; }
echo "smoke: the app runs with its engine"
pkill -x em-solver-app || pkill -f em-solver-app || true
for _ in $(seq 20); do running || break; sleep 1; done
! running || { echo "smoke: the engine outlived the app" >&2; exit 1; }
echo "smoke: the engine ended with the app"
