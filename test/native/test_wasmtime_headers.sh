#!/usr/bin/env bash
# a C program compiled against libwarp_wasmtime's own headers and library makes a shared memory and runs hello.wasm, and
# warp_wasmtime.h's functions link. Run it with bash test/native/test_wasmtime_headers.sh [<library folder>], default the lib/
# warp runs with: the folder scripts/wasmtime-c-api.sh installed libwarp_wasmtime and include/ in
stage=$(mktemp -d) || exit 1
trap 'rm -rf "$stage"' EXIT
source "$(dirname "$0")/checks.sh"
library=${1:-$library}
cat >"$stage/host.c" <<'C'
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <warp_wasmtime.h>

static void checked(wasmtime_error_t *error, wasm_trap_t *trap, const char *what) {
	if (!error && !trap) return;
	wasm_byte_vec_t said;
	if (error) wasmtime_error_message(error, &said); else wasm_trap_message(trap, &said);
	printf("%s: %.*s\n", what, (int)said.size, said.data);
	exit(1);
}
static wasm_trap_t *print(void *environment, wasmtime_caller_t *caller, const wasmtime_val_t *given, size_t count, wasmtime_val_t *results, size_t result_count) {
	wasmtime_extern_t memory;
	wasmtime_caller_export_get(caller, "memory", strlen("memory"), &memory);
	uint8_t *bytes = wasmtime_memory_data(wasmtime_caller_context(caller), &memory.of.memory);
	printf("%.*s\n", given[1].of.i32, bytes + given[0].of.i32);
	return NULL;
}
int main(int count, char **arguments) {
	static uint8_t module_bytes[4096];
	FILE *file = fopen(arguments[1], "rb");
	size_t size = fread(module_bytes, 1, sizeof module_bytes, file);

	wasm_config_t *config = wasm_config_new();
	wasmtime_config_shared_memory_set(config, true);
	wasmtime_config_wasm_threads_set(config, true);
	warp_config_collector_set(config, 2);
	warp_config_gc_heap_initial_size_set(config, 1 << 20);
	warp_config_wasm_stack_set(config, 1 << 20);
	wasm_engine_t *engine = wasm_engine_new_with_config(config);

	wasm_memorytype_t *type;
	checked(wasmtime_memorytype_new(1, true, 2, false, true, 16, &type), NULL, "memory type");
	wasmtime_sharedmemory_t *shared;
	checked(wasmtime_sharedmemory_new(engine, type, &shared), NULL, "shared memory");
	printf("shared %zu\n", wasmtime_sharedmemory_data_size(shared));

	wasmtime_store_t *store = wasmtime_store_new(engine, NULL, NULL);
	wasmtime_context_t *context = wasmtime_store_context(store);
	warp_context_collecting_set(context, true);
	wasmtime_module_t *module;
	checked(wasmtime_module_new(engine, module_bytes, size, &module), NULL, "module");
	wasmtime_linker_t *linker = wasmtime_linker_new(engine);
	wasm_functype_t *takes_text = wasm_functype_new_2_0(wasm_valtype_new_i32(), wasm_valtype_new_i32());
	checked(wasmtime_linker_define_func(linker, "host", 4, "print", 5, takes_text, print, NULL, NULL), NULL, "print");
	wasmtime_instance_t instance;
	wasm_trap_t *trap = NULL;
	checked(wasmtime_linker_instantiate(linker, context, module, &instance, &trap), trap, "instance");
	wasmtime_extern_t start;
	wasmtime_instance_export_get(context, &instance, "main", 4, &start);
	checked(wasmtime_func_call(context, &start.of.func, NULL, 0, NULL, 0, &trap), trap, "main");
	return 0;
}
C
cat >"$stage/hello.wat" <<'W'
(module (import "host" "print" (func $print (param i32 i32)))
  (memory (export "memory") 1) (data (i32.const 8) "Hello")
  (func (export "main") (call $print (i32.const 8) (i32.const 5))))
W
wasm-tools parse "$stage/hello.wat" -o "$stage/hello.wasm" &&
	cc -Wall -Werror -I"$library/include" -o "$stage/host" "$stage/host.c" -L"$library" -lwarp_wasmtime -Wl,-rpath,"$library" 2>"$stage/cc.log" || cat "$stage/cc.log"
check "a C host makes a shared memory and runs hello.wasm" "$("$stage/host" "$stage/hello.wasm" 2>&1)" "shared 65536
Hello"
exit $failures
