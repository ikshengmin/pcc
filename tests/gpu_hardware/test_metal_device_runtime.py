"""Gates for the Metal device runtime written in freestanding pcc-Python.

``pcc/gpu_runtime/metal_device.py`` reaches Metal through the Objective-C
runtime with typed C ABI calls. Every executable here is produced by the pcc
frontend, the self backend, the owned object writer and the owned Mach-O
linker. No Objective-C source, external compiler, ``ctypes`` adapter or
prebuilt bridge takes part.

Host Python runs the compiler, so these are host-pcc0 results. They are not
pcc1-native or collector evidence. The shared-event gates prove GPU-side
ordering, host waits with an in-band timeout and asynchronous completion of
one launch. The retire gate proves that a no-copy buffer and the pages under
it are released only after the fence that protects them, with the GPU held
by a host-signaled event. The weights gate proves that a file region is
mapped and bound as chunked no-copy buffers, that the device reads the file's
page cache, not a copy, and that the chunks and the mapping are released only
after their fence. The wait-hook gate proves that exactly the waits
that block run between the context's hooks; that a collection then completes
during such a wait is proven with the runtime in ``test_gpu_kernel_launch.py``.

A machine without a Metal device reports that in band. The report is accepted
by default and rejected when ``PCC_GPU_HARDWARE_STRICT=1``.
"""

from __future__ import annotations

import ast
import os
import struct
import subprocess
from pathlib import Path

import pytest

from pcc.backend.macho_exec import link_executable
from pcc.backend.macho_spec import parse_object
from pcc.backend.owned_object_emit import emit_owned_object
from pcc.frontends.python import pipeline
from pcc.gpu_runtime import metal_device as abi
from pcc.kernel_ir.ir import (
    BufferParam,
    KernelFunc,
    KernelModule,
    KernelOp,
    MemoryScope,
    ScalarParam,
    ScalarType,
)
from pcc.kernel_ir.metal_finalize import emit_metal_source


ROOT = Path(__file__).resolve().parents[2]
RUNTIME_SOURCE = ROOT / "pcc" / "gpu_runtime" / "metal_device.py"
TARGET = "arm64-apple-darwin"

_IS_ARM64_DARWIN = (
    hasattr(os, "uname")
    and os.uname().sysname == "Darwin"
    and os.uname().machine == "arm64"
)
_needs_arm64_darwin = pytest.mark.pcc_gate(
    unavailable=None if _IS_ARM64_DARWIN else "needs Darwin arm64"
)

REPORT_WORDS = 12
REPORT_BYTES = REPORT_WORDS * 8
DIAGNOSTIC_BYTES = 512
NAME_BYTES = 128

REPORT_OPEN = 0
REPORT_PIPELINE = 1
REPORT_LIMITS = 2
REPORT_MAX_THREADS = 3
REPORT_WIDTH = 4
REPORT_SOURCE_BUFFER = 5
REPORT_TARGET_BUFFER = 6
REPORT_TARGET_LENGTH = 7
REPORT_DISPATCH = 8
REPORT_NAME_LENGTH = 9
REPORT_EXTRA_A = 10
REPORT_EXTRA_B = 11

# A second report the shared-event gates emit right after the first one.
EVENT_REPORT_WORDS = 18
EVENT_REPORT_BYTES = EVENT_REPORT_WORDS * 8
EVENT_CREATE = 0
EVENT_INITIAL = 1
EVENT_DISPATCH = 2
EVENT_WAIT = 3
EVENT_VALUE = 4
EVENT_FINISH = 5
EVENT_NULL_SIGNAL = 6
EVENT_ZERO_SIGNAL = 7
EVENT_TOO_WIDE = 8
EVENT_SAME_DEVICE = 9
EVENT_SECOND_DISPATCH = 10
EVENT_SECOND_FINISH = 11
EVENT_EARLY_WAIT = 12
EVENT_EARLY_VALUE = 13
EVENT_COMMAND_CLEARED = 14
EVENT_DISTINCT_QUEUE = 15
EVENT_DEFAULT_RELEASE = 16
EVENT_NULL_QUEUE = 17

# A third report the retire gate emits after the first one.
RETIRE_REPORT_WORDS = 24
RETIRE_REPORT_BYTES = RETIRE_REPORT_WORDS * 8
RETIRE_WRAP = 0
RETIRE_WRAP_OFFSET = 1
RETIRE_WRAP_SHORT = 2
RETIRE_INIT = 3
RETIRE_DISPATCH = 4
RETIRE_RECORD_BUFFER = 5
RETIRE_RECORD_PAGES = 6
RETIRE_FULL = 7
RETIRE_BAD_KIND = 8
RETIRE_BAD_VALUE = 9
RETIRE_BAD_PAGES = 10
RETIRE_EARLY = 11
RETIRE_EARLY_RELEASED = 12
RETIRE_EARLY_PENDING = 13
RETIRE_EARLY_WAIT = 14
RETIRE_EARLY_WAIT_RELEASED = 15
RETIRE_EARLY_DONE = 16
RETIRE_SIGNAL = 17
RETIRE_SIGNAL_AGAIN = 18
RETIRE_DRAIN = 19
RETIRE_DRAIN_RELEASED = 20
RETIRE_DRAIN_PENDING = 21
RETIRE_DONE_VALUE = 22
RETIRE_FINISH = 23

_ALL_STATUSES = (
    abi.STATUS_BAD_ARGUMENT,
    abi.STATUS_OUT_OF_MEMORY,
    abi.STATUS_OBJC_RUNTIME_UNAVAILABLE,
    abi.STATUS_METAL_FRAMEWORK_UNAVAILABLE,
    abi.STATUS_SYMBOL_UNAVAILABLE,
    abi.STATUS_DEVICE_UNAVAILABLE,
    abi.STATUS_QUEUE_UNAVAILABLE,
    abi.STATUS_SOURCE_REJECTED,
    abi.STATUS_FUNCTION_NOT_FOUND,
    abi.STATUS_PIPELINE_REJECTED,
    abi.STATUS_BUFFER_UNAVAILABLE,
    abi.STATUS_BAD_BINDING,
    abi.STATUS_DISPATCH_EXCEEDS_PIPELINE,
    abi.STATUS_ENCODER_UNAVAILABLE,
    abi.STATUS_COMMAND_FAILED,
    abi.STATUS_EVENT_TIMEOUT,
    abi.STATUS_EVENT_UNAVAILABLE,
    abi.STATUS_RETIRE_FULL,
    abi.STATUS_RELEASE_FAILED,
    abi.STATUS_FILE_UNAVAILABLE,
)
_UNAVAILABLE_STATUSES = (
    abi.STATUS_OBJC_RUNTIME_UNAVAILABLE,
    abi.STATUS_METAL_FRAMEWORK_UNAVAILABLE,
    abi.STATUS_SYMBOL_UNAVAILABLE,
    abi.STATUS_DEVICE_UNAVAILABLE,
    abi.STATUS_QUEUE_UNAVAILABLE,
)

PROBE_SOURCE = """#include <metal_stdlib>
using namespace metal;
kernel void pcc_probe(const device uint *src [[buffer(0)]],
                      device uint *dst [[buffer(1)]],
                      constant uint &count [[buffer(2)]],
                      uint gid [[thread_position_in_grid]]) {
    if (gid >= count) { return; }
    dst[gid] = src[gid] * 3u + 1u;
}
"""

# The runtime is called from a second freestanding object through typed
# indirect calls: (driver name, exported suffix, result type, argument types).
_RUNTIME_CALLS = (
    ("device_open", "open", "i64", ("ptr",)),
    ("device_close", "close", "i64", ("ptr",)),
    ("device_name", "name", "i64", ("ptr", "ptr", "i64")),
    ("buffer_create", "buffer_create", "i64", ("ptr", "i64", "ptr")),
    ("buffer_wrap", "buffer_wrap", "i64", ("ptr", "ptr", "i64", "ptr")),
    ("buffer_contents", "buffer_contents", "ptr", ("ptr", "ptr")),
    ("buffer_length", "buffer_length", "i64", ("ptr", "ptr")),
    ("buffer_release", "buffer_release", "i64", ("ptr", "ptr")),
    (
        "pipeline_create", "pipeline_create", "i64",
        ("ptr", "ptr", "ptr", "ptr", "ptr", "i64"),
    ),
    ("pipeline_limits", "pipeline_limits", "i64", ("ptr", "ptr", "ptr")),
    ("pipeline_release", "pipeline_release", "i64", ("ptr", "ptr")),
    (
        "dispatch_sync", "dispatch_sync", "i64",
        ("ptr", "ptr", "ptr", "i64", "ptr", "ptr"),
    ),
    ("event_create", "event_create", "i64", ("ptr", "ptr")),
    ("event_release", "event_release", "i64", ("ptr", "ptr")),
    ("event_value", "event_value", "i64", ("ptr", "ptr", "ptr")),
    ("event_wait", "event_wait", "i64", ("ptr", "ptr", "i64", "i64")),
    (
        "dispatch_async", "dispatch_async", "i64",
        ("ptr", "ptr", "ptr", "i64", "ptr", "ptr", "ptr", "ptr"),
    ),
    ("command_finish", "command_finish", "i64", ("ptr", "ptr")),
    ("event_signal", "event_signal", "i64", ("ptr", "ptr", "i64")),
    ("set_wait_hooks", "set_wait_hooks", "i64", ("ptr", "ptr", "ptr")),
    ("queue_create", "queue_create", "i64", ("ptr", "ptr")),
    ("queue_release", "queue_release", "i64", ("ptr", "ptr")),
    (
        "dispatch_async_queue", "dispatch_async_queue", "i64",
        ("ptr", "ptr", "ptr", "ptr", "i64", "ptr", "ptr", "ptr", "ptr"),
    ),
    ("retire_init", "retire_init", "i64", ("ptr", "i64")),
    (
        "release_after", "release_after", "i64",
        ("ptr", "ptr", "i64", "ptr", "i64", "ptr", "i64"),
    ),
    ("retire_sweep", "retire", "i64", ("ptr", "ptr", "ptr")),
    ("retire_wait", "retire_wait", "i64", ("ptr", "ptr", "i64", "ptr")),
    (
        "file_map", "file_map", "i64",
        ("ptr", "ptr", "i64", "i64", "ptr", "ptr"),
    ),
    ("buffer_max_length", "buffer_max_length", "i64", ("ptr",)),
    (
        "buffer_wrap_chunks", "buffer_wrap_chunks", "i64",
        ("ptr", "ptr", "i64", "i64", "i64", "ptr", "i64", "ptr"),
    ),
    (
        "chunk_locate", "chunk_locate", "i64",
        ("ptr", "i64", "i64", "i64", "i64", "i64", "ptr"),
    ),
)


def _runtime_call_wrappers() -> str:
    out = []
    for local, suffix, restype, argtypes in _RUNTIME_CALLS:
        names = [f"a{index}" for index in range(len(argtypes))]
        params = ", ".join(
            name + (": i64" if kind == "i64" else "")
            for name, kind in zip(names, argtypes)
        )
        types = "".join(repr(kind) + ", " for kind in argtypes)
        values = "".join(name + ", " for name in names)
        result = " -> i64" if restype == "i64" else ""
        load = "load_i64" if restype == "i64" else "load_ptr"
        out.append(
            f'@c_abi_export("pcc_test_{local}")\n'
            f"def {local}({params}){result}:\n"
            f"    out = stack_alloc(8)\n"
            f"    call_c_abi(\n"
            f'        raw_address(global_addr("pcc_metal_device_{suffix}")),\n'
            f'        "{restype}",\n'
            f"        ({types}), ({values}), out,\n"
            f"    )\n"
            f"    return {load}(out, 0)\n"
        )
    return "\n\n".join(out)


