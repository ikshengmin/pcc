from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

from pcc.frontends.python import pipeline
from pcc.frontends.python.codegen.runtime_abi import FREESTANDING_GC_RUNTIME_GLOBALS


REPO_ROOT = Path(__file__).resolve().parents[2]
RUNTIME_DIR = REPO_ROOT / "pcc" / "runtime"
STRICT_SOURCE = RUNTIME_DIR / "py" / "freestanding_gc_public_collection.py"
MANAGED_SOURCE = RUNTIME_DIR / "py" / "py_gc_backend.py"
MAKEFILE = RUNTIME_DIR / "Makefile"

OWNED_SYMBOLS = {
    "pcc_gc_is_cms_worker",
    "pcc_gc_begin_explicit_tracing_collect",
    "pcc_gc_collect_tracing",
    "pcc_gc_config_ensure",
    "pcc_gc_config_parse_env_i32",
    "pcc_gc_end_explicit_tracing_collect",
    "pcc_gc_has_tracing_sweep",
    "pcc_gc_maybe_start_cms_worker",
    "pcc_gc_cms_worker_main_py",
    "pcc_gc_config_abort_bad_backend",
    "pcc_gc_config_parse_backend",
}
OWNED_TLS_GLOBALS = {"pcc_gc_cms_worker_current"}
RAW_FUNCTION_IMPORTS = {
    # The collector thread frees deferred dead objects before any new mark.
    "pcc_gc_concurrent_sweep_slice",
    "pcc_gc_scalar_sweep_drain",
    "pcc_gc_deferred_free_worker_drain",
    "pcc_gc_refresh_read_barrier",
    # The first allocation fixes the configuration under the graph lock.
    "pcc_py_gc_minor_graph_lock",
    "pcc_py_gc_minor_graph_unlock",
    # gc.collect() advances GC4's empty-page quarantine after deallocators.
    "pcc_gc_backend4_remap_and_retire_stopped_world",
    # The collector thread begins a cycle once debt reaches the threshold
    # and marks in fixed batches.
    "pcc_gc_tracing_debt_threshold",
    # The collector thread discharges the debt it traced (d58306406).
    "pcc_gc_tracing_discharge_debt",
    "pcc_gc_tracing_has_sweep_candidate",
    "pcc_gc_tracing_step_cycle",
    # Traced gray work hands the final remark to a mutator.
    "pcc_gc_gray_count_load_acquire",
    "pcc_gc_tracing_sweep_unreachable",
    "pcc_platform_getenv",
    "pcc_platform_abort",
    "pcc_platform_write",
    "pcc_platform_sleep_ns",
    "pcc_resume_world",
    "pcc_stop_the_world",
    "pcc_threads_enabled",
    "pcc_thread_start",
    "pcc_thread_safepoint_gate",
    "pcc_thread_enable_conservative_roots",
}
RAW_GLOBAL_IMPORTS = {
    # No mark work while deferred dead objects remain.
    "pcc_gc_concurrent_sweep_state",
    "pcc_gc_gray_worklist_flush_requested",
    "pcc_gc_cms_finish_pending",
    "pcc_gc_backend4_no_refcounts",
    "pcc_gc_frame_registry_inactive",
    "pcc_gc_backend0_frame_roots_enabled",
    "pcc_gc_cms_sweep_pending",
    "pcc_gc_backend_selected",
    "pcc_gc_refcount_fast",
    # GC0's inline atomic counts on every thread (b14e3f316).
    "pcc_gc_refcount_atomic",
    # The collector thread continues an open cycle (d58306406) and pauses
    # while gc.disable() holds.
    "pcc_gc_mark_active",
    "py_gc_enabled",
    # It pauses with threshold0 == 0 too, begins a cycle only once the debt
    # is due, and has a mutator sweep each completed mark.
    "py_gc_threshold0",
    # gc.collect() of count-free GC3 retires a forwarding population.
    "pcc_gc_forwarding_population",
    "pcc_gc_backend4_parked_head",
    "pcc_gc_backend4_retained_page_head",
    "pcc_gc_debt_bytes",
    "pcc_gc_tracing_finish_commits",
    "pcc_gc_backend4_auto_step_pending",
    "pcc_gc_cms_worker_started",
    "pcc_gc_cms_worker_starts",
    "pcc_gc_cms_worker_handle",
    "pcc_gc_cms_worker_stop_requested",
    "pcc_gc_cms_queue_pushes",
    "pcc_gc_cms_worker_drains",
    "pcc_gc_cms_worker_stops",
    "pcc_gc_cms_worker_traces",
    "pcc_gc_config_initialized",
    "pcc_gc_cycle_requested",
    "pcc_gc_debt_threshold_override",
    "pcc_gc_explicit_collect_active",
    "pcc_gc_minor_alloc_max",
    "pcc_gc_minor_heap_size",
    "pcc_gc_pause",
    "pcc_gc_refcount_provenance_probe",
    # The configuration copies the probe level to the allocator's own
    # double-free audit word (d1c937309).
    "pcc_allocator_double_free_audit",
    "pcc_gc_stepmul",
}


