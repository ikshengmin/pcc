"""Bounded worker-owned x64 emit child receipt, no default clock or log."""
import pytest
from pcc.backend import self_backend_x86_64_linux as x86
from pcc.backend.indexed_phase_timing import ModulePhaseTiming, mark_worker_owned_phase_timing

IR = '''target triple = "x86_64-unknown-linux-gnu"

define i64 @first(i64 %value) {
entry:
  %result = add i64 %value, 3
  ret i64 %result
}

define i64 @second(i64 %value) {
entry:
  %result = sub i64 %value, 2
  ret i64 %result
}
'''


def _fields(stderr):
    rows = [line for line in stderr.splitlines() if line.startswith('pcc x86 function emit subphases ')]
    assert len(rows) == 1
    return dict(field.split('=',1) for field in rows[0].split()[5:])


@pytest.mark.parametrize('post', (False, True))
def test_worker_owned_emit_detail_exact_assembly_and_counts(monkeypatch, capsys, post):
    monkeypatch.setenv('PCC_X86_FUNCTION_EMIT_DETAIL','1')
    monkeypatch.delenv('PCC_SELF_X86_TYPED_MIR', raising=False)
    monkeypatch.setattr(x86,'_POST_SELECTION_PASSES',post)
    expected=x86._emit_x86_64_module(IR)
    assert 'pcc x86 function emit subphases' not in capsys.readouterr().err
    timer=ModulePhaseTiming('actual.two_functions')
    mark_worker_owned_phase_timing(timer)
    actual=x86._emit_x86_64_module(IR,phase_timing=timer)
    fields=_fields(capsys.readouterr().err)
    assert actual==expected and len(timer.totals_ns)==16 and not timer.failed
    assert fields['module']=='actual.two_functions' and fields['clock_ok']=='1' and fields['functions']=='2'
    assert fields['typed_mir_direct_success']==fields['typed_mir_compact_success']=='0'
    optional={'typed_mir_direct','typed_mir_compact','post_frame_register','post_jump_thread','post_copy_retarget','post_pointer_retire'}
    for name in x86._X86_FUNCTION_EMIT_DETAIL_NAMES:
        count=int(fields[name+'_count'])
        if name.startswith('typed_mir'): assert count==0
        elif name in optional: assert count==(2 if post else 0)
        else: assert count==2
        assert int(fields[name+'_ns'])>=0
    assert sum(int(fields[name+'_ns'])for name in x86._X86_FUNCTION_EMIT_DETAIL_NAMES)<=timer.totals_ns[6]


def test_default_public_and_custom_emitter_do_not_create_detail(monkeypatch, capsys):
    expected=x86._emit_x86_64_module(IR)
    def forbidden(): pytest.fail('default/public/custom route allocated detail')
    monkeypatch.setattr(x86,'_X86FunctionEmitDetail',forbidden)
    monkeypatch.delenv('PCC_X86_FUNCTION_EMIT_DETAIL',raising=False)
    assert x86._emit_x86_64_module(IR)==expected
    regular=ModulePhaseTiming('regular.worker')
    mark_worker_owned_phase_timing(regular)
    assert x86._emit_x86_64_module(IR,phase_timing=regular)==expected
    monkeypatch.setenv('PCC_X86_FUNCTION_EMIT_DETAIL','1')
    assert x86._emit_x86_64_module(IR)==expected
    public=ModulePhaseTiming('public')
    assert x86._emit_x86_64_module(IR,phase_timing=public)==expected
    owned=ModulePhaseTiming('owned')
    mark_worker_owned_phase_timing(owned)
    original=x86._emit_function
    def custom(func, plan, *, phase_timing=None):
        return original(func,plan,phase_timing=phase_timing)
    monkeypatch.setattr(x86,'_emit_function',custom)
    assert x86._emit_x86_64_module(IR,phase_timing=owned)==expected
    assert 'pcc x86 function emit subphases' not in capsys.readouterr().err


