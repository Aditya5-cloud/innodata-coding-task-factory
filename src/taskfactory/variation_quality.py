"""Post-synthesis variation and quality audit across generated task artifacts."""

from __future__ import annotations

import ast
import re
from pathlib import Path

from pydantic import BaseModel, Field
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from taskfactory.mutation_tester import MutationReport
from taskfactory.spec_generator import BehavioralContract, lint_instruction_md
from taskfactory.test_synthesizer import DualCheckResult

_PY_KEYWORDS = frozenset(
    {
        "def",
        "class",
        "self",
        "cls",
        "return",
        "if",
        "else",
        "elif",
        "for",
        "in",
        "not",
        "and",
        "or",
        "is",
        "none",
        "true",
        "false",
        "raise",
        "try",
        "except",
        "with",
        "as",
        "import",
        "from",
        "pass",
        "isinstance",
        "str",
        "int",
        "bool",
        "list",
        "dict",
        "tuple",
        "set",
        "value",
        "param",
        "ctx",
    }
)


class TaskArtifactBundle(BaseModel):
    """Complete synthesized outputs for one task prior to Harbor packaging."""

    contract: BehavioralContract
    instruction_md: str
    patch_text: str
    touched_files: list[str]
    test_file_rel_path: str
    test_code: str
    fail_to_pass: list[str]
    pass_to_pass: list[str]
    dual_check: DualCheckResult
    mutation_report: MutationReport


class TaskQualityMetrics(BaseModel):
    """Per-task realized quality and structural footprint measurements."""

    slug: str
    axis: str
    title: str
    instruction_chars: int
    instruction_lint_passed: bool
    touched_files: list[str]
    added_code_lines: int
    ast_constructs: list[str]
    nop_reward: float
    oracle_reward: float
    fail_to_pass_count: int
    pass_to_pass_count: int
    mutation_score: float
    passed_quality_gate: bool
    quality_issues: list[str] = Field(default_factory=list)


class RealizedPairwiseVariation(BaseModel):
    """Measured behavioral, linguistic, and code-level distance between two generated tasks."""

    task_a: str
    task_b: str
    instruction_cosine: float
    patch_code_cosine: float
    touched_file_jaccard: float
    ast_construct_overlap: list[str] = Field(default_factory=list)
    variation_verdict: str


class PortfolioQualityReport(BaseModel):
    """Portfolio-wide realized diversity and quality audit report."""

    task_count: int
    distinct_axes_count: int
    max_instruction_cosine: float
    max_patch_code_cosine: float
    min_mutation_score: float
    task_metrics: list[TaskQualityMetrics] = Field(default_factory=list)
    pairwise_variation: list[RealizedPairwiseVariation] = Field(default_factory=list)
    passes_overall_gate: bool = False
    issues: list[str] = Field(default_factory=list)


def extract_patch_code_footprint(patch_text: str) -> tuple[int, list[str], str]:
    """Extract added line count, introduced AST constructs, and filtered code tokens from a diff."""
    added_lines = [
        line[1:]
        for line in patch_text.splitlines()
        if line.startswith("+") and not line.startswith("+++")
    ]
    non_empty_count = sum(1 for line in added_lines if line.strip())

    # Parse added lines (dedented or wrapped) to capture introduced classes/functions/methods.
    dedented = _dedent_lines(added_lines)
    constructs: list[str] = []
    candidate_src = "\n".join(dedented) + "\n"
    tree = _safe_parse_fragment(candidate_src, added_lines)
    if tree is not None:
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                constructs.append(f"ClassDef:{node.name}")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name != "_fragment_wrapper":
                constructs.append(f"FunctionDef:{node.name}")
    constructs = sorted(set(constructs))

    raw_tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", "\n".join(added_lines))
    filtered_tokens = [
        tok.lower() for tok in raw_tokens if tok.lower() not in _PY_KEYWORDS
    ]
    return non_empty_count, constructs, " ".join(filtered_tokens) or "empty_patch"


