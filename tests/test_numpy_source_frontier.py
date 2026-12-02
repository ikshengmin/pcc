"""Source/receipt contract tests. Compiler attempts belong to the explicit CI runner."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

import pytest

from scripts import numpy_source_frontier as frontier


def manifest():
    return json.loads(frontier.MANIFEST.read_text())


def test_numpy_frontier_pins_full_original_tus_not_scalar_extractions():
    lock = manifest()
    assert lock["version"] == "2.4.4"
    assert lock["translation_units"] == {
        "c": "numpy/_core/src/multiarray/alloc.c",
        "cxx": "numpy/_core/src/npymath/halffloat.cpp",
    }
    assert lock["git_tree"] == "7ecab3aabe64431c219f35f3d65fb2d75edbe286"
    assert lock["upstream_archive_sha256"] is None
    for name in lock["translation_units"].values():
        assert len(lock["sha256"][name]) == 64
    assert "vendored-meson/meson/COPYING" in lock["sha256"]


def test_host_frontier_cannot_promote_production_stages():
    report = frontier.initial_report(manifest())
    assert report["production_qualified"] is False
    assert all(row["status"] == "UNRUN" for row in report["stages"].values())
    assert report["host_pcc_development"] == []
    assert report["limits"] == {"per_process_tree_seconds": 90, "tree_rss_bytes": 1024 ** 3}


@pytest.mark.parametrize("name", ["../outside", "/outside", "a//b", "a/./b", "a\\b", "C:/a", ""])
def test_source_paths_reject_noncanonical_spelling(tmp_path, name):
    with pytest.raises(ValueError, match="canonical"):
        frontier.source_path(tmp_path, name)


def test_compile_command_selects_public_pcc_object_route_without_cc(tmp_path):
    source = tmp_path / "halffloat.cpp"
    output = tmp_path / "halffloat.o"
    command = frontier.compile_command(source, output, [tmp_path / "headers"], interpreter="/owned-host/python")
    assert command == [
        "/owned-host/python", "-m", "pcc", "--backend=self", "--no-cache", "--emit-obj", str(output),
        "--cpp-arg=-I" + str(tmp_path / "headers"), str(source),
    ]
    assert not source.exists()  # Command construction never rewrites upstream input.


def test_native_missing_receipt_never_calls_a_compiler():
    report = frontier.initial_report(manifest())
    frontier.check_native(None, None, report)
    assert report["stages"]["native_pcc1"]["status"] == "BLOCKED"
    assert report["stages"]["numpy_import"]["status"] == "UNRUN"
    assert report["production_qualified"] is False


@pytest.mark.parametrize("receipt", [
    {"schema": "pcc.platform-bootstrap.v1", "source": {"commit": "current"},
     "stages": [{"stage": 1, "sha256": "fake-static-compiler"}]},
    {"schema": "pcc.platform-bootstrap.v1", "source": {"commit": "old-source"},
     "stages": [{"stage": 1, "sha256": "old-compiler"}]},
    {"schema": "pcc.platform-bootstrap.v1", "source": {"commit": "current"},
     "stages": [{"stage": 1, "sha256": "tampered-compiler"}], "qualified": True},
])
def test_fake_stale_or_tampered_receipts_cannot_admit_or_execute_a_compiler(
    tmp_path, monkeypatch, receipt,
):
    compiler = tmp_path / "pcc1"
    compiler.write_bytes(b"\x7fELF-not-a-proven-current-source-pcc1")
    receipt_path = tmp_path / "receipt.json"
    receipt_path.write_text(json.dumps(receipt))
    monkeypatch.setattr(frontier, "digest", lambda *a: pytest.fail("partial hash admission"))
    monkeypatch.setattr(frontier.subprocess, "run", lambda *a, **kw: pytest.fail("unadmitted launch"))
    monkeypatch.setattr(frontier.subprocess, "Popen", lambda *a, **kw: pytest.fail("unadmitted launch"))
    report = frontier.initial_report(manifest())
    frontier.check_native(compiler, receipt_path, report)
    stage = report["stages"]["native_pcc1"]
    assert stage["status"] == "BLOCKED"
    assert stage["compiler_supplied"] and stage["receipt_supplied"]
    assert "not admitted or executed" in stage["reason"]
    assert "command" not in stage and "process" not in stage
    assert report["production_qualified"] is False
    assert report["stages"]["build_scripts_meson"]["status"] == "BLOCKED"


def fake_source(tmp_path, monkeypatch):
    source = tmp_path / "project"
    source.mkdir()
    payload = b"int original(void) { return 7; }\n"
    (source / "original.c").write_bytes(payload)
    sha256 = hashlib.sha256(payload).hexdigest()
    blob = hashlib.sha1(b"blob " + str(len(payload)).encode() + b"\0" + payload).hexdigest()
    entry = b"100644 blob " + blob.encode() + b"\toriginal.c\0"
    def git(root, arguments, **kwargs):
        if arguments == ["rev-parse", "--verify", "HEAD^{commit}"]:
            return "pinned-commit\n"
        if arguments == ["rev-parse", "pinned-commit:project"]:
            return "pinned-tree\n"
        if arguments == ["rev-parse", "--path-format=absolute", "--git-path", "info/attributes"]:
            return str(tmp_path / "absent-info-attributes") + "\n"
        if arguments == ["ls-tree", "-r", "-z", "pinned-tree"]:
            return entry
        if arguments == ["check-attr", "--source=pinned-commit", "-z", "--stdin", "--all"]:
            assert kwargs["input"] == b"project/original.c\0"
            return b""
        pytest.fail("unexpected Git command: " + repr(arguments))
    monkeypatch.setattr(frontier, "git_source", git)
    lock = {"directory": "project", "git_tree": "pinned-tree",
            "sha256": {"original.c": sha256}, "source_scope": "test source",
            "upstream_archive_sha256": None}
    return source, lock


def test_full_tree_verifier_checks_original_bytes(tmp_path, monkeypatch):
    source, lock = fake_source(tmp_path, monkeypatch)
    result = frontier.verify_source(tmp_path, lock)
    assert result["file_count"] == 1
    (source / "original.c").write_text("int replaced(void) { return 0; }\n")
    with pytest.raises(ValueError, match="unchanged source"):
        frontier.verify_source(tmp_path, lock)


def test_unrecorded_generated_header_is_not_an_owned_input(tmp_path, monkeypatch):
    source, lock = fake_source(tmp_path, monkeypatch)
    (source / "_numpyconfig.h").write_text("#define GUESS 1\n")
    with pytest.raises(ValueError, match="unlocked source/generated"):
        frontier.verify_source(tmp_path, lock)


def git_fixture(tmp_path, attributes="*.bat text eol=crlf\n"):
    """CI-only real Git checkout inputs; no compiler or imported fixture code."""
    root = tmp_path / "repository"
    root.mkdir()
    env = dict(os.environ, GIT_ATTR_NOSYSTEM="1", GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull)

    def git(*arguments):
        return subprocess.check_output(
            ["git", "-c", "core.attributesFile=" + os.devnull, *arguments],
            cwd=root, env=env, timeout=30,
        )

    git("init", "-q")
    git("config", "user.name", "PCC fixture")
    git("config", "user.email", "fixture@example.invalid")
    git("config", "core.autocrlf", "false")
    source = root / "project"
    source.mkdir()
    (source / ".gitattributes").write_text(attributes)
    original = b"@echo off\necho original\n"
    (source / "original.bat").write_bytes(original)
    git("add", "project")
    git("commit", "-qm", "pinned original source")
    tree = git("rev-parse", "HEAD:project").decode().strip()
    lock = {"directory": "project", "git_tree": tree,
            "sha256": {"original.bat": hashlib.sha256(original).hexdigest()},
            "source_scope": "test source", "upstream_archive_sha256": None}
    return root, source, lock, original, git


@pytest.mark.parametrize("attributes", ("*.bat text eol=crlf\n", "*.bat eol=crlf\n"))
def test_git_pinned_text_checkout_preserves_canonical_and_working_byte_identities(tmp_path, attributes):
    root, source, lock, original, git = git_fixture(tmp_path, attributes)
    canonical = frontier.verify_source(root, lock)
    assert canonical["checkout_transformations"] == []
    assert canonical["checkout_content_sha256"] == canonical["content_sha256"]
    path = source / "original.bat"
    path.unlink()
    git("checkout", "HEAD", "--", "project/original.bat")
    checked_out = path.read_bytes()
    assert checked_out == original.replace(b"\n", b"\r\n")
    converted = frontier.verify_source(root, lock)
    assert path.read_bytes() == checked_out  # Verification never rewrites it.
    assert converted["git_tree"] == canonical["git_tree"]
    assert converted["content_sha256"] == canonical["content_sha256"]
    assert converted["checkout_content_sha256"] != canonical["checkout_content_sha256"]
    row, = converted["checkout_transformations"]
    assert row == {
        "path": "original.bat", "kind": "git-text-eol-crlf",
        "git_blob": frontier.blob_identity(original),
        "canonical_sha256": hashlib.sha256(original).hexdigest(),
        "checkout_sha256": hashlib.sha256(checked_out).hexdigest(),
    }
    assert frontier.verify_source(root, lock) == converted


@pytest.mark.parametrize("changed", [
    b"@echo off\r\necho edited\r\n",  # A real edit is not a checkout conversion.
    b"@echo off\r\necho original\n",  # Mixed endings are not the forward image.
    b"@echo off\r\r\necho original\r\n",
    b"@echo off\r\necho original",  # Missing final newline is an edit too.
])
def test_text_checkout_never_normalizes_away_unexpected_bytes(tmp_path, changed):
    root, source, lock, _original, _git = git_fixture(tmp_path)
    path = source / "original.bat"
    path.write_bytes(changed)
    with pytest.raises(ValueError, match="unchanged source"):
        frontier.verify_source(root, lock)
    assert path.read_bytes() == changed


@pytest.mark.parametrize("attributes", ("*.bat -text\n", "*.bat text eol=lf\n",
                                        "*.bat text=auto eol=crlf\n", ""))
def test_crlf_difference_requires_a_supported_explicit_pinned_text_rule(tmp_path, attributes):
    root, source, lock, original, _git = git_fixture(tmp_path, attributes)
    (source / "original.bat").write_bytes(original.replace(b"\n", b"\r\n"))
    with pytest.raises(ValueError, match="unchanged source"):
        frontier.verify_source(root, lock)


@pytest.mark.parametrize("attribute", ("filter=unowned", "filter=unspecified", "filter=unset", "-filter",
                                      "working-tree-encoding=UTF-8", "ident", "-ident", "crlf"))
def test_even_unchanged_files_cannot_authorize_unsupported_checkout_filters(tmp_path, attribute):
    root, _source, lock, _original, git = git_fixture(tmp_path, "*.bat text eol=crlf " + attribute + "\n")
    # A configured filter must never be invoked to obtain canonical bytes.
    git("config", "filter.unowned.smudge", "false")
    git("config", "filter.unowned.clean", "false")
    git("config", "filter.unowned.required", "true")
    with pytest.raises(ValueError, match="unsupported Git"):
        frontier.verify_source(root, lock)


def test_working_attributes_cannot_authorize_a_different_checkout(tmp_path):
    root, source, lock, original, _git = git_fixture(tmp_path, "*.bat text eol=lf\n")
    (source / ".gitattributes").write_text("*.bat text eol=crlf\n")
    (source / "original.bat").write_bytes(original.replace(b"\n", b"\r\n"))
    with pytest.raises(ValueError, match="unchanged source"):
        frontier.verify_source(root, lock)


def test_untracked_info_attributes_are_not_pinned_authority(tmp_path):
    root, _source, lock, _original, _git = git_fixture(tmp_path)
    (root / ".git/info/attributes").write_text("*.bat text eol=crlf\n")
    with pytest.raises(ValueError, match="untracked Git info/attributes"):
        frontier.verify_source(root, lock)


def test_exact_source_tree_is_still_required_before_attribute_admission(tmp_path):
    root, _source, lock, _original, _git = git_fixture(tmp_path)
    lock["git_tree"] = "0" * 40
    with pytest.raises(ValueError, match="source tree drift"):
        frontier.verify_source(root, lock)


def test_git_source_disables_external_attributes_and_object_replacements(tmp_path, monkeypatch):
    def read(command, **kwargs):
        assert command == ["git", "--no-replace-objects", "-c", "core.attributesFile=" + os.devnull,
                           "check-attr", "--source=pinned", "-z", "--stdin", "text"]
        assert kwargs["env"]["GIT_ATTR_NOSYSTEM"] == "1"
        return b""

    monkeypatch.setattr(frontier.subprocess, "check_output", read)
    frontier.git_source(tmp_path, ["check-attr", "--source=pinned", "-z", "--stdin", "text"])


def test_real_pinned_numpy_attributes_authorize_its_original_documentation_batch_file():
    lock = manifest()
    commit = frontier.git_source(frontier.ROOT, ["rev-parse", "--verify", "HEAD^{commit}"], text=True).strip()
    tree = frontier.git_source(frontier.ROOT, ["rev-parse", commit + ":" + lock["directory"]], text=True).strip()
    assert tree == lock["git_tree"]
    path = lock["directory"] + "/doc/make.bat"
    values = frontier.checkout_attributes(frontier.ROOT, commit, [path])[path]
    assert values["text"] == "set" and values["eol"] == "crlf"


def test_missing_source_attribute_capability_fails_without_fallback(tmp_path, monkeypatch):
    calls = []

    def read(root, arguments, **kwargs):
        calls.append(arguments)
        if arguments[0] == "rev-parse":
            return str(tmp_path / "absent-info-attributes") + "\n"
        raise subprocess.CalledProcessError(129, arguments, stderr=b"unknown option source")

    monkeypatch.setattr(frontier, "git_source", read)
    with pytest.raises(ValueError, match="git check-attr --source is required"):
        frontier.checkout_attributes(tmp_path, "pinned", ["project/original.bat"])
    assert len(calls) == 2 and calls[1][1] == "--source=pinned"


def test_canonical_fallback_bytes_must_match_the_exact_pinned_blob(tmp_path, monkeypatch):
    original = b"original\n"
    monkeypatch.setattr(frontier, "git_source", lambda *args, **kwargs: b"tampered\n")
    with pytest.raises(ValueError, match="canonical Git blob identity mismatch"):
        frontier.canonical_source_bytes(tmp_path, "original.bat", b"100644",
                                        frontier.blob_identity(original), b"original\r\n",
                                        {"text": "set", "eol": "crlf"})


def test_environment_blocks_external_tool_discovery_and_keeps_locale(tmp_path, monkeypatch):
    monkeypatch.setenv("LC_ALL", "C.UTF-8")
    monkeypatch.setenv("PCC_SOURCE_ROOT", "/old/source")
    monkeypatch.setenv("PCC_REPO_ROOT", "/old/repository")
    env = frontier.environment(tmp_path, tmp_path)
    assert env["LC_ALL"] == "C.UTF-8"
    assert Path(env["PATH"]).is_dir()
    assert list(Path(env["PATH"]).iterdir()) == []
    assert env["CC"] == env["CXX"] == env["PCC_HOST_PYTHON"]
    assert not Path(env["CC"]).exists()
    assert env["PCC_SELF_OBJ"] == env["PCC_SELF_LINK"] == "pcc"
    assert env["PCC_DISABLE_COMPILE_CACHE"] == "1"
    assert env["PCC_SOURCE_ROOT"] == env["PCC_REPO_ROOT"] == str(tmp_path)
    assert frontier.os.environ["PCC_SOURCE_ROOT"] == "/old/source"
    assert frontier.os.environ["PCC_REPO_ROOT"] == "/old/repository"


def test_public_numpy_config_plan_authenticates_complete_original_template():
    from scripts import numpy_source_config as config
    source = frontier.ROOT / manifest()["directory"]
    proof = config.plan(source, manifest())
    assert set(proof["input_sha256"]) == set(config.INPUTS)
    assert len(proof["values"]) == 21
    assert len(proof["size_symbols"]) == 16  # 15 unique types plus endian
    assert proof["values"]["NPY_SIZEOF_COMPLEX_FLOAT"] == 8
    assert proof["values"]["NPY_SIZEOF_COMPLEX_DOUBLE"] == 16
    assert proof["values"]["NPY_SIZEOF_COMPLEX_LONGDOUBLE"] == 32
    assert proof["values"]["NPY_ABI_VERSION"] == "0x02000000"
    assert proof["values"]["NPY_API_VERSION"] == "0x00000015"
    assert proof["values"]["NPY_NO_SMP"] == 0
    assert proof["visibility_source"] == (
        'int foo(void) __attribute__((visibility("hidden"))); int foo(void) { return 0; }')
    assert "_Static_assert(sizeof(Py_intptr_t) == 8" in proof["size_source"]
    assert "_Static_assert(sizeof(PY_LONG_LONG) == 8" in proof["size_source"]
    assert "_Static_assert(sizeof(off_t) == 8" in proof["size_source"]
    assert '_Static_assert(BYTE_ORDER == LITTLE_ENDIAN' in proof["size_source"]


def test_public_numpy_config_rejects_mutated_template_before_any_compilation(tmp_path):
    from scripts import numpy_source_config as config
    source = frontier.ROOT / manifest()["directory"]
    for relative in config.INPUTS:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes((source / relative).read_bytes())
    (tmp_path / config.TEMPLATE).write_bytes((source / config.TEMPLATE).read_bytes()+b"\n")
    with pytest.raises(ValueError, match="public config source pin mismatch"):
        config.plan(tmp_path, manifest())


def test_public_numpy_config_uses_actual_elf_visibility_not_compile_success():
    from scripts import numpy_source_config as config
    from pcc.backend.owned_object_emit import emit_owned_object
    from pcc.frontends.c.evaluator.c_evaluator import _compile_preprocessed_translation_unit_artifact
    from pcc.frontends.c.preprocessor import preprocess
    source = frontier.ROOT / manifest()["directory"]
    stock = config.plan(source, manifest())["visibility_source"]
    target = "x86_64-unknown-linux-gnu"
    artifact = _compile_preprocessed_translation_unit_artifact(
        "actual_stock_visibility", preprocess(stock, target_triple=target), target_triple=target)
    payload = emit_owned_object(artifact["ir_text"], target)
    # Current compiler accepts syntax as inert, but the actual symbol is DEFAULT.
    assert not config.prove_visibility(payload)
    other = _compile_preprocessed_translation_unit_artifact(
        "missing_stock_symbol", "int other(void){return 0;}", target_triple=target)
    with pytest.raises(ValueError, match="no unambiguous global function symbol"):
        config.prove_visibility(emit_owned_object(other["ir_text"], target))


def test_public_numpy_config_failure_never_exposes_an_include(tmp_path, monkeypatch):
    from scripts import numpy_source_config as config
    source = frontier.ROOT / manifest()["directory"]
    monkeypatch.setattr(config, "host_supported", lambda: True)
    def failed(command, **kwargs):
        assert 0 < kwargs["timeout"] <= config.CONFIG_PROOF_SECONDS < 90
        assert kwargs["rss_limit"] == 1024**3
        raise subprocess.CalledProcessError(1, command)
    report = {}
    result = config.produce(source, manifest(), tmp_path, [], run=failed,
                            compile_command=frontier.compile_command, env={}, cwd=tmp_path,
                            timeout=90, rss_limit=1024**3, report=report, interpreter="/owned/python")
    assert result is None and report["status"] == "BLOCKED"
    assert not (tmp_path/"public-config").exists()
    assert report["production_qualified"] is False
    assert "values" not in report


def test_stock_numpy_public_config_renderer_preserves_original_template(tmp_path):
    from scripts import numpy_source_config as config
    import sys
    source = frontier.ROOT / manifest()["directory"]
    proof = config.plan(source, manifest())
    input_file = tmp_path/"configuration.json"
    output = tmp_path/"_numpyconfig.h"
    input_file.write_text(json.dumps(proof["values"]))
    result = subprocess.run(config.render_command(source, source/config.TEMPLATE, output,
                                                 input_file, interpreter=sys.executable),
                            capture_output=True, timeout=5)
    assert result.returncode == 0, result.stderr
    config.validate_rendered(output.read_bytes(), proof["values"])
    assert b"#define NPY_VISIBILITY_HIDDEN\n" in output.read_bytes()
    assert b"#define NPY_SIZEOF_COMPLEX_LONGDOUBLE 32\n" in output.read_bytes()
    with pytest.raises(ValueError, match="does not match proved fields"):
        config.validate_rendered(output.read_bytes().replace(b"NPY_SIZEOF_COMPLEX_LONGDOUBLE 32",
                                                             b"NPY_SIZEOF_COMPLEX_LONGDOUBLE 16"),
                                 proof["values"])
    # A pure renderer test is not compiler capability evidence or production qualification.
    assert config.plan(source, manifest())["input_sha256"] == proof["input_sha256"]


@pytest.fixture(scope="module")
def original_numpy_api_inputs():
    lock = manifest()
    receipt = frontier.verify_source(frontier.ROOT, lock)
    return frontier.ROOT / lock["directory"], lock, receipt


def test_numpy_api_requires_full_original_source_admission(original_numpy_api_inputs):
    from scripts import numpy_source_api as api
    source, lock, receipt = original_numpy_api_inputs
    with pytest.raises(ValueError, match="full original NumPy tree"):
        api.plan(source, lock, {})
    proof = api.plan(source, lock, receipt)
    assert proof["source_git_tree"] == lock["git_tree"]
    assert len(proof["scanned_source_sha256"]) == 54
    assert proof["scanned_source_sha256"]["numpy/_core/src/multiarray/alloc.c"] == (
        lock["sha256"]["numpy/_core/src/multiarray/alloc.c"])


def test_numpy_api_stock_generation_preserves_original_tree_and_dependency(tmp_path, original_numpy_api_inputs):
    from scripts import numpy_source_api as api
    from scripts.platform_process_watchdog import run
    import sys
    source, lock, receipt = original_numpy_api_inputs
    report = {}
    result = api.produce(source, lock, receipt, tmp_path,
                         run=run, env=frontier.environment(frontier.ROOT, tmp_path),
                         cwd=frontier.ROOT, timeout=90, rss_limit=1024**3,
                         report=report, interpreter=sys.executable)
    assert result == tmp_path / "multiarray-api"
    assert report["status"] == "MULTIARRAY_API_EMITTED"
    assert report["production_qualified"] is False
    assert report["generated_sha256"] == {
        "__umath_generated.c": "72ad4a07198cf53291a52400e1abe31e0a8be570c5f9475ee0425d9c533ab7fa",
        "__multiarray_api.c": "9dd045e706dd77b17cff35af479d8c0ced109b5e7f3eb0820654a4e1d932e05f",
        "__multiarray_api.h": "260b8e85e2294969e6f6ebe5adf75964934e7f43f721712a41cd77c26c5a7821",
    }
    assert report["steps"][1]["command"][-2:] == [
        "--ignore", str(tmp_path/"multiarray-api-work"/"__umath_generated.c")]
    assert set(path.name for path in result.iterdir()) == set(api.OUTPUTS)
    assert frontier.verify_source(frontier.ROOT, lock) == receipt


def test_numpy_api_failure_never_exposes_generated_include(tmp_path, original_numpy_api_inputs):
    from scripts import numpy_source_api as api
    source, lock, receipt = original_numpy_api_inputs
    report = {}
    def failed(command, **kwargs):
        assert 0 < kwargs["timeout"] <= api.TOTAL_SECONDS
        assert kwargs["rss_limit"] == 1024**3
        raise subprocess.CalledProcessError(1, command)
    result = api.produce(source, lock, receipt, tmp_path,
                         run=failed, env={}, cwd=tmp_path,
                         timeout=90, rss_limit=1024**3,
                         report=report, interpreter="/owned/python")
    assert result is None and report["status"] == "BLOCKED"
    assert report["production_qualified"] is False
    assert not (tmp_path/"multiarray-api").exists()


from scripts import numpy_private_config_plan as private

def private_config_inputs():
    lock = manifest()
    return frontier.ROOT / lock['directory'], lock


def test_private_config_stock_probe_inventory_never_qualifies():
    source, manifest = private_config_inputs()
    planned = private.plan(source, manifest)
    rows = planned['probes']
    assert len(rows) == 134
    required = [row for row in rows if row['mandatory']]
    assert len(required) == 47
    assert sum(row['kind'] == 'function' for row in required) == 46
    assert [row['name'] for row in required if row['kind'] == 'run'] == ['longdouble']
    assert len({(row['kind'], row['name'], row.get('define')) for row in rows}) == len(rows)
    for row in rows:
        assert isinstance(row['source'], str) and row['source']
    assert planned['mode'] == 'SOURCE_ONLY_UNRUN'
    assert planned['production_qualified'] is False
    assert planned['cpu_values']['WITH_CPU_BASELINE_N'] == 0
    assert planned['cpu_values']['WITH_CPU_DISPATCH_N'] == 0


def test_private_config_plan_rejects_manifest_pin_drift():
    source, manifest = private_config_inputs()
    manifest['sha256']['numpy/_core/config.h.in'] = hashlib.sha256(b'other').hexdigest()
    with pytest.raises(ValueError, match='source pin missing or mismatched'):
        private.plan(source, manifest)


def test_private_config_plan_rejects_input_byte_drift(tmp_path):
    source, manifest = private_config_inputs()
    for name in private.PINS:
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes((source / name).read_bytes())
    p = tmp_path / 'numpy/_core/config.h.in'
    p.write_bytes(p.read_bytes() + b'\n')
    with pytest.raises(ValueError, match='source pin mismatch'):
        private.plan(tmp_path, manifest)


def test_private_config_plan_rejects_symlink(tmp_path):
    source, manifest = private_config_inputs()
    for name in private.PINS:
        p = tmp_path / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes((source / name).read_bytes())
    p = tmp_path / 'numpy/_core/config.h.in'
    p.unlink()
    p.symlink_to(source / 'numpy/_core/config.h.in')
    with pytest.raises(ValueError, match='original regular file'):
        private.plan(tmp_path, manifest)


def test_private_config_without_explicit_archive_never_calls_compiler(tmp_path):
    from scripts import numpy_source_private_config as private_producer
    source, lock = private_config_inputs()
    report = {}
    def forbidden(*a, **k):
        pytest.fail('private configuration launched without an explicit archive')
    value = private_producer.produce(source, lock, tmp_path, [], runtime_archive=None,
                                     run=forbidden, env={}, cwd=tmp_path, timeout=90,
                                     rss_limit=1024**3, report=report, interpreter='/owned/python')
    assert value is None and report['status'] == 'BLOCKED'
    assert not (tmp_path/'private-config').exists()
    assert report['production_qualified'] is False


def test_private_config_mandatory_proof_failure_never_exposes_headers(tmp_path, monkeypatch):
    from scripts import numpy_source_private_config as private_producer
    source, lock = private_config_inputs()
    monkeypatch.setattr(private_producer, 'host_supported', lambda: True)
    monkeypatch.setattr(private_producer, 'admission', lambda archive: {'archive': str(archive)})
    report = {}
    def failed(command, **kwargs):
        assert 0 < kwargs['timeout'] <= private_producer.PROOF_SECONDS < 90
        assert kwargs['rss_limit'] == 1024**3
        assert command[command.index('--worker') + 4] == '/owned/archive.a'
        raise subprocess.CalledProcessError(1, command)
    assert private_producer.produce(source, lock, tmp_path, ['/owned/headers'],
                                    runtime_archive='/owned/archive.a', run=failed, env={}, cwd=tmp_path,
                                    timeout=90, rss_limit=1024**3, report=report, interpreter='/owned/python') is None
    assert report['status'] == 'BLOCKED' and report['production_qualified'] is False
    assert 'values' not in report and not (tmp_path/'private-config').exists()


def test_private_config_rejects_incomplete_proof_before_any_value(tmp_path):
    from scripts import numpy_source_private_config as private_producer
    source, lock = private_config_inputs()
    with pytest.raises(ValueError, match='incomplete stock private config proof'):
        private_producer.validated_values(private.plan(source, lock), [], tmp_path, tmp_path)


def test_original_stock_templ_common_render_contains_unchanged_template_provenance(tmp_path):
    import sys
    from scripts import numpy_source_templates as template
    source, lock = private_config_inputs()
    report = {}
    def run(command, **kwargs):
        assert 0 < kwargs['timeout'] <= template.PROOF_SECONDS
        assert kwargs['rss_limit'] == 1024**3
        subprocess.run(command, cwd=kwargs['cwd'], env=kwargs['env'], check=True,
                       timeout=kwargs['timeout'], capture_output=True)
        return {'command': command}
    result = template.produce(source, lock, tmp_path, run=run, env=dict(os.environ),
                              cwd=tmp_path, timeout=90, rss_limit=1024**3,
                              report=report, interpreter=sys.executable)
    assert result == tmp_path / 'stock-templates'
    assert report['status'] == 'STOCK_HEADER_EMITTED' and report['production_qualified'] is False
    payload = (result/'templ_common.h').read_bytes()
    assert hashlib.sha256(payload).hexdigest() == report['generated_sha256']['templ_common.h']
    template.validate_render(payload, source)
    with pytest.raises(ValueError, match='render is incomplete'):
        template.validate_render(payload.replace(b'npy_mul_with_overflow_ulonglong', b'gone'), source)


def test_stock_template_failure_never_exposes_header(tmp_path):
    from scripts import numpy_source_templates as template
    source, lock = private_config_inputs()
    report = {}
    def failed(command, **kwargs):
        raise subprocess.CalledProcessError(1, command)
    assert template.produce(source, lock, tmp_path, run=failed, env={}, cwd=tmp_path,
                            timeout=90, rss_limit=1024**3, report=report, interpreter='/owned/python') is None
    assert report['status'] == 'BLOCKED' and report['production_qualified'] is False
    assert not (tmp_path/'stock-templates').exists()


def test_stock_numpy_tu_flags_follow_original_distinct_meson_targets(monkeypatch):
    from scripts import numpy_source_config as config
    monkeypatch.setattr(config, "host_supported", lambda: True)
    source, lock = private_config_inputs()
    c = frontier.stock_tu_cpp_args(source, lock, "c", lock["translation_units"]["c"])
    cxx = frontier.stock_tu_cpp_args(source, lock, "cxx", lock["translation_units"]["cxx"])
    assert c == ("-DNPY_INTERNAL_BUILD", "-DHAVE_NPY_CONFIG_H", "-D_FILE_OFFSET_BITS=64",
                 "-D_LARGEFILE_SOURCE=1", "-D_LARGEFILE64_SOURCE=1")
    assert cxx == ()
    cmd = frontier.compile_command(source/lock["translation_units"]["c"], Path("out.o"), [],
                                   interpreter="/owned/python", cpp_args=c)
    assert [arg for arg in cmd if arg.startswith("--cpp-arg=")] == ["--cpp-arg="+flag for flag in c]
    with pytest.raises(ValueError, match="unrecognized original"):
        frontier.stock_tu_cpp_args(source, lock, "cxx", lock["translation_units"]["c"])
    lock["sha256"]["numpy/meson.build"] = "0"*64
    with pytest.raises(ValueError, match="source pin mismatch"):
        frontier.stock_tu_cpp_args(source, lock, "c", lock["translation_units"]["c"])
