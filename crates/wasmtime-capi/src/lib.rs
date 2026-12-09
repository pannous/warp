pub use wasmtime_c_api::*;

/// wasm_config_t is `#[repr(C)] struct { config: Config }` with that field crate-private: the Config at its address
fn config_of(config: &mut wasm_config_t) -> &mut wasmtime::Config {
	unsafe { &mut *(config as *mut wasm_config_t as *mut wasmtime::Config) }
}

/// The GC heap a store starts with (Config::gc_heap_initial_size): a heap starting small collects over and over
#[unsafe(no_mangle)]
pub extern "C" fn warp_config_gc_heap_initial_size_set(config: &mut wasm_config_t, bytes: u64) {
	config_of(config).gc_heap_initial_size(bytes);
}

/// A GC heap of one size that never grows: it starts at its size in a reservation of that size it may not leave, so a
/// failed growth leaves the collection that preceded it, and a run whose live set outgrows half of it (the copying
/// collector's one side) traps with GC heap out of memory
#[unsafe(no_mangle)]
pub extern "C" fn warp_config_gc_heap_fixed_set(config: &mut wasm_config_t, bytes: u64) {
	config_of(config).gc_heap_initial_size(bytes).gc_heap_reservation(bytes).gc_heap_reservation_for_growth(0).gc_heap_may_move(false);
}

/// The collector: 1 deferred reference counting, 2 copying, anything else auto (copying, as this build has it)
#[unsafe(no_mangle)]
pub extern "C" fn warp_config_collector_set(config: &mut wasm_config_t, collector: i64) {
	let chosen = match collector {
		1 => wasmtime::Collector::DeferredReferenceCounting,
		2 => wasmtime::Collector::Copying,
		_ => wasmtime::Collector::Auto,
	};
	config_of(config).collector(chosen);
}

/// How deep wasm may recurse (Config::max_wasm_stack), the async stack as deep, which wasmtime requires of it
#[unsafe(no_mangle)]
pub extern "C" fn warp_config_wasm_stack_set(config: &mut wasm_config_t, bytes: usize) {
	config_of(config).async_stack_size(bytes).max_wasm_stack(bytes);
}
