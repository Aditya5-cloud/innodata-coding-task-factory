"""Repository cartography adapters using Python AST analysis and git history."""

from __future__ import annotations

import ast
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel, Field

from taskfactory.config import build_sanitized_env


class FunctionSummary(BaseModel):
    """AST-extracted metadata for a Python function or method."""

    name: str
    lineno: int
    end_lineno: int
    signature: str
    docstring_first_line: str = ""


class ClassSummary(BaseModel):
    """AST-extracted metadata for a Python class."""

    name: str
    lineno: int
    end_lineno: int
    bases: list[str] = Field(default_factory=list)
    methods: list[FunctionSummary] = Field(default_factory=list)
    docstring_first_line: str = ""


class ModuleSummary(BaseModel):
    """AST-extracted summary of a Python source module."""

    rel_path: str
    module_name: str
    line_count: int
    is_internal: bool
    imports: list[str] = Field(default_factory=list)
    classes: list[ClassSummary] = Field(default_factory=list)
    functions: list[FunctionSummary] = Field(default_factory=list)


class TestFileSummary(BaseModel):
    """AST-extracted summary of an existing pytest file."""

    rel_path: str
    test_names: list[str] = Field(default_factory=list)
    imported_modules: list[str] = Field(default_factory=list)
    referenced_symbols: list[str] = Field(default_factory=list)


class ExtensionSeam(BaseModel):
    """Identified architectural extension point mapped to tests and behavioral axis."""

    seam_id: str
    axis: str
    module_rel_path: str
    target_symbol: str
    kind: str
    rationale: str
    related_test_files: list[str] = Field(default_factory=list)


class UpstreamCommitRecord(BaseModel):
    """Commit appearing after base_commit on upstream branches (anti-duplication guard)."""

    commit_sha: str
    subject: str
    tokens: list[str] = Field(default_factory=list)


class RepoCartography(BaseModel):
    """Complete deterministic structural map of a repository at base_commit."""

    repo: str
    base_commit: str
    release_tag: str | None = None
    modules: list[ModuleSummary] = Field(default_factory=list)
    test_files: list[TestFileSummary] = Field(default_factory=list)
    seams: list[ExtensionSeam] = Field(default_factory=list)
    upstream_commits: list[UpstreamCommitRecord] = Field(default_factory=list)

    def module_by_path(self, rel_path: str) -> ModuleSummary | None:
        for mod in self.modules:
            if mod.rel_path == rel_path:
                return mod
        return None


class RepoCartographerAdapter(Protocol):
    """Protocol enabling repository-agnostic cartography across starter repos."""

    def analyze(
        self,
        repo_dir: Path,
        base_commit: str,
        *,
        release_tag: str | None = None,
        upstream_ref: str = "HEAD",
    ) -> RepoCartography:
        """Build a structured RepoCartography snapshot for repo_dir at base_commit."""


@dataclass(frozen=True)
class _SeamRule:
    seam_id: str
    axis: str
    module_rel_path: str
    target_symbol: str
    kind: str
    rationale: str


_CLICK_SEAM_RULES: tuple[_SeamRule, ...] = (
    _SeamRule(
        seam_id="seam_param_types",
        axis="parameter_parsing_types",
        module_rel_path="src/click/types.py",
        target_symbol="ParamType",
        kind="class_hierarchy",
        rationale="Parameter type conversion, choice matching, and value normalization boundaries.",
    ),
    _SeamRule(
        seam_id="seam_option_parser",
        axis="parameter_parsing_types",
        module_rel_path="src/click/parser.py",
        target_symbol="_OptionParser",
        kind="parser_engine",
        rationale="Low-level CLI token parsing, option splitting, and flag value matching.",
    ),
    _SeamRule(
        seam_id="seam_command_group",
        axis="command_dispatch_lifecycle",
        module_rel_path="src/click/core.py",
        target_symbol="Group",
        kind="dispatch_lifecycle",
        rationale="Subcommand lookup, invocation, callback chaining, and lifecycle hooks.",
    ),
    _SeamRule(
        seam_id="seam_context_env",
        axis="context_env_resolution",
        module_rel_path="src/click/core.py",
        target_symbol="Context",
        kind="state_resolution",
        rationale="Context parameter source tracking, default_map, auto_envvar_prefix, and scope state.",
    ),
    _SeamRule(
        seam_id="seam_exceptions_diag",
        axis="diagnostics_error_recovery",
        module_rel_path="src/click/exceptions.py",
        target_symbol="UsageError",
        kind="error_diagnostics",
        rationale="CLI validation failure formatting, hints, exit codes, and recovery diagnostics.",
    ),
    _SeamRule(
        seam_id="seam_help_formatting",
        axis="output_formatting_testing",
        module_rel_path="src/click/formatting.py",
        target_symbol="HelpFormatter",
        kind="output_formatting",
        rationale="Help section layout, definition lists, wrapping, and table rendering.",
    ),
    _SeamRule(
        seam_id="seam_testing_runner",
        axis="output_formatting_testing",
        module_rel_path="src/click/testing.py",
        target_symbol="CliRunner",
        kind="testing_harness",
        rationale="Isolated CLI invocation, input streams, environment merging, and Result inspection.",
    ),
    _SeamRule(
        seam_id="seam_shell_completion",
        axis="output_formatting_testing",
        module_rel_path="src/click/shell_completion.py",
        target_symbol="ShellComplete",
        kind="completion_backend",
        rationale="Shell completion item generation and shell-specific formatting hooks.",
    ),
)

