"""Stage 2 unit and integration tests for RepoCartographer and PortfolioPlanner."""

from __future__ import annotations

import subprocess
from pathlib import Path

from taskfactory.planner import (
    BehavioralAxis,
    TaskProposal,
    build_seeded_portfolio_slots,
    evaluate_portfolio_diversity,
)
from taskfactory.repo_adapter import (
    PythonClickCartographer,
    RepoCartography,
    UpstreamCommitRecord,
)


def _create_mini_click_repo(root: Path) -> tuple[Path, str]:
    src = root / "src" / "click"
    tests = root / "tests"
    src.mkdir(parents=True)
    tests.mkdir(parents=True)

    (src / "__init__.py").write_text('"""Click init."""\n', encoding="utf-8")
    (src / "types.py").write_text(
        'class ParamType:\n'
        '    """Base parameter type."""\n'
        '    def convert(self, value, param, ctx):\n'
        '        return value\n',
        encoding="utf-8",
    )
    (src / "core.py").write_text(
        'class Group:\n'
        '    """Command group."""\n'
        '    def invoke(self, ctx):\n'
        '        return None\n\n'
        'class Context:\n'
        '    """Execution context."""\n'
        '    def lookup_default(self, name):\n'
        '        return None\n',
        encoding="utf-8",
    )
    (src / "exceptions.py").write_text(
        'class UsageError(Exception):\n'
        '    """Usage error."""\n'
        '    def format_message(self):\n'
        '        return str(self)\n',
        encoding="utf-8",
    )
    (src / "formatting.py").write_text(
        'class HelpFormatter:\n'
        '    """Formatter."""\n'
        '    def write_usage(self, prog, args=""):\n'
        '        pass\n',
        encoding="utf-8",
    )
    (src / "testing.py").write_text(
        'class CliRunner:\n'
        '    """Test runner."""\n'
        '    def invoke(self, cli, args=None):\n'
        '        return None\n',
        encoding="utf-8",
    )

    (tests / "test_types.py").write_text(
        "from click.types import ParamType\n\n"
        "def test_param_type_convert():\n"
        "    assert ParamType().convert('a', None, None) == 'a'\n",
        encoding="utf-8",
    )
    (tests / "test_core.py").write_text(
        "from click.core import Group, Context\n\n"
        "class TestGroup:\n"
        "    def test_group_invoke(self):\n"
        "        assert Group() is not None\n",
        encoding="utf-8",
    )

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args],
            cwd=root,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    git("init")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    git("add", ".")
    git("commit", "-m", "Release 8.5.1")
    base_sha = git("rev-parse", "HEAD")

    # Add an upstream commit after base_sha, then detach back to base_sha.
    (src / "testing.py").write_text(
        (src / "testing.py").read_text(encoding="utf-8") + "\n# upstream change\n",
        encoding="utf-8",
    )
    git("add", ".")
    git("commit", "-m", "Add context_settings parameter to CliRunner.invoke")
    git("checkout", "--detach", base_sha)
    return root, base_sha


def _sample_five_proposals() -> list[TaskProposal]:
    return [
        TaskProposal(
            slot_index=1,
            slug="task-01-duration-param-type",
            axis=BehavioralAxis.PARAMETER_PARSING_TYPES,
            title="Add Duration ParamType parsing ISO and human time spans",
            seam_id="seam_param_types",
            target_modules=["src/click/types.py"],
            target_symbols=["ParamType"],
            behavioral_mechanism="Converts duration strings like 5m30s or 2h into datetime.timedelta values.",
            user_interaction_change="CLI options typed as Duration accept compact time suffixes and reject negative durations.",
            edge_cases=["zero seconds allowed", "invalid suffix raises BadParameter"],
            regression_test_files=["tests/test_types.py"],
        ),
        TaskProposal(
            slot_index=2,
            slug="task-02-group-command-aliases",
            axis=BehavioralAxis.COMMAND_DISPATCH_LIFECYCLE,
            title="Support deprecated command aliases with warning callback in Group",
            seam_id="seam_command_group",
            target_modules=["src/click/core.py"],
            target_symbols=["Group"],
            behavioral_mechanism="Resolves registered alias names to canonical subcommands during dispatch.",
            user_interaction_change="Invoking an alias executes the canonical command and optionally warns on stderr.",
            edge_cases=["duplicate alias raises ValueError", "hidden aliases omitted from default help"],
            regression_test_files=["tests/test_commands.py"],
        ),
        TaskProposal(
            slot_index=3,
            slug="task-03-envvar-prefix-map",
            axis=BehavioralAxis.CONTEXT_ENV_RESOLUTION,
            title="Add hierarchical environment prefix fallback chain on Context",
            seam_id="seam_context_env",
            target_modules=["src/click/globals.py", "src/click/core.py"],
            target_symbols=["Context"],
            behavioral_mechanism="Searches ordered fallback prefixes in os.environ before falling back to defaults.",
            user_interaction_change="Nested subcommands inherit ordered environment variable lookup precedence.",
            edge_cases=["explicit CLI option overrides envvar", "empty string handling"],
            regression_test_files=["tests/test_context.py"],
        ),
        TaskProposal(
            slot_index=4,
            slug="task-04-fuzzy-did-you-mean",
            axis=BehavioralAxis.DIAGNOSTICS_ERROR_RECOVERY,
            title="Attach closest valid option hints to NoSuchOption diagnostics",
            seam_id="seam_exceptions_diag",
            target_modules=["src/click/exceptions.py"],
            target_symbols=["UsageError"],
            behavioral_mechanism="Computes edit-distance ranked suggestions across visible command options on unknown flag errors.",
            user_interaction_change="Mistyped long flags display ranked Did you mean suggestions in stderr output.",
            edge_cases=["hidden options excluded from suggestions", "no suggestions when distance too high"],
            regression_test_files=["tests/test_basic.py"],
        ),
        TaskProposal(
            slot_index=5,
            slug="task-05-help-column-align",
            axis=BehavioralAxis.OUTPUT_FORMATTING_TESTING,
            title="Support compact epilog section wrapping in HelpFormatter",
            seam_id="seam_help_formatting",
            target_modules=["src/click/formatting.py"],
            target_symbols=["HelpFormatter"],
            behavioral_mechanism="Controls multi-paragraph indentation and soft-wrap width when writing epilog blocks.",
            user_interaction_change="Help output wraps epilog paragraphs cleanly to configured max terminal width.",
            edge_cases=["preformatted blocks preserved", "narrow terminal width fallback"],
            regression_test_files=["tests/test_formatting.py"],
        ),
    ]


