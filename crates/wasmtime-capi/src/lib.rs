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

/// The collector: 1 deferred reference counting, 2 copying, 3 none (a run stops once its heap is full), anything else
/// auto (copying, as this build has it)
#[unsafe(no_mangle)]
pub extern "C" fn warp_config_collector_set(config: &mut wasm_config_t, collector: i64) {
	let chosen = match collector {
		1 => wasmtime::Collector::DeferredReferenceCounting,
		2 => wasmtime::Collector::Copying,
		3 => wasmtime::Collector::Null,
		_ => wasmtime::Collector::Auto,
	};
	config_of(config).collector(chosen);
}

/// How deep wasm may recurse (Config::max_wasm_stack), the async stack as deep, which wasmtime requires of it
#[unsafe(no_mangle)]
pub extern "C" fn warp_config_wasm_stack_set(config: &mut wasm_config_t, bytes: usize) {
	config_of(config).async_stack_size(bytes).max_wasm_stack(bytes);
	prototype_settings(config_of(config));
}

/// PROTOTYPE, measurements only, never landed: PROTO="inlining=yes,opt=size,<cranelift flag>=<value>…" on the config
/// every engine is made with
fn prototype_settings(config: &mut wasmtime::Config) {
	let Ok(settings) = std::env::var("PROTO") else { return };
	for setting in settings.split(',').filter(|s| !s.is_empty()) {
		let (name, value) = setting.split_once('=').expect("PROTO takes name=value");
		let on = value == "1";
		match (name, value) {
			("inlining", "yes") => config.compiler_inlining(wasmtime::Inlining::Yes),
			("inlining", "gc") => config.compiler_inlining(wasmtime::Inlining::InterModuleAndIntraGc),
			("inlining", "no") => config.compiler_inlining(wasmtime::Inlining::No),
			("opt", "none") => config.cranelift_opt_level(wasmtime::OptLevel::None),
			("opt", "speed") => config.cranelift_opt_level(wasmtime::OptLevel::Speed),
			("opt", "size") => config.cranelift_opt_level(wasmtime::OptLevel::SpeedAndSize),
			("regalloc", "single") => config.cranelift_regalloc_algorithm(wasmtime::RegallocAlgorithm::SinglePass),
			("unwind", _) => config.native_unwind_info(on),
			("address_map", _) => config.generate_address_map(on),
			("concurrency", _) => config.concurrency_support(on),
			("symbols", _) => config.debug_symbols(on),
			("corruption", _) => config.metadata_for_gc_heap_corruption(on),
			("signals", _) => config.signals_based_traps(on),
			("profile", _) => config.profiler(wasmtime::ProfilingStrategy::PerfMap),
			("heap_moves", _) => config.gc_heap_may_move(on),
			("epoch", _) => config, // read by patches/zz-prototype-epoch.patch
			_ => unsafe { config.cranelift_flag_set(name, value) },
		};
	}
}

/// Whether a store's allocation that does not fit collects (1, the default) or stops the run (0):
/// StoreContextMut::collecting_set (patches/collecting-switch.patch)
#[unsafe(no_mangle)]
pub extern "C" fn warp_context_collecting_set(mut context: WasmtimeStoreContextMut<'_>, collecting: bool) {
	context.collecting_set(collecting);
}
