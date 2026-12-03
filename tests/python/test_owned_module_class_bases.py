"""Class bases bound to names of compiler-owned modules.

Imports from compiler-owned modules (threading, typing, enum, ...) bind names
whose uses dedicated lowering implements; most have no native class. A class
statement naming one as a base (Python Language Reference 8.8, class
definitions) used to drop the base silently, so ``class Worker(Thread)``
compiled into a plain class whose ``start`` did not exist, and
``class Pair(NamedTuple)`` lost its fields. Lowering now rejects such a base
with a stable diagnostic (specs/features/python.json,
python.classes.owned-module-bases). The names class lowering itself owns stay
accepted: Enum and IntEnum, typing's Generic and Protocol markers, and
abc.ABC.
"""
import os
import subprocess
import sys
import textwrap

import pytest

from pcc.frontends.python import type_infer
from pcc.frontends.python.codegen.class_gen import ClassLoweringError
from pcc.frontends.python.codegen.layer1 import L1CodeGen
from pcc.frontends.python.pipeline import compile_python
from pcc.frontends.python.py_lift import parse_and_lift


def _generate(source, strict):
    module = type_infer.infer_module(parse_and_lift(source, "owned_bases.py", "owned_bases"))
    codegen = L1CodeGen(module, ir_scaffold_mode="on")
    codegen._strict_no_libpython = strict
    return str(codegen.generate(module))


@pytest.mark.parametrize("header,base,qualified", [
    ("from threading import Thread\n", "Thread", "threading.Thread"),
    ("from threading import Lock as Base\n", "Base", "threading.Lock"),
    ("import threading\n", "threading.Thread", "threading.Thread"),
    ("import threading as th\n", "th.Thread", "threading.Thread"),
    ("from typing import NamedTuple\n", "NamedTuple", "typing.NamedTuple"),
    ("import typing\n", "typing.NamedTuple", "typing.NamedTuple"),
    ("from typing import TypedDict\n", "TypedDict", "typing.TypedDict"),
    ("from enum import Flag\n", "Flag", "enum.Flag"),
    ("import enum\n", "enum.IntFlag", "enum.IntFlag"),
])
@pytest.mark.parametrize("strict", [False, True])
def test_owned_module_name_without_a_native_class_is_rejected(header, base, qualified, strict):
    source = header + "\n\nclass Derived(" + base + "):\n    a: int = 1\n"
    with pytest.raises(ClassLoweringError) as raised:
        _generate(source, strict)
    message = str(raised.value)
    assert message.startswith("PCC-PY-OWNED-MODULE-BASE-UNIMPLEMENTED: ")
    assert "'Derived'" in message and qualified in message


@pytest.mark.parametrize("source", [
    "from enum import Enum, IntEnum\n\n\nclass C(Enum):\n    A = 1\n\n\nclass L(IntEnum):\n    A = 1\n",
    "import enum\n\n\nclass C(str, enum.Enum):\n    A = 'a'\n",
    "from typing import Generic, Protocol, TypeVar\n\nT = TypeVar('T')\n\n\nclass G(Generic[T]):\n    pass\n\n\n"
    "class P(Protocol):\n    def f(self) -> int: ...\n",
    "from abc import ABC\n\n\nclass A(ABC):\n    pass\n",
    "import abc\n\n\nclass A(abc.ABC):\n    pass\n",
    "class Thread:\n    pass\n\n\nclass W(Thread):\n    pass\n",
])
def test_class_lowering_owned_names_and_user_classes_still_lower(source):
    for strict in (False, True):
        _generate(source, strict)


# The qualified forms of the owned markers in a closed-world build. typing and
# abc are compile-time-only imports whose provider classes are never created
# at run time; binding ``typing.Protocol`` to the provider class made the
# class statement read a null base and crash.
MARKER_PROGRAM = textwrap.dedent(
    """
    import abc
    import typing


    class Sized(typing.Protocol):
        def size(self) -> int: ...


    class Shape(abc.ABC):
        def area(self) -> int:
            return 2


    class Box:
        def size(self) -> int:
            return 21


    def double(s: Sized) -> int:
        return s.size() * 2


    print(double(Box()), Shape().area())
    """
).lstrip()
MARKER_OUTPUT = "42 2\n"


def test_marker_program_reference_output():
    result = subprocess.run([sys.executable, "-c", MARKER_PROGRAM], capture_output=True, text=True, timeout=60)
    assert (result.returncode, result.stdout, result.stderr) == (0, MARKER_OUTPUT, "")


@pytest.mark.integration
def test_qualified_owned_markers_run_natively(tmp_path, pcc_runtime_archive):
    source = tmp_path / "markers.py"
    source.write_text(MARKER_PROGRAM)
    binary = tmp_path / "markers"
    compile_python(str(source), str(binary), backend="self", ir_scaffold_mode="on",
                   runtime_archive=str(pcc_runtime_archive))
    environment = dict(os.environ, PATH="", PCC_HOST_PYTHON="/usr/bin/false", PCC_HOST_PCC="/usr/bin/false")
    environment.pop("LC_ALL", None)
    result = subprocess.run([str(binary)], env=environment, capture_output=True, text=True, timeout=20)
    assert (result.returncode, result.stdout, result.stderr) == (0, MARKER_OUTPUT, "")


@pytest.mark.integration
def test_compile_time_only_provider_class_base_is_rejected(tmp_path, pcc_runtime_archive):
    source = tmp_path / "meta.py"
    source.write_text("import abc\n\n\nclass Meta(abc.ABCMeta):\n    pass\n\n\nprint(Meta)\n")
    with pytest.raises(Exception, match="PCC-PY-OWNED-MODULE-BASE-UNIMPLEMENTED: class 'Meta' subclasses abc.ABCMeta"):
        compile_python(str(source), str(tmp_path / "meta"), backend="self", ir_scaffold_mode="on",
                       runtime_archive=str(pcc_runtime_archive))
