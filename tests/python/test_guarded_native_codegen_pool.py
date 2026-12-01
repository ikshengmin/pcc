"""Guarded codegen uses the existing measured pool, not a static serial prefix."""
import pytest
from pcc.frontends.python import pipeline_frontend_parallel as parallel


@pytest.mark.parametrize("native,budget,state,expected", [
    (True, "17179869184", "/private/guard", 0),
    (True, "17179869184", "", 2),
    (True, "0", "/private/guard", 2),
    (False, "17179869184", "/private/guard", 2),
])
def test_codegen_pool_preserves_inventory_and_guarded_width(monkeypatch, native, budget, state, expected):
    monkeypatch.setenv("PCC_WORKER_TREE_BUDGET_BYTES", budget)
    monkeypatch.setenv("PCC_WORKER_TREE_STATE_PATH", state)
    commands=["oversized-0", "oversized-1", "safe-2", "safe-3"]
    serial=parallel._serial_codegen_prefix_count(2,native)
    assert serial==expected
    calls=[]
    phases=[]
    parallel._run_regular_codegen_worker_pools(
        commands,2,serial,4,
        lambda batch,max_parallel:calls.append((list(batch),max_parallel)),
        {}, lambda profile:1, lambda profile,phase,started:phases.append(phase),
    )
    if expected:
        assert calls==[(commands[:2],1),(commands[2:],4)]
        assert phases==["multi_frontend_codegen_oversized_workers","multi_frontend_codegen_safe_workers"]
    else:
        assert calls==[(commands,4)]
        assert phases==["multi_frontend_codegen_guarded_workers"]
    assert [command for batch,width in calls for command in batch]==commands
