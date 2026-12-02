"""End-to-end pipeline orchestrating Stages 1 through 6 from repo pinning to Harbor validation."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field

from taskfactory.config import FactoryConfig
from taskfactory.harbor_runner import HarborTaskValidation, validate_task_with_harbor_docker
from taskfactory.llm import ModelProvider
from taskfactory.packager import package_harbor_task
from taskfactory.patch_synthesizer import SynthesizedSolution, synthesize_reference_solution
from taskfactory.planner import PortfolioPlan, build_seeded_portfolio_slots
from taskfactory.repo_adapter import PythonClickCartographer, RepoCartography
from taskfactory.repo_manager import RepoManager
from taskfactory.spec_generator import (
    BehavioralContract,
    generate_validated_portfolio,
    synthesize_behavioral_contract,
)
from taskfactory.test_synthesizer import VerifiedTestSuite, synthesize_and_verify_tests
from taskfactory.variation_quality import (
    PortfolioQualityReport,
    TaskArtifactBundle,
    audit_portfolio_variation_and_quality,
    render_variation_report_md,
)


class PipelineExecutionReport(BaseModel):
    """Complete end-to-end execution trace and outputs."""

    repo: str
    release_tag: str | None = None
    base_commit: str
    model_used: str
    packaged_task_dirs: list[str] = Field(default_factory=list)
    quality_report: PortfolioQualityReport
    harbor_validations: list[HarborTaskValidation] = Field(default_factory=list)
    passed_end_to_end: bool = False


def run_end_to_end_pipeline(
    *,
    config: FactoryConfig,
    provider: ModelProvider,
    repo_manager: RepoManager,
    source_repo_dir: Path,
    base_commit: str,
    release_tag: str | None = None,
    task_count: int = 5,
    min_mutation_score: float = 0.80,
    run_harbor_docker: bool = False,
    harbor_no_delete: bool = True,
    resume_cached: bool = True,
) -> PipelineExecutionReport:
    """Execute the full Track 1 Coding Task Factory pipeline end to end."""
    config.ensure_directories()
    checkout_dir = repo_manager.create_isolated_checkout(
        source_repo_dir,
        base_commit,
        config.worktrees_dir / f"pipeline-base-{base_commit[:12]}",
    )

    cartographer = PythonClickCartographer(repo_name="pallets/click")
    cartography = cartographer.analyze(
        checkout_dir, base_commit, release_tag=release_tag
    )
    (config.workspaces_dir / "cartography.json").write_text(
        cartography.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    (config.workspaces_dir / "portfolio_slots.json").write_text(
        json.dumps(build_seeded_portfolio_slots(cartography), indent=2) + "\n",
        encoding="utf-8",
    )

    plan_path = config.workspaces_dir / "portfolio_plan.json"
    if resume_cached and plan_path.is_file():
        plan = PortfolioPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
    else:
        plan, _ = generate_validated_portfolio(provider, cartography)
        plan_path.write_text(plan.model_dump_json(indent=2) + "\n", encoding="utf-8")

    if not plan.passes_diversity_gate:
        raise RuntimeError(f"Portfolio diversity gate failed: {plan.rejection_reasons}")

    bundles: list[TaskArtifactBundle] = []
    for proposal in plan.tasks[:task_count]:
        stage_dir = config.workspaces_dir / "synthesized" / proposal.slug
        stage_dir.mkdir(parents=True, exist_ok=True)
        bundle = _synthesize_or_load_task_bundle(
            stage_dir=stage_dir,
            proposal=proposal,
            provider=provider,
            config=config,
            repo_manager=repo_manager,
            checkout_dir=checkout_dir,
            base_commit=base_commit,
            cartography=cartography,
            min_mutation_score=min_mutation_score,
            resume_cached=resume_cached,
        )
        bundles.append(bundle)

    quality_report = audit_portfolio_variation_and_quality(
        bundles, min_mutation_score=min_mutation_score
    )
    quality_json = quality_report.model_dump_json(indent=2) + "\n"
    quality_md = render_variation_report_md(quality_report)
    (config.workspaces_dir / "variation_quality_report.json").write_text(
        quality_json, encoding="utf-8"
    )
    (config.workspaces_dir / "variation_quality_report.md").write_text(
        quality_md, encoding="utf-8"
    )
    (config.outputs_dir / "variation_quality_report.json").write_text(
        quality_json, encoding="utf-8"
    )
    (config.outputs_dir / "variation_quality_report.md").write_text(
        quality_md, encoding="utf-8"
    )

    tasks_out_root = config.outputs_dir / "tasks"
    packaged_dirs: list[Path] = []
    for bundle in bundles:
        task_dir = package_harbor_task(
            bundle=bundle,
            output_root=tasks_out_root,
            base_commit=base_commit,
            release_tag=release_tag,
            repo_name=cartography.repo,
            repo_url=config.repo_url,
        )
        packaged_dirs.append(task_dir)

    harbor_validations: list[HarborTaskValidation] = []
    if run_harbor_docker:
        for task_dir in packaged_dirs:
            validation = validate_task_with_harbor_docker(
                task_dir=task_dir,
                jobs_root=config.jobs_dir,
                no_delete=harbor_no_delete,
            )
            harbor_validations.append(validation)

    harbor_ok = (
        all(v.passed_matrix for v in harbor_validations)
        if run_harbor_docker
        else True
    )
    report = PipelineExecutionReport(
        repo=cartography.repo,
        release_tag=release_tag,
        base_commit=base_commit,
        model_used=provider.model_name,
        packaged_task_dirs=[str(p) for p in packaged_dirs],
        quality_report=quality_report,
        harbor_validations=harbor_validations,
        passed_end_to_end=quality_report.passes_overall_gate and harbor_ok,
    )
    (config.outputs_dir / "pipeline_execution_report.json").write_text(
        report.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    return report


def _synthesize_or_load_task_bundle(
    *,
    stage_dir: Path,
    proposal,
    provider: ModelProvider,
    config: FactoryConfig,
    repo_manager: RepoManager,
    checkout_dir: Path,
    base_commit: str,
    cartography: RepoCartography,
    min_mutation_score: float,
    resume_cached: bool,
) -> TaskArtifactBundle:
    contract_file = stage_dir / "contract.json"
    inst_file = stage_dir / "instruction.md"
    patch_file = stage_dir / "solution.patch"
    sol_meta_file = stage_dir / "solution_meta.json"
    test_meta_file = stage_dir / "verified_tests.json"

    if resume_cached and contract_file.is_file() and inst_file.is_file():
        contract = BehavioralContract.model_validate_json(contract_file.read_text(encoding="utf-8"))
        instruction_md = inst_file.read_text(encoding="utf-8")
    else:
        contract, instruction_md, lint_res, _ = synthesize_behavioral_contract(
            provider, proposal, checkout_dir, cartography
        )
        if not lint_res.passed:
            raise RuntimeError(f"Instruction lint failed for {proposal.slug}: {lint_res.violations}")
        contract_file.write_text(contract.model_dump_json(indent=2) + "\n", encoding="utf-8")
        inst_file.write_text(instruction_md, encoding="utf-8")

    if resume_cached and patch_file.is_file() and sol_meta_file.is_file():
        patch_text = patch_file.read_text(encoding="utf-8")
        sol_meta = SynthesizedSolution.model_validate_json(sol_meta_file.read_text(encoding="utf-8"))
    else:
        sol_meta = synthesize_reference_solution(
            provider=provider,
            config=config,
            repo_manager=repo_manager,
            source_repo_dir=checkout_dir,
            base_commit=base_commit,
            contract=contract,
            extra_target_symbols=proposal.target_symbols,
        )
        patch_text = sol_meta.patch_text
        patch_file.write_text(patch_text, encoding="utf-8", newline="\n")
        sol_meta_file.write_text(sol_meta.model_dump_json(indent=2) + "\n", encoding="utf-8")

    if resume_cached and test_meta_file.is_file():
        test_meta = VerifiedTestSuite.model_validate_json(test_meta_file.read_text(encoding="utf-8"))
    else:
        max_oracle_patch_rounds = 2
        for patch_round in range(max_oracle_patch_rounds + 1):
            try:
                test_meta = synthesize_and_verify_tests(
                    provider=provider,
                    config=config,
                    repo_manager=repo_manager,
                    source_repo_dir=checkout_dir,
                    base_commit=base_commit,
                    contract=contract,
                    instruction_md=instruction_md,
                    patch_text=patch_text,
                    min_mutation_score=min_mutation_score,
                )
                break
            except RuntimeError as exc:
                msg = str(exc)
                # Only re-synthesize the reference patch when oracle tests actually ran
                # against it and failed assertions (not on import/collection errors).
                has_real_oracle_fail = (
                    "Oracle feature test check failed" in msg and "FAILED " in msg
                )
                if not has_real_oracle_fail or patch_round == max_oracle_patch_rounds:
                    raise
                # Re-synthesize the reference patch using the independent oracle test failures,
                # while keeping the decoupled test suite unexposed to patch internals.
                sol_meta = synthesize_reference_solution(
                    provider=provider,
                    config=config,
                    repo_manager=repo_manager,
                    source_repo_dir=checkout_dir,
                    base_commit=base_commit,
                    contract=contract,
                    extra_target_symbols=proposal.target_symbols,
                    initial_feedback=msg[-4000:],
                )
                patch_text = sol_meta.patch_text
                patch_file.write_text(patch_text, encoding="utf-8", newline="\n")
                sol_meta_file.write_text(sol_meta.model_dump_json(indent=2) + "\n", encoding="utf-8")
        test_meta_file.write_text(test_meta.model_dump_json(indent=2) + "\n", encoding="utf-8")

    return TaskArtifactBundle(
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
