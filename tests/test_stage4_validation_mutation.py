"""Stage 4 tests for static AST security gates, AST mutation testing, and decoupled test synthesis."""

from __future__ import annotations

import json
from pathlib import Path

from taskfactory.config import load_factory_config
from taskfactory.harbor_schema import write_test_manifests
from taskfactory.llm import MockModelProvider
from taskfactory.mutation_tester import extract_changed_line_ranges, run_mutation_testing
from taskfactory.patch_synthesizer import (
    FileEdit,
    _extract_git_diff,
    apply_file_edits,
    synthesize_reference_solution,
)
from taskfactory.repo_adapter import PythonClickCartographer
from taskfactory.repo_manager import RepoManager
from taskfactory.security_gate import audit_patch_additions, audit_python_source
from taskfactory.spec_generator import (
    BehavioralContract,
    PublicAPIChange,
    synthesize_behavioral_contract,
)
from taskfactory.test_synthesizer import (
    compute_harbor_reward,
    synthesize_and_verify_tests,
)
from tests.test_stage2_cartographer_planner import (
    _create_mini_click_repo,
    _sample_five_proposals,
)


def test_security_gate_blocks_network_exec_secrets_and_trivial_tests() -> None:
    bad_network = "import socket\ndef test_x():\n    assert 1 == 1\n"
    res1 = audit_python_source(bad_network, require_tests=True)
    assert not res1.passed
    assert any("Forbidden module import" in v for v in res1.violations)

    bad_shell = "import subprocess\ndef test_x():\n    subprocess.run('dir', shell=True)\n    assert True\n"
    res2 = audit_python_source(bad_shell, require_tests=True)
    assert not res2.passed
    assert any("shell=True" in v for v in res2.violations)

    bad_trivial = "def test_nothing():\n    assert True\n"
    res3 = audit_python_source(bad_trivial, require_tests=True)
    assert not res3.passed
    assert any("non-trivial assertions" in v for v in res3.violations)

    bad_patch = (
        "+++ b/src/click/types.py\n"
        "+import requests\n"
        "+TOKEN = 'sk-abcdefghijklmnopqrstuvwxyz12345'\n"
    )
    patch_res = audit_patch_additions(bad_patch)
    assert not patch_res.passed
    assert len(patch_res.violations) >= 2


def test_compute_harbor_reward_matches_official_matrix() -> None:
    assert compute_harbor_reward(feature_passed=0, feature_total=4, regression_failed=0) == 0.0
    assert compute_harbor_reward(feature_passed=4, feature_total=4, regression_failed=0) == 1.0
    assert compute_harbor_reward(feature_passed=2, feature_total=4, regression_failed=0) == 0.5
    # Any regression test failure forces 0.0 even when all feature tests pass.
    assert compute_harbor_reward(feature_passed=4, feature_total=4, regression_failed=1) == 0.0


