"""Stackmap call fact reuse must preserve every existing x86 rule and route."""
from __future__ import annotations

import pytest

from pcc.backend import BackendUnavailable
from pcc.backend import self_backend_precise_stackmaps as maps
from pcc.backend import self_backend_x86_64_linux as emitter
from pcc.backend.self_backend_kernel import (
    IndexedFunctionKernel, get_indexed_function_kernel,
)
from pcc.backend.self_backend_prepare import prepare_module_for_target
from pcc.backend.self_backend_call_flags import (
    CALL_FLAG_FRAME_ENTER, CALL_FLAG_FRAME_PROTOCOL,
)
from pcc.backend.self_backend_ir import PARSED_INSTRUCTION_KIND_CALL


_PREFIX = '''
target triple = "x86_64-unknown-linux-gnu"
@frame_map = internal constant i32 1
declare void @pcc_gc_frame_enter(ptr, ptr)
declare void @pcc_gc_frame_leave(ptr)
declare void @opaque_call(ptr)
declare void @pcc_thread_safepoint()
declare i64 @py_err_occurred()
declare ptr @py_continuation_new_typed(ptr, ptr, ptr)
declare void @resume()
'''


def _ir(body: str) -> str:
    return _PREFIX + '\ndefine i64 @probe(ptr %obj, i64 %limit) {\n' + body + '\n}\n'


def _primary_ir() -> str:
    # Includes a call followed by non-call instructions, a last instruction
    # safepoint, a backedge with its own record, unmanaged call, exception edge,
    # continuation, and a source-level unreachable block (prepare removes it).
    return _ir('''
entry:
  %root = alloca ptr, align 8
  store ptr %obj, ptr %root, align 8
  call void @pcc_gc_frame_enter(ptr @frame_map, ptr %root)
  %before = load ptr, ptr %root, align 8
  %derived = getelementptr i8, ptr %before, i64 24
  call void @opaque_call(ptr %obj)
  br label %loop
loop:
  %i = phi i64 [ 0, %entry ], [ %next, %body ]
  call void @pcc_thread_safepoint()
  %cont = call ptr @py_continuation_new_typed(ptr @frame_map, ptr %root, ptr @resume)
  %err = call i64 @py_err_occurred()
  %failed = icmp ne i64 %err, 0
  br i1 %failed, label %failure, label %body
body:
  call void @opaque_call(ptr %derived)
  %next = add i64 %i, 1
  %again = icmp slt i64 %next, %limit
  br i1 %again, label %loop, label %done
failure:
  call void @pcc_gc_frame_leave(ptr %root)
  ret i64 -1
done:
  call void @pcc_gc_frame_leave(ptr %root)
  ret i64 %i
dead:
  %deadroot = alloca ptr, align 8
  call void @pcc_gc_frame_enter(ptr @frame_map, ptr %deadroot)
  call void @pcc_gc_frame_leave(ptr %deadroot)
  unreachable
''')


def _prepare(text: str):
    return prepare_module_for_target(
        text, aggregate_returned_indirect=lambda _ty: False,
    )


def _plane(kernel):
    plane = maps._PackedIndexedCallFacts()
    plane.build(kernel)
    return plane


def _plan(prepared, *, packed):
    func = prepared.functions[0]
    # Identical host verified protocol cache state in both model routes.
    if not packed:
        return maps.build_function_stack_map_plan(
            func, prepared.globals_, target="x86_64-linux", _protocol_facts={},
        )
    plane = _plane(get_indexed_function_kernel(func))
    try:
        return maps.build_function_stack_map_plan(
            func, prepared.globals_, target="x86_64-linux",
            _protocol_facts={}, _call_plane=plane,
        )
    finally:
        plane.close()


