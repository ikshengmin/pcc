"""Production-body loader kept for test_gc_tracing_class_reclamation.

The GC4 tracing-mode root seeding cases were removed with GC1-GC4
(item 2 (d))."""
import ast
from pathlib import Path

import pytest
from tests.python.runtime_body_model import install_extern_defaults

RUNTIME = Path(__file__).resolve().parents[2] / "pcc/runtime/py"


class _ConfigAbort(Exception):
    pass


def _configured(backend, *, tracing=0, legacy=0):
    cells = {}
    events = []
    env_names = []
    options = {"PCC_GC_TRACING_ONLY": tracing, "PCC_GC4_TRACING_ONLY": legacy}

    def abort():
        raise _ConfigAbort

    def getenv(name):
        env_names.append(name)
        return name

    def parse_env_i32(name, default, low, high):
        env_names.append(name)
        return options.get(name, default)

    # Single-thread policy model only; configuration races have their own
    # fixture. Keep the aliases used by the actual read-barrier helper too.
    namespace = {
        "global_addr": lambda name: name,
        "load_i32": lambda name, offset: cells.get(name, 0),
        "atomic_load_i32": lambda name, offset, order: cells.get(name, 0),
        "store_i32": lambda name, offset, value: cells.__setitem__(name, value),
        "atomic_store_i32": lambda name, offset, value, order: cells.__setitem__(name, value),
        "store_i64": lambda name, offset, value: cells.__setitem__(name, value),
        "cstr": lambda name: name,
        "pcc_platform_getenv": getenv,
        "_pcc_gc_config_parse_backend": lambda name, fallback: backend,
        "pcc_gc_config_parse_env_i32": parse_env_i32,
        "pcc_platform_write": lambda fd, message, size: events.append(("error", message)),
        "pcc_platform_abort": abort,
        "pcc_thread_enable_conservative_roots": lambda: events.append("snapshots"),
        "pcc_threads_enabled": lambda: 1,
        "pcc_gc_maybe_start_cms_worker": lambda: events.append("worker"),
        "pcc_py_gc_minor_graph_lock": lambda: None,
        "pcc_py_gc_minor_graph_unlock": lambda: None,
        "_graph_lock": lambda: None,
        "_graph_unlock": lambda: None,
        "global_load_ptr": lambda name: cells.get(name, 0),
        "ptr_is_null": lambda value: int(value == 0),
    }
    body("freestanding_gc_forwarding_identity.py", "pcc_gc_refresh_read_barrier", namespace)
    config = body("freestanding_gc_public_collection.py", "pcc_gc_config_ensure", namespace)
    assert config() == backend
    assert config() == backend
    assert not set(options).intersection(env_names)
    return cells, events, namespace


def body(module, name, namespace):
    tree = ast.parse((RUNTIME / module).read_text())
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == name)
    function.decorator_list = []
    namespace["i64"] = int
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(RUNTIME / module), "exec"), namespace)
    # Cross-object entries the model leaves unbound (no object cells here).
    install_extern_defaults(namespace)
    return namespace[name]
