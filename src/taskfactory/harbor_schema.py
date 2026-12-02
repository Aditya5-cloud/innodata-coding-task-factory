"""Harbor 0.25.x task schema helpers verified against the installed harbor package."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator

from harbor.cli.lint import _selected_rules
from harbor.lint import lint_task
from harbor.lint.models import LintConfig
from harbor.models.task.config import (
    AgentConfig,
    Author,
    EnvironmentConfig,
    PackageInfo,
    TaskConfig,
    VerifierConfig,
)
from harbor.models.task.task import Task

_SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


class HarborTaskMetadata(BaseModel):
    """Track 1 required task metadata stored under [metadata] in task.toml."""

    repo: str = Field(default="pallets/click")
    repo_url: str = Field(default="https://github.com/pallets/click.git")
    base_commit: str = Field(..., description="Exact 40-char lowercase Git commit SHA.")
    release_tag: str | None = Field(default=None)
    license: str = Field(default="BSD-3-Clause")
    axis: str = Field(..., description="Behavioral variation axis identifier.")
    difficulty: str = Field(default="medium")
    harbor_spec_version: str = Field(default="0.25.0")

    @field_validator("base_commit")
    @classmethod
    def validate_sha40(cls, value: str) -> str:
        normalized = value.strip().lower()
        if not _SHA40_RE.match(normalized):
            raise ValueError(
                f"base_commit must be a 40-character hexadecimal Git SHA, got {value!r}."
            )
        return normalized


class HarborTaskPackageSpec(BaseModel):
    """Structured blueprint that serializes into a valid Harbor 0.25.x task folder."""

    org: str = Field(default="innodata-click")
    slug: str = Field(..., description="Task directory name and package short name.")
    version: str = Field(default="0.1.0")
    description: str = Field(..., min_length=10)
    author_name: str = Field(default="Innodata Track1 TaskFactory")
    keywords: list[str] = Field(default_factory=lambda: ["python", "cli", "click"])
    metadata: HarborTaskMetadata
    verifier_timeout_sec: float = Field(default=300.0, gt=0)
    agent_timeout_sec: float = Field(default=300.0, gt=0)
    build_timeout_sec: float = Field(default=600.0, gt=0)
    cpus: int = Field(default=1, ge=1)
    memory_mb: int = Field(default=1024, ge=256)
    storage_mb: int = Field(default=2048, ge=512)
    fail_to_pass: list[str] = Field(..., min_length=1)
    pass_to_pass: list[str] = Field(..., min_length=1)

    @field_validator("slug")
    @classmethod
    def validate_slug(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _SLUG_RE.match(cleaned):
            raise ValueError(
                f"slug must match ^[a-z0-9][a-z0-9._-]*$, got {value!r}."
            )
        return cleaned

    def to_harbor_task_config(self) -> TaskConfig:
        """Build a native harbor.models.task.config.TaskConfig instance."""
        metadata_dict: dict[str, Any] = self.metadata.model_dump(exclude_none=True)
        # Shared verifier is intentional for repo-editing tasks (tests check /app edits).
        # Documenting the rule ignore explicitly keeps `harbor lint` clean.
        metadata_dict["harbor"] = {"lint": {"ignore": ["shared-verifier"]}}
        return TaskConfig(
            schema_version="1.4",
            task=PackageInfo(
                name=f"{self.org}/{self.slug}",
                version=self.version,
                description=self.description,
                authors=[Author(name=self.author_name)],
                keywords=self.keywords,
            ),
            metadata=metadata_dict,
            verifier=VerifierConfig(timeout_sec=self.verifier_timeout_sec),
            agent=AgentConfig(timeout_sec=self.agent_timeout_sec),
            environment=EnvironmentConfig(
                build_timeout_sec=self.build_timeout_sec,
                cpus=self.cpus,
                memory_mb=self.memory_mb,
                storage_mb=self.storage_mb,
            ),
        )

    def dump_task_toml(self) -> str:
        """Serialize task.toml using Harbor 0.25.0's own serializer."""
        return self.to_harbor_task_config().model_dump_toml()


def write_test_manifests(
    tests_dir: Path,
    fail_to_pass: list[str],
    pass_to_pass: list[str],
) -> None:
    """Write SWE-bench-style fail_to_pass.json and pass_to_pass.json manifests."""
    tests_dir.mkdir(parents=True, exist_ok=True)
    (tests_dir / "fail_to_pass.json").write_text(
        json.dumps(fail_to_pass, indent=2) + "\n",
        encoding="utf-8",
    )
    (tests_dir / "pass_to_pass.json").write_text(
        json.dumps(pass_to_pass, indent=2) + "\n",
        encoding="utf-8",
    )


def validate_harbor_task_dir(task_dir: Path) -> tuple[bool, list[str]]:
    """Validate an emitted task directory with Harbor's Task loader and linter."""
    errors: list[str] = []
    if not Task.is_valid_dir(task_dir):
        errors.append("Task.is_valid_dir() returned False.")

    try:
        Task(task_dir)
    except Exception as exc:
        errors.append(f"Harbor Task() load error: {exc}")

    try:
        selected = _selected_rules(task_dir.resolve(), LintConfig())
        findings = lint_task(task_dir, selected_rules=selected)
        for finding in findings:
            errors.append(f"[{finding.rule}] {finding.path}: {finding.message}")
    except Exception as exc:
        errors.append(f"Harbor lint_task() failed: {exc}")

    for manifest_name in ("fail_to_pass.json", "pass_to_pass.json"):
        manifest_path = task_dir / "tests" / manifest_name
        if not manifest_path.is_file():
            errors.append(f"Missing required SWE-bench manifest: tests/{manifest_name}")
            continue
        try:
            items = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(items, list) or not items:
                errors.append(f"tests/{manifest_name} must be a non-empty JSON list.")
        except json.JSONDecodeError as exc:
            errors.append(f"Invalid JSON in tests/{manifest_name}: {exc}")

    return len(errors) == 0, errors
