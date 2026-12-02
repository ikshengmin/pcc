"""Opt-in Darwin host model: frozen measured shape and admission contracts."""

import sys

import pytest

from pcc.frontends.python import pipeline_frontend_indexed_stage as stage
from pcc.frontends.python import worker_resource_plan as policy

MIB = 1024 * 1024

# #661 static-method body was the v3 whole-variable-ratio outlier.
# #674 class_gen is an independent held-out largest completed backend.
STATIC_METHODS = [2088336, 208, 2438, 101888, 7872, 76828, 9488, 8568, 2228,
                  71964, 7564, 17991, 1891, 71964, 7564, 3662, 628, 14648, 2512,
                  2862, 568, 6000, 1136, 34, 22, 0, 0, 17136, 4456, 4284, 1114,
                  280, 272, 280, 272, 5792, 576, 4284, 1114, 310, 138, 74376,
                  10064, 9297, 1258, 17074, 1944]
CLASS_GEN = [11566430, 741, 7146, 1654368, 145656, 1332444, 116224, 285000,
             21540, 1375944, 116044, 343986, 29011, 1375944, 116044, 118543,
             9926, 474172, 39704, 13680, 3284, 30080, 6568, 18125, 1501, 0, 0,
             570000, 43080, 142500, 10770, 3852, 368, 3592, 332, 110128, 10464,
             142500, 10770, 11930, 1270, 1351512, 109096, 168939, 13637, 357674, 30534]


def _task(model, inputs, ready=True):
    return {"class": model, "inputs": list(inputs), "estimate_bytes": 0,
            "startup_prior_model": model, "prior_input_bytes": 1,
            "input_ready": ready}


def test_v4_is_explicit_and_exact_darwin_host_only():
    own = [sys.executable, "-m", "pcc"]
    enabled = {stage.HOST_PRIOR_V4_ENV: "1"}
    assert stage._host_indexed_prior_models("arm64-apple-darwin", own, {}) == (
        "host-indexed-frontend-v1", "host-indexed-backend-v3", True)
    assert stage._host_indexed_prior_models("arm64-apple-darwin", own, enabled) == (
        "host-indexed-frontend-v2", "host-indexed-backend-v4", True)
    assert stage._host_indexed_prior_models("x86_64-unknown-linux-gnu", own, enabled) == (
        "host-indexed-frontend-v1", "host-indexed-backend-v2", True)
    assert stage._host_indexed_prior_models("arm64-apple-darwin", ["native-pcc1"], enabled) == (
        "host-indexed-frontend-v1", "host-indexed-backend-v2", False)
    backend_only = {stage.HOST_PRIOR_V4_ENV: "backend-only"}
    assert stage._host_indexed_prior_models("arm64-apple-darwin", own, backend_only) == (
        "host-indexed-frontend-v1", "host-indexed-backend-v4", True)
    assert stage._host_indexed_prior_models("x86_64-unknown-linux-gnu", own, backend_only) == (
        "host-indexed-frontend-v1", "host-indexed-backend-v2", True)
    assert stage._host_indexed_prior_models("arm64-apple-darwin", ["native-pcc1"], backend_only) == (
        "host-indexed-frontend-v1", "host-indexed-backend-v2", False)


@pytest.mark.parametrize("shape,peak", ((STATIC_METHODS, 202981376), (CLASS_GEN, 1817182208)))
def test_v4_frozen_training_and_heldout_shape_covered(shape, peak):
    candidate = _task("host-indexed-backend-v4", shape)
    prior = policy.task_startup_prior_bytes(candidate)
    expected = policy.peak_reservation(
        64 * MIB + 78 * shape[0] + 123 * sum(shape[3::2]) + 119 * sum(shape[4::2]))
    assert prior == expected and prior >= policy.peak_reservation(peak)
    sample = policy.completed_task_observation(candidate, peak)
    assert policy.estimated_task_bytes(candidate, [sample]) == prior
    assert policy._choose_task_estimate(candidate, [sample], {}) == prior
    assert policy.is_indexed_backend_prior_model("host-indexed-backend-v4")
    candidate["input_ready"] = False
    assert policy.task_startup_prior_bytes(candidate) == 0


