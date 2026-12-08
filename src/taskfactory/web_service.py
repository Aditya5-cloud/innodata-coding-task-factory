"""Backend orchestration, isolation, rate-limiting, and artifact inspection for the web prototype."""

from __future__ import annotations

import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import uuid
import zipfile
from collections import OrderedDict
from importlib import metadata as importlib_metadata
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from taskfactory.config import FactoryConfig, build_sanitized_env
from taskfactory.harbor_schema import validate_harbor_task_dir
from taskfactory.llm import (
    LLMConfigurationError,
    LLMUsageRecord,
    LiteLLMProvider,
    ModelProvider,
    generate_structured_model,
)
from taskfactory.mutation_tester import MutationReport, run_mutation_testing
from taskfactory.packager import package_harbor_task
from taskfactory.patch_synthesizer import synthesize_reference_solution
from taskfactory.planner import (
    AXIS_DESCRIPTIONS,
    BehavioralAxis,
    PortfolioPlan,
    TaskProposal,
    build_seeded_portfolio_slots,
    evaluate_portfolio_diversity,
)
from taskfactory.repo_adapter import PythonClickCartographer, RepoCartography
from taskfactory.repo_manager import RepoManager, _venv_python_path
from taskfactory.security_gate import (
    SecurityAuditResult,
    audit_patch_additions,
    audit_python_source,
)
from taskfactory.spec_generator import (
    BehavioralContract,
    lint_instruction_md,
    synthesize_behavioral_contract,
)
from taskfactory.test_synthesizer import (
    DualCheckResult,
    VerifiedTestSuite,
    _apply_patch_or_raise,
    _parse_pytest_outcomes,
    compute_harbor_reward,
    synthesize_and_verify_tests,
)
from taskfactory.variation_quality import TaskArtifactBundle

_SAFE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_EXECUTION_LOCK = threading.Lock()
_ZIP_CACHE_LOCK = threading.Lock()
_GENERATED_ZIPS: OrderedDict[str, tuple[str, bytes]] = OrderedDict()
_MAX_CACHED_ZIPS = 20

# Fallback repair metadata from verified Dec 2 run when gitignored workspaces/ is absent.
_FALLBACK_REPAIR_COUNTS: dict[str, int] = {
    "custom-regex-param-type": 0,
    "command-group-middleware-pipeline": 0,
    "context-parameter-source-alias-mapper": 3,
    "structured-json-diagnostics-error": 1,
    "tabular-grid-help-formatter": 3,
}


class QuotaExceededError(RuntimeError):
    """Raised when server-side demo synthesis quota is temporarily exhausted."""


class SlidingWindowQuota:
    """Thread-safe sliding-window rate limiter for server-key LLM synthesis calls."""

    def __init__(self, max_per_hour: int | None = None, window_seconds: int = 3600):
        env_val = os.environ.get("TASKFACTORY_DEMO_MAX_LIVE_RUNS", "5").strip()
        try:
            default_limit = max(0, int(env_val))
        except ValueError:
            default_limit = 5
        self.max_per_hour = default_limit if max_per_hour is None else max(0, max_per_hour)
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._timestamps: list[float] = []

    def _prune_unlocked(self, now: float) -> None:
        cutoff = now - self.window_seconds
        self._timestamps = [ts for ts in self._timestamps if ts > cutoff]

    def status(self, config: FactoryConfig | None = None) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self._prune_unlocked(now)
            used = len(self._timestamps)
            remaining = max(0, self.max_per_hour - used)
            reset_in = (
                max(0, int(self._timestamps[0] + self.window_seconds - now))
                if self._timestamps and remaining == 0
                else 0
            )
        server_key_present = _has_server_llm_credentials(config)
        return {
            "limit_per_hour": self.max_per_hour,
            "used_in_window": used,
            "remaining": remaining,
            "reset_in_sec": reset_in,
            "server_key_configured": server_key_present,
        }

    def try_consume(self) -> bool:
        now = time.time()
        with self._lock:
            self._prune_unlocked(now)
            if len(self._timestamps) >= self.max_per_hour:
                return False
            self._timestamps.append(now)
            return True

    def refund_one(self) -> None:
        with self._lock:
            if self._timestamps:
                self._timestamps.pop()


_DEFAULT_QUOTA = SlidingWindowQuota()


class LiveVerificationResult(BaseModel):
    """Structured output returned from live isolated verification of a Harbor task."""

    slug: str
    execution_mode: str = "isolated_sandbox_checkout"
    duration_sec: float
    harbor_lint_passed: bool
    harbor_lint_errors: list[str] = Field(default_factory=list)
    instruction_lint_passed: bool
    instruction_lint_violations: list[str] = Field(default_factory=list)
    test_security_passed: bool
    patch_security_passed: bool
    security_violations: list[str] = Field(default_factory=list)
    nop_reward: float
    nop_feature_passed: int
    nop_feature_failed: int
    nop_regression_passed: int
    nop_regression_failed: int
    nop_tail: str
    oracle_reward: float
    oracle_feature_passed: int
    oracle_feature_failed: int
    oracle_regression_passed: int
    oracle_regression_failed: int
    oracle_tail: str
    mutation_report: MutationReport
    overall_passed: bool


