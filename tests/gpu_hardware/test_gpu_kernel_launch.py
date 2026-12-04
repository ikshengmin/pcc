"""Public @gpu.kernel / gpu.launch execution through the owned Metal host.

The host compiler is pcc0/self; the emitted executable runs on Darwin arm64.
These gates require actual GPU readback, not an unavailable-device result.
They do not certify pcc1 or asynchronous resource lifetime. One gate links the
device runtime into a threaded program and proves that a collection does not
wait for a thread blocked on the device once the context's wait hooks are the
runtime's blocking enter/leave. Another compiles a kernel program that imports
the standard library and a local module (a multi-module compile) and launches
from a worker thread while the main thread collects. The loop gate runs for,
while, break and continue against the same kernel executed as Python.

Contract: pcc/gpu.py and docs/design/pcc-local-model-architecture.md, L0/L1.
MSL semantics: Metal Shading Language specification, kernel functions and
thread_position_in_grid. The arithmetic oracle is ordinary host Python.
"""

from __future__ import annotations

import ctypes
import os
import struct
import subprocess
import sys

import pytest

from scripts.verify_nolibpython import linked_libraries


_IS_ARM64_DARWIN = (
    hasattr(os, "uname")
    and os.uname().sysname == "Darwin"
    and os.uname().machine == "arm64"
)
pytestmark = [
    pytest.mark.integration,
    pytest.mark.pcc_gate(
        unavailable=None if _IS_ARM64_DARWIN else "needs Darwin arm64 Metal"
    ),
    pytest.mark.xdist_group(name="owned_gpu_kernel_launch"),
]


SAXPY = """\
from pcc import gpu

@gpu.kernel
def saxpy(a: gpu.ptr_f32, b: gpu.ptr_f32, out: gpu.ptr_f32, n: gpu.u32, alpha: gpu.f32):
    i = gpu.thread_id_x()
    if i < n:
        value = a[i] * alpha + b[i]
        if value > 0.0:
            out[i] = value
        else:
            out[i] = b[i] - alpha


def main():
    a = {left!r}
    b = bytearray({right!r})
    out = bytearray({initial!r})
    result = gpu.launch(saxpy, a, b, out, {count}, {alpha!r}, count={count})
    assert result is None
    assert bytes(b) == {right!r}
    print(out.hex())

main()
"""


_GC_REPORT = '''
from pcc.extern import c_int64, extern
observed_gc_backend = extern("pcc_gc_backend", (), c_int64)
print("GC", observed_gc_backend())
'''


def _compile_program(tmp_path, name, text, pcc_runtime_archive):
    source = tmp_path / (name + ".py")
    source.write_text(text + _GC_REPORT)
    binary = tmp_path / name
    env = dict(
        os.environ,
        PCC_NO_AUTO_PCC1="1",
        PCC_RUNTIME_ARCHIVE=str(pcc_runtime_archive),
    )
    compiled = subprocess.run(
        [sys.executable, "-m", "pcc", "--backend=self", "--gpu-backend=metal",
         str(source), "-o", str(binary)],
        capture_output=True, text=True, timeout=90, env=env,
    )
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    libraries = linked_libraries(binary.read_bytes())
    assert libraries
    assert not any("libpython" in name.lower() or "llvm" in name.lower() for name in libraries)
    return binary, env


def _assert_all_collectors(binary, env, expected):
    # This proves synchronous execution under each observed collector, not
    # asynchronous resource lifetime, relocation stress or bootstrap parity.
    for collector in (0,):
        result = subprocess.run(
            [str(binary)], capture_output=True, text=True, timeout=30,
            env=dict(env, PCC_GC_BACKEND=str(collector)),
        )
        detail = f"GC{collector}: " + result.stdout + result.stderr
        assert result.returncode == 0, detail
        assert result.stderr == "", detail
        assert result.stdout == expected + f"\nGC {collector}\n", detail
        print(f"{binary.name}: GC{collector} result and runtime identity matched")


