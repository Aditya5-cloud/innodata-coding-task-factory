"""AST mutation testing engine proving feature tests reject deliberately broken code."""

from __future__ import annotations

import ast
import copy
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from pydantic import BaseModel, Field

from taskfactory.config import FactoryConfig, build_sanitized_env
from taskfactory.repo_manager import RepoManager, _venv_python_path

_HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


class MutantRecord(BaseModel):
    """Execution outcome for a single deliberately injected code defect (mutant)."""

    mutant_id: str
    rel_path: str
    lineno: int
    operator: str
    description: str
    killed: bool
    return_code: int
    duration_sec: float


class MutationReport(BaseModel):
    """Aggregate mutation testing evidence for one generated task."""

    slug: str
    total_mutants: int
    killed_mutants: int
    survived_mutants: int
    mutation_score: float
    min_required_score: float
    passed_mutation_gate: bool
    mutants: list[MutantRecord] = Field(default_factory=list)


@dataclass(frozen=True)
class _CandidateMutant:
    rel_path: str
    lineno: int
    operator: str
    description: str
    mutated_source: str


def extract_changed_line_ranges(patch_text: str) -> dict[str, set[int]]:
    """Map modified file relative paths to exact 1-based line numbers added/edited in patch."""
    changed: dict[str, set[int]] = {}
    current_file: str | None = None
    new_lineno = 0

    for line in patch_text.splitlines():
        if line.startswith("+++ b/"):
            rel = line[6:].strip()
            current_file = rel if rel.endswith(".py") else None
            if current_file:
                changed.setdefault(current_file, set())
            continue
        if line.startswith("--- ") or current_file is None:
            continue

        hunk = _HUNK_RE.match(line)
        if hunk:
            new_lineno = int(hunk.group(1))
            continue

        if line.startswith("+") and not line.startswith("+++"):
            changed[current_file].add(new_lineno)
            new_lineno += 1
        elif line.startswith("-") and not line.startswith("---"):
            continue
        else:
            new_lineno += 1

    return {path: lines for path, lines in changed.items() if lines}


def generate_ast_mutants(
    source_code: str,
    rel_path: str,
    target_lines: set[int],
    *,
    max_mutants: int = 8,
) -> list[_CandidateMutant]:
    """Generate distinct syntactically valid AST mutants restricted to changed lines."""
    tree = ast.parse(source_code, filename=rel_path)
    docstring_nodes = _collect_docstring_const_ids(tree)
    candidates: list[_CandidateMutant] = []
    seen_sources: set[str] = {source_code}

    # Walk top-down and propose single-node semantic mutations within target_lines.
    for idx, node in enumerate(ast.walk(tree)):
        lineno = getattr(node, "lineno", None)
        if lineno is None or lineno not in target_lines:
            continue

        for operator, description, replacer in _mutations_for_node(node, docstring_nodes):
            mutated_tree = copy.deepcopy(tree)
            target_node = list(ast.walk(mutated_tree))[idx]
            replacer(target_node)
            ast.fix_missing_locations(mutated_tree)
            try:
                mutated_src = ast.unparse(mutated_tree) + "\n"
                ast.parse(mutated_src)
            except SyntaxError:
                continue
            if mutated_src in seen_sources:
                continue
            seen_sources.add(mutated_src)
            candidates.append(
                _CandidateMutant(
                    rel_path=rel_path,
                    lineno=lineno,
                    operator=operator,
                    description=description,
                    mutated_source=mutated_src,
                )
            )
            if len(candidates) >= max_mutants:
                return candidates

    return candidates


