"""Report runtime source policy, not the results of a build or benchmark.

The same target inventory and inlining selector used by the owned runtime
builder drive this report. Historical collector names are not selectable
runtime modes. A listed source, test, or CI workflow is a reference only:
the report does not build, link, run, or qualify any target.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Capability:
    name: str
    status: str
    summary: str
    evidence: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "summary": self.summary,
            "evidence": list(self.evidence),
            "missing": list(self.missing),
        }


@dataclass(frozen=True)
class OptimizationPolicy:
    name: str
    available: bool
    default_enabled: bool
    disabled_or_missing_reason: str | None
    source_references: tuple[str, ...]
    scope: str
    distinction: str = "shared-policy"

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "available": self.available,
            "default_enabled": self.default_enabled,
            "disabled_or_missing_reason": self.disabled_or_missing_reason,
            "scope": self.scope,
            "distinction": self.distinction,
            "source_references": list(self.source_references),
            "artifact_emitted": "unknown",
            "native_correctness": "not-run",
            "benchmark_measured": "not-run",
        }


@dataclass(frozen=True)
class TargetPolicy:
    target: str
    platform: str
    modules: tuple[str, ...]
    target_specific_modules: tuple[str, ...]
    cross_module_inline: bool
    waitset_default: str
    owned_object_format: str
    source_references: tuple[str, ...]
    test_references: tuple[str, ...]
    optimizations: tuple[OptimizationPolicy, ...]
    optimization_gaps: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "platform": self.platform,
            "qualification": "not-evaluated",
            "artifact_emitted": "unknown",
            "native_correctness": "not-run",
            "benchmark_measured": "not-run",
            "runtime_module_count": len(self.modules),
            "runtime_modules": list(self.modules),
            "target_specific_modules": list(self.target_specific_modules),
            "cross_module_inline": self.cross_module_inline,
            "waitset_default": self.waitset_default,
            "owned_object_format": self.owned_object_format,
            "source_references": list(self.source_references),
            "test_references": list(self.test_references),
            "optimization_gaps": list(self.optimization_gaps),
            "optimizations": [row.to_json() for row in self.optimizations],
        }


@dataclass(frozen=True)
class RuntimeReport:
    schema: str = "pcc.diagnostics.runtime_report.v2"
    capabilities: tuple[Capability, ...] = field(default_factory=tuple)
    environment: dict[str, str] = field(default_factory=dict)
    source_codegen_identity: str = "unknown"
    common_runtime_modules: tuple[str, ...] = ()
    targets: tuple[TargetPolicy, ...] = ()

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "basis": "source-policy",
            "source_codegen_identity": self.source_codegen_identity,
            "identity_scope": "current source codegen checksum; not an emitted artifact identity",
            "qualification": "not-evaluated",
            "measurement": "not-run",
            "environment": dict(sorted(self.environment.items())),
            "environment_scope": "requests/defaults only; not an admitted archive configuration",
            "source_defaults": {"threads": True, "refcount": "atomic", "collector_count": 1},
            "inventory_scope": "ordinary threaded runtime; GC-stress-only module excluded",
            "common_runtime_module_count": len(self.common_runtime_modules),
            "common_runtime_modules": list(self.common_runtime_modules),
            "targets": [target.to_json() for target in self.targets],
            "capabilities": [cap.to_json() for cap in self.capabilities],
        }

    def format_json(self) -> str:
        return json.dumps(self.to_json(), indent=2, sort_keys=True)

    def format_text(self) -> str:
        lines = [
            "pcc runtime report",
            "==================",
            "Source policy only; no target was built, run, measured or qualified.",
            f"Current source codegen identity: {self.source_codegen_identity}",
            "Environment requests/defaults (not admitted archive configuration):",
        ]
        for name, value in sorted(self.environment.items()):
            lines.append(f"  {name}={value}")
        lines.extend(("", "Common ordinary threaded runtime modules: " + str(len(self.common_runtime_modules)),
                      "Target policies (complete module inventories in JSON):"))
        for target in self.targets:
            lines.append(
                f"  {target.platform} ({target.target}): {len(target.modules)} modules; "
                f"{target.owned_object_format}; waitset={target.waitset_default}; "
                f"cross-module-inline={'enabled' if target.cross_module_inline else 'disabled'}"
            )
            lines.append("    target-specific: " + ", ".join(target.target_specific_modules))
            for optimization in target.optimizations:
                lines.append(
                    f"    {optimization.name}: available={optimization.available}; "
                    f"default_enabled={optimization.default_enabled}; {optimization.distinction}; "
                    "artifact=unknown; native=not-run; benchmark=not-run"
                )
                lines.append(f"      route: {optimization.scope}")
                if optimization.disabled_or_missing_reason:
                    lines.append(f"      reason: {optimization.disabled_or_missing_reason}")
            for gap in target.optimization_gaps:
                lines.append(f"    gap: {gap}")
            for item in target.source_references:
                lines.append(f"    source: {item}")
            for item in target.test_references:
                lines.append(f"    test reference: {item}")
        lines.append("")
        for cap in self.capabilities:
            lines.append(f"[{cap.status}] {cap.name}: {cap.summary}")
            for item in cap.evidence:
                lines.append(f"  reference: {item}")
            for item in cap.missing:
                lines.append(f"  missing: {item}")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"


def _target_policies() -> tuple[tuple[str, ...], tuple[TargetPolicy, ...]]:
    from pcc.frontends.python.owned_runtime_build import (
        cross_module_inline_target,
        is_x86_64_linux_triple,
        runtime_modules,
    )

    runtime_dir = str(Path(__file__).resolve().parents[1] / "runtime")
    # The waitset defaults and object formats describe the existing target
    # source routes; no native code or foreign-host link is executed here.
    specs = (
        (
            "arm64-apple-darwin", "macOS ARM64", "kqueue", "Mach-O64",
            ("pcc/runtime/py/freestanding_darwin_main.py", "pcc/backend/macho_link.py"),
            ("tests/python/test_runtime_cross_module_inline.py",
             "tests/python/test_owned_darwin_time_runtime.py"),
            (),
        ),
        (
            "aarch64-unknown-linux-gnu", "Linux ARM64", "epoll", "ELF64",
            ("pcc/runtime/py/freestanding_linux_aarch64.py",
             "pcc/frontends/python/codegen/unsafe_lowering.py",
             "pcc/backend/owned_elf_link.py"),
            ("tests/python/test_py_io_waitset.py",
             "tests/python/test_aarch64_linux_reference_link_input.py"),
            (),
        ),
        (
            "x86_64-unknown-linux-gnu", "Linux x64", "epoll", "ELF64",
            ("pcc/backend/self_backend_x86_64_linux.py",
             "pcc/backend/owned_elf_link.py"),
            ("tests/python/test_x86_typed_mir.py", "tests/python/test_py_io_waitset.py"),
            ("Typed MIR allocation is host-compiler-only and opt-in (default off). "
             "Native pcc1 may consume a qualified runtime-only compact MIR archive, "
             "but cannot build it or enable the application allocator.",),
        ),
        (
            "x86_64-pc-windows-msvc", "Windows x64", "poll", "PE/COFF",
            ("pcc/runtime/py/freestanding_windows.py", "pcc/backend/pe_x86_64.py"),
            ("tests/python/test_owned_platform_runtime_modules.py",
             "tests/python/test_x86_typed_mir.py"),
            ("The x64 typed MIR allocator is not enabled for the Windows ABI.",),
        ),
    )
    inventories = {
        spec[0]: tuple(runtime_modules(runtime_dir, spec[0], threads=True, gc_stress_every=0))
        for spec in specs
    }
    common = set(inventories[specs[0][0]])
    for modules in inventories.values():
        common.intersection_update(modules)
    # Preserve Makefile/build-owner order rather than reporting a new order.
    common_ordered = tuple(name for name in inventories[specs[0][0]] if name in common)
    targets = []
    for target, platform, waitset, object_format, sources, tests, gaps in specs:
        modules = inventories[target]
        inline = cross_module_inline_target(target)
        if not inline:
            gaps += ("Cross-module runtime inlining is not enabled for this target by the owned builder.",)
        x64_mir = is_x86_64_linux_triple(target)
        optimizations = (
            OptimizationPolicy(
                "runtime.cross-module-inline", inline, inline,
                None if inline else "Owned builder restricts this route to Darwin ARM64.",
                ("pcc/frontends/python/owned_runtime_build.py",),
                "ordinary owned-runtime builder target policy", "parity-gap",
            ),
            OptimizationPolicy(
                "backend.x64-typed-mir", x64_mir, False,
                "Host compiler only; explicit opt-in required." if x64_mir
                else "This allocator supports Linux x64 only.",
                ("pcc/backend/self_backend_x86_64_linux.py",
                 "pcc/frontends/python/owned_runtime_build.py"),
                "host compiler allocation, not application-native pcc1 allocation", "parity-gap",
            ),
            OptimizationPolicy(
                "runtime.x64-compact-mir-archive", x64_mir, False,
                "Explicit opt-in and source-matched archive admission required; native build unavailable."
                if x64_mir else "Runtime-only compact MIR requires Linux x64.",
                ("pcc/frontends/python/owned_runtime_build.py",),
                "host archive construction or native consumption of admitted prebuilt runtime", "parity-gap",
            ),
        )
        arm = target.startswith(("arm64-", "aarch64-"))
        linux = "linux" in target
        darwin = "darwin" in target
        windows = "windows" in target
        shared_runtime = (
            ("runtime.allocator", ("freestanding_allocator",),
             "shared allocator source and module inventory"),
            ("runtime.collector", ("freestanding_gc_backend0_collector", "freestanding_gc_public_collection"),
             "one nonmoving RC plus tracing/cycle collector"),
            ("runtime.atomic-refcount", ("py_obj", "freestanding_thread_kernel_pthread"),
             "atomic threaded owned archive default"),
            ("runtime.containers", ("py_list", "py_dict", "py_set", "py_tuple"),
             "shared managed container owners; no claim of identical generated code or cost"),
            ("runtime.memory-routines", ("freestanding_mem_str",),
             "shared owned memcpy/memmove/memset word-chunk and tail implementation"),
        )
        for name, owners, scope in shared_runtime:
            present = all(owner in modules for owner in owners)
            optimizations += (OptimizationPolicy(
                name, present, present,
                None if present else "Expected owner absent from this target inventory.",
                tuple("pcc/runtime/py/" + owner + ".py" for owner in owners), scope,
            ),)
        if arm:
            register_scope = ("AAPCS64 scalar register projection; default x1-x8 plus "
                              "callee-saved x19-x28, spill slots retained")
            register_sources = ("pcc/backend/self_backend_aarch64_darwin_regalloc.py",
                                "pcc/backend/self_backend_aarch64_darwin.py")
            memory_scope = ("Eligible aligned block SIMD copy/zero; bounded small zero-fill "
                            "chunks; remaining cases call owned/platform memory routines")
            memory_sources = ("pcc/backend/self_backend_aarch64_darwin_calls.py",)
        else:
            register_scope = ("Default finished-text scalar frame-slot promotion; "
                              + ("Win64 rbx/rsi/rdi/r12-r15" if windows else "SysV rbx/r12-r15")
                              + "; typed MIR reported separately")
            register_sources = ("pcc/backend/x86_64_frame_registers.py",
                                "pcc/backend/self_backend_x86_64_linux.py")
            memory_scope = ("Shared x64 intrinsic path emits byte loops for dynamic fills/copies; "
                            "separate constant helpers emit word chunks; owned memory routines are shared")
            memory_sources = ("pcc/backend/self_backend_x86_intrinsics.py",
                              "pcc/backend/self_backend_x86_64_linux.py")
        clock_scope = ("raw Linux syscall (target syscall-number adapter for ARM64)"
                       if linux else "Darwin libSystem clock_gettime (uptime raw for monotonic)"
                       if darwin else "Windows clock_gettime provider via platform dispatch")
        sampler_available = "freestanding_linux_worker_sampler" in modules
        optimizations += (
            OptimizationPolicy("backend.register-allocation", True, True, None,
                               register_sources, register_scope, "platform-implementation"),
            OptimizationPolicy("backend.memory-intrinsics", True, True, None,
                               memory_sources, memory_scope, "parity-gap"),
            OptimizationPolicy("runtime.clock", True, True, None,
                               ("pcc/frontends/python/codegen/unsafe_lowering.py",
                                "pcc/runtime/py/freestanding_platform_time.py")
                               + (("pcc/runtime/py/freestanding_windows.py",) if windows else ()),
                               clock_scope, "platform-implementation"),
            OptimizationPolicy("runtime.io-waitset", True, True, None,
                               ("pcc/runtime/py/freestanding_io_waitset.py",),
                               "Default readiness implementation: " + waitset, "platform-implementation"),
            OptimizationPolicy("runtime.io-waitset-kernel-layout-adapter", linux and arm, linux and arm,
                               None if linux and arm else "Linux ARM64-specific kernel layout; not applicable.",
                               ("pcc/runtime/py/freestanding_linux_aarch64.py",),
                               "ARM64 epoll allocates 16-byte kernel rows, repacks each to 12-byte shared rows, then frees storage.",
                               "platform-implementation"),
            OptimizationPolicy("runtime.cpu-pc-sampler", sampler_available, False,
                               "Explicit opt-in, guarded singleton worker; no automatic startup." if sampler_available
                               else "Owned provider explicitly refuses; no native PC sample transport on this target.",
                               ("pcc/runtime/py/freestanding_linux_worker_sampler.py",
                                "pcc/runtime/py/freestanding_worker_cpu_sampler_unavailable.py"),
                               "Owned runtime worker sampler, not external host profiling tools", "parity-gap"),
        )
        targets.append(TargetPolicy(
            target=target, platform=platform, modules=modules,
            target_specific_modules=tuple(name for name in modules if name not in common),
            cross_module_inline=inline, waitset_default=waitset,
            owned_object_format=object_format,
            source_references=("pcc/runtime/Makefile",
                               "pcc/frontends/python/owned_runtime_build.py",
                               "pcc/runtime/py/freestanding_io_waitset.py") + sources,
            test_references=("tests/python/test_owned_runtime_selection.py",
                             "tests/python/test_freestanding_io_waitset.py",
                             ".github/workflows/pcc1-package-parity.yml") + tests,
            optimizations=optimizations,
            optimization_gaps=gaps,
        ))
    return common_ordered, tuple(targets)


def build_runtime_report() -> RuntimeReport:
    env = {
        "PCC_WITH_THREADS": os.environ.get("PCC_WITH_THREADS", "1"),
        "PCC_REFCOUNT_KIND": os.environ.get("PCC_REFCOUNT_KIND", "atomic"),
    }
    from pcc.tools.runtime_archive_provenance import _codegen_source_root, codegen_checksum

    # Do not label the module inventory with another configured source tree.
    root = Path(__file__).resolve().parents[2]
    try:
        identity = codegen_checksum() if str(_codegen_source_root()) == str(root) else "unknown"
    except (OSError, ValueError):
        identity = "unknown"
    common, targets = _target_policies()
    capabilities = (
        Capability(
            name="gc.single.refcount-tracing",
            status="source-policy",
            summary="one nonmoving collector with reference counting and tracing/cycle collection; historical GC0–4 names are not selectable modes",
            evidence=(
                "pcc/runtime/py/freestanding_gc_public_collection.py",
                "pcc/runtime/py/freestanding_gc_backend0_collector.py",
                "pcc/runtime/py/freestanding_gc_root_operations.py",
                "tests/python/test_gc_cycle_weakref_sync_native.py",
                "tests/python/test_gc_acyclic_singleton_production_native.py",
            ),
        ),
        Capability(
            name="refcount.atomic",
            status="source-policy",
            summary="threaded runtime uses atomic reference counting; atomic is the owned archive builder default",
            evidence=(
                "pcc/runtime/Makefile",
                "pcc/frontends/python/owned_runtime_build.py",
                "pcc/runtime/py/freestanding_thread_kernel_pthread.py",
                "tests/python/test_gc_refcount_strategies.py",
            ),
        ),
        Capability(
            name="threading.native",
            status="partial",
            summary="native threaded kernel is mandatory; threading APIs are source-supported with focused test references, not blanket platform qualification",
            evidence=(
                "pcc/frontends/python/thread_runtime_config.py",
                "pcc/runtime/py/freestanding_thread_kernel_pthread.py",
                "pcc/runtime/py/py_threading.py",
                "tests/python/test_threading_module_native.py",
                "tests/python/test_threading_local.py",
                "tests/python/test_threading_condition_stw.py",
            ),
            missing=("complete same-source execution qualification on every target",),
        ),
        Capability(
            name="io.waitset",
            status="source-policy",
            summary="Darwin kqueue; Linux x64 and ARM64 epoll; Windows poll fallback. ARM64 epoll uses an explicit kernel-layout adapter.",
            evidence=(
                "pcc/runtime/py/freestanding_io_waitset.py",
                "pcc/runtime/py/freestanding_linux_aarch64.py",
                "tests/python/test_py_io_waitset.py",
            ),
        ),
        Capability(
            name="no-libpython",
            status="source-gated",
            summary="owned runtime construction and native linking have source-matched archive and no-libpython gates",
            evidence=(
                "pcc/frontends/python/owned_runtime_build.py",
                "pcc/tools/runtime_archive_provenance.py",
                "scripts/verify_nolibpython.py",
                "tests/python/test_owned_runtime_selection.py",
                ".github/workflows/pcc1-package-parity.yml",
            ),
        ),
    )
    return RuntimeReport(capabilities=capabilities, environment=env,
                         source_codegen_identity=identity,
                         common_runtime_modules=common, targets=targets)


def format_runtime_report(fmt: str = "text") -> str:
    normalized = fmt.strip().lower()
    report = build_runtime_report()
    if normalized == "text":
        return report.format_text()
    if normalized == "json":
        return report.format_json()
    raise ValueError(f"unknown runtime report format {fmt!r}")