def audit_portfolio_variation_and_quality(
    bundles: list[TaskArtifactBundle],
    *,
    max_instruction_cosine: float = 0.42,
    max_patch_code_cosine: float = 0.45,
    min_mutation_score: float = 0.80,
) -> PortfolioQualityReport:
    """Evaluate realized quality and behavioral/code diversity across synthesized tasks."""
    issues: list[str] = []
    if len(bundles) < 2:
        issues.append("At least 2 tasks are required for portfolio variation auditing.")

    task_metrics: list[TaskQualityMetrics] = []
    patch_tokens_docs: list[str] = []
    construct_sets: list[set[str]] = []

    for bundle in bundles:
        lint_res = lint_instruction_md(bundle.instruction_md)
        added_lines, constructs, token_doc = extract_patch_code_footprint(bundle.patch_text)
        patch_tokens_docs.append(token_doc)
        construct_sets.append(set(constructs))

        t_issues: list[str] = []
        if not lint_res.passed:
            t_issues.extend(lint_res.violations)
        if added_lines < 3:
            t_issues.append(f"Patch footprint too small ({added_lines} added lines).")
        if not bundle.dual_check.passed_matrix:
            t_issues.append(
                f"Validation matrix failed (nop={bundle.dual_check.nop_reward}, "
                f"oracle={bundle.dual_check.oracle_reward})."
            )
        if bundle.mutation_report.mutation_score < min_mutation_score:
            t_issues.append(
                f"Mutation score {bundle.mutation_report.mutation_score:.2f} < {min_mutation_score:.2f}."
            )
        if len(bundle.fail_to_pass) < 1 or len(bundle.pass_to_pass) < 1:
            t_issues.append("Both fail_to_pass and pass_to_pass manifests must be non-empty.")

        task_ok = len(t_issues) == 0
        if not task_ok:
            issues.extend(f"[{bundle.contract.slug}] {msg}" for msg in t_issues)

        task_metrics.append(
            TaskQualityMetrics(
                slug=bundle.contract.slug,
                axis=bundle.contract.axis.value,
                title=bundle.contract.title,
                instruction_chars=len(bundle.instruction_md),
                instruction_lint_passed=lint_res.passed,
                touched_files=bundle.touched_files,
                added_code_lines=added_lines,
                ast_constructs=constructs,
                nop_reward=bundle.dual_check.nop_reward,
                oracle_reward=bundle.dual_check.oracle_reward,
                fail_to_pass_count=len(bundle.fail_to_pass),
                pass_to_pass_count=len(bundle.pass_to_pass),
                mutation_score=bundle.mutation_report.mutation_score,
                passed_quality_gate=task_ok,
                quality_issues=t_issues,
            )
        )

    axes_used = {b.contract.axis.value for b in bundles}
    if len(axes_used) < len(bundles):
        issues.append(
            f"Duplicate behavioral axes detected: {len(axes_used)} distinct axes across {len(bundles)} tasks."
        )

    pairwise: list[RealizedPairwiseVariation] = []
    max_inst_cos = 0.0
    max_patch_cos = 0.0

    if len(bundles) >= 2:
        inst_docs = [b.instruction_md for b in bundles]
        inst_vec = TfidfVectorizer(ngram_range=(1, 2), stop_words="english")
        inst_cos_mat = cosine_similarity(inst_vec.fit_transform(inst_docs))

        patch_vec = TfidfVectorizer(ngram_range=(1, 2))
        patch_cos_mat = cosine_similarity(patch_vec.fit_transform(patch_tokens_docs))

        for i in range(len(bundles)):
            for j in range(i + 1, len(bundles)):
                a = bundles[i]
                b = bundles[j]
                inst_cos = round(float(inst_cos_mat[i, j]), 4)
                patch_cos = round(float(patch_cos_mat[i, j]), 4)
                file_jacc = round(
                    _jaccard(set(a.touched_files), set(b.touched_files)), 4
                )
                construct_overlap = sorted(construct_sets[i] & construct_sets[j])

                max_inst_cos = max(max_inst_cos, inst_cos)
                max_patch_cos = max(max_patch_cos, patch_cos)

                pair_issues: list[str] = []
                if inst_cos > max_instruction_cosine:
                    pair_issues.append(
                        f"instruction cosine {inst_cos:.3f} > {max_instruction_cosine:.3f}"
                    )
                if patch_cos > max_patch_code_cosine:
                    pair_issues.append(
                        f"patch code cosine {patch_cos:.3f} > {max_patch_code_cosine:.3f}"
                    )
                if construct_overlap and file_jacc >= 1.0:
                    pair_issues.append(
                        f"identical AST constructs in same file: {construct_overlap}"
                    )

                verdict = "DISTINCT" if not pair_issues else "TOO_SIMILAR"
                if pair_issues:
                    issues.append(
                        f"Pair ({a.contract.slug}, {b.contract.slug}) failed variation check: "
                        + "; ".join(pair_issues)
                    )

                pairwise.append(
                    RealizedPairwiseVariation(
                        task_a=a.contract.slug,
                        task_b=b.contract.slug,
                        instruction_cosine=inst_cos,
                        patch_code_cosine=patch_cos,
                        touched_file_jaccard=file_jacc,
                        ast_construct_overlap=construct_overlap,
                        variation_verdict=verdict,
                    )
                )

    min_mut = min((m.mutation_score for m in task_metrics), default=0.0)
    return PortfolioQualityReport(
        task_count=len(bundles),
        distinct_axes_count=len(axes_used),
        max_instruction_cosine=round(max_inst_cos, 4),
        max_patch_code_cosine=round(max_patch_cos, 4),
        min_mutation_score=round(min_mut, 4),
        task_metrics=task_metrics,
        pairwise_variation=pairwise,
        passes_overall_gate=len(issues) == 0,
        issues=issues,
    )


