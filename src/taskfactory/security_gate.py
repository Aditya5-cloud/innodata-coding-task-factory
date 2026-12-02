"""Static AST security, anti-network, and non-trivial assertion gates for generated code."""

from __future__ import annotations

import ast
import re

from pydantic import BaseModel, Field

_FORBIDDEN_MODULES = frozenset(
    {
        "socket",
        "urllib",
        "http",
        "requests",
        "httpx",
        "aiohttp",
        "ftplib",
        "smtplib",
        "telnetlib",
        "paramiko",
        "ctypes",
        "winreg",
        "pickle",
        "marshal",
        "webbrowser",
    }
)

_FORBIDDEN_CALLS = frozenset({"eval", "exec", "compile", "__import__"})
_FORBIDDEN_ATTR_CALLS = frozenset(
    {
        ("os", "system"),
        ("os", "popen"),
        ("os", "spawnl"),
        ("os", "spawnlp"),
        ("os", "execl"),
        ("os", "execv"),
    }
)

_SECRET_LITERAL_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z\-_]{20,}")),
    ("openai_like_key", re.compile(r"sk-[0-9A-Za-z]{20,}")),
    ("github_pat", re.compile(r"gh[pousr]_[0-9A-Za-z]{20,}")),
    ("groq_key", re.compile(r"gsk_[0-9A-Za-z]{20,}")),
    ("aws_access_key", re.compile(r"AKIA[0-9A-Z]{16}")),
)

_LEAK_PATH_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:/solution/|solution\.patch|solve\.sh)", re.IGNORECASE),
)


class SecurityAuditResult(BaseModel):
    """Result of static AST security and quality inspection."""

    passed: bool
    violations: list[str] = Field(default_factory=list)
    test_functions_found: int = 0
    assertion_count: int = 0


def audit_python_source(
    source_code: str,
    *,
    filename: str = "<generated>",
    require_tests: bool = False,
) -> SecurityAuditResult:
    """Inspect generated Python code with AST for security hazards and trivial tests."""
    violations: list[str] = []

    try:
        tree = ast.parse(source_code, filename=filename)
    except SyntaxError as exc:
        return SecurityAuditResult(
            passed=False,
            violations=[f"SyntaxError in {filename} line {exc.lineno}: {exc.msg}"],
        )

    for label, pattern in _SECRET_LITERAL_PATTERNS:
        if pattern.search(source_code):
            violations.append(f"Potential hardcoded credential ({label}) found in {filename}.")

    if require_tests:
        for leak_pat in _LEAK_PATH_PATTERNS:
            match = leak_pat.search(source_code)
            if match:
                violations.append(
                    f"Generated test references forbidden solution path {match.group(0)!r}."
                )

    test_count = 0
    assertion_count = 0
    trivial_true_only = True

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root_mod = alias.name.split(".")[0]
                if root_mod in _FORBIDDEN_MODULES:
                    violations.append(
                        f"Forbidden module import {alias.name!r} at line {node.lineno}."
                    )
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                root_mod = node.module.split(".")[0]
                if root_mod in _FORBIDDEN_MODULES:
                    violations.append(
                        f"Forbidden module import from {node.module!r} at line {node.lineno}."
                    )
        elif isinstance(node, ast.Call):
            violations.extend(_check_call_node(node))
            if _is_pytest_raises_or_warns(node):
                assertion_count += 1
                trivial_true_only = False
            if _is_unconditional_pytest_skip(node):
                violations.append(
                    f"Unconditional pytest.skip/xfail is disallowed at line {node.lineno}."
                )
        elif isinstance(node, ast.Assert):
            assertion_count += 1
            if not (isinstance(node.test, ast.Constant) and node.test.value is True):
                trivial_true_only = False
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("test_"):
                test_count += 1

    if require_tests:
        if test_count == 0:
            violations.append("No test_* functions found in generated test file.")
        if assertion_count == 0 or trivial_true_only:
            violations.append(
                "Generated test file lacks non-trivial assertions or pytest.raises checks."
            )

    return SecurityAuditResult(
        passed=len(violations) == 0,
        violations=violations,
        test_functions_found=test_count,
        assertion_count=assertion_count,
    )


