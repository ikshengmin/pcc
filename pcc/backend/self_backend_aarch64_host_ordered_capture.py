"""Private CPython-only optimized module ordered-ID capture owner."""
from .self_backend_aarch64_fragments import AArch64EmissionFragments
from .self_backend_value_arena import CompilerIntArena
from . import self_backend_value_arena as _readspan_arena_module
from .self_backend_value_arena import CompilerRecordSpanArena as _ReadSpanRecordArena
from .self_backend_value_arena import CompilerInt2 as _ReadSpanInt2
from .arm64_encode import EncodeError


# Only the fresh optimized module factory may hold an ordered capture buffer.
# Child fragments retain their ordinary persistent span ownership.
_ordered_sink = None
_ordered_ids = []


def _bind_ordered_contract(darwin):
    global _ORDERED_DARWIN, _ORDERED_METHODS, _ORDERED_CLASSES, _ORDERED_ACTIVE
    from . import self_backend_aarch64_semantics as sem
    from . import indexed_phase_timing as timing
    from .self_backend_value_arena import CompilerInt4
    _ORDERED_DARWIN = darwin
    _ORDERED_ACTIVE = darwin._emit_prepared_aarch64_darwin_lines_active
    _ORDERED_CLASSES = (darwin._NativeAArch64Emission, sem.AArch64InstructionSemantics,
                        AArch64EmissionFragments, _ReadSpanRecordArena,
                        CompilerIntArena, CompilerInt4, timing.ModulePhaseTiming)
    _ORDERED_METHODS = tuple((cls, name, value)
                             for cls in _ORDERED_CLASSES
                             for name, value in vars(cls).items()
                             if callable(value) and name != "__class__")
    for module, names in (
        (sem, ("append_semantic_event", "append_copied_semantic_instruction", "CompilerInt4")),
        (darwin, ("append_semantic_event", "append_copied_semantic_instruction",
                  "advance_aarch64_memory_pair_barrier", "intern_emitted_symbol", "CompilerInt4")),
        (timing, ("_write_event",)),
        (_readspan_arena_module, ("CompilerIntArena", "CompilerInt2", "CompilerInt3", "CompilerInt4")),
    ):
        _ORDERED_METHODS += tuple((module, name, getattr(module, name)) for name in names)


def _ordered_factory_is_canonical():
    return _ORDERED_DARWIN._emit_prepared_aarch64_darwin_lines_active is _ORDERED_ACTIVE


def _attach_ordered_ids(sink, phase_timing):
    global _ordered_sink
    if _ordered_sink is not None or _ordered_ids or type(sink) is not _ORDERED_CLASSES[0]:
        return False
    for cls, name, value in _ORDERED_METHODS:
        if getattr(cls, name, None) is not value:
            return False
    for cls in _ORDERED_CLASSES:
        if getattr(cls, "__getattribute__", None) is not object.__getattribute__:
            return False
    f = sink.fragments
    s = f.semantics
    if (type(f) is not AArch64EmissionFragments or type(s) is not _ORDERED_CLASSES[1]
            or type(sink.direct_semantics) is not _ORDERED_CLASSES[1]
            or s.verify_each or sink.direct_semantics.verify_each
            or not sink._owned_stack_windows or not sink.collecting_optimized
            or type(f.spans) is not _ReadSpanRecordArena
            or (phase_timing is not None and type(phase_timing) is not _ORDERED_CLASSES[-1])):
        return False
    for owner in (sink, f, f.spans, s, sink.direct_semantics, phase_timing):
        if any(name in getattr(owner, "__dict__", {}) for cls, name, _ in _ORDERED_METHODS if type(owner) is cls):
            return False
    for arena in (f.records, s.headers, s.tokens, f.spans.nodes, f.spans.runs):
        if (type(arena) is not CompilerIntArena or arena._address != 0
                or arena._closed or type(arena._values) is not list or arena._length != 0):
            return False
    if f.spans.length(sink.module_span) != 0:
        return False
    _ordered_sink = sink
    return True