_TOKEN_RE = re.compile(r"[a-z0-9_]+")


class PythonClickCartographer:
    """Deterministic Python AST + git cartographer targeting pallets/click."""

    def __init__(self, repo_name: str = "pallets/click"):
        self.repo_name = repo_name

    def analyze(
        self,
        repo_dir: Path,
        base_commit: str,
        *,
        release_tag: str | None = None,
        upstream_ref: str = "HEAD",
    ) -> RepoCartography:
        """Analyze source modules, existing pytest tests, seams, and upstream commits."""
        src_root = repo_dir / "src" / "click"
        if not src_root.is_dir():
            raise FileNotFoundError(f"Expected Click package directory at {src_root}")

        modules = self._scan_source_modules(repo_dir, src_root)
        test_files = self._scan_test_files(repo_dir)
        seams = self._build_extension_seams(modules, test_files)
        upstream_commits = self._scan_upstream_commits(repo_dir, base_commit, upstream_ref)

        return RepoCartography(
            repo=self.repo_name,
            base_commit=base_commit,
            release_tag=release_tag,
            modules=modules,
            test_files=test_files,
            seams=seams,
            upstream_commits=upstream_commits,
        )

    def _scan_source_modules(
        self, repo_dir: Path, src_root: Path
    ) -> list[ModuleSummary]:
        summaries: list[ModuleSummary] = []
        for py_file in sorted(src_root.glob("*.py")):
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(py_file))
            rel_path = py_file.relative_to(repo_dir).as_posix()
            stem = py_file.stem
            module_name = "click" if stem == "__init__" else f"click.{stem}"

            classes: list[ClassSummary] = []
            functions: list[FunctionSummary] = []
            for node in tree.body:
                if isinstance(node, ast.ClassDef):
                    classes.append(_summarize_class(node))
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    functions.append(_summarize_function(node))

            summaries.append(
                ModuleSummary(
                    rel_path=rel_path,
                    module_name=module_name,
                    line_count=len(source.splitlines()),
                    is_internal=stem.startswith("_") and stem != "__init__",
                    imports=_extract_imports(tree),
                    classes=classes,
                    functions=functions,
                )
            )
        return summaries

    def _scan_test_files(self, repo_dir: Path) -> list[TestFileSummary]:
        tests_root = repo_dir / "tests"
        if not tests_root.is_dir():
            return []

        summaries: list[TestFileSummary] = []
        for test_file in sorted(tests_root.glob("test_*.py")):
            source = test_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(test_file))
            rel_path = test_file.relative_to(repo_dir).as_posix()

            test_names: list[str] = []
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                    test_names.append(f"{rel_path}::{node.name}")
                elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
                    for item in node.body:
                        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith("test_"):
                            test_names.append(f"{rel_path}::{node.name}::{item.name}")

            summaries.append(
                TestFileSummary(
                    rel_path=rel_path,
                    test_names=test_names,
                    imported_modules=_extract_imports(tree),
                    referenced_symbols=_extract_attribute_names(tree),
                )
            )
        return summaries

    def _build_extension_seams(
        self,
        modules: list[ModuleSummary],
        test_files: list[TestFileSummary],
    ) -> list[ExtensionSeam]:
        modules_by_path = {mod.rel_path: mod for mod in modules}
        seams: list[ExtensionSeam] = []
        for rule in _CLICK_SEAM_RULES:
            mod = modules_by_path.get(rule.module_rel_path)
            if mod is None:
                continue
            has_symbol = any(c.name == rule.target_symbol for c in mod.classes) or any(
                f.name == rule.target_symbol for f in mod.functions
            )
            if not has_symbol:
                continue
            related_tests = _match_tests_for_symbol(
                rule.module_rel_path, rule.target_symbol, mod.module_name, test_files
            )
            seams.append(
                ExtensionSeam(
                    seam_id=rule.seam_id,
                    axis=rule.axis,
                    module_rel_path=rule.module_rel_path,
                    target_symbol=rule.target_symbol,
                    kind=rule.kind,
                    rationale=rule.rationale,
                    related_test_files=related_tests,
                )
            )
        return seams

    def _scan_upstream_commits(
        self,
        repo_dir: Path,
        base_commit: str,
        upstream_ref: str,
    ) -> list[UpstreamCommitRecord]:
        if not (repo_dir / ".git").exists():
            return []

        if upstream_ref == "HEAD":
            rev_args = ["--branches", "--remotes", f"^{base_commit}"]
        else:
            rev_args = [f"{base_commit}..{upstream_ref}"]

        proc = subprocess.run(
            ["git", "log", "--format=%H\t%s", *rev_args],
            cwd=repo_dir,
            env=build_sanitized_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode != 0:
            return []

        records: list[UpstreamCommitRecord] = []
        for line in proc.stdout.splitlines():
            if "\t" not in line:
                continue
            sha, subject = line.split("\t", 1)
            tokens = sorted(set(_TOKEN_RE.findall(subject.lower())))
            records.append(
                UpstreamCommitRecord(
                    commit_sha=sha.strip(),
                    subject=subject.strip(),
                    tokens=tokens,
                )
            )
        return records


def _summarize_function(node: ast.FunctionDef | ast.AsyncFunctionDef) -> FunctionSummary:
    args = [arg.arg for arg in node.args.posonlyargs]
    if args:
        args.append("/")
    args.extend(arg.arg for arg in node.args.args)
    if node.args.vararg:
        args.append(f"*{node.args.vararg.arg}")
    elif node.args.kwonlyargs:
        args.append("*")
    args.extend(arg.arg for arg in node.args.kwonlyargs)
    if node.args.kwarg:
        args.append(f"**{node.args.kwarg.arg}")

    doc = ast.get_docstring(node) or ""
    first_line = doc.splitlines()[0].strip() if doc.strip() else ""
    return FunctionSummary(
        name=node.name,
        lineno=node.lineno,
        end_lineno=node.end_lineno or node.lineno,
        signature=f"{node.name}({', '.join(args)})",
        docstring_first_line=first_line,
    )


def _summarize_class(node: ast.ClassDef) -> ClassSummary:
    bases = [ast.unparse(base) for base in node.bases]
    methods = [
        _summarize_function(item)
        for item in node.body
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
        and not item.name.startswith("__")
    ]
    doc = ast.get_docstring(node) or ""
    first_line = doc.splitlines()[0].strip() if doc.strip() else ""
    return ClassSummary(
        name=node.name,
        lineno=node.lineno,
        end_lineno=node.end_lineno or node.lineno,
        bases=bases,
        methods=methods,
        docstring_first_line=first_line,
    )


def _extract_imports(tree: ast.Module) -> list[str]:
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name)
        elif isinstance(node, ast.ImportFrom) and node.module:
            prefix = "." * node.level
            imported.add(f"{prefix}{node.module}")
    return sorted(imported)


def _extract_attribute_names(tree: ast.Module) -> list[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and len(node.id) > 2:
            names.add(node.id)
        elif isinstance(node, ast.Attribute) and len(node.attr) > 2:
            names.add(node.attr)
    return sorted(names)


def _match_tests_for_symbol(
    module_rel_path: str,
    target_symbol: str,
    module_name: str,
    test_files: list[TestFileSummary],
) -> list[str]:
    stem = Path(module_rel_path).stem
    scored: list[tuple[int, str]] = []
    for test_file in test_files:
        score = 0
        if stem in test_file.rel_path:
            score += 3
        if module_name in test_file.imported_modules or stem in " ".join(test_file.imported_modules):
            score += 2
        if target_symbol in test_file.referenced_symbols:
            score += 3
        if score > 0:
            scored.append((score, test_file.rel_path))
    scored.sort(key=lambda pair: (-pair[0], pair[1]))
    return [path for _, path in scored[:5]]
