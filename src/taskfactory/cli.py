"""Command-line entrypoint for the Track 1 Coding Task Factory."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from taskfactory.config import load_factory_config
from taskfactory.environment_check import run_doctor
from taskfactory.harbor_runner import validate_task_with_harbor_docker
from taskfactory.llm import LLMConfigurationError, LiteLLMProvider
from taskfactory.packager import package_harbor_task
from taskfactory.patch_synthesizer import SynthesizedSolution, synthesize_reference_solution
from taskfactory.pipeline import run_end_to_end_pipeline
from taskfactory.planner import (
    PortfolioPlan,
    TaskProposal,
    build_seeded_portfolio_slots,
    evaluate_portfolio_diversity,
)
from taskfactory.repo_adapter import PythonClickCartographer, RepoCartography
from taskfactory.repo_manager import RepoManager
from taskfactory.spec_generator import (
    BehavioralContract,
    generate_validated_portfolio,
    synthesize_behavioral_contract,
)
from taskfactory.test_synthesizer import VerifiedTestSuite, synthesize_and_verify_tests
from taskfactory.variation_quality import (
    TaskArtifactBundle,
    audit_portfolio_variation_and_quality,
    render_variation_report_md,
)

app = typer.Typer(
    name="taskfactory",
    no_args_is_help=True,
    help="Contract-first Coding Task Factory for Innodata Hackathon 2026 (Track 1).",
)
console = Console()


@app.command()
def doctor(
    project_root: Annotated[
        Path | None,
        typer.Option("--project-root", help="Path to the taskfactory project root."),
    ] = None,
) -> None:
    """Verify Python, Git, uv, Harbor 0.25.x, Docker, LLM config, and repo cache."""
    config = load_factory_config(project_root)
    checks = run_doctor(config)

    table = Table(title="TaskFactory Environment Doctor", show_lines=True)
    table.add_column("Component", style="bold")
    table.add_column("Status")
    table.add_column("Details")

    style_map = {"PASS": "green", "WARN": "yellow", "FAIL": "red"}
    has_fail = False
    for check in checks:
        if check.status == "FAIL":
            has_fail = True
        table.add_row(
            check.name,
            f"[{style_map[check.status]}]{check.status}[/{style_map[check.status]}]",
            check.detail,
        )
    console.print(table)
    if has_fail:
        raise typer.Exit(code=1)


@app.command("init-repo")
def init_repo(
    tag: Annotated[
        str | None,
        typer.Option("--tag", help="Optional release tag or ref to pin (defaults to latest stable X.Y.Z)."),
    ] = None,
    refresh: Annotated[
        bool,
        typer.Option("--refresh", help="Fetch latest tags from origin before pinning."),
    ] = False,
    skip_tests: Annotated[
        bool,
        typer.Option("--skip-tests", help="Skip running the baseline pytest suite."),
    ] = False,
    project_root: Annotated[
        Path | None,
        typer.Option("--project-root", help="Path to the taskfactory project root."),
    ] = None,
) -> None:
    """Clone pallets/click, resolve a stable base_commit, and verify baseline pytest."""
    config = load_factory_config(project_root)
    manager = RepoManager(config)

    console.print(f"[blue]Ensuring clone of {config.repo_url}...[/blue]")
    cache_dir = manager.ensure_cloned(refresh=refresh)
    pinned = manager.resolve_stable_commit(cache_dir, tag_or_ref=tag)

    worktree_dir = config.worktrees_dir / f"baseline-{pinned.commit_sha[:12]}"
    console.print(
        f"[blue]Creating isolated checkout at tag={pinned.tag!r} commit={pinned.commit_sha}...[/blue]"
    )
    checkout_dir = manager.create_isolated_checkout(
        cache_dir,
        pinned.commit_sha,
        worktree_dir,
    )

    summary = {
        "repo": "pallets/click",
        "release_tag": pinned.tag,
        "base_commit": pinned.commit_sha,
        "isolated_checkout": str(checkout_dir),
    }

    if not skip_tests:
        console.print("[blue]Running baseline pytest inside isolated venv...[/blue]")
        result = manager.verify_baseline_pytest(checkout_dir, pinned.commit_sha)
        summary["baseline_pytest"] = {
            "ok": result.ok,
            "passed": result.passed,
            "failed": result.failed,
            "return_code": result.return_code,
            "duration_sec": result.duration_sec,
        }
        if not result.ok:
            console.print(result.output_tail)
            console.print("[red]Baseline pytest failed at pinned commit![/red]")
            raise typer.Exit(code=1)

    manifest_path = config.workspaces_dir / "pinned_repo.json"
    manifest_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    console.print(f"[green]Ready! Saved pinned baseline metadata to {manifest_path}[/green]")
    console.print_json(data=summary)


@app.command("inspect-repo")
def inspect_repo(
    project_root: Annotated[
        Path | None,
        typer.Option("--project-root", help="Path to the taskfactory project root."),
    ] = None,
) -> None:
    """Analyze the pinned pallets/click checkout with Python AST and build cartography.json."""
    config = load_factory_config(project_root)
    pinned_path = config.workspaces_dir / "pinned_repo.json"
    if not pinned_path.is_file():
        console.print(
            "[red]Missing workspaces/pinned_repo.json. Run 'taskfactory init-repo' first.[/red]"
        )
        raise typer.Exit(code=1)

    pinned = json.loads(pinned_path.read_text(encoding="utf-8"))
    checkout_dir = Path(pinned["isolated_checkout"])
    base_commit = pinned["base_commit"]
    release_tag = pinned.get("release_tag")

    cartographer = PythonClickCartographer(repo_name=pinned["repo"])
    cartography = cartographer.analyze(
        checkout_dir,
        base_commit,
        release_tag=release_tag,
    )

    out_path = config.workspaces_dir / "cartography.json"
    out_path.write_text(cartography.model_dump_json(indent=2) + "\n", encoding="utf-8")

    table = Table(title=f"Repo Cartography ({pinned['repo']} @ {release_tag})", show_lines=True)
    table.add_column("Seam ID", style="bold")
    table.add_column("Behavioral Axis")
    table.add_column("Target")
    table.add_column("Mapped Tests")

    for seam in cartography.seams:
        table.add_row(
            seam.seam_id,
            seam.axis,
            f"{seam.module_rel_path}::{seam.target_symbol}",
            ", ".join(seam.related_test_files[:2]) or "-",
        )
    console.print(table)

    slots = build_seeded_portfolio_slots(cartography)
    slots_path = config.workspaces_dir / "portfolio_slots.json"
    slots_path.write_text(json.dumps(slots, indent=2) + "\n", encoding="utf-8")

    console.print(
        f"[green]Indexed {len(cartography.modules)} modules, "
        f"{len(cartography.test_files)} test files, "
        f"{len(cartography.seams)} extension seams, "
        f"{len(cartography.upstream_commits)} upstream commits after {release_tag}.[/green]"
    )
    console.print(f"[blue]Saved: {out_path} and {slots_path}[/blue]")


@app.command("validate-portfolio")
def validate_portfolio(
    proposals_file: Annotated[
        Path,
        typer.Argument(help="JSON file containing a list of TaskProposal objects."),
    ],
    project_root: Annotated[
        Path | None,
        typer.Option("--project-root", help="Path to the taskfactory project root."),
    ] = None,
) -> None:
    """Evaluate behavioral diversity and upstream non-existence for a 5-task portfolio."""
    config = load_factory_config(project_root)
    cartography_path = config.workspaces_dir / "cartography.json"
    if not cartography_path.is_file():
        console.print(
            "[red]Missing workspaces/cartography.json. Run 'taskfactory inspect-repo' first.[/red]"
        )
        raise typer.Exit(code=1)

    cartography = RepoCartography.model_validate_json(
        cartography_path.read_text(encoding="utf-8")
    )
    raw_items = json.loads(proposals_file.read_text(encoding="utf-8"))
    proposals = [TaskProposal.model_validate(item) for item in raw_items]
    plan = evaluate_portfolio_diversity(proposals, cartography=cartography)

    out_path = config.workspaces_dir / "portfolio_plan.json"
    out_path.write_text(plan.model_dump_json(indent=2) + "\n", encoding="utf-8")

    status_color = "green" if plan.passes_diversity_gate else "red"
    console.print(
        f"[{status_color}]Diversity Gate: "
        f"{'PASS' if plan.passes_diversity_gate else 'FAIL'} "
        f"(max_cosine={plan.max_cosine_similarity:.3f}, "
        f"max_module_jaccard={plan.max_module_jaccard:.3f})[/{status_color}]"
    )
    if plan.rejection_reasons:
        for reason in plan.rejection_reasons:
            console.print(f" - [red]{reason}[/red]")
        raise typer.Exit(code=1)


@app.command("generate-portfolio")
def generate_portfolio(
    project_root: Annotated[
        Path | None,
        typer.Option("--project-root", help="Path to the taskfactory project root."),
    ] = None,
) -> None:
    """Use configured free-tier LLM to propose and validate 5 diverse tasks."""
    config = load_factory_config(project_root)
    cartography_path = config.workspaces_dir / "cartography.json"
    if not cartography_path.is_file():
        console.print(
            "[red]Missing workspaces/cartography.json. Run 'taskfactory inspect-repo' first.[/red]"
        )
        raise typer.Exit(code=1)

    cartography = RepoCartography.model_validate_json(
        cartography_path.read_text(encoding="utf-8")
    )
    provider = LiteLLMProvider(config)
    try:
        plan, _usages = generate_validated_portfolio(provider, cartography)
    except LLMConfigurationError as exc:
        console.print(f"[yellow]{exc}[/yellow]")
        raise typer.Exit(code=1)

    out_path = config.workspaces_dir / "portfolio_plan.json"
    out_path.write_text(plan.model_dump_json(indent=2) + "\n", encoding="utf-8")

    table = Table(title=f"Generated 5-Task Portfolio ({provider.model_name})", show_lines=True)
    table.add_column("Slot")
    table.add_column("Slug")
    table.add_column("Axis")
    table.add_column("Title")
    for task in plan.tasks:
        table.add_row(str(task.slot_index), task.slug, task.axis.value, task.title)
    console.print(table)
    console.print(
        f"[blue]Diversity Gate: {'PASS' if plan.passes_diversity_gate else 'FAIL'} "
        f"(max_cosine={plan.max_cosine_similarity:.3f}) | Saved {out_path}[/blue]"
    )
    if not plan.passes_diversity_gate:
        for reason in plan.rejection_reasons:
            console.print(f" - [red]{reason}[/red]")
        raise typer.Exit(code=1)


@app.command("synthesize-solution")
def synthesize_solution(
    slot_index: Annotated[
        int | None,
        typer.Option("--slot", help="Optional 1..5 slot index to synthesize (defaults to all)."),
    ] = None,
    project_root: Annotated[
        Path | None,
        typer.Option("--project-root", help="Path to the taskfactory project root."),
    ] = None,
) -> None:
    """Generate behavioral contracts, instruction.md, and verified patches for planned tasks."""
    config = load_factory_config(project_root)
    pinned_path = config.workspaces_dir / "pinned_repo.json"
    cartography_path = config.workspaces_dir / "cartography.json"
    plan_path = config.workspaces_dir / "portfolio_plan.json"
    for req_path, hint in (
        (pinned_path, "taskfactory init-repo"),
        (cartography_path, "taskfactory inspect-repo"),
        (plan_path, "taskfactory generate-portfolio"),
    ):
        if not req_path.is_file():
            console.print(f"[red]Missing {req_path}. Run '{hint}' first.[/red]")
            raise typer.Exit(code=1)

    pinned = json.loads(pinned_path.read_text(encoding="utf-8"))
    cartography = RepoCartography.model_validate_json(cartography_path.read_text(encoding="utf-8"))
    plan = PortfolioPlan.model_validate_json(plan_path.read_text(encoding="utf-8"))
    checkout_dir = Path(pinned["isolated_checkout"])

    provider = LiteLLMProvider(config)
    try:
        provider.validate_credentials_present()
    except LLMConfigurationError as exc:
        console.print(f"[yellow]{exc}[/yellow]")
        raise typer.Exit(code=1)

    selected = (
        [t for t in plan.tasks if t.slot_index == slot_index]
        if slot_index is not None
        else plan.tasks
    )
    if not selected:
        console.print(f"[red]No task found for slot_index={slot_index}.[/red]")
        raise typer.Exit(code=1)

    repo_manager = RepoManager(config)
    for proposal in selected:
        console.print(f"[blue]Synthesizing contract & patch for {proposal.slug}...[/blue]")
        contract, instruction_md, lint_res, _ = synthesize_behavioral_contract(
            provider, proposal, checkout_dir, cartography
        )
        if not lint_res.passed:
            console.print(f"[red]Instruction lint violations: {lint_res.violations}[/red]")
            raise typer.Exit(code=1)

        solution = synthesize_reference_solution(
            provider=provider,
            config=config,
            repo_manager=repo_manager,
            source_repo_dir=checkout_dir,
            base_commit=pinned["base_commit"],
            contract=contract,
            extra_target_symbols=proposal.target_symbols,
        )
        stage_dir = config.workspaces_dir / "synthesized" / proposal.slug
        stage_dir.mkdir(parents=True, exist_ok=True)
        (stage_dir / "contract.json").write_text(contract.model_dump_json(indent=2) + "\n", encoding="utf-8")
        (stage_dir / "instruction.md").write_text(instruction_md, encoding="utf-8")
        (stage_dir / "solution.patch").write_text(solution.patch_text, encoding="utf-8")
        (stage_dir / "solution_meta.json").write_text(
            solution.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        console.print(
            f"[green]Verified {proposal.slug}: touched={solution.touched_files}, "
            f"repairs={solution.repair_attempts}, regression_passed={solution.regression_passed}[/green]"
        )


@app.command("synthesize-tests")
def synthesize_tests(
    slug: Annotated[
        str | None,
        typer.Option("--slug", help="Optional synthesized task slug (defaults to all synthesized tasks)."),
    ] = None,
    min_mutation_score: Annotated[
        float,
        typer.Option("--min-mutation-score", help="Minimum AST mutant kill rate required (0.0..1.0)."),
    ] = 0.80,
    project_root: Annotated[
        Path | None,
        typer.Option("--project-root", help="Path to the taskfactory project root."),
    ] = None,
) -> None:
    """Generate decoupled feature tests and validate nop=0.0, oracle=1.0, and AST mutation killing."""
    config = load_factory_config(project_root)
    pinned_path = config.workspaces_dir / "pinned_repo.json"
    synth_root = config.workspaces_dir / "synthesized"
    if not pinned_path.is_file() or not synth_root.is_dir():
        console.print(
            "[red]Missing pinned_repo.json or workspaces/synthesized. Run Stage 3 first.[/red]"
        )
        raise typer.Exit(code=1)

    pinned = json.loads(pinned_path.read_text(encoding="utf-8"))
    checkout_dir = Path(pinned["isolated_checkout"])
    provider = LiteLLMProvider(config)
    try:
        provider.validate_credentials_present()
    except LLMConfigurationError as exc:
        console.print(f"[yellow]{exc}[/yellow]")
        raise typer.Exit(code=1)

    task_dirs = (
        [synth_root / slug]
        if slug is not None
        else sorted(d for d in synth_root.iterdir() if d.is_dir())
    )
    if not task_dirs or not all((d / "contract.json").is_file() for d in task_dirs):
        console.print("[red]No synthesized task folders with contract.json found.[/red]")
        raise typer.Exit(code=1)

    repo_manager = RepoManager(config)
    for task_dir in task_dirs:
        contract = BehavioralContract.model_validate_json(
            (task_dir / "contract.json").read_text(encoding="utf-8")
        )
        instruction_md = (task_dir / "instruction.md").read_text(encoding="utf-8")
        patch_text = (task_dir / "solution.patch").read_text(encoding="utf-8")

        console.print(f"[blue]Synthesizing & mutation-testing suite for {contract.slug}...[/blue]")
        verified = synthesize_and_verify_tests(
            provider=provider,
            config=config,
            repo_manager=repo_manager,
            source_repo_dir=checkout_dir,
            base_commit=pinned["base_commit"],
            contract=contract,
            instruction_md=instruction_md,
            patch_text=patch_text,
            min_mutation_score=min_mutation_score,
        )
        (task_dir / "verified_tests.json").write_text(
            verified.model_dump_json(indent=2) + "\n", encoding="utf-8"
        )
        mr = verified.mutation_report
        console.print(
            f"[green]Verified {contract.slug}: nop_reward={verified.dual_check.nop_reward}, "
            f"oracle_reward={verified.dual_check.oracle_reward}, "
            f"mutants={mr.killed_mutants}/{mr.total_mutants} ({mr.mutation_score:.0%})[/green]"
        )


@app.command("audit-variation")
def audit_variation(
    project_root: Annotated[
        Path | None,
        typer.Option("--project-root", help="Path to the taskfactory project root."),
    ] = None,
) -> None:
    """Audit realized behavioral, AST, and code-level variation across synthesized tasks."""
    config = load_factory_config(project_root)
    synth_root = config.workspaces_dir / "synthesized"
    if not synth_root.is_dir():
        console.print("[red]Missing workspaces/synthesized. Run synthesize-solution and synthesize-tests first.[/red]")
        raise typer.Exit(code=1)

    bundles: list[TaskArtifactBundle] = []
    for task_dir in sorted(d for d in synth_root.iterdir() if d.is_dir()):
        req_files = (
            task_dir / "contract.json",
            task_dir / "instruction.md",
            task_dir / "solution.patch",
            task_dir / "solution_meta.json",
            task_dir / "verified_tests.json",
        )
        if not all(f.is_file() for f in req_files):
            continue
        contract = BehavioralContract.model_validate_json(req_files[0].read_text(encoding="utf-8"))
        instruction_md = req_files[1].read_text(encoding="utf-8")
        patch_text = req_files[2].read_text(encoding="utf-8")
        sol_meta = SynthesizedSolution.model_validate_json(req_files[3].read_text(encoding="utf-8"))
        test_meta = VerifiedTestSuite.model_validate_json(req_files[4].read_text(encoding="utf-8"))
        bundles.append(
            TaskArtifactBundle(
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
        )

    if len(bundles) < 2:
        console.print(f"[red]Found {len(bundles)} complete synthesized tasks; need at least 2 to audit variation.[/red]")
        raise typer.Exit(code=1)

    report = audit_portfolio_variation_and_quality(bundles)
    report_json = report.model_dump_json(indent=2) + "\n"
    report_md = render_variation_report_md(report)
    json_path = config.workspaces_dir / "variation_quality_report.json"
    md_path = config.workspaces_dir / "variation_quality_report.md"
    json_path.write_text(report_json, encoding="utf-8")
    md_path.write_text(report_md, encoding="utf-8")
    config.outputs_dir.mkdir(parents=True, exist_ok=True)
    (config.outputs_dir / "variation_quality_report.json").write_text(report_json, encoding="utf-8")
    (config.outputs_dir / "variation_quality_report.md").write_text(report_md, encoding="utf-8")

    color = "green" if report.passes_overall_gate else "red"
    console.print(
        f"[{color}]Portfolio Variation & Quality Gate: "
        f"{'PASS' if report.passes_overall_gate else 'FAIL'} "
        f"(axes={report.distinct_axes_count}/{report.task_count}, "
        f"max_inst_cos={report.max_instruction_cosine:.3f}, "
        f"max_patch_cos={report.max_patch_code_cosine:.3f}, "
        f"min_mutation={report.min_mutation_score:.0%})[/{color}]"
    )
    console.print(f"[blue]Saved: {json_path} and {md_path}[/blue]")
    if not report.passes_overall_gate:
        for issue in report.issues:
            console.print(f" - [red]{issue}[/red]")
        raise typer.Exit(code=1)


@app.command("package-tasks")
def package_tasks(
    project_root: Annotated[
        Path | None,
        typer.Option("--project-root", help="Path to the taskfactory project root."),
    ] = None,
) -> None:
    """Package all verified synthesized tasks into Harbor 0.25.0 task directories."""
    config = load_factory_config(project_root)
    pinned_path = config.workspaces_dir / "pinned_repo.json"
    synth_root = config.workspaces_dir / "synthesized"
    if not pinned_path.is_file() or not synth_root.is_dir():
        console.print("[red]Missing pinned_repo.json or workspaces/synthesized.[/red]")
        raise typer.Exit(code=1)

    pinned = json.loads(pinned_path.read_text(encoding="utf-8"))
    out_root = config.outputs_dir / "tasks"
    packaged: list[Path] = []
    for task_dir in sorted(d for d in synth_root.iterdir() if d.is_dir()):
        req_files = (
            task_dir / "contract.json",
            task_dir / "instruction.md",
            task_dir / "solution.patch",
            task_dir / "solution_meta.json",
            task_dir / "verified_tests.json",
        )
        if not all(f.is_file() for f in req_files):
            continue
        bundle = TaskArtifactBundle(
            contract=BehavioralContract.model_validate_json(req_files[0].read_text(encoding="utf-8")),
            instruction_md=req_files[1].read_text(encoding="utf-8"),
            patch_text=req_files[2].read_text(encoding="utf-8"),
            touched_files=SynthesizedSolution.model_validate_json(
                req_files[3].read_text(encoding="utf-8")
            ).touched_files,
            **(lambda tm: {
                "test_file_rel_path": tm.test_file_rel_path,
                "test_code": tm.test_code,
                "fail_to_pass": tm.fail_to_pass,
                "pass_to_pass": tm.pass_to_pass,
                "dual_check": tm.dual_check,
                "mutation_report": tm.mutation_report,
            })(VerifiedTestSuite.model_validate_json(req_files[4].read_text(encoding="utf-8"))),
        )
        dest = package_harbor_task(
            bundle=bundle,
            output_root=out_root,
            base_commit=pinned["base_commit"],
            release_tag=pinned.get("release_tag"),
            repo_name=pinned["repo"],
            repo_url=config.repo_url,
        )
        packaged.append(dest)
        console.print(f"[green]Packaged Harbor task: {dest}[/green]")

    if not packaged:
        console.print("[red]No complete synthesized tasks found to package.[/red]")
        raise typer.Exit(code=1)


@app.command("verify-harbor")
def verify_harbor(
    slug: Annotated[
        str | None,
        typer.Option("--slug", help="Optional single task slug in outputs/tasks/."),
    ] = None,
    delete_containers: Annotated[
        bool,
        typer.Option("--delete-containers", help="Delete Docker containers immediately after each trial."),
    ] = False,
    project_root: Annotated[
        Path | None,
        typer.Option("--project-root", help="Path to the taskfactory project root."),
    ] = None,
) -> None:
    """Run Harbor `nop` (0.0) and `oracle` (1.0) Docker validation across packaged tasks."""
    config = load_factory_config(project_root)
    tasks_root = config.outputs_dir / "tasks"
    if not tasks_root.is_dir():
        console.print("[red]Missing outputs/tasks. Run 'taskfactory package-tasks' first.[/red]")
        raise typer.Exit(code=1)

    task_dirs = (
        [tasks_root / slug]
        if slug is not None
        else sorted(d for d in tasks_root.iterdir() if d.is_dir() and (d / "task.toml").is_file())
    )
    if not task_dirs or not all((d / "task.toml").is_file() for d in task_dirs):
        console.print("[red]No valid Harbor task directories found.[/red]")
        raise typer.Exit(code=1)

    results = []
    table = Table(title="Harbor 0.25.0 Docker Validation Matrix", show_lines=True)
    table.add_column("Task Slug")
    table.add_column("nop Reward (exp 0.0)")
    table.add_column("oracle Reward (exp 1.0)")
    table.add_column("Result")

    all_passed = True
    for t_dir in task_dirs:
        console.print(f"[blue]Running Harbor nop + oracle in Docker for {t_dir.name}...[/blue]")
        res = validate_task_with_harbor_docker(
            task_dir=t_dir,
            jobs_root=config.jobs_dir,
            no_delete=not delete_containers,
        )
        results.append(res)
        if not res.passed_matrix:
            all_passed = False
        table.add_row(
            res.slug,
            str(res.nop.reward),
            str(res.oracle.reward),
            "[green]PASS[/green]" if res.passed_matrix else "[red]FAIL[/red]",
        )

    console.print(table)
    report_path = config.outputs_dir / "harbor_validation_report.json"
    report_path.write_text(
        json.dumps([r.model_dump(mode="json") for r in results], indent=2) + "\n",
        encoding="utf-8",
    )
    console.print(f"[blue]Saved Harbor validation report: {report_path}[/blue]")
    if not all_passed:
        raise typer.Exit(code=1)


@app.command("run-pipeline")
def run_pipeline(
    count: Annotated[
        int,
        typer.Option("--count", min=1, max=5, help="Number of tasks to synthesize and package (default 5)."),
    ] = 5,
    min_mutation_score: Annotated[
        float,
        typer.Option("--min-mutation-score", help="Minimum AST mutation kill score (0.0..1.0)."),
    ] = 0.80,
    run_harbor: Annotated[
        bool,
        typer.Option("--run-harbor/--skip-harbor", help="Run Harbor nop/oracle Docker verification after packaging."),
    ] = True,
    fresh: Annotated[
        bool,
        typer.Option("--fresh", help="Ignore cached portfolio/task artifacts and regenerate from scratch."),
    ] = False,
    delete_containers: Annotated[
        bool,
        typer.Option("--delete-containers", help="Delete Docker containers after each Harbor trial."),
    ] = False,
    project_root: Annotated[
        Path | None,
        typer.Option("--project-root", help="Path to the taskfactory project root."),
    ] = None,
) -> None:
    """Execute the full Track 1 Task Factory end-to-end (Stages 1 through 6)."""
    config = load_factory_config(project_root)
    repo_manager = RepoManager(config)
    provider = LiteLLMProvider(config)
    try:
        provider.validate_credentials_present()
    except LLMConfigurationError as exc:
        console.print(f"[yellow]{exc}[/yellow]")
        raise typer.Exit(code=1)

    pinned_path = config.workspaces_dir / "pinned_repo.json"
    if pinned_path.is_file():
        pinned = json.loads(pinned_path.read_text(encoding="utf-8"))
        cache_dir = config.repo_cache_dir
        base_commit = pinned["base_commit"]
        release_tag = pinned.get("release_tag")
    else:
        cache_dir = repo_manager.ensure_cloned()
        pinned_obj = repo_manager.resolve_stable_commit(cache_dir)
        base_commit = pinned_obj.commit_sha
        release_tag = pinned_obj.tag

    report = run_end_to_end_pipeline(
        config=config,
        provider=provider,
        repo_manager=repo_manager,
        source_repo_dir=cache_dir,
        base_commit=base_commit,
        release_tag=release_tag,
        task_count=count,
        min_mutation_score=min_mutation_score,
        run_harbor_docker=run_harbor,
        harbor_no_delete=not delete_containers,
        resume_cached=not fresh,
    )
    color = "green" if report.passed_end_to_end else "red"
    console.print(
        f"[{color}]Pipeline finished: passed={report.passed_end_to_end}, "
        f"packaged={len(report.packaged_task_dirs)} task(s), "
        f"min_mutation={report.quality_report.min_mutation_score:.0%}[/{color}]"
    )
    if not report.passed_end_to_end:
        raise typer.Exit(code=1)


@app.command("serve")
def serve(
    host: Annotated[
        str,
        typer.Option("--host", help="Bind address for the live web prototype server."),
    ] = "0.0.0.0",
    port: Annotated[
        int | None,
        typer.Option("--port", help="HTTP port (defaults to $PORT or 7860 for Hugging Face Spaces)."),
    ] = None,
    project_root: Annotated[
        Path | None,
        typer.Option("--project-root", help="Path to the taskfactory project root."),
    ] = None,
) -> None:
    """Launch the interactive TaskFactory web prototype (inspect, verify, gate lab, synthesize)."""
    import os
    import uvicorn

    from taskfactory.web import create_app

    resolved_port = port if port is not None else int(os.environ.get("PORT", "7860"))
    root = (project_root or Path.cwd()).resolve()
    console.print(f"[green]Starting TaskFactory Web UI at http://{host}:{resolved_port}[/green]")
    web_app = create_app(project_root=root)
    uvicorn.run(web_app, host=host, port=resolved_port, log_level="info")
