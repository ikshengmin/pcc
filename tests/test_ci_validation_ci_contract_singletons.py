"""The exact CI integration resource witnesses run in independent guards."""
from pathlib import Path

import pytest

from scripts import ci_validation_run as run


WEAKSET = "tests/python/test_ci_weakset_owners.py"
RESOURCE = "tests/python/test_worker_resource_plan.py"
EXPECTED = [
    *(f"{WEAKSET}::test_ci_weakset_explicit_owners[{program}-{owner}]"
      for program in ("weakset_order", "dynamic_set") for owner in ("pcc0", "pcc1")),
    *(f"{RESOURCE}::test_resource_acceptance_driver_native_five_collectors[{owner}]"
      for owner in ("pcc0", "pcc1")),
]


def _row(nodeid, *, lane="integration", groups=("worker_resource_fixtures",), selected=True):
    return {
        "file": nodeid.split("::", 1)[0],
        "canonical_nodeid": nodeid,
        "groups": list(groups),
        "lane": lane,
        "selected_by_repository": selected,
    }


def test_ci_contract_singletons_keep_exact_guard_and_worker_policy(tmp_path):
    assert list(run.CI_CONTRACT_INTEGRATION_SINGLETON_NODES) == EXPECTED
    rows = [_row(nodeid) for nodeid in EXPECTED]
    rows += [_row(WEAKSET + "::test_ci_weakset_ordinary", lane="ordinary", groups=())]
    legacy = run.batches(rows, "integration", compile_files=(WEAKSET,))
    assert legacy == [rows[:-1]]
    batches = run.campaign_batches(rows, "ci-contracts", "integration", compile_files=(WEAKSET,))
    assert batches == [[row] for row in rows[:-1]]
    assert [row for batch in batches for row in batch] == legacy[0]
    assert all(run.campaign_batch_workers(batch, "ci-contracts", "integration", (WEAKSET,), 2) == 2
               for batch in batches)
    assert run.campaign_batches(rows, "shared", "integration", compile_files=(WEAKSET,)) == legacy
    assert run.campaign_batches(rows, "ci-contracts", "ordinary", compile_files=(WEAKSET,)) == [[rows[-1]]]
    assert run.DEFAULT_WORKERS == 6
    for batch in batches:
        command = run.guarded_command(tmp_path, run.pytest_command(tmp_path, [batch[0]["file"]], workers=2))
        assert command[command.index("--timeout") + 1] == "90"
        assert command[command.index("--auto-tree-rss-ceiling-bytes") + 1] == "1073741824"
        assert command[command.index("--min-tree-rss-bytes") + 1] == "1073741824"
        assert command[command.index("-n") + 1] == "2"
        assert "--performance-lock" in command
    with pytest.raises(ValueError, match="compile-worker policy"):
        run.campaign_batch_workers(batches[-1], "ci-contracts", "integration", (), 6)


@pytest.mark.parametrize("change", ["missing", "duplicate", "extra", "combined_group", "new_module_member"])
def test_ci_contract_singleton_owner_drift_fails_closed(change):
    rows = [_row(nodeid) for nodeid in EXPECTED]
    if change == "missing":
        rows.pop()
    elif change == "duplicate":
        rows.append(dict(rows[-1]))
    elif change == "extra":
        rows.append(_row("tests/new.py::test_unreviewed"))
    elif change == "combined_group":
        rows[0]["groups"].append("new_group")
    else:
        rows.append(_row(WEAKSET + "::test_unreviewed", groups=()))
    with pytest.raises(ValueError):
        run.campaign_batches(rows, "ci-contracts", "integration", compile_files=(WEAKSET,))


def test_ci_contract_singletons_keep_unmet_prerequisite_visible_and_other_nodes_atomic():
    rows = [_row(nodeid) for nodeid in EXPECTED]
    rows[2]["selected_by_repository"] = False
    independent = [_row("tests/different.py::test_a", groups=()),
                   _row("tests/different.py::test_b", groups=())]
    rows += independent
    legacy = run.batches(rows, "integration", compile_files=(WEAKSET,))
    batches = run.campaign_batches(rows, "ci-contracts", "integration", compile_files=(WEAKSET,))
    assert batches[0] == independent
    assert [row for batch in batches for row in batch] == [row for batch in legacy for row in batch]
    assert rows[2]["canonical_nodeid"] not in {row["canonical_nodeid"] for batch in batches for row in batch}
    assert rows[2]["selected_by_repository"] is False
