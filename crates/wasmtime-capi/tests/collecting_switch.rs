//! a store's collecting switch (patches/collecting-switch.patch): on, the default, a run makes many times its heap of
//! garbage; off, the first allocation that does not fit stops the run loudly, and an explicit collection still collects
use wasmtime::{AsContextMut, Config, Engine, Instance, Module, Store};

/// the heap, one size that never grows, as wap's native sets it (run.wap engine_started)
const HEAP_BYTES: u64 = 16 << 20;
/// one array of this many bytes made and dropped per round, many rounds: far more garbage than the heap holds
const ARRAY_BYTES: i32 = 1 << 20;
const ROUNDS: i32 = 200;
const MODULE: &str = r#"(module
  (type $bytes (array (mut i8)))
  (import "host" "collect" (func $collect))
  (func (export "churn") (param $rounds i32) (param $bytes i32) (param $collecting i32)
    (loop $round
      (drop (array.new_default $bytes (local.get $bytes)))
      (if (local.get $collecting) (then (call $collect)))
      (br_if $round (local.tee $rounds (i32.sub (local.get $rounds) (i32.const 1)))))))"#;

/// the churn's error, None where it ran through: collecting off or on, collecting by hand each round or not
fn churned(collecting: bool, by_hand: bool) -> Option<String> {
    let mut config = Config::new();
    config.wasm_gc(true).wasm_function_references(true);
    config.gc_heap_initial_size(HEAP_BYTES).memory_reservation(HEAP_BYTES).memory_reservation_for_growth(0).memory_may_move(false);
    let engine = Engine::new(&config).unwrap();
    let module = Module::new(&engine, MODULE).unwrap();
    let mut store = Store::new(&engine, ());
    let collect = wasmtime::Func::wrap(&mut store, |mut caller: wasmtime::Caller<'_, ()>| caller.gc(None));
    let instance = Instance::new(&mut store, &module, &[collect.into()]).unwrap();
    store.as_context_mut().collecting_set(collecting);
    let churn = instance.get_typed_func::<(i32, i32, i32), ()>(&mut store, "churn").unwrap();
    churn.call(&mut store, (ROUNDS, ARRAY_BYTES, by_hand as i32)).err().map(|error| format!("{error:?}"))
}

#[test]
fn collecting_on_runs_through_garbage() {
    assert_eq!(churned(true, false), None);
}

#[test]
fn collecting_off_stops_once_the_heap_is_full() {
    let error = churned(false, false).expect("a paused collector stops the run");
    assert!(error.contains("GC paused and heap full"), "{error}");
}

#[test]
fn collecting_by_hand_while_off_runs_through() {
    assert_eq!(churned(false, true), None);
}
