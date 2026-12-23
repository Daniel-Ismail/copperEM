#!/usr/bin/env bash
# Build the openEMS executable (FDTD solver) for CopperEM's optional full-wave check.
#
#   tools/openems/build.sh [--deps] [--jobs N]
#
# Clones the openEMS-Project superproject at a pinned commit, initialises only the three submodules the solver
# needs (fparser, CSXCAD, openEMS), builds without the GUI, Python bindings or MATLAB/Octave interface, and installs
# to tools/openems/dist (git-ignored). openEMS (GPLv3) is only ever run as a separate program by CopperEM.
#
#   --deps   first run `sudo apt-get install` for the packages below (Debian/Ubuntu); nothing else touches the system
#   --jobs   parallel compile jobs (default: all cores)
# Re-running is safe: a finished build (dist/bin/openEMS that starts) is left alone; FORCE=1 rebuilds.
set -euo pipefail

# openEMS-Project v0.37.0
PIN=974294ba7d812ef5a46a4760593057aee7ce6866
REPO=https://github.com/thliebig/openEMS-Project.git
APT_PACKAGES="build-essential git cmake g++ libtinyxml-dev libhdf5-dev libvtk9-dev libcgal-dev libboost-all-dev"

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
dist="$here/dist"
work="$here/work"
jobs="$(nproc 2>/dev/null || echo 2)"

while [ $# -gt 0 ]; do
  case "$1" in
    --deps) deps=1 ;;
    --jobs) shift; jobs="$1" ;;
    -h|--help) sed -n '2,13p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

if [ "${deps:-0}" = 1 ]; then
  sudo=""
  [ "$(id -u)" = 0 ] || sudo=sudo
  $sudo apt-get update
  # shellcheck disable=SC2086
  $sudo apt-get install -y --no-install-recommends $APT_PACKAGES
fi

if [ -z "${FORCE:-}" ] && [ -x "$dist/bin/openEMS" ] && [ "$(cat "$dist/.pin" 2>/dev/null)" = "$PIN" ]; then
  echo "openEMS $PIN already built in $dist"
  exit 0
fi

mkdir -p "$work"
src="$work/openEMS-Project"
if [ ! -d "$src/.git" ]; then
  git clone --quiet "$REPO" "$src"
fi
git -C "$src" fetch --quiet origin "$PIN" 2>/dev/null || git -C "$src" fetch --quiet --tags origin
git -C "$src" checkout --quiet --force "$PIN"
git -C "$src" submodule update --init --quiet -- fparser CSXCAD openEMS

rm -rf "$work/build" "$dist"
mkdir -p "$work/build" "$dist"
cd "$work/build"
cmake "$src" -DBUILD_APPCSXCAD=NO -DCMAKE_INSTALL_PREFIX="$dist"
make -j"$jobs"
echo "$PIN" > "$dist/.pin"
echo "installed: $dist/bin/openEMS"