DRIVER_HEADER = '''from pcc import i64
from pcc.extern import c_abi_export
from pcc.unsafe import (
    call_c_abi,
    calloc,
    close,
    cstr,
    darwin_libsystem_symbol,
    global_addr,
    load_i64,
    load_ptr,
    define_global_i64_array,
    function_addr,
    null,
    open_file,
    page_alloc,
    ptr_add,
    ptr_is_null,
    ptr_to_int,
    pwrite_file,
    stack_alloc,
    store_i32,
    store_i64,
    store_ptr,
)

__pcc_freestanding__ = True
@DRIVER_GLOBALS@

@c_abi_export("pcc_test_raw_address")
def raw_address(value):
    """Keep a runtime entry an address so the call stays indirect."""
    return value


@RUNTIME_CALLS@

@c_abi_export("pcc_test_emit")
def emit(data, nbytes: i64) -> i64:
    write = darwin_libsystem_symbol(cstr("write"))
    out = stack_alloc(8)
    call_c_abi(write, "i64", ("i32", "ptr", "i64"), (1, data, nbytes), out)
    return load_i64(out, 0)


@c_abi_export("main")
def main() -> i64:
    report = calloc(@REPORT_WORDS@, 8)
    context_slot = stack_alloc(8)
    status: i64 = device_open(context_slot)
    store_i64(report, @R_OPEN@, status)
    if status != 0:
        emit(report, @REPORT_BYTES@)
        return 0
    context = load_ptr(context_slot, 0)
'''

PIPELINE_STEP = '''
    pipeline_slot = stack_alloc(8)
    diagnostic = calloc(1, @DIAGNOSTIC_BYTES@)
    status = pipeline_create(
        context, cstr(@SOURCE@), cstr(@FUNCTION@), pipeline_slot,
        diagnostic, @DIAGNOSTIC_BYTES@,
    )
    store_i64(report, @R_PIPELINE@, status)
    if status != 0:
        emit(report, @REPORT_BYTES@)
        emit(diagnostic, @DIAGNOSTIC_BYTES@)
        return 0
    pipeline = load_ptr(pipeline_slot, 0)
    limits = calloc(1, @LIMITS_BYTES@)
    store_i64(report, @R_LIMITS@, pipeline_limits(context, pipeline, limits))
    max_threads: i64 = load_i64(limits, @LIMIT_MAX_THREADS@)
    width: i64 = load_i64(limits, @LIMIT_EXECUTION_WIDTH@)
    store_i64(report, @R_MAX_THREADS@, max_threads)
    store_i64(report, @R_WIDTH@, width)
'''

BUFFER_STEP = '''
    count: i64 = @COUNT@
    nbytes: i64 = count * 4
    source_slot = stack_alloc(8)
    target_slot = stack_alloc(8)
    store_i64(report, @R_SOURCE_BUFFER@, buffer_create(context, nbytes, source_slot))
    store_i64(report, @R_TARGET_BUFFER@, buffer_create(context, nbytes, target_slot))
    source_buffer = load_ptr(source_slot, 0)
    target_buffer = load_ptr(target_slot, 0)
    if ptr_is_null(source_buffer) or ptr_is_null(target_buffer):
        emit(report, @REPORT_BYTES@)
        return 0
    source_data = buffer_contents(context, source_buffer)
    target_data = buffer_contents(context, target_buffer)
    store_i64(report, @R_TARGET_LENGTH@, buffer_length(context, target_buffer))
@FILL@
    count_slot = stack_alloc(8)
    store_i32(count_slot, 0, count)
    bindings = calloc(3, @BINDING_BYTES@)
    store_i64(bindings, @B0_KIND@, @KIND_BUFFER@)
    store_i64(bindings, @B0_INDEX@, 0)
    store_ptr(bindings, @B0_POINTER@, source_buffer)
    store_i64(bindings, @B0_EXTENT@, 0)
    store_i64(bindings, @B1_KIND@, @KIND_BUFFER@)
    store_i64(bindings, @B1_INDEX@, 1)
    store_ptr(bindings, @B1_POINTER@, target_buffer)
    store_i64(bindings, @B1_EXTENT@, 0)
    store_i64(bindings, @B2_KIND@, @KIND_BYTES@)
    store_i64(bindings, @B2_INDEX@, 2)
    store_ptr(bindings, @B2_POINTER@, count_slot)
    store_i64(bindings, @B2_EXTENT@, 4)
    grid = calloc(3, 8)
    threads = calloc(3, 8)
    store_i64(grid, 8, 1)
    store_i64(grid, 16, 1)
    store_i64(threads, 8, 1)
    store_i64(threads, 16, 1)
'''

RAMP_FILL = '''    index: i64 = 0
    while index < count:
        store_i32(source_data, index * 4, index * 7 + 5)
        store_i32(target_data, index * 4, 0)
        index = index + 1
'''

FINISH_STEP = '''
    emit(report, @REPORT_BYTES@)
    emit(target_data, nbytes)
    buffer_release(context, target_buffer)
    buffer_release(context, source_buffer)
    pipeline_release(context, pipeline)
    device_close(context)
    return 0
'''


def _substitutions() -> dict[str, str]:
    values = {
        "REPORT_WORDS": REPORT_WORDS,
        "REPORT_BYTES": REPORT_BYTES,
        "DIAGNOSTIC_BYTES": DIAGNOSTIC_BYTES,
        "NAME_BYTES": NAME_BYTES,
        "R_OPEN": REPORT_OPEN * 8,
        "R_PIPELINE": REPORT_PIPELINE * 8,
        "R_LIMITS": REPORT_LIMITS * 8,
        "R_MAX_THREADS": REPORT_MAX_THREADS * 8,
        "R_WIDTH": REPORT_WIDTH * 8,
        "R_SOURCE_BUFFER": REPORT_SOURCE_BUFFER * 8,
        "R_TARGET_BUFFER": REPORT_TARGET_BUFFER * 8,
        "R_TARGET_LENGTH": REPORT_TARGET_LENGTH * 8,
        "R_DISPATCH": REPORT_DISPATCH * 8,
        "R_NAME_LENGTH": REPORT_NAME_LENGTH * 8,
        "R_EXTRA_A": REPORT_EXTRA_A * 8,
        "R_EXTRA_B": REPORT_EXTRA_B * 8,
        "EVENT_REPORT_WORDS": EVENT_REPORT_WORDS,
        "EVENT_REPORT_BYTES": EVENT_REPORT_BYTES,
        "E_CREATE": EVENT_CREATE * 8,
        "E_INITIAL": EVENT_INITIAL * 8,
        "E_DISPATCH": EVENT_DISPATCH * 8,
        "E_WAIT": EVENT_WAIT * 8,
        "E_VALUE": EVENT_VALUE * 8,
        "E_FINISH": EVENT_FINISH * 8,
        "E_NULL_SIGNAL": EVENT_NULL_SIGNAL * 8,
        "E_ZERO_SIGNAL": EVENT_ZERO_SIGNAL * 8,
        "E_TOO_WIDE": EVENT_TOO_WIDE * 8,
        "E_SAME_DEVICE": EVENT_SAME_DEVICE * 8,
        "E_SECOND_DISPATCH": EVENT_SECOND_DISPATCH * 8,
        "E_SECOND_FINISH": EVENT_SECOND_FINISH * 8,
        "E_EARLY_WAIT": EVENT_EARLY_WAIT * 8,
        "E_EARLY_VALUE": EVENT_EARLY_VALUE * 8,
        "E_COMMAND_CLEARED": EVENT_COMMAND_CLEARED * 8,
        "E_DISTINCT_QUEUE": EVENT_DISTINCT_QUEUE * 8,
        "E_DEFAULT_RELEASE": EVENT_DEFAULT_RELEASE * 8,
        "E_NULL_QUEUE": EVENT_NULL_QUEUE * 8,
        "RETIRE_REPORT_WORDS": RETIRE_REPORT_WORDS,
        "RETIRE_REPORT_BYTES": RETIRE_REPORT_BYTES,
        "RETIRE_HEADER_BYTES": abi.RETIRE_HEADER_BYTES,
        "RETIRE_ENTRY_BYTES": abi.RETIRE_ENTRY_BYTES,
        "RETIRE_COUNT": abi.RETIRE_COUNT,
        "KIND_OBJECT": abi.RETIRE_KIND_OBJECT,
        "KIND_PAGES": abi.RETIRE_KIND_PAGES,
        "FENCE_BYTES": abi.FENCE_BYTES,
        "FENCE_WAIT_EVENT": abi.FENCE_WAIT_EVENT,
        "FENCE_WAIT_VALUE": abi.FENCE_WAIT_VALUE,
        "FENCE_SIGNAL_EVENT": abi.FENCE_SIGNAL_EVENT,
        "FENCE_SIGNAL_VALUE": abi.FENCE_SIGNAL_VALUE,
        "CONTEXT_DEVICE": abi.CONTEXT_DEVICE,
        "CONTEXT_QUEUE": abi.CONTEXT_QUEUE,
        "LIMITS_BYTES": abi.LIMITS_BYTES,
        "LIMIT_MAX_THREADS": abi.LIMIT_MAX_THREADS,
        "LIMIT_EXECUTION_WIDTH": abi.LIMIT_EXECUTION_WIDTH,
        "BINDING_BYTES": abi.BINDING_BYTES,
        "KIND_BUFFER": abi.BINDING_KIND_BUFFER,
        "KIND_BYTES": abi.BINDING_KIND_BYTES,
    }
    for name in (
        "WRAP", "WRAP_OFFSET", "WRAP_SHORT", "INIT", "DISPATCH",
        "RECORD_BUFFER", "RECORD_PAGES", "FULL", "BAD_KIND", "BAD_VALUE",
        "BAD_PAGES", "EARLY", "EARLY_RELEASED", "EARLY_PENDING", "EARLY_WAIT",
        "EARLY_WAIT_RELEASED", "EARLY_DONE", "SIGNAL", "SIGNAL_AGAIN", "DRAIN",
        "DRAIN_RELEASED", "DRAIN_PENDING", "DONE_VALUE", "FINISH",
    ):
        values["T_" + name] = globals()["RETIRE_" + name] * 8
    for record in range(4):
        base = record * abi.BINDING_BYTES
        values[f"B{record}_KIND"] = base + abi.BINDING_KIND
        values[f"B{record}_INDEX"] = base + abi.BINDING_INDEX
        values[f"B{record}_POINTER"] = base + abi.BINDING_POINTER
        values[f"B{record}_EXTENT"] = base + abi.BINDING_EXTENT
    return {key: str(value) for key, value in values.items()}


