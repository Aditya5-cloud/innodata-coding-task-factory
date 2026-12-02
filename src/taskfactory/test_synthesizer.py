"""Decoupled feature test synthesis, nop/oracle verification, and SWE-bench manifest builder."""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

from pydantic import BaseModel, Field

from taskfactory.config import FactoryConfig, build_sanitized_env
from taskfactory.llm import LLMUsageRecord, ModelProvider, generate_structured_model
from taskfactory.mutation_tester import MutationReport, run_mutation_testing
from taskfactory.repo_manager import RepoManager, _venv_python_path
from taskfactory.security_gate import audit_python_source
from taskfactory.spec_generator import BehavioralContract


class GeneratedTestFile(BaseModel):
    """LLM-authored pytest suite derived strictly from BehavioralContract + instruction.md."""

    test_code: str = Field(..., min_length=40)
    rationale: str = ""


class DualCheckResult(BaseModel):
    """Outcome of verifying feature tests and regression tests under nop and oracle states."""

    nop_feature_failed: bool
    nop_regression_passed: bool
    oracle_feature_passed: bool
    oracle_regression_passed: bool
    nop_reward: float
    oracle_reward: float
    nop_summary: str
    oracle_summary: str

    @property
    def passed_matrix(self) -> bool:
        return (
            self.nop_feature_failed
            and self.nop_regression_passed
            and self.oracle_feature_passed
            and self.oracle_regression_passed
            and self.nop_reward == 0.0
            and self.oracle_reward == 1.0
        )


class VerifiedTestSuite(BaseModel):
    """Complete verified feature + regression test bundle for one task."""

    slug: str
    test_file_rel_path: str
    test_code: str
    fail_to_pass: list[str]
    pass_to_pass: list[str]
    dual_check: DualCheckResult
    mutation_report: MutationReport
    repair_attempts: int = 0
    error_history: list[str] = Field(default_factory=list)
    llm_usage: list[dict[str, object]] = Field(default_factory=list)


_NODE_COLLECT_RE = re.compile(r"^(tests/[^\s:]+\.py::[^\s]+)$", re.MULTILINE)


def extract_pytest_node_ids(test_code: str, rel_path: str) -> list[str]:
    """Deterministically extract test_* node IDs from Python test source using AST."""
    tree = ast.parse(test_code, filename=rel_path)
    nodes: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            nodes.append(f"{rel_path}::{node.name}")
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test_"):
                    nodes.append(f"{rel_path}::{node.name}::{item.name}")
    return nodes


