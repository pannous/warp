//! a heap's memory follows what the run keeps (patches/heap-follows-live.patch): garbage takes little of a large heap,
//! and what the run keeps may still fill its half, collecting or not
use wasmtime::{AsContextMut, Config, Engine, Instance, Module, Store};

/// one array of this many bytes made per round
const ARRAY_BYTES: i32 = 1 << 20;
const MB: u64 = 1 << 20;
const MODULE: &str = r#"(module
  (type $bytes (array (mut i8)))
  (type $kept (struct (field (ref $bytes)) (field (ref null $kept))))
  (global $kept (mut (ref null $kept)) (ref.null $kept))
  (func (export "made") (param $rounds i32) (param $bytes i32) (param $keeping i32)
    (local $made (ref $bytes))
    (loop $round
      (local.set $made (array.new $bytes (i32.const 1) (local.get $bytes)))
      (if (local.get $keeping) (then (global.set $kept (struct.new $kept (local.get $made) (global.get $kept)))))
      (br_if $round (local.tee $rounds (i32.sub (local.get $rounds) (i32.const 1)))))))"#;

/// the error of making so many arrays in a heap of one size, None where it ran through
fn made(heap_mb: u64, arrays: i32, keeping: bool, collecting: bool) -> Option<String> {
    let mut config = Config::new();
    config.wasm_gc(true).wasm_function_references(true);
    config.gc_heap_initial_size(heap_mb * MB).memory_reservation(heap_mb * MB).memory_reservation_for_growth(0).memory_may_move(false);
    let engine = Engine::new(&config).unwrap();
    let module = Module::new(&engine, MODULE).unwrap();
    let mut store = Store::new(&engine, ());
    let instance = Instance::new(&mut store, &module, &[]).unwrap();
    store.as_context_mut().collecting_set(collecting);
    let made = instance.get_typed_func::<(i32, i32, i32), ()>(&mut store, "made").unwrap();
    made.call(&mut store, (arrays, ARRAY_BYTES, keeping as i32)).err().map(|error| format!("{error:?}"))
}

/// the most memory this process has had resident, in MB
fn peak_mb() -> u64 {
    let mut usage = unsafe { std::mem::zeroed::<libc::rusage>() };
    assert_eq!(unsafe { libc::getrusage(libc::RUSAGE_SELF, &mut usage) }, 0);
    let unit = if cfg!(target_os = "macos") { 1 } else { 1024 };
    usage.ru_maxrss as u64 * unit / MB
}

// one test, since the peak is the process's
#[test]
fn memory_follows_what_the_run_keeps() {
    assert_eq!(made(4000, 6000, false, true), None);
    assert!(peak_mb() < 1300, "6 GB of garbage took {} MB", peak_mb());
    assert_eq!(made(2400, 1150, true, true), None, "what is kept may fill half the heap");
    assert!(made(2400, 1250, true, true).is_some(), "what is kept is more than half the heap");
    assert_eq!(made(2400, 1150, false, false), None, "a paused collector lets the run fill its half");
    assert!(made(2400, 1250, false, false).unwrap().contains("GC paused and heap full"));
}
