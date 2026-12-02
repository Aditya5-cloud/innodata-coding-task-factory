"""Stage 6 end-to-end integration tests for Harbor packaging and full pipeline orchestration."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from taskfactory.config import load_factory_config
from taskfactory.harbor_schema import validate_harbor_task_dir
from taskfactory.llm import MockModelProvider
from taskfactory.packager import package_harbor_task
from taskfactory.pipeline import run_end_to_end_pipeline
from taskfactory.planner import BehavioralAxis, TaskProposal
from taskfactory.repo_manager import RepoManager
from taskfactory.spec_generator import BehavioralContract, PublicAPIChange


def _create_rich_mini_click_repo(root: Path) -> tuple[Path, str]:
    src = root / "src" / "click"
    tests = root / "tests"
    src.mkdir(parents=True)
    tests.mkdir(parents=True)

    (src / "__init__.py").write_text('"""Mini click."""\n', encoding="utf-8")
    (src / "types.py").write_text(
        "class ParamType:\n"
        "    def convert(self, value, param, ctx):\n"
        "        return value\n",
        encoding="utf-8",
    )
    (src / "core.py").write_text(
        "class Group:\n"
        "    def __init__(self):\n"
        "        self.commands = {}\n"
        "    def invoke(self, ctx):\n"
        "        return None\n\n"
        "class Context:\n"
        "    def lookup_default(self, name):\n"
        "        return None\n",
        encoding="utf-8",
    )
    (src / "exceptions.py").write_text(
        "class UsageError(Exception):\n"
        "    def format_message(self):\n"
        "        return str(self)\n",
        encoding="utf-8",
    )
    (src / "formatting.py").write_text(
        "class HelpFormatter:\n"
        "    def __init__(self):\n"
        "        self.buffer = []\n"
        "    def write_usage(self, prog, args=''):\n"
        "        self.buffer.append(f'{prog} {args}'.strip())\n",
        encoding="utf-8",
    )

    (tests / "test_types.py").write_text(
        "from click.types import ParamType\n"
        "def test_param_type():\n"
        "    assert ParamType().convert('ok', None, None) == 'ok'\n",
        encoding="utf-8",
    )
    (tests / "test_commands.py").write_text(
        "from click.core import Group\n"
        "def test_group():\n"
        "    assert Group().commands == {}\n",
        encoding="utf-8",
    )
    (tests / "test_formatting.py").write_text(
        "from click.formatting import HelpFormatter\n"
        "def test_fmt():\n"
        "    hf = HelpFormatter()\n"
        "    hf.write_usage('app')\n"
        "    assert hf.buffer == ['app']\n",
        encoding="utf-8",
    )

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=root, capture_output=True, text=True, check=True
        ).stdout.strip()

    git("init")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    git("add", ".")
    git("commit", "-m", "Release 8.5.1")
    return root, git("rev-parse", "HEAD")


def test_end_to_end_pipeline_generates_and_packages_valid_harbor_tasks(tmp_path: Path) -> None:
    repo_dir, base_sha = _create_rich_mini_click_repo(tmp_path / "mini_click")
    cfg = load_factory_config(tmp_path / "factory")
    repo_manager = RepoManager(cfg)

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

    report = run_end_to_end_pipeline(
        config=cfg,
        provider=mock_llm,
        repo_manager=repo_manager,
        source_repo_dir=repo_dir,
        base_commit=base_sha,
        release_tag="8.5.1",
        task_count=2,
        min_mutation_score=0.80,
        run_harbor_docker=False,
        resume_cached=False,
    )

    assert report.passed_end_to_end, report.quality_report.issues
    assert len(report.packaged_task_dirs) == 2

    for dir_str in report.packaged_task_dirs:
        task_dir = Path(dir_str)
        ok, errs = validate_harbor_task_dir(task_dir)
        assert ok, f"Harbor validation failed for {task_dir}: {errs}"
        assert (task_dir / "environment" / "Dockerfile").is_file()
        assert (task_dir / "solution" / "solution.patch").is_file()
        assert (task_dir / "solution" / "solve.sh").is_file()
        assert (task_dir / "tests" / "test.sh").is_file()
        assert (task_dir / "tests" / "grade.py").is_file()
        # Enforce LF line endings for Linux Docker containers.
        assert b"\r\n" not in (task_dir / "solution" / "solve.sh").read_bytes()
        assert b"\r\n" not in (task_dir / "tests" / "test.sh").read_bytes()

    assert (cfg.outputs_dir / "variation_quality_report.md").is_file()
    assert (cfg.outputs_dir / "pipeline_execution_report.json").is_file()
