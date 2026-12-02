"""Reference implementation synthesizer using AST-checked search/replace edits and bounded pytest repair."""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

from pydantic import BaseModel, Field

from taskfactory.config import FactoryConfig, build_sanitized_env
from taskfactory.llm import LLMUsageRecord, ModelProvider, generate_structured_model
from taskfactory.repo_manager import RepoManager, _venv_python_path
from taskfactory.security_gate import audit_patch_additions
from taskfactory.spec_generator import BehavioralContract


class FileEdit(BaseModel):
    """Exact deterministic text edit applied to a source file in an isolated checkout."""

    rel_path: str
    search_block: str = Field(..., min_length=1)
    replace_block: str
    explanation: str = ""


class EditPlan(BaseModel):
    """Collection of file edits implementing a BehavioralContract."""

    edits: list[FileEdit] = Field(..., min_length=1)
    implementation_notes: str = ""


class SynthesizedSolution(BaseModel):
    """Verified reference implementation patch and execution metadata."""

    slug: str
    base_commit: str
    patch_text: str
    touched_files: list[str]
    repair_attempts: int
    regression_passed: bool
    regression_summary: str
    error_history: list[str] = Field(default_factory=list)
    llm_usage: list[dict[str, object]] = Field(default_factory=list)


class EditApplicationError(ValueError):
    """Raised when a FileEdit fails safety, exact match, or Python syntax checks."""


def apply_file_edits(
    checkout_dir: Path,
    edits: list[FileEdit],
    *,
    allowed_prefixes: tuple[str, ...] = ("src/",),
) -> list[str]:
    """Apply exact search/replace edits inside checkout_dir and validate Python AST syntax."""
    touched: list[str] = []
    root_resolved = checkout_dir.resolve()

    for edit in edits:
        rel_posix = edit.rel_path.replace("\\", "/").lstrip("/")
        if not rel_posix.startswith(allowed_prefixes):
            raise EditApplicationError(
                f"Edit path {rel_posix!r} is outside allowed source prefixes {allowed_prefixes}."
            )
        target_path = (checkout_dir / rel_posix).resolve()
        if not target_path.is_relative_to(root_resolved):
            raise EditApplicationError(f"Path traversal blocked for {edit.rel_path!r}.")
        if not target_path.is_file():
            raise EditApplicationError(f"Target source file does not exist: {rel_posix!r}.")

        original = target_path.read_text(encoding="utf-8")
        occurrences = original.count(edit.search_block)
        if occurrences == 0:
            raise EditApplicationError(
                f"search_block not found in {rel_posix}. Provide exact verbatim lines from the file."
            )
        if occurrences > 1:
            raise EditApplicationError(
                f"search_block matched {occurrences} times in {rel_posix}; include more surrounding lines to make it unique."
            )

        updated = original.replace(edit.search_block, edit.replace_block, 1)
        if rel_posix.endswith(".py"):
            try:
                ast.parse(updated, filename=rel_posix)
            except SyntaxError as exc:
                raise EditApplicationError(
                    f"Python SyntaxError in {rel_posix} at line {exc.lineno}: {exc.msg}"
                ) from exc

        target_path.write_text(updated, encoding="utf-8")
        if rel_posix not in touched:
            touched.append(rel_posix)

    return touched


def synthesize_reference_solution(
    *,
    provider: ModelProvider,
    config: FactoryConfig,
    repo_manager: RepoManager,
    source_repo_dir: Path,
    base_commit: str,
    contract: BehavioralContract,
    extra_target_symbols: list[str] | None = None,
    initial_feedback: str | None = None,
    max_repairs: int = 3,
) -> SynthesizedSolution:
    """Generate and verify a clean git patch implementing contract on an isolated checkout."""
    all_usages: list[LLMUsageRecord] = []
    error_history: list[str] = []
    work_root = config.worktrees_dir / f"synth-{contract.slug}"

    target_context = _extract_targeted_ast_context(
        source_repo_dir, contract, extra_target_symbols=extra_target_symbols
    )
    system_prompt = (
        "You are a senior Python engineer implementing a new feature in pallets/click. "
        "Produce exact search-and-replace edits (`EditPlan`) against the verbatim source code shown. "
        "Every `search_block` must match verbatim and uniquely inside the target file. "
        "Preserve existing class/function docstrings as the first statement inside their block. "
        "Ensure subclasses and dispatchers actually invoke any new base-class hooks at runtime "
        "(note: Click ParamType subclasses like IntParamType/StringParamType/Choice override convert() without calling super().convert()). "
        "Keep changes minimal, clean, well-typed, and strictly backward-compatible. "
        "Do NOT edit test files (`tests/`). Return ONLY valid JSON matching EditPlan."
    )
    base_prompt = (
        f"BEHAVIORAL CONTRACT:\n{contract.model_dump_json(indent=2)}\n\n"
        f"CURRENT SOURCE FILES AT BASE COMMIT {base_commit}:\n{target_context}\n\n"
        f"EDIT PLAN JSON SCHEMA:\n{EditPlan.model_json_schema()}\n\n"
        "Return ONLY valid JSON."
    )
    if initial_feedback:
        base_prompt += f"\n\nIMPORTANT IMPLEMENTATION FEEDBACK FROM ORACLE TESTS:\n{initial_feedback}\n"

    last_feedback = ""
    for attempt in range(max_repairs + 1):
        prompt = base_prompt
        if attempt > 0:
            prompt = (
                f"{base_prompt}\n\n"
                f"PREVIOUS ATTEMPT FAILED:\n{last_feedback}\n\n"
                "Fix the issue and return a complete corrected EditPlan JSON."
            )

        edit_plan, usages = generate_structured_model(
            provider,
            EditPlan,
            system_prompt=system_prompt,
            user_prompt=prompt,
            purpose=f"patch_{contract.slug}#attempt{attempt + 1}",
        )
        all_usages.extend(usages)

        checkout_dir = repo_manager.create_isolated_checkout(
            source_repo_dir,
            base_commit,
            work_root,
        )
        try:
            touched = apply_file_edits(checkout_dir, edit_plan.edits)
        except EditApplicationError as exc:
            last_feedback = f"Edit application failed: {exc}"
            error_history.append(last_feedback)
            continue

        patch_text = _extract_git_diff(checkout_dir)
        if not patch_text.strip():
            last_feedback = "Edits produced an empty git diff."
            error_history.append(last_feedback)
            continue

        patch_sec = audit_patch_additions(patch_text)
        if not patch_sec.passed:
            last_feedback = f"Patch security gate failed: {patch_sec.violations}"
            error_history.append(last_feedback)
            continue

        reg_ok, reg_summary = _run_targeted_regression_tests(
            repo_manager=repo_manager,
            checkout_dir=checkout_dir,
            test_files=contract.regression_test_files,
        )
        if not reg_ok:
            last_feedback = f"Existing regression tests failed after applying edits:\n{reg_summary}"
            error_history.append(last_feedback)
            continue

        # Verify patch applies cleanly onto a pristine second checkout.
        verify_dir = config.worktrees_dir / f"verify-apply-{contract.slug}"
        clean_checkout = repo_manager.create_isolated_checkout(
            source_repo_dir, base_commit, verify_dir
        )
        _verify_git_apply_check(clean_checkout, patch_text)

        return SynthesizedSolution(
            slug=contract.slug,
            base_commit=base_commit,
            patch_text=patch_text,
            touched_files=touched,
            repair_attempts=attempt,
            regression_passed=True,
            regression_summary=reg_summary,
            error_history=error_history,
            llm_usage=[u.__dict__ for u in all_usages],
        )

    raise RuntimeError(
        f"Failed to synthesize passing solution for {contract.slug} after "
        f"{max_repairs + 1} attempts. Errors: {error_history}"
    )


