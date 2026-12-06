"""Which imports the compiled-module closure check sees.

``py_compiled_module_import_by_name`` resolves through the image's own
registry, so a compiled-module import of a module the closure lacks links
cleanly and raises ``ModuleNotFoundError`` only when it runs.
``pipeline._check_compiled_module_imports_are_in_closure`` refuses that at
compile time. It finds the imports by the global names that
``codegen/import_lowering.py`` gives each form, and it used to miss
``from m import x`` and ``from m import *``.

An import of a module the closure leaves out never becomes a compiled-module
import. Under strict no-libpython compilation the codegen raises CPython's
``ModuleNotFoundError`` at that statement, as for a module CPython cannot
find, so a guarded import still takes its fallback. That is why the check
stayed silent when an E3 program imported ``pcc.local_model`` before the
closure admitted it (#22): the policy in ``pipeline_import_policy`` keeps
other pcc-tree modules, the compiler's, out of a program.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from pcc.frontends.python import pipeline

IMPORT_LOWERING = (
    Path(pipeline.__file__).resolve().parent / "codegen" / "import_lowering.py"
)


def test_every_compiled_module_import_global_is_scanned():
    source = IMPORT_LOWERING.read_text(encoding="utf-8")
    emitted = set(re.findall(r'f"(\.pcc\.compiled\.[a-z.]+\.)\{module_name\}"', source))
    assert emitted == {
        ".pcc.compiled.mod.", ".pcc.compiled.ensure.",
        ".pcc.compiled.from.mod.", ".pcc.compiled.star.mod.",
    }
    assert {"@" + prefix for prefix in emitted} == set(pipeline._COMPILED_MODULE_IMPORT_PREFIXES)


IR = """\
@.pcc.compiled.mod.pkg.plain = internal constant [10 x i8] c"pkg.plain\\00"
@.pcc.compiled.ensure.pkg.guarded = internal constant [12 x i8] c"pkg.guarded\\00"
@.pcc.compiled.from.mod.pkg.named = internal constant [10 x i8] c"pkg.named\\00"
@.pcc.compiled.star.mod.pkg.starred = internal constant [12 x i8] c"pkg.starred\\00"
"""
TARGETS = ["pkg.plain", "pkg.guarded", "pkg.named", "pkg.starred"]


def test_each_import_form_names_its_module():
    assert sorted(pipeline._compiled_module_import_targets(IR)) == sorted(TARGETS)
    pipeline._check_compiled_module_imports_are_in_closure("main", IR, ["main", *TARGETS])
    for missing in TARGETS:
        present = ["main", *(name for name in TARGETS if name != missing)]
        with pytest.raises(pipeline.PyPipelineError) as raised:
            pipeline._check_compiled_module_imports_are_in_closure("main", IR, present)
        assert str(raised.value).startswith(
            "module main imports compiled module(s) missing from the closure: "
            + missing + ";"
        )


def test_an_import_the_closure_leaves_out_raises_where_it_runs(tmp_path, pcc_runtime_archive):
    # pcc.kernel_ir is the kernel compiler, which the closure keeps out of a
    # program.
    program = tmp_path / "left_out.py"
    program.write_text(
        "try:\n"
        "    from pcc.kernel_ir import binary32\n"
        "except ImportError as exc:\n"
        "    print('guarded', type(exc).__name__, exc)\n"
        "print('after')\n"
        "from pcc.kernel_ir import binary32\n"
        "print('not reached')\n"
    )
    binary = tmp_path / "left_out"
    env = dict(
        os.environ, PCC_NO_AUTO_PCC1="1", PCC_RUNTIME_ARCHIVE=str(pcc_runtime_archive),
    )
    compiled = subprocess.run(
        [sys.executable, "-m", "pcc", "--backend=self", str(program), "-o", str(binary)],
        capture_output=True, text=True, timeout=300, env=env,
    )
    assert compiled.returncode == 0, compiled.stdout + compiled.stderr
    ran = subprocess.run([str(binary)], capture_output=True, text=True, timeout=30, env=env)
    assert ran.stdout == (
        "guarded ModuleNotFoundError No module named 'pcc.kernel_ir'\nafter\n"
    ), ran.stdout + ran.stderr
    assert ran.returncode != 0
    assert "ModuleNotFoundError: No module named 'pcc.kernel_ir'" in ran.stderr