def _render(template: str, **extra: str) -> str:
    values = _substitutions()
    values["RUNTIME_CALLS"] = _runtime_call_wrappers()
    values["DRIVER_GLOBALS"] = ""
    values.update(extra)
    # Substitute caller-supplied fragments first so the placeholders inside
    # them are expanded by the table as well.
    for key in sorted(extra, key=len, reverse=True):
        template = template.replace("@" + key + "@", values[key])
    for key in sorted(values, key=len, reverse=True):
        template = template.replace("@" + key + "@", values[key])
    assert "@" not in template.replace("@c_abi_export", ""), template
    return template


def _compile_object(tmp_path: Path, name: str, source: str) -> bytes:
    path = tmp_path / (name + ".py")
    path.write_text(source)
    ir_path = tmp_path / (name + ".ll")
    pipeline.compile_python(
        str(path), str(ir_path), emit_llvm_only=True, python_library=True,
        backend="self", target_triple=TARGET,
    )
    data = emit_owned_object(ir_path.read_text(), TARGET)
    (tmp_path / (name + ".o")).write_bytes(data)
    return data


def _runtime_object(tmp_path: Path) -> bytes:
    return _compile_object(tmp_path, "metal_device", RUNTIME_SOURCE.read_text())


def _run_driver(tmp_path: Path, body: str, **extra: str) -> bytes:
    driver = _render(DRIVER_HEADER + body, **extra)
    image = link_executable(
        [_compile_object(tmp_path, "driver", driver), _runtime_object(tmp_path)],
        entry="_main",
        identifier=b"pcc-metal-device-gate",
    )
    executable = tmp_path / "metal-device-gate"
    executable.write_bytes(image)
    executable.chmod(0o755)
    ran = subprocess.run([str(executable)], capture_output=True, timeout=120)
    (tmp_path / "native.stdout").write_bytes(ran.stdout)
    (tmp_path / "native.stderr").write_bytes(ran.stderr)
    assert ran.returncode == 0, (ran.returncode, ran.stderr[-400:])
    assert len(ran.stdout) >= REPORT_BYTES, len(ran.stdout)
    return ran.stdout


def _report(stdout: bytes) -> tuple[int, ...]:
    return struct.unpack_from("<%dq" % REPORT_WORDS, stdout)


def _event_report(stdout: bytes) -> tuple[int, ...]:
    assert len(stdout) >= REPORT_BYTES + EVENT_REPORT_BYTES, len(stdout)
    return struct.unpack_from("<%dq" % EVENT_REPORT_WORDS, stdout, REPORT_BYTES)


def _device_available(report: tuple[int, ...]) -> bool:
    """Return False for an accepted in-band unavailable-device report."""
    status = report[REPORT_OPEN]
    if status == abi.STATUS_OK:
        return True
    assert status in _UNAVAILABLE_STATUSES, status
    if os.environ.get("PCC_GPU_HARDWARE_STRICT") == "1":
        pytest.fail(
            "PCC_GPU_HARDWARE_STRICT=1 requires a Metal device; "
            f"pcc_metal_device_open returned {status}"
        )
    print(f"SKIPPED_WITH_REASON: pcc_metal_device_open returned {status}")
    return False


def _undefined_symbols(obj: bytes) -> set[str]:
    n_ext, n_type_mask = 0x01, 0x0E
    return {
        symbol["name"]
        for symbol in parse_object(obj).symbols()
        if symbol["n_type"] & n_ext
        and symbol["n_type"] & n_type_mask == 0
        and symbol["n_sect"] == 0
    }


# --- ownership and ABI shape: no hardware needed ---------------------------


def test_runtime_source_imports_only_compiler_owned_intrinsics():
    tree = ast.parse(RUNTIME_SOURCE.read_text())
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
    assert imported == {"pcc", "pcc.extern", "pcc.unsafe"}
    assert any(
        isinstance(node, ast.Assign)
        and [getattr(target, "id", None) for target in node.targets]
        == ["__pcc_freestanding__"]
        and getattr(node.value, "value", None) is True
        for node in tree.body
    )


def test_runtime_status_and_layout_constants_are_distinct():
    assert abi.STATUS_OK == 0
    assert all(status > 0 for status in _ALL_STATUSES)
    assert len(set(_ALL_STATUSES)) == len(_ALL_STATUSES)
    binding = (
        abi.BINDING_KIND, abi.BINDING_INDEX, abi.BINDING_POINTER, abi.BINDING_EXTENT,
    )
    assert binding == (0, 8, 16, 24)
    assert abi.BINDING_BYTES == 32
    assert abi.BINDING_KIND_BUFFER != abi.BINDING_KIND_BYTES
    assert 0 not in (abi.BINDING_KIND_BUFFER, abi.BINDING_KIND_BYTES)
    limits = (
        abi.LIMIT_MAX_THREADS, abi.LIMIT_EXECUTION_WIDTH, abi.LIMIT_STATIC_MEMORY,
    )
    assert limits == (0, 8, 16)
    assert abi.LIMITS_BYTES == 24
    assert abi.MAX_BINDING_INDEX == 30
    fence = (
        abi.FENCE_WAIT_EVENT, abi.FENCE_WAIT_VALUE,
        abi.FENCE_SIGNAL_EVENT, abi.FENCE_SIGNAL_VALUE,
    )
    assert fence == (0, 8, 16, 24)
    assert abi.FENCE_BYTES == 32
    assert (abi.RETIRE_CAPACITY, abi.RETIRE_COUNT) == (0, 8)
    assert abi.RETIRE_HEADER_BYTES == 16
    entry = (
        abi.RETIRE_ENTRY_KIND, abi.RETIRE_ENTRY_HANDLE, abi.RETIRE_ENTRY_EXTENT,
        abi.RETIRE_ENTRY_EVENT, abi.RETIRE_ENTRY_VALUE,
    )
    assert entry == (0, 8, 16, 24, 32)
    assert abi.RETIRE_ENTRY_BYTES == 40
    assert abi.RETIRE_KIND_OBJECT != abi.RETIRE_KIND_PAGES
    assert 0 not in (abi.RETIRE_KIND_OBJECT, abi.RETIRE_KIND_PAGES)
    assert (abi.LOCATION_CHUNK, abi.LOCATION_OFFSET) == (0, 8)
    assert abi.LOCATION_BYTES == 16


def test_runtime_object_binds_only_libsystem_symbols(tmp_path):
    obj = _runtime_object(tmp_path)
    undefined = _undefined_symbols(obj)
    # Objective-C and Metal entry points are resolved through the dynamic
    # loader at run time; none may become a link-time dependency. What remains
    # is the loader, the allocator, byte copies, the unmap a retire record
    # performs, the packet entry's two descriptor calls and the open, size and
    # close of a mapped file, all from libSystem; ``mmap`` itself is resolved
    # through the loader.
    assert undefined == {
        "_dlopen", "_dlsym", "_dlclose",
        "_calloc", "_realloc", "_free",
        "_memcpy", "_memset", "_munmap",
        "_read", "_write",
        "_open", "_lseek", "_close", "___error",
    }
    defined = {
        symbol["name"] for symbol in parse_object(obj).symbols()
        if symbol["n_sect"] != 0
    }
    for name in (
        "open", "close", "set_language_version", "name",
        "buffer_create", "buffer_contents",
        "buffer_length", "buffer_release", "pipeline_create",
        "pipeline_limits", "pipeline_release", "dispatch_sync",
        "event_create", "event_release", "event_value", "event_wait",
        "event_signal", "dispatch_async", "command_finish",
        "queue_create", "queue_release", "dispatch_async_queue",
        "set_wait_hooks",
        "buffer_wrap", "retire_init", "release_after", "retire", "retire_wait",
        "file_map", "buffer_max_length", "buffer_wrap_chunks", "chunk_locate",
        "packet_result_bytes", "launch_packet", "packet_main",
    ):
        assert "_pcc_metal_device_" + name in defined


# --- real device execution --------------------------------------------------


@_needs_arm64_darwin
def test_device_runs_kernel_and_matches_cpu_oracle(tmp_path):
    count = 1000
    body = PIPELINE_STEP + BUFFER_STEP + '''
    store_i64(grid, 0, (count + width - 1) // width)
    store_i64(threads, 0, width)
    store_i64(report, @R_DISPATCH@, dispatch_sync(
        context, pipeline, bindings, 3, grid, threads,
    ))
    name = calloc(1, @NAME_BYTES@)
    store_i64(report, @R_NAME_LENGTH@, device_name(context, name, @NAME_BYTES@))
    emit(report, @REPORT_BYTES@)
    emit(name, @NAME_BYTES@)
    emit(target_data, nbytes)
    buffer_release(context, target_buffer)
    buffer_release(context, source_buffer)
    pipeline_release(context, pipeline)
    device_close(context)
    return 0
'''
    stdout = _run_driver(
        tmp_path, body, SOURCE=repr(PROBE_SOURCE), FUNCTION=repr("pcc_probe"),
        COUNT=str(count), FILL=RAMP_FILL,
    )
    report = _report(stdout)
    if not _device_available(report):
        return
    assert report[REPORT_PIPELINE] == abi.STATUS_OK
    assert report[REPORT_LIMITS] == abi.STATUS_OK
    assert 1 <= report[REPORT_WIDTH] <= report[REPORT_MAX_THREADS]
    assert report[REPORT_SOURCE_BUFFER] == abi.STATUS_OK
    assert report[REPORT_TARGET_BUFFER] == abi.STATUS_OK
    assert report[REPORT_TARGET_LENGTH] == count * 4
    assert report[REPORT_DISPATCH] == abi.STATUS_OK
    name_length = report[REPORT_NAME_LENGTH]
    assert 0 < name_length < NAME_BYTES
    name = stdout[REPORT_BYTES:REPORT_BYTES + NAME_BYTES]
    assert name[name_length:] == bytes(NAME_BYTES - name_length)
    assert name[:name_length].decode("utf-8").isprintable()
    payload = stdout[REPORT_BYTES + NAME_BYTES:]
    assert len(payload) == count * 4
    oracle = tuple(((i * 7 + 5) * 3 + 1) & 0xFFFFFFFF for i in range(count))
    assert struct.unpack("<%dI" % count, payload) == oracle


@_needs_arm64_darwin
def test_device_refuses_threadgroup_wider_than_pipeline_limit(tmp_path):
    # Metal does not execute such a dispatch and reports no error, so the
    # runtime must refuse it before encoding and leave the target untouched.
    count = 64
    body = PIPELINE_STEP + BUFFER_STEP + '''
    store_i64(grid, 0, 1)
    store_i64(threads, 0, max_threads + 1)
    store_i64(report, @R_DISPATCH@, dispatch_sync(
        context, pipeline, bindings, 3, grid, threads,
    ))
    store_i64(threads, 0, max_threads)
    store_i64(threads, 8, 2)
    store_i64(report, @R_EXTRA_A@, dispatch_sync(
        context, pipeline, bindings, 3, grid, threads,
    ))
''' + FINISH_STEP
    stdout = _run_driver(
        tmp_path, body, SOURCE=repr(PROBE_SOURCE), FUNCTION=repr("pcc_probe"),
        COUNT=str(count), FILL=RAMP_FILL,
    )
    report = _report(stdout)
    if not _device_available(report):
        return
    assert report[REPORT_PIPELINE] == abi.STATUS_OK
    assert report[REPORT_DISPATCH] == abi.STATUS_DISPATCH_EXCEEDS_PIPELINE
    assert report[REPORT_EXTRA_A] == abi.STATUS_DISPATCH_EXCEEDS_PIPELINE
    assert stdout[REPORT_BYTES:] == bytes(count * 4)


