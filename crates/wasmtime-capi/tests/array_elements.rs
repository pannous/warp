//! an array element is read and written at its own index and no other: every index from the length on traps, one that is
//! negative or so large that index × element size wraps around 32 bits too, in arrays of every element size
use wasmtime::{Config, Engine, Instance, Module, Store, Trap};

const LENGTH: i32 = 7;
/// element type, its wat for the value of an i32 local, the instructions reading it back as an i32
const ELEMENTS: [(&str, &str, &str); 7] = [
    ("i8", "(local.get $v)", "(array.get_u $a (local.get $array) (local.get $i))"),
    ("i16", "(local.get $v)", "(array.get_u $a (local.get $array) (local.get $i))"),
    ("i32", "(local.get $v)", "(array.get $a (local.get $array) (local.get $i))"),
    ("i64", "(i64.extend_i32_s (local.get $v))", "(i32.wrap_i64 (array.get $a (local.get $array) (local.get $i)))"),
    ("f64", "(f64.convert_i32_s (local.get $v))", "(i32.trunc_f64_s (array.get $a (local.get $array) (local.get $i)))"),
    ("v128", "(i32x4.splat (local.get $v))", "(i32x4.extract_lane 3 (array.get $a (local.get $array) (local.get $i)))"),
    ("(ref null i31)", "(ref.i31 (local.get $v))", "(i31.get_s (array.get $a (local.get $array) (local.get $i)))"),
];

/// indexes outside: at and past the length, negative ones, and those whose byte offset wraps to an element inside
fn outside() -> Vec<i32> {
    let mut indexes = vec![LENGTH, LENGTH + 1, 1 << 20, i32::MAX, i32::MIN, -1, -2, -LENGTH, -(1 << 20)];
    for shift in 24..32 {
        for near in -3..=3 {
            indexes.push((1u32 << shift).wrapping_add_signed(near) as i32);
        }
    }
    indexes
}

#[test]
fn elements_are_reached_only_by_their_own_index() {
    let mut config = Config::new();
    config.wasm_gc(true).wasm_function_references(true);
    let engine = Engine::new(&config).unwrap();
    for (element, given, read) in ELEMENTS {
        // the array between two others, which a write outside it would change
        let text = format!(
            "(module (type $a (array (mut {element})))
               (global $arrays (mut (ref null $a)) (ref.null $a)) (global $before (mut (ref null $a)) (ref.null $a)) (global $after (mut (ref null $a)) (ref.null $a))
               (func $made (result (ref $a)) (local $v i32) (array.new $a {given} (i32.const {LENGTH})))
               (func (export \"make\") (global.set $before (call $made)) (global.set $arrays (call $made)) (global.set $after (call $made)))
               (func $get (param $array (ref null $a)) (param $i i32) (result i32) {read})
               (func (export \"get\") (param $i i32) (result i32) (call $get (global.get $arrays) (local.get $i)))
               (func (export \"beside\") (param $i i32) (result i32) (i32.or (call $get (global.get $before) (local.get $i)) (call $get (global.get $after) (local.get $i))))
               (func (export \"set\") (param $i i32) (param $v i32) (array.set $a (global.get $arrays) (local.get $i) {given})))"
        );
        let module = Module::new(&engine, text).unwrap();
        let mut store = Store::new(&engine, ());
        let instance = Instance::new(&mut store, &module, &[]).unwrap();
        instance.get_typed_func::<(), ()>(&mut store, "make").unwrap().call(&mut store, ()).unwrap();
        let get = instance.get_typed_func::<i32, i32>(&mut store, "get").unwrap();
        let beside = instance.get_typed_func::<i32, i32>(&mut store, "beside").unwrap();
        let set = instance.get_typed_func::<(i32, i32), ()>(&mut store, "set").unwrap();
        for at in 0..LENGTH {
            set.call(&mut store, (at, at + 100)).unwrap();
        }
        for index in outside() {
            assert_eq!(get.call(&mut store, index).unwrap_err().downcast_ref(), Some(&Trap::ArrayOutOfBounds), "get {element} at {index}");
            assert_eq!(set.call(&mut store, (index, 1)).unwrap_err().downcast_ref(), Some(&Trap::ArrayOutOfBounds), "set {element} at {index}");
        }
        for at in 0..LENGTH {
            assert_eq!(get.call(&mut store, at).unwrap(), at + 100, "{element} at {at}");
            assert_eq!(beside.call(&mut store, at).unwrap(), 0, "beside {element} at {at}");
        }
    }
}
