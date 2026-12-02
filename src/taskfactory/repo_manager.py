"""Git repository cloning, commit pinning, isolated worktrees, and baseline pytest runner."""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from taskfactory.config import FactoryConfig, build_sanitized_env


def _remove_readonly(func, path: str, _exc: BaseException) -> None:
    """Clear Windows read-only attribute on .git object files before deleting."""
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _rmtree_force(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, onexc=_remove_readonly)

_STABLE_SEMVER_TAG_RE = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
_PYTEST_SUMMARY_RE = re.compile(
    r"(?:(?P<failed>\d+)\s+failed,\s*)?(?P<passed>\d+)\s+passed"
)


@dataclass(frozen=True)
class PinnedCommit:
    """Resolved stable commit metadata for the starter repository."""

    tag: str | None
    commit_sha: str
    repo_dir: Path


@dataclass(frozen=True)
class BaselineTestResult:
    """Summary of running the repository's existing pytest suite at base_commit."""

    commit_sha: str
    passed: int
    failed: int
    return_code: int
    duration_sec: float
    output_tail: str

    @property
    def ok(self) -> bool:
        return self.return_code == 0 and self.failed == 0 and self.passed > 0


class RepoManager:
    """Manages clean clones, stable commit resolution, isolated worktrees, and baseline tests."""

    def __init__(self, config: FactoryConfig):
        self.config = config

    def _run_git(
        self,
        args: list[str],
        cwd: Path | None = None,
        timeout_sec: int = 120,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            cwd=cwd,
            env=build_sanitized_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            check=True,
        )

    def ensure_cloned(self, refresh: bool = False) -> Path:
        """Clone the starter repository into the workspace cache if not already present."""
        self.config.ensure_directories()
        cache_dir = self.config.repo_cache_dir
        if (cache_dir / ".git").is_dir():
            if refresh:
                self._run_git(["fetch", "--tags", "--prune"], cwd=cache_dir)
            return cache_dir

        if cache_dir.exists():
            _rmtree_force(cache_dir)

        self._run_git(
            ["clone", "--tags", self.config.repo_url, str(cache_dir)],
            timeout_sec=180,
        )
        return cache_dir

    def is_clean(self, repo_dir: Path) -> bool:
        """Return True only if git working tree has zero modified or untracked files."""
        proc = self._run_git(["status", "--porcelain"], cwd=repo_dir)
        return proc.stdout.strip() == ""

    def list_stable_release_tags(self, repo_dir: Path) -> list[str]:
        """Return stable X.Y.Z release tags sorted newest-first (ignoring pre-releases)."""
        proc = self._run_git(["tag", "--list"], cwd=repo_dir)
        parsed: list[tuple[tuple[int, int, int], str]] = []
        for raw_tag in proc.stdout.splitlines():
            tag = raw_tag.strip()
            match = _STABLE_SEMVER_TAG_RE.match(tag)
            if match:
                version_tuple = (
                    int(match.group(1)),
                    int(match.group(2)),
                    int(match.group(3)),
                )
                parsed.append((version_tuple, tag))
        parsed.sort(key=lambda item: item[0], reverse=True)
        return [tag for _, tag in parsed]

    def resolve_stable_commit(
        self,
        repo_dir: Path,
        tag_or_ref: str | None = None,
    ) -> PinnedCommit:
        """Resolve a stable release tag (or explicit ref) to its 40-char commit SHA."""
        chosen_tag = tag_or_ref or self.config.target_tag
        if chosen_tag is None:
            stable_tags = self.list_stable_release_tags(repo_dir)
            if stable_tags:
                chosen_tag = stable_tags[0]

        ref = chosen_tag if chosen_tag is not None else "HEAD"
        proc = self._run_git(["rev-parse", f"{ref}^{{commit}}"], cwd=repo_dir)
        commit_sha = proc.stdout.strip().lower()
        if not re.fullmatch(r"[0-9a-f]{40}", commit_sha):
            raise RuntimeError(f"Expected 40-char commit SHA, got {commit_sha!r}")

        return PinnedCommit(tag=chosen_tag, commit_sha=commit_sha, repo_dir=repo_dir)

    def create_isolated_checkout(
        self,
        source_repo: Path,
        commit_sha: str,
        dest_dir: Path,
        *,
        overwrite: bool = True,
    ) -> Path:
        """Create a clean, isolated local clone checked out at commit_sha.

        Uses a detached local clone so the cached repository is never mutated.
        """
        if not self.is_clean(source_repo):
            raise RuntimeError(
                f"Source repository at {source_repo} is dirty; refusing to branch from modified state."
            )
        if dest_dir.exists():
            if not overwrite:
                raise FileExistsError(f"Destination already exists: {dest_dir}")
            _rmtree_force(dest_dir)

        dest_dir.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source_repo, dest_dir, symlinks=True)
        self._run_git(["checkout", "--detach", commit_sha], cwd=dest_dir)
        self._run_git(["reset", "--hard", commit_sha], cwd=dest_dir)
        self._run_git(["clean", "-fdx"], cwd=dest_dir)
        if not self.is_clean(dest_dir):
            raise RuntimeError(f"Isolated checkout at {dest_dir} is unexpectedly dirty.")
        return dest_dir

    def ensure_repo_venv(self, checkout_dir: Path, recreate: bool = False) -> Path:
        """Create an isolated virtualenv for running target repository tests."""
        venv_dir = self.config.repo_venv_dir
        python_exe = _venv_python_path(venv_dir)
        if recreate and venv_dir.exists():
            _rmtree_force(venv_dir)

        if not python_exe.is_file():
            subprocess.run(
                [
                    "uv",
                    "venv",
                    "--python",
                    sys.executable,
                    str(venv_dir),
                ],
                env=build_sanitized_env(),
                capture_output=True,
                text=True,
                check=True,
            )
            subprocess.run(
                [
                    "uv",
                    "pip",
                    "install",
                    "--python",
                    str(python_exe),
                    "pytest",
                    "pytest-cov",
                ],
                env=build_sanitized_env(),
                capture_output=True,
                text=True,
                check=True,
                timeout=180,
            )

        # Install the isolated checkout in editable mode into the target venv.
        subprocess.run(
            [
                "uv",
                "pip",
                "install",
                "--python",
                str(python_exe),
                "--no-deps",
                "-e",
                str(checkout_dir),
            ],
            env=build_sanitized_env(),
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        )
        return python_exe

    def verify_baseline_pytest(
        self,
        checkout_dir: Path,
        commit_sha: str,
        timeout_sec: int = 180,
    ) -> BaselineTestResult:
        """Run the full existing pytest suite on an isolated clean checkout."""
        if not self.is_clean(checkout_dir):
            raise RuntimeError(
                f"Checkout at {checkout_dir} has uncommitted modifications."
            )

        python_exe = self.ensure_repo_venv(checkout_dir)
        started = time.perf_counter()
        proc = subprocess.run(
            [str(python_exe), "-m", "pytest", "-q"],
            cwd=checkout_dir,
            env=build_sanitized_env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
        )
        duration = round(time.perf_counter() - started, 2)
        combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part)
        passed, failed = _parse_pytest_counts(combined)
        tail = "\n".join(combined.splitlines()[-15:])
        return BaselineTestResult(
            commit_sha=commit_sha,
            passed=passed,
            failed=failed,
            return_code=proc.returncode,
            duration_sec=duration,
            output_tail=tail,
        )


def _venv_python_path(venv_dir: Path) -> Path:
    if sys.platform == "win32":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _parse_pytest_counts(output: str) -> tuple[int, int]:
    matches = list(_PYTEST_SUMMARY_RE.finditer(output))
    if not matches:
        return 0, 0
    last = matches[-1]
    passed = int(last.group("passed") or 0)
    failed = int(last.group("failed") or 0)
    return passed, failed