@_needs_arm64_darwin
def test_device_reports_shader_diagnostic_and_missing_function(tmp_path):
    broken = "kernel void pcc_probe( { this is not Metal }\n"
    stdout = _run_driver(
        tmp_path, PIPELINE_STEP + "\n    return 0\n",
        SOURCE=repr(broken), FUNCTION=repr("pcc_probe"),
    )
    report = _report(stdout)
    if not _device_available(report):
        return
    assert report[REPORT_PIPELINE] == abi.STATUS_SOURCE_REJECTED
    diagnostic = stdout[REPORT_BYTES:REPORT_BYTES + DIAGNOSTIC_BYTES]
    text = diagnostic.split(b"\0", 1)[0].decode("utf-8")
    assert "error" in text
    assert diagnostic[DIAGNOSTIC_BYTES - 1] == 0

    missing = tmp_path / "missing"
    missing.mkdir()
    stdout = _run_driver(
        missing, PIPELINE_STEP + "\n    return 0\n",
        SOURCE=repr(PROBE_SOURCE), FUNCTION=repr("absent_kernel"),
    )
    assert _report(stdout)[REPORT_PIPELINE] == abi.STATUS_FUNCTION_NOT_FOUND


@_needs_arm64_darwin
def test_device_rejects_invalid_launch_packets_then_still_executes(tmp_path):
    count = 96
    body = PIPELINE_STEP + BUFFER_STEP + '''
    store_i64(grid, 0, (count + width - 1) // width)
    store_i64(threads, 0, width)
    store_i64(bindings, @B2_KIND@, 7)
    store_i64(report, @R_EXTRA_A@, dispatch_sync(
        context, pipeline, bindings, 3, grid, threads,
    ))
    store_i64(bindings, @B2_KIND@, @KIND_BYTES@)
    store_i64(bindings, @B1_INDEX@, @BAD_INDEX@)
    store_i64(report, @R_EXTRA_B@, dispatch_sync(
        context, pipeline, bindings, 3, grid, threads,
    ))
    store_i64(bindings, @B1_INDEX@, 1)
    store_ptr(bindings, @B0_POINTER@, null())
    store_i64(report, @R_NAME_LENGTH@, dispatch_sync(
        context, pipeline, bindings, 3, grid, threads,
    ))
    store_ptr(bindings, @B0_POINTER@, source_buffer)
    store_i64(grid, 8, 0)
    store_i64(report, @R_TARGET_LENGTH@, dispatch_sync(
        context, pipeline, bindings, 3, grid, threads,
    ))
    store_i64(grid, 8, 1)
    store_i64(report, @R_DISPATCH@, dispatch_sync(
        context, pipeline, bindings, 3, grid, threads,
    ))
''' + FINISH_STEP
    stdout = _run_driver(
        tmp_path, body, SOURCE=repr(PROBE_SOURCE), FUNCTION=repr("pcc_probe"),
        COUNT=str(count), FILL=RAMP_FILL, BAD_INDEX=str(abi.MAX_BINDING_INDEX + 1),
    )
    report = _report(stdout)
    if not _device_available(report):
        return
    assert report[REPORT_EXTRA_A] == abi.STATUS_BAD_BINDING
    assert report[REPORT_EXTRA_B] == abi.STATUS_BAD_BINDING
    assert report[REPORT_NAME_LENGTH] == abi.STATUS_BAD_BINDING
    assert report[REPORT_TARGET_LENGTH] == abi.STATUS_BAD_ARGUMENT
    assert report[REPORT_DISPATCH] == abi.STATUS_OK
    oracle = tuple(((i * 7 + 5) * 3 + 1) & 0xFFFFFFFF for i in range(count))
    assert struct.unpack("<%dI" % count, stdout[REPORT_BYTES:]) == oracle


def _copy_module() -> KernelModule:
    func = KernelFunc(
        name="copy_kernel",
        params=(
            BufferParam(
                "src", ScalarType.F32, rank=2, shape=(2, 2), scope=MemoryScope.GLOBAL
            ),
            BufferParam(
                "dst", ScalarType.F32, rank=2, shape=(2, 2), scope=MemoryScope.GLOBAL
            ),
            ScalarParam("n", ScalarType.U32),
        ),
        body=(
            KernelOp("parallel", ("src", "dst", "n"), {"extent": 4}),
            KernelOp("copy", ("src", "dst")),
        ),
        grid=(1,),
        threads=16,
    )
    return KernelModule("device_runtime_copy_mod", funcs=(func,))


@_needs_arm64_darwin
def test_kernel_ir_copy_source_executes_on_the_owned_device(tmp_path):
    # The Metal source is exactly what the Kernel IR finalizer emits; only the
    # launcher differs from the Objective-C bridge path.
    module = _copy_module()
    source = emit_metal_source(module)
    values = (1.5, -2.25, 3.0, 4.75)
    fill = ""
    for index, value in enumerate(values):
        bits = struct.unpack("<i", struct.pack("<f", value))[0]
        fill += f"    store_i32(source_data, {index * 4}, {bits})\n"
        fill += f"    store_i32(target_data, {index * 4}, 0)\n"
    func = module.funcs[0]
    body = PIPELINE_STEP + BUFFER_STEP + f'''
    store_i64(grid, 0, {func.grid[0]})
    store_i64(threads, 0, {func.threads})
    store_i64(report, @R_DISPATCH@, dispatch_sync(
        context, pipeline, bindings, 3, grid, threads,
    ))
''' + FINISH_STEP
    stdout = _run_driver(
        tmp_path, body, SOURCE=repr(source), FUNCTION=repr(func.name),
        COUNT=str(len(values)), FILL=fill,
    )
    report = _report(stdout)
    if not _device_available(report):
        return
    assert report[REPORT_PIPELINE] == abi.STATUS_OK
    assert func.threads <= report[REPORT_MAX_THREADS]
    assert report[REPORT_DISPATCH] == abi.STATUS_OK
    assert struct.unpack("<4f", stdout[REPORT_BYTES:]) == values


# --- shared-event fences ------------------------------------------------------

EVENT_STEP = '''
    events = calloc(@EVENT_REPORT_WORDS@, 8)
    event_slot = stack_alloc(8)
    store_i64(events, @E_CREATE@, event_create(context, event_slot))
    event = load_ptr(event_slot, 0)
    if ptr_is_null(event):
        emit(report, @REPORT_BYTES@)
        emit(events, @EVENT_REPORT_BYTES@)
        return 0
    value_slot = stack_alloc(8)
    command_slot = stack_alloc(8)
    fence = calloc(1, @FENCE_BYTES@)
    store_i64(grid, 0, (count + width - 1) // width)
    store_i64(threads, 0, width)
'''

EVENT_BAIL = '''
        emit(report, @REPORT_BYTES@)
        emit(events, @EVENT_REPORT_BYTES@)
        return 0
'''

TWO_STAGE_SOURCE = PROBE_SOURCE + """kernel void pcc_add7(const device uint *src [[buffer(0)]],
                     device uint *dst [[buffer(1)]],
                     constant uint &count [[buffer(2)]],
                     uint gid [[thread_position_in_grid]]) {
    if (gid >= count) { return; }
    dst[gid] = src[gid] + 7u;
}
"""


@_needs_arm64_darwin
def test_async_dispatch_signals_shared_event_and_matches_cpu_oracle(tmp_path):
    # MTLSharedEvent semantics: a command buffer encodes a signal of a value;
    # the host waits until the event's signaled value reaches it. Invalid
    # launches are refused before encoding, so the event stays at 0.
    count = 1000
    body = PIPELINE_STEP + BUFFER_STEP + EVENT_STEP + '''
    store_ptr(command_slot, 0, fence)
    store_i64(fence, @FENCE_SIGNAL_VALUE@, 1)
    store_i64(events, @E_NULL_SIGNAL@, dispatch_async(
        context, pipeline, bindings, 3, grid, threads, fence, command_slot,
    ))
    store_ptr(fence, @FENCE_SIGNAL_EVENT@, event)
    store_i64(fence, @FENCE_SIGNAL_VALUE@, 0)
    store_i64(events, @E_ZERO_SIGNAL@, dispatch_async(
        context, pipeline, bindings, 3, grid, threads, fence, command_slot,
    ))
    store_i64(fence, @FENCE_SIGNAL_VALUE@, 1)
    store_i64(threads, 0, max_threads + 1)
    store_i64(events, @E_TOO_WIDE@, dispatch_async(
        context, pipeline, bindings, 3, grid, threads, fence, command_slot,
    ))
    store_i64(threads, 0, width)
    cleared: i64 = 0
    if ptr_is_null(load_ptr(command_slot, 0)):
        cleared = 1
    store_i64(events, @E_COMMAND_CLEARED@, cleared)
    event_value(context, event, value_slot)
    store_i64(events, @E_INITIAL@, load_i64(value_slot, 0))
    store_i64(events, @E_DISPATCH@, dispatch_async(
        context, pipeline, bindings, 3, grid, threads, fence, command_slot,
    ))
    store_i64(events, @E_WAIT@, event_wait(context, event, 1, 10000))
    event_value(context, event, value_slot)
    store_i64(events, @E_VALUE@, load_i64(value_slot, 0))
    store_i64(events, @E_FINISH@, command_finish(
        context, load_ptr(command_slot, 0),
    ))
    emit(report, @REPORT_BYTES@)
    emit(events, @EVENT_REPORT_BYTES@)
    emit(target_data, nbytes)
    event_release(context, event)
    buffer_release(context, target_buffer)
    buffer_release(context, source_buffer)
    pipeline_release(context, pipeline)
    device_close(context)
    return 0
'''
    stdout = _run_driver(
        tmp_path, body, SOURCE=repr(PROBE_SOURCE), FUNCTION=repr("pcc_probe"),
        COUNT=str(count), FILL=RAMP_FILL,
    )
    report = _report(stdout)
    if not _device_available(report):
        return
    assert report[REPORT_PIPELINE] == abi.STATUS_OK
    events = _event_report(stdout)
    assert events[EVENT_CREATE] == abi.STATUS_OK
    assert events[EVENT_NULL_SIGNAL] == abi.STATUS_BAD_ARGUMENT
    assert events[EVENT_ZERO_SIGNAL] == abi.STATUS_BAD_ARGUMENT
    assert events[EVENT_TOO_WIDE] == abi.STATUS_DISPATCH_EXCEEDS_PIPELINE
    assert events[EVENT_COMMAND_CLEARED] == 1
    assert events[EVENT_INITIAL] == 0
    assert events[EVENT_DISPATCH] == abi.STATUS_OK
    assert events[EVENT_WAIT] == abi.STATUS_OK
    assert events[EVENT_VALUE] == 1
    assert events[EVENT_FINISH] == abi.STATUS_OK
    payload = stdout[REPORT_BYTES + EVENT_REPORT_BYTES:]
    oracle = tuple(((i * 7 + 5) * 3 + 1) & 0xFFFFFFFF for i in range(count))
    assert struct.unpack("<%dI" % count, payload) == oracle