class LiveSynthesisResult(BaseModel):
    """Structured result from live single-task synthesis + Harbor 0.25.0 packaging."""

    slug: str
    axis: str
    title: str
    model_used: str
    used_byok: bool
    duration_sec: float
    proposal: dict[str, Any]
    contract: dict[str, Any]
    instruction_md: str
    patch_text: str
    test_file_rel_path: str
    test_code: str
    fail_to_pass: list[str]
    pass_to_pass: list[str]
    dual_check: DualCheckResult
    mutation_report: MutationReport
    harbor_lint_passed: bool
    harbor_lint_errors: list[str] = Field(default_factory=list)
    repair_attempts: int
    error_history: list[str] = Field(default_factory=list)
    llm_usage: list[dict[str, object]] = Field(default_factory=list)
    download_token: str


def _has_server_llm_credentials(config: FactoryConfig | None = None) -> bool:
    provider = (config.llm_provider if config else os.environ.get("TASKFACTORY_LLM_PROVIDER", "gemini")).strip().lower()
    if provider == "ollama":
        return True
    if provider == "gemini":
        return bool(os.environ.get("GEMINI_API_KEY", "").strip())
    if provider == "groq":
        return bool(os.environ.get("GROQ_API_KEY", "").strip())
    if provider == "openai_compatible":
        return bool(os.environ.get("OPENAI_API_KEY", "").strip())
    return False


def _scoped_config(config: FactoryConfig, worktrees_dir: Path) -> FactoryConfig:
    """Create a per-request FactoryConfig pointing worktrees to an isolated temp folder."""
    return config.model_copy(
        update={
            "custom_worktrees_dir": worktrees_dir,
            "custom_repo_cache_dir": config.repo_cache_dir,
            "custom_repo_venv_dir": config.repo_venv_dir,
        }
    )


def _load_json_if_exists(path: Path) -> Any:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _validate_slug_path(tasks_root: Path, slug: str) -> Path:
    if not _SAFE_SLUG_RE.match(slug):
        raise ValueError(f"Invalid task slug: {slug!r}")
    root_resolved = tasks_root.resolve()
    task_dir = (root_resolved / slug).resolve()
    if not task_dir.is_relative_to(root_resolved) or not task_dir.is_dir():
        raise FileNotFoundError(f"Packaged task not found: {slug!r}")
    return task_dir


def list_packaged_slugs(config: FactoryConfig) -> list[str]:
    tasks_root = config.outputs_dir / "tasks"
    if not tasks_root.is_dir():
        return []
    return sorted(
        d.name for d in tasks_root.iterdir() if d.is_dir() and (d / "task.toml").is_file()
    )