def test_mutation_testing_distinguishes_weak_vs_strong_feature_tests(tmp_path: Path) -> None:
    repo_dir, base_sha = _create_mini_click_repo(tmp_path / "repo")
    cfg = load_factory_config(tmp_path / "factory")
    cfg.ensure_directories()
    repo_manager = RepoManager(cfg)

    build_dir = repo_manager.create_isolated_checkout(
        repo_dir, base_sha, tmp_path / "build_patch"
    )
    apply_file_edits(
        build_dir,
        [
            FileEdit(
                rel_path="src/click/types.py",
                search_block="    def convert(self, value, param, ctx):\n        return value",
                replace_block=(
                    "    def convert(self, value, param, ctx):\n"
                    "        return value\n\n\n"
                    "class DurationParamType(ParamType):\n"
                    "    def convert(self, value, param, ctx):\n"
                    "        if isinstance(value, int) and not isinstance(value, bool):\n"
                    "            return value\n"
                    "        if isinstance(value, str) and value.endswith('m'):\n"
                    "            return int(value[:-1]) * 60\n"
                    "        if isinstance(value, str) and value.endswith('s'):\n"
                    "            return int(value[:-1])\n"
                    "        raise ValueError(f'Invalid duration: {value!r}')"
                ),
            )
        ],
    )
    duration_patch = _extract_git_diff(build_dir)
    changed_lines = extract_changed_line_ranges(duration_patch)
    assert "src/click/types.py" in changed_lines
    assert len(changed_lines["src/click/types.py"]) >= 10

    weak_test = (
        "from click.types import DurationParamType\n\n"
        "def test_only_exists():\n"
        "    assert DurationParamType is not None\n"
    )
    weak_report = run_mutation_testing(
        slug="weak-duration",
        config=cfg,
        repo_manager=repo_manager,
        source_repo_dir=repo_dir,
        base_commit=base_sha,
        patch_text=duration_patch,
        test_file_rel_path="tests/test_feature_duration.py",
        test_code=weak_test,
        max_mutants=6,
        min_required_score=0.80,
    )
    assert not weak_report.passed_mutation_gate
    assert weak_report.mutation_score == 0.0
    assert weak_report.survived_mutants == weak_report.total_mutants

    strong_test = (
        "import pytest\n"
        "from click.types import DurationParamType\n\n"
        "def test_minutes_and_seconds():\n"
        "    pt = DurationParamType()\n"
        "    assert pt.convert('2m', None, None) == 120\n"
        "    assert pt.convert('15s', None, None) == 15\n"
        "    assert pt.convert(42, None, None) == 42\n\n"
        "def test_invalid_duration_and_bool_rejected():\n"
        "    pt = DurationParamType()\n"
        "    with pytest.raises(ValueError):\n"
        "        pt.convert('10x', None, None)\n"
        "    with pytest.raises(ValueError):\n"
        "        pt.convert(True, None, None)\n"
    )
    strong_report = run_mutation_testing(
        slug="strong-duration",
        config=cfg,
        repo_manager=repo_manager,
        source_repo_dir=repo_dir,
        base_commit=base_sha,
        patch_text=duration_patch,
        test_file_rel_path="tests/test_feature_duration.py",
        test_code=strong_test,
        max_mutants=6,
        min_required_score=0.80,
    )
    assert strong_report.passed_mutation_gate, strong_report.model_dump()
    assert strong_report.mutation_score >= 0.80