# The consumer's queue comes from a second context on the same device, or from
# queue_create on the one context.
SECOND_CONTEXT_SETUP = '''
    second_slot = stack_alloc(8)
    status = device_open(second_slot)
    store_i64(report, @R_EXTRA_A@, status)
    if status != 0:
@EVENT_BAIL@
    second = load_ptr(second_slot, 0)
    same: i64 = 0
    if load_i64(context, @CONTEXT_DEVICE@) == load_i64(second, @CONTEXT_DEVICE@):
        same = 1
    store_i64(events, @E_SAME_DEVICE@, same)
    if same == 0:
@EVENT_BAIL@
'''

SECOND_QUEUE_SETUP = '''
    queue_slot = stack_alloc(8)
    status = queue_create(context, queue_slot)
    store_i64(report, @R_EXTRA_A@, status)
    if status != 0:
@EVENT_BAIL@
    queue = load_ptr(queue_slot, 0)
    second = context
    distinct: i64 = 0
    if load_i64(context, @CONTEXT_QUEUE@) != load_i64(queue_slot, 0):
        distinct = 1
    store_i64(events, @E_DISTINCT_QUEUE@, distinct)
    store_i64(events, @E_DEFAULT_RELEASE@, queue_release(
        context, load_ptr(context, @CONTEXT_QUEUE@),
    ))
'''

SECOND_CONTEXT_DISPATCH = '''
    store_i64(events, @E_DISPATCH@, dispatch_async(
        second, consumer, later, 3, grid, threads, fence, command_slot,
    ))
'''

SECOND_QUEUE_DISPATCH = '''
    store_i64(events, @E_NULL_QUEUE@, dispatch_async_queue(
        context, null(), consumer, later, 3, grid, threads, fence, command_slot,
    ))
    store_i64(events, @E_DISPATCH@, dispatch_async_queue(
        context, queue, consumer, later, 3, grid, threads, fence, command_slot,
    ))
'''


@_needs_arm64_darwin
@pytest.mark.parametrize("route", ["second-context", "second-queue"])
def test_shared_event_orders_two_queues_on_the_gpu(tmp_path, route):
    # The consumer is committed first, on a second queue, and waits on the GPU
    # for value 1. Until the producer is committed to the default queue the
    # host wait for value 2 must time out in band with the event still at 0.
    # The consumer reads the producer's output, so a missing GPU-side wait
    # would read zeros and give src + 7 = 7. Command buffers on one queue run
    # in commit order, so a consumer that landed on the producer's queue would
    # hold the producer back and the wait for value 2 would time out.
    count = 777
    if route == "second-context":
        setup, dispatch = SECOND_CONTEXT_SETUP, SECOND_CONTEXT_DISPATCH
        teardown = "    device_close(second)\n"
    else:
        setup, dispatch = SECOND_QUEUE_SETUP, SECOND_QUEUE_DISPATCH
        teardown = "    queue_release(context, queue)\n"
    body = PIPELINE_STEP + BUFFER_STEP + EVENT_STEP + setup + '''
    consumer_slot = stack_alloc(8)
    store_i64(report, @R_EXTRA_B@, pipeline_create(
        second, cstr(@SOURCE@), cstr("pcc_add7"), consumer_slot,
        diagnostic, @DIAGNOSTIC_BYTES@,
    ))
    consumer = load_ptr(consumer_slot, 0)
    if ptr_is_null(consumer):
@EVENT_BAIL@
    result_slot = stack_alloc(8)
    store_i64(report, @R_NAME_LENGTH@, buffer_create(context, nbytes, result_slot))
    result_buffer = load_ptr(result_slot, 0)
    if ptr_is_null(result_buffer):
@EVENT_BAIL@
    result_data = buffer_contents(context, result_buffer)
    index = 0
    while index < count:
        store_i32(result_data, index * 4, 0)
        index = index + 1
    later = calloc(3, @BINDING_BYTES@)
    store_i64(later, @B0_KIND@, @KIND_BUFFER@)
    store_i64(later, @B0_INDEX@, 0)
    store_ptr(later, @B0_POINTER@, target_buffer)
    store_i64(later, @B0_EXTENT@, 0)
    store_i64(later, @B1_KIND@, @KIND_BUFFER@)
    store_i64(later, @B1_INDEX@, 1)
    store_ptr(later, @B1_POINTER@, result_buffer)
    store_i64(later, @B1_EXTENT@, 0)
    store_i64(later, @B2_KIND@, @KIND_BYTES@)
    store_i64(later, @B2_INDEX@, 2)
    store_ptr(later, @B2_POINTER@, count_slot)
    store_i64(later, @B2_EXTENT@, 4)
    store_ptr(fence, @FENCE_WAIT_EVENT@, event)
    store_i64(fence, @FENCE_WAIT_VALUE@, 1)
    store_ptr(fence, @FENCE_SIGNAL_EVENT@, event)
    store_i64(fence, @FENCE_SIGNAL_VALUE@, 2)
''' + dispatch + '''
    store_i64(events, @E_EARLY_WAIT@, event_wait(context, event, 2, 50))
    event_value(context, event, value_slot)
    store_i64(events, @E_EARLY_VALUE@, load_i64(value_slot, 0))
    producer_fence = calloc(1, @FENCE_BYTES@)
    store_ptr(producer_fence, @FENCE_SIGNAL_EVENT@, event)
    store_i64(producer_fence, @FENCE_SIGNAL_VALUE@, 1)
    producer_slot = stack_alloc(8)
    store_i64(events, @E_SECOND_DISPATCH@, dispatch_async(
        context, pipeline, bindings, 3, grid, threads, producer_fence,
        producer_slot,
    ))
    store_i64(events, @E_WAIT@, event_wait(context, event, 2, 10000))
    event_value(context, event, value_slot)
    store_i64(events, @E_VALUE@, load_i64(value_slot, 0))
    store_i64(events, @E_FINISH@, command_finish(
        second, load_ptr(command_slot, 0),
    ))
    store_i64(events, @E_SECOND_FINISH@, command_finish(
        context, load_ptr(producer_slot, 0),
    ))
    emit(report, @REPORT_BYTES@)
    emit(events, @EVENT_REPORT_BYTES@)
    emit(result_data, nbytes)
    event_release(context, event)
    buffer_release(context, result_buffer)
    buffer_release(context, target_buffer)
    buffer_release(context, source_buffer)
    pipeline_release(second, consumer)
    pipeline_release(context, pipeline)
''' + teardown + '''    device_close(context)
    return 0
'''
    stdout = _run_driver(
        tmp_path, body, SOURCE=repr(TWO_STAGE_SOURCE), FUNCTION=repr("pcc_probe"),
        COUNT=str(count), FILL=RAMP_FILL, EVENT_BAIL=EVENT_BAIL,
    )
    report = _report(stdout)
    if not _device_available(report):
        return
    events = _event_report(stdout)
    assert report[REPORT_PIPELINE] == abi.STATUS_OK
    assert events[EVENT_CREATE] == abi.STATUS_OK
    assert report[REPORT_EXTRA_A] == abi.STATUS_OK
    if route == "second-context":
        assert events[EVENT_SAME_DEVICE] == 1
    else:
        assert events[EVENT_DISTINCT_QUEUE] == 1
        # The default queue belongs to the context; the producer below runs on
        # it after this refusal.
        assert events[EVENT_DEFAULT_RELEASE] == abi.STATUS_BAD_ARGUMENT
        assert events[EVENT_NULL_QUEUE] == abi.STATUS_BAD_ARGUMENT
    assert report[REPORT_EXTRA_B] == abi.STATUS_OK
    assert report[REPORT_NAME_LENGTH] == abi.STATUS_OK
    assert events[EVENT_DISPATCH] == abi.STATUS_OK
    assert events[EVENT_EARLY_WAIT] == abi.STATUS_EVENT_TIMEOUT
    assert events[EVENT_EARLY_VALUE] == 0
    assert events[EVENT_SECOND_DISPATCH] == abi.STATUS_OK
    assert events[EVENT_WAIT] == abi.STATUS_OK
    assert events[EVENT_VALUE] == 2
    assert events[EVENT_FINISH] == abi.STATUS_OK
    assert events[EVENT_SECOND_FINISH] == abi.STATUS_OK
    payload = stdout[REPORT_BYTES + EVENT_REPORT_BYTES:]
    oracle = tuple(((i * 7 + 5) * 3 + 1 + 7) & 0xFFFFFFFF for i in range(count))
    assert struct.unpack("<%dI" % count, payload) == oracle


# --- release driven by a fence ------------------------------------------------

RETIRE_BAIL = '''
        emit(report, @REPORT_BYTES@)
        emit(retires, @RETIRE_REPORT_BYTES@)
        return 0
'''


