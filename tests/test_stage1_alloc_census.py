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


def test_allocator_route_overlay_only_owns_allocator_returns():
    raw=(ROOT/'pcc/runtime/py/freestanding_allocator.py').read_bytes()
    assert sources.overlay_source('pcc/runtime/py/freestanding_allocator.py',raw)==raw
    assert 'freestanding_allocator' in runtime.SELECTED
    ir=b'''declare external ptr @pcc_allocator_allocate_raw(i64, i64)
define external ptr @pcc_allocator_alloc_object(i64 %size) "no-builtins" {
entry:
  ret ptr null
direct:
  %raw = call ptr (i64, i64) @pcc_allocator_allocate_raw(i64 %size, i64 16)
  ret ptr %raw
failure:
  ret ptr null
small:
  %small = phi ptr [%other, %previous]
  ret ptr %small
}
'''
    digest=hashlib.sha256(ir).hexdigest()
    edited=runtime.allocator_overlay(ir,digest)
    assert edited.count(b'call void (i64, ptr) @pcc_perf_alloc_route_note_pointer')==4
    assert edited.count(b'ptr null)')==2
    assert b'ptr %raw)\n  ret ptr %raw' in edited
    assert b'ptr %small)\n  ret ptr %small' in edited
    with pytest.raises(ValueError,match='identity'):
        runtime.allocator_overlay(ir+b'\n',digest)
    for wrong in (ir.replace(b'  ret ptr %small\n',b''),ir.replace(b'phi ptr',b'load ptr'),ir.replace(b'@pcc_allocator_allocate_raw(i64 %size, i64 16)',b'@pcc_allocator_allocate_raw(i64 %size, i64 8)'),ir+b'@pcc_perf_alloc_route_note_pointer'):
        with pytest.raises(ValueError):
            runtime.allocator_overlay(wrong,hashlib.sha256(wrong).hexdigest())

def _route_plane(*,bad=None):
    import struct
    data=bytearray(decode.ROUTE_BYTES)
    def row(route,lane,n,b,u,physical):
        struct.pack_into('<4Q',data,(route*14+lane)*32,n,b,u,physical)
    row(0,2,1,40,48,80)
    row(1,2,1,40,48,96)
    row(2,2,1,40,64,112)
    row(2,4,1,72,128,176)
    row(3,13,1,16385,20432,20480)
    row(0,5,3,96+112+128,384,480)
    for i,b in enumerate((96,112,128)):
        struct.pack_into('<2Q',data,2016+i*16,1,b)
    if bad:bad(data,row)
    return bytes(data)


def test_route_plane_v3_exact_geometry_and_reconciliation():
    report=decode.decode_routes(_route_plane(),8,16913)
    assert report['allocator_success']==report['managed_success']==8
    assert [x['actual_usable_class'] for x in report['rows']]==[48,128,48,64,128,None]
    assert report['class128_subbins'][0]['requested_bytes']==96
    assert report['class128_subbins'][1]['requested_bytes']==112
    assert report['class128_subbins'][2]['requested_bytes']==128

@pytest.mark.parametrize('which',('illegal_lane','empty_row','wrong_usable','wrong_physical','direct_extent','overflow','failure','subbin_range','subbin_reconcile'))
def test_route_plane_fails_closed(which):
    import struct
    def bad(data,row):
        if which=='illegal_lane':row(3,0,1,16,16,64)
        elif which=='empty_row':row(0,0,0,16,16,48)
        elif which=='wrong_usable':row(0,2,1,40,64,96)
        elif which=='wrong_physical':row(1,2,1,40,48,80)
        elif which=='direct_extent':row(3,13,1,16385,16385,16433)
        elif which=='overflow':row(0,2,1<<63,40,48,80)
        elif which=='failure':struct.pack_into('<Q',data,1792,1)
        elif which=='subbin_range':struct.pack_into('<Q',data,2016+8,97)
        elif which=='subbin_reconcile':struct.pack_into('<2Q',data,2016,0,0)
    with pytest.raises(ValueError):decode.decode_routes(_route_plane(bad=bad),8,16913)


def test_route_plane_rejects_wrong_census_totals_and_extent():
    for n,b in ((7,16913),(8,16914)):
        with pytest.raises(ValueError,match='reconciliation'):decode.decode_routes(_route_plane(),n,b)
    for plane in (_route_plane()[:-1],_route_plane()+b'\0'):
        with pytest.raises(ValueError,match='extent'):decode.decode_routes(plane,8,16913)


def _synthetic_route_export(version):
    import struct
    h=[decode.MAGIC,version,1,decode.SNAP,decode.DENSE*8,0,decode.SITE*48,decode.ARITY,1,96,0,0,0,0,decode.STRING_BYTES if version>=2 else 0,decode.ROUTE_BYTES if version==3 else 0]
    snap=bytearray(decode.SNAP)
    struct.pack_into('<5Q',snap,32+9*40,1,96,1,96,0)
    route=bytearray(decode.ROUTE_BYTES if version==3 else 0)
    if route:
        struct.pack_into('<4Q',route,5*32,1,96,128,160)
        struct.pack_into('<2Q',route,2016,1,96)
    return struct.pack('<16Q',*h)+bytes(snap)+bytes(2*decode.DENSE*8+decode.SITE*48+2*decode.ARITY*8+h[14])+bytes(route)+struct.pack('<Q',decode.TERM)


@pytest.mark.parametrize('version',(1,2,3))
def test_route_export_preserves_v1_v2_compatibility(monkeypatch,version):
    data=_synthetic_route_export(version)
    monkeypatch.setattr(decode,'read',lambda *args:data)
    monkeypatch.setattr(decode,'map_sites',lambda *args:([],{'image_sha256':'synthetic'},[[],[]]))
    result=decode.parse('a','b','c')
    assert result['total_success']==1 and result['total_bytes']==96
    assert ('allocator_routes' in result)==(version==3)
    assert ('string_origins' in result)==(version>=2)


@pytest.mark.parametrize('corruption',('truncated','trailing','wrong_header','wrong_terminal'))
def test_v3_route_export_rejects_bad_envelope(monkeypatch,corruption):
    data=bytearray(_synthetic_route_export(3))
    if corruption=='truncated':data.pop()
    elif corruption=='trailing':data+=b'\0'
    elif corruption=='wrong_header':data[120]=0
    elif corruption=='wrong_terminal':data[-1]^=1
    monkeypatch.setattr(decode,'read',lambda *args:bytes(data))
    with pytest.raises(ValueError):decode.parse('a','b','c')