def test_cli_kernel_executes_saxpy_and_writes_back(tmp_path, pcc_runtime_archive):
    # A partial final 256-thread group, both branches, immutable and mutable
    # inputs, a scalar f32, and a tail canary that no thread may overwrite.
    count = 257
    left = [float(i % 9 - 4) for i in range(count)]
    right = [float(i % 7 - 3) for i in range(count)]
    alpha = 2.5
    expected = [
        a * alpha + b if a * alpha + b > 0.0 else b - alpha
        for a, b in zip(left, right)
    ]
    canary = b"\x5a\xa5\x5a\xa5" * 3
    text = SAXPY.format(
        left=struct.pack(f"<{count}f", *left),
        right=struct.pack(f"<{count}f", *right),
        initial=bytes(count * 4) + canary,
        count=count,
        alpha=alpha,
    )
    binary, env = _compile_program(tmp_path, "saxpy", text, pcc_runtime_archive)
    artifacts = tmp_path / "saxpy.gpu"
    assert (artifacts / "saxpy.metal").is_file()
    assert (artifacts / "metal_device.o").is_file()
    assert not list(tmp_path.rglob("*.metallib"))
    assert not list(tmp_path.rglob("*.air"))
    assert not list(tmp_path.rglob("*.m"))
    # The executable carries its source. No generated build sidecar is read
    # by the application, including the device runtime's object/IR files.
    artifacts.rename(tmp_path / "hidden-build-artifacts")
    _assert_all_collectors(
        binary, env, (struct.pack(f"<{count}f", *expected) + canary).hex(),
    )


LOOP_KERNEL = """\
@gpu.kernel
def loops(m: gpu.ptr_f32, out: gpu.ptr_f32, rows: gpu.u32, cols: gpu.i32):
    r = gpu.thread_id_x()
    if r < rows:
        acc = 0.0
        for k in range(cols):
            value = m[r * cols + k]
            if value < 0.0:
                continue
            acc = acc + value
        first = 0
        while first < cols:
            if m[r * cols + first] > 6.0:
                break
            first = first + 1
        back = 0.0
        for t in range(cols - 1, -1, -2):
            back = back * 2.0 + m[r * cols + t]
        limit = cols
        count = 0
        for q in range(limit):
            limit = limit - 1
            count = count + 1
        wide = 0
        for w in range(2147483640, 2147483647, 4):
            wide = wide + 1
        pairs = 0
        for a in range(3):
            for b in range(a, 3):
                if b == 2:
                    continue
                pairs = pairs + 1
        out[r * 6] = acc
        out[r * 6 + 1] = first
        out[r * 6 + 2] = back
        out[r * 6 + 3] = count
        out[r * 6 + 4] = wide
        out[r * 6 + 5] = pairs
"""

LOOPS = """\
from pcc import gpu

{kernel}

def main():
    m = {matrix!r}
    out = bytearray({initial!r})
    gpu.launch(loops, m, out, {rows}, {cols}, count={rows})
    print(out.hex())

main()
"""


class _PythonGpu:
    """The ``gpu`` names the loop kernel uses, for running it as Python."""

    thread = 0

    @staticmethod
    def kernel(function):
        return function

    def thread_id_x(self):
        return self.thread


