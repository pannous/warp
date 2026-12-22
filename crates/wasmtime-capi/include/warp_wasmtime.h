/* warp_wasmtime.h: what libwarp_wasmtime has beside wasmtime's own C API (crates/wasmtime-capi/src/lib.rs) */
#ifndef WARP_WASMTIME_H
#define WARP_WASMTIME_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <wasmtime.h>

#ifdef __cplusplus
extern "C" {
#endif

/* The GC heap a store starts with, in bytes: a heap starting small collects over and over */
void warp_config_gc_heap_initial_size_set(wasm_config_t *config, uint64_t bytes);

/* The collector: 1 deferred reference counting, 2 copying, 3 none (a run stops once its heap is full), anything else
   auto (copying, as this build has it) */
void warp_config_collector_set(wasm_config_t *config, int64_t collector);

/* How deep wasm may recurse, in bytes of stack */
void warp_config_wasm_stack_set(wasm_config_t *config, size_t bytes);

/* Whether a store's allocation that does not fit collects (true, the default) or stops the run */
void warp_context_collecting_set(wasmtime_context_t *context, bool collecting);

#ifdef __cplusplus
}
#endif

#endif
