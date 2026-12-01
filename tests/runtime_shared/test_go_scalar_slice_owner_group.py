"""Native owner execution of the bounded Go group, not full internal/cpu."""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
TARGET = "x86_64-unknown-linux-gnu"


@pytest.mark.integration
@pytest.mark.xdist_group(name="java-managed-reference")
@pytest.mark.pcc_gate(probe=lambda: bool(os.environ.get("PCC_RUNTIME_ARCHIVE")) and
                      (os.environ.get("PCC_CI_REQUIRE_JAVA_MANAGED_INPUT")=="1" or bool(os.environ.get("PCC_JAVA_MANAGED_OBJECT"))) and
                      sys.platform=="linux" and platform.machine()=="x86_64")
def test_go_scalar_slice_group_native_retirement_and_original_cache_values(tmp_path, monkeypatch):
    import resource
    from pcc.backend.owned_object_emit import emit_owned_object
    from pcc.driver.project import TranslationUnit
    from pcc.frontends.c.evaluator.c_evaluator import CEvaluator
    from pcc.frontends.go.scalar_slice_group import compile_locked_data_cache_entry
    from pcc.frontends.go.lowering import function_symbol
    from scripts.ci_validation_java_managed import object_identity
    from tests.go.test_scalar_slice_owner_group import SOURCE, compile_component, locked_inputs
    from tests.owned_runtime_c_fixture import admitted_runtime

    archive = admitted_runtime()
    selected = Path(os.environ["PCC_JAVA_MANAGED_OBJECT"]).resolve(strict=True)
    identity = object_identity(ROOT, selected.parent)
    payload = selected.read_bytes()
    assert hashlib.sha256(payload).hexdigest() == identity["sha256"]
    local = tmp_path / selected.name
    local.write_bytes(payload)
    raw = locked_inputs()
    with monkeypatch.context() as patch:
        def forbidden(*args, **kwargs):
            pytest.fail("Go managed source/native link attempted external ownership")
        patch.setattr(subprocess, "Popen", forbidden)
        group, group_symbol = compile_component()
        cache, cache_symbol, cpuid = compile_locked_data_cache_entry(*raw, target_triple=TARGET, gc_backend=0)
        group_obj, cache_obj, cpu_obj = (tmp_path / name for name in ("group.o", "cache.o", "cpuid.o"))
        group_obj.write_bytes(emit_owned_object(str(group), TARGET))
        cache_obj.write_bytes(emit_owned_object(str(cache), TARGET))
        cpu_obj.write_bytes(cpuid)
        fixture = Path(__file__).with_name("fixtures") / "go_scalar_slice_owner_group.c"
        evaluator = CEvaluator(backend="self", target_triple=TARGET)
        units = evaluator.compile_translation_units(
            [TranslationUnit(fixture.name, str(fixture), fixture.read_text())],
            use_system_cpp=False, use_compile_cache=False,
            cpp_args=["-DGROUP=" + group_symbol, "-DCACHE=" + cache_symbol,
                      "-DCPUID=" + function_symbol("cpuid", "internal/cpu")],
            include_dirs=[str(ROOT/"pcc/runtime/include"), str(ROOT/"utils/fake_libc_include")])
        executable = tmp_path / "observe-go-scalar-group"
        evaluator.emit_executable(units, str(executable),
            link_args=[str(group_obj),str(cache_obj),str(cpu_obj),str(local),str(archive)])
    cpus = os.sched_getaffinity(0)
    assert cpus
    def limit():
        os.sched_setaffinity(0,{min(cpus)})
        resource.setrlimit(resource.RLIMIT_AS,(64*1024*1024,64*1024*1024))
    result = subprocess.run([str(executable)], capture_output=True, timeout=10, preexec_fn=limit,
                            env={**os.environ, "PCC_GC_BACKEND": "0"})
    assert object_identity(ROOT, selected.parent) == identity
    assert hashlib.sha256(local.read_bytes()).hexdigest() == identity["sha256"]
    (tmp_path / "observed.stdout.bin").write_bytes(result.stdout)
    (tmp_path / "observed.stderr.bin").write_bytes(result.stderr)
    digest = lambda data: hashlib.sha256(data).hexdigest()
    (tmp_path / "observation.json").write_text(json.dumps({
        "exit_code": result.returncode, "stdout_hex": result.stdout.hex(), "stderr_hex": result.stderr.hex(),
        "generic_source_sha256": digest(SOURCE.encode()), "original_cpu_source_sha256": [digest(value) for value in raw],
        "objects_sha256": {path.name: digest(path.read_bytes()) for path in (group_obj,cache_obj,cpu_obj)},
        "executable_sha256": digest(executable.read_bytes()),
        "runtime_sha256": digest(archive.read_bytes()), "companion": identity,
        "selected_cpu": min(cpus),
    },indent=2))
    assert (result.returncode,result.stdout,result.stderr)==(0,b"",b"")