def _ordered_ids_for_sink(sink):
    return _ordered_ids if _ordered_sink is sink else None


def _seal_ordered_ids(sink, *, revoke=False):
    global _ordered_sink
    if _ordered_sink is not sink:
        return
    if _ordered_ids:
        # One unchecked run. All initial records receive the original
        # complete semantic audit before the first optimizing pass.
        sink.fragments.spans.append_id_list(sink.module_span, _ordered_ids)
        _ordered_ids.clear()
    if revoke:
        _ordered_sink = None


def _try_ordered_child(sink, fragment):
    if _ordered_sink is not sink:
        return False
    if (type(fragment) is not type(_ReadSpanInt2(0, 0))
            or type(fragment.first) is not int or type(fragment.second) is not int
            or fragment.first == sink.module_span.first and fragment.second == sink.module_span.second):
        _seal_ordered_ids(sink, revoke=True)
        return False
    f = sink.fragments
    checkpoint = len(_ordered_ids)
    try:
        f.start_cursor(fragment)
        record_id = f.next_record_id()
        while record_id >= 0:
            if record_id >= len(f.records)//4:
                raise _ORDERED_DARWIN.BackendUnavailable("emission fragment record ID is invalid")
            record = f.records.get4_unchecked(record_id)
            if record.second == _ORDERED_DARWIN.EMISSION_RECORD_MEMORY_PAIR_BARRIER:
                sink.barrier_depth = _ORDERED_DARWIN.advance_aarch64_memory_pair_barrier(
                    sink.barrier_depth, record.first == 1,
                )
            _ordered_ids.append(record_id)
            record_id = f.next_record_id()
        # Same order as extend_fragment: left/root validation, then right.
        f._require_open()
        left = f.spans.length(sink.module_span)
        right = f.spans.length(fragment)
        if left + checkpoint > 0x7FFFFFFF - right:
            raise OverflowError("compiler record span exceeds its length limit")
        if right != len(_ordered_ids)-checkpoint:
            # Unusual declared count: retain the authoritative concat after
            # the already-completed cursor/barrier traversal, never repeat it.
            del _ordered_ids[checkpoint:]
            _seal_ordered_ids(sink, revoke=True)
            f.extend_fragment(sink.module_span, fragment)
    except BaseException:
        del _ordered_ids[checkpoint:]
        raise
    return True


def _detach_ordered_ids(sink):
    global _ordered_sink
    if _ordered_sink is sink:
        _ordered_ids.clear()
        _ordered_sink = None

def _try_ordered_record(fragments, fragment, record):
    sink = _ordered_sink
    if (sink is None or fragments is not sink.fragments
            or type(fragment) is not type(sink.module_span)
            or fragment.first != sink.module_span.first
            or fragment.second != sink.module_span.second):
        return False
    self = fragments
    ordered_ids = _ordered_ids
    self._require_open()
    self.spans.length(fragment)
    old_records = self.records._length
    record_id = old_records // 4
    added_header = False
    semantics = self.semantics
    if semantics is not None:
        if semantics.headers._length == old_records:
            semantics.append_unproven()
            added_header = True
        elif semantics.headers._length != old_records + 4:
            raise EncodeError("AArch64 provenance record IDs do not match encoded records")
    try:
        self.records.append4(record.first, record.second, record.third, record.fourth)
        length = self.spans.length(fragment)
        if record_id < 0:
            raise ValueError("compiler record id must be nonnegative")
        if length + len(ordered_ids) >= 0x7FFFFFFF:
            raise OverflowError("compiler record span exceeds its length limit")
        ordered_ids.append(record_id)
    except Exception:
        self.records.truncate(old_records)
        if semantics is not None and added_header:
            semantics.headers.truncate(old_records)
        raise
    return True
