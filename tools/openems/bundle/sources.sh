#!/usr/bin/env bash
# Downloads the source code of the openEMS that ships with CopperEM: openEMS and everything linked into it.
#
#   tools/openems/bundle/sources.sh <folder>
#
# build.sh compiles exactly these archives, and every release has them attached (openEMS is GPL-3.0: whoever offers the
# program must offer the complete source from the same place). Each is pinned: a commit, or the SHA-256 of a release file.
# Downloads that are already there and match are kept.
set -euo pipefail
mkdir -p "$1"; out=$(realpath "$1")
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

# name, version, repository, commit
commits="
openEMS   0.37.0  https://github.com/thliebig/openEMS.git  305df56aa7df4d2f18c687083f484a96f9a22610
CSXCAD    0.7.0   https://github.com/thliebig/CSXCAD.git   c46e3206f20027b0b4605c797d07bddab76de942
fparser   4.5.1   https://github.com/thliebig/fparser.git  4b9c845b449b520c4b8c5f23c74cd04820084f81
VTK       9.3.1   https://github.com/Kitware/VTK.git       4f02ae83179c6a1542ac3c335c73dea976578c63
hdf5      1.14.6  https://github.com/HDFGroup/hdf5.git     7bf340440909d468dbb3cf41f0ea0d87f5050cea
CGAL      5.6.2   https://github.com/CGAL/cgal.git         6065757250ce59d3ac86a92c3412266aabb6fbd7
"
# file, SHA-256, addresses to try in this order
files="
boost_1_83_0.tar.bz2 6478edfe2f3305127cffe8caf73ea0176c53769f4bf1585be237eb30798c3b8e https://archives.boost.io/release/1.83.0/source/boost_1_83_0.tar.bz2 https://sourceforge.net/projects/boost/files/boost/1.83.0/boost_1_83_0.tar.bz2/download
tinyxml_2_6_2.tar.gz 15bdfdcec58a7da30adc87ac2b078e4417dbe5392f3afb719f9ba6d062645593 https://sourceforge.net/projects/tinyxml/files/tinyxml/2.6.2/tinyxml_2_6_2.tar.gz/download
"

work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
while read -r name version repo commit; do
  [ -n "$name" ] || continue
  file=$out/$name-$version.tar.gz
  [ "$(cat "$file.commit" 2>/dev/null)" = "$commit" ] && [ -s "$file" ] && continue
  git init -q "$work/$name"
  # git checks what it receives against the commit's hash, so the commit pins every byte
  git -C "$work/$name" fetch -q --depth 1 "$repo" "$commit"
  git -C "$work/$name" archive --format=tar --prefix="$name-$version/" "$commit" | gzip -n > "$file"
  echo "$commit" > "$file.commit"
  rm -rf "${work:?}/$name"
  echo "sources: $(basename "$file") ($commit)"
done <<< "$commits"

while read -r file sha urls; do
  [ -n "$file" ] || continue
  good() { echo "$sha  $out/$file" | sha256sum --check --status 2>/dev/null; }
  for url in $urls; do
    good && break
    curl -fsSL --retry 3 --connect-timeout 30 -o "$out/$file" "$url" || echo "sources: no answer from $url" >&2
  done
  good || { echo "sources: $file does not match its pinned sha256" >&2; exit 1; }
  echo "sources: $file"
done <<< "$files"

cp "$here/sources.sh" "$here/build.sh" "$here/static.patch" "$here/utf8.manifest" "$here/SOURCES.txt" "$out/"