def test_call_plane_exact_canonical_order_and_filters():
    prepared = _prepare(_primary_ir())
    kernel = get_indexed_function_kernel(prepared.functions[0])
    plane = _plane(kernel)
    try:
        entered = []
        for block_id in range(len(kernel.block_names)):
            block = kernel.block_fact(block_id)
            expected = []
            protocols = []
            for ordinal in range(block.second):
                metadata = kernel.instruction_metadata_by_id(block.first + ordinal)
                if metadata.first != PARSED_INSTRUCTION_KIND_CALL:
                    continue
                flags = kernel.call_header(metadata.second).third
                expected.append((ordinal, metadata.second, flags))
                if flags & CALL_FLAG_FRAME_PROTOCOL:
                    protocols.append(metadata.second)
                if flags & CALL_FLAG_FRAME_ENTER:
                    entered.append(metadata.second)
            span = plane.call_spans.get2_unchecked(block_id)
            actual = []
            for index in range(span.first, span.first + span.second):
                row = plane.call_rows.get3_unchecked(index)
                actual.append((row.first, row.second, row.third))
            assert actual == expected
            span = plane.protocol_spans.get2_unchecked(block_id)
            assert [plane.protocol_ids.get_unchecked(index)
                    for index in range(span.first, span.first + span.second)] == protocols
        assert [plane.enter_ids.get_unchecked(index)
                for index in range(len(plane.enter_ids))] == entered
        assert len(entered) == 1
    finally:
        plane.close()
    assert all(arena._closed for arena in (
        plane.call_rows, plane.call_spans, plane.protocol_ids,
        plane.protocol_spans, plane.enter_ids))


def test_same_exact_plans_and_less_metadata_projection(monkeypatch):
    counter = [0]
    original = IndexedFunctionKernel.instruction_metadata_by_id

    def observe(self, instruction_id):
        counter[0] += 1
        return original(self, instruction_id)

    monkeypatch.setattr(IndexedFunctionKernel, "instruction_metadata_by_id", observe)
    left = _prepare(_primary_ir())
    counter[0] = 0
    reference = _plan(left, packed=False)
    reference_count = counter[0]
    right = _prepare(_primary_ir())
    counter[0] = 0
    candidate = _plan(right, packed=True)
    candidate_count = counter[0]
    assert candidate == reference
    assert candidate.diagnostic_records() == reference.diagnostic_records()
    assert candidate_count < reference_count
    assert len(candidate.records) > 5
    assert {r.kind for r in candidate.records} >= {
        maps.SAFEPOINT_ENTRY, maps.SAFEPOINT_LOOP, maps.SAFEPOINT_CALL,
        maps.SAFEPOINT_EXCEPTION, maps.SAFEPOINT_CONTINUATION,
    }
    assert any(record.reloads for record in candidate.records)


def test_same_exact_assembly_and_stackmap(monkeypatch):
    monkeypatch.setenv("PCC_PRECISE_STACKMAP_TABLES", "1")
    original = emitter.build_function_stack_map_plan
    baseline = emitter.emit_x86_64_linux_asm(_primary_ir())

    def packed(func, globals_, **kwargs):
        return maps._build_x86_plan_with_owned_call_plane(
            func, globals_, kwargs["target"], kwargs.get("identity_name", ""),
            kwargs.get("_globals_index"), {}, get_indexed_function_kernel(func),
        )

    monkeypatch.setattr(emitter, "build_function_stack_map_plan", packed)
    candidate = emitter.emit_x86_64_linux_asm(_primary_ir())
    assert candidate == baseline
    assert ".pcc_stackmaps" in candidate
    monkeypatch.setattr(emitter, "build_function_stack_map_plan", original)


@pytest.mark.parametrize("body,reason", [
    ('''
entry:
  %root = alloca ptr, align 8
  call void @pcc_gc_frame_enter(ptr @frame_map, ptr %root)
  call void @pcc_gc_frame_enter(ptr @frame_map, ptr %root)
  ret i64 0
''', "registered twice"),
    ('''
entry:
  %root = alloca ptr, align 8
  call void @pcc_gc_frame_leave(ptr %root)
  ret i64 0
''', "leaves without an active enter"),
    ('''
entry:
  %root = alloca ptr, align 8
  %test = icmp ne i64 %limit, 0
  br i1 %test, label %true, label %join
true:
  call void @pcc_gc_frame_enter(ptr @frame_map, ptr %root)
  br label %join
join:
  ret i64 0
''', "state disagrees at block join"),
])
def test_same_fail_closed_frame_protocol_error(body, reason):
    errors = []
    for packed in (False, True):
        prepared = _prepare(_ir(body))
        with pytest.raises(BackendUnavailable, match=reason) as exc:
            _plan(prepared, packed=packed)
        errors.append(str(exc.value))
    assert errors[0] == errors[1]