def test_cartographer_indexes_ast_seams_tests_and_upstream_commits(tmp_path: Path) -> None:
    repo_dir, base_sha = _create_mini_click_repo(tmp_path)
    cartographer = PythonClickCartographer()
    cartography = cartographer.analyze(repo_dir, base_sha, release_tag="8.5.1")

    mod_paths = {m.rel_path for m in cartography.modules}
    assert "src/click/types.py" in mod_paths
    assert "src/click/core.py" in mod_paths

    test_map = {t.rel_path: t for t in cartography.test_files}
    assert "tests/test_types.py::test_param_type_convert" in test_map["tests/test_types.py"].test_names
    assert "tests/test_core.py::TestGroup::test_group_invoke" in test_map["tests/test_core.py"].test_names

    seam_ids = {s.seam_id for s in cartography.seams}
    assert {"seam_param_types", "seam_command_group", "seam_exceptions_diag"} <= seam_ids

    # Detached checkout must still see commits on main/master beyond base_sha.
    subjects = [c.subject for c in cartography.upstream_commits]
    assert any("context_settings" in s for s in subjects)

    slots = build_seeded_portfolio_slots(cartography)
    assert len(slots) == 5
    assert {slot["axis"] for slot in slots} == {axis.value for axis in BehavioralAxis}


def test_diversity_analyzer_accepts_five_orthogonal_tasks(tmp_path: Path) -> None:
    repo_dir, base_sha = _create_mini_click_repo(tmp_path)
    cartography = PythonClickCartographer().analyze(repo_dir, base_sha, release_tag="8.5.1")
    proposals = _sample_five_proposals()

    plan = evaluate_portfolio_diversity(proposals, cartography=cartography)
    assert plan.passes_diversity_gate, f"Unexpected rejections: {plan.rejection_reasons}"
    assert plan.max_cosine_similarity <= 0.35
    assert plan.upstream_conflicts == []


def test_diversity_analyzer_rejects_reworded_duplicates_and_upstream_overlap() -> None:
    cartography = RepoCartography(
        repo="pallets/click",
        base_commit="a" * 40,
        upstream_commits=[
            UpstreamCommitRecord(
                commit_sha="b" * 40,
                subject="Add context_settings parameter to CliRunner.invoke",
                tokens=["clirunner", "context_settings", "invoke"],
            )
        ],
    )
    proposals = _sample_five_proposals()
    # Replace task 5 with a reworded duplicate of task 1 on the same symbol + similar text,
    # AND make task 3 overlap an upstream commit.
    proposals[4] = proposals[0].model_copy(
        update={
            "slot_index": 5,
            "slug": "task-05-duration-copy",
            "axis": BehavioralAxis.OUTPUT_FORMATTING_TESTING,
            "title": "Add Duration ParamType parsing human and ISO time spans",
        }
    )
    proposals[2] = proposals[2].model_copy(
        update={
            "title": "Add context_settings parameter to CliRunner.invoke runner",
            "behavioral_mechanism": "Pass context_settings to CliRunner.invoke calls.",
        }
    )

    plan = evaluate_portfolio_diversity(proposals, cartography=cartography)
    assert not plan.passes_diversity_gate
    assert any("semantic similarity" in r or "same symbol" in r for r in plan.rejection_reasons)
    assert len(plan.upstream_conflicts) >= 1


def test_cartographer_runs_on_pinned_real_click_checkout_if_present() -> None:
    real_checkout = Path("workspaces/worktrees/baseline-cf19179e8e2f")
    if not real_checkout.is_dir():
        return

    cartography = PythonClickCartographer().analyze(
        real_checkout,
        "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1",
        release_tag="8.5.1",
    )
    assert len(cartography.modules) >= 15
    assert len(cartography.test_files) >= 20
    assert len(cartography.seams) >= 6
    assert len(cartography.upstream_commits) > 0