@_needs_arm64_darwin
def test_fence_drives_release_of_wrapped_buffer_and_its_pages(tmp_path):
    # The source is a no-copy buffer over mapped pages. The consumer waits on
    # the GPU for a gate the host has not signaled yet, so its done value
    # cannot be reached: the retire record must release nothing, and a bounded
    # drain must time out in band. Once the host signals the gate, the drain
    # releases the wrapped buffer and then unmaps the pages, and the GPU read
    # the original pages. A record that ignored its fence would release both
    # entries in the first sweep.
    count = 4096
    body = PIPELINE_STEP + '''
    retires = calloc(@RETIRE_REPORT_WORDS@, 8)
    count: i64 = @COUNT@
    nbytes: i64 = count * 4
    pages = page_alloc(nbytes)
    if ptr_is_null(pages):
@RETIRE_BAIL@
    index: i64 = 0
    while index < count:
        store_i32(pages, index * 4, index * 7 + 5)
        index = index + 1
    wrapped_slot = stack_alloc(8)
    store_i64(retires, @T_WRAP_OFFSET@, buffer_wrap(
        context, ptr_add(pages, 64), nbytes, wrapped_slot,
    ))
    store_i64(retires, @T_WRAP_SHORT@, buffer_wrap(
        context, pages, nbytes - 4, wrapped_slot,
    ))
    store_i64(retires, @T_WRAP@, buffer_wrap(context, pages, nbytes, wrapped_slot))
    wrapped = load_ptr(wrapped_slot, 0)
    target_slot = stack_alloc(8)
    buffer_create(context, nbytes, target_slot)
    target_buffer = load_ptr(target_slot, 0)
    if ptr_is_null(wrapped) or ptr_is_null(target_buffer):
@RETIRE_BAIL@
    target_data = buffer_contents(context, target_buffer)
    index = 0
    while index < count:
        store_i32(target_data, index * 4, 0)
        index = index + 1
    count_slot = stack_alloc(8)
    store_i32(count_slot, 0, count)
    bindings = calloc(3, @BINDING_BYTES@)
    store_i64(bindings, @B0_KIND@, @KIND_BUFFER@)
    store_i64(bindings, @B0_INDEX@, 0)
    store_ptr(bindings, @B0_POINTER@, wrapped)
    store_i64(bindings, @B0_EXTENT@, 0)
    store_i64(bindings, @B1_KIND@, @KIND_BUFFER@)
    store_i64(bindings, @B1_INDEX@, 1)
    store_ptr(bindings, @B1_POINTER@, target_buffer)
    store_i64(bindings, @B1_EXTENT@, 0)
    store_i64(bindings, @B2_KIND@, @KIND_BYTES@)
    store_i64(bindings, @B2_INDEX@, 2)
    store_ptr(bindings, @B2_POINTER@, count_slot)
    store_i64(bindings, @B2_EXTENT@, 4)
    grid = calloc(3, 8)
    threads = calloc(3, 8)
    store_i64(grid, 0, (count + width - 1) // width)
    store_i64(grid, 8, 1)
    store_i64(grid, 16, 1)
    store_i64(threads, 0, width)
    store_i64(threads, 8, 1)
    store_i64(threads, 16, 1)
    gate_slot = stack_alloc(8)
    done_slot = stack_alloc(8)
    event_create(context, gate_slot)
    event_create(context, done_slot)
    gate = load_ptr(gate_slot, 0)
    done = load_ptr(done_slot, 0)
    if ptr_is_null(gate) or ptr_is_null(done):
@RETIRE_BAIL@
    fence = calloc(1, @FENCE_BYTES@)
    store_ptr(fence, @FENCE_WAIT_EVENT@, gate)
    store_i64(fence, @FENCE_WAIT_VALUE@, 1)
    store_ptr(fence, @FENCE_SIGNAL_EVENT@, done)
    store_i64(fence, @FENCE_SIGNAL_VALUE@, 1)
    command_slot = stack_alloc(8)
    store_i64(retires, @T_DISPATCH@, dispatch_async(
        context, pipeline, bindings, 3, grid, threads, fence, command_slot,
    ))
    retire_bytes: i64 = @RETIRE_HEADER_BYTES@ + 2 * @RETIRE_ENTRY_BYTES@
    retire = calloc(1, retire_bytes)
    store_i64(retires, @T_INIT@, retire_init(retire, retire_bytes))
    store_i64(retires, @T_BAD_KIND@, release_after(
        context, retire, 7, wrapped, 0, done, 1,
    ))
    store_i64(retires, @T_BAD_VALUE@, release_after(
        context, retire, @KIND_OBJECT@, wrapped, 0, done, 0,
    ))
    store_i64(retires, @T_BAD_PAGES@, release_after(
        context, retire, @KIND_PAGES@, pages, nbytes - 4, done, 1,
    ))
    store_i64(retires, @T_RECORD_BUFFER@, release_after(
        context, retire, @KIND_OBJECT@, wrapped, 0, done, 1,
    ))
    store_i64(retires, @T_RECORD_PAGES@, release_after(
        context, retire, @KIND_PAGES@, pages, nbytes, done, 1,
    ))
    store_i64(retires, @T_FULL@, release_after(
        context, retire, @KIND_OBJECT@, target_buffer, 0, done, 1,
    ))
    released = stack_alloc(8)
    store_i64(retires, @T_EARLY@, retire_sweep(context, retire, released))
    store_i64(retires, @T_EARLY_RELEASED@, load_i64(released, 0))
    store_i64(retires, @T_EARLY_PENDING@, load_i64(retire, @RETIRE_COUNT@))
    store_i64(retires, @T_EARLY_WAIT@, retire_wait(context, retire, 50, released))
    store_i64(retires, @T_EARLY_WAIT_RELEASED@, load_i64(released, 0))
    value_slot = stack_alloc(8)
    event_value(context, done, value_slot)
    store_i64(retires, @T_EARLY_DONE@, load_i64(value_slot, 0))
    store_i64(retires, @T_SIGNAL@, event_signal(context, gate, 1))
    store_i64(retires, @T_SIGNAL_AGAIN@, event_signal(context, gate, 1))
    store_i64(retires, @T_DRAIN@, retire_wait(context, retire, 10000, released))
    store_i64(retires, @T_DRAIN_RELEASED@, load_i64(released, 0))
    store_i64(retires, @T_DRAIN_PENDING@, load_i64(retire, @RETIRE_COUNT@))
    event_value(context, done, value_slot)
    store_i64(retires, @T_DONE_VALUE@, load_i64(value_slot, 0))
    store_i64(retires, @T_FINISH@, command_finish(
        context, load_ptr(command_slot, 0),
    ))
    emit(report, @REPORT_BYTES@)
    emit(retires, @RETIRE_REPORT_BYTES@)
    emit(target_data, nbytes)
    event_release(context, done)
    event_release(context, gate)
    buffer_release(context, target_buffer)
    pipeline_release(context, pipeline)
    device_close(context)
    return 0
'''
    stdout = _run_driver(
        tmp_path, body, SOURCE=repr(PROBE_SOURCE), FUNCTION=repr("pcc_probe"),
        COUNT=str(count), RETIRE_BAIL=RETIRE_BAIL,
    )
    report = _report(stdout)
    if not _device_available(report):
        return
    assert report[REPORT_PIPELINE] == abi.STATUS_OK
    assert len(stdout) >= REPORT_BYTES + RETIRE_REPORT_BYTES, len(stdout)
    retires = struct.unpack_from("<%dq" % RETIRE_REPORT_WORDS, stdout, REPORT_BYTES)
    assert retires[RETIRE_WRAP_OFFSET] == abi.STATUS_BAD_ARGUMENT
    assert retires[RETIRE_WRAP_SHORT] == abi.STATUS_BAD_ARGUMENT
    assert retires[RETIRE_WRAP] == abi.STATUS_OK
    assert retires[RETIRE_DISPATCH] == abi.STATUS_OK
    assert retires[RETIRE_INIT] == abi.STATUS_OK
    assert retires[RETIRE_BAD_KIND] == abi.STATUS_BAD_ARGUMENT
    assert retires[RETIRE_BAD_VALUE] == abi.STATUS_BAD_ARGUMENT
    assert retires[RETIRE_BAD_PAGES] == abi.STATUS_BAD_ARGUMENT
    assert retires[RETIRE_RECORD_BUFFER] == abi.STATUS_OK
    assert retires[RETIRE_RECORD_PAGES] == abi.STATUS_OK
    assert retires[RETIRE_FULL] == abi.STATUS_RETIRE_FULL
    # The GPU is held at the gate: nothing may be released yet.
    assert retires[RETIRE_EARLY] == abi.STATUS_OK
    assert retires[RETIRE_EARLY_RELEASED] == 0
    assert retires[RETIRE_EARLY_PENDING] == 2
    assert retires[RETIRE_EARLY_WAIT] == abi.STATUS_EVENT_TIMEOUT
    assert retires[RETIRE_EARLY_WAIT_RELEASED] == 0
    assert retires[RETIRE_EARLY_DONE] == 0
    assert retires[RETIRE_SIGNAL] == abi.STATUS_OK
    assert retires[RETIRE_SIGNAL_AGAIN] == abi.STATUS_BAD_ARGUMENT
    assert retires[RETIRE_DRAIN] == abi.STATUS_OK
    assert retires[RETIRE_DRAIN_RELEASED] == 2
    assert retires[RETIRE_DRAIN_PENDING] == 0
    assert retires[RETIRE_DONE_VALUE] == 1
    assert retires[RETIRE_FINISH] == abi.STATUS_OK
    payload = stdout[REPORT_BYTES + RETIRE_REPORT_BYTES:]
    oracle = tuple(((i * 7 + 5) * 3 + 1) & 0xFFFFFFFF for i in range(count))
    assert struct.unpack("<%dI" % count, payload) == oracle


# --- file-backed weights -------------------------------------------------------

WEIGHTS_SOURCE = """#include <metal_stdlib>
using namespace metal;
kernel void pcc_weights(const device float *wa [[buffer(0)]],
                        const device float *wb [[buffer(1)]],
                        device float *dst [[buffer(2)]],
                        constant uint &count [[buffer(3)]],
                        uint gid [[thread_position_in_grid]]) {
    if (gid >= count) { return; }
    dst[gid] = wa[gid] * 2.0f + wb[gid];
}
"""

WEIGHT_WORDS = (
    "MAX_LENGTH", "MAP_UNALIGNED", "MAP_PAST_END", "MAP_MISSING", "MAP",
    "MAPPED", "SPAN_UNALIGNED", "OVERLAP_WIDE", "SPAN_TOO_LONG", "CAPACITY",
    "CAPACITY_COUNT", "WHOLE", "WHOLE_COUNT", "WHOLE_AT", "CHUNKS",
    "CHUNK_COUNT", "CHUNK0_AT", "CHUNK1_AT", "CHUNK0_LENGTH", "CHUNK1_LENGTH",
    "LOCATE_A", "A_CHUNK", "A_OFFSET", "LOCATE_B", "B_CHUNK", "B_OFFSET",
    "LOCATE_WIDE", "LOCATE_PAST", "WRITE_A", "WRITE_B", "DISPATCH",
    "RECORD_CHUNK0", "RECORD_CHUNK1", "RECORD_PAGES", "EARLY_RELEASED",
    "EARLY_PENDING", "SIGNAL", "DRAIN", "DRAIN_RELEASED", "DRAIN_PENDING",
    "FINISH",
)
WEIGHT = {name: index for index, name in enumerate(WEIGHT_WORDS)}
WEIGHT_REPORT_BYTES = len(WEIGHT_WORDS) * 8

WEIGHTS_BAIL = '''
        emit(report, @REPORT_BYTES@)
        emit(weights, @WEIGHT_REPORT_BYTES@)
        return 0
'''


def _f32(value: float) -> float:
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _f32_word(value: float) -> int:
    return struct.unpack("<i", struct.pack("<f", value))[0]


