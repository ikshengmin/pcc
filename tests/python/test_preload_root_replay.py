"""Root exclusion reuses only resolver actions with identical checked inputs."""
import json
import random

import pytest

from pcc.frontends.python import type_infer as ti


def cls(name, owner, fields=(), bases=()):
    return {
        "kind": "class", "class_name": name, "owning_module": owner,
        "field_names": tuple(x[0] for x in fields),
        "field_types": tuple(fields), "base_names": tuple(bases),
        "methods": (),
    }


def ref(name, owner=""):
    return ("class", name, owner, (), ())


def exports():
    # Deliberately mix duplicate owners, two aliases in one module, a
    # re-export whose defining module disappears, mutually recursive
    # references, late/early bare bindings, and qualified negative lookups.
    a = cls("A", "alpha", (("next", ref("B", "beta")),))
    b = cls("B", "beta", (("prev", ref("A", "alpha")),))
    hidden = cls("Hidden", "alpha", (("v", ("str",)),))
    return {
        "alpha": {
            "A": a, "Shared": cls("Shared", "alpha", (("x", ("int", 64, True)),)),
            "Hidden": hidden, "AliasHidden": hidden,
            "noise": {"kind": "constant", "value": 1},
        },
        "beta": {
            "Shared": cls("Shared", "beta", (("a", ref("A", "alpha")),)),
            "B": b,
            "Before": cls("Before", "beta", (("v", ref("Late")),)),
        },
        "alias": {"A": a, "HideAlias": hidden},
        "gamma": {
            "Shared": cls("Shared", "gamma", (), ("alpha.A",)),
            "Late": cls("Late", "gamma", (("name", ("str",)),)),
            "Qualified": cls("Qualified", "gamma", (
                ("value", ("list", ref("A", "alpha"))),
                ("mapping", ("dict", ("str",), ref("B", "beta"))),
                ("tuple", ("tuple", (ref("Missing", "alpha"), ref("Late")))),
            ), ("alpha.A",)),
        },
        "delta": {
            "After": cls("After", "delta", (("late", ref("Late")),)),
            "Twin": cls("Twin", "delta", (), ("beta.B",)),
        },
        "epsilon": {
            "Twin": cls("Twin", "epsilon", (("n", ("int", 64, True)),)),
            "Only": cls("Only", "epsilon", (("base", ref("Missing", "alpha")),)),
        },
        "empty": {},
    }


def assert_exact(graph):
    global_preload, roots, by = ti._preload_index_plan(graph)
    plan = {}
    assert ti.build_unique_external_class_preload(graph, plan) == global_preload
    baseline = {}
    candidate = {}
    for root in graph:
        baseline[root] = ti.preload_root_delta(graph, root, by)
        candidate[root] = ti.preload_root_delta(graph, root, by, plan)
        assert json.dumps(candidate[root]) == json.dumps(baseline[root]), root
    expected = ti.assemble_preload_index(graph, global_preload, roots, baseline)
    actual = ti.build_unique_external_class_preload_index(graph)
    assert json.dumps(actual) == json.dumps(expected)


def test_replay_exact_on_aliases_duplicate_roots_and_recursive_types():
    assert_exact(exports())


@pytest.mark.parametrize("seed", range(12))
def test_replay_exact_under_module_and_binding_order(seed):
    rng = random.Random(seed)
    graph = exports()
    modules = list(graph)
    rng.shuffle(modules)
    shuffled = {}
    for name in modules:
        entries = list(graph[name].items())
        rng.shuffle(entries)
        shuffled[name] = dict(entries)
    assert_exact(shuffled)


def test_replay_plan_cannot_cross_graph_identity():
    graph = exports()
    plan = {}
    preload = ti.build_unique_external_class_preload(graph, plan)
    by = ti.preload_global_by_key(preload)
    with pytest.raises(ValueError, match="different exports"):
        ti.preload_root_delta(dict(graph), "alpha", by, plan)
