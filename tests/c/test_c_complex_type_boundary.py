"""C complex syntax is retained, but unsupported values/layout must not lie.

C11 N1570 6.2.5p13: a complex type has the representation and alignment
of a two-element array of its corresponding real type. No complex value,
call ABI, layout query, or NumPy generated-header admission is claimed.
"""
from pathlib import Path
import platform
import shutil
import subprocess
import sys

import pytest

from pcc.driver.project import TranslationUnit
from pcc.frontends.c.c_abi_layout import builtin_scalar_layout
from pcc.frontends.c.codegen.c_codegen import CCodeGenerator
from pcc.frontends.c.codegen.c_declaration_state import CodegenError
from pcc.frontends.c.codegen.c_types import get_ir_type_from_names
from pcc.frontends.c.evaluator.c_evaluator import CEvaluator
from pcc.frontends.c.parse import make_c_parser
from pcc.frontends.c.ssa.builder import SSABuilder

TARGET = "x86_64-unknown-linux-gnu"
GAP = "C complex types are not implemented"


def test_complex_sizeof_cannot_silently_emit_one_real_component():
    source = "int answer(void){return sizeof(float _Complex);}"
    ast = make_c_parser().parse(source, "complex-sizeof.c")
    generator = CCodeGenerator(translation_unit_name="complex-sizeof.c")
    generator.set_target_text(TARGET, "")
    try:
        generator.generate_code(ast)
    except CodegenError as error:
        assert GAP in str(error)
        return
    pytest.fail("unsupported complex query reached actual IR:\n" + str(generator.module))


SOURCES = (
    ("sizeof", "int f(void){return sizeof(float _Complex);}"),
    ("alignof", "int f(void){return _Alignof(double _Complex);}"),
    ("return", "double _Complex f(void){return 1.0;}"),
    ("parameter", "int f(float _Complex x){return 0;}"),
    ("global", "float _Complex value;"),
    ("extern", "extern float _Complex value; int f(void){return 0;}"),
    ("local-unused", "int f(void){float _Complex value;return 0;}"),
    ("typedef-unused", "typedef long double _Complex Value; int f(void){return 0;}"),
    ("typedef-used", "typedef float _Complex Value; int f(void){return sizeof(Value);}"),
    ("record", "struct S{float _Complex value;}; int f(void){return 0;}"),
    ("array", "int f(void){float _Complex value[2];return 0;}"),
    ("pointer", "int f(float _Complex *p){return 0;}"),
    ("call", "extern void g(float _Complex); int f(void){g(1.0f);return 0;}"),
    ("cast", "int f(void){return (int)(double _Complex)1;}"),
    ("dead", "int f(void){if(0){float _Complex x;}return 0;}"),
)


@pytest.mark.parametrize("name,source", SOURCES, ids=[row[0] for row in SOURCES])
def test_complex_rejected_by_public_owner_before_ast_passes(name, source, tmp_path, monkeypatch):
    from pcc.frontends.c.passes import PassPipeline
    # A dead declaration must be denied before an optimization can drop it.
    def forbidden(*args, **kwargs):
        pytest.fail("complex type reached AST optimization")
    monkeypatch.setattr(PassPipeline, "run_high_tier", forbidden)
    path = tmp_path / (name + ".c")
    path.write_text(source)
    compiler = CEvaluator(backend="self", target_triple=TARGET)
    with pytest.raises(CodegenError, match=GAP):
        compiler.compile_translation_units(
            [TranslationUnit(path.name, str(path), source)],
            use_system_cpp=False, use_compile_cache=False,
            frontend_opt_level=2)


@pytest.mark.parametrize("name,source", SOURCES, ids=[row[0] for row in SOURCES])
def test_complex_rejected_by_direct_codegen_owner(name, source):
    ast = make_c_parser().parse(source, name + ".c")
    generator = CCodeGenerator(translation_unit_name=name + ".c")
    generator.set_target_text(TARGET, "")
    with pytest.raises(CodegenError, match=GAP):
        generator.generate_code(ast)


@pytest.mark.parametrize("target", (
    "x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu",
    "arm64-apple-darwin", "x86_64-w64-windows-gnu",
))
@pytest.mark.parametrize("names", (
    ("float", "_Complex"), ("_Complex", "double"),
    ("long", "double", "_Complex"),
))
def test_complex_layout_and_ir_projection_fail_closed(target, names):
    with pytest.raises(CodegenError, match=GAP):
        get_ir_type_from_names(list(names), target)
    with pytest.raises(ValueError, match=GAP):
        builtin_scalar_layout(list(names), target)
    from pcc.frontends.c.ssa.builder import SSAConstructionError
    with pytest.raises(SSAConstructionError, match="unsupported builtin sizeof"):
        SSABuilder._builtin_type_size(list(names), target)
    with pytest.raises(SSAConstructionError, match="unsupported builtin align"):
        SSABuilder._builtin_type_align(list(names), target)


@pytest.mark.integration
@pytest.mark.pcc_gate(platforms=("linux",), machines=("x86_64", "amd64"))
def test_independent_c17_reference_complex_representation(tmp_path):
    # Real GCC reference only. The owned <complex.h> and Meson type gate are
    # still unimplemented; these bytes are not a PCC config/header generator.
    compiler = shutil.which("gcc")
    assert compiler
    source = r"""
#include <complex.h>
#include <stdio.h>
int main(void) {
    printf("%zu %zu %zu %zu %zu %zu\n",
           sizeof(complex float), _Alignof(complex float),
           sizeof(complex double), _Alignof(complex double),
           sizeof(complex long double), _Alignof(complex long double));
    return 0;
}
"""
    path = tmp_path / "reference.c"
    path.write_text(source)
    binary = tmp_path / "reference"
    command = [compiler, "-std=c17", "-pedantic-errors", str(path), "-o", str(binary)]
    build = subprocess.run(command, capture_output=True, timeout=20)
    (tmp_path / "build.stdout").write_bytes(build.stdout)
    (tmp_path / "build.stderr").write_bytes(build.stderr)
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(binary)], capture_output=True, timeout=5)
    (tmp_path / "reference.stdout").write_bytes(run.stdout)
    (tmp_path / "reference.stderr").write_bytes(run.stderr)
    assert (run.returncode, run.stdout, run.stderr) == (0, b"8 4 16 8 32 16\n", b"")
