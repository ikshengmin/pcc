"""Abstract base classes: abc.ABC, ABCMeta and @abstractmethod.

abc (https://docs.python.org/3.15/library/abc.html): a class whose metaclass
is ABCMeta, directly or by deriving from ABC, records in
``__abstractmethods__`` every name whose value, resolved on the new class, is
abstract: its own namespace entries marked by ``abstractmethod`` and each
abstract name of its bases that no later definition replaces. ``object.__new__``
refuses to instantiate a class while that set is non-empty, with CPython's
TypeError message. ``ABC`` is a real class in the MRO, so ``isinstance(x,
ABC)`` holds for every instance of a subclass. ``abstractmethod`` sets
``__isabstractmethod__`` on the function, which is how an abstract method
inherited from a plain class keeps a name abstract. Three-argument ``type()``
over a managed base runs ABCMeta.__new__ as well.

pcc used to drop the ABC base, read ``ABC`` as a value from an uninitialized
global (so ``isinstance(x, ABC)`` was False), never refused an abstract
class and gave every class with an abstract method a tuple-valued
``__abstractmethods__``.
"""
import os
import re
import subprocess
import sys
import textwrap

import pytest

from pcc.frontends.python import type_infer
from pcc.frontends.python.codegen.errors import L1CodegenError
from pcc.frontends.python.codegen.layer1 import L1CodeGen
from pcc.frontends.python.pipeline import compile_python
from pcc.frontends.python.py_lift import parse_and_lift


PROGRAM = textwrap.dedent(
    """
    import abc
    from abc import ABC, ABCMeta, abstractmethod


    class Shape(ABC):
        def __init__(self, scale=1):
            self.scale = scale

        @abstractmethod
        def area(self): ...

        @abstractmethod
        def perimeter(self): ...

        def describe(self):
            return "shape " + str(self.area() * self.scale)


    class Square(Shape):
        def area(self):
            return 4

        def perimeter(self):
            return 8


    class Half(Shape):
        def area(self):
            return 1


    class Meta(metaclass=ABCMeta):
        @abstractmethod
        def run(self): ...


    class Runner(Meta):
        def run(self):
            return "ran"


    class Plain:
        @abstractmethod
        def f(self):
            return "plain"


    class Mixin:
        @abstractmethod
        def area(self):
            return 0


    class Mixed(Mixin, Shape):
        def perimeter(self):
            return 2


    class ByAttribute(Shape):
        area = 3
        perimeter = 12


    class Sized(abc.ABC):
        @property
        @abstractmethod
        def size(self): ...

        @classmethod
        @abstractmethod
        def make(cls): ...


    class Box(Sized):
        @property
        def size(self):
            return 7

        @classmethod
        def make(cls):
            return cls()


    class Scaled(Square):
        def __init__(self):
            super().__init__(5)


    class Q(abc.ABC):
        pass


    def build(cls):
        try:
            return cls()
        except TypeError as exc:
            return str(exc)


    def local_abstract(flag):
        class Local(ABC):
            @abstractmethod
            def go(self): ...

        class Done(Local):
            def go(self):
                return flag

        return build(Local), Done().go()


    print(Square().area(), isinstance(Square(), Shape), isinstance(Square(), ABC), issubclass(Square, ABC))
    print(build(Shape))
    print(build(Half))
    print(build(Meta))
    print(build(Mixed))
    try:
        Shape()
    except TypeError as exc:
        print("static:", exc)
    try:
        object.__new__(Half)
    except TypeError as exc:
        print("object.__new__:", exc)
    print(Runner().run(), Plain().f(), type(Q()).__name__, ByAttribute().area, Scaled().describe())
    print(Box().size, type(Box.make()).__name__, build(Sized))
    print(sorted(Shape.__abstractmethods__), sorted(Half.__abstractmethods__), Square.__abstractmethods__ == frozenset())
    print(sorted(Mixed.__abstractmethods__), sorted(Sized.__abstractmethods__), ABC.__abstractmethods__ == frozenset())
    print([c.__name__ for c in Square.__mro__], hasattr(Plain, "__abstractmethods__"), Plain.f.__isabstractmethod__)
    print(isinstance(Runner(), Meta), isinstance(Plain(), ABC), isinstance(1, ABC), abc.ABC is ABC, ABC)
    print(local_abstract("done"))
    Dyn = type("Dyn", (Half,), {})
    Done = type("Done", (Half,), {"perimeter": lambda self: 9})
    print(build(Dyn), Done().perimeter(), sorted(Dyn.__abstractmethods__), sorted(Done.__abstractmethods__))
    Half.__abstractmethods__ = frozenset()
    print(type(Half()).__name__)
    Plain.__abstractmethods__ = frozenset({"f"})
    print(build(Plain))
    """
).lstrip()
OUTPUT = (
    "4 True True True\n"
    "Can't instantiate abstract class Shape without an implementation for abstract methods 'area', 'perimeter'\n"
    "Can't instantiate abstract class Half without an implementation for abstract method 'perimeter'\n"
    "Can't instantiate abstract class Meta without an implementation for abstract method 'run'\n"
    "Can't instantiate abstract class Mixed without an implementation for abstract method 'area'\n"
    "static: Can't instantiate abstract class Shape without an implementation for abstract methods"
    " 'area', 'perimeter'\n"
    "object.__new__: Can't instantiate abstract class Half without an implementation for abstract"
    " method 'perimeter'\n"
    "ran plain Q 3 shape 20\n"
    "7 Box Can't instantiate abstract class Sized without an implementation for abstract methods"
    " 'make', 'size'\n"
    "['area', 'perimeter'] ['perimeter'] True\n"
    "['area'] ['make', 'size'] True\n"
    "['Square', 'Shape', 'ABC', 'object'] False True\n"
    "True False False True <class 'abc.ABC'>\n"
    "(\"Can't instantiate abstract class Local without an implementation for abstract method 'go'\", 'done')\n"
    "Can't instantiate abstract class Dyn without an implementation for abstract method 'perimeter' 9"
    " ['perimeter'] []\n"
    "Half\n"
    "Can't instantiate abstract class Plain without an implementation for abstract method 'f'\n"
)

