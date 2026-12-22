#!/usr/bin/env bash
# variants.sh <name> [<patch in probes/patches>…]: warp's wasmtime library with these prototype patches on top of its own, in data/lib-<name>
# (its own cargo target, data/target). Run it inside the wap tree's scripts/job-slot.sh
set -euo pipefail
tree=$(cd -P "$(dirname "$0")/.." && pwd -P)
name=$1; shift
patches=$tree/crates/wasmtime-capi/patches
cleared() { rm -f "$patches"/y-*.patch; }
trap cleared EXIT
cleared
# (applied in the order given: the folder's patches go by name)
for ((at = 1; at <= $#; at++)); do cp "$tree/probes/patches/${!at}.patch" "$patches/y-$at-${!at}.patch"; done
mkdir -p "$tree/data/lib-$name"
WARP_WASMTIME_TARGET=$tree/data/target bash "$tree/scripts/wasmtime-c-api.sh" "$tree/data/lib-$name"
ls -la "$tree/data/lib-$name/libwarp_wasmtime.dylib"
