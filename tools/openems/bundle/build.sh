#!/usr/bin/env bash
# Builds the openEMS that ships with CopperEM, for Linux or (cross-compiled with MinGW-w64) for Windows.
#
#   build.sh <linux|windows> <folder with the sources (sources.sh)> <output folder>
#
# The result is one program without libraries of its own: everything it needs is linked in, and it asks only for what the
# system has (glibc on Linux, the system DLLs on Windows). So nothing has to be installed, it runs from any folder, and it
# can neither pick up nor disturb the libraries of CopperEM's engine or of an openEMS that is already on the computer.
#
# Packages: build-essential cmake ninja-build patch file; for Windows also g++-mingw-w64-x86-64. No other libraries: what
# this machine has installed must not get into the program.
set -euo pipefail
target=$1; src=$(realpath "$2"); mkdir -p "$3"; out=$(realpath "$3")
work=${WORK:-$(mktemp -d)}; mkdir -p "$work"
prefix=$work/prefix
jobs=$(nproc)

case "$target" in
  linux) exe=openEMS; cross=(); b2=(toolset=gcc target-os=linux threadapi=pthread); CXX=g++; AR=ar; STRIP=strip
    link="-static-libgcc -static-libstdc++" ;;
  windows) exe=openEMS.exe; t=x86_64-w64-mingw32
    # -posix: the variant of MinGW-w64 whose C++ library has std::thread and std::mutex, which VTK uses
    CXX=$t-g++-posix; AR=$t-ar; STRIP=$t-strip; link="-static"
    cat > "$work/toolchain.cmake" <<CMAKE
set(CMAKE_SYSTEM_NAME Windows)
set(CMAKE_SYSTEM_PROCESSOR x86_64)
set(CMAKE_C_COMPILER $t-gcc-posix)
set(CMAKE_CXX_COMPILER $t-g++-posix)
set(CMAKE_RC_COMPILER $t-windres)
set(CMAKE_FIND_ROOT_PATH /usr/$t $prefix)
set(CMAKE_FIND_ROOT_PATH_MODE_PROGRAM NEVER)
set(CMAKE_FIND_ROOT_PATH_MODE_LIBRARY ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_INCLUDE ONLY)
set(CMAKE_FIND_ROOT_PATH_MODE_PACKAGE ONLY)
CMAKE
    cross=("-DCMAKE_TOOLCHAIN_FILE=$work/toolchain.cmake")
    echo "using gcc : mingw : $CXX ;" > "$work/user-config.jam"
    b2=("--user-config=$work/user-config.jam" toolset=gcc-mingw target-os=windows threadapi=win32) ;;
  *) echo "build.sh: linux or windows, not $target" >&2; exit 2 ;;
esac

unpack() { [ -d "$work/$1" ] || { mkdir "$work/$1.part"; tar xf "$src/$2" -C "$work/$1.part" --strip-components=1; mv "$work/$1.part" "$work/$1"; }; }
# CMake goes on after an error, so the end of its output alone may not show the cause
failed() { grep -A 8 -E 'CMake Error|error:' "$work/$1.log" | head -n 60 >&2; echo ... >&2; tail -n 30 "$work/$1.log" >&2; return 1; }
# configure, build and install one CMake project: <source folder in $work> [options]; TARGETS picks what to build
project() {
  local name=$1; shift
  cmake -S "$work/$name" -B "$work/$name-build" -G Ninja -Wno-dev "${cross[@]}" -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$prefix" -DCMAKE_PREFIX_PATH="$prefix" -DCMAKE_INSTALL_LIBDIR=lib -DBUILD_SHARED_LIBS=OFF \
    -DCMAKE_POSITION_INDEPENDENT_CODE=ON "$@" > "$work/$name.log" 2>&1 || failed "$name"
  # shellcheck disable=SC2086
  cmake --build "$work/$name-build" -j "$jobs" ${TARGETS:+--target $TARGETS} >> "$work/$name.log" 2>&1 || failed "$name"
  echo "build: $name"
}
installed() { cmake --install "$work/$1-build" >> "$work/$1.log" 2>&1 || { tail -n 30 "$work/$1.log" >&2; return 1; }; }

