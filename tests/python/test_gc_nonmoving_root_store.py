"""Execute count-free root publication with the actual store/shader bodies.

Contract: docs/project-intent.md, shared root lifetime and five collectors.
Kernel stop admission, raw atomics and index membership are the primitive
boundary here; native tests separately exercise the compiled runtime.
"""
from pathlib import Path

import pytest
from tests.python.runtime_body_model import load_functions as _load_production_functions


RUNTIME = Path(__file__).resolve().parents[2] / "pcc/runtime/py"
WHITE, GRAY, BLACK, DYING = 8, 16, 32, 524288


def load_functions(namespace, filename, names):
    # Production bodies, their literal constants, and the documented
    # cross-object defaults (runtime_body_model) a model left unbound.
    _load_production_functions(RUNTIME / filename, set(names), namespace)


class RootStore:
    def __init__(self, backend, active=1, flags=WHITE):
        self.slot, self.obj = 0x1000, 0x2000
        # The old root is intentionally not dereferenceable. A count-free
        # store must not read its header just to release no ownership.
        self.words = {(self.slot, 0): 0xBAD0, (self.obj, 12): flags}
        self.globals = {
            "pcc_gc_refcount_atomic": 0,
            "pcc_gc_backend4_no_refcounts": 1,
            "pcc_diagnostics_runtime_log_fast_state": 0,
            "pcc_gc_refcount_provenance_probe": 0,
            "pcc_gc_mark_active": active,
            "pcc_gc_forwarding_population": 0,
        }
        self.depth = self.gray = self.notes = self.lookups = 0
        self.store_depths = []
        self.events = []
        self.reads = []
        self.gray_worklist_notes = []
        self.stopped_roots = []
        self.ns = {
            "i64": int, "PYOBJECTHEADER_FLAGS_OFFSET": 12,
            "global_addr": lambda name: name,
            "load_i32": self.read, "load_i64": self.read,
            "load_ptr": self.read, "store_ptr": self.write,
            "store_i32": self.write, "store_i64": self.write,
            "atomic_load_i32": lambda base, offset, order: self.read(base, offset),
            "atomic_cas_i32": self.cas,
            "atomic_rmw_i32": self.rmw,
            "ptr_is_null": lambda value: int(value == 0),
            "is_tagged_int": lambda value: value & 1,
            "null": lambda: 0, "_gc_backend_fast": lambda: backend,
            "pcc_thread_no_park_enter": self.enter,
            "pcc_thread_no_park_exit": self.exit,
            "pcc_gc_note_store": self.note,
            # The root store counts itself inline (no entry poll).
            "pcc_gc_metric_shard": lambda: 256,
            "atomic_rmw_i64": self.metric_add,
            "pcc_gc_object_index_seen_stable": self.member,
            "pcc_gc_gray_count_increment_acq_rel": self.increment,
            "pcc_gc_gray_count_decrement_acq_rel": self.decrement,
            # Queue-disabled publication boundary; execute the real shader.
            "pcc_gc_gray_worklist_note": self.gray_worklist_notes.append,
        }
        for name in ("pcc_py_gc_minor_graph_lock", "pcc_py_gc_minor_graph_unlock",
                     "py_incref", "py_decref", "pcc_gc_load_ptr", "stack_alloc"):
            self.ns[name] = lambda *args, name=name: pytest.fail("unexpected " + name)
        load_functions(self.ns, "freestanding_gc_root_operations.py", {"pcc_gc_shade_gray_atomic"})
        # The nonmoving tracing and count-free publishers were removed with
        # collectors 1-4 (item 2 (d)).
        load_functions(self.ns, "py_obj.py", {
            "pcc_gc_store_root", "pcc_gc_store_root_take",
        })

    def read(self, base, offset):
        self.reads.append((base, offset))
        if isinstance(base, str):
            return self.globals[base]
        assert (base, offset) in self.words, "invalid old/foreign header read"
        return self.words[base, offset]

    def write(self, base, offset, value):
        self.store_depths.append(self.depth)
        self.words[base, offset] = value
        self.events.append("store")

    def metric_add(self, op, base, offset, value, order):
        assert (op, base, offset, value, order) == (
            "add", "pcc_gc_metric_shards", 256 + 16, 1, "relaxed")
        self.notes += 1

    def cas(self, base, offset, expected, desired, success, failure):
        assert self.depth == 1
        old = self.read(base, offset)
        if old == expected:
            self.words[base, offset] = desired
        self.events.append("shade")
        return old

    def rmw(self, op, base, offset, value, order):
        assert op == "add" and base == "pcc_gc_cms_wb_flushes" and self.depth == 1
        old = self.globals.get(base, 0)
        self.globals[base] = old + value
        return old

    def enter(self):
        assert self.depth == 0
        self.depth = 1
        self.events.append("enter")

    def exit(self):
        assert self.depth == 1
        # A pending stop is admitted only here, after slot publication and
        # all reserved gray credit has been committed or returned.
        self.depth = 0
        self.events.append("exit")
        self.stopped_roots.append((self.words[self.slot, 0], self.gray))

    def member(self, obj):
        assert self.depth == 1
        self.lookups += 1
        return int(obj == self.obj)

    def note(self):
        assert self.depth == 1
        self.notes += 1

    def increment(self):
        assert self.depth == 1
        self.gray += 1

    def decrement(self):
        assert self.depth == 1 and self.gray > 0
        self.gray -= 1