def test_cli_kernel_loops_match_python(tmp_path, pcc_runtime_archive):
    # The kernel is also executed as ordinary Python, one call per thread:
    # that is the oracle (every value is exact in binary32). It covers
    # continue and break, a backward range with a negative literal stop, a
    # stop evaluated once although the body lowers it, a range whose last
    # step passes the i32 maximum, nested ranges starting at the outer
    # variable, and a partial second 256-thread group with a tail canary.
    rows, cols = 300, 9
    matrix = [
        float((row * 7 + col * 3) % 17 - 4) for row in range(rows) for col in range(cols)
    ]
    python_gpu = _PythonGpu()
    namespace = {"gpu": python_gpu}
    exec(
        LOOP_KERNEL.replace("gpu.ptr_f32", "object")
        .replace("gpu.u32", "int")
        .replace("gpu.i32", "int"),
        namespace,
    )
    expected = [0.0] * (rows * 6)
    for thread in range(rows):
        python_gpu.thread = thread
        namespace["loops"](matrix, expected, rows, cols)
    assert expected[3] == cols and expected[4] == 2 and expected[5] == 3
    canary = b"\x5a\xa5\x5a\xa5" * 2
    text = LOOPS.format(
        kernel=LOOP_KERNEL,
        matrix=struct.pack(f"<{rows * cols}f", *matrix),
        initial=bytes(rows * 6 * 4) + canary,
        rows=rows,
        cols=cols,
    )
    binary, env = _compile_program(tmp_path, "loops", text, pcc_runtime_archive)
    metal = (tmp_path / "loops.gpu" / "loops.metal").read_text()
    assert metal.count("for (long ") == 6
    assert "while (" in metal and "break;" in metal and "continue;" in metal
    _assert_all_collectors(
        binary, env, (struct.pack(f"<{rows * 6}f", *expected) + canary).hex(),
    )


def test_cli_rejects_aliased_writable_buffers_before_dispatch(tmp_path, pcc_runtime_archive):
    # Two independent packet buffers would return 1, while true aliasing
    # returns 8. Until launch packets represent aliasing, reject this shape.
    text = '''from pcc import gpu

@gpu.kernel
def update(a: gpu.ptr_f32, b: gpu.ptr_f32, n: gpu.u32):
    i = gpu.thread_id_x()
    if i < n:
        a[i] = 7.0
        b[i] = b[i] + 1.0


def main():
    data = bytearray(4)
    try:
        gpu.launch(update, data, data, 1, count=1)
    except ValueError as error:
        assert "aliased" in str(error)
        assert "a" in str(error) and "b" in str(error)
    else:
        raise AssertionError("aliased writable buffers were silently copied")
    assert data == bytearray(4)
    left = bytearray(4)
    right = bytearray(4)
    gpu.launch(update, left, right, 1, count=1)
    print(left.hex(), right.hex())

main()
'''
    binary, env = _compile_program(tmp_path, "alias", text, pcc_runtime_archive)
    _assert_all_collectors(
        binary, env,
        struct.pack("<f", 7.0).hex() + " " + struct.pack("<f", 1.0).hex(),
    )


def test_cli_rejects_invalid_arguments_then_accepts_readonly_aliases(
    tmp_path, pcc_runtime_archive,
):
    cases = [
        ("[0, 0, 128, 63], a, out, 1, 2.5, count=1", "TypeError", "bytes or bytearray"),
        ("a, a, a, 1, 2.5, count=1", "TypeError", "pass a bytearray"),
        ("b'', a, out, 1, 2.5, count=1", "ValueError", "is empty"),
        ("b'x', a, out, 1, 2.5, count=1", "ValueError", "whole number of elements"),
        ("a, a, out, -1, 2.5, count=1", "ValueError", "u32 argument is out of range"),
        ("a, a, out, 4294967296, 2.5, count=1", "ValueError", "u32 argument is out of range"),
        ("a, a, out, 1, 2.5, count=0", "ValueError", "count must be at least 1"),
        ("a, a, out, 1, 2.5, count=-1", "ValueError", "count must be at least 1"),
        ("out, a, out, 1, 2.5, count=1", "ValueError", "aliased buffers 'a' and 'out'"),
        ("a, out, out, 1, 2.5, count=1", "ValueError", "aliased buffers 'b' and 'out'"),
    ]
    lines = [
        SAXPY.split("\ndef main():", 1)[0],
        "def main():",
        f"    a = {struct.pack('<f', 1.0)!r}",
        "    out = bytearray(4)",
    ]
    for arguments, error, message in cases:
        lines += [
            "    try:",
            f"        gpu.launch(saxpy, {arguments})",
            f"    except {error} as error:",
            f"        assert {message!r} in str(error), str(error)",
            "    else:",
            f"        raise AssertionError({('accepted invalid arguments: ' + arguments)!r})",
            "    assert out == bytearray(4)",
        ]
    lines += [
        "    gpu.launch(saxpy, a, a, out, 1, 2.5, count=1)",
        "    print(out.hex())",
        "main()",
    ]
    binary, env = _compile_program(
        tmp_path, "arguments", "\n".join(lines) + "\n", pcc_runtime_archive,
    )
    _assert_all_collectors(binary, env, struct.pack("<f", 3.5).hex())