def _extract_targeted_ast_context(
    repo_dir: Path,
    contract: BehavioralContract,
    *,
    extra_target_symbols: list[str] | None = None,
    max_chars_per_file: int = 55000,
) -> str:
    """Return full file for compact modules or AST-sliced target symbols + tail for large files."""
    symbols_by_file: dict[str, set[str]] = {}
    extra_syms = set(extra_target_symbols or [])
    for change in contract.public_api_changes:
        syms = symbols_by_file.setdefault(change.module_rel_path, set())
        syms.add(change.symbol)
        syms.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", change.signature_or_flag))
        syms.update(extra_syms)

    blocks: list[str] = []
    for rel_path in contract.target_modules:
        path = repo_dir / rel_path
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        if len(text) <= max_chars_per_file:
            blocks.append(f"=== FILE: {rel_path} ===\n```python\n{text}\n```")
            continue

        lines = text.splitlines()
        target_symbols = symbols_by_file.get(rel_path, set()) | extra_syms
        tree = ast.parse(text, filename=rel_path)

        # Include module imports/header plus exact AST spans of target symbols.
        sections: list[str] = [
            "# --- Lines 1-80 (module header & imports) ---\n" + "\n".join(lines[:80])
        ]
        matched_any = False
        for node in tree.body:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name in target_symbols:
                    matched_any = True
                    start = max(1, node.lineno)
                    end = min(len(lines), node.end_lineno or node.lineno)
                    snippet = "\n".join(lines[start - 1 : end])
                    if len(snippet) > max_chars_per_file - 6000:
                        snippet = snippet[: max_chars_per_file - 6000] + "\n# ... truncated ..."
                    sections.append(
                        f"# --- Lines {start}-{end} ({node.name}) ---\n{snippet}"
                    )

        # Always append the tail of large files so new top-level classes/functions have an exact anchor.
        tail_start = max(1, len(lines) - 99)
        sections.append(
            f"# --- Lines {tail_start}-{len(lines)} (end of file) ---\n"
            + "\n".join(lines[tail_start - 1 :])
        )
        if not matched_any and len(lines) > 180:
            mid_excerpt = "\n".join(lines[80:240])
            sections.insert(1, f"# --- Lines 81-240 ---\n{mid_excerpt}")

        blocks.append(f"=== FILE: {rel_path} ===\n```python\n" + "\n\n".join(sections) + "\n```")
    return "\n\n".join(blocks)


def _extract_git_diff(checkout_dir: Path) -> str:
    proc = subprocess.run(
        ["git", "diff", "--binary"],
        cwd=checkout_dir,
        env=build_sanitized_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=True,
    )
    return proc.stdout


def _verify_git_apply_check(checkout_dir: Path, patch_text: str) -> None:
    proc = subprocess.run(
        ["git", "apply", "--check", "-"],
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
        raise RuntimeError(f"git apply --check failed on clean checkout: {proc.stderr}")


def _run_targeted_regression_tests(
    *,
    repo_manager: RepoManager,
    checkout_dir: Path,
    test_files: list[str],
    timeout_sec: int = 120,
) -> tuple[bool, str]:
    venv_python = _venv_python_path(repo_manager.config.repo_venv_dir)
    python_exe = venv_python if venv_python.is_file() else Path(sys.executable)
    existing_tests = [path for path in test_files if (checkout_dir / path).is_file()]
    cmd = [str(python_exe), "-m", "pytest", "-q", *(existing_tests or ["tests"])]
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
    output = "\n".join(part for part in (proc.stdout, proc.stderr) if part)
    tail = "\n".join(output.splitlines()[-15:])
    return proc.returncode == 0, tail