@pytest.mark.parametrize('failure', ('start','end','backward','zero'))
def test_detail_clock_failure_preserves_existing_timer_and_counts(monkeypatch,capsys,failure):
    detail=x86._X86FunctionEmitDetail()
    original_timer=ModulePhaseTiming('unchanged')
    calls=[]
    def clock():
        calls.append(1)
        if failure=='zero': return 0
        if failure=='start' or (failure=='end' and len(calls)==2): raise RuntimeError('clock failed')
        return 100 if len(calls)==1 else 99
    monkeypatch.setattr(x86.time,'perf_counter_ns',clock)
    began=detail.start();detail.finish(0,began)
    detail.finish(13,detail.start());detail.finish(14,detail.start())
    detail.report('failed.clock')
    fields=_fields(capsys.readouterr().err)
    assert fields['clock_ok']=='0' and fields['functions']=='1'
    assert fields['initial_setup_count']==fields['builder_append_count']==fields['kernel_mapping_retire_count']=='1'
    assert not any(key.endswith('_ns') for key in fields)
    assert not original_timer.failed and original_timer.totals_ns==[0]*16


@pytest.mark.parametrize('compact', (False, True))
def test_detail_typed_mir_attempt_counts_and_exact_route(monkeypatch, capsys, compact):
    monkeypatch.setenv('PCC_SELF_X86_TYPED_MIR','1')
    monkeypatch.setenv('PCC_SELF_X86_TYPED_MIR_COMPACT','1' if compact else '0')
    monkeypatch.delenv('PCC_X86_FUNCTION_EMIT_DETAIL',raising=False)
    expected=x86._emit_x86_64_module(IR)
    capsys.readouterr()
    monkeypatch.setenv('PCC_X86_FUNCTION_EMIT_DETAIL','1')
    timer=ModulePhaseTiming('typed.route')
    mark_worker_owned_phase_timing(timer)
    actual=x86._emit_x86_64_module(IR,phase_timing=timer)
    fields=_fields(capsys.readouterr().err)
    assert actual==expected and fields['functions']=='2' and fields['clock_ok']=='1'
    selected='typed_mir_compact' if compact else 'typed_mir_direct'
    other='typed_mir_direct' if compact else 'typed_mir_compact'
    assert fields[selected+'_count']=='2' and fields[selected+'_success']=='2'
    assert fields[other+'_count']==fields[other+'_success']=='0'
    assert fields['initial_setup_count']==('0' if compact else '2')
    assert fields['prologue_count']==fields['instruction_select_emit_count']=='0'
    assert fields['builder_append_count']==fields['kernel_mapping_retire_count']=='2'
    assert sum(int(fields[name+'_ns'])for name in x86._X86_FUNCTION_EMIT_DETAIL_NAMES)<=timer.totals_ns[6]


def test_detail_finalize_only_worker_and_custom_add_denial(monkeypatch,capsys):
    from pcc.backend.indexed_phase_timing import mark_worker_owned_finalize_timing
    monkeypatch.setenv('PCC_X86_FUNCTION_EMIT_DETAIL','1')
    marker=[]
    def report(detail,name): marker.append((name,detail.counts[14]))
    monkeypatch.setattr(x86._X86FunctionEmitDetail,'report',report)
    canonical=ModulePhaseTiming('split.backend')
    mark_worker_owned_finalize_timing(canonical)
    custom=ModulePhaseTiming('custom.add')
    mark_worker_owned_finalize_timing(custom)
    original=custom.add
    custom.add=lambda phase,start: original(phase,start)
    # The split backend's stable observer is anchored to real stderr.
    with capsys.disabled():
        expected=x86._emit_x86_64_module(IR,phase_timing=canonical)
        assert x86._emit_x86_64_module(IR,phase_timing=custom)==expected
    assert marker==[('split.backend',2)]