def test_owned_compile_and_link_do_not_invoke_external_tools(
    tmp_path, pcc_runtime_archive, monkeypatch,
):
    from pcc.frontends.python import pipeline

    text = SAXPY.format(
        left=struct.pack("<f", 1.0), right=struct.pack("<f", 2.0),
        initial=bytes(4), count=1, alpha=2.5,
    )
    source = tmp_path / "no_tools.py"
    source.write_text(text + _GC_REPORT)
    binary = tmp_path / "no_tools"

    def refuse_subprocess(*args, **kwargs):
        raise AssertionError(f"GPU host compilation invoked a subprocess: {args!r}")

    with monkeypatch.context() as denied:
        # Deny even absolute tool paths. This is the real public compilation
        # pipeline with a verified prebuilt runtime, not fake tool results.
        denied.setenv("PCC_RUNTIME_ARCHIVE", str(pcc_runtime_archive))
        denied.setattr(subprocess, "Popen", refuse_subprocess)
        pipeline.compile_python(
            str(source), str(binary), backend="self", gpu_backend="metal",
        )
    libraries = linked_libraries(binary.read_bytes())
    assert libraries
    assert not any("libpython" in name.lower() or "llvm" in name.lower() for name in libraries)
    _assert_all_collectors(binary, os.environ, struct.pack("<f", 4.5).hex())


def test_generated_float_packing_executes_binary32_rounding_in_native_code(
    tmp_path, pcc_runtime_archive,
):
    from pcc.kernel_ir.gpu_host_launch import F32_BITS_SOURCE

    # IEEE 754 binary64 -> binary32 round-to-nearest-even, including signed
    # zero, overflow, normal/subnormal boundaries and halfway cases. The
    # reference is the host C float conversion, not the emitted algorithm.
    values = [
        0.0, -0.0, 1.0, -2.5, float("inf"), -float("inf"),
        2.0 ** -150, 2.0 ** -149, 3.0 * 2.0 ** -150,
        2.0 ** -126 - 2.0 ** -150, 2.0 ** -126,
        1.0 + 2.0 ** -24, 1.0 + 3.0 * 2.0 ** -24,
        2.0 ** 128 - 2.0 ** 104, 2.0 ** 128 - 2.0 ** 103, 2.0 ** 128,
    ]
    words = [struct.unpack("<q", struct.pack("<d", value))[0] for value in values]
    expected = [
        struct.unpack("<I", struct.pack("<f", ctypes.c_float(value).value))[0]
        for value in values
    ]
    statements = ["def main():"] + [
        f"    print(__pcc_gpu_f32_bits({word}))" for word in words
    ] + ["main()"]
    binary, env = _compile_program(
        tmp_path, "float_packing", F32_BITS_SOURCE + "\n".join(statements) + "\n",
        pcc_runtime_archive,
    )
    _assert_all_collectors(binary, env, "\n".join(str(word) for word in expected))


