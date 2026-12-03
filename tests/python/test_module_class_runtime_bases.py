"""Module-level class statements whose bases are run-time values.

A class statement evaluates its base expressions when it runs
(https://docs.python.org/3/reference/compound_stmts.html#class-definitions).
A base named by a module-level assignment or given by a call has no
compile-time class, so its value, MRO entries and methods come from the
statement's execution, exactly as for a function-local class with a run-time
base (test_local_class_method_closures). Dropping such a base from the native
class silently removed every inherited attribute.
"""
import os
import re
import subprocess
import sys
import textwrap

import pytest

from pcc.frontends.python import type_infer
from pcc.frontends.python.codegen.layer1 import L1CodeGen
from pcc.frontends.python.pipeline import compile_python
from pcc.frontends.python.py_lift import parse_and_lift


PROGRAM = textwrap.dedent(
    """
    class A:
        def __init__(self, value=1):
            self.value = value

        def f(self):
            return self.value


    Alias = A


    class X(Alias):
        def g(self):
            return self.f() + 1


    def make(step):
        class Made:
            def h(self):
                return step * 10
        return Made


    class Y(make(3)):
        def total(self):
            return self.h() + 1


    class Z(X):
        def g(self):
            return super().g() * 100


    Alias = Y


    def local():
        class W(Alias):
            pass
        return W().total()


    class Known:
        def m(self):
            return "known"


    def runtime_base():
        class R:
            def m(self):
                return "runtime"
        return R


    class Mixed(runtime_base(), Known):
        pass


    x = X(5)
    print(x.f(), x.g(), isinstance(x, A), [c.__name__ for c in X.__mro__])
    y = Y()
    print(y.h(), y.total(), [c.__name__ for c in Y.__mro__])
    z = Z(2)
    print(z.g(), z.value, isinstance(z, A), [c.__name__ for c in Z.__mro__])
    print(local())
    print(Mixed().m(), [c.__name__ for c in Mixed.__mro__])
    """
).lstrip()
OUTPUT = (
    "5 6 True ['X', 'A', 'object']\n"
    "30 31 ['Y', 'Made', 'object']\n"
    "300 2 True ['Z', 'X', 'A', 'object']\n"
    "31\n"
    "runtime ['Mixed', 'R', 'Known', 'object']\n"
)

# A class with a run-time base in one module, subclassed and read through its
# instance attributes in another.
PACKAGE = {
    "a.py": textwrap.dedent(
        """
        class A:
            def __init__(self, value):
                self.value = value

            def f(self):
                return self.value


        def make():
            class Made(A):
                def f(self):
                    return super().f() + 100
            return Made


        class X(make()):
            def __init__(self, value):
                super().__init__(value)
                self.extra = value * 2
        """
    ).lstrip(),
    "b.py": textwrap.dedent(
        """
        from a import X


        class Z(X):
            def __init__(self):
                super().__init__(3)
                self.own = 4

            def total(self):
                return self.f() + self.extra + self.own


        def run():
            z = Z()
            x = X(1)
            print(z.total(), z.value, z.extra, z.own, x.extra, x.f(), [c.__name__ for c in Z.__mro__])
        """
    ).lstrip(),
    "main.py": "from b import run\n\nrun()\n",
}
PACKAGE_OUTPUT = "113 3 6 4 2 101 ['Z', 'X', 'Made', 'A', 'object']\n"


def _runtime_layout_calls(source):
    module = type_infer.infer_module(parse_and_lift(source, "bases.py", "bases"))
    text = str(L1CodeGen(module, ir_scaffold_mode="on").generate(module))
    return len(re.findall(r"call [^\n]*@py_class_new_runtime_layout\(", text))


@pytest.mark.parametrize("header,base", [
    ("class A:\n    pass\n\n\nAlias = A\n", "Alias"),
    ("def make():\n    class B:\n        pass\n    return B\n", "make()"),
    ("import collections\n\n\nBase = collections.namedtuple('Base', 'x y')\n", "Base"),
])
def test_run_time_base_builds_the_class_from_the_base_value(header, base):
    assert _runtime_layout_calls(header + "\n\nclass X(" + base + "):\n    pass\n") == 1


def test_static_class_and_builtin_bases_keep_the_compiled_layout():
    source = "class A:\n    pass\n\n\nclass X(A):\n    pass\n\n\nclass E(ValueError):\n    pass\n"
    assert _runtime_layout_calls(source) == 0


def _write_package(tmp_path):
    for name, text in PACKAGE.items():
        (tmp_path / name).write_text(text)
    return tmp_path / "main.py"


def test_reference_output(tmp_path):
    result = subprocess.run([sys.executable, "-c", PROGRAM], capture_output=True, text=True, timeout=60)
    assert (result.returncode, result.stdout, result.stderr) == (0, OUTPUT, "")
    result = subprocess.run([sys.executable, str(_write_package(tmp_path))], capture_output=True,
                            text=True, timeout=60)
    assert (result.returncode, result.stdout, result.stderr) == (0, PACKAGE_OUTPUT, "")


def _run_native(source, pcc_runtime_archive):
    binary = source.with_suffix("")
    compile_python(str(source), str(binary), backend="self", ir_scaffold_mode="on",
                   runtime_archive=str(pcc_runtime_archive))
    environment = dict(os.environ, PATH="", PCC_HOST_PYTHON="/usr/bin/false", PCC_HOST_PCC="/usr/bin/false")
    environment.pop("LC_ALL", None)
    result = subprocess.run([str(binary)], env=environment, capture_output=True, text=True, timeout=20)
    return result.returncode, result.stdout, result.stderr


@pytest.mark.integration
def test_native_program_matches_cpython(tmp_path, pcc_runtime_archive):
    source = tmp_path / "bases.py"
    source.write_text(PROGRAM)
    assert _run_native(source, pcc_runtime_archive) == (0, OUTPUT, "")


@pytest.mark.integration
def test_native_package_matches_cpython(tmp_path, pcc_runtime_archive):
    assert _run_native(_write_package(tmp_path), pcc_runtime_archive) == (0, PACKAGE_OUTPUT, "")
