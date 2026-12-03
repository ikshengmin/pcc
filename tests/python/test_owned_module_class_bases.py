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
import pytest

from pcc.frontends.python import type_infer
from pcc.frontends.python.codegen.class_gen import ClassLoweringError
from pcc.frontends.python.codegen.layer1 import L1CodeGen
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