def test_frontend_v2_preserves_heldout_large_module_and_lowers_small_reader():
    large = [385025, 385025, 3060810, 3060810, 47083301, 1]
    task = _task("host-indexed-frontend-v2", large)
    assert policy.task_startup_prior_bytes(task) >= policy.peak_reservation(755105792)
    small = [1000, 1000, 10000, 10000, 47083301, 1]
    prior = policy.task_startup_prior_bytes(_task("host-indexed-frontend-v2", small))
    assert prior == policy.peak_reservation(224 * MIB + 180 * 11000 + 3 * 47083301)
    assert prior < policy.task_startup_prior_bytes(_task("host-indexed-frontend-v1", small))
    # Independent original #682 held-out miss: use the *old* FEv1 without refit.
    pipeline = [193871, 193871, 966427, 966427, 47187505, 1]
    padded = policy.peak_reservation(591380480)
    assert padded == 873443328
    assert policy.task_startup_prior_bytes(_task("host-indexed-frontend-v1", pipeline)) == 1066847882
    assert policy.task_startup_prior_bytes(_task("host-indexed-frontend-v2", pipeline)) == 865839202
    assert 865839202 < padded < 1066847882



def test_v4_completed_growth_retains_variable_only_scale_and_fit_guard():
    task = _task("host-indexed-backend-v4", STATIC_METHODS)
    prior = policy.task_startup_prior_bytes(task)
    # A genuine completed excess raises the same fixed-intercept slope; live
    # or missing observations cannot lower this forecast.
    sample = policy.completed_task_observation(task, 500 * MIB)
    padded = policy.peak_reservation(500 * MIB)
    assert padded > prior
    assert policy.estimated_task_bytes(task, [sample]) == padded
    assert policy._choose_task_estimate(task, [sample], {}) == padded
    assert policy.choose_task([0], [task], [sample], [1], 2, padded - 1,
                              guarded_calibration=True) == (-1, 0, False)
    assert policy.choose_task([0], [task], [sample], [], 2, padded - 1,
                              guarded_calibration=True) == (0, padded, True)
    wrong = (sample[0], sample[1], sample[2], ("host-indexed-backend-v3", prior))
    with pytest.raises(policy.WorkerMemoryError, match="prior binding"):
        policy.estimated_task_bytes(task, [wrong])


def test_experimental_measurement_selector_is_explicit_and_bound():
    from scripts import run_pcc_stage1_build as build

    env = {}
    with pytest.raises(ValueError, match="requires"):
        build._set_stage1_build_modes(env, with_threads=1, direct_indexed_emit=True,
                                     host_indexed_prior_v4=True)
    with pytest.raises(ValueError, match="ambient"):
        build._set_stage1_build_modes({stage.HOST_PRIOR_V4_ENV: "1"}, with_threads=1)
    build._set_stage1_build_modes(
        env, with_threads=1, direct_indexed_emit=True,
        host_indexed_process_split=True, host_indexed_prior_v4=True,
    )
    assert env[stage.HOST_PRIOR_V4_ENV] == "1"
    route = build._stage1_execution_route(
        requested=True, env=env, requested_prior_v4=True,
    )
    assert route["host_indexed_prior_v4_requested"] is True
    assert route["host_indexed_prior_v4_configured"] is True
    with pytest.raises(ValueError, match="mismatch"):
        build._stage1_execution_route(requested=True, env=env)
    env.pop(stage.HOST_PRIOR_V4_ENV)
    with pytest.raises(ValueError, match="mismatch"):
        build._stage1_execution_route(requested=True, env=env, requested_prior_v4=True)


