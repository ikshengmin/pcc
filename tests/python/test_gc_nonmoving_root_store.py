"""Null destination roots neither publish a value nor consume its owner."""
from pathlib import Path

import pytest

from tests.python.runtime_body_model import load_functions


@pytest.mark.parametrize("entry", ["pcc_gc_store_root", "pcc_gc_store_root_take"])
def test_null_root_address_has_no_effect(entry):
    ns = {"ptr_is_null": lambda ptr: ptr is None}
    source = Path(__file__).resolve().parents[2] / "pcc/runtime/py/py_obj.py"
    load_functions(source, {entry}, ns, local_helpers=False)
    assert ns[entry](None, object()) is None
