//! objects keep their fields and references however often they are moved: a tree whose nodes hold fields of every size,
//! arrays of every element size and caught exceptions, collected at every few allocations, in a heap little larger than it
use wasmtime::{Caller, Config, Engine, Func, Instance, Module, Store};

/// one size that never grows, as wap's native sets it (run.wap engine_started)
const HEAP_BYTES: u64 = 4 << 20;
const DEPTH: i32 = 9;
const ROUNDS: i32 = 60;
const MODULE: &str = r#"(module
  (import "host" "collect" (func $collect))
  (type $empty (struct)) (type $byte (struct (field i8))) (type $bytes (array (mut i8))) (type $shorts (array i16))
  (type $longs (array (mut i64))) (type $wides (array v128)) (type $nodes (array (mut anyref)))
  (type $node (struct (field i8) (field $id i64) (field $wide v128) (field $left (ref null $node)) (field i16)
    (field $right (ref null $node)) (field $parts (ref $nodes)) (field $caught exnref) (field $real f64)))
  (tag $thrown (param i64 anyref))
  (global $made (mut i32) (i32.const 0)) (global $tree (mut (ref null $node)) (ref.null $node))
  (func $allocated (global.set $made (i32.add (global.get $made) (i32.const 1)))
    (if (i32.eqz (i32.rem_u (global.get $made) (i32.const 97))) (then (call $collect))))
  (func $exception (param $id i64) (param $held anyref) (result exnref)
    (block $caught (result i64 anyref exnref)
      (try_table (catch_ref $thrown $caught) (throw $thrown (local.get $id) (local.get $held))) (unreachable))
    (return))
  (func $parts (param $id i64) (result (ref $nodes)) (local $longs (ref $longs)) (local $low i32)
    (local.set $low (i32.wrap_i64 (local.get $id)))
    (local.set $longs (array.new $longs (local.get $id) (i32.rem_u (local.get $low) (i32.const 6))))
    (call $allocated)
    (array.new_fixed $nodes 7 (local.get $longs) (struct.new $empty) (struct.new $byte (local.get $low))
      (array.new $bytes (local.get $low) (i32.rem_u (local.get $low) (i32.const 23))) (ref.null any)
      (array.new $shorts (local.get $low) (i32.rem_u (local.get $low) (i32.const 11)))
      (array.new $wides (i64x2.splat (local.get $id)) (i32.rem_u (local.get $low) (i32.const 4)))))
  (func $grown (param $depth i32) (param $id i64) (result (ref null $node)) (local $parts (ref $nodes))
    (if (i32.eqz (local.get $depth)) (then (return (ref.null $node))))
    (call $allocated)
    (local.set $parts (call $parts (local.get $id)))
    (struct.new $node (i32.wrap_i64 (local.get $id)) (local.get $id) (i64x2.splat (local.get $id))
      (call $grown (i32.sub (local.get $depth) (i32.const 1)) (i64.mul (local.get $id) (i64.const 2)))
      (i32.wrap_i64 (local.get $id))
      (call $grown (i32.sub (local.get $depth) (i32.const 1)) (i64.add (i64.mul (local.get $id) (i64.const 2)) (i64.const 1)))
      (local.get $parts) (call $exception (local.get $id) (local.get $parts)) (f64.convert_i64_s (local.get $id))))
  (func $must (param $holds i32) (if (i32.eqz (local.get $holds)) (then (unreachable))))
  (func $exception_right (param $held exnref) (param $id i64) (param $parts anyref) (local $value anyref)
    (block $caught (result i64 anyref)
      (try_table (catch $thrown $caught) (throw_ref (local.get $held))) (unreachable))
    (local.set $value) (call $must (i64.eq (local.get $id)))
    (call $must (ref.eq (ref.cast eqref (local.get $value)) (ref.cast eqref (local.get $parts)))))
  (func $parts_right (param $parts (ref $nodes)) (param $id i64) (local $low i32) (local $longs (ref $longs)) (local $bytes (ref $bytes)) (local $shorts (ref $shorts)) (local $wides (ref $wides)) (local $i i32)
    (local.set $low (i32.wrap_i64 (local.get $id)))
    (local.set $longs (ref.cast (ref $longs) (array.get $nodes (local.get $parts) (i32.const 0))))
    (local.set $bytes (ref.cast (ref $bytes) (array.get $nodes (local.get $parts) (i32.const 3))))
    (local.set $shorts (ref.cast (ref $shorts) (array.get $nodes (local.get $parts) (i32.const 5))))
    (local.set $wides (ref.cast (ref $wides) (array.get $nodes (local.get $parts) (i32.const 6))))
    (call $must (ref.test (ref $empty) (array.get $nodes (local.get $parts) (i32.const 1))))
    (call $must (i32.eq (i32.and (local.get $low) (i32.const 255)) (struct.get_u $byte 0 (ref.cast (ref $byte) (array.get $nodes (local.get $parts) (i32.const 2))))))
    (call $must (ref.is_null (array.get $nodes (local.get $parts) (i32.const 4))))
    (call $must (i32.eq (array.len (local.get $longs)) (i32.rem_u (local.get $low) (i32.const 6))))
    (call $must (i32.eq (array.len (local.get $bytes)) (i32.rem_u (local.get $low) (i32.const 23))))
    (call $must (i32.eq (array.len (local.get $shorts)) (i32.rem_u (local.get $low) (i32.const 11))))
    (call $must (i32.eq (array.len (local.get $wides)) (i32.rem_u (local.get $low) (i32.const 4))))
    (loop $each
      (if (i32.lt_u (local.get $i) (array.len (local.get $longs))) (then (call $must (i64.eq (local.get $id) (array.get $longs (local.get $longs) (local.get $i))))))
      (if (i32.lt_u (local.get $i) (array.len (local.get $bytes))) (then (call $must (i32.eq (i32.and (local.get $low) (i32.const 255)) (array.get_u $bytes (local.get $bytes) (local.get $i))))))
      (if (i32.lt_u (local.get $i) (array.len (local.get $shorts))) (then (call $must (i32.eq (i32.and (local.get $low) (i32.const 65535)) (array.get_u $shorts (local.get $shorts) (local.get $i))))))
      (if (i32.lt_u (local.get $i) (array.len (local.get $wides))) (then (call $must (i64.eq (local.get $id) (i64x2.extract_lane 1 (array.get $wides (local.get $wides) (local.get $i)))))))
      (br_if $each (i32.lt_u (local.tee $i (i32.add (local.get $i) (i32.const 1))) (i32.const 23)))))
  (func $right (param $tree (ref null $node)) (param $depth i32) (param $id i64)
    (if (i32.eqz (local.get $depth)) (then (call $must (ref.is_null (local.get $tree))) (return)))
    (call $must (i64.eq (local.get $id) (struct.get $node $id (local.get $tree))))
    (call $must (i32.eq (i32.and (i32.wrap_i64 (local.get $id)) (i32.const 255)) (struct.get_u $node 0 (local.get $tree))))
    (call $must (i32.eq (i32.and (i32.wrap_i64 (local.get $id)) (i32.const 65535)) (struct.get_u $node 4 (local.get $tree))))
    (call $must (i64.eq (local.get $id) (i64x2.extract_lane 0 (struct.get $node $wide (local.get $tree)))))
    (call $must (i64.eq (local.get $id) (i64x2.extract_lane 1 (struct.get $node $wide (local.get $tree)))))
    (call $must (f64.eq (f64.convert_i64_s (local.get $id)) (struct.get $node $real (local.get $tree))))
    (call $parts_right (struct.get $node $parts (local.get $tree)) (local.get $id))
    (call $exception_right (struct.get $node $caught (local.get $tree)) (local.get $id) (struct.get $node $parts (local.get $tree)))
    (call $right (struct.get $node $left (local.get $tree)) (i32.sub (local.get $depth) (i32.const 1)) (i64.mul (local.get $id) (i64.const 2)))
    (call $right (struct.get $node $right (local.get $tree)) (i32.sub (local.get $depth) (i32.const 1)) (i64.add (i64.mul (local.get $id) (i64.const 2)) (i64.const 1))))
  (func (export "stress") (param $depth i32) (param $rounds i32) (local $kept (ref null $node))
    (local.set $kept (call $grown (local.get $depth) (i64.const 1)))
    (loop $round
      (global.set $tree (call $grown (local.get $depth) (i64.extend_i32_u (local.get $rounds))))
      (call $right (global.get $tree) (local.get $depth) (i64.extend_i32_u (local.get $rounds)))
      (call $right (local.get $kept) (local.get $depth) (i64.const 1))
      (br_if $round (local.tee $rounds (i32.sub (local.get $rounds) (i32.const 1)))))))"#;

#[test]
fn objects_outlive_many_collections() {
    let mut config = Config::new();
    config.wasm_gc(true).wasm_function_references(true).wasm_exceptions(true);
    config.gc_heap_initial_size(HEAP_BYTES).memory_reservation(HEAP_BYTES).memory_reservation_for_growth(0).memory_may_move(false);
    let engine = Engine::new(&config).unwrap();
    let module = Module::new(&engine, MODULE).unwrap();
    let mut store = Store::new(&engine, 0usize);
    let collect = Func::wrap(&mut store, |mut caller: Caller<'_, usize>| {
        *caller.data_mut() += 1;
        caller.gc(None)
    });
    let instance = Instance::new(&mut store, &module, &[collect.into()]).unwrap();
    instance.get_typed_func::<(i32, i32), ()>(&mut store, "stress").unwrap().call(&mut store, (DEPTH, ROUNDS)).unwrap();
    assert!(*store.data() > 500, "{} collections", store.data());
}
