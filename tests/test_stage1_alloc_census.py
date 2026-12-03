"""The opt-in census must reject drift, not manufacture allocation totals."""
import hashlib
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/research'))
import alloc_census_runtime as runtime
import alloc_census_sources as sources
import alloc_census_decode as decode


def test_start_overlay_is_identity_bound_and_reversible():
    ir = b'''declare external void @exit(i32)
define external void @_start() {
entry:
  br label %call_main
call_main:
  %ret = call i64 () @pcc_process_call_main()
  %status = trunc i64 %ret to i32
  call void (i32) @exit(i32 %status)
  br label %end
end:
  %final = phi i64 [%ret, %call_main]
  unreachable
}
'''
    digest = hashlib.sha256(ir).hexdigest()
    edited = runtime.start_overlay(ir, digest)
    assert b'icmp eq i64 %ret, 0' in edited
    assert edited.count(b'call void () @pcc_perf_alloc_whole_finish()') == 1
    assert b'[%ret, %pcc.perf.whole.exit]' in edited
    with pytest.raises(ValueError, match='identity'):
        runtime.start_overlay(ir+b'\n', digest)
    wrong = ir.replace(b'@exit(i32 %status)', b'@exit(i32 0)')
    with pytest.raises(ValueError, match='exact main exit tail'):
        runtime.start_overlay(wrong, hashlib.sha256(wrong).hexdigest())


def test_alloc_census_rejects_empty_or_truncated_export(tmp_path):
    p = tmp_path/'allocation.raw'
    p.write_bytes(b'\0'*128)
    with pytest.raises(ValueError, match='truncated'):
        decode.parse(p, tmp_path/'missing-image', tmp_path/'missing-map')


def test_owner_drift_rejected():
    for rel in sources.OWNERS:
        with pytest.raises(ValueError, match='owner drift'):
            sources.overlay_source(rel, b'changed source')


def test_workflow_requires_three_markers_and_only_advisory_artifacts():
    workflow = (ROOT/'.github/workflows/pcc1-package-parity.yml').read_text()
    step = workflow.split('id: stage1_alloc_census\n', 1)[1].split('      - name:', 1)[0]
    assert 'steps.stage1_pco_inputs.outcome' in step
    assert "matrix.platform == 'linux-x86_64'" in step
    for marker in ('[stage1-x64-function-map]', '[stage1-x64-pco-inputs]', '[stage1-x64-alloc-census]'):
        assert marker in step
    # Fail closed like every native wheel step: an opted-in census failure
    # fails the job, and the evidence upload still runs on that failure.
    assert 'continue-on-error' not in step
    upload = workflow.split('name: Preserve native allocation census evidence\n', 1)[1].split('      - name:', 1)[0]
    assert "steps.stage1_alloc_census.outcome == 'failure'" in upload
    assert 'continue-on-error' not in upload
    assert 'allocation.raw' in upload and 'receipt.json' in upload
    assert 'relink-private' not in upload and 'alloc-census-work' not in upload


def test_native_c_helper_environment_does_not_inherit_python_worker_route(tmp_path):
    import stage1_alloc_census as census
    worker=census.env_for(tmp_path,tmp_path/'runtime.a')
    helper=census.c_helper_env(tmp_path,tmp_path/'runtime.a')
    assert worker['PCC_DIRECT_INDEXED_KERNEL_CAPTURE']=='1'
    assert worker['PCC_DIRECT_INDEXED_NATIVE_OBJECT']=='0'
    assert not any(k.startswith('PCC_DIRECT_') for k in helper)
    assert 'PCC_PYTHON_IR_PASSES' not in helper
    assert 'PCC_PY_FRONTEND_WORKER_TIMING' not in helper
    assert helper['PCC_HOST_PYTHON']==helper['PCC_HOST_PCC']=='/usr/bin/false'
    assert helper['PCC_RUNTIME_ARCHIVE']==worker['PCC_RUNTIME_ARCHIVE']


def test_empty_tuple_singleton_is_not_counted_as_an_allocation():
    import ast
    raw = (ROOT / 'pcc/runtime/py/py_tuple.py').read_text()
    edited = ast.parse(sources.edit_tuple(raw))
    fn = next(node for node in edited.body if isinstance(node, ast.FunctionDef) and node.name == 'py_tuple_new')
    singleton = next(i for i, node in enumerate(fn.body)
                     if isinstance(node, ast.If) and ast.unparse(node.test) == 'n == 0')
    assert ast.unparse(fn.body[singleton].body[0]) == 'return global_addr("pcc_empty_tuple_storage")'.replace('"', "'")
    allocation = next(i for i, node in enumerate(fn.body) if isinstance(node, ast.Assign)
                      and ast.unparse(node.value).startswith('pcc_gc_alloc('))
    capture = next(i for i, node in enumerate(fn.body) if isinstance(node, ast.AnnAssign)
                   and ast.unparse(node.target) == 'caller_pc')
    assert singleton < capture < allocation
    assert sum(isinstance(node, ast.Call) and ast.unparse(node.func) == 'pcc_perf_tuple_note'
               for node in ast.walk(fn)) == 2