mkdir -p "$prefix/lib" "$prefix/include"
unpack tinyxml tinyxml_2_6_2.tar.gz
(cd "$work/tinyxml" && for f in tinyxml tinyxmlerror tinyxmlparser; do $CXX -O2 -fPIC -DTIXML_USE_STL -c $f.cpp -o $f.o; done
  $AR rcs "$prefix/lib/libtinyxml.a" tinyxml.o tinyxmlerror.o tinyxmlparser.o; cp tinyxml.h "$prefix/include/")
echo "build: tinyxml"

unpack boost boost_1_83_0.tar.bz2
(cd "$work/boost" && { [ -x b2 ] || ./bootstrap.sh > "$work/boost.log" 2>&1; } &&
  ./b2 -j "$jobs" -d0 "${b2[@]}" address-model=64 architecture=x86 variant=release link=static threading=multi cxxflags=-fPIC \
    --layout=system --ignore-site-config --prefix="$prefix" --with-thread --with-date_time --with-serialization --with-chrono --with-program_options \
    --with-system install >> "$work/boost.log" 2>&1) || { tail -n 40 "$work/boost.log" >&2; exit 1; }
echo "build: boost"

unpack hdf5 hdf5-1.14.6.tar.gz
project hdf5 -DHDF5_BUILD_HL_LIB=ON -DHDF5_BUILD_CPP_LIB=OFF -DHDF5_BUILD_FORTRAN=OFF -DHDF5_BUILD_JAVA=OFF -DHDF5_BUILD_TOOLS=OFF \
  -DHDF5_BUILD_EXAMPLES=OFF -DBUILD_TESTING=OFF -DHDF5_ENABLE_Z_LIB_SUPPORT=OFF -DHDF5_ENABLE_SZIP_SUPPORT=OFF \
  -DBUILD_STATIC_LIBS=ON -DHDF5_ENABLE_PARALLEL=OFF
installed hdf5

unpack vtk VTK-9.3.1.tar.gz
# (when cross-compiling it cannot run its test for 64-bit file sizes, which MinGW-w64 has; CMake before 3.25 asks for the output too)
project vtk -DVTK_REQUIRE_LARGE_FILE_SUPPORT_EXITCODE=0 -DVTK_REQUIRE_LARGE_FILE_SUPPORT_EXITCODE__TRYRUN_OUTPUT= -DVTK_BUILD_ALL_MODULES=OFF -DVTK_BUILD_TESTING=OFF -DVTK_WRAP_PYTHON=OFF -DVTK_ENABLE_WRAPPING=OFF -DVTK_ENABLE_LOGGING=OFF \
  -DVTK_GROUP_ENABLE_{Imaging,MPI,Qt,Rendering,StandAlone,Views,Web}=DONT_WANT -DVTK_SMP_IMPLEMENTATION_TYPE=Sequential \
  -DVTK_MODULE_ENABLE_VTK_{IOXML,IOGeometry,IOLegacy,IOPLY}=YES -DVTK_VERSIONED_INSTALL=ON
installed vtk

unpack cgal CGAL-5.6.2.tar.gz # headers only

unpack fparser fparser-4.5.1.tar.gz
unpack CSXCAD CSXCAD-0.7.0.tar.gz
unpack openEMS openEMS-0.37.0.tar.gz
# the one change to the sources: static libraries instead of shared ones
[ -e "$work/patched" ] || { patch -s -d "$work" -p1 < "$(dirname "${BASH_SOURCE[0]}")/static.patch"; touch "$work/patched"; }

project fparser; installed fparser
# CGAL's exact numbers come from Boost instead of GMP and MPFR. On Windows the headers must not expect DLLs.
flags="-DCGAL_DISABLE_GMP=1 -DCGAL_DISABLE_MPFR=1 -DBUILD_CSXCAD_LIB -DBUILD_OPENEMS_LIB -DBOOST_THREAD_USE_LIB"
find_deps=(-DCGAL_DIR="$work/cgal" -DCGAL_DISABLE_GMP=ON -DBoost_NO_SYSTEM_PATHS=ON -DBOOST_ROOT="$prefix" -DBoost_USE_STATIC_LIBS=ON
  -DHDF5_ROOT="$prefix" -DHDF5_USE_STATIC_LIBRARIES=ON -DFPARSER_ROOT_DIR="$prefix" -DCSXCAD_ROOT_DIR="$prefix"
  -DTinyXML_ROOT_DIR="$prefix" -DCMAKE_DISABLE_FIND_PACKAGE_MPI=ON -DCMAKE_DISABLE_FIND_PACKAGE_Git=ON "-DCMAKE_CXX_FLAGS=$flags")