# The abstract class, a partial implementation and the instantiation live in
# different modules: the abstract set is computed from the bases' run-time
# classes, not from the importer's view of them.
PACKAGE = {
    "shapes.py": textwrap.dedent(
        """
        import abc


        class Shape(abc.ABC):
            @abc.abstractmethod
            def area(self): ...

            @abc.abstractmethod
            def name(self): ...
        """
    ).lstrip(),
    "partial.py": textwrap.dedent(
        """
        from shapes import Shape


        class Partial(Shape):
            def area(self):
                return 6


        class Full(Partial):
            def name(self):
                return "full"
        """
    ).lstrip(),
    "main.py": textwrap.dedent(
        """
        from shapes import Shape
        from partial import Full, Partial


        def build(cls):
            try:
                return cls()
            except TypeError as exc:
                return str(exc)


        full = Full()
        print(build(Partial))
        print(full.area(), full.name(), isinstance(full, Shape), sorted(Partial.__abstractmethods__))
        print([c.__name__ for c in Full.__mro__])
        """
    ).lstrip(),
}
PACKAGE_OUTPUT = (
    "Can't instantiate abstract class Partial without an implementation for abstract method 'name'\n"
    "6 full True ['name']\n"
    "['Full', 'Partial', 'Shape', 'ABC', 'object']\n"
)


def _generate(source):
    module = type_infer.infer_module(parse_and_lift(source, "abcs.py", "abcs"))
    return str(L1CodeGen(module, ir_scaffold_mode="on").generate(module))


def _calls(text, symbol):
    return re.findall(r"call [^\n]*@" + symbol + r"\(", text)


@pytest.mark.parametrize("header,base", [
    ("from abc import ABC\n", "ABC"),
    ("from abc import ABC as Base\n", "Base"),
    ("import abc\n", "abc.ABC"),
])
def test_abc_base_is_the_runtime_class(header, base):
    text = _generate(header + "\n\nclass A(" + base + "):\n    pass\n")
    assert _calls(text, "py_abc_class")
    assert len(_calls(text, "py_class_init_abc")) == 1


def test_abstract_methods_are_computed_at_run_time_not_declared():
    text = _generate("from abc import abstractmethod\n\n\nclass Plain:\n    @abstractmethod\n"
                     "    def f(self):\n        return 1\n")
    # The run-time hook marks the function; a plain class gets no
    # __abstractmethods__ attribute.
    assert len(_calls(text, "py_class_init_abc")) == 1
    assert "__abstractmethods__" not in text


@pytest.mark.parametrize("header,metaclass", [
    ("from abc import ABCMeta\n", "ABCMeta"),
    ("import abc\n", "abc.ABCMeta"),
])
def test_abcmeta_metaclass_makes_the_class_managed(header, metaclass):
    text = _generate(header + "\n\nclass A(metaclass=" + metaclass + "):\n    pass\n")
    # The last argument says the metaclass itself is ABCMeta.
    assert len(re.findall(r"call [^\n]*@py_class_init_abc\([^\n]*, i64 1\)", text)) == 1


@pytest.mark.parametrize("source", [
    "from abc import ABCMeta\n\nprint(ABCMeta)\n",
    "import abc\n\nprint(abc.ABCMeta)\n",
])
def test_abcmeta_value_is_rejected(source):
    # type(cls) stays type, so ABCMeta has no faithful run-time value.
    with pytest.raises(L1CodegenError, match="PCC-PY-ABC-VALUE-UNIMPLEMENTED: abc.ABCMeta"):
        _generate(source)


def test_classes_that_cannot_be_abstract_skip_the_hook():
    text = _generate("class A:\n    pass\n\n\nclass E(ValueError):\n    pass\n\n\nclass S(str):\n    pass\n")
    assert _calls(text, "py_class_init_abc") == []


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
    source = tmp_path / "abcs.py"
    source.write_text(PROGRAM)
    assert _run_native(source, pcc_runtime_archive) == (0, OUTPUT, "")


@pytest.mark.integration
def test_native_package_matches_cpython(tmp_path, pcc_runtime_archive):
    assert _run_native(_write_package(tmp_path), pcc_runtime_archive) == (0, PACKAGE_OUTPUT, "")
