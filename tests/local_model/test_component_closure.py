"""``pcc.local_model`` is a component a compiled program imports (M5, E4).

Contract: docs/design/pcc-local-model-architecture.md, section 5, M5 plan, E4.
A program outside the pcc tree that imports the engine gets the package, the
engine and the checkpoint reader in its closure, from the pcc tree. The
binary32 oracle stays out: it imports the kernel compiler's
``pcc.kernel_ir.binary32``. The package's sources cannot change the IR the
compiler produces, so they are outside the compiler identity that test
runtimes are checked against; each program that imports them binds them in
its own per-module keys.
"""

from __future__ import annotations

from pcc.driver import bootstrap_cache_identity
from pcc.frontends.python import pipeline_dependency_closure as closure
from pcc.local_model import engine, llama2c


def test_program_closure_takes_the_engine_and_reader_from_the_pcc_tree(tmp_path):
    source = tmp_path / "consumer.py"
    source.write_text("from pcc.local_model import engine\n")
    sources = [str(source)]
    modules = ["consumer"]
    seen = {"consumer": str(source)}
    closure._expand_required_native_builtin_providers(sources, modules, seen)
    admitted = [name for name in modules if name.startswith("pcc.")]
    assert admitted == [
        "pcc.local_model", "pcc.local_model.engine", "pcc.local_model.llama2c",
    ]
    assert seen["pcc.local_model.engine"] == engine.__file__
    assert seen["pcc.local_model.llama2c"] == llama2c.__file__


def test_local_model_sources_are_outside_the_compiler_identity():
    root = bootstrap_cache_identity.repo_root()
    relative = {
        str(path.relative_to(root)).replace("\\", "/")
        for path in bootstrap_cache_identity.bootstrap_source_files(root)
    }
    assert "pcc/frontends/python/pipeline.py" in relative
    assert not any(name.startswith("pcc/local_model/") for name in relative)
