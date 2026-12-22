#!/usr/bin/env bash
# scripts/wasmtime-c-api.sh [--from <tree>] [--headers] [<folder>…]: warp's native libraries built for this machine into /opt/cargo (a no-op when
# current), and copied into each folder, default the one beside the warp binary on PATH: warp's wasmtime C API
# (crates/wasmtime-capi, card wasmtime-bundled) and wgpu-native's release (libwgpu_native, card gpu-functions). The
# window, the sound, the web view and the GPU are warp's own (lib/host/native_host.warp, over SDL3, WebKit, wgpu-native and
# the system's libraries by FFI). The C headers of the library go into each folder's include/, --headers: they alone.
# after-push.sh installs them beside warp and into the main checkout's lib/, rebuild.sh into a tree's lib/, the library
# folder a native build links from and its executables find them in (rpath); the release workflow runs it for lib/
set -eu -o pipefail
# the tree whose native warp links it (rebuild.sh, after-push.sh) builds it with its own copy of this script: the
# checkout of the script running may lag that tree, its sources (card after-push-native-warp-1113) and how they are
# built alike (an older copy applied the tree's patches to the wrong folder, card after-push-wasmtime-c-api-1113)
if [ "${1-}" = --from ]; then
  tree_script=$(cd "$2" && pwd)/scripts/wasmtime-c-api.sh
  shift 2
  [ "$tree_script" -ef "$0" ] || exec "$tree_script" "$@"
