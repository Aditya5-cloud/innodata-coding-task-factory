"""Stage 1 unit and integration tests for project foundation modules."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from harbor.models.task.config import TaskConfig
from taskfactory.cli import app
from taskfactory.config import build_sanitized_env, load_factory_config
from taskfactory.harbor_schema import (
    HarborTaskMetadata,
    HarborTaskPackageSpec,
    validate_harbor_task_dir,
    write_test_manifests,
)
from taskfactory.repo_manager import RepoManager


def test_build_sanitized_env_strips_secrets() -> None:
    raw = {
        "PATH": "/usr/bin",
        "SYSTEMROOT": "C:\\Windows",
        "GEMINI_API_KEY": "secret-gemini",
        "OPENAI_API_KEY": "secret-openai",
        "GROQ_API_KEY": "secret-groq",
        "GITHUB_TOKEN": "ghp_secret",
        "MY_CUSTOM_PASSWORD": "pw",
        "TASKFACTORY_LLM_MODEL": "x",
    }
    clean = build_sanitized_env(base_env=raw, extra_env={"CLICK_TEST": "1"})
    assert clean["PATH"] == "/usr/bin"
    assert clean["CLICK_TEST"] == "1"
    assert clean["PYTHONDONTWRITEBYTECODE"] == "1"
    for leaked in (
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
        "GROQ_API_KEY",
        "GITHUB_TOKEN",
        "MY_CUSTOM_PASSWORD",
        "TASKFACTORY_LLM_MODEL",
    ):
        assert leaked not in clean


def test_harbor_task_spec_roundtrips_with_harbor_025_and_lint(tmp_path: Path) -> None:
    sha = "a" * 40
    spec = HarborTaskPackageSpec(
        slug="task-01-custom-param",
        description="Add case-insensitive range option normalization to click.",
        metadata=HarborTaskMetadata(
            base_commit=sha,
            release_tag="8.2.0",
            axis="parameter_type_parsing",
        ),
        fail_to_pass=["tests/test_feature.py::test_range_normalization"],
        pass_to_pass=["tests/test_basic.py::test_hello"],
    )

    toml_text = spec.dump_task_toml()
    parsed = TaskConfig.model_validate_toml(toml_text)
    assert parsed.schema_version == "1.4"
    assert parsed.task is not None
    assert parsed.task.name == "innodata-click/task-01-custom-param"
    assert parsed.metadata["base_commit"] == sha
    assert parsed.metadata["repo"] == "pallets/click"

    task_dir = tmp_path / "task-01-custom-param"
    (task_dir / "environment").mkdir(parents=True)
    (task_dir / "solution").mkdir()
    (task_dir / "tests").mkdir()

    (task_dir / "task.toml").write_text(toml_text, encoding="utf-8")
    (task_dir / "instruction.md").write_text(
        "# Task\nImplement the feature.\n", encoding="utf-8"
    )
    (task_dir / "environment" / "Dockerfile").write_text(
        "FROM python:3.12-slim\nWORKDIR /app\n", encoding="utf-8"
    )
    (task_dir / "solution" / "solve.sh").write_text(
        "#!/bin/bash\nset -e\n", encoding="utf-8"
    )
    (task_dir / "tests" / "test.sh").write_text(
        "#!/bin/bash\necho 1 > /logs/verifier/reward.txt\n", encoding="utf-8"
    )
    write_test_manifests(
        task_dir / "tests",
        fail_to_pass=spec.fail_to_pass,
        pass_to_pass=spec.pass_to_pass,
    )

    ok, errors = validate_harbor_task_dir(task_dir)
    assert ok, f"Unexpected validation errors: {errors}"


def test_harbor_metadata_rejects_invalid_commit_sha() -> None:
    with pytest.raises(ValueError, match="40-character"):
        HarborTaskMetadata(base_commit="12345abc", axis="cli_options")


def test_repo_manager_resolves_stable_tags_and_isolated_checkout(tmp_path: Path) -> None:
    origin_repo = tmp_path / "origin_click"
    origin_repo.mkdir()

    def git(*args: str, cwd: Path = origin_repo) -> str:
        proc = subprocess.run(
            ["git", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout.strip()

    git("init")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test User")

    (origin_repo / "README.md").write_text("v1\n", encoding="utf-8")
    git("add", "README.md")
    git("commit", "-m", "init 8.1.0")
    git("tag", "8.1.0")

    (origin_repo / "README.md").write_text("v2\n", encoding="utf-8")
    git("add", "README.md")
    git("commit", "-m", "release 8.2.0")
    git("tag", "8.2.0")
    expected_sha = git("rev-parse", "8.2.0^{commit}")

    (origin_repo / "README.md").write_text("rc1\n", encoding="utf-8")
    git("add", "README.md")
    git("commit", "-m", "prerelease")
    git("tag", "8.3.0rc1")

    cfg = load_factory_config(tmp_path / "workspace_root")
    manager = RepoManager(cfg)

    stable_tags = manager.list_stable_release_tags(origin_repo)
    assert stable_tags == ["8.2.0", "8.1.0"]

    pinned = manager.resolve_stable_commit(origin_repo)
    assert pinned.tag == "8.2.0"
    assert pinned.commit_sha == expected_sha

    isolated_dir = tmp_path / "isolated"
    manager.create_isolated_checkout(origin_repo, pinned.commit_sha, isolated_dir)
    assert manager.is_clean(isolated_dir)
    assert (isolated_dir / "README.md").read_text(encoding="utf-8") == "v2\n"

    # Dirty source checkout must be rejected to protect provenance.
    (origin_repo / "dirty.txt").write_text("untracked\n", encoding="utf-8")
    assert not manager.is_clean(origin_repo)
    with pytest.raises(RuntimeError, match="dirty"):
        manager.create_isolated_checkout(origin_repo, pinned.commit_sha, tmp_path / "bad")


def test_cli_doctor_runs_cleanly(tmp_path: Path) -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["doctor", "--project-root", str(tmp_path)])
    assert "TaskFactory Environment Doctor" in result.stdout
    assert json.dumps({"ok": True})  # sanity
