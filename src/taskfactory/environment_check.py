"""Environment diagnostics for local tools, Harbor CLI, Docker, and .env readiness."""

from __future__ import annotations

import importlib.metadata
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Literal

from taskfactory.config import FactoryConfig, build_sanitized_env


@dataclass(frozen=True)
class DiagnosticCheck:
    """Single environment readiness check item."""

    name: str
    status: Literal["PASS", "WARN", "FAIL"]
    detail: str


def run_doctor(config: FactoryConfig) -> list[DiagnosticCheck]:
    """Run non-destructive checks of all hackathon technical prerequisites."""
    checks: list[DiagnosticCheck] = []

    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    if sys.version_info >= (3, 12):
        checks.append(DiagnosticCheck("Python", "PASS", f"Python {py_ver}"))
    else:
        checks.append(
            DiagnosticCheck(
                "Python",
                "FAIL",
                f"Python {py_ver} found; harbor==0.25.* requires Python >= 3.12.",
            )
        )

    for tool_name in ("git", "uv"):
        tool_path = shutil.which(tool_name)
        if tool_path:
            checks.append(DiagnosticCheck(tool_name, "PASS", tool_path))
        else:
            checks.append(
                DiagnosticCheck(tool_name, "FAIL", f"{tool_name} not found on PATH.")
            )

    try:
        harbor_version = importlib.metadata.version("harbor")
        status = "PASS" if harbor_version.startswith("0.25.") else "WARN"
        checks.append(
            DiagnosticCheck("Harbor SDK", status, f"harbor=={harbor_version}")
        )
    except importlib.metadata.PackageNotFoundError:
        checks.append(
            DiagnosticCheck("Harbor SDK", "FAIL", "harbor package is not installed.")
        )

    checks.append(_check_docker())
    checks.append(_check_llm_env(config))
    checks.append(_check_repo_cache(config))
    return checks


def _check_docker() -> DiagnosticCheck:
    docker_bin = shutil.which("docker")
    if not docker_bin:
        return DiagnosticCheck(
            "Docker",
            "FAIL",
            "Docker CLI not found on PATH. Install Docker Desktop for Harbor validation.",
        )
    try:
        proc = subprocess.run(
            ["docker", "info", "--format", "{{.ServerVersion}}"],
            env=build_sanitized_env(),
            capture_output=True,
            text=True,
            timeout=10,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return DiagnosticCheck(
                "Docker",
                "PASS",
                f"Docker daemon running (server {proc.stdout.strip()})",
            )
        stderr = (proc.stderr or proc.stdout).strip().splitlines()
        summary = stderr[-1] if stderr else "daemon unavailable"
        if sys.platform == "win32":
            summary += (
                " | Tip: on Windows, run 'wsl --install' in Admin PowerShell, "
                "reboot, then launch Docker Desktop."
            )
        return DiagnosticCheck("Docker", "WARN", summary)
    except subprocess.TimeoutExpired:
        return DiagnosticCheck("Docker", "WARN", "docker info timed out after 10s.")
    except OSError as exc:
        return DiagnosticCheck("Docker", "WARN", f"Unable to probe Docker: {exc}")


def _check_llm_env(config: FactoryConfig) -> DiagnosticCheck:
    provider = config.llm_provider.lower()
    if provider == "ollama":
        return DiagnosticCheck(
            "LLM Config",
            "PASS",
            f"provider=ollama model={config.ollama_model} host={config.ollama_host}",
        )

    has_gemini = bool(os.environ.get("GEMINI_API_KEY", "").strip())
    has_groq = bool(os.environ.get("GROQ_API_KEY", "").strip())
    has_openai = bool(os.environ.get("OPENAI_API_KEY", "").strip())
    if has_gemini or has_groq or has_openai:
        configured = [
            name
            for name, flag in (
                ("GEMINI_API_KEY", has_gemini),
                ("GROQ_API_KEY", has_groq),
                ("OPENAI_API_KEY", has_openai),
            )
            if flag
        ]
        return DiagnosticCheck(
            "LLM Config",
            "PASS",
            f"provider={provider} model={config.llm_model} keys_present={configured}",
        )

    return DiagnosticCheck(
        "LLM Config",
        "WARN",
        "No API key found in .env/environment yet (needed starting Stage 3). "
        "Copy .env.example to .env and add a free key or set TASKFACTORY_LLM_PROVIDER=ollama.",
    )


def _check_repo_cache(config: FactoryConfig) -> DiagnosticCheck:
    if (config.repo_cache_dir / ".git").is_dir():
        return DiagnosticCheck(
            "Click Cache",
            "PASS",
            f"Cloned at {config.repo_cache_dir}",
        )
    return DiagnosticCheck(
        "Click Cache",
        "WARN",
        "pallets/click not cloned yet. Run 'taskfactory init-repo' to clone and verify baseline.",
    )
