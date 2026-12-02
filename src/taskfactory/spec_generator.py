"""Behavioral portfolio synthesis, contract generation, and anti-leakage linter."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

from pydantic import BaseModel, Field

from taskfactory.llm import LLMUsageRecord, ModelProvider, generate_structured_model
from taskfactory.planner import (
    BehavioralAxis,
    PortfolioPlan,
    TaskProposal,
    build_seeded_portfolio_slots,
    evaluate_portfolio_diversity,
)
from taskfactory.repo_adapter import RepoCartography


class PublicAPIChange(BaseModel):
    """Contractual specification of one public symbol or CLI surface addition/change."""

    module_rel_path: str
    symbol: str
    change_kind: str = Field(..., description="e.g., new_class, new_parameter, extended_method")
    signature_or_flag: str
    behavior_summary: str


class BehavioralContract(BaseModel):
    """Authoritative specification separating task requirements from patch internals."""

    slug: str
    axis: BehavioralAxis
    title: str
    problem_statement: str = Field(..., min_length=40)
    public_api_changes: list[PublicAPIChange] = Field(..., min_length=1)
    functional_requirements: list[str] = Field(..., min_length=2)
    edge_cases: list[str] = Field(..., min_length=2)
    backward_compatibility_invariants: list[str] = Field(..., min_length=1)
    acceptance_criteria: list[str] = Field(..., min_length=2)
    target_modules: list[str] = Field(..., min_length=1)
    regression_test_files: list[str] = Field(default_factory=list)


class InstructionLintResult(BaseModel):
    """Result of checking instruction.md for clarity and zero solution/test leakage."""

    passed: bool
    violations: list[str] = Field(default_factory=list)


class _PortfolioProposalList(BaseModel):
    proposals: list[TaskProposal] = Field(..., min_length=5, max_length=5)


_FORBIDDEN_INSTRUCTION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("test_file_path", re.compile(r"(?:/tests/|tests/test_[a-zA-Z0-9_]+\.py)", re.IGNORECASE)),
    ("solution_path", re.compile(r"(?:/solution/|solve\.sh|solution\.patch)", re.IGNORECASE)),
    ("harbor_manifest", re.compile(r"(?:fail_to_pass\.json|pass_to_pass\.json|reward\.txt)", re.IGNORECASE)),
    ("bugfix_framing", re.compile(r"\b(?:fix the bug|bug fix|regression bug)\b", re.IGNORECASE)),
)


def lint_instruction_md(instruction_text: str) -> InstructionLintResult:
    """Verify instruction.md is clear, substantive, and leaks zero grading/solution files."""
    violations: list[str] = []
    stripped = instruction_text.strip()
    if len(stripped) < 150:
        violations.append("instruction.md is too short (< 150 chars); requirements lack clarity.")

    for required_heading in ("Requirements", "Edge Cases", "Acceptance Criteria"):
        if required_heading.lower() not in stripped.lower():
            violations.append(f"Missing expected specification section: {required_heading!r}.")

    for label, pattern in _FORBIDDEN_INSTRUCTION_PATTERNS:
        match = pattern.search(stripped)
        if match:
            violations.append(
                f"Anti-leakage violation ({label}): forbidden reference {match.group(0)!r} found."
            )

    return InstructionLintResult(passed=len(violations) == 0, violations=violations)


def render_instruction_md(contract: BehavioralContract, *, repo_name: str = "pallets/click") -> str:
    """Render clean agent-facing instruction.md directly from a BehavioralContract."""
    lines: list[str] = [
        f"# {contract.title}",
        "",
        f"Repository: `{repo_name}`",
        "",
        "## Overview",
        contract.problem_statement.strip(),
        "",
        "## Public API & Interaction Surface",
    ]
    for change in contract.public_api_changes:
        lines.append(
            f"- `{change.module_rel_path}` (`{change.symbol}`): "
            f"`{change.signature_or_flag}` — {change.behavior_summary}"
        )

    lines.extend(["", "## Functional Requirements"])
    for idx, req in enumerate(contract.functional_requirements, start=1):
        lines.append(f"{idx}. {req.strip()}")

    lines.extend(["", "## Edge Cases"])
    for edge in contract.edge_cases:
        lines.append(f"- {edge.strip()}")

    lines.extend(["", "## Backward Compatibility & Constraints"])
    for inv in contract.backward_compatibility_invariants:
        lines.append(f"- {inv.strip()}")
    lines.append("- Do not break any existing repository behavior or existing tests.")
    lines.append("- Implementation must remain self-contained without external network calls.")

    lines.extend(["", "## Acceptance Criteria"])
    for criterion in contract.acceptance_criteria:
        lines.append(f"- {criterion.strip()}")

    return "\n".join(lines).strip() + "\n"


def generate_validated_portfolio(
    provider: ModelProvider,
    cartography: RepoCartography,
    *,
    max_repair_rounds: int = 2,
) -> tuple[PortfolioPlan, list[LLMUsageRecord]]:
    """Generate 5 orthogonal TaskProposals and verify they pass the diversity & upstream gates."""
    slots = build_seeded_portfolio_slots(cartography)
    all_usages: list[LLMUsageRecord] = []

    system_prompt = (
        "You are a senior software architect designing realistic feature-development tasks "
        f"for {cartography.repo} at release {cartography.release_tag or cartography.base_commit[:10]}. "
        "Every task MUST add a genuinely NEW feature or capability that does NOT already exist "
        "in `existing_public_api` at base_commit (for example, Click 8.5.1 ALREADY has "
        "`Choice(case_sensitive=...)` and `Did you mean` close-match hints on `NoSuchOption`/`NoSuchCommand`, "
        "so do NOT re-propose those or any already-present method/parameter) and does NOT match any listed "
        "upstream commit. Prefer cohesive, self-contained features (e.g., a new `ParamType` subclass or focused "
        "method/feature on a target class) rather than altering base-class `__init__` signatures inherited by "
        "dozens of subclasses. Bug fixes are forbidden. All 5 tasks must differ in runtime behavior, target symbols, "
        "and user interactions—never just wording. Return strict JSON matching {\"proposals\": [...]}."
    )

    schema_hint = json.dumps(TaskProposal.model_json_schema(), indent=2)
    base_user_prompt = (
        "Generate exactly 5 TaskProposal objects (slot_index 1..5), one for each behavioral "
        "axis slot below.\n\n"
        f"SEEDED AXIS SLOTS & UPSTREAM COMMITS TO AVOID:\n{json.dumps(slots, indent=2)}\n\n"
        f"TASK PROPOSAL JSON SCHEMA:\n{schema_hint}\n\n"
        "Return ONLY JSON: {\"proposals\": [ ...5 items... ]}."
    )

    wrapper, usages = generate_structured_model(
        provider,
        _PortfolioProposalList,
        system_prompt=system_prompt,
        user_prompt=base_user_prompt,
        purpose="generate_portfolio",
    )
    all_usages.extend(usages)
    proposals = wrapper.proposals
    plan = evaluate_portfolio_diversity(proposals, cartography=cartography)

    for round_idx in range(max_repair_rounds):
        if plan.passes_diversity_gate:
            return plan, all_usages

        repair_prompt = (
            "The proposed 5-task portfolio failed the diversity or upstream-novelty gate:\n"
            f"REJECTION REASONS:\n{json.dumps(plan.rejection_reasons, indent=2)}\n\n"
            f"CURRENT PROPOSALS:\n{json.dumps([p.model_dump(mode='json') for p in proposals], indent=2)}\n\n"
            "Replace ONLY the conflicting/overlapping proposals so all 5 tasks occupy distinct "
            "behavioral axes, touch distinct target symbols, avoid upstream commits, and have low "
            "semantic similarity. Return full JSON {\"proposals\": [ ...5 items... ]}."
        )
        wrapper, repair_usages = generate_structured_model(
            provider,
            _PortfolioProposalList,
            system_prompt=system_prompt,
            user_prompt=repair_prompt,
            purpose=f"repair_portfolio_round_{round_idx + 1}",
        )
        all_usages.extend(repair_usages)
        proposals = wrapper.proposals
        plan = evaluate_portfolio_diversity(proposals, cartography=cartography)

    return plan, all_usages


def synthesize_behavioral_contract(
    provider: ModelProvider,
    proposal: TaskProposal,
    repo_dir: Path,
    cartography: RepoCartography,
    *,
    max_lint_repairs: int = 1,
) -> tuple[BehavioralContract, str, InstructionLintResult, list[LLMUsageRecord]]:
    """Expand a TaskProposal into a BehavioralContract and clean instruction.md."""
    module_context = _collect_module_context(
        repo_dir,
        proposal.target_modules,
        cartography,
        target_symbols=proposal.target_symbols,
    )
    system_prompt = (
        "You are a technical specification writer producing an unambiguous, self-contained "
        "feature contract for an AI coding benchmark. Never mention test filenames, "
        "`tests/`, `solution/`, `solve.sh`, or grading files inside requirements, and never "
        "frame tasks as bug fixes. Be 100% deterministic: specify exact Python module paths, "
        "exact symbol names, exact parameter names/order/types/defaults, and exact return values "
        "or exception classes (never write vague 'A or B' alternatives). Whenever an API accepts "
        "or invokes a user callback, middleware, hook, or resolver function, explicitly lock down "
        "its exact callable signature (exact positional argument order and types, e.g. "
        "`middleware_fn(ctx: Context, call_next: Callable[[], Any]) -> Any`) and exact execution "
        "order (e.g., FIFO outermost-first vs LIFO). Return ONLY valid JSON matching BehavioralContract."
    )
    user_prompt = (
        f"PROPOSED TASK:\n{proposal.model_dump_json(indent=2)}\n\n"
        f"RELEVANT MODULE SIGNATURES & CONTEXT:\n{module_context}\n\n"
        f"BEHAVIORAL CONTRACT SCHEMA:\n{json.dumps(BehavioralContract.model_json_schema(), indent=2)}\n\n"
        "Return ONLY valid JSON."
    )

    all_usages: list[LLMUsageRecord] = []
    current_prompt = user_prompt
    for attempt in range(max_lint_repairs + 1):
        contract, usages = generate_structured_model(
            provider,
            BehavioralContract,
            system_prompt=system_prompt,
            user_prompt=current_prompt,
            purpose=f"contract_{proposal.slug}" if attempt == 0 else f"contract_{proposal.slug}#lint{attempt}",
        )
        all_usages.extend(usages)
        if not contract.regression_test_files and proposal.regression_test_files:
            contract = contract.model_copy(
                update={"regression_test_files": list(proposal.regression_test_files)}
            )
        instruction_md = render_instruction_md(contract, repo_name=cartography.repo)
        lint_result = lint_instruction_md(instruction_md)
        if lint_result.passed or attempt == max_lint_repairs:
            return contract, instruction_md, lint_result, all_usages
        current_prompt = (
            f"{user_prompt}\n\n"
            f"PREVIOUS CONTRACT FAILED INSTRUCTION LINT:\n{lint_result.violations}\n\n"
            "Rewrite the BehavioralContract so rendered instruction.md fixes all violations. Return ONLY valid JSON."
        )

    raise RuntimeError("Unreachable contract synthesis state.")


def _collect_module_context(
    repo_dir: Path,
    target_modules: list[str],
    cartography: RepoCartography,
    max_lines_per_file: int = 120,
    target_symbols: list[str] | None = None,
) -> str:
    wanted = set(target_symbols or [])
    chunks: list[str] = []
    for rel_path in target_modules:
        mod_summary = cartography.module_by_path(rel_path)
        header = f"### {rel_path}"
        if mod_summary:
            classes_desc = [
                f"{c.name}({', '.join(c.bases)}): methods={[m.signature for m in c.methods[:40]]}"
                for c in mod_summary.classes
            ]
            funcs = [f.signature for f in mod_summary.functions]
            header += "\nClasses:\n  - " + "\n  - ".join(classes_desc)
            header += f"\nTop-level functions: {funcs}"

        file_path = repo_dir / rel_path
        excerpt = ""
        if file_path.is_file():
            text = file_path.read_text(encoding="utf-8")
            file_lines = text.splitlines()
            sections = ["\n".join(file_lines[:max_lines_per_file])]
            if wanted:
                try:
                    tree = ast.parse(text, filename=rel_path)
                    for node in tree.body:
                        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted:
                            start = max(1, node.lineno)
                            end = min(len(file_lines), node.end_lineno or node.lineno)
                            snippet = "\n".join(file_lines[start - 1 : end])
                            if len(snippet) > 12000:
                                snippet = snippet[:12000] + "\n# ... truncated ..."
                            sections.append(f"# --- Symbol {node.name} (lines {start}-{end}) ---\n{snippet}")
                except SyntaxError:
                    pass
            excerpt = "\n\n".join(sections)
        chunks.append(f"{header}\n```python\n{excerpt}\n```")
    return "\n\n".join(chunks)