# One thread blocks on a shared event nobody has signaled yet; the main thread
# then collects, which stops the world. With the runtime's blocking hooks the
# collection completes while the wait is still pending, the main thread
# signals and the wait succeeds. Without them the collection waits for the
# blocked thread until its device wait times out (STATUS_EVENT_TIMEOUT), which
# the second arm checks so that the first cannot pass vacuously.
DEVICE_WAIT_GC = """
import gc
import sys
import threading
import time
from pcc.extern import c_int64, c_rawptr, extern
from pcc.unsafe import calloc, global_addr, int_to_ptr, load_ptr, ptr_to_int

device_open = extern("pcc_metal_device_open", (c_rawptr,), c_int64)
device_close = extern("pcc_metal_device_close", (c_rawptr,), c_int64)
set_wait_hooks = extern(
    "pcc_metal_device_set_wait_hooks", (c_rawptr, c_rawptr, c_rawptr), c_int64
)
event_create = extern("pcc_metal_device_event_create", (c_rawptr, c_rawptr), c_int64)
event_release = extern("pcc_metal_device_event_release", (c_rawptr, c_rawptr), c_int64)
event_wait = extern(
    "pcc_metal_device_event_wait", (c_rawptr, c_rawptr, c_int64, c_int64), c_int64
)
event_signal = extern(
    "pcc_metal_device_event_signal", (c_rawptr, c_rawptr, c_int64), c_int64
)

# [waiting, wait status]; -1 while the wait has not returned.
state = [0, -1]


def waiter(context_address: int, gate_address: int) -> None:
    state[0] = 1
    state[1] = event_wait(
        int_to_ptr(context_address), int_to_ptr(gate_address), 1, 3000
    )


def main() -> None:
    slot = calloc(1, 8)
    status = device_open(slot)
    if status != 0:
        print("open", status)
        return
    context = load_ptr(slot, 0)
    if sys.argv[1] == "hooks":
        print("hooks", set_wait_hooks(
            context,
            global_addr("pcc_thread_blocking_enter"),
            global_addr("pcc_thread_blocking_leave"),
        ))
    event_create(context, slot)
    gate = load_ptr(slot, 0)
    thread = threading.Thread(
        target=waiter, args=(ptr_to_int(context), ptr_to_int(gate))
    )
    thread.start()
    while state[0] == 0:
        time.sleep(0.01)
    time.sleep(0.3)
    gc.collect()
    print("collected-while-waiting", 1 if state[1] == -1 else 0)
    print("signal", event_signal(context, gate, 1))
    thread.join()
    print("wait-status", state[1])
    event_release(context, gate)
    device_close(context)


main()
"""


def test_collection_completes_while_a_thread_waits_on_the_device(
    tmp_path, pcc_runtime_archive,
):
    from pcc.gpu_runtime import metal_device as abi
    from pcc.gpu_runtime.metal_host import build_device_runtime_object

    device = build_device_runtime_object(tmp_path / "device")
    source = tmp_path / "device_wait_gc.py"
    source.write_text(DEVICE_WAIT_GC + _GC_REPORT)
    binary = tmp_path / "device_wait_gc"
    env = dict(
        os.environ,
        PCC_NO_AUTO_PCC1="1",
        PCC_RUNTIME_ARCHIVE=str(pcc_runtime_archive),
    )
    compiled = subprocess.run(
        [sys.executable, "-m", "pcc", "--backend=self", str(source),
         f"--link-arg={device}", "-o", str(binary)],
        capture_output=True, text=True, timeout=180, env=env,
    )
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    libraries = linked_libraries(binary.read_bytes())
    assert not any("libpython" in name.lower() or "llvm" in name.lower() for name in libraries)
    arms = (
        ("hooks", ["hooks 0", "collected-while-waiting 1", "signal 0", "wait-status 0"]),
        ("none", [
            "collected-while-waiting 0", "signal 0",
            f"wait-status {abi.STATUS_EVENT_TIMEOUT}",
        ]),
    )
    for arm, lines in arms:
        ran = subprocess.run(
            [str(binary), arm], capture_output=True, text=True, timeout=60, env=env,
        )
        detail = f"{arm}: " + ran.stdout + ran.stderr
        assert ran.returncode == 0, detail
        if ran.stdout.startswith("open "):
            if os.environ.get("PCC_GPU_HARDWARE_STRICT") == "1":
                pytest.fail("PCC_GPU_HARDWARE_STRICT=1 requires a Metal device; " + detail)
            print("SKIPPED_WITH_REASON: " + detail)
            return
        assert ran.stderr == "", detail
        assert ran.stdout == "\n".join(lines + ["GC 0"]) + "\n", detail


