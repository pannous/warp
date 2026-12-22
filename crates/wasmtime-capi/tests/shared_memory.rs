//! the C API makes a shared memory (the threads feature): two threads add to one word of it through wasm's atomic add,
//! each in a store of its own, and no addition is lost
#![allow(improper_ctypes)] // the C API's types are Rust's own, opaque to C
use std::{mem::MaybeUninit, ptr::null_mut, thread};
use wasmtime::{Engine, Instance, Module, SharedMemory, Store};
use wasmtime_c_api::{wasm_config_t, wasm_engine_t, wasm_memorytype_t, wasmtime_error_t, wasmtime_memorytype_new};

unsafe extern "C" {
    fn wasm_config_new() -> Box<wasm_config_t>;
    fn wasmtime_config_shared_memory_set(config: &mut wasm_config_t, enable: bool);
    fn wasm_engine_new_with_config(config: Box<wasm_config_t>) -> Box<wasm_engine_t>;
    fn wasmtime_sharedmemory_new(engine: &wasm_engine_t, of: &wasm_memorytype_t, made: &mut *mut SharedMemory) -> Option<Box<wasmtime_error_t>>;
}

const PAGE_BYTES_LOG2: u8 = 16;
const ROUNDS: i32 = 100_000;
const MODULE: &str = r#"(module
  (import "host" "memory" (memory 1 1 shared))
  (func (export "count") (param $rounds i32)
    (loop $round
      (drop (i32.atomic.rmw.add (i32.const 0) (i32.const 1)))
      (br_if $round (local.tee $rounds (i32.sub (local.get $rounds) (i32.const 1)))))))"#;

/// one page made by the C API, which refuses it unless the engine's config allows shared memories, and its engine
fn shared_page() -> (Engine, SharedMemory) {
    unsafe {
        let mut config = wasm_config_new();
        wasmtime_config_shared_memory_set(&mut config, true);
        let engine = wasm_engine_new_with_config(config);
        let mut page = MaybeUninit::uninit();
        assert!(wasmtime_memorytype_new(1, true, 1, false, true, PAGE_BYTES_LOG2, &mut page).is_none());
        let mut made = null_mut();
        assert!(wasmtime_sharedmemory_new(&engine, &page.assume_init(), &mut made).is_none());
        // (a wasm_engine_t is its Engine alone, repr(C))
        let engine = (*(&raw const *engine).cast::<Engine>()).clone();
        (engine, *Box::from_raw(made))
    }
}

/// adds one to the memory's first word, ROUNDS times, in a store of its own
fn counted(engine: Engine, memory: SharedMemory) {
    let module = Module::new(&engine, MODULE).unwrap();
    let mut store = Store::new(&engine, ());
    let instance = Instance::new(&mut store, &module, &[memory.into()]).unwrap();
    instance.get_typed_func::<i32, ()>(&mut store, "count").unwrap().call(&mut store, ROUNDS).unwrap();
}

#[test]
fn two_threads_share_a_memory() {
    let (engine, memory) = shared_page();
    let counters: Vec<_> = (0..2)
        .map(|_| (engine.clone(), memory.clone()))
        .map(|(engine, memory)| thread::spawn(move || counted(engine, memory)))
        .collect();
    for counter in counters {
        counter.join().unwrap();
    }
    let word: Vec<u8> = memory.data()[..4].iter().map(|byte| unsafe { *byte.get() }).collect();
    assert_eq!(i32::from_le_bytes(word.try_into().unwrap()), 2 * ROUNDS);
}
