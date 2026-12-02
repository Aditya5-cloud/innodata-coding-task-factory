# Innodata AI Hackathon 2026 — Track 1: Coding Task Factory (`pallets/click`)

An automated, contract-first **Coding Task Factory (`taskfactory`)** built for **Track 1 of the Innodata Frontier AI Hackathon 2026**. It statically inspects **`pallets/click`** at stable release **`8.5.1`** (`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`), plans and synthesizes **5 behaviorally distinct feature-development tasks**, generates decoupled pytest suites verified by **AST mutation testing (`>= 80%`)**, audits cross-task variation, packages compliant **Harbor `0.25.0`** task bundles, and validates every bundle inside **Docker containers** (`nop = 0.0`, `oracle = 1.0`).

---

## Verified Final Status & Metrics

- **Target Starter Repo:** `pallets/click` @ `8.5.1` (`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`) — `2,356` baseline pytest tests pass
- **Tasks Synthesized & Packaged:** **5/5** Harbor `0.25.0` tasks in [outputs/tasks/](file:///e:/innodata-hackthon/outputs/tasks) (`harbor lint` passes with zero issues on all 5)
- **Live Docker Harbor Matrix (`verify-harbor`):** **5/5 PASS** (`nop = 0.0`, `oracle = 1.0` across all 10 container runs — see [harbor_validation_report.json](file:///e:/innodata-hackthon/outputs/harbor_validation_report.json))
- **AST Mutation Kill Scores:** Minimum `88%` (`0.875`; up to `100%` on `command-group-middleware-pipeline`)
- **Portfolio Variation Audit (`audit-variation`):** `PASS` (`5/5` distinct behavioral axes, `max_instruction_cosine = 0.1343`, `max_patch_code_cosine = 0.0325` — see [variation_quality_report.md](file:///e:/innodata-hackthon/outputs/variation_quality_report.md))
- **Offline Unit & Pipeline Tests (`pytest -v`):** **`23 passed`** (`0` failed, `0` skipped)

### Packaged Sample Tasks Summary

| # | Task Slug | Behavioral Axis | Target File | AST Mutation | Docker `nop` | Docker `oracle` |
| :---: | :--- | :--- | :--- | :---: | :---: | :---: |
| 1 | [custom-regex-param-type](file:///e:/innodata-hackthon/outputs/tasks/custom-regex-param-type) | `parameter_parsing_types` | `src/click/types.py` | `88%` (`0.875`) | `0.0` | `1.0` |
| 2 | [command-group-middleware-pipeline](file:///e:/innodata-hackthon/outputs/tasks/command-group-middleware-pipeline) | `command_dispatch_lifecycle` | `src/click/core.py` | `100%` (`1.0`) | `0.0` | `1.0` |
| 3 | [context-parameter-source-alias-mapper](file:///e:/innodata-hackthon/outputs/tasks/context-parameter-source-alias-mapper) | `context_env_resolution` | `src/click/core.py` | `88%` (`0.875`) | `0.0` | `1.0` |
| 4 | [structured-json-diagnostics-error](file:///e:/innodata-hackthon/outputs/tasks/structured-json-diagnostics-error) | `diagnostics_error_recovery` | `src/click/exceptions.py` | `88%` (`0.875`) | `0.0` | `1.0` |
| 5 | [tabular-grid-help-formatter](file:///e:/innodata-hackthon/outputs/tasks/tabular-grid-help-formatter) | `output_formatting_testing` | `src/click/formatting.py` | `88%` (`0.875`) | `0.0` | `1.0` |

---

## Documentation Deliverables

- **[Technical Explanation](file:///e:/innodata-hackthon/docs/TECHNICAL_EXPLANATION.md):** Design decisions, pipeline architecture, declared models & tools (`gemini/gemini-3.5-flash-lite`, Harbor `0.25.0`, Docker `29.10.1`), two-stage task variation strategy, AST mutation design, and assumptions.
- **[Validation Evidence](file:///e:/innodata-hackthon/docs/VALIDATION_EVIDENCE.md):** Live Docker Harbor matrix metrics, mutation testing results, pytest suite results, real repair traces, and engineering fixes applied during integration.
- **[Walkthrough Demo & Submission Checklist](file:///e:/innodata-hackthon/docs/DEMO_AND_SUBMISSION_CHECKLIST.md):** Ready-to-record 2–3 minute CLI demo script and Hack2Skill Track 1 final checklist.

---

## Quick Setup & Reproduction (Windows PowerShell)

### Prerequisites
1. **Python 3.12+**, **`uv`**, and **Git**
2. **Docker Desktop** running (Linux containers enabled — required for `verify-harbor` / `harbor run`)
3. A **`$0` Free-Tier LLM key** (`GEMINI_API_KEY` or `GROQ_API_KEY`) **or** local **Ollama** (`ollama/qwen2.5-coder:3b`)

### 1. Install & Verify Environment
```powershell
# Create virtual environment and install taskfactory + harbor==0.25.*
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -e .

# Create local environment file and configure your free-tier key (never commit .env!)
Copy-Item .env.example .env

# Run environment diagnostics (Python, Git, uv, Harbor CLI, Docker, LLM config)
.venv\Scripts\taskfactory.exe doctor
```

### 2. Run the Task Factory End-to-End
```powershell
# Option A: Full automated run (synthesizes 5 tasks, audits variation, packages Harbor 0.25.0, skips Docker build)
.venv\Scripts\taskfactory.exe run-pipeline --count 5 --skip-harbor --fresh

# Option B: Re-verify variation metrics & lint packaged Harbor tasks
.venv\Scripts\taskfactory.exe audit-variation
foreach ($d in Get-ChildItem -Directory outputs\tasks) { .venv\Scripts\harbor.exe lint $d.FullName }

# Option C: Run full live Docker validation (nop=0.0 & oracle=1.0 for all 5 tasks)
.venv\Scripts\taskfactory.exe verify-harbor --delete-containers
```

### 3. Step-by-Step Stage CLI Commands
```powershell
.venv\Scripts\taskfactory.exe init-repo            # Clone & pin Click 8.5.1, verify baseline 2,356 tests
.venv\Scripts\taskfactory.exe inspect-repo         # Build AST seam + upstream commit cartography
.venv\Scripts\taskfactory.exe generate-portfolio   # Propose & diversity-check 5 orthogonal tasks
.venv\Scripts\taskfactory.exe synthesize-solution  # Generate contracts, instruction.md & regression-safe patches
.venv\Scripts\taskfactory.exe synthesize-tests     # Generate decoupled feature tests & run >=80% AST mutation tests
.venv\Scripts\taskfactory.exe audit-variation      # Verify realized behavioral & patch code uniqueness
.venv\Scripts\taskfactory.exe package-tasks        # Export Harbor 0.25.0 packages under outputs/tasks/
.venv\Scripts\taskfactory.exe verify-harbor        # Run Harbor nop & oracle Docker trials
```

### 4. Run Automated Offline Unit & Pipeline Tests
```powershell
.venv\Scripts\python.exe -m pytest -v
```

---

## Repository Structure

```text
├── src/taskfactory/
│   ├── cli.py                  # Typer CLI entrypoints (doctor -> run-pipeline)
│   ├── config.py               # .env loader & build_sanitized_env() secret stripping
│   ├── environment_check.py    # Python/Git/uv/Harbor/Docker/LLM diagnostics
│   ├── repo_manager.py         # Git clone, clean tag resolution, isolated worktrees
│   ├── repo_adapter.py         # Python AST cartography, seams & upstream commit scanner
│   ├── planner.py              # 5-axis diversity planner & upstream conflict filter
│   ├── llm.py                  # LiteLLM wrapper + structured JSON parsing + backoff/fallback
│   ├── spec_generator.py       # BehavioralContract synthesis + instruction.md linting
│   ├── patch_synthesizer.py    # AST-sliced verbatim EditPlan synthesizer + regression check
│   ├── test_synthesizer.py     # Decoupled fail_to_pass / pass_to_pass synthesizer & dual check
│   ├── mutation_tester.py      # 7-operator AST mutation engine (>= 80% kill threshold)
│   ├── security_gate.py        # Static AST audit blocking unsafe patterns/trivial tests
│   ├── variation_quality.py    # Realized instruction, patch code & AST diversity audit
│   ├── harbor_schema.py        # Harbor 0.25.0 task.toml & directory layout validator
│   ├── packager.py             # Generates Harbor 0.25.0 task directories & grade.py runner
│   ├── harbor_runner.py        # Subprocess wrapper around `harbor run` nop/oracle in Docker
│   └── pipeline.py             # End-to-end Stages 1–6 orchestrator with caching
├── tests/                      # 23 unit & offline integration tests (Stages 1–6)
├── docs/                       # Technical explanation, validation proof & demo checklist
├── outputs/tasks/              # 5 validated, inspectable Harbor 0.25.0 sample task packages
├── outputs/*.{json,md}         # Pipeline, variation audit & Docker Harbor validation reports
├── .env.example                # Zero-secret environment template
└── pyproject.toml              # Package metadata & Harbor 0.25.* dependencies
```