@pytest.mark.parametrize("entry", ("pcc_gc_store_root", "pcc_gc_store_root_take"))
def test_null_root_address_has_no_effect(entry):
    model = RootStore(1)
    model.ns[entry](0, model.obj)
    assert not model.events and model.notes == model.lookups == 0


# GC3/GC4 share the publication of GC1/GC2. No object moves while a mutator
# runs: relocation happens inside a stopped world and its references are
# rewritten before the world resumes (pcc_gc_relocation_settle_stopped), so
# a root store consults no forwarding state and takes no graph lock.
# The shared pointer ABI has one immediate tag: low bit one means signed
# int63. None, bool, float and static literals have headers, not new tags.
IMMEDIATE_ROOTS = [
    pytest.param(0, id="null"),
    pytest.param(1, id="int-zero"),
    pytest.param(3, id="int-positive"),
    pytest.param((1 << 64) - 1, id="int-negative"),
    pytest.param((1 << 63) + 1, id="int-min"),
    pytest.param((1 << 63) - 1, id="int-max"),
]
ROOT_ENTRIES = ("pcc_gc_store_root", "pcc_gc_store_root_take")


class ImmediateRootStore(RootStore):
    """A graph lock that records its use; a root store must not take it."""

    def __init__(self, backend, active=1):
        super().__init__(backend, active)
        self.graph_depth = 0
        self.graph_events = []
        self.ns.update(
            pcc_py_gc_minor_graph_lock=self.lock,
            pcc_py_gc_minor_graph_unlock=self.unlock,
        )

    def lock(self):
        # A graph wait can park: it never starts inside a no-park interval.
        assert self.depth == 0
        self.enter()
        self.graph_depth = 1
        self.graph_events.append("lock")

    def unlock(self):
        assert self.graph_depth == 1
        self.graph_depth = 0
        self.graph_events.append("unlock")
        self.exit()


class ImmediatePlanRootStore(ImmediateRootStore):
    """Actual count-free StorePlan, load helper and metric bodies over cells."""

    def __init__(self, backend, active=1):
        super().__init__(backend, active)
        self.plan = 0x3000
        self.plan_events = []
        self.logs = []
        self.metrics = {}
        self.load_calls = []
        self.globals.update({
            "pcc_gc_config_initialized": 1,
            "pcc_gc_backend_selected": backend,
            "pcc_gc_read_barrier_enabled": 1,
            "pcc_gc_metric_load": 0,
            # The collector is fixed: no mutator can observe a forwarded
            # object, and none is owed a remap outside a stop.
            "pcc_gc_nonmoving_count_free": 1,
            "pcc_gc_backend4_remap_owed": 0,
        })
        self.ns.update(
            stack_alloc=self.allocate_plan,
            memset=self.clear_plan,
            pcc_gc_pointer_is_managed=lambda value: int(value == self.obj),
            pcc_gc_metric_shard=lambda: 256,
            atomic_rmw_i64=self.metric_add,
            pcc_diagnostics_runtime_log_event_code=lambda *args: self.logs.append(args),
        )
        load_functions(self.ns, "py_gc_backend.py", {"pcc_gc_note_store", "pcc_gc_note_load"})
        load_functions(self.ns, "py_obj.py", {
            "pcc_gc_store_root_plan_init", "_pcc_gc_store_plan_commit_locked",
            "pcc_gc_store_root_plan_commit_locked", "_pcc_gc_store_plan_finish",
            "pcc_gc_store_root_plan_finish", "_gc_forwarding_population",
            "_gc_relocation_candidate", "_ptr_can_have_header", "pcc_gc_load_ptr",
        })
        self.actual_load_ptr = self.ns["pcc_gc_load_ptr"]
        self.ns["pcc_gc_load_ptr"] = self.load_after_store

    def load_after_store(self, owner, slot):
        self.load_calls.append((owner, slot))
        return self.actual_load_ptr(owner, slot)

    def write(self, base, offset, value):
        if base == "pcc_gc_metric_load":
            assert offset == 0 and self.depth == 0
            self.globals[base] = value
        elif base == self.plan:
            self.words[base, offset] = value
        else:
            super().write(base, offset, value)

    def allocate_plan(self, size):
        assert size == 128 and self.depth == 0
        self.plan_events.append("plan")
        return self.plan

    def clear_plan(self, plan, value, size):
        assert plan == self.plan and value == 0 and size == 128
        for offset in range(0, size, 4):
            self.words[plan, offset] = 0

    def metric_add(self, operation, base, offset, value, order):
        assert (operation, base, offset, value, order) == (
            "add", "pcc_gc_metric_shards", 272, 1, "relaxed",
        )
        # The count is telemetry, not part of the publication protocol: the
        # direct store counts outside any no-park scope, the diagnostic plan
        # inside its graph lock.
        old = self.metrics.get((base, offset), 0)
        self.metrics[base, offset] = old + value
        self.notes += 1
        return old
