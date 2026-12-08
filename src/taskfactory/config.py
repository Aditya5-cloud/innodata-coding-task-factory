"""Configuration and environment sanitization utilities for the Coding Task Factory."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping

from dotenv import load_dotenv
from pydantic import BaseModel, Field

DEFAULT_REPO_URL = "https://github.com/pallets/click.git"

# Environment variables whose names match these fragments are stripped before
# launching any subprocess that executes repository code or generated tests.
_SENSITIVE_KEY_TOKENS = (
    "KEY",
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "PASSWD",
    "AUTH",
    "CREDENTIAL",
    "PRIVATE",
    "COOKIE",
    "SESSION",
)

_SENSITIVE_PREFIXES = (
    "GEMINI_",
    "GROQ_",
    "OPENAI_",
    "ANTHROPIC_",
    "HF_",
    "HUGGINGFACE_",
    "AWS_",
    "AZURE_",
    "GCP_",
    "GOOGLE_",
    "GITHUB_",
    "SUPABASE_",
    "LITELLM_",
    "TASKFACTORY_",
)


class FactoryConfig(BaseModel):
    """Runtime paths and non-secret settings for the task factory."""

    project_root: Path = Field(default_factory=lambda: Path.cwd().resolve())
    repo_url: str = Field(default=DEFAULT_REPO_URL)
    target_tag: str | None = Field(default=None)
    llm_provider: str = Field(default="gemini")
    llm_model: str = Field(default="gemini/gemini-3.5-flash-lite")
    ollama_host: str = Field(default="http://localhost:11434")
    ollama_model: str = Field(default="ollama/qwen2.5-coder:3b")
    custom_worktrees_dir: Path | None = Field(default=None, exclude=True)
    custom_repo_cache_dir: Path | None = Field(default=None, exclude=True)
    custom_repo_venv_dir: Path | None = Field(default=None, exclude=True)

    @property
    def workspaces_dir(self) -> Path:
        return self.project_root / "workspaces"

    @property
    def repo_cache_dir(self) -> Path:
        return self.custom_repo_cache_dir or (self.workspaces_dir / "cache" / "click")

    @property
    def repo_venv_dir(self) -> Path:
        return self.custom_repo_venv_dir or (self.workspaces_dir / "cache" / ".venv-click")

    @property
    def worktrees_dir(self) -> Path:
        return self.custom_worktrees_dir or (self.workspaces_dir / "worktrees")

    @property
    def outputs_dir(self) -> Path:
        return self.project_root / "outputs"

    @property
    def jobs_dir(self) -> Path:
        return self.project_root / "jobs"

    def ensure_directories(self) -> None:
        """Create required local workspace and output directories if missing."""
        for path in (
            self.workspaces_dir,
            self.repo_cache_dir.parent,
            self.worktrees_dir,
            self.outputs_dir,
            self.jobs_dir,
        ):
            path.mkdir(parents=True, exist_ok=True)


def load_factory_config(project_root: Path | None = None) -> FactoryConfig:
    """Load non-secret settings from .env and environment variables."""
    root = (project_root or Path.cwd()).resolve()
    env_file = root / ".env"
    if env_file.is_file():
        load_dotenv(env_file, override=False)

    target_tag = os.environ.get("TASKFACTORY_TARGET_TAG", "").strip() or None
    return FactoryConfig(
        project_root=root,
        repo_url=os.environ.get("TASKFACTORY_REPO_URL", DEFAULT_REPO_URL).strip()
        or DEFAULT_REPO_URL,
        target_tag=target_tag,
        llm_provider=os.environ.get("TASKFACTORY_LLM_PROVIDER", "gemini").strip()
        or "gemini",
        llm_model=os.environ.get(
            "TASKFACTORY_LLM_MODEL", "gemini/gemini-3.5-flash-lite"
        ).strip()
        or "gemini/gemini-3.5-flash-lite",
        ollama_host=os.environ.get("OLLAMA_HOST", "http://localhost:11434").strip()
        or "http://localhost:11434",
        ollama_model=os.environ.get(
            "OLLAMA_MODEL", "ollama/qwen2.5-coder:3b"
        ).strip()
        or "ollama/qwen2.5-coder:3b",
    )


def _is_sensitive_env_var(name: str) -> bool:
    upper = name.upper()
    if any(upper.startswith(prefix) for prefix in _SENSITIVE_PREFIXES):
        return True
    return any(token in upper for token in _SENSITIVE_KEY_TOKENS)


def build_sanitized_env(
    base_env: Mapping[str, str] | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return a clean environment dict with secrets and API keys removed.

    Always use this before running repository code, git hooks, or generated tests
    in child processes so host credentials are never exposed.
    """
    source = os.environ if base_env is None else base_env
    sanitized = {
        key: value
        for key, value in source.items()
        if not _is_sensitive_env_var(key)
    }
    # Prevent Python from importing user-site packages or writing bytecode caches
    # into shared source trees during verification runs, and force UTF-8 I/O so
    # tools like Harbor/Rich never fail on Windows cp1252 consoles.
    sanitized["PYTHONDONTWRITEBYTECODE"] = "1"
    sanitized["PYTHONNOUSERSITE"] = "1"
    sanitized["PYTHONIOENCODING"] = "utf-8"
    sanitized["PYTHONUTF8"] = "1"
    if extra_env:
        sanitized.update(extra_env)
    return sanitized