fi
checkout=$(cd "$(dirname "$0")/.." && pwd)
headers_only=
if [ "${1-}" = --headers ]; then headers_only=1; shift; fi
[ $# -gt 0 ] || set -- "$(dirname "$(readlink -f "$(command -v warp)")")"
export CARGO_TARGET_DIR=${WARP_WASMTIME_TARGET:-/opt/cargo/warp-wasmtime}
WGPU_VERSION=29.0.1.1
# SDL3 for Windows, which has no system SDL3 (macOS and Linux take Homebrew's or the distribution's): its DLL beside warp
SDL_VERSION=3.4.18
SDL_WINDOWS_SHA256=75c2c0fc74e7d1206aaedc22893a35887332f4f85f5c8b74fddc10d177985f2c
gpu_build=${WARP_GPU_TARGET:-/opt/cargo/warp-gpu}
WASMTIME_VERSION=50.0.0
# sha256 sums: macOS has shasum, Git Bash on Windows only coreutils' sha256sum
SHA256=(shasum -a 256)
command -v shasum >/dev/null || SHA256=(sha256sum)
# the crates warp patches (crates/wasmtime-capi/patches/, its Cargo.toml [patch.crates-io]), each with its sha256
PATCHED_CRATES="wasmtime:2d93539aae382faee7b19650fd966f1f8185599b9cc4adc0a5a8b8f768c11ba9
wasmtime-environ:34fd44c205ef29cc3c254253dceb916be586887602e0e380361ed022776cfc10
wasmtime-internal-cranelift:1f496bf29d3f2a1d060e0a497a20bfba2a36befe80bdf3e640ba8d3dcab7df35"

# fetched <file> <url> <sha256>: the file downloaded once and checked
fetched() {
  [ -f "$1" ] && return
  mkdir -p "$(dirname "$1")"
  curl -sSfL -o "$1.new" "$2"
  echo "$3  $1.new" | "${SHA256[@]}" -c - >/dev/null
  mv "$1.new" "$1"
}

# the C headers of the library, in <CARGO_TARGET_DIR>/include: wasmtime's own, from the crate Cargo.lock pins, its
# conf.h stating the features Cargo.toml builds the C API with (upstream's CMake writes it), and warp's functions
headers_made() {
  local crate=$checkout/crates/wasmtime-capi include=$CARGO_TARGET_DIR/include archive sha256 name feature
  local impl=wasmtime-c-api-impl-$WASMTIME_VERSION
  sha256=$(awk '/^name = "wasmtime-c-api-impl"/ { found = 1 } found && /^checksum/ { gsub(/"/, "", $3); print $3; exit }' "$crate/Cargo.lock")
  archive=$CARGO_TARGET_DIR/$impl.crate
  fetched "$archive" "https://static.crates.io/crates/wasmtime-c-api-impl/$impl.crate" "$sha256"
  rm -rf "$include" "$CARGO_TARGET_DIR/$impl"
  tar -xzf "$archive" -C "$CARGO_TARGET_DIR" "$impl/include"
  mv "$CARGO_TARGET_DIR/$impl/include" "$include" && rmdir "$CARGO_TARGET_DIR/$impl"
  # (the C++ wrappers are no part of what warp ships)
  find "$include" -name '*.hh' -delete
  set --
  for feature in $(sed -n '/^wasmtime-c-api = /{s/.*features = \[\(.*\)\].*/\1/;s/[",]/ /g;p;}' "$crate/Cargo.toml"); do
    name=WASMTIME_FEATURE_$(echo "$feature" | tr 'a-z-' 'A-Z_')
    set -- "$@" -e "s/^#cmakedefine $name\$/#define $name/"
  done
  [ $# -gt 0 ] || { echo "wasmtime-c-api.sh: no features of wasmtime-c-api found in $crate/Cargo.toml" >&2; return 1; }
  sed "$@" -e 's|^#cmakedefine \(.*\)$|/* #undef \1 */|' "$include/wasmtime/conf.h.in" >"$include/wasmtime/conf.h"
  rm "$include/wasmtime/conf.h.in"
  cp "$crate"/include/*.h "$include/"
}
# the headers as a whole, in place of the folder's own
headers_installed() {
  diff -rq "$CARGO_TARGET_DIR/include" "$1" >/dev/null 2>&1 && return
  rm -rf "$1.new" && cp -R "$CARGO_TARGET_DIR/include" "$1.new" && rm -rf "$1" && mv "$1.new" "$1"
  echo "wasmtime-c-api: $1"
}
headers_made
if [ -n "$headers_only" ]; then
  for folder in "$@"; do headers_installed "$folder/include"; done
  exit
fi
# wasmtime with warp's patches (crates/wasmtime-capi/patches/, paths from the folder holding the crates): each
# patched crate from crates.io, unpacked into crates/wasmtime-capi/patched/<crate> and patched anew whenever the
# patches change
patched_wasmtime() {
  local crate=$checkout/crates/wasmtime-capi stamp name sha256 archive
  local patched=$crate/patched
  stamp=$(cat "$crate"/patches/*.patch | "${SHA256[@]}" | cut -d' ' -f1)
  [ "$(cat "$patched/.patches" 2>/dev/null)" = "$stamp" ] && return
  rm -rf "$patched" && mkdir -p "$patched"
  for entry in $PATCHED_CRATES; do
    name=${entry%%:*} sha256=${entry#*:}
    archive=$CARGO_TARGET_DIR/$name-$WASMTIME_VERSION.crate
    fetched "$archive" "https://static.crates.io/crates/$name/$name-$WASMTIME_VERSION.crate" "$sha256"
    tar -xzf "$archive" -C "$patched"
    mv "$patched/$name-$WASMTIME_VERSION" "$patched/$name"
  done
  for patch in "$crate"/patches/*.patch; do patch -s -p1 -d "$patched" <"$patch"; done
  echo "$stamp" >"$patched/.patches"
}
# the C API built once per set of inputs: a fresh worktree unpacks wasmtime at a new path, which cargo takes for a
# new crate and rebuilds all of wasmtime from scratch (a rustc in every landing's rebuild)
wasmtime_inputs=$( (echo "$WASMTIME_VERSION"; cd "$checkout/crates/wasmtime-capi" && cat Cargo.toml Cargo.lock build.rs patches/*.patch $(find src -type f | sort)) | "${SHA256[@]}" | cut -d' ' -f1)
wasmtime_stamp=$CARGO_TARGET_DIR/release/warp_wasmtime.inputs
if [ "$(cat "$wasmtime_stamp" 2>/dev/null)" != "$wasmtime_inputs" ] || ! ls "$CARGO_TARGET_DIR"/release/*warp_wasmtime.* >/dev/null 2>&1; then
  patched_wasmtime
  (cd "$checkout/crates/wasmtime-capi" && nice -n 19 cargo build --release --locked -q)
  echo "$wasmtime_inputs" >"$wasmtime_stamp"
fi
case $(uname -s) in
  Darwin) suffix=dylib; prefix=lib ;;
  Linux) suffix=so; prefix=lib ;;
  *) suffix=dll; prefix=""; windows=1 ;;
esac
wasmtime_library=${prefix}warp_wasmtime.$suffix
static_library=libwarp_wasmtime.a
gpu_library=${prefix}wgpu_native.$suffix

# wgpu-native's release for this machine, fetched once at its pinned version and checked: its shared library is what
# lib/host/native_host/gpu.warp calls
wgpu_release_sha256() {
  case $1 in
    macos-aarch64) echo a5797a37b1adf720bcd5dcffb291edbbd5b7b14be0a3874c28e6393a655a7a3e ;;
    macos-x86_64) echo 8e2f7378548ddd0e2cf21e7d864dda46e953f0af724855a33778b85ead206d41 ;;
    linux-aarch64) echo 015fcdf1dbae82e614a783cc38017e5399ae0927a889fe9b69c9b664bc61b47a ;;
    linux-x86_64) echo 95a4d90c071005a98d03eab348beaa6b07e16eb00d1dcdb9f8348f75eb97ec5a ;;
    windows-x86_64-gnu) echo d471e3614733c1d4ddd61bfd19868356477d0d37bf531bf8c6cb64a7f579bd2a ;;
  esac
}
# released <folder> <url> <sha256> <file in the zip>: a zip released upstream, fetched once into the folder, checked and
# unpacked; the path of the file wanted from it
released() {
  if [ ! -f "$1/$4" ]; then
    fetched "$1.zip" "$2" "$3"
    mkdir -p "$1" && (cd "$1" && unzip -oq "$1.zip") && rm "$1.zip"
  fi
  echo "$1/$4"
}
gpu_release() {
  platform=$(uname -s | sed 's/Darwin/macos/;s/Linux/linux/;s/^MINGW.*/windows/')-$(uname -m | sed 's/arm64/aarch64/')
  [ -z "${windows-}" ] || platform=$platform-gnu
  sha256=$(wgpu_release_sha256 "$platform")
  [ -n "$sha256" ] || return 0
  released "$gpu_build/wgpu-$WGPU_VERSION" "https://github.com/gfx-rs/wgpu-native/releases/download/v$WGPU_VERSION/wgpu-$platform-release.zip" "$sha256" "lib/$gpu_library"
}
gpu_built=$(gpu_release)
sdl_built=
[ -z "${windows-}" ] || sdl_built=$(released "$gpu_build/SDL3-$SDL_VERSION" "https://github.com/libsdl-org/SDL/releases/download/release-$SDL_VERSION/SDL3-$SDL_VERSION-win32-x64.zip" "$SDL_WINDOWS_SHA256" SDL3.dll)

# each library moved into place whole: a run loading it meanwhile meets the old one or the new one
installed() {
  built=$1 folder=$2 name=${3:-$(basename "$1")}
  cmp -s "$built" "$folder/$name" && return
  cp "$built" "$folder/$name.new" && mv -f "$folder/$name.new" "$folder/$name"
  echo "wasmtime-c-api: $folder/$name"
}
for folder in "$@"; do
  installed "$CARGO_TARGET_DIR/release/$wasmtime_library" "$folder"
  # (Windows links a DLL through its import library, which -lwarp_wasmtime finds by MinGW's name for it)
  import_library=$CARGO_TARGET_DIR/release/$wasmtime_library.lib
  if [ -f "$import_library" ]; then installed "$import_library" "$folder" "lib$wasmtime_library.a"; fi
  # (the static library, for an executable that carries wasmtime inside it)
  if [ -f "$CARGO_TARGET_DIR/release/$static_library" ]; then installed "$CARGO_TARGET_DIR/release/$static_library" "$folder"; fi
  # (a platform wgpu-native ships no release for gets none: its programs paint on the CPU)
  if [ -n "$gpu_built" ]; then installed "$gpu_built" "$folder"; fi
  if [ -n "$sdl_built" ]; then installed "$sdl_built" "$folder"; fi
  headers_installed "$folder/include"
done
