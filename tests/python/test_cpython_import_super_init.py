"""super().__init__ in a class whose base is bound by a CPython-backed import.

Native class creation leaves such a base out of the native MRO (class_gen);
attribute lookups through ``self`` reach it by CPython dispatch. When a
single-inheritance chain ends at that base, the next ``__init__`` in the MRO
(https://docs.python.org/3/library/functions.html#super) is the base's own,
so ``super().__init__(...)`` is ``Base.__init__(receiver, ...)``. It takes the
same CPython call path as that explicit call; strict no-libpython compilation
turns the method into the same fail-closed stub. Several unresolved bases stay
an explicit error. A base naming a compiler-owned value such as
threading.Thread is rejected when the class is declared
(test_owned_module_class_bases), and a base bound by assignment is a run-time
base whose super() follows the MRO built when the class statement runs
(test_module_class_runtime_bases).

A standalone ``pcc --python-library --emit-llvm`` compile of a package module
binds a sibling-module import to the linking image's module, so the base is a
run-time base too; the closed-world build binds the sibling's native class.
"""
import os
import re
import subprocess
import sys

import pytest

from pcc.frontends.python import type_infer
from pcc.frontends.python.codegen.class_gen import ClassLoweringError
from pcc.frontends.python.codegen.errors import L1CodegenError
from pcc.frontends.python.codegen.layer1 import L1CodeGen
from pcc.frontends.python.pipeline import compile_python
from pcc.frontends.python.py_lift import parse_and_lift


BASE = '''class Base:
    def __init__(self, x, *rest, k=0):
        self.x = x + sum(rest) + k

    def double(self):
        return self.x * 2
'''
DERIVED = '''from .base import Base


class Derived(Base):
    def __init__(self, x, y):
        super().__init__(x, *[y])
        self.y = y

    def total(self):
        return self.double() + self.y


def run():
    d = Derived(3, 4)
    print(d.x, d.y, d.total(), isinstance(d, Base), [c.__name__ for c in type(d).__mro__])
'''
MAIN = 'from pkg.derived import run\n\nrun()\n'
OUTPUT = "7 4 18 True ['Derived', 'Base', 'object']\n"

SHAPES = {
    "zero-argument": ("class Derived(Base):\n    def __init__(self, x, y):\n"
                      "        super().__init__(x, *y)\n",
                      "class Derived(Base):\n    def __init__(self, x, y):\n"
                      "        Base.__init__(self, x, *y)\n"),
    "keywords": ("class Derived(Base):\n    def __init__(self, x, y):\n"
                 "        super().__init__(x, k=y)\n",
                 "class Derived(Base):\n    def __init__(self, x, y):\n"
                 "        Base.__init__(self, x, k=y)\n"),
    "two-argument": ("class Derived(Base):\n    def __init__(this, x, y):\n"
                     "        super(Derived, this).__init__(x)\n",
                     "class Derived(Base):\n    def __init__(this, x, y):\n"
                     "        Base.__init__(this, x)\n"),
    "inherited-chain": ("class Mid(Base):\n    pass\nclass Derived(Mid):\n    def __init__(self, x, y):\n"
                        "        super().__init__(x)\n",
                        "class Mid(Base):\n    pass\nclass Derived(Mid):\n    def __init__(self, x, y):\n"
                        "        Base.__init__(self, x)\n"),
}


def _emit(source, *, strict):
    module = type_infer.infer_module(parse_and_lift(source, "derived.py", "pkg.derived"))
    codegen = L1CodeGen(module, ir_scaffold_mode="on")
    codegen._strict_no_libpython = strict
    return str(codegen.generate(module))


def _init_body(text):
    match = re.search(r"define [^\n]*@\w*Derived___init__\(.*?\n}\n", text, re.S)
    assert match is not None
    return match.group(0)


def _callees(body):
    return re.findall(r"call [^@\n]*@([\w.]+)\(", body)