def _exported_symbols(source: str) -> set[str]:
    return set(re.findall(r'@c_abi_export\("([^"]+)"\)', source))


def _literal_global_imports() -> set[str]:
    globals_: set[str] = set()
    tree = ast.parse(STRICT_SOURCE.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        # Pointer globals read or written by name are imports as well.
        if node.func.id not in {
            "global_addr", "global_load_ptr", "global_store_ptr"
        } or not node.args:
            continue
        value = node.args[0]
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            globals_.add(value.value)
    return globals_ - OWNED_TLS_GLOBALS


def _compile_object(tmp_path: Path, emitter: str) -> Path:
    llvm_ir = tmp_path / ("freestanding_gc_public_collection_" + emitter + ".ll")
    pipeline.compile_python(
        str(STRICT_SOURCE),
        str(llvm_ir),
        emit_llvm_only=True,
        python_library=True,
    )
    source = llvm_ir
    if emitter == "self":
        from pcc.backend.self_backend_dispatch import emit_self_asm

        source = tmp_path / "freestanding_gc_public_collection.s"
        source.write_text(
            emit_self_asm(llvm_ir.read_text(encoding="utf-8")),
            encoding="utf-8",
        )
    obj = tmp_path / ("freestanding_gc_public_collection_" + emitter + ".o")
    result = subprocess.run(
        ["clang", "-c", str(source), "-o", str(obj)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return obj


def _compile_llvm_object(tmp_path: Path, source_path: Path, stem: str) -> Path:
    llvm_ir = tmp_path / (stem + ".ll")
    pipeline.compile_python(
        str(source_path),
        str(llvm_ir),
        emit_llvm_only=True,
        python_library=True,
    )
    obj = tmp_path / (stem + ".o")
    result = subprocess.run(
        ["clang", "-c", str(llvm_ir), "-o", str(obj)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return obj


def test_public_collection_has_one_strict_source_owner():
    strict = STRICT_SOURCE.read_text(encoding="utf-8")
    managed = MANAGED_SOURCE.read_text(encoding="utf-8")
    makefile = MAKEFILE.read_text(encoding="utf-8")

    assert "__pcc_freestanding__ = True" in strict
    assert _exported_symbols(strict) == OWNED_SYMBOLS
    assert _exported_symbols(managed).isdisjoint(OWNED_SYMBOLS)
    assert "freestanding_gc_public_collection" in makefile
    assert '_init_config = extern("pcc_gc_config_ensure"' in managed
    assert '_maybe_start_cms_worker = extern("pcc_gc_maybe_start_cms_worker"' in managed
    for name in ("_parse_env_i32", "_init_config", "_maybe_start_cms_worker"):
        assert f"def {name}(" not in managed


def test_public_collection_preserves_config_and_collection_order():
    strict = STRICT_SOURCE.read_text(encoding="utf-8")
    worker = strict.split(
        '@c_abi_export("pcc_gc_cms_worker_main_py")', 1
    )[1].split("\n@c_abi_export", 1)[0]
    # The collector thread marks concurrently with mutators (d58306406): only
    # the step's root seeding and final remark stop the world, inside the
    # step. It traces in batches of 512, discharges the debt it traced,
    # polls every round and is paused by gc.disable() and threshold0 == 0.
    # A cycle begins only when due (the allocation debt threshold; tracked
    # growth paces only GC0) and not while a completed mark waits for the
    # sweep a mutator's application gate runs; a completed mark requests
    # that sweep. Traced gray work (GC1-GC4) hands the final remark to that
    # mutator instead, which finishes and sweeps in one stopped world.
    assert "pcc_stop_the_world()" not in worker
    assert "pcc_resume_world()" not in worker
    assert 'global_addr("py_gc_tracked_count")' not in worker
    assert worker.index("pcc_gc_deferred_free_worker_drain(0)") < worker.index('global_addr("py_gc_enabled")')
    assert worker.index("pcc_gc_deferred_free_worker_drain(1)") < worker.index('global_addr("pcc_gc_cms_worker_stops")')
    worker_enabled = worker.index('global_addr("py_gc_enabled")')
    worker_threshold0 = worker.index('global_addr("py_gc_threshold0")')
    worker_pending = worker.index('atomic_load_i32(sweep_pending, 0, "acquire") == 0')
    worker_due = worker.index("pcc_gc_tracing_debt_threshold()")
    worker_handoff = worker.index("pcc_gc_gray_count_load_acquire() == 0")
    worker_finish = worker.index('global_addr("pcc_gc_cms_finish_pending")')
    worker_trace = worker.index("pcc_gc_tracing_step_cycle(512)")
    worker_discharge = worker.index("pcc_gc_tracing_discharge_debt(traced)")
    worker_sweep = worker.index('atomic_store_i32(pending, 0, 1, "release")', worker_discharge)
    assert max(worker_enabled, worker_threshold0) < worker_pending
    assert worker_pending < worker_due < worker_handoff < worker_finish < worker_trace
    assert worker_trace < worker_discharge < worker_sweep
    assert "pcc_thread_safepoint_gate()" in worker

    start = strict.split(
        '@c_abi_export("pcc_gc_maybe_start_cms_worker")', 1
    )[1].split("\n@c_abi_export", 1)[0]
    assert 'function_addr("pcc_gc_cms_worker_main_py")' in start
    assert start.index("pcc_thread_start(") < start.index(
        'global_addr("pcc_gc_cms_worker_starts")'
    )

    config = strict.split('@c_abi_export("pcc_gc_config_ensure")', 1)[1].split(
        "\n@c_abi_export", 1
    )[0]
    # Collector identity fixes reference counting (8429b6671): no
    # tracing-only switch remains to read.
    assert "TRACING_ONLY" not in config
    for env_name in (
        "PCC_GC_BACKEND",
        "PCC_GC_PAUSE",
        "PCC_GC_STEPMUL",
        "PCC_GC_STEP_MUL",
        "PCC_GC_DEBT_THRESHOLD",
        "PCC_GC_MINOR_HEAP_SIZE",
        "PCC_GC_MINOR_ALLOC_MAX",
        "PCC_GC_REFCOUNT_PROVENANCE_PROBE",
    ):
        assert env_name in config
    assert "33554432, 256, 1099511627776" in config
    assert "16, 16, 1073741824" in config
    assert config.index('store_i32(global_addr("pcc_gc_backend_selected")') < (
        config.index("pcc_gc_maybe_start_cms_worker()")
    )

    collect = strict.split('@c_abi_export("pcc_gc_collect_tracing")', 1)[1].split(
        "\n@c_abi_export", 1
    )[0]
    full_sweep = "pcc_gc_tracing_sweep_unreachable(9223372036854775807)"
    assert collect.index("pcc_stop_the_world()") < collect.index(full_sweep)
    assert collect.index(full_sweep) < collect.index("pcc_resume_world()")
    assert "pcc_gc_tracing_sweep_unreachable(1024)" not in collect

    begin = strict.split(
        '@c_abi_export("pcc_gc_begin_explicit_tracing_collect")', 1
    )[1].split("\n@c_abi_export", 1)[0]
    assert begin.index('store_i32(global_addr("pcc_gc_explicit_collect_active")') < (
        begin.index('store_i32(global_addr("pcc_gc_cycle_requested")')
    )


@pytest.mark.parametrize("emitter", ["llvm", "self"])
def test_public_collection_object_has_exact_raw_closure(
    tmp_path: Path, emitter: str
):
    obj = _compile_object(tmp_path, emitter)
    assert _literal_global_imports() == RAW_GLOBAL_IMPORTS
    assert RAW_GLOBAL_IMPORTS <= FREESTANDING_GC_RUNTIME_GLOBALS
    undefined_result = subprocess.run(
        ["nm", "-u", str(obj)], capture_output=True, text=True, timeout=30
    )
    assert undefined_result.returncode == 0, (
        undefined_result.stdout + undefined_result.stderr
    )
    undefined = {
        line.split()[-1].lstrip("_")
        for line in undefined_result.stdout.splitlines()
        if line.strip()
    }
    expected_undefined = RAW_FUNCTION_IMPORTS | RAW_GLOBAL_IMPORTS
    # The collector thread's TLS marker (bcdd222c2) is a thread local.
    if sys.platform == "darwin":
        expected_undefined = expected_undefined | {"tlv_bootstrap"}
    assert undefined == expected_undefined

    symbols_result = subprocess.run(
        ["nm", "-g", str(obj)], capture_output=True, text=True, timeout=30
    )
    assert symbols_result.returncode == 0, symbols_result.stdout + symbols_result.stderr
    defined = {
        line.split()[-1].lstrip("_")
        for line in symbols_result.stdout.splitlines()
        if line.strip() and " U " not in line
    }
    assert defined == OWNED_SYMBOLS | OWNED_TLS_GLOBALS


def test_production_archive_has_one_public_collection_owner(
    pcc_runtime_archive: Path,
):
    symbols_result = subprocess.run(
        ["nm", "-A", "-g", str(pcc_runtime_archive)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert symbols_result.returncode == 0, symbols_result.stdout + symbols_result.stderr
    for symbol in OWNED_SYMBOLS:
        owners = [
            line
            for line in symbols_result.stdout.splitlines()
            if line.strip()
            and line.split()[-1].lstrip("_") == symbol
            and " U " not in line
        ]
        assert len(owners) == 1, (symbol, owners)
        assert ":freestanding_gc_public_collection.o:" in owners[0]
        assert ":py_gc_backend.o:" not in owners[0]
