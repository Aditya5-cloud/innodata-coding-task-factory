"""Stage 5 tests for post-synthesis behavioral, AST, and code-level variation auditing."""

from __future__ import annotations

from taskfactory.mutation_tester import MutantRecord, MutationReport
from taskfactory.planner import BehavioralAxis
from taskfactory.spec_generator import BehavioralContract, PublicAPIChange, render_instruction_md
from taskfactory.test_synthesizer import DualCheckResult
from taskfactory.variation_quality import (
    TaskArtifactBundle,
    audit_portfolio_variation_and_quality,
    extract_patch_code_footprint,
    render_variation_report_md,
)


def _make_bundle(
    *,
    slug: str,
    axis: BehavioralAxis,
    title: str,
    overview: str,
    module: str,
    symbol: str,
    signature: str,
    patch_body: str,
    mutation_score: float = 0.90,
) -> TaskArtifactBundle:
    contract = BehavioralContract(
        slug=slug,
        axis=axis,
        title=title,
        problem_statement=overview,
        public_api_changes=[
            PublicAPIChange(
                module_rel_path=module,
                symbol=symbol,
                change_kind="new_feature",
                signature_or_flag=signature,
                behavior_summary=overview,
            )
        ],
        functional_requirements=[
            f"Implement {signature} cleanly inside {module}.",
            f"Handle invalid input strictly for {symbol}.",
        ],
        edge_cases=[
            f"Boundary empty input handled cleanly in {symbol}.",
            f"Preserves existing {symbol} behavior when unset.",
        ],
        backward_compatibility_invariants=[f"Existing {module} API unchanged."],
        acceptance_criteria=[
            f"{symbol} satisfies new behavioral rule.",
            "All regression tests remain green.",
        ],
        target_modules=[module],
        regression_test_files=["tests/test_basic.py"],
    )
    instruction_md = render_instruction_md(contract)
    patch_text = f"+++ b/{module}\n" + "\n".join(f"+{line}" for line in patch_body.splitlines())
    return TaskArtifactBundle(
        contract=contract,
        instruction_md=instruction_md,
        patch_text=patch_text,
        touched_files=[module],
        test_file_rel_path=f"tests/test_feature_{slug.replace('-', '_')}.py",
        test_code="def test_feature():\n    assert 1 + 1 == 2\n",
        fail_to_pass=[f"tests/test_feature_{slug.replace('-', '_')}.py::test_feature"],
        pass_to_pass=["tests/test_basic.py::test_existing"],
        dual_check=DualCheckResult(
            nop_feature_failed=True,
            nop_regression_passed=True,
            oracle_feature_passed=True,
            oracle_regression_passed=True,
            nop_reward=0.0,
            oracle_reward=1.0,
            nop_summary="1 failed",
            oracle_summary="1 passed",
        ),
        mutation_report=MutationReport(
            slug=slug,
            total_mutants=5,
            killed_mutants=int(round(5 * mutation_score)),
            survived_mutants=5 - int(round(5 * mutation_score)),
            mutation_score=mutation_score,
            min_required_score=0.80,
            passed_mutation_gate=mutation_score >= 0.80,
            mutants=[
                MutantRecord(
                    mutant_id="M01",
                    rel_path=module,
                    lineno=10,
                    operator="CompareOpFlip",
                    description="Flip comparison",
                    killed=True,
                    return_code=1,
                    duration_sec=0.2,
                )
            ],
        ),
    )