def _logged_attempt(task, phase, shape, start, end, peak=64 * MIB):
    identity = (f"task={task} pid={100 + task} phase={phase!r} indices=[{task // 2}] "
                f"modules=['fixture{task // 2}'] module_count=1 mapping_offset=0 "
                f"reservation_bytes={200 * MIB} ")
    suffix = (f" input_count={len(shape)} inputs={shape!r} "
              f"class_sha256={('a' if task % 2 == 0 else 'b') * 64} cohort=-1")
    return [
        "pcc frontend admission event=start " + identity
        + f"available_bytes={2 * 1024 * MIB} peak_bytes=0 monotonic_s={start}" + suffix,
        "pcc frontend admission event=retire " + identity
        + f"available_bytes=0 peak_bytes={peak} monotonic_s={end}" + suffix,
    ]


def test_indexed_prior_replay_requires_complete_sealed_inventory():
    from scripts.ci_worker_size_prior_gate import replay_indexed_priors

    frontend = [1000, 1000, 10000, 10000, 47083301, 1]
    backend = [1000, 1, 1] + [10, 10] * 22
    rows = (_logged_attempt(0, "indexed-frontend", frontend, 1, 2)
            + _logged_attempt(1, "indexed-backend", backend, 2, 4))
    receipt = replay_indexed_priors("\n".join(rows), width=1)
    assert receipt["complete_modules"] == 1
    assert receipt["actual_observed_span_s"] == 3
    assert receipt["baseline"]["replayed_s"] == receipt["candidate"]["replayed_s"] == 3
    assert receipt["baseline"]["max_sum_observed_worker_peaks"] == 64 * MIB
    assert receipt["candidate"]["max_sum_observed_worker_peaks"] == 64 * MIB
    with pytest.raises(ValueError, match="incomplete"):
        replay_indexed_priors("\n".join(rows[:-1]))
    with pytest.raises(ValueError, match="uncancelled"):
        replay_indexed_priors("\n".join(rows[:-1] + [rows[-1].replace("retire", "cancel")]))
    with pytest.raises(ValueError, match="completion"):
        replay_indexed_priors("\n".join(rows[:-1] + [rows[-1].replace("fixture0", "wrong")]))
    excess = rows[:-1] + [rows[-1].replace(f"peak_bytes={64 * MIB}", f"peak_bytes={2 * 1024 * MIB}")]
    with pytest.raises(ValueError, match="does not cover"):
        replay_indexed_priors("\n".join(excess))


def test_v4_real_stage_plans_distinct_model_owners(tmp_path, monkeypatch):
    for mode in ("1", "backend-only"):
        root = tmp_path / mode
        root.mkdir()
        with monkeypatch.context() as patch:
            _check_v4_real_stage_plans(root, patch, mode)


def _check_v4_real_stage_plans(tmp_path, monkeypatch, mode):
    from pathlib import Path
    import shlex
    from pcc.frontends.python import worker_process_pool as pool
    from tests.python.test_host_indexed_process_split import _stage_fixture

    fixture = _stage_fixture(tmp_path, monkeypatch, count=2)
    for task in fixture["frontend_tasks"]:
        task["startup_prior_model"] = "host-codegen-module-v1"
    monkeypatch.setenv(stage.HOST_PRIOR_V4_ENV, mode)
    captured = []

    def capture(commands, tasks, width, budget, **kwargs):
        captured.extend(tasks)
        for request in fixture["requests"].values():
            Path(request["output_path"]).write_bytes(b"mock object")

    monkeypatch.setattr(pool, "run_resource_worker_processes", capture)
    stage.run_host_indexed_stage(
        fixture["commands"], fixture["manifests"], fixture["results"],
        fixture["chunks"], fixture["names"], fixture["ir_dir"],
        [sys.executable, "-m", "pcc"], 2, "FIXTURE_MODE=host", shlex.quote,
    )
    assert len(captured) == 4
    for frontend, backend in zip(captured[::2], captured[1::2]):
        frontend_model = "host-indexed-frontend-v1" if mode == "backend-only" else "host-indexed-frontend-v2"
        assert frontend["startup_prior_model"] == frontend_model
        assert frontend["class"].endswith("|" + frontend_model)
        assert backend["startup_prior_model"] == "host-indexed-backend-v4"
        assert "|host-indexed-backend-v4|" in backend["class"]
    policy.validate_handoff_slots(captured)