def run_mutation_testing(
    *,
    slug: str,
    config: FactoryConfig,
    repo_manager: RepoManager,
    source_repo_dir: Path,
    base_commit: str,
    patch_text: str,
    test_file_rel_path: str,
    test_code: str,
    max_mutants: int = 8,
    min_required_score: float = 0.80,
    timeout_per_mutant_sec: int = 20,
) -> MutationReport:
    """Execute generated feature tests against AST mutants of the reference patch."""
    changed_map = extract_changed_line_ranges(patch_text)
    work_dir = config.worktrees_dir / f"mutate-{slug}"
    checkout_dir = repo_manager.create_isolated_checkout(
        source_repo_dir, base_commit, work_dir
    )

    apply_proc = subprocess.run(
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
    if apply_proc.returncode != 0:
        raise RuntimeError(f"Failed to apply patch before mutation run: {apply_proc.stderr}")

    test_target = checkout_dir / test_file_rel_path
    test_target.parent.mkdir(parents=True, exist_ok=True)
    test_target.write_text(test_code, encoding="utf-8")

    # Gather candidate mutants across all modified Python files.
    all_candidates: list[_CandidateMutant] = []
    for rel_path, target_lines in sorted(changed_map.items()):
        file_path = checkout_dir / rel_path
        if not file_path.is_file():
            continue
        src_text = file_path.read_text(encoding="utf-8")
        remaining = max_mutants - len(all_candidates)
        if remaining <= 0:
            break
        all_candidates.extend(
            generate_ast_mutants(src_text, rel_path, target_lines, max_mutants=remaining)
        )

    venv_python = _venv_python_path(config.repo_venv_dir)
    python_exe = venv_python if venv_python.is_file() else Path(sys.executable)
    src_path = checkout_dir / "src"
    extra_env = {"PYTHONPATH": str(src_path if src_path.is_dir() else checkout_dir)}
    sanitized_env = build_sanitized_env(extra_env=extra_env)

    records: list[MutantRecord] = []
    for m_idx, mutant in enumerate(all_candidates, start=1):
        target_file = checkout_dir / mutant.rel_path
        backup_source = target_file.read_text(encoding="utf-8")
        started = time.perf_counter()
        try:
            target_file.write_text(mutant.mutated_source, encoding="utf-8")
            proc = subprocess.run(
                [str(python_exe), "-m", "pytest", "-q", test_file_rel_path],
                cwd=checkout_dir,
                env=sanitized_env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_per_mutant_sec,
                check=False,
            )
            rc = proc.returncode
            killed = rc != 0
        except subprocess.TimeoutExpired:
            rc = -1
            killed = True
        finally:
            target_file.write_text(backup_source, encoding="utf-8")

        duration = round(time.perf_counter() - started, 3)
        records.append(
            MutantRecord(
                mutant_id=f"M{m_idx:02d}",
                rel_path=mutant.rel_path,
                lineno=mutant.lineno,
                operator=mutant.operator,
                description=mutant.description,
                killed=killed,
                return_code=rc,
                duration_sec=duration,
            )
        )

    total = len(records)
    killed_count = sum(1 for r in records if r.killed)
    survived_count = total - killed_count
    score = round(killed_count / total, 4) if total > 0 else 0.0
    passed = total > 0 and score >= min_required_score

    return MutationReport(
        slug=slug,
        total_mutants=total,
        killed_mutants=killed_count,
        survived_mutants=survived_count,
        mutation_score=score,
        min_required_score=min_required_score,
        passed_mutation_gate=passed,
        mutants=records,
    )


def _collect_docstring_const_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ) and node.body:
            first = node.body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                ids.add(id(first.value))
    return ids


def _mutations_for_node(
    node: ast.AST, docstring_ids: set[int]
) -> list[tuple[str, str, object]]:
    mutations: list[tuple[str, str, object]] = []

    if isinstance(node, ast.If):
        def _negate_if(n: ast.If) -> None:
            n.test = ast.UnaryOp(op=ast.Not(), operand=n.test)
        mutations.append(("ConditionNegate", "Negate if-condition", _negate_if))

    elif isinstance(node, ast.Compare) and len(node.ops) == 1:
        op = node.ops[0]
        swap = _COMPARE_SWAPS.get(type(op))
        if swap is not None:
            def _flip_cmp(n: ast.Compare, new_op=swap) -> None:
                n.ops = [new_op()]
            mutations.append(
                ("CompareOpFlip", f"Flip {type(op).__name__} to {swap.__name__}", _flip_cmp)
            )

    elif isinstance(node, ast.BoolOp):
        new_op = ast.Or if isinstance(node.op, ast.And) else ast.And
        def _flip_bool(n: ast.BoolOp, op_cls=new_op) -> None:
            n.op = op_cls()
        mutations.append(
            ("BoolOpFlip", f"Flip {type(node.op).__name__} to {new_op.__name__}", _flip_bool)
        )

    elif isinstance(node, ast.BinOp):
        swap = _BINOP_SWAPS.get(type(node.op))
        if swap is not None:
            def _flip_bin(n: ast.BinOp, op_cls=swap) -> None:
                n.op = op_cls()
            mutations.append(
                ("BinOpFlip", f"Flip {type(node.op).__name__} to {swap.__name__}", _flip_bin)
            )

    elif isinstance(node, ast.Return) and node.value is not None:
        if not (isinstance(node.value, ast.Constant) and node.value.value is None):
            def _return_none(n: ast.Return) -> None:
                n.value = ast.Constant(value=None)
            mutations.append(("ReturnNone", "Replace return value with None", _return_none))

    elif isinstance(node, ast.Constant) and id(node) not in docstring_ids:
        if isinstance(node.value, bool):
            new_val = not node.value
            def _flip_bool_const(n: ast.Constant, val=new_val) -> None:
                n.value = val
            mutations.append(("BoolConstFlip", f"Flip {node.value} to {new_val}", _flip_bool_const))
        elif isinstance(node.value, int):
            new_val = 1 if node.value == 0 else node.value + 1
            def _tweak_int(n: ast.Constant, val=new_val) -> None:
                n.value = val
            mutations.append(("IntConstTweak", f"Change constant {node.value} to {new_val}", _tweak_int))

    return mutations


_COMPARE_SWAPS: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Lt: ast.GtE,
    ast.LtE: ast.Gt,
    ast.Gt: ast.LtE,
    ast.GtE: ast.Lt,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
}

_BINOP_SWAPS: dict[type[ast.operator], type[ast.operator]] = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Add,
    ast.FloorDiv: ast.Div,
}