def _five_diverse_bundles() -> list[TaskArtifactBundle]:
    return [
        _make_bundle(
            slug="task-01-duration-type",
            axis=BehavioralAxis.PARAMETER_PARSING_TYPES,
            title="Add DurationParamType parsing ISO-style time suffixes",
            overview="Create DurationParamType converting compact strings like 5m and 30s into timedelta durations.",
            module="src/click/types.py",
            symbol="DurationParamType",
            signature="class DurationParamType(ParamType)",
            patch_body=(
                "class DurationParamType(ParamType):\n"
                "    def parse_seconds(self, raw):\n"
                "        unit = raw[-1]\n"
                "        amount = int(raw[:-1])\n"
                "        return amount * 60 if unit == 'm' else amount\n"
            ),
        ),
        _make_bundle(
            slug="task-02-group-aliases",
            axis=BehavioralAxis.COMMAND_DISPATCH_LIFECYCLE,
            title="Support subcommand alias mapping with deprecation hooks in Group",
            overview="Extend Group dispatch lookup so registered alias names invoke canonical commands and emit callback warnings.",
            module="src/click/core.py",
            symbol="Group",
            signature="Group.add_alias(alias, target, deprecated=False)",
            patch_body=(
                "def add_alias(self, alias_name, target_cmd, deprecated=False):\n"
                "    if alias_name in self._aliases:\n"
                "        raise KeyError(alias_name)\n"
                "    self._aliases[alias_name] = (target_cmd, deprecated)\n"
            ),
        ),
        _make_bundle(
            slug="task-03-env-cascade",
            axis=BehavioralAxis.CONTEXT_ENV_RESOLUTION,
            title="Add ordered environment prefix fallback list to Context",
            overview="Allow Context to inspect a sequence of fallback environment prefixes before falling back to static defaults.",
            module="src/click/globals.py",
            symbol="ContextEnvResolver",
            signature="resolve_env_cascade(prefixes, option_name)",
            patch_body=(
                "def resolve_env_cascade(prefixes, option_name, environ):\n"
                "    for prefix in prefixes:\n"
                "        candidate = f'{prefix}_{option_name}'.upper()\n"
                "        if candidate in environ:\n"
                "            return environ[candidate]\n"
                "    return None\n"
            ),
        ),
        _make_bundle(
            slug="task-04-fuzzy-hints",
            axis=BehavioralAxis.DIAGNOSTICS_ERROR_RECOVERY,
            title="Compute ranked option suggestions in UsageError diagnostics",
            overview="Enhance NoSuchOption formatting to compute Levenshtein-ranked option suggestions when mistyped flags appear.",
            module="src/click/exceptions.py",
            symbol="NoSuchOption",
            signature="NoSuchOption.ranked_suggestions(limit=3)",
            patch_body=(
                "def ranked_suggestions(self, candidates, limit=3):\n"
                "    scored = sorted(candidates, key=lambda item: abs(len(item) - len(self.option_name)))\n"
                "    return scored[:limit]\n"
            ),
        ),
        _make_bundle(
            slug="task-05-help-table",
            axis=BehavioralAxis.OUTPUT_FORMATTING_TESTING,
            title="Add aligned epilog block wrapping in HelpFormatter",
            overview="Support configurable margin wrapping and preformatted fences when rendering multi-section CLI help epilogs.",
            module="src/click/formatting.py",
            symbol="HelpFormatter",
            signature="HelpFormatter.write_wrapped_epilog(text, indent=2)",
            patch_body=(
                "def write_wrapped_epilog(self, epilog_text, indent=2):\n"
                "    pad = ' ' * indent\n"
                "    for block in epilog_text.split('\\n\\n'):\n"
                "        self.write(f'{pad}{block}\\n')\n"
            ),
        ),
    ]


def test_extract_patch_code_footprint_detects_classes_and_functions() -> None:
    patch = (
        "+++ b/src/click/types.py\n"
        "+class ByteSizeType(ParamType):\n"
        "+    def parse_bytes(self, raw):\n"
        "+        return int(raw)\n"
    )
    added, constructs, tokens = extract_patch_code_footprint(patch)
    assert added == 3
    assert "ClassDef:ByteSizeType" in constructs
    assert "FunctionDef:parse_bytes" in constructs
    assert "bytesizetype" in tokens


def test_audit_portfolio_passes_for_five_truly_diverse_bundles() -> None:
    bundles = _five_diverse_bundles()
    report = audit_portfolio_variation_and_quality(bundles)

    assert report.passes_overall_gate, report.issues
    assert report.distinct_axes_count == 5
    assert report.max_instruction_cosine <= 0.42
    assert report.max_patch_code_cosine <= 0.45
    assert len(report.pairwise_variation) == 10

    md = render_variation_report_md(report)
    assert "Track 1 Portfolio Variation & Quality Audit Report" in md
    assert "`PASS`" in md
    assert "task-01-duration-type" in md


def test_audit_portfolio_catches_disguised_code_duplicate_and_weak_mutation() -> None:
    bundles = _five_diverse_bundles()
    # Disguise task 5 with different prose/title, but identical underlying AST patch code in same file as task 1!
    bundles[4] = _make_bundle(
        slug="task-05-disguised-clone",
        axis=BehavioralAxis.OUTPUT_FORMATTING_TESTING,
        title="Render custom elapsed metric formatter utilities",
        overview="Provide helper formatting utility for rendering human elapsed metrics across terminal outputs.",
        module="src/click/types.py",
        symbol="DurationParamType",
        signature="class DurationParamType(ParamType)",
        patch_body=(
            "class DurationParamType(ParamType):\n"
            "    def parse_seconds(self, raw):\n"
            "        unit = raw[-1]\n"
            "        amount = int(raw[:-1])\n"
            "        return amount * 60 if unit == 'm' else amount\n"
        ),
        mutation_score=0.40,
    )

    report = audit_portfolio_variation_and_quality(bundles)
    assert not report.passes_overall_gate
    assert any("patch code cosine" in issue or "identical AST constructs" in issue for issue in report.issues)
    assert any("Mutation score" in issue for issue in report.issues)