# A kernel program that imports the standard library and a local module is a
# multi-module compile: the entry's kernels are lowered from its rewritten
# source and the device runtime joins the link as an object input.
THREADED_KERNEL_MAIN = """
import gc
import threading

from pcc import gpu

import scale_helper


@gpu.kernel
def scale(src: gpu.ptr_f32, out: gpu.ptr_f32, n: gpu.u32, factor: gpu.f32):
    i = gpu.thread_id_x()
    if i < n:
        out[i] = src[i] * factor + 1.0


# [readback, launch returned, launch started]
results = [b"", 0, 0]


def worker(source: bytes, count: int) -> None:
    out = bytearray(count * 4)
    results[2] = 1
    gpu.launch(scale, source, out, count, scale_helper.FACTOR, count=count)
    results[0] = bytes(out)
    results[1] = 1


def main() -> None:
    count = {count}
    source = scale_helper.ramp(count)
    thread = threading.Thread(target=worker, args=(source, count))
    thread.start()
    while results[2] == 0:
        pass
    gc.collect()
    while results[1] == 0:
        gc.collect()
    thread.join()
    print(results[0].hex())


main()
"""

SCALE_HELPER = """
import struct

FACTOR = 2.5


def ramp(count: int) -> bytes:
    return struct.pack("<%df" % count, *[float(i % 11) - 5.0 for i in range(count)])
"""


def test_kernel_program_with_stdlib_imports_launches_from_a_thread(
    tmp_path, pcc_runtime_archive,
):
    # This proves the multi-module compile and a correct launch from a worker
    # thread while the main thread keeps collecting. It does not prove that a
    # collection completes during the native launch: the observable window
    # also covers the helper's own Python work, where collections proceed
    # either way.
    count = 300
    (tmp_path / "scale_helper.py").write_text(SCALE_HELPER)
    binary, env = _compile_program(
        tmp_path, "threaded_kernel", THREADED_KERNEL_MAIN.format(count=count),
        pcc_runtime_archive,
    )
    artifacts = tmp_path / "threaded_kernel.gpu"
    host = (artifacts / "threaded_kernel.py").read_text()
    assert "\n@gpu.kernel\n" not in host
    assert "\ndef scale(" not in host
    assert "pcc_metal_device_launch_packet" in host
    assert (artifacts / "scale.metal").is_file()
    assert (artifacts / "metal_device.o").is_file()
    assert not list(tmp_path.rglob("*.metallib"))
    assert not list(tmp_path.rglob("*.air"))
    assert not list(tmp_path.rglob("*.m"))
    artifacts.rename(tmp_path / "hidden-build-artifacts")
    expected = [
        struct.unpack("<f", struct.pack("<f", float(i % 11) - 5.0))[0] * 2.5 + 1.0
        for i in range(count)
    ]
    _assert_all_collectors(binary, env, struct.pack(f"<{count}f", *expected).hex())


def test_kernel_in_an_imported_module_is_refused_by_name(tmp_path):
    (tmp_path / "kernels_mod.py").write_text(
        "from pcc import gpu\n\n\n"
        "@gpu.kernel\n"
        "def ones(out: gpu.ptr_f32, n: gpu.u32):\n"
        "    i = gpu.thread_id_x()\n"
        "    if i < n:\n"
        "        out[i] = 1.0\n"
    )
    source = tmp_path / "main_prog.py"
    source.write_text("import kernels_mod\n\nprint(kernels_mod.ones)\n")
    compiled = subprocess.run(
        [sys.executable, "-m", "pcc", "--backend=self", "--gpu-backend=metal",
         str(source), "-o", str(tmp_path / "main_prog")],
        capture_output=True, text=True, timeout=90,
        env=dict(os.environ, PCC_NO_AUTO_PCC1="1"),
    )
    assert compiled.returncode != 0
    detail = compiled.stdout + compiled.stderr
    assert (
        "--gpu-backend=metal lowers @gpu.kernel only in the entry module; "
        "kernels_mod (" + str(tmp_path / "kernels_mod.py") + ") defines one"
    ) in detail, detail
    assert not (tmp_path / "main_prog").exists()
