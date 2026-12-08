"""Stage 7 tests for the FastAPI web prototype, live verification, sandboxes, and quota/BYOK."""

from __future__ import annotations

import io
import json
import os
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from taskfactory.cli import app
from taskfactory.config import load_factory_config
from taskfactory.llm import MockModelProvider
from taskfactory.pipeline import run_end_to_end_pipeline
from taskfactory.planner import BehavioralAxis, TaskProposal
from taskfactory.repo_manager import RepoManager
from taskfactory.spec_generator import BehavioralContract, PublicAPIChange
from taskfactory.web import create_app
from taskfactory.web_service import SlidingWindowQuota
from tests.test_stage6_integration import _create_rich_mini_click_repo


@pytest.fixture(scope="module")
def seeded_factory(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str]:
    """Create a complete mini Click cache + packaged Harbor tasks once per test module."""
    tmp_path = tmp_path_factory.mktemp("stage7_web")
    origin_repo, base_sha = _create_rich_mini_click_repo(tmp_path / "origin_click")
    factory_root = tmp_path / "factory"
    cfg = load_factory_config(factory_root)
    cfg.ensure_directories()
    repo_manager = RepoManager(cfg)
    # Seed cached git repo inside factory_root/workspaces/cache/click
    repo_manager.create_isolated_checkout(origin_repo, base_sha, cfg.repo_cache_dir)

    proposals = [
        TaskProposal(
            slot_index=1,
            slug="task-01-duration-type",
            axis=BehavioralAxis.PARAMETER_PARSING_TYPES,
            title="Add DurationParamType parsing integer second and minute suffixes",
            seam_id="seam_param_types",
            target_modules=["src/click/types.py"],
            target_symbols=["ParamType"],
            behavioral_mechanism="Converts strings ending with s or m to integer seconds.",
            user_interaction_change="Rejects booleans and unsupported duration units.",
            edge_cases=["0s returns 0", "int passes through unchanged"],
            regression_test_files=["tests/test_types.py"],
        ),
        TaskProposal(
            slot_index=2,
            slug="task-02-help-section-header",
            axis=BehavioralAxis.OUTPUT_FORMATTING_TESTING,
            title="Support titled banner blocks in HelpFormatter",
            seam_id="seam_help_formatting",
            target_modules=["src/click/formatting.py"],
            target_symbols=["HelpFormatter"],
            behavioral_mechanism="Renders uppercased underlined section headers into HelpFormatter buffer.",
            user_interaction_change="Produces consistent header divider lines when section text is non-empty.",
            edge_cases=["empty title raises ValueError", "custom underline character supported"],
            regression_test_files=["tests/test_formatting.py"],
        ),
        TaskProposal(
            slot_index=3,
            slug="task-03-group-aliases",
            axis=BehavioralAxis.COMMAND_DISPATCH_LIFECYCLE,
            title="Support command alias resolution in Group",
            seam_id="seam_command_group",
            target_modules=["src/click/core.py"],
            target_symbols=["Group"],
            behavioral_mechanism="Registers alias strings pointing to canonical command keys.",
            user_interaction_change="Group resolves alias names during lookup.",
            edge_cases=["missing target raises KeyError", "duplicate alias fails"],
            regression_test_files=["tests/test_commands.py"],
        ),
        TaskProposal(
            slot_index=4,
            slug="task-04-env-cascade",
            axis=BehavioralAxis.CONTEXT_ENV_RESOLUTION,
            title="Add ordered prefix fallback helper on Context",
            seam_id="seam_context_env",
            target_modules=["src/click/core.py"],
            target_symbols=["Context"],
            behavioral_mechanism="Looks up ordered candidate names on Context defaults.",
            user_interaction_change="Fallback chain returns first matching entry.",
            edge_cases=["empty list returns None", "missing key falls back"],
            regression_test_files=["tests/test_commands.py"],
        ),
        TaskProposal(
            slot_index=5,
            slug="task-05-error-code-hint",
            axis=BehavioralAxis.DIAGNOSTICS_ERROR_RECOVERY,
            title="Attach contextual hint suffix in UsageError",
            seam_id="seam_exceptions_diag",
            target_modules=["src/click/exceptions.py"],
            target_symbols=["UsageError"],
            behavioral_mechanism="Formats UsageError messages with optional recovery hints.",
            user_interaction_change="Errors include Hint prefix when hint is set.",
            edge_cases=["None hint omitted", "empty hint ignored"],
            regression_test_files=["tests/test_types.py"],
        ),
    ]
    contract_1 = BehavioralContract(
        slug="task-01-duration-type",
        axis=BehavioralAxis.PARAMETER_PARSING_TYPES,
        title=proposals[0].title,
        problem_statement=(
            "Implement DurationParamType(ParamType) in src/click/types.py that converts "
            "integer seconds or minute-suffixed strings into integer seconds."
        ),
        public_api_changes=[
            PublicAPIChange(
                module_rel_path="src/click/types.py",
                symbol="ParamType",
                change_kind="new_subclass",
                signature_or_flag="class DurationParamType(ParamType)",
                behavior_summary="Parses Nm and Ns strings into integer seconds.",
            )
        ],
        functional_requirements=[
            "Convert '2m' to 120 and '15s' to 15.",
            "Reject booleans and unsupported units with ValueError.",
        ],
        edge_cases=["0s returns 0", "non-bool int returns itself"],
        backward_compatibility_invariants=["Base ParamType unchanged."],
        acceptance_criteria=[
            "DurationParamType handles valid 'Nm'/'Ns' and integer inputs.",
            "Booleans and invalid units raise ValueError.",
        ],
        target_modules=["src/click/types.py"],
        regression_test_files=["tests/test_types.py"],
    )
    edit_1 = {
        "edits": [
            {
                "rel_path": "src/click/types.py",
                "search_block": "class ParamType:\n    def convert(self, value, param, ctx):\n        return value",
                "replace_block": (
                    "class ParamType:\n"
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
            }
        ]
    }
    tests_1 = {
        "test_code": (
            "import pytest\n"
            "from click.types import DurationParamType\n\n"
            "def test_duration_conversion():\n"
            "    pt = DurationParamType()\n"
            "    assert pt.convert('2m', None, None) == 120\n"
            "    assert pt.convert('0s', None, None) == 0\n"
            "    assert pt.convert(7, None, None) == 7\n\n"
            "def test_duration_validation_errors():\n"
            "    pt = DurationParamType()\n"
            "    with pytest.raises(ValueError):\n"
            "        pt.convert('9d', None, None)\n"
            "    with pytest.raises(ValueError):\n"
            "        pt.convert(True, None, None)\n"
        )
    }

    contract_2 = BehavioralContract(
        slug="task-02-help-section-header",
        axis=BehavioralAxis.OUTPUT_FORMATTING_TESTING,
        title=proposals[1].title,
        problem_statement=(
            "Extend HelpFormatter in src/click/formatting.py with write_section_banner(title, char='=') "
            "that appends an uppercased title line and matching underline to self.buffer."
        ),
        public_api_changes=[
            PublicAPIChange(
                module_rel_path="src/click/formatting.py",
                symbol="HelpFormatter",
                change_kind="new_method",
                signature_or_flag="HelpFormatter.write_section_banner(self, title, char='=')",
                behavior_summary="Writes title.upper() and char * len(title) into buffer.",
            )
        ],
        functional_requirements=[
            "Append uppercased stripped title followed by underline string of equal length.",
            "Raise ValueError if title is blank or char length != 1.",
        ],
        edge_cases=["Leading/trailing spaces trimmed", "Custom underline char '-' supported"],
        backward_compatibility_invariants=["Existing write_usage unchanged."],
        acceptance_criteria=[
            "Banner appends uppercased title and underline to buffer.",
            "Empty title or multi-char underline raises ValueError.",
        ],
        target_modules=["src/click/formatting.py"],
        regression_test_files=["tests/test_formatting.py"],
    )
    edit_2 = {
        "edits": [
            {
                "rel_path": "src/click/formatting.py",
                "search_block": "    def write_usage(self, prog, args=''):\n        self.buffer.append(f'{prog} {args}'.strip())",
                "replace_block": (
                    "    def write_usage(self, prog, args=''):\n"
                    "        self.buffer.append(f'{prog} {args}'.strip())\n\n"
                    "    def write_section_banner(self, title, char='='):\n"
                    "        cleaned = title.strip()\n"
                    "        if not cleaned or len(char) != 1:\n"
                    "            raise ValueError('Invalid banner parameters')\n"
                    "        self.buffer.append(cleaned.upper())\n"
                    "        self.buffer.append(char * len(cleaned))"
                ),
            }
        ]
    }
    tests_2 = {
        "test_code": (
            "import pytest\n"
            "from click.formatting import HelpFormatter\n\n"
            "def test_section_banner_rendering():\n"
            "    hf = HelpFormatter()\n"
            "    hf.write_section_banner(' Options ', '-')\n"
            "    assert hf.buffer == ['OPTIONS', '-------']\n\n"
            "def test_section_banner_rejects_bad_args():\n"
            "    hf = HelpFormatter()\n"
            "    with pytest.raises(ValueError):\n"
            "        hf.write_section_banner('   ')\n"
            "    with pytest.raises(ValueError):\n"
            "        hf.write_section_banner('Title', '==')\n"
        )
    }

    mock_llm = MockModelProvider(
        responses=[
            json.dumps({"proposals": [p.model_dump(mode="json") for p in proposals]}),
            contract_1.model_dump_json(),
            json.dumps(edit_1),
            json.dumps(tests_1),
            contract_2.model_dump_json(),
            json.dumps(edit_2),
            json.dumps(tests_2),
        ]
    )
    run_end_to_end_pipeline(
        config=cfg,
        provider=mock_llm,
        repo_manager=repo_manager,
        source_repo_dir=cfg.repo_cache_dir,
        base_commit=base_sha,
        release_tag="8.5.1",
        task_count=2,
        min_mutation_score=0.80,
        run_harbor_docker=False,
        resume_cached=False,
    )
    return factory_root, base_sha


def test_web_ui_portfolio_task_detail_zip_and_live_verify(seeded_factory: tuple[Path, str]) -> None:
    factory_root, _ = seeded_factory
    web_app = create_app(project_root=factory_root)
    client = TestClient(web_app)

    home = client.get("/")
    assert home.status_code == 200
    assert "TaskFactory" in home.text

    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["packaged_task_count"] == 2

    portfolio = client.get("/api/portfolio")
    assert portfolio.status_code == 200
    pdata = portfolio.json()
    assert len(pdata["tasks"]) == 2

    detail = client.get("/api/tasks/task-01-duration-type")
    assert detail.status_code == 200
    ddata = detail.json()
    assert ddata["harbor_lint"]["passed"] is True
    assert ddata["instruction_lint"]["passed"] is True
    assert "instruction.md" in ddata["files"]
    assert "solution/solution.patch" in ddata["files"]

    bad_slug = client.get("/api/tasks/..%2F..%2Fsecrets")
    assert bad_slug.status_code in (400, 404)

    zip_resp = client.get("/api/tasks/task-01-duration-type/download")
    assert zip_resp.status_code == 200
    assert zip_resp.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
        names = set(zf.namelist())
        assert "task-01-duration-type/task.toml" in names
        assert "task-01-duration-type/instruction.md" in names
        assert "task-01-duration-type/solution/solution.patch" in names

    verify_resp = client.post("/api/tasks/task-01-duration-type/verify")
    assert verify_resp.status_code == 200
    vdata = verify_resp.json()
    assert vdata["harbor_lint_passed"] is True
    assert vdata["nop_reward"] == 0.0
    assert vdata["oracle_reward"] == 1.0
    assert vdata["mutation_report"]["passed_mutation_gate"] is True
    assert vdata["overall_passed"] is True


def test_web_security_and_diversity_sandboxes(seeded_factory: tuple[Path, str]) -> None:
    factory_root, _ = seeded_factory
    web_app = create_app(project_root=factory_root)
    client = TestClient(web_app)

    bad_sec = client.post(
        "/api/sandbox/check-security",
        json={"source_code": "import requests\ndef test_a():\n    assert True\n", "require_tests": True},
    )
    assert bad_sec.status_code == 200
    assert bad_sec.json()["passed"] is False
    assert any("requests" in v for v in bad_sec.json()["violations"])

    dup_div = client.post(
        "/api/sandbox/check-diversity",
        json={
            "axis": "context_env_resolution",
            "title": "Add DurationParamType parsing integer second and minute suffixes",
            "target_modules": ["src/click/types.py"],
            "target_symbols": ["ParamType"],
            "behavioral_mechanism": "Converts strings ending with s or m to integer seconds.",
            "user_interaction_change": "Rejects booleans and unsupported duration units.",
            "edge_cases": ["0s returns 0", "int passes through unchanged"],
        },
    )
    assert dup_div.status_code == 200
    assert dup_div.json()["passes_diversity_gate"] is False
    assert len(dup_div.json()["rejection_reasons"]) >= 1


def test_web_live_synthesis_endpoint_and_quota_byok(
    seeded_factory: tuple[Path, str], monkeypatch
) -> None:
    factory_root, _ = seeded_factory
    monkeypatch.setenv("GEMINI_API_KEY", "server-dummy-key-123456")

    proposal = TaskProposal(
        slot_index=1,
        slug="live-error-hint",
        axis=BehavioralAxis.DIAGNOSTICS_ERROR_RECOVERY,
        title="Add error_code attribute and format_code helper on UsageError",
        seam_id="seam_exceptions_diag",
        target_modules=["src/click/exceptions.py"],
        target_symbols=["UsageError"],
        behavioral_mechanism="Attaches an optional error_code string on UsageError and exposes format_code().",
        user_interaction_change="UsageError instances carry structured error codes.",
        edge_cases=["default error_code is None", "format_code returns code or E000"],
        regression_test_files=["tests/test_types.py"],
    )
    contract = BehavioralContract(
        slug="live-error-hint",
        axis=BehavioralAxis.DIAGNOSTICS_ERROR_RECOVERY,
        title=proposal.title,
        problem_statement=(
            "Extend UsageError in src/click/exceptions.py with optional error_code: str | None = None "
            "and a format_code(self) -> str method returning error_code or 'E000'."
        ),
        public_api_changes=[
            PublicAPIChange(
                module_rel_path="src/click/exceptions.py",
                symbol="UsageError",
                change_kind="extended_class",
                signature_or_flag="UsageError.format_code(self) -> str",
                behavior_summary="Stores error_code on UsageError and returns it or 'E000' when unset.",
            )
        ],
        functional_requirements=[
            "UsageError accepts optional keyword error_code defaulting to None.",
            "format_code() returns self.error_code when set, otherwise 'E000'.",
        ],
        edge_cases=["error_code=None returns 'E000'", "explicit error_code='E101' returns 'E101'"],
        backward_compatibility_invariants=["Existing UsageError.format_message() unchanged."],
        acceptance_criteria=[
            "UsageError stores optional error_code without breaking existing format_message().",
            "format_code() returns exact error_code when set or 'E000' when unset.",
        ],
        target_modules=["src/click/exceptions.py"],
        regression_test_files=["tests/test_types.py"],
    )
    edit_plan = {
        "edits": [
            {
                "rel_path": "src/click/exceptions.py",
                "search_block": "class UsageError(Exception):\n    def format_message(self):\n        return str(self)",
                "replace_block": (
                    "class UsageError(Exception):\n"
                    "    def __init__(self, message, error_code=None):\n"
                    "        super().__init__(message)\n"
                    "        self.error_code = error_code\n\n"
                    "    def format_message(self):\n"
                    "        return str(self)\n\n"
                    "    def format_code(self):\n"
                    "        return self.error_code if self.error_code is not None else 'E000'"
                ),
            }
        ]
    }
    test_suite = {
        "test_code": (
            "from click.exceptions import UsageError\n\n"
            "def test_usage_error_code_explicit_and_default():\n"
            "    err_default = UsageError('bad')\n"
            "    assert err_default.error_code is None\n"
            "    assert err_default.format_code() == 'E000'\n"
            "    err_custom = UsageError('bad', error_code='E101')\n"
            "    assert err_custom.error_code == 'E101'\n"
            "    assert err_custom.format_code() == 'E101'\n"
        )
    }

    def _provider_factory():
        return MockModelProvider(
            responses=[
                proposal.model_dump_json(),
                contract.model_dump_json(),
                json.dumps(edit_plan),
                json.dumps(test_suite),
            ]
        )

    # Verify live synthesis endpoint + downloadable Harbor zip end-to-end.
    app_ok = create_app(
        project_root=factory_root,
        quota=SlidingWindowQuota(max_per_hour=2),
        provider_override_factory=_provider_factory,
    )
    client_ok = TestClient(app_ok)
    synth_resp = client_ok.post(
        "/api/synthesize",
        json={"axis": "diagnostics_error_recovery", "feature_focus": "error code"},
    )
    assert synth_resp.status_code == 200, synth_resp.text
    sdata = synth_resp.json()
    assert sdata["slug"] == "live-error-hint"
    assert sdata["dual_check"]["nop_reward"] == 0.0
    assert sdata["dual_check"]["oracle_reward"] == 1.0
    assert sdata["mutation_report"]["passed_mutation_gate"] is True
    assert sdata["harbor_lint_passed"] is True

    dl_resp = client_ok.get(f"/api/synthesized/{sdata['download_token']}/download")
    assert dl_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(dl_resp.content)) as zf:
        assert "live-error-hint/task.toml" in zf.namelist()

    # Verify Option A quota enforcement + BYOK bypass & secret redaction.
    tight_quota = SlidingWindowQuota(max_per_hour=0)
    app_quota = create_app(project_root=factory_root, quota=tight_quota)
    client_quota = TestClient(app_quota)
    blocked = client_quota.post(
        "/api/synthesize",
        json={"axis": "diagnostics_error_recovery"},
    )
    assert blocked.status_code == 429

    import litellm

    def _fake_fail(**kwargs):
        raise RuntimeError(f"Upstream auth rejected key={kwargs.get('api_key')}")

    monkeypatch.setattr(litellm, "completion", _fake_fail)
    byok_secret = "AIzaDummyUserKeyNotInEnv987654321"
    byok_resp = client_quota.post(
        "/api/synthesize",
        json={"axis": "diagnostics_error_recovery", "api_key": byok_secret},
    )
    assert byok_resp.status_code == 500
    assert byok_secret not in byok_resp.text
    assert "[REDACTED]" in byok_resp.text

    # BYOK must never mutate os.environ["GEMINI_API_KEY"].
    assert os.environ.get("GEMINI_API_KEY") == "server-dummy-key-123456"


def test_cli_serve_command_listed_in_help() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "serve" in result.stdout
