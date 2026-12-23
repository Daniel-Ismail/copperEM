#!/usr/bin/env bash
# The source packages of the Ubuntu libraries inside the AppImage, as one tar: attached to every release (GTK, WebKitGTK,
# GLib and others are LGPL, whose section 4 asks for the source from the same place as the binary).
#
#   tools/release/appimage_sources.sh <CopperEM.AppDir> <CopperEM_*.AppImage> <out.tar>
#
# The AppImage itself starts with a small program, the AppImage runtime, that has libfuse (LGPL too) linked in: its source is
# added at the commit the program names, with the libfuse release and patch that its build script uses.
#
# Run it on the system that built the AppImage: it asks dpkg which package each library came from, and downloads the source
# of exactly the installed version. Needs dpkg-dev and `deb-src` lines in the apt sources.
set -euo pipefail
appdir=$(realpath "$1"); image=$(realpath "$2"); out=$(realpath -m "$3")
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
mkdir "$work/sources"

# Everything in the AppDir that is an ELF file, except our own binaries and the engine (py_notices.py covers those).
cd "$appdir"
find . -type f -not -path './usr/lib/CopperEM/*' -not -path './usr/bin/*' -not -name 'AppRun*' -print0 | while IFS= read -r -d '' f; do
  if [ "$(head -c 4 "$f" | tail -c 3 | tr -d '\0')" = ELF ]; then basename "$f"; fi
done | sort -u > "$work/libs"

while IFS= read -r lib; do
  # linuxdeploy copies a library under its soname, which is a symlink of the package or its real file name
  pkg=$(dpkg -S "*/$lib" 2>/dev/null | grep -v '^diversion' | head -n 1 | cut -d: -f1 || true)
  if [ -z "$pkg" ]; then echo "appimage_sources: no package owns $lib" >&2; echo "$lib" >> "$work/unknown"; continue; fi
  # shellcheck disable=SC2016
  dpkg-query -W -f='${source:Package}=${source:Version}\n' "$pkg" | head -n 1
done < "$work/libs" | sort -u > "$work/sources/PACKAGES.txt"
[ ! -e "$work/unknown" ] || exit 1
[ -s "$work/sources/PACKAGES.txt" ] || { echo "appimage_sources: no libraries found in $appdir" >&2; exit 1; }

cd "$work/sources"
echo "$(wc -l < "$work/libs") libraries from $(wc -l < PACKAGES.txt) source packages"
xargs -a PACKAGES.txt apt-get source -qq --download-only
# a source package is a .dsc and the files it names; all of them must be there
[ "$(find . -name '*.dsc' | wc -l)" = "$(wc -l < PACKAGES.txt)" ] || { echo "appimage_sources: a source package is missing" >&2; exit 1; }

commit=$(head -c "$("$image" --appimage-offset)" "$image" | grep -aoE 'AppImage/type2-runtime/commit/[0-9a-f]+' | head -n 1 | sed 's#.*/##')
[ -n "$commit" ] || { echo "appimage_sources: the AppImage runtime names no commit" >&2; exit 1; }
git clone --quiet https://github.com/AppImage/type2-runtime "$work/runtime"
git -C "$work/runtime" archive --prefix=type2-runtime/ -o "$work/sources/appimage-type2-runtime-$commit.tar.gz" "$commit"
fuse=$(git -C "$work/runtime" show "$commit:scripts/common/install-dependencies.sh" | grep -oE 'https://github.com/libfuse/libfuse/releases/download/[^ "]+\.tar\.[a-z]+' | head -n 1)
[ -n "$fuse" ] || { echo "appimage_sources: cannot tell the runtime's libfuse version" >&2; exit 1; }
curl -fsSLO --retry 3 "$fuse"
echo "AppImage runtime $commit with $(basename "$fuse")"

tar cf "$out" -C "$work" sources
ls -l "$out"
