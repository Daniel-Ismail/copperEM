#!/usr/bin/env bash
# Puts the engine back into the AppImage the way it was built.
#
#   tools/release/repack_appimage.sh <engine folder> <openEMS folder> <CopperEM.AppDir> <CopperEM_*.AppImage>
#
# linuxdeploy, which Tauri runs, treats every library in the AppDir as its own: it strips the engine's libraries, rewrites their
# rpath and copies GEOS and OpenBLAS to usr/lib, where the engine then loads them. So the shipped files would not be the tested
# ones, and a user who replaces GEOS in the engine folder (the LGPL's condition, see THIRD_PARTY_NOTICES) would change nothing.
# This restores the folder, and openEMS's with it, removes those copies and packs the AppDir again with the tool Tauri used.
set -euo pipefail
engine=$(realpath "$1"); openems=$(realpath "$2"); appdir=$(realpath "$3"); image=$(realpath "$4")
tool=${APPIMAGE_PLUGIN:-$(find "$HOME/.cache/tauri" -name 'linuxdeploy-plugin-appimage*' -type f | head -n 1)}
[ -x "$tool" ] || { echo "repack_appimage: the AppImage plugin is not in ~/.cache/tauri" >&2; exit 1; }
[ -x "$appdir/usr/lib/CopperEM/engine/emsolver" ] || { echo "repack_appimage: no engine in $appdir" >&2; exit 1; }

rm -r "$appdir/usr/lib/CopperEM/engine"
cp -r "$engine" "$appdir/usr/lib/CopperEM/engine"
rm -r "$appdir/usr/lib/CopperEM/openems"
cp -r "$openems" "$appdir/usr/lib/CopperEM/openems"
find "$engine" -path '*.libs/*' -type f -printf '%f\n' | while IFS= read -r lib; do rm -f "$appdir/usr/lib/$lib"; done

work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
(cd "$work" && ARCH=x86_64 LDAI_OUTPUT="$work/out.AppImage" OUTPUT="$work/out.AppImage" "$tool" --appdir "$appdir" > "$work/log" 2>&1) || { cat "$work/log" >&2; exit 1; }
[ -s "$work/out.AppImage" ] || { cat "$work/log" >&2; echo "repack_appimage: no output" >&2; exit 1; }
mv "$work/out.AppImage" "$image"
chmod 755 "$image"

# Check what was packed, not what was meant to be.
(cd "$work" && "$image" --appimage-extract 'usr/lib/CopperEM/engine' > /dev/null && "$image" --appimage-extract 'usr/lib/CopperEM/openems' > /dev/null)
diff -r "$engine" "$work/squashfs-root/usr/lib/CopperEM/engine"
diff -r "$openems" "$work/squashfs-root/usr/lib/CopperEM/openems"
echo "repack_appimage: the engine and openEMS in $(basename "$image") are byte for byte the ones that were built"
