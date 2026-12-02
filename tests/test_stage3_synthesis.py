"""Stage 3 tests for ModelProvider, BehavioralContract, anti-leakage, and PatchSynthesizer."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from taskfactory.config import load_factory_config
from taskfactory.llm import (
    LLMConfigurationError,
    LiteLLMProvider,
    MockModelProvider,
    extract_json_payload,
)
from taskfactory.patch_synthesizer import (
    EditApplicationError,
    FileEdit,
    apply_file_edits,
    synthesize_reference_solution,
)
from taskfactory.planner import BehavioralAxis
from taskfactory.repo_adapter import PythonClickCartographer
from taskfactory.repo_manager import RepoManager
from taskfactory.spec_generator import (
    BehavioralContract,
    PublicAPIChange,
    generate_validated_portfolio,
    lint_instruction_md,
    render_instruction_md,
    synthesize_behavioral_contract,
)
from tests.test_stage2_cartographer_planner import (
    _create_mini_click_repo,
    _sample_five_proposals,
)


def test_extract_json_payload_handles_fences_and_prose() -> None:
    raw = "Here is your output:\n```json\n{\"hello\": \"world\", \"n\": 3}\n```\nDone!"
    parsed = extract_json_payload(raw)
    assert parsed == {"hello": "world", "n": 3}


def test_litellm_provider_checks_missing_key_without_leaking(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("TASKFACTORY_LLM_PROVIDER", "gemini")
    cfg = load_factory_config(tmp_path)
    provider = LiteLLMProvider(cfg)
    with pytest.raises(LLMConfigurationError, match="GEMINI_API_KEY"):
        provider.validate_credentials_present()


def test_lint_instruction_md_catches_leakage_and_bugfix_framing() -> None:
    good_contract = BehavioralContract(
        slug="task-01-duration-param",
        axis=BehavioralAxis.PARAMETER_PARSING_TYPES,
        title="Add Duration ParamType supporting compact time strings",
        problem_statement=(
            "Implement a new Duration parameter type that parses human-friendly "
            "duration strings into datetime.timedelta objects."
        ),
        public_api_changes=[
            PublicAPIChange(
                module_rel_path="src/click/types.py",
                symbol="Duration",
                change_kind="new_class",
                signature_or_flag="class Duration(ParamType)",
                behavior_summary="Parses integer suffixes s, m, h, d into timedelta.",
            )
        ],
        functional_requirements=[
            "Accept suffixed values like 30s, 5m, 2h, and 1d.",
            "Raise BadParameter when input is malformed or negative.",
        ],
        edge_cases=[
            "Zero duration '0s' resolves to timedelta(0).",
            "Passing an already-converted timedelta returns it unchanged.",
        ],
        backward_compatibility_invariants=[
            "Existing ParamType subclasses remain unchanged.",
        ],
        acceptance_criteria=[
            "Duration.convert returns datetime.timedelta for valid strings.",
            "Invalid inputs fail with BadParameter.",
        ],
        target_modules=["src/click/types.py"],
        regression_test_files=["tests/test_types.py"],
    )
    clean_md = render_instruction_md(good_contract)
    clean_res = lint_instruction_md(clean_md)
    assert clean_res.passed, clean_res.violations

    leaked_md = clean_md + "\nSee tests/test_duration.py and /solution/solve.sh.\n"
    leaked_res = lint_instruction_md(leaked_md)
    assert not leaked_res.passed
    assert len(leaked_res.violations) >= 2


def test_generate_validated_portfolio_repairs_duplicate_first_draft(tmp_path: Path) -> None:
    repo_dir, base_sha = _create_mini_click_repo(tmp_path)
    cartography = PythonClickCartographer().analyze(repo_dir, base_sha, release_tag="8.5.1")

    valid_five = _sample_five_proposals()
    bad_first_draft = list(valid_five)
    # Create an invalid first draft where slot 5 duplicates slot 1's symbol and title.
    bad_first_draft[4] = valid_five[0].model_copy(
        update={
            "slot_index": 5,
            "slug": "task-05-dup",
            "axis": BehavioralAxis.OUTPUT_FORMATTING_TESTING,
        }
    )

    mock_llm = MockModelProvider(
        responses=[
            json.dumps({"proposals": [p.model_dump(mode="json") for p in bad_first_draft]}),
            json.dumps({"proposals": [p.model_dump(mode="json") for p in valid_five]}),
        ]
    )

    plan, usages = generate_validated_portfolio(mock_llm, cartography)
    assert plan.passes_diversity_gate
    assert len(usages) == 2
    assert len(mock_llm.calls) == 2


def test_apply_file_edits_blocks_traversal_and_syntax_errors(tmp_path: Path) -> None:
    src = tmp_path / "src" / "click"
    src.mkdir(parents=True)
    (src / "types.py").write_text("x = 1\n", encoding="utf-8")

    with pytest.raises(EditApplicationError, match="outside allowed"):
        apply_file_edits(
            tmp_path,
            [FileEdit(rel_path="tests/test_a.py", search_block="a", replace_block="b")],
        )

    with pytest.raises(EditApplicationError, match="SyntaxError"):
        apply_file_edits(
            tmp_path,
            [FileEdit(rel_path="src/click/types.py", search_block="x = 1", replace_block="def bad(:")],
        )


def test_synthesize_contract_and_patch_with_repair_loop(tmp_path: Path) -> None:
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
            "Implement a DurationParamType subclass of ParamType in src/click/types.py "
            "that parses human-readable durations into seconds."
        ),
        public_api_changes=[
            PublicAPIChange(
                module_rel_path="src/click/types.py",
                symbol="ParamType",
                change_kind="new_subclass",
                signature_or_flag="class DurationParamType(ParamType)",
                behavior_summary="Parses integer durations suffixed with s or m into seconds.",
            )
        ],
        functional_requirements=[
            "Support integer suffixes 's' and 'm' returning total seconds as int.",
            "Raise ValueError on unsupported duration suffixes.",
        ],
        edge_cases=[
            "'0s' returns 0.",
            "Integer input passes through unchanged.",
        ],
        backward_compatibility_invariants=[
            "Base ParamType.convert continues returning values untouched.",
        ],
        acceptance_criteria=[
            "DurationParamType().convert('2m', None, None) returns 120.",
            "Invalid suffix raises ValueError.",
        ],
        target_modules=["src/click/types.py"],
        regression_test_files=["tests/test_types.py"],
    ).model_dump_json()

    # Attempt 1 intentionally breaks existing ParamType.convert so regression test fails,
    # triggering Attempt 2 repair!
    broken_edit = {
        "edits": [
            {
                "rel_path": "src/click/types.py",
                "search_block": "    def convert(self, value, param, ctx):\n        return value",
                "replace_block": "    def convert(self, value, param, ctx):\n        return 'BROKEN'",
                "explanation": "Intentional broken first attempt",
            }
        ],
        "implementation_notes": "Broken first draft",
    }
    fixed_edit = {
        "edits": [
            {
                "rel_path": "src/click/types.py",
                "search_block": "    def convert(self, value, param, ctx):\n        return value",
                "replace_block": (
                    "    def convert(self, value, param, ctx):\n"
                    "        return value\n\n\n"
                    "class DurationParamType(ParamType):\n"
                    "    def convert(self, value, param, ctx):\n"
                    "        if isinstance(value, int):\n"
                    "            return value\n"
                    "        if isinstance(value, str) and value.endswith('m'):\n"
                    "            return int(value[:-1]) * 60\n"
                    "        if isinstance(value, str) and value.endswith('s'):\n"
                    "            return int(value[:-1])\n"
                    "        raise ValueError(f'Invalid duration: {value!r}')"
                ),
                "explanation": "Add DurationParamType preserving ParamType.convert",
            }
        ],
        "implementation_notes": "Clean additive subclass",
    }

    mock_llm = MockModelProvider(
        responses=[
            contract_json,
            json.dumps(broken_edit),
            json.dumps(fixed_edit),
        ]
    )

    contract, instruction_md, lint_res, _ = synthesize_behavioral_contract(
        mock_llm, proposal, repo_dir, cartography
    )
    assert lint_res.passed, lint_res.violations
    assert "DurationParamType" in instruction_md

    solution = synthesize_reference_solution(
        provider=mock_llm,
        config=cfg,
        repo_manager=repo_manager,
        source_repo_dir=repo_dir,
        base_commit=base_sha,
        contract=contract,
        max_repairs=2,
    )
    assert solution.repair_attempts == 1
    assert solution.regression_passed is True
    assert solution.touched_files == ["src/click/types.py"]
    assert "class DurationParamType" in solution.patch_text

    # Independently confirm patch applies cleanly on a fresh checkout.
    fresh = repo_manager.create_isolated_checkout(
        repo_dir, base_sha, tmp_path / "fresh_verify"
    )
    proc = subprocess.run(
        ["git", "apply", "--check", "-"],
        cwd=fresh,
        input=solution.patch_text,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