project CSXCAD "${find_deps[@]}"; installed CSXCAD

if [ "$target" = windows ]; then
  # Paths outside the computer's own code page (a user name in another script) work only when the program is marked UTF-8.
  printf '1 24 "%s"\n' "$(realpath "$(dirname "${BASH_SOURCE[0]}")/utf8.manifest")" > "$work/openEMS.rc"
  x86_64-w64-mingw32-windres "$work/openEMS.rc" -O coff -o "$work/openEMS.res"
  link="$link $work/openEMS.res"
fi
TARGETS=openEMS_bin project openEMS "${find_deps[@]}" "-DCMAKE_EXE_LINKER_FLAGS=$link"

rm -rf "${out:?}"/*
cp "$work/openEMS-build/$exe" "$out/$exe"
$STRIP "$out/$exe"
cp "$work/openEMS/COPYING" "$out/COPYING.txt"
cp "$work/CSXCAD/COPYING" "$out/COPYING.LESSER.txt"
cp "$src/SOURCES.txt" "$out/README.txt"
# The licences of what is linked in: the libraries', then the compiler's own runtime library (from the compiler's package).
{
  section() { printf '\n%s\n%s\n%s\n\n' "$(printf '=%.0s' {1..78})" "$1" "$(printf '=%.0s' {1..78})"; cat "${@:2}"; }
  echo "Licences of the software linked into this openEMS program, besides openEMS (COPYING.txt), CSXCAD and fparser (COPYING.LESSER.txt)"
  section "TinyXML 2.6.2" <(sed -n '2,/\*\//p' "$work/tinyxml/tinyxml.h" | sed '$d')
  section "Boost 1.83.0" "$work/boost/LICENSE_1_0.txt"
  section "HDF5 1.14.6" "$work/hdf5/COPYING"
  section "CGAL 5.6.2 (GPL-3.0-or-later and LGPL-3.0-or-later: COPYING.txt and COPYING.LESSER.txt)" "$work/cgal/Installation/LICENSE"
  section "VTK 9.3.1" "$work/vtk/Copyright.txt"
  for d in "$work"/vtk-build/ThirdParty/*/; do
    lib=$(basename "$d")
    # a library VTK carries is linked in when it was compiled here, or is headers only
    mapfile -t texts < <(find "$work/vtk/ThirdParty/$lib" -type f \( -iname 'copying*' -o -iname 'licen[cs]e*' -o -iname 'copyright*' \) | sort)
    [ ${#texts[@]} -gt 0 ] || { echo "build.sh: no licence text for VTK's $lib" >&2; exit 1; }
    section "$lib (in VTK 9.3.1)" "${texts[@]}"
  done
  if [ "$target" = linux ]; then docs=("/usr/share/doc/gcc-$(gcc -dumpversion | cut -d. -f1)-base/copyright"); else docs=(/usr/share/doc/gcc-mingw-w64-base/copyright /usr/share/doc/mingw-w64-common/copyright); fi
  section "Runtime libraries of the compiler (GCC$([ "$target" = linux ] || echo ' and MinGW-w64')), under the GCC Runtime Library Exception" "${docs[@]}"
} > "$out/LICENSES.txt"
# app/scripts/dev-sidecar.mjs compares this before it lets the program into an installer
(cd "$src" && cat sources.sh build.sh static.patch utf8.manifest) | sha256sum | cut -d' ' -f1 > "$out/BUILD.txt"

# Refuse a program that needs a library the installers do not promise.
if [ "$target" = linux ]; then
  needs=$(objdump -p "$out/$exe" | awk '/NEEDED/ {print $2}')
  allowed='^(libc|libm|libdl|libpthread|librt)\.so\.[0-9]+$|^ld-linux-x86-64\.so\.2$'
else
  needs=$(x86_64-w64-mingw32-objdump -p "$out/$exe" | awk '/DLL Name/ {print $3}')
  allowed='^(KERNEL32|ADVAPI32|SHELL32|USER32|GDI32|WS2_32|DBGHELP|PSAPI|SHLWAPI|ole32|bcrypt|msvcrt)\.dll$'
fi
# shellcheck disable=SC2086
echo "build: $exe, $(du -h "$out/$exe" | cut -f1), needs:" $needs
if echo "$needs" | grep -viE "$allowed"; then echo "build.sh: $exe needs a library that is not part of the system" >&2; exit 1; fi