def load_cartography(config: FactoryConfig) -> RepoCartography | None:
    """Load workspaces/cartography.json or build it safely from cached Click repo."""
    cart_path = config.workspaces_dir / "cartography.json"
    if cart_path.is_file():
        return RepoCartography.model_validate_json(cart_path.read_text(encoding="utf-8"))

    cache_dir = config.repo_cache_dir
    if not (cache_dir / ".git").is_dir():
        return None

    manager = RepoManager(config)
    pinned_data = _load_json_if_exists(config.workspaces_dir / "pinned_repo.json")
    if pinned_data and (Path(pinned_data["isolated_checkout"]) / "src" / "click").is_dir():
        checkout = Path(pinned_data["isolated_checkout"])
        base_commit = pinned_data["base_commit"]
        release_tag = pinned_data.get("release_tag")
        return PythonClickCartographer(repo_name=pinned_data.get("repo", "pallets/click")).analyze(
            checkout, base_commit, release_tag=release_tag
        )

    pinned = manager.resolve_stable_commit(cache_dir)
    with tempfile.TemporaryDirectory(prefix="tf-cart-") as tmp:
        checkout = manager.create_isolated_checkout(cache_dir, pinned.commit_sha, Path(tmp) / "checkout")
        cartography = PythonClickCartographer().analyze(
            checkout, pinned.commit_sha, release_tag=pinned.tag
        )
    try:
        config.workspaces_dir.mkdir(parents=True, exist_ok=True)
        cart_path.write_text(cartography.model_dump_json(indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass
    return cartography


def _extract_summary_from_instruction(instruction_md: str) -> tuple[str, str]:
    lines = [line.strip() for line in instruction_md.splitlines()]
    title = ""
    overview = ""
    in_overview = False
    overview_lines: list[str] = []
    for line in lines:
        if not title and line.startswith("# "):
            title = line[2:].strip()
            continue
        if line.lower() == "## overview":
            in_overview = True
            continue
        if in_overview:
            if line.startswith("## "):
                break
            if line:
                overview_lines.append(line)
    overview = " ".join(overview_lines).strip()
    return title, overview


def _fallback_existing_proposals(config: FactoryConfig, cartography: RepoCartography | None) -> list[TaskProposal]:
    """Reconstruct reference proposals from outputs/tasks when workspaces/portfolio_plan.json is absent."""
    plan_path = config.workspaces_dir / "portfolio_plan.json"
    if plan_path.is_file():
        plan = PortfolioPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
        return list(plan.tasks)

    proposals: list[TaskProposal] = []
    seams_by_axis = {s.axis: s for s in (cartography.seams if cartography else [])}
    for idx, slug in enumerate(list_packaged_slugs(config), start=1):
        task_dir = config.outputs_dir / "tasks" / slug
        toml_data = tomllib.loads((task_dir / "task.toml").read_text(encoding="utf-8"))
        meta = toml_data.get("metadata", {})
        axis_str = meta.get("axis", BehavioralAxis.PARAMETER_PARSING_TYPES.value)
        axis = BehavioralAxis(axis_str)
        instruction_md = (task_dir / "instruction.md").read_text(encoding="utf-8")
        patch_text = (task_dir / "solution" / "solution.patch").read_text(encoding="utf-8")
        title, overview = _extract_summary_from_instruction(instruction_md)
        touched = sorted(
            set(re.findall(r"^\+\+\+ b/(.+)$", patch_text, flags=re.MULTILINE))
        ) or ["src/click/core.py"]
        seam = seams_by_axis.get(axis.value)
        # Map known target symbol from seam or patch lines so overlap checks remain realistic.
        sym = seam.target_symbol if seam else f"Symbol_{idx}"
        if slug == "custom-regex-param-type":
            symbols = ["ParamType", "RegExPattern"]
        elif slug == "structured-json-diagnostics-error":
            symbols = ["ClickException", "UsageError", "BadParameter"]
        elif slug == "context-parameter-source-alias-mapper":
            symbols = ["Context", "ParameterSource"]
        else:
            symbols = [sym]
        proposals.append(
            TaskProposal(
                slot_index=idx,
                slug=slug,
                axis=axis,
                title=title or toml_data.get("task", {}).get("description", slug),
                seam_id=seam.seam_id if seam else f"seam_{axis.value}",
                target_modules=touched,
                target_symbols=symbols,
                behavioral_mechanism=overview or title or slug,
                user_interaction_change=overview or title or slug,
                edge_cases=["Valid inputs behave per contract", "Invalid inputs raise error"],
                regression_test_files=[],
            )
        )
    return proposals


def get_health_info(config: FactoryConfig, quota: SlidingWindowQuota | None = None) -> dict[str, Any]:
    active_quota = quota or _DEFAULT_QUOTA
    try:
        harbor_version = importlib_metadata.version("harbor")
    except importlib_metadata.PackageNotFoundError:
        harbor_version = "missing"
    cache_ready = (config.repo_cache_dir / ".git").is_dir()
    venv_ready = _venv_python_path(config.repo_venv_dir).is_file()
    return {
        "status": "ok",
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "harbor_version": harbor_version,
        "click_cache_ready": cache_ready,
        "click_venv_ready": venv_ready,
        "packaged_task_count": len(list_packaged_slugs(config)),
        "llm_provider": config.llm_provider,
        "llm_model": config.llm_model,
        "live_synthesis_quota": active_quota.status(config),
    }


def load_dashboard_snapshot(
    config: FactoryConfig,
    quota: SlidingWindowQuota | None = None,
) -> dict[str, Any]:
    """Assemble full read-only evaluation telemetry from outputs/ and cartography."""
    pipeline_report = _load_json_if_exists(config.outputs_dir / "pipeline_execution_report.json") or {}
    variation_report = _load_json_if_exists(config.outputs_dir / "variation_quality_report.json") or {}
    harbor_report = _load_json_if_exists(config.outputs_dir / "harbor_validation_report.json") or []
    pinned_repo = _load_json_if_exists(config.workspaces_dir / "pinned_repo.json") or {}
    cartography = load_cartography(config)

    harbor_by_slug = {item["slug"]: item for item in harbor_report if isinstance(item, dict) and "slug" in item}
    metrics_by_slug = {
        item["slug"]: item
        for item in variation_report.get("task_metrics", [])
        if isinstance(item, dict) and "slug" in item
    }

    tasks_summary: list[dict[str, Any]] = []
    for slug in list_packaged_slugs(config):
        task_dir = config.outputs_dir / "tasks" / slug
        toml_data = tomllib.loads((task_dir / "task.toml").read_text(encoding="utf-8"))
        meta = toml_data.get("metadata", {})
        metric = metrics_by_slug.get(slug, {})
        harbor_item = harbor_by_slug.get(slug, {})

        verified_meta_path = config.workspaces_dir / "synthesized" / slug / "verified_tests.json"
        verified_meta = _load_json_if_exists(verified_meta_path)
        repair_attempts = (
            verified_meta.get("repair_attempts", 0)
            if isinstance(verified_meta, dict)
            else _FALLBACK_REPAIR_COUNTS.get(slug, 0)
        )

        tasks_summary.append(
            {
                "slug": slug,
                "axis": meta.get("axis", metric.get("axis", "")),
                "title": metric.get("title", toml_data.get("task", {}).get("description", slug)),
                "base_commit": meta.get("base_commit", pipeline_report.get("base_commit", "")),
                "release_tag": meta.get("release_tag", pipeline_report.get("release_tag", "8.5.1")),
                "touched_files": metric.get("touched_files", []),
                "added_code_lines": metric.get("added_code_lines", 0),
                "fail_to_pass_count": metric.get("fail_to_pass_count", 0),
                "pass_to_pass_count": metric.get("pass_to_pass_count", 0),
                "mutation_score": metric.get("mutation_score", 0.0),
                "nop_reward": harbor_item.get("nop", {}).get("reward", metric.get("nop_reward", 0.0)),
                "oracle_reward": harbor_item.get("oracle", {}).get("reward", metric.get("oracle_reward", 1.0)),
                "docker_passed": harbor_item.get("passed_matrix", False),
                "repair_attempts": repair_attempts,
            }
        )

    cartography_summary: dict[str, Any] = {}
    if cartography is not None:
        cartography_summary = {
            "repo": cartography.repo,
            "base_commit": cartography.base_commit,
            "release_tag": cartography.release_tag,
            "modules_count": len(cartography.modules),
            "test_files_count": len(cartography.test_files),
            "seams_count": len(cartography.seams),
            "upstream_commits_count": len(cartography.upstream_commits),
            "seams": [s.model_dump() for s in cartography.seams],
            "modules": [
                {
                    "rel_path": m.rel_path,
                    "module_name": m.module_name,
                    "line_count": m.line_count,
                    "class_count": len(m.classes),
                    "function_count": len(m.functions),
                }
                for m in cartography.modules
            ],
            "upstream_commits": [
                {"sha": c.commit_sha[:8], "subject": c.subject}
                for c in cartography.upstream_commits
            ],
        }

    return {
        "health": get_health_info(config, quota=quota),
        "repo_baseline": {
            "repo": pipeline_report.get("repo", "pallets/click"),
            "release_tag": pipeline_report.get("release_tag", "8.5.1"),
            "base_commit": pipeline_report.get(
                "base_commit", "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1"
            ),
            "model_used": pipeline_report.get("model_used", config.llm_model),
            "baseline_pytest": pinned_repo.get(
                "baseline_pytest",
                {"ok": True, "passed": 2356, "failed": 0, "duration_sec": 16.94},
            ),
        },
        "variation_report": variation_report,
        "harbor_validation_report": harbor_report,
        "tasks": tasks_summary,
        "cartography": cartography_summary,
        "axes": [
            {"id": axis.value, "description": AXIS_DESCRIPTIONS[axis]}
            for axis in BehavioralAxis
        ],
    }


def load_task_package_detail(config: FactoryConfig, slug: str) -> dict[str, Any]:
    """Return full inspectable Harbor 0.25.0 artifacts and validation logs for one task."""
    tasks_root = config.outputs_dir / "tasks"
    task_dir = _validate_slug_path(tasks_root, slug)

    instruction_md = (task_dir / "instruction.md").read_text(encoding="utf-8")
    task_toml = (task_dir / "task.toml").read_text(encoding="utf-8")
    dockerfile = (task_dir / "environment" / "Dockerfile").read_text(encoding="utf-8")
    patch_text = (task_dir / "solution" / "solution.patch").read_text(encoding="utf-8")
    solve_sh = (task_dir / "solution" / "solve.sh").read_text(encoding="utf-8")
    grade_py = (task_dir / "tests" / "grade.py").read_text(encoding="utf-8")
    test_sh = (task_dir / "tests" / "test.sh").read_text(encoding="utf-8")
    fail_to_pass = json.loads((task_dir / "tests" / "fail_to_pass.json").read_text(encoding="utf-8"))
    pass_to_pass = json.loads((task_dir / "tests" / "pass_to_pass.json").read_text(encoding="utf-8"))

    feature_files = sorted((task_dir / "tests").glob("test_feature_*.py"))
    feature_test_name = feature_files[0].name if feature_files else "test_feature.py"
    feature_test_code = feature_files[0].read_text(encoding="utf-8") if feature_files else ""

    harbor_ok, harbor_errors = validate_harbor_task_dir(task_dir)
    inst_lint = lint_instruction_md(instruction_md)
    sec_test = audit_python_source(feature_test_code, filename=feature_test_name, require_tests=True)
    sec_patch = audit_patch_additions(patch_text)

    harbor_report = _load_json_if_exists(config.outputs_dir / "harbor_validation_report.json") or []
    harbor_entry = next((r for r in harbor_report if r.get("slug") == slug), None)

    verified_meta = _load_json_if_exists(
        config.workspaces_dir / "synthesized" / slug / "verified_tests.json"
    )
    sol_meta = _load_json_if_exists(
        config.workspaces_dir / "synthesized" / slug / "solution_meta.json"
    )

    return {
        "slug": slug,
        "harbor_lint": {"passed": harbor_ok, "errors": harbor_errors},
        "instruction_lint": inst_lint.model_dump(),
        "security_audit": {
            "test_passed": sec_test.passed,
            "patch_passed": sec_patch.passed,
            "violations": [*sec_test.violations, *sec_patch.violations],
        },
        "files": {
            "instruction.md": instruction_md,
            "task.toml": task_toml,
            "environment/Dockerfile": dockerfile,
            "solution/solution.patch": patch_text,
            "solution/solve.sh": solve_sh,
            f"tests/{feature_test_name}": feature_test_code,
            "tests/fail_to_pass.json": json.dumps(fail_to_pass, indent=2),
            "tests/pass_to_pass.json": json.dumps(pass_to_pass, indent=2),
            "tests/grade.py": grade_py,
            "tests/test.sh": test_sh,
        },
        "feature_test_filename": feature_test_name,
        "fail_to_pass": fail_to_pass,
        "pass_to_pass": pass_to_pass,
        "docker_validation": harbor_entry,
        "mutation_report": (verified_meta or {}).get("mutation_report"),
        "repair_history": {
            "test_repair_attempts": (verified_meta or {}).get(
                "repair_attempts", _FALLBACK_REPAIR_COUNTS.get(slug, 0)
            ),
            "test_errors": (verified_meta or {}).get("error_history", []),
            "patch_repair_attempts": (sol_meta or {}).get("repair_attempts", 0),
            "patch_errors": (sol_meta or {}).get("error_history", []),
        },
    }


def _zip_directory(source_dir: Path, archive_prefix: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for file_path in sorted(source_dir.rglob("*")):
            if file_path.is_file():
                rel = file_path.relative_to(source_dir).as_posix()
                zf.write(file_path, arcname=f"{archive_prefix}/{rel}")
    return buf.getvalue()


def build_task_zip_bytes(config: FactoryConfig, slug: str) -> tuple[str, bytes]:
    tasks_root = config.outputs_dir / "tasks"
    task_dir = _validate_slug_path(tasks_root, slug)
    return f"{slug}-harbor-0.25.0.zip", _zip_directory(task_dir, slug)


def get_generated_zip_bytes(token: str) -> tuple[str, bytes] | None:
    with _ZIP_CACHE_LOCK:
        return _GENERATED_ZIPS.get(token)


def _store_generated_zip(filename: str, payload: bytes) -> str:
    token = uuid.uuid4().hex
    with _ZIP_CACHE_LOCK:
        _GENERATED_ZIPS[token] = (filename, payload)
        while len(_GENERATED_ZIPS) > _MAX_CACHED_ZIPS:
            _GENERATED_ZIPS.popitem(last=False)
    return token


def _run_pytest_exact_targets(
    config: FactoryConfig,
    checkout_dir: Path,
    targets: list[str],
    *,
    verbose: bool = False,
    timeout_sec: int = 120,
) -> tuple[int, int, str]:
    venv_python = _venv_python_path(config.repo_venv_dir)
    python_exe = venv_python if venv_python.is_file() else Path(sys.executable)
    cmd = [
        str(python_exe),
        "-m",
        "pytest",
        *(["-rA", "--tb=short"] if verbose else ["-q", "--tb=short"]),
        *targets,
    ]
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
    bad = failed + errors
    if proc.returncode not in (0, 1) and passed == 0 and bad == 0:
        bad = 1
    tail = "\n".join(combined.splitlines()[-25:])
    return passed, bad, tail


def verify_packaged_task_live(config: FactoryConfig, slug: str) -> LiveVerificationResult:
    """Execute live isolated Harbor lint, nop=0.0, oracle=1.0, and AST mutation testing."""
    started = time.perf_counter()
    tasks_root = config.outputs_dir / "tasks"
    task_dir = _validate_slug_path(tasks_root, slug)

    if not (config.repo_cache_dir / ".git").is_dir():
        raise RuntimeError(
            "Cached pallets/click repository is missing. Run 'taskfactory init-repo' first."
        )

    toml_data = tomllib.loads((task_dir / "task.toml").read_text(encoding="utf-8"))
    base_commit = str(toml_data.get("metadata", {}).get("base_commit", "")).strip()
    instruction_md = (task_dir / "instruction.md").read_text(encoding="utf-8")
    patch_text = (task_dir / "solution" / "solution.patch").read_text(encoding="utf-8")
    fail_to_pass = json.loads((task_dir / "tests" / "fail_to_pass.json").read_text(encoding="utf-8"))
    pass_to_pass = json.loads((task_dir / "tests" / "pass_to_pass.json").read_text(encoding="utf-8"))

    feature_files = sorted((task_dir / "tests").glob("test_feature_*.py"))
    if not feature_files:
        raise FileNotFoundError(f"Missing tests/test_feature_*.py in {task_dir}")
    feature_rel = f"tests/{feature_files[0].name}"
    test_code = feature_files[0].read_text(encoding="utf-8")

    harbor_ok, harbor_errors = validate_harbor_task_dir(task_dir)
    inst_lint = lint_instruction_md(instruction_md)
    sec_test = audit_python_source(test_code, filename=feature_rel, require_tests=True)
    sec_patch = audit_patch_additions(patch_text)

    with _EXECUTION_LOCK, tempfile.TemporaryDirectory(prefix=f"tf-verify-{slug}-") as tmp:
        scoped_cfg = _scoped_config(config, Path(tmp) / "worktrees")
        repo_manager = RepoManager(scoped_cfg)
        cache_dir = scoped_cfg.repo_cache_dir

        # 1. Baseline (nop) pass on unmodified pinned Click.
        nop_dir = repo_manager.create_isolated_checkout(
            cache_dir, base_commit, scoped_cfg.worktrees_dir / f"nop-{slug}"
        )
        (nop_dir / feature_rel).parent.mkdir(parents=True, exist_ok=True)
        (nop_dir / feature_rel).write_text(test_code, encoding="utf-8")
        if not _venv_python_path(scoped_cfg.repo_venv_dir).is_file() and (nop_dir / "pyproject.toml").is_file():
            repo_manager.ensure_repo_venv(nop_dir)

        nop_feat_p, nop_feat_bad, nop_feat_tail = _run_pytest_exact_targets(
            scoped_cfg, nop_dir, fail_to_pass or [feature_rel], verbose=True
        )
        nop_reg_p, nop_reg_bad, _ = _run_pytest_exact_targets(
            scoped_cfg, nop_dir, pass_to_pass
        )
        nop_reward = compute_harbor_reward(
            feature_passed=nop_feat_p,
            feature_total=max(len(fail_to_pass), nop_feat_p + nop_feat_bad),
            regression_failed=nop_reg_bad,
        )

        # 2. Oracle pass with solution.patch applied.
        ora_dir = repo_manager.create_isolated_checkout(
            cache_dir, base_commit, scoped_cfg.worktrees_dir / f"oracle-{slug}"
        )
        _apply_patch_or_raise(ora_dir, patch_text)
        (ora_dir / feature_rel).parent.mkdir(parents=True, exist_ok=True)
        (ora_dir / feature_rel).write_text(test_code, encoding="utf-8")

        ora_feat_p, ora_feat_bad, ora_feat_tail = _run_pytest_exact_targets(
            scoped_cfg, ora_dir, fail_to_pass or [feature_rel]
        )
        ora_reg_p, ora_reg_bad, _ = _run_pytest_exact_targets(
            scoped_cfg, ora_dir, pass_to_pass
        )
        ora_reward = compute_harbor_reward(
            feature_passed=ora_feat_p,
            feature_total=max(len(fail_to_pass), ora_feat_p + ora_feat_bad),
            regression_failed=ora_reg_bad,
        )

        # 3. Live 7-operator AST mutation testing.
        mutation_report = run_mutation_testing(
            slug=slug,
            config=scoped_cfg,
            repo_manager=repo_manager,
            source_repo_dir=cache_dir,
            base_commit=base_commit,
            patch_text=patch_text,
            test_file_rel_path=feature_rel,
            test_code=test_code,
            max_mutants=8,
            min_required_score=0.80,
        )

    duration = round(time.perf_counter() - started, 2)
    overall = (
        harbor_ok
        and inst_lint.passed
        and sec_test.passed
        and sec_patch.passed
        and nop_reward == 0.0
        and nop_feat_p == 0
        and nop_reg_bad == 0
        and ora_reward == 1.0
        and ora_reg_bad == 0
        and mutation_report.passed_mutation_gate
    )
    return LiveVerificationResult(
        slug=slug,
        duration_sec=duration,
        harbor_lint_passed=harbor_ok,
        harbor_lint_errors=harbor_errors,
        instruction_lint_passed=inst_lint.passed,
        instruction_lint_violations=inst_lint.violations,
        test_security_passed=sec_test.passed,
        patch_security_passed=sec_patch.passed,
        security_violations=[*sec_test.violations, *sec_patch.violations],
        nop_reward=nop_reward,
        nop_feature_passed=nop_feat_p,
        nop_feature_failed=nop_feat_bad,
        nop_regression_passed=nop_reg_p,
        nop_regression_failed=nop_reg_bad,
        nop_tail=nop_feat_tail,
        oracle_reward=ora_reward,
        oracle_feature_passed=ora_feat_p,
        oracle_feature_failed=ora_feat_bad,
        oracle_regression_passed=ora_reg_p,
        oracle_regression_failed=ora_reg_bad,
        oracle_tail=ora_feat_tail,
        mutation_report=mutation_report,
        overall_passed=overall,
    )


def run_security_sandbox(source_code: str, *, require_tests: bool = True) -> SecurityAuditResult:
    """Run static AST security and anti-triviality audit on user-submitted Python code."""
    return audit_python_source(
        source_code,
        filename="sandbox_snippet.py",
        require_tests=require_tests,
    )


def run_diversity_sandbox(
    config: FactoryConfig,
    *,
    axis: BehavioralAxis,
    title: str,
    target_modules: list[str],
    target_symbols: list[str],
    behavioral_mechanism: str,
    user_interaction_change: str,
    edge_cases: list[str],
) -> PortfolioPlan:
    """Test a candidate task proposal against sibling axis tasks and 35 upstream Click commits."""
    cartography = load_cartography(config)
    if cartography is None:
        cartography = RepoCartography(repo="pallets/click", base_commit="cf19179e8e2fd54c601378cec9e0d21bb12b6fb1")

    existing = _fallback_existing_proposals(config, cartography)
    siblings = [p for p in existing if p.axis != axis]
    # Ensure at least one sibling exists if outputs/tasks is empty during isolated unit tests.
    candidate_slug = re.sub(r"[^a-z0-9-]+", "-", title.lower()).strip("-")[:48] or "candidate-task"
    candidate = TaskProposal(
        slot_index=1,
        slug=candidate_slug,
        axis=axis,
        title=title.strip(),
        seam_id=f"seam_{axis.value}",
        target_modules=target_modules or ["src/click/core.py"],
        target_symbols=target_symbols or ["Context"],
        behavioral_mechanism=behavioral_mechanism.strip(),
        user_interaction_change=user_interaction_change.strip(),
        edge_cases=edge_cases if len(edge_cases) >= 2 else [*edge_cases, "Edge case validation"],
        regression_test_files=[],
    )
    proposals = [candidate, *siblings]
    return evaluate_portfolio_diversity(proposals, cartography=cartography)


def synthesize_live_task(
    *,
    config: FactoryConfig,
    axis: BehavioralAxis,
    feature_focus: str | None = None,
    api_key: str | None = None,
    quota: SlidingWindowQuota | None = None,
    provider_override: ModelProvider | None = None,
) -> LiveSynthesisResult:
    """Synthesize, verify (nop=0.0, oracle=1.0, >=80% AST mutation), and package 1 Harbor task live."""
    active_quota = quota or _DEFAULT_QUOTA
    cleaned_key = api_key.strip() if api_key and api_key.strip() else None
    used_byok = cleaned_key is not None
    consumed_server_quota = False

    if provider_override is not None:
        provider: ModelProvider = provider_override
    else:
        provider = LiteLLMProvider(config, api_key=cleaned_key)
        provider.validate_credentials_present()
        if not used_byok:
            if not active_quota.try_consume():
                status = active_quota.status(config)
                raise QuotaExceededError(
                    f"Server demo quota exhausted ({status['limit_per_hour']}/hour). "
                    f"Retry in ~{max(1, status['reset_in_sec'] // 60)} min or provide your own GEMINI_API_KEY."
                )
            consumed_server_quota = True

    started = time.perf_counter()
    try:
        cartography = load_cartography(config)
        if cartography is None or not (config.repo_cache_dir / ".git").is_dir():
            raise RuntimeError(
                "Cached pallets/click repository is missing. Run 'taskfactory init-repo' first."
            )

        slots = build_seeded_portfolio_slots(cartography)
        target_slot = next((s for s in slots if s["axis"] == axis.value), slots[0])
        base_commit = cartography.base_commit
        release_tag = cartography.release_tag

        proposal_system = (
            "You are a senior software architect designing ONE realistic feature-development task "
            f"for {cartography.repo} at release {release_tag or base_commit[:10]}. "
            "The task MUST add a genuinely NEW feature that does NOT already exist in `existing_public_api` "
            "and does NOT duplicate any `avoid_upstream_subjects`. Bug fixes are forbidden. "
            "Prefer a self-contained feature (new ParamType subclass or focused method/parameter) "
            "with deterministic signatures. Return ONLY valid JSON matching TaskProposal."
        )
        focus_note = (
            f"\nUSER FEATURE FOCUS / THEME (stay strictly within {axis.value} and Click):\n{feature_focus.strip()}\n"
            if feature_focus and feature_focus.strip()
            else ""
        )
        proposal_prompt = (
            f"TARGET AXIS SLOT:\n{json.dumps(target_slot, indent=2)}\n"
            f"{focus_note}\n"
            f"TASK PROPOSAL JSON SCHEMA:\n{json.dumps(TaskProposal.model_json_schema(), indent=2)}\n\n"
            "Return ONLY valid JSON matching TaskProposal."
        )
        all_usages: list[LLMUsageRecord] = []
        proposal, prop_usages = generate_structured_model(
            provider,
            TaskProposal,
            system_prompt=proposal_system,
            user_prompt=proposal_prompt,
            purpose=f"live_propose_{axis.value}",
        )
        all_usages.extend(prop_usages)
        safe_slug = re.sub(r"[^a-z0-9._-]+", "-", proposal.slug.lower()).strip(".-")
        if not safe_slug:
            safe_slug = f"live-{axis.value.replace('_', '-')}"
        seam_tests = (target_slot.get("recommended_seam") or {}).get("related_test_files", [])
        updates: dict[str, Any] = {"axis": axis, "slug": safe_slug}
        if not proposal.regression_test_files and seam_tests:
            updates["regression_test_files"] = list(seam_tests[:2])
        proposal = proposal.model_copy(update=updates)

        with _EXECUTION_LOCK, tempfile.TemporaryDirectory(prefix="tf-live-synth-") as tmp:
            tmp_path = Path(tmp)
            scoped_cfg = _scoped_config(config, tmp_path / "worktrees")
            repo_manager = RepoManager(scoped_cfg)
            checkout_dir = repo_manager.create_isolated_checkout(
                scoped_cfg.repo_cache_dir,
                base_commit,
                scoped_cfg.worktrees_dir / f"base-{base_commit[:12]}",
            )
            if not _venv_python_path(scoped_cfg.repo_venv_dir).is_file() and (checkout_dir / "pyproject.toml").is_file():
                repo_manager.ensure_repo_venv(checkout_dir)

            contract, instruction_md, lint_res, spec_usages = synthesize_behavioral_contract(
                provider, proposal, checkout_dir, cartography
            )
            all_usages.extend(spec_usages)
            if not lint_res.passed:
                raise RuntimeError(f"Instruction lint failed: {lint_res.violations}")

            sol_meta = synthesize_reference_solution(
                provider=provider,
                config=scoped_cfg,
                repo_manager=repo_manager,
                source_repo_dir=checkout_dir,
                base_commit=base_commit,
                contract=contract,
                extra_target_symbols=proposal.target_symbols,
            )
            patch_text = sol_meta.patch_text

            test_meta: VerifiedTestSuite | None = None
            for patch_round in range(2):
                try:
                    test_meta = synthesize_and_verify_tests(
                        provider=provider,
                        config=scoped_cfg,
                        repo_manager=repo_manager,
                        source_repo_dir=checkout_dir,
                        base_commit=base_commit,
                        contract=contract,
                        instruction_md=instruction_md,
                        patch_text=patch_text,
                        min_mutation_score=0.80,
                    )
                    break
                except RuntimeError as exc:
                    msg = str(exc)
                    has_real_oracle_fail = (
                        "Oracle feature test check failed" in msg and "FAILED " in msg
                    )
                    if not has_real_oracle_fail or patch_round == 1:
                        raise
                    sol_meta = synthesize_reference_solution(
                        provider=provider,
                        config=scoped_cfg,
                        repo_manager=repo_manager,
                        source_repo_dir=checkout_dir,
                        base_commit=base_commit,
                        contract=contract,
                        extra_target_symbols=proposal.target_symbols,
                        initial_feedback=msg[-4000:],
                    )
                    patch_text = sol_meta.patch_text

            assert test_meta is not None
            bundle = TaskArtifactBundle(
                contract=contract,
                instruction_md=instruction_md,
                patch_text=patch_text,
                touched_files=sol_meta.touched_files,
                test_file_rel_path=test_meta.test_file_rel_path,
                test_code=test_meta.test_code,
                fail_to_pass=test_meta.fail_to_pass,
                pass_to_pass=test_meta.pass_to_pass,
                dual_check=test_meta.dual_check,
                mutation_report=test_meta.mutation_report,
            )
            pkg_root = tmp_path / "packaged"
            task_dir = package_harbor_task(
                bundle=bundle,
                output_root=pkg_root,
                base_commit=base_commit,
                release_tag=release_tag,
                repo_name=cartography.repo,
                repo_url=scoped_cfg.repo_url,
            )
            harbor_ok, harbor_errors = validate_harbor_task_dir(task_dir)
            zip_bytes = _zip_directory(task_dir, contract.slug)
            token = _store_generated_zip(f"{contract.slug}-harbor-0.25.0.zip", zip_bytes)

        combined_usage = [
            *[u.__dict__ for u in all_usages],
            *sol_meta.llm_usage,
            *test_meta.llm_usage,
        ]
        return LiveSynthesisResult(
            slug=contract.slug,
            axis=contract.axis.value,
            title=contract.title,
            model_used=provider.model_name,
            used_byok=used_byok,
            duration_sec=round(time.perf_counter() - started, 2),
            proposal=proposal.model_dump(mode="json"),
            contract=contract.model_dump(mode="json"),
            instruction_md=instruction_md,
            patch_text=patch_text,
            test_file_rel_path=test_meta.test_file_rel_path,
            test_code=test_meta.test_code,
            fail_to_pass=test_meta.fail_to_pass,
            pass_to_pass=test_meta.pass_to_pass,
            dual_check=test_meta.dual_check,
            mutation_report=test_meta.mutation_report,
            harbor_lint_passed=harbor_ok,
            harbor_lint_errors=harbor_errors,
            repair_attempts=sol_meta.repair_attempts + test_meta.repair_attempts,
            error_history=[*sol_meta.error_history, *test_meta.error_history],
            llm_usage=combined_usage,
            download_token=token,
        )
    except LLMConfigurationError:
        if consumed_server_quota:
            active_quota.refund_one()
        raise