@pytest.mark.parametrize("name", list(SHAPES))
def test_super_init_of_a_cpython_import_is_the_explicit_base_call(name):
    implicit, explicit = SHAPES[name]
    header = "from .base import Base\n"
    implicit_calls = _callees(_init_body(_emit(header + implicit, strict=False)))
    explicit_calls = _callees(_init_body(_emit(header + explicit, strict=False)))
    # The same CPython calls. The synthesized receiver load keeps the bound
    # check of the other super() receivers, whose blocks reorder the text.
    cpython = sorted(callee for callee in implicit_calls if callee.startswith("py_cpy_"))
    assert cpython == sorted(callee for callee in explicit_calls if callee.startswith("py_cpy_"))
    assert "py_cpy_getattr" in cpython and any(callee.startswith("py_cpy_call") for callee in cpython)
    assert not any("super" in callee for callee in implicit_calls)


@pytest.mark.parametrize("name", list(SHAPES))
def test_strict_no_libpython_stubs_the_method_like_the_explicit_call(name):
    implicit, explicit = SHAPES[name]
    header = "from .base import Base\n"
    for source in (implicit, explicit):
        body = _init_body(_emit(header + source, strict=True))
        assert body.splitlines()[1] == "strict.nolib.stub:"
        assert _callees(body) == ["py_exc_new", "py_raise", "pcc_gc_release"]


@pytest.mark.parametrize("header,bases,error,message", [
    ("from .base import Base, Other\n", "Base, Other", L1CodegenError,
     "no implemented initializer for this foreign base"),
    ("from threading import Thread as Base\n", "Base", ClassLoweringError,
     "PCC-PY-OWNED-MODULE-BASE-UNIMPLEMENTED"),
])
def test_other_unresolved_bases_stay_explicit_errors(header, bases, error, message):
    source = header + "class Derived(" + bases + "):\n    def __init__(self, x):\n        super().__init__(x)\n"
    for strict in (True, False):
        with pytest.raises(error, match=message):
            _emit(source, strict=strict)


def test_assignment_bound_base_takes_the_run_time_super():
    source = ("import mod\nBase = mod.Base\n\n\nclass Derived(Base):\n    def __init__(self, x):\n"
              "        super().__init__(x)\n")
    for strict in (True, False):
        callees = _callees(_init_body(_emit(source, strict=strict)))
        assert "py_super_getattr" in callees
        assert not any(callee.startswith("py_cpy_") for callee in callees)


def _package(tmp_path):
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("")
    (tmp_path / "pkg" / "base.py").write_text(BASE)
    (tmp_path / "pkg" / "derived.py").write_text(DERIVED)
    (tmp_path / "main.py").write_text(MAIN)


def test_reference_output(tmp_path):
    _package(tmp_path)
    result = subprocess.run([sys.executable, "main.py"], cwd=tmp_path, capture_output=True, text=True,
                            timeout=60)
    assert (result.returncode, result.stdout, result.stderr) == (0, OUTPUT, "")


@pytest.mark.integration
def test_standalone_library_compile_of_the_package_module(tmp_path):
    _package(tmp_path)
    output = tmp_path / "derived.ll"
    result = subprocess.run([sys.executable, "-m", "pcc", "--python-library", "--emit-llvm=" + str(output),
                             str(tmp_path / "pkg" / "derived.py")],
                            capture_output=True, text=True, timeout=600)
    assert result.returncode == 0, result.stderr
    callees = _callees(_init_body(output.read_text()))
    assert "py_super_getattr" in callees
    assert not any(callee.startswith("py_cpy_") for callee in callees)
    assert "no-libpython function unavailable" not in output.read_text()


@pytest.mark.integration
def test_closed_world_build_runs_the_native_base_initializer(tmp_path, pcc_runtime_archive):
    _package(tmp_path)
    binary = tmp_path / "main"
    compile_python(str(tmp_path / "main.py"), str(binary), backend="self",
                   ir_scaffold_mode="on", runtime_archive=str(pcc_runtime_archive))
    environment = dict(os.environ, PATH="", PCC_HOST_PYTHON="/usr/bin/false", PCC_HOST_PCC="/usr/bin/false")
    environment.pop("LC_ALL", None)
    result = subprocess.run([str(binary)], env=environment, capture_output=True, text=True, timeout=20)
    assert (result.returncode, result.stdout, result.stderr) == (0, OUTPUT, "")
