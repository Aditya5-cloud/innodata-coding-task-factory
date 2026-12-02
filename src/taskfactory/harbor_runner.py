"""Wrapper around Harbor 0.25.0 CLI (`harbor run`) for Docker nop and oracle verification."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from pydantic import BaseModel, Field

from taskfactory.config import build_sanitized_env


class HarborRunOutcome(BaseModel):
    """Result parsed from running one Harbor agent (`nop` or `oracle`) in Docker."""

    slug: str
    agent: str
    command: list[str]
    return_code: int
    reward: float | None = None
    job_output_dir: str
    grading_summary: dict[str, object] = Field(default_factory=dict)
    output_tail: str = ""


class HarborTaskValidation(BaseModel):
    """Combined Harbor nop (0.0) and oracle (1.0) validation evidence for one task."""

    slug: str
    task_dir: str
    nop: HarborRunOutcome
    oracle: HarborRunOutcome
    passed_matrix: bool


def _harbor_executable() -> str:
    scripts_dir = Path(sys.executable).parent
    for candidate in ("harbor.exe", "harbor"):
        path = scripts_dir / candidate
        if path.is_file():
            return str(path)
    return "harbor"


def run_harbor_agent(
    *,
    task_dir: Path,
    agent: str,
    jobs_root: Path,
    job_name: str,
    no_delete: bool = True,
    timeout_sec: int = 600,
) -> HarborRunOutcome:
    """Execute `harbor run -p <task_dir> -a <agent> -k 1 -o <jobs_root> ...`."""
    jobs_root.mkdir(parents=True, exist_ok=True)
    harbor_bin = _harbor_executable()
    cmd = [
        harbor_bin,
        "run",
        "-p",
        str(task_dir),
        "-a",
        agent,
        "-k",
        "1",
        "-o",
        str(jobs_root),
        "--job-name",
        job_name,
        "--no-delete" if no_delete else "--delete",
        "-y",
    ]

    proc = subprocess.run(
        cmd,
        env=build_sanitized_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_sec,
        check=False,
    )
    job_dir = jobs_root / job_name
    reward, summary = _extract_harbor_reward_and_summary(job_dir)
    combined = "\n".join(part for part in (proc.stdout, proc.stderr) if part)
    tail = "\n".join(combined.splitlines()[-25:])

    return HarborRunOutcome(
        slug=task_dir.name,
        agent=agent,
        command=cmd,
        return_code=proc.returncode,
        reward=reward,
        job_output_dir=str(job_dir),
        grading_summary=summary,
        output_tail=tail,
    )


def validate_task_with_harbor_docker(
    *,
    task_dir: Path,
    jobs_root: Path,
    no_delete: bool = True,
) -> HarborTaskValidation:
    """Run both mandatory Harbor validation passes (`nop` -> 0.0 and `oracle` -> 1.0)."""
    slug = task_dir.name
    nop_out = run_harbor_agent(
        task_dir=task_dir,
        agent="nop",
        jobs_root=jobs_root,
        job_name=f"{slug}-nop",
        no_delete=no_delete,
    )
    oracle_out = run_harbor_agent(
        task_dir=task_dir,
        agent="oracle",
        jobs_root=jobs_root,
        job_name=f"{slug}-oracle",
        no_delete=no_delete,
    )
    passed = (
        nop_out.return_code == 0
        and oracle_out.return_code == 0
        and nop_out.reward == 0.0
        and oracle_out.reward == 1.0
    )
    return HarborTaskValidation(
        slug=slug,
        task_dir=str(task_dir),
        nop=nop_out,
        oracle=oracle_out,
        passed_matrix=passed,
    )


def _extract_harbor_reward_and_summary(job_dir: Path) -> tuple[float | None, dict[str, object]]:
    if not job_dir.is_dir():
        return None, {}

    reward: float | None = None
    summary: dict[str, object] = {}

    for reward_txt in job_dir.rglob("reward.txt"):
        try:
            reward = float(reward_txt.read_text(encoding="utf-8").strip())
            break
        except (OSError, ValueError):
            pass

    for summary_json in job_dir.rglob("grading_summary.json"):
        try:
            summary = json.loads(summary_json.read_text(encoding="utf-8"))
            if reward is None and "reward" in summary:
                reward = float(summary["reward"])
            break
        except (OSError, ValueError, json.JSONDecodeError):
            pass

    if reward is None:
        # Fallback: inspect Harbor job result.json if verifier files weren't downloaded.
        result_file = job_dir / "result.json"
        if result_file.is_file():
            try:
                data = json.loads(result_file.read_text(encoding="utf-8"))
                summary["harbor_job_result"] = data
            except (OSError, json.JSONDecodeError):
                pass

    return reward, summary