def audit_patch_additions(patch_text: str) -> SecurityAuditResult:
    """Scan added lines inside a unified git diff for forbidden imports, calls, or secrets."""
    hunks: list[list[str]] = []
    current_hunk: list[str] = []
    for line in patch_text.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            current_hunk.append(line[1:])
        else:
            if current_hunk:
                hunks.append(current_hunk)
                current_hunk = []
    if current_hunk:
        hunks.append(current_hunk)

    if not hunks:
        return SecurityAuditResult(passed=True)

    violations: list[str] = []
    all_added_text = "\n".join(line for hunk in hunks for line in hunk)
    for label, pattern in _SECRET_LITERAL_PATTERNS:
        if pattern.search(all_added_text):
            violations.append(
                f"Potential hardcoded credential ({label}) found in <solution.patch:+lines>."
            )

    for hunk in hunks:
        dedented = _dedent_safely(hunk)
        candidate_src = "\n".join(dedented) + "\n"
        parsed = False
        for candidate in (
            candidate_src,
            "def _patch_fragment_check():\n" + "\n".join(f"    {line}" for line in dedented) + "\n",
        ):
            try:
                ast.parse(candidate)
                res = audit_python_source(
                    candidate,
                    filename="<solution.patch:+lines>",
                    require_tests=False,
                )
                violations.extend(v for v in res.violations if v not in violations)
                parsed = True
                break
            except SyntaxError:
                continue

        if not parsed:
            # Partial block fragment (e.g. a lone elif/else branch): check lines individually.
            for raw_line in dedented:
                stripped = raw_line.strip()
                if not stripped or stripped.startswith("#"):
                    continue
                for mod in _FORBIDDEN_MODULES:
                    if re.search(rf"^\s*(?:import|from)\s+{re.escape(mod)}\b", stripped):
                        msg = f"Forbidden module import {mod!r} in patch addition."
                        if msg not in violations:
                            violations.append(msg)
                for call_name in _FORBIDDEN_CALLS:
                    if re.search(rf"\b{re.escape(call_name)}\s*\(", stripped):
                        msg = f"Forbidden builtin call {call_name}() in patch addition."
                        if msg not in violations:
                            violations.append(msg)

    return SecurityAuditResult(passed=len(violations) == 0, violations=violations)


def _dedent_safely(lines: list[str]) -> list[str]:
    non_empty = [line for line in lines if line.strip()]
    if not non_empty:
        return lines
    min_indent = min(len(line) - len(line.lstrip(" ")) for line in non_empty)
    return [line[min_indent:] if len(line) >= min_indent else line for line in lines]


def _check_call_node(node: ast.Call) -> list[str]:
    issues: list[str] = []
    if isinstance(node.func, ast.Name) and node.func.id in _FORBIDDEN_CALLS:
        issues.append(f"Forbidden builtin call {node.func.id}() at line {node.lineno}.")
    elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
        pair = (node.func.value.id, node.func.attr)
        if pair in _FORBIDDEN_ATTR_CALLS:
            issues.append(
                f"Forbidden call {pair[0]}.{pair[1]}() at line {node.lineno}."
            )
        if pair[0] == "subprocess":
            for kw in node.keywords:
                if (
                    kw.arg == "shell"
                    and isinstance(kw.value, ast.Constant)
                    and kw.value.value is True
                ):
                    issues.append(
                        f"subprocess(..., shell=True) is forbidden at line {node.lineno}."
                    )
    return issues


def _is_pytest_raises_or_warns(node: ast.Call) -> bool:
    if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
        return node.func.value.id == "pytest" and node.func.attr in {"raises", "warns"}
    return False


def _is_unconditional_pytest_skip(node: ast.Call) -> bool:
    if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
        return node.func.value.id == "pytest" and node.func.attr in {"skip", "xfail"}
    return False