def test_decoupled_test_synthesizer_rejects_bad_tests_and_verifies_full_matrix(
    tmp_path: Path,
) -> None:
    repo_dir, base_sha = _create_mini_click_repo(tmp_path / "repo")
    cfg = load_factory_config(tmp_path / "factory")
    cfg.ensure_directories()
    repo_manager = RepoManager(cfg)
    cartography = PythonClickCartographer().analyze(repo_dir, base_sha, release_tag="8.5.1")
    proposal = _sample_five_proposals()[0]

    contract_json = BehavioralContract(
        slug=proposal.slug,
        axis=proposal.axis,
        title=proposal.title,
        problem_statement=(
            "Implement DurationParamType(ParamType) in src/click/types.py supporting "
            "integer values as well as 'm' (minutes) and 's' (seconds) suffixes."
        ),
        public_api_changes=[
            PublicAPIChange(
                module_rel_path="src/click/types.py",
                symbol="ParamType",
                change_kind="new_subclass",
                signature_or_flag="class DurationParamType(ParamType)",
                behavior_summary="Converts '2m' -> 120, '15s' -> 15, int -> int; rejects bool/invalid.",
            )
        ],
        functional_requirements=[
            "Convert 'Nm' strings to N * 60 seconds and 'Ns' strings to N seconds.",
            "Reject booleans and unknown suffixes with ValueError.",
        ],
        edge_cases=["0s returns 0", "int values pass through unchanged"],
        backward_compatibility_invariants=["Base ParamType.convert unchanged."],
        acceptance_criteria=[
            "DurationParamType().convert('2m', None, None) == 120",
            "Bool raises ValueError",
        ],
        target_modules=["src/click/types.py"],
        regression_test_files=["tests/test_types.py"],
    ).model_dump_json()

    valid_edit = {
        "edits": [
            {
                "rel_path": "src/click/types.py",
                "search_block": "    def convert(self, value, param, ctx):\n        return value",
                "replace_block": (
                    "    def convert(self, value, param, ctx):\n"
                    "        return value\n\n\n"
                    "class DurationParamType(ParamType):\n"
                    "    def convert(self, value, param, ctx):\n"
                    "        if isinstance(value, int) and not isinstance(value, bool):\n"
                    "            return value\n"
                    "        if isinstance(value, str) and value.endswith('m'):\n"
                    "            return int(value[:-1]) * 60\n"
                    "        if isinstance(value, str) and value.endswith('s'):\n"
                    "            return int(value[:-1])\n"
                    "        raise ValueError(f'Invalid duration: {value!r}')"
                ),
                "explanation": "Implement DurationParamType",
            }
        ],
        "implementation_notes": "Clean subclass",
    }

    # Test Attempt 1: passes on unmodified base_commit (tests ParamType instead of DurationParamType),
    # so nop gate MUST reject it and trigger Attempt 2!
    nop_passing_bad_test = {
        "test_code": (
            "from click.types import ParamType\n\n"
            "def test_already_works_on_base():\n"
            "    assert ParamType().convert('x', None, None) == 'x'\n"
        ),
        "rationale": "Bad test accidentally passing on nop",
    }
    good_test_suite = {
        "test_code": (
            "import pytest\n"
            "from click.types import DurationParamType\n\n"
            "def test_duration_minutes_seconds_and_int():\n"
            "    pt = DurationParamType()\n"
            "    assert pt.convert('2m', None, None) == 120\n"
            "    assert pt.convert('0s', None, None) == 0\n"
            "    assert pt.convert(10, None, None) == 10\n\n"
            "def test_duration_rejects_invalid_and_bool():\n"
            "    pt = DurationParamType()\n"
            "    with pytest.raises(ValueError):\n"
            "        pt.convert('5d', None, None)\n"
            "    with pytest.raises(ValueError):\n"
            "        pt.convert(False, None, None)\n"
        ),
        "rationale": "Tests happy paths, edge cases, and error checks",
    }

    mock_llm = MockModelProvider(
        responses=[
            contract_json,
            json.dumps(valid_edit),
            json.dumps(nop_passing_bad_test),
            json.dumps(good_test_suite),
        ]
    )

    contract, instruction_md, lint_res, _ = synthesize_behavioral_contract(
        mock_llm, proposal, repo_dir, cartography
    )
    assert lint_res.passed

    solution = synthesize_reference_solution(
        provider=mock_llm,
        config=cfg,
        repo_manager=repo_manager,
        source_repo_dir=repo_dir,
        base_commit=base_sha,
        contract=contract,
    )

    verified = synthesize_and_verify_tests(
        provider=mock_llm,
        config=cfg,
        repo_manager=repo_manager,
        source_repo_dir=repo_dir,
        base_commit=base_sha,
        contract=contract,
        instruction_md=instruction_md,
        patch_text=solution.patch_text,
        max_repairs=2,
        min_mutation_score=0.80,
    )

    assert verified.repair_attempts == 1
    assert any("already passed on unmodified base code" in e.lower() for e in verified.error_history)
    assert verified.dual_check.passed_matrix
    assert verified.dual_check.nop_reward == 0.0
    assert verified.dual_check.oracle_reward == 1.0
    assert len(verified.fail_to_pass) == 2
    assert "tests/test_types.py::test_param_type_convert" in verified.pass_to_pass
    assert verified.mutation_report.passed_mutation_gate

    manifest_dir = tmp_path / "manifests"
    write_test_manifests(manifest_dir, verified.fail_to_pass, verified.pass_to_pass)
    assert (manifest_dir / "fail_to_pass.json").is_file()
    assert (manifest_dir / "pass_to_pass.json").is_file()