@_needs_arm64_darwin
def test_file_weights_bind_as_chunked_no_copy_buffers_released_by_fence(tmp_path):
    # A weight region of a file is mapped and covered by two overlapping
    # no-copy chunks (span four pages, overlap one). Tensor A straddles the
    # chunk stride and still lies whole in chunk 0; tensor B lies in chunk 1.
    # Each binds at its offset in its chunk. After the mapping, the driver
    # writes one element of each tensor through the file: the device must read
    # the new values, so it reads the page cache and not a copy. The chunks and
    # then the mapping are released only after the fence, with the GPU held by
    # a host-signaled gate first.
    page = os.sysconf("SC_PAGE_SIZE")
    header = page
    nbytes = 6 * page - 1000
    count = 1000
    a_at = 3 * page - 2048
    b_at = 4 * page + 512
    weights = [((j * 37) % 1001) * 0.25 - 100.0 for j in range(nbytes // 4)]
    path = tmp_path / "weights.bin"
    path.write_bytes(b"\xab" * header + struct.pack("<%df" % len(weights), *weights))
    a_new, b_new = 12345.5, -777.25
    weights[a_at // 4 + 5] = a_new
    weights[b_at // 4 + 7] = b_new
    body = PIPELINE_STEP + '''
    weights = calloc(@WEIGHT_WORDS@, 8)
    page: i64 = @PAGE@
    max_length: i64 = buffer_max_length(context)
    store_i64(weights, @W_MAX_LENGTH@, max_length)
    pages_slot = stack_alloc(8)
    mapped_slot = stack_alloc(8)
    store_i64(weights, @W_MAP_UNALIGNED@, file_map(
        context, cstr(@PATH@), page + 4, @NBYTES@, pages_slot, mapped_slot,
    ))
    store_i64(weights, @W_MAP_PAST_END@, file_map(
        context, cstr(@PATH@), page, @NBYTES@ + 1, pages_slot, mapped_slot,
    ))
    store_i64(weights, @W_MAP_MISSING@, file_map(
        context, cstr(@MISSING@), page, 4, pages_slot, mapped_slot,
    ))
    store_i64(weights, @W_MAP@, file_map(
        context, cstr(@PATH@), page, @NBYTES@, pages_slot, mapped_slot,
    ))
    pages = load_ptr(pages_slot, 0)
    mapped: i64 = load_i64(mapped_slot, 0)
    store_i64(weights, @W_MAPPED@, mapped)
    if ptr_is_null(pages):
@WEIGHTS_BAIL@
    span: i64 = 4 * page
    overlap: i64 = page
    chunks = calloc(4, 8)
    chunk_count = stack_alloc(8)
    store_i64(weights, @W_SPAN_UNALIGNED@, buffer_wrap_chunks(
        context, pages, mapped, span + 4, overlap, chunks, 4, chunk_count,
    ))
    store_i64(weights, @W_OVERLAP_WIDE@, buffer_wrap_chunks(
        context, pages, mapped, span, span, chunks, 4, chunk_count,
    ))
    store_i64(weights, @W_SPAN_TOO_LONG@, buffer_wrap_chunks(
        context, pages, mapped, max_length - max_length % page + page, 0,
        chunks, 4, chunk_count,
    ))
    store_i64(weights, @W_CAPACITY@, buffer_wrap_chunks(
        context, pages, mapped, span, overlap, chunks, 1, chunk_count,
    ))
    store_i64(weights, @W_CAPACITY_COUNT@, load_i64(chunk_count, 0))
    store_i64(weights, @W_WHOLE@, buffer_wrap_chunks(
        context, pages, mapped, 0, 0, chunks, 4, chunk_count,
    ))
    store_i64(weights, @W_WHOLE_COUNT@, load_i64(chunk_count, 0))
    whole = load_ptr(chunks, 0)
    if ptr_is_null(whole):
@WEIGHTS_BAIL@
    store_i64(weights, @W_WHOLE_AT@, ptr_to_int(
        buffer_contents(context, whole)) - ptr_to_int(pages))
    buffer_release(context, whole)
    store_i64(weights, @W_CHUNKS@, buffer_wrap_chunks(
        context, pages, mapped, span, overlap, chunks, 4, chunk_count,
    ))
    store_i64(weights, @W_CHUNK_COUNT@, load_i64(chunk_count, 0))
    chunk0 = load_ptr(chunks, 0)
    chunk1 = load_ptr(chunks, 8)
    if ptr_is_null(chunk0) or ptr_is_null(chunk1):
@WEIGHTS_BAIL@
    store_i64(weights, @W_CHUNK0_AT@, ptr_to_int(
        buffer_contents(context, chunk0)) - ptr_to_int(pages))
    store_i64(weights, @W_CHUNK1_AT@, ptr_to_int(
        buffer_contents(context, chunk1)) - ptr_to_int(pages))
    store_i64(weights, @W_CHUNK0_LENGTH@, buffer_length(context, chunk0))
    store_i64(weights, @W_CHUNK1_LENGTH@, buffer_length(context, chunk1))
    count: i64 = @COUNT@
    a_place = stack_alloc(@LOCATION_BYTES@)
    b_place = stack_alloc(@LOCATION_BYTES@)
    wide_place = stack_alloc(@LOCATION_BYTES@)
    store_i64(weights, @W_LOCATE_A@, chunk_locate(
        context, mapped, span, overlap, @A_AT@, count * 4, a_place,
    ))
    store_i64(weights, @W_A_CHUNK@, load_i64(a_place, @LOCATION_CHUNK@))
    store_i64(weights, @W_A_OFFSET@, load_i64(a_place, @LOCATION_OFFSET@))
    store_i64(weights, @W_LOCATE_B@, chunk_locate(
        context, mapped, span, overlap, @B_AT@, count * 4, b_place,
    ))
    store_i64(weights, @W_B_CHUNK@, load_i64(b_place, @LOCATION_CHUNK@))
    store_i64(weights, @W_B_OFFSET@, load_i64(b_place, @LOCATION_OFFSET@))
    store_i64(weights, @W_LOCATE_WIDE@, chunk_locate(
        context, mapped, span, overlap, 2 * page + 8192, 2 * page, wide_place,
    ))
    store_i64(weights, @W_LOCATE_PAST@, chunk_locate(
        context, mapped, span, overlap, mapped - 8, 16, wide_place,
    ))
    fd: i64 = open_file(cstr(@PATH@), 1, 0)
    if fd < 0:
@WEIGHTS_BAIL@
    value = stack_alloc(8)
    store_i32(value, 0, @A_NEW@)
    store_i64(weights, @W_WRITE_A@, pwrite_file(
        fd, value, 4, page + @A_AT@ + 5 * 4,
    ))
    store_i32(value, 0, @B_NEW@)
    store_i64(weights, @W_WRITE_B@, pwrite_file(
        fd, value, 4, page + @B_AT@ + 7 * 4,
    ))
    close(fd)
    target_slot = stack_alloc(8)
    buffer_create(context, count * 4, target_slot)
    target_buffer = load_ptr(target_slot, 0)
    if ptr_is_null(target_buffer):
@WEIGHTS_BAIL@
    target_data = buffer_contents(context, target_buffer)
    index: i64 = 0
    while index < count:
        store_i32(target_data, index * 4, 0)
        index = index + 1
    count_slot = stack_alloc(8)
    store_i32(count_slot, 0, count)
    bindings = calloc(4, @BINDING_BYTES@)
    store_i64(bindings, @B0_KIND@, @KIND_BUFFER@)
    store_i64(bindings, @B0_INDEX@, 0)
    store_ptr(bindings, @B0_POINTER@, load_ptr(
        chunks, load_i64(a_place, @LOCATION_CHUNK@) * 8,
    ))
    store_i64(bindings, @B0_EXTENT@, load_i64(a_place, @LOCATION_OFFSET@))
    store_i64(bindings, @B1_KIND@, @KIND_BUFFER@)
    store_i64(bindings, @B1_INDEX@, 1)
    store_ptr(bindings, @B1_POINTER@, load_ptr(
        chunks, load_i64(b_place, @LOCATION_CHUNK@) * 8,
    ))
    store_i64(bindings, @B1_EXTENT@, load_i64(b_place, @LOCATION_OFFSET@))
    store_i64(bindings, @B2_KIND@, @KIND_BUFFER@)
    store_i64(bindings, @B2_INDEX@, 2)
    store_ptr(bindings, @B2_POINTER@, target_buffer)
    store_i64(bindings, @B2_EXTENT@, 0)
    store_i64(bindings, @B3_KIND@, @KIND_BYTES@)
    store_i64(bindings, @B3_INDEX@, 3)
    store_ptr(bindings, @B3_POINTER@, count_slot)
    store_i64(bindings, @B3_EXTENT@, 4)
    grid = calloc(3, 8)
    threads = calloc(3, 8)
    store_i64(grid, 0, (count + width - 1) // width)
    store_i64(grid, 8, 1)
    store_i64(grid, 16, 1)
    store_i64(threads, 0, width)
    store_i64(threads, 8, 1)
    store_i64(threads, 16, 1)
    gate_slot = stack_alloc(8)
    done_slot = stack_alloc(8)
    event_create(context, gate_slot)
    event_create(context, done_slot)
    gate = load_ptr(gate_slot, 0)
    done = load_ptr(done_slot, 0)
    if ptr_is_null(gate) or ptr_is_null(done):
@WEIGHTS_BAIL@
    fence = calloc(1, @FENCE_BYTES@)
    store_ptr(fence, @FENCE_WAIT_EVENT@, gate)
    store_i64(fence, @FENCE_WAIT_VALUE@, 1)
    store_ptr(fence, @FENCE_SIGNAL_EVENT@, done)
    store_i64(fence, @FENCE_SIGNAL_VALUE@, 1)
    command_slot = stack_alloc(8)
    store_i64(weights, @W_DISPATCH@, dispatch_async(
        context, pipeline, bindings, 4, grid, threads, fence, command_slot,
    ))
    retire_bytes: i64 = @RETIRE_HEADER_BYTES@ + 3 * @RETIRE_ENTRY_BYTES@
    retire = calloc(1, retire_bytes)
    retire_init(retire, retire_bytes)
    store_i64(weights, @W_RECORD_CHUNK0@, release_after(
        context, retire, @KIND_OBJECT@, chunk0, 0, done, 1,
    ))
    store_i64(weights, @W_RECORD_CHUNK1@, release_after(
        context, retire, @KIND_OBJECT@, chunk1, 0, done, 1,
    ))
    store_i64(weights, @W_RECORD_PAGES@, release_after(
        context, retire, @KIND_PAGES@, pages, mapped, done, 1,
    ))
    released = stack_alloc(8)
    retire_sweep(context, retire, released)
    store_i64(weights, @W_EARLY_RELEASED@, load_i64(released, 0))
    store_i64(weights, @W_EARLY_PENDING@, load_i64(retire, @RETIRE_COUNT@))
    store_i64(weights, @W_SIGNAL@, event_signal(context, gate, 1))
    store_i64(weights, @W_DRAIN@, retire_wait(context, retire, 10000, released))
    store_i64(weights, @W_DRAIN_RELEASED@, load_i64(released, 0))
    store_i64(weights, @W_DRAIN_PENDING@, load_i64(retire, @RETIRE_COUNT@))
    store_i64(weights, @W_FINISH@, command_finish(
        context, load_ptr(command_slot, 0),
    ))
    emit(report, @REPORT_BYTES@)
    emit(weights, @WEIGHT_REPORT_BYTES@)
    emit(target_data, count * 4)
    event_release(context, done)
    event_release(context, gate)
    buffer_release(context, target_buffer)
    pipeline_release(context, pipeline)
    device_close(context)
    return 0
'''
    extra = {"W_" + name: str(index * 8) for name, index in WEIGHT.items()}
    stdout = _run_driver(
        tmp_path, body, SOURCE=repr(WEIGHTS_SOURCE),
        FUNCTION=repr("pcc_weights"), WEIGHTS_BAIL=WEIGHTS_BAIL,
        WEIGHT_WORDS=str(len(WEIGHT_WORDS)),
        WEIGHT_REPORT_BYTES=str(WEIGHT_REPORT_BYTES),
        PAGE=str(page), NBYTES=str(nbytes), COUNT=str(count),
        A_AT=str(a_at), B_AT=str(b_at),
        A_NEW=str(_f32_word(a_new)), B_NEW=str(_f32_word(b_new)),
        PATH=repr(str(path)), MISSING=repr(str(tmp_path / "missing.bin")),
        LOCATION_BYTES=str(abi.LOCATION_BYTES),
        LOCATION_CHUNK=str(abi.LOCATION_CHUNK),
        LOCATION_OFFSET=str(abi.LOCATION_OFFSET),
        **extra,
    )
    report = _report(stdout)
    if not _device_available(report):
        return
    assert report[REPORT_PIPELINE] == abi.STATUS_OK
    assert len(stdout) >= REPORT_BYTES + WEIGHT_REPORT_BYTES, len(stdout)
    words = struct.unpack_from("<%dq" % len(WEIGHT_WORDS), stdout, REPORT_BYTES)
    got = dict(zip(WEIGHT_WORDS, words))
    assert got["MAX_LENGTH"] >= 6 * page
    assert got["MAP_UNALIGNED"] == abi.STATUS_BAD_ARGUMENT
    assert got["MAP_PAST_END"] == abi.STATUS_BAD_ARGUMENT
    assert got["MAP_MISSING"] == abi.STATUS_FILE_UNAVAILABLE
    assert got["MAP"] == abi.STATUS_OK
    assert got["MAPPED"] == 6 * page
    assert got["SPAN_UNALIGNED"] == abi.STATUS_BAD_ARGUMENT
    assert got["OVERLAP_WIDE"] == abi.STATUS_BAD_ARGUMENT
    assert got["SPAN_TOO_LONG"] == abi.STATUS_BAD_ARGUMENT
    assert got["CAPACITY"] == abi.STATUS_BAD_ARGUMENT
    assert got["CAPACITY_COUNT"] == 2
    # Span 0 is the device maximum, which holds the whole mapping.
    assert (got["WHOLE"], got["WHOLE_COUNT"], got["WHOLE_AT"]) == (abi.STATUS_OK, 1, 0)
    # No copy: each chunk's contents are the mapped pages at its start.
    assert (got["CHUNKS"], got["CHUNK_COUNT"]) == (abi.STATUS_OK, 2)
    assert (got["CHUNK0_AT"], got["CHUNK1_AT"]) == (0, 3 * page)
    assert (got["CHUNK0_LENGTH"], got["CHUNK1_LENGTH"]) == (4 * page, 3 * page)
    assert (got["LOCATE_A"], got["A_CHUNK"], got["A_OFFSET"]) == (
        abi.STATUS_OK, 0, a_at,
    )
    assert (got["LOCATE_B"], got["B_CHUNK"], got["B_OFFSET"]) == (
        abi.STATUS_OK, 1, b_at - 3 * page,
    )
    assert got["LOCATE_WIDE"] == abi.STATUS_BAD_ARGUMENT
    assert got["LOCATE_PAST"] == abi.STATUS_BAD_ARGUMENT
    assert (got["WRITE_A"], got["WRITE_B"]) == (4, 4)
    assert got["DISPATCH"] == abi.STATUS_OK
    assert (got["RECORD_CHUNK0"], got["RECORD_CHUNK1"], got["RECORD_PAGES"]) == (
        abi.STATUS_OK, abi.STATUS_OK, abi.STATUS_OK,
    )
    # The GPU is held at the gate: nothing may be released yet.
    assert (got["EARLY_RELEASED"], got["EARLY_PENDING"]) == (0, 3)
    assert got["SIGNAL"] == abi.STATUS_OK
    assert (got["DRAIN"], got["DRAIN_RELEASED"], got["DRAIN_PENDING"]) == (
        abi.STATUS_OK, 3, 0,
    )
    assert got["FINISH"] == abi.STATUS_OK
    payload = stdout[REPORT_BYTES + WEIGHT_REPORT_BYTES:]
    a_base, b_base = a_at // 4, b_at // 4
    oracle = tuple(
        _f32(weights[a_base + i] * 2.0 + weights[b_base + i]) for i in range(count)
    )
    result = struct.unpack("<%df" % count, payload)
    assert result[5] == _f32(a_new * 2.0 + weights[b_base + 5])
    assert result[7] == _f32(weights[a_base + 7] * 2.0 + b_new)
    assert result == oracle


# --- waits visible to the caller's runtime ------------------------------------

# Counting hooks: enters, leaves, null frames, token sum, nesting faults, depth.
WAIT_HOOKS = '''
define_global_i64_array("pcc_test_wait_counts", 0, 0, 0, 0, 0, 0)


@c_abi_export("pcc_test_wait_enter")
def wait_enter(frame) -> i64:
    counts = global_addr("pcc_test_wait_counts")
    store_i64(counts, 0, load_i64(counts, 0) + 1)
    if ptr_is_null(frame):
        store_i64(counts, 16, load_i64(counts, 16) + 1)
    if load_i64(counts, 40) != 0:
        store_i64(counts, 32, load_i64(counts, 32) + 1)
    store_i64(counts, 40, 1)
    return 77


@c_abi_export("pcc_test_wait_leave")
def wait_leave(token: i64) -> i64:
    counts = global_addr("pcc_test_wait_counts")
    store_i64(counts, 8, load_i64(counts, 8) + 1)
    store_i64(counts, 24, load_i64(counts, 24) + token)
    if load_i64(counts, 40) != 1:
        store_i64(counts, 32, load_i64(counts, 32) + 1)
    store_i64(counts, 40, 0)
    return 0
'''

HOOK_COUNT_WORDS = 6
HOOK_REPORT_WORDS = 10 + 2 * HOOK_COUNT_WORDS
HOOK_REPORT_BYTES = HOOK_REPORT_WORDS * 8
(
    HOOK_HALF, HOOK_SET, HOOK_SYNC, HOOK_ASYNC, HOOK_EARLY_WAIT, HOOK_SIGNAL,
    HOOK_FINISH, HOOK_REACHED_WAIT, HOOK_CLEAR, HOOK_SYNC_CLEARED,
) = range(10)
HOOK_COUNTS = 10
HOOK_COUNTS_AFTER = HOOK_COUNTS + HOOK_COUNT_WORDS


@_needs_arm64_darwin
def test_blocking_waits_run_between_the_context_wait_hooks(tmp_path):
    # Three calls block: a synchronous dispatch, a wait for a value the GPU
    # cannot reach while a host gate holds it, and finishing that command.
    # A wait for a value already reached does not block and runs no hook, and
    # cleared hooks run no more.
    count = 512
    copy_counts = "".join(
        f"    store_i64(hooks, (@AT@ + {word}) * 8, load_i64(counts, {word * 8}))\n"
        for word in range(HOOK_COUNT_WORDS)
    )
    body = PIPELINE_STEP + BUFFER_STEP + '''
    hooks = calloc(@HOOK_REPORT_WORDS@, 8)
    counts = global_addr("pcc_test_wait_counts")
    enter = raw_address(function_addr("pcc_test_wait_enter"))
    leave = raw_address(function_addr("pcc_test_wait_leave"))
    store_i64(hooks, @H_HALF@, set_wait_hooks(context, enter, null()))
    store_i64(hooks, @H_SET@, set_wait_hooks(context, enter, leave))
    store_i64(grid, 0, (count + width - 1) // width)
    store_i64(threads, 0, width)
    store_i64(hooks, @H_SYNC@, dispatch_sync(
        context, pipeline, bindings, 3, grid, threads,
    ))
    gate_slot = stack_alloc(8)
    done_slot = stack_alloc(8)
    event_create(context, gate_slot)
    event_create(context, done_slot)
    gate = load_ptr(gate_slot, 0)
    done = load_ptr(done_slot, 0)
    if ptr_is_null(gate) or ptr_is_null(done):
        emit(report, @REPORT_BYTES@)
        emit(hooks, @HOOK_REPORT_BYTES@)
        return 0
    fence = calloc(1, @FENCE_BYTES@)
    store_ptr(fence, @FENCE_WAIT_EVENT@, gate)
    store_i64(fence, @FENCE_WAIT_VALUE@, 1)
    store_ptr(fence, @FENCE_SIGNAL_EVENT@, done)
    store_i64(fence, @FENCE_SIGNAL_VALUE@, 1)
    command_slot = stack_alloc(8)
    store_i64(hooks, @H_ASYNC@, dispatch_async(
        context, pipeline, bindings, 3, grid, threads, fence, command_slot,
    ))
    store_i64(hooks, @H_EARLY_WAIT@, event_wait(context, done, 1, 50))
    store_i64(hooks, @H_SIGNAL@, event_signal(context, gate, 1))
    store_i64(hooks, @H_FINISH@, command_finish(
        context, load_ptr(command_slot, 0),
    ))
    store_i64(hooks, @H_REACHED_WAIT@, event_wait(context, done, 1, 50))
@COPY_BEFORE@
    store_i64(hooks, @H_CLEAR@, set_wait_hooks(context, null(), null()))
    store_i64(hooks, @H_SYNC_CLEARED@, dispatch_sync(
        context, pipeline, bindings, 3, grid, threads,
    ))
@COPY_AFTER@
    emit(report, @REPORT_BYTES@)
    emit(hooks, @HOOK_REPORT_BYTES@)
    emit(target_data, nbytes)
    event_release(context, done)
    event_release(context, gate)
    buffer_release(context, target_buffer)
    buffer_release(context, source_buffer)
    pipeline_release(context, pipeline)
    device_close(context)
    return 0
'''
    names = {
        "H_HALF": HOOK_HALF, "H_SET": HOOK_SET, "H_SYNC": HOOK_SYNC,
        "H_ASYNC": HOOK_ASYNC, "H_EARLY_WAIT": HOOK_EARLY_WAIT,
        "H_SIGNAL": HOOK_SIGNAL, "H_FINISH": HOOK_FINISH,
        "H_REACHED_WAIT": HOOK_REACHED_WAIT, "H_CLEAR": HOOK_CLEAR,
        "H_SYNC_CLEARED": HOOK_SYNC_CLEARED,
    }
    stdout = _run_driver(
        tmp_path, body, SOURCE=repr(PROBE_SOURCE), FUNCTION=repr("pcc_probe"),
        COUNT=str(count), FILL=RAMP_FILL, DRIVER_GLOBALS=WAIT_HOOKS,
        COPY_BEFORE=copy_counts.replace("@AT@", str(HOOK_COUNTS)),
        COPY_AFTER=copy_counts.replace("@AT@", str(HOOK_COUNTS_AFTER)),
        HOOK_REPORT_WORDS=str(HOOK_REPORT_WORDS),
        HOOK_REPORT_BYTES=str(HOOK_REPORT_BYTES),
        **{key: str(value * 8) for key, value in names.items()},
    )
    report = _report(stdout)
    if not _device_available(report):
        return
    assert report[REPORT_PIPELINE] == abi.STATUS_OK
    assert len(stdout) >= REPORT_BYTES + HOOK_REPORT_BYTES, len(stdout)
    hooks = struct.unpack_from("<%dq" % HOOK_REPORT_WORDS, stdout, REPORT_BYTES)
    assert hooks[HOOK_HALF] == abi.STATUS_BAD_ARGUMENT
    assert hooks[HOOK_SET] == abi.STATUS_OK
    assert hooks[HOOK_SYNC] == abi.STATUS_OK
    assert hooks[HOOK_ASYNC] == abi.STATUS_OK
    assert hooks[HOOK_EARLY_WAIT] == abi.STATUS_EVENT_TIMEOUT
    assert hooks[HOOK_SIGNAL] == abi.STATUS_OK
    assert hooks[HOOK_FINISH] == abi.STATUS_OK
    assert hooks[HOOK_REACHED_WAIT] == abi.STATUS_OK
    assert hooks[HOOK_CLEAR] == abi.STATUS_OK
    assert hooks[HOOK_SYNC_CLEARED] == abi.STATUS_OK
    # enters, leaves, null frames, token sum, nesting faults, open depth
    expected = (3, 3, 0, 3 * 77, 0, 0)
    assert hooks[HOOK_COUNTS:HOOK_COUNTS + HOOK_COUNT_WORDS] == expected
    assert hooks[HOOK_COUNTS_AFTER:HOOK_COUNTS_AFTER + HOOK_COUNT_WORDS] == expected
    payload = stdout[REPORT_BYTES + HOOK_REPORT_BYTES:]
    oracle = tuple(((i * 7 + 5) * 3 + 1) & 0xFFFFFFFF for i in range(count))
    assert struct.unpack("<%dI" % count, payload) == oracle