def test_owned_call_plane_releases_on_error(monkeypatch):
    prepared = _prepare(_primary_ir())
    func = prepared.functions[0]
    kernel = get_indexed_function_kernel(func)
    closed = []
    original = maps._PackedIndexedCallFacts.close

    def close(self):
        original(self)
        closed.append(self)

    def fail(*args, **kwargs):
        raise BackendUnavailable("primary planner error")

    monkeypatch.setattr(maps._PackedIndexedCallFacts, "close", close)
    monkeypatch.setattr(maps, "build_function_stack_map_plan", fail)
    with pytest.raises(BackendUnavailable, match="primary planner error"):
        maps._build_x86_plan_with_owned_call_plane(
            func, prepared.globals_, "x86_64-linux", "", None, None, kernel,
        )
    assert len(closed) == 1 and closed[0].call_rows._closed


@pytest.mark.parametrize("tail,separator", [
    ("", False),
    ("  %again = icmp ne i64 %limit, 0\n", True),
])
def test_loop_record_preserves_original_instruction_ordinal(tail, separator):
    terminator = "  br i1 %again, label %loop, label %done" if tail else "  br label %loop"
    body = (
        "entry:\n  br label %loop\nloop:\n"
        "  call void @pcc_thread_safepoint()\n" + tail + terminator
        + ("\ndone:\n  ret i64 0" if tail else "")
    )
    reference = _plan(_prepare(_ir(body)), packed=False)
    candidate = _plan(_prepare(_ir(body)), packed=True)
    assert reference == candidate
    assert any(row[0] == "loop" for row in candidate.terminator_prefix_labels) is separator


def test_owned_call_plane_releases_partially_built_rows(monkeypatch):
    prepared = _prepare(_primary_ir())
    func = prepared.functions[0]
    kernel = get_indexed_function_kernel(func)
    captured = []

    def fail(self, _kernel):
        self.call_rows.append3(1, 2, 3)
        captured.append(self)
        raise BackendUnavailable("primary packed scan error")

    monkeypatch.setattr(maps._PackedIndexedCallFacts, "build", fail)
    with pytest.raises(BackendUnavailable, match="primary packed scan error"):
        maps._build_x86_plan_with_owned_call_plane(
            func, prepared.globals_, "x86_64-linux", "", None, None, kernel,
        )
    assert len(captured) == 1
    assert all(arena._closed for arena in (
        captured[0].call_rows, captured[0].call_spans, captured[0].protocol_ids,
        captured[0].protocol_spans, captured[0].enter_ids))


@pytest.mark.parametrize("mode,shared", [("untimed", True), ("marked", True), ("unmarked", False)])
def test_owned_indexed_emitter_passes_private_globals_index(tmp_path, monkeypatch, mode, shared):
    from pcc.backend.indexed_phase_timing import ModulePhaseTiming, mark_worker_owned_phase_timing
    from pcc.backend.self_backend_indexed_codec import encode_indexed_module_file
    from pcc.backend.self_backend_indexed_emit import emit_indexed_module_file
    from pcc.backend.self_backend_parse import parse_self_backend_module
    from pcc.backend.self_backend_ir import ParsedFunction

    monkeypatch.setenv("PCC_PRECISE_STACKMAP_TABLES", "1")
    path = str(tmp_path / "input.pidx")
    encode_indexed_module_file(path, parse_self_backend_module(_primary_ir()))
    original = emitter.build_function_stack_map_plan
    seen = []

    def observe(func, globals_, **kwargs):
        kernel = get_indexed_function_kernel(func)
        assert type(func) is ParsedFunction and type(func.blocks) is list
        assert not func.blocks and type(func.block_map) is dict
        assert type(kernel) is IndexedFunctionKernel
        assert len(kernel.block_facts) == len(kernel.block_names) * 4
        assert len(kernel.instruction_metadata) % 4 == 0
        assert len(kernel.call_scalars) % 8 == 0
        if shared:
            assert type(kwargs["_globals_index"]) is list
        else:
            assert kwargs["_globals_index"] is None
        seen.append(func.name)
        return original(func, globals_, **kwargs)

    monkeypatch.setattr(emitter, "build_function_stack_map_plan", observe)
    output = tmp_path / "output.pco"
    timing = ModulePhaseTiming("packed_call_facts_test") if mode != "untimed" else None
    if mode == "marked":
        mark_worker_owned_phase_timing(timing)
    emit_indexed_module_file(path, str(output), "PCO", optimize=True, phase_timing=timing)
    assert seen == ["probe"]
    assert output.stat().st_size > 0