def collect_existing_regression_node_ids(
    *,
    config: FactoryConfig,
    checkout_dir: Path,
    regression_files: list[str],
    limit: int = 200,
) -> list[str]:
    """Collect real existing pytest node IDs for tests/pass_to_pass.json."""
    existing = [f for f in regression_files if (checkout_dir / f).is_file()]
    if not existing:
        existing = ["tests"]

    venv_python = _venv_python_path(config.repo_venv_dir)
    python_exe = venv_python if venv_python.is_file() else Path(sys.executable)
    src_path = checkout_dir / "src"
    extra_env = {"PYTHONPATH": str(src_path if src_path.is_dir() else checkout_dir)}

    proc = subprocess.run(
        [str(python_exe), "-m", "pytest", "--collect-only", "-q", *existing],
        cwd=checkout_dir,
        env=build_sanitized_env(extra_env=extra_env),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    collected = _NODE_COLLECT_RE.findall(proc.stdout)
    if collected:
        return collected[:limit]

    # Fallback: AST scan of existing test files if pytest --collect-only output differed.
    fallback: list[str] = []
    for rel_file in existing:
        path = checkout_dir / rel_file
        if path.is_file():
            fallback.extend(extract_pytest_node_ids(path.read_text(encoding="utf-8"), rel_file))
    return fallback[:limit]


def compute_harbor_reward(
    *,
    feature_passed: int,
    feature_total: int,
    regression_failed: int,
) -> float:
    """Compute reward matching Innodata Google Doc automated grading formula."""
    if regression_failed > 0:
        return 0.0
    if feature_total <= 0:
        return 0.0
    if feature_passed == feature_total:
        return 1.0
    return round(feature_passed / feature_total, 4)


def synthesize_and_verify_tests(
    *,
    provider: ModelProvider,
    config: FactoryConfig,
    repo_manager: RepoManager,
    source_repo_dir: Path,
    base_commit: str,
    contract: BehavioralContract,
    instruction_md: str,
    patch_text: str,
    max_repairs: int = 3,
    min_mutation_score: float = 0.80,
) -> VerifiedTestSuite:
    """Generate decoupled pytest tests and validate nop=0.0, oracle=1.0, security, and AST mutants."""
    safe_slug = re.sub(r"[^a-z0-9_]", "_", contract.slug.lower())
    test_rel_path = f"tests/test_feature_{safe_slug}.py"
    all_usages: list[LLMUsageRecord] = []
    error_history: list[str] = []

    # Note: Do NOT pass patch_text to the test generator! Keeping tests decoupled
    # from patch internals avoids circular self-grading.
    system_prompt = (
        "You are an independent QA & Test Automation Engineer writing pytest feature tests "
        "strictly from a specification (`instruction.md` and `BehavioralContract`). "
        "Import symbols from the exact `module_rel_path` specified in the contract "
        "(e.g., `from click.types import ...`, `from click.core import ...`, "
        "`from click.exceptions import ...`, `from click.formatting import ...`) "
        "unless the contract explicitly declares a top-level `click` export. "
        "For Click decorators (`@click.command`, `@click.group`, `@click.option`, `@click.argument`) "
        "and `click.echo`, ALWAYS use `import click` or `from click.decorators import ...` — "
        "NEVER import `command`, `group`, or `option` from `click.core`. "
        "Follow the exact callable signatures, argument order, and return contracts stated in BehavioralContract. "
        "CRITICAL: Every single `test_*` function in this file goes into `fail_to_pass` and MUST FAIL "
        "on the unmodified base repository; NEVER write tests that only check legacy/default behavior "
        "without invoking the new feature, and NEVER include a `test_*_backward_compatibility` function "
        "(existing regression tests already verify backward compatibility). When calling `click.Context(...)`, pass a `click.Command`, "
        "or prefer testing CLI behavior through `click.testing.CliRunner().invoke(...)`. "
        "Write thorough, deterministic tests covering happy paths, edge cases, and error conditions. "
        "Whenever the contract mentions nested/parent inheritance or overrides, explicitly create both "
        "a child inheriting an omitted (`None`) setting from `parent` AND a child passing an explicit "
        "non-None override with `parent` set. "
        "Test ALL invocation forms mentioned in the contract (e.g., for decorator methods supporting optional "
        "arguments, test both `@obj.method` and `@obj.method()` and direct registration `obj.method(fn) is fn`), "
        "and make strict return-value assertions (e.g., `cli.invoke(..., standalone_mode=False)` or return checks; "
        "NEVER weaken assertions with `or result.exit_code == 0`). "
        "Do NOT use network modules, subprocess shell=True, or hardcoded credentials. "
        "Every test must contain concrete assertions or pytest.raises checks. "
        "Return ONLY valid JSON matching GeneratedTestFile."
    )
    base_prompt = (
        f"INSTRUCTION SPECIFICATION:\n{instruction_md}\n\n"
        f"BEHAVIORAL CONTRACT:\n{contract.model_dump_json(indent=2)}\n\n"
        f"TARGET TEST FILE PATH: {test_rel_path}\n"
        f"GENERATED TEST FILE SCHEMA:\n{GeneratedTestFile.model_json_schema()}\n\n"
        "Return ONLY valid JSON."
    )

    last_feedback = ""
    prev_test_code = ""
    for attempt in range(max_repairs + 1):
        prompt = base_prompt
        if attempt > 0:
            recent_errors = "\n---\n".join(error_history[-2:])
            prompt = (
                f"{base_prompt}\n\n"
                f"PREVIOUS TEST CODE THAT FAILED:\n```python\n{prev_test_code}\n```\n\n"
                f"VALIDATION ERRORS TO FIX:\n{recent_errors}\n\n"
                "Fix the failing imports, baseline/nop assumptions, or assertions so ALL feature tests "
                "FAIL on unmodified base code, PASS 100% after the feature is implemented, pass security checks, "
                "and catch subtle mutant defects. Return ONLY valid JSON."
            )

        generated, usages = generate_structured_model(
            provider,
            GeneratedTestFile,
            system_prompt=system_prompt,
            user_prompt=prompt,
            purpose=f"tests_{contract.slug}#attempt{attempt + 1}",
        )
        all_usages.extend(usages)
        prev_test_code = generated.test_code

        sec_audit = audit_python_source(
            generated.test_code,
            filename=test_rel_path,
            require_tests=True,
        )
        if not sec_audit.passed:
            last_feedback = f"Security/Quality AST Gate failed: {sec_audit.violations}"
            error_history.append(last_feedback)
            continue

        feature_nodes = extract_pytest_node_ids(generated.test_code, test_rel_path)
        if not feature_nodes:
            last_feedback = "No top-level or Test* class test_* functions detected."
            error_history.append(last_feedback)
            continue

        # 1. Baseline (nop) check on unmodified checkout.
        nop_checkout = repo_manager.create_isolated_checkout(
            source_repo_dir, base_commit, config.worktrees_dir / f"nop-{contract.slug}"
        )
        (nop_checkout / test_rel_path).parent.mkdir(parents=True, exist_ok=True)
        (nop_checkout / test_rel_path).write_text(generated.test_code, encoding="utf-8")

        pass_to_pass = collect_existing_regression_node_ids(
            config=config,
            checkout_dir=nop_checkout,
            regression_files=contract.regression_test_files,
        )

        nop_feat_ok, nop_feat_counts, nop_feat_out = _run_pytest_nodes(
            config, nop_checkout, [test_rel_path], verbose=True
        )
        nop_reg_ok, nop_reg_counts, nop_reg_out = _run_pytest_nodes(
            config, nop_checkout, contract.regression_test_files or ["tests"], exclude=test_rel_path
        )

        # In nop, feature tests MUST NOT all pass (and strictly we expect reward == 0.0 -> none passing).
        nop_passed_cnt, nop_failed_cnt = nop_feat_counts
        if nop_passed_cnt > 0 or nop_feat_ok:
            last_feedback = (
                f"Baseline (nop) failed: {nop_passed_cnt} feature test(s) already PASSED on "
                "unmodified base code! EVERY single test_* function in fail_to_pass MUST FAIL "
                "before the new feature is applied. Remove or rewrite ONLY the test functions "
                f"shown as PASSED below so every test checks the NEW feature:\n{nop_feat_out}"
            )
            error_history.append(last_feedback)
            continue
        if not nop_reg_ok:
            last_feedback = f"Baseline regression tests failed unexpectedly:\n{nop_reg_out}"
            error_history.append(last_feedback)
            continue

        # 2. Oracle check on patched checkout.
        oracle_checkout = repo_manager.create_isolated_checkout(
            source_repo_dir, base_commit, config.worktrees_dir / f"oracle-{contract.slug}"
        )
        _apply_patch_or_raise(oracle_checkout, patch_text)
        (oracle_checkout / test_rel_path).parent.mkdir(parents=True, exist_ok=True)
        (oracle_checkout / test_rel_path).write_text(generated.test_code, encoding="utf-8")

        ora_feat_ok, ora_feat_counts, ora_feat_out = _run_pytest_nodes(
            config, oracle_checkout, [test_rel_path]
        )
        ora_reg_ok, ora_reg_counts, ora_reg_out = _run_pytest_nodes(
            config, oracle_checkout, contract.regression_test_files or ["tests"], exclude=test_rel_path
        )

        if not ora_feat_ok:
            last_feedback = (
                f"Oracle feature test check failed against reference implementation:\n{ora_feat_out}"
            )
            error_history.append(last_feedback)
            continue
        if not ora_reg_ok:
            last_feedback = f"Oracle regression check failed:\n{ora_reg_out}"
            error_history.append(last_feedback)
            continue

        nop_reward = compute_harbor_reward(
            feature_passed=nop_passed_cnt,
            feature_total=max(len(feature_nodes), nop_passed_cnt + nop_failed_cnt),
            regression_failed=nop_reg_counts[1],
        )
        ora_reward = compute_harbor_reward(
            feature_passed=ora_feat_counts[0],
            feature_total=ora_feat_counts[0] + ora_feat_counts[1],
            regression_failed=ora_reg_counts[1],
        )
        dual = DualCheckResult(
            nop_feature_failed=(nop_passed_cnt == 0 and not nop_feat_ok),
            nop_regression_passed=nop_reg_ok,
            oracle_feature_passed=ora_feat_ok,
            oracle_regression_passed=ora_reg_ok,
            nop_reward=nop_reward,
            oracle_reward=ora_reward,
            nop_summary=nop_feat_out,
            oracle_summary=ora_feat_out,
        )

        # 3. Automated AST Mutation Testing gate.
        mutation_report = run_mutation_testing(
            slug=contract.slug,
            config=config,
            repo_manager=repo_manager,
            source_repo_dir=source_repo_dir,
            base_commit=base_commit,
            patch_text=patch_text,
            test_file_rel_path=test_rel_path,
            test_code=generated.test_code,
            min_required_score=min_mutation_score,
        )
        if not mutation_report.passed_mutation_gate:
            survivors = [
                f"{m.mutant_id} ({m.rel_path}:{m.lineno} {m.operator}: {m.description})"
                for m in mutation_report.mutants
                if not m.killed
            ]
            last_feedback = (
                f"Mutation testing gate failed (score={mutation_report.mutation_score:.2f} < "
                f"{min_mutation_score:.2f}). Surviving mutants not caught by tests: {survivors}. "
                "Strengthen assertions and branch coverage: remove any `or ...` fallback assertions, explicitly "
                "verify return values (`is fn`, `standalone_mode=False`), test both `@decorator` and `@decorator()` "
                "call forms, and for `BoolOpFlip`/`CompareOpFlip` test asymmetric inputs where only ONE side of a "
                "compound condition is True (e.g. `parent` set with omitted/None arg vs `parent` set with explicit override)."
            )
            error_history.append(last_feedback)
            continue

        return VerifiedTestSuite(
            slug=contract.slug,
            test_file_rel_path=test_rel_path,
            test_code=generated.test_code,
            fail_to_pass=feature_nodes,
            pass_to_pass=pass_to_pass,
            dual_check=dual,
            mutation_report=mutation_report,
            repair_attempts=attempt,
            error_history=error_history,
            llm_usage=[u.__dict__ for u in all_usages],
        )

    raise RuntimeError(
        f"Failed to synthesize passing & mutation-verified tests for {contract.slug} "
        f"after {max_repairs + 1} attempts. Errors: {error_history}"
    )


def _apply_patch_or_raise(checkout_dir: Path, patch_text: str) -> None:
    proc = subprocess.run(
        ["git", "apply", "-"],
        cwd=checkout_dir,
        input=patch_text,
        env=build_sanitized_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git apply failed: {proc.stderr}")


def _run_pytest_nodes(
    config: FactoryConfig,
    checkout_dir: Path,
    targets: list[str],
    *,
    exclude: str | None = None,
    verbose: bool = False,
    timeout_sec: int = 120,
) -> tuple[bool, tuple[int, int], str]:
    venv_python = _venv_python_path(config.repo_venv_dir)
    python_exe = venv_python if venv_python.is_file() else Path(sys.executable)
    existing = [t for t in targets if (checkout_dir / t).exists() and t != exclude]
    if not existing:
        existing = ["tests"]

    if verbose:
        cmd = [str(python_exe), "-m", "pytest", "-rA", "--tb=short", *existing]
    else:
        cmd = [str(python_exe), "-m", "pytest", "-q", *existing]
    if exclude and "tests" in existing:
        cmd.extend(["--ignore", exclude])

    src_path = checkout_dir / "src"
    extra_env = {"PYTHONPATH": str(src_path if src_path.is_dir() else checkout_dir)}
    proc = subprocess.run(
        cmd,
        cwd=checkout_dir,
        env=build_sanitized_env(extra_env=extra_env),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_sec,
        check=False,
    )
    combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part)
    passed, failed, errors = _parse_pytest_outcomes(combined)
    tail_lines = 40 if verbose else 15
    tail = "\n".join(combined.splitlines()[-tail_lines:])
    return proc.returncode == 0, (passed, failed + errors), tail


def _parse_pytest_outcomes(output: str) -> tuple[int, int, int]:
    passed = 0
    failed = 0
    errors = 0
    for count_str, label in re.findall(r"(\d+)\s+(passed|failed|error|errors)\b", output):
        count = int(count_str)
        if label == "passed":
            passed = count
        elif label == "failed":
            failed = count
        else:
            errors = count
    return passed, failed, errors