def render_variation_report_md(report: PortfolioQualityReport) -> str:
    """Render a judge-ready Markdown variation and validation quality report."""
    lines = [
        "# Track 1 Portfolio Variation & Quality Audit Report",
        "",
        f"- **Overall Quality & Variation Gate:** `{'PASS' if report.passes_overall_gate else 'FAIL'}`",
        f"- **Tasks Audited:** `{report.task_count}`",
        f"- **Distinct Behavioral Axes:** `{report.distinct_axes_count}/{report.task_count}`",
        f"- **Max Pairwise Instruction Cosine:** `{report.max_instruction_cosine:.4f}`",
        f"- **Max Pairwise Patch Code Cosine:** `{report.max_patch_code_cosine:.4f}`",
        f"- **Minimum Mutation Kill Score:** `{report.min_mutation_score:.0%}`",
        "",
        "## Per-Task Quality & Validation Summary",
        "",
        "| Slug | Behavioral Axis | Files Touched | Added Lines | `nop` | `oracle` | Mutation Score | Gate |",
        "| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: |",
    ]
    for m in report.task_metrics:
        files = ", ".join(f"`{f}`" for f in m.touched_files)
        gate = "PASS" if m.passed_quality_gate else "FAIL"
        lines.append(
            f"| `{m.slug}` | `{m.axis}` | {files} | {m.added_code_lines} | "
            f"`{m.nop_reward}` | `{m.oracle_reward}` | `{m.mutation_score:.0%}` | **{gate}** |"
        )

    lines.extend(
        [
            "",
            "## Pairwise Meaningful Variation Matrix",
            "",
            "| Task A | Task B | Instruction Cosine | Patch Code Cosine | File Jaccard | Verdict |",
            "| :--- | :--- | :---: | :---: | :---: | :---: |",
        ]
    )
    for pair in report.pairwise_variation:
        lines.append(
            f"| `{pair.task_a}` | `{pair.task_b}` | `{pair.instruction_cosine:.4f}` | "
            f"`{pair.patch_code_cosine:.4f}` | `{pair.touched_file_jaccard:.4f}` | **{pair.variation_verdict}** |"
        )

    if report.issues:
        lines.extend(["", "## Issues Detected"])
        for issue in report.issues:
            lines.append(f"- {issue}")

    return "\n".join(lines).strip() + "\n"


def _dedent_lines(lines: list[str]) -> list[str]:
    non_empty = [line for line in lines if line.strip()]
    if not non_empty:
        return lines
    min_indent = min(len(line) - len(line.lstrip(" ")) for line in non_empty)
    return [line[min_indent:] if len(line) >= min_indent else line for line in lines]


def _safe_parse_fragment(candidate_src: str, raw_added: list[str]) -> ast.AST | None:
    try:
        return ast.parse(candidate_src)
    except SyntaxError:
        wrapped = "def _fragment_wrapper():\n" + "\n".join(
            f"    {line}" for line in raw_added
        )
        try:
            return ast.parse(wrapped)
        except SyntaxError:
            return None


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a and not b:
        return 0.0
    return len(a & b) / len(a | b)
