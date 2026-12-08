---
title: TaskFactory — Innodata Track 1
emoji: 🏭
colorFrom: blue
colorTo: indigo
sdk: docker
app_port: 7860
short_description: Contract-first Coding Task Factory (Harbor 0.25.0)
---

# TaskFactory — Automated Coding Benchmark Task Factory (`pallets/click`)

> **Innodata Frontier AI Hackathon 2026 — Track 1 (`Coding Task Factory`)**  
> An automated, contract-first software task factory built on **`pallets/click` @ `8.5.1`** (`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`) that plans, synthesizes, mutation-tests, audits, and packages **5 behaviorally distinct feature-development tasks** strictly compliant with **Harbor `0.25.0`** (`nop = 0.0`, `oracle = 1.0` in Docker).

---

## Live Verified Results Snapshot

| Metric / Check | Verified Result | Source Artifact / Evidence |
| :--- | :--- | :--- |
| **Target Starter Repository** | `pallets/click` tagged `8.5.1` (`2,356` baseline pytest passed) | [outputs/pipeline_execution_report.json](outputs/pipeline_execution_report.json) |
| **Generated Harbor `0.25.0` Tasks** | **5 / 5** inspectable task bundles (`harbor lint`: 0 issues) | [outputs/tasks/](outputs/tasks) |
| **Live Docker Harbor Validation** | **5 / 5 PASS** (`nop = 0.0`, `oracle = 1.0` across 10 trials) | [outputs/harbor_validation_report.json](outputs/harbor_validation_report.json) |
| **AST Mutation Testing (`>= 80%`)** | **4 tasks at `88%` (`0.875`), 1 task at `100%` (`1.0`)** | [docs/VALIDATION_EVIDENCE.md](docs/VALIDATION_EVIDENCE.md) |
| **Realized Portfolio Variation Audit** | **PASS** — `5/5` axes, max instruction cos `0.1343`, max code cos `0.0325` | [outputs/variation_quality_report.md](outputs/variation_quality_report.md) |
| **Automated Pipeline Test Suite** | **`27 passed`** (`0` failed, `0` skipped) via `pytest -v` | [tests/](tests) |
| **LLM & Execution Budget** | **`$0` Free Tier** (`gemini/gemini-3.5-flash-lite` + local Docker) | [.env.example](.env.example) |

---

## Why This Factory Exists & Core Design Pillars

Rather than hand-writing benchmark tasks, Track 1 evaluates whether an automated factory can reliably manufacture realistic, non-trivial feature-development tasks directly from a clean repository commit without self-grading bias or cloned ideas:

1. **Clean Release Anchor & Upstream Novelty Guard:** Pins stable release **`8.5.1`** (`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`), verifies the full `2,356`-test suite passes at baseline, and indexes **`35` post-`8.5.1` upstream commits** so proposals never duplicate features already merged upstream.
2. **Orthogonal 5-Axis Variation (Pre- & Post-Synthesis):** Enforces **5 distinct behavioral axes** before synthesis (TF-IDF cosine `<= 0.35`, symbol/seam separation) and re-audits realized outputs after synthesis (rendered `instruction.md` cosine `<= 0.42`, added patch code cosine `<= 0.45`, distinct AST constructs).
3. **Contract-First, Decoupled Two-Branch Synthesis:** Generates an unambiguous `BehavioralContract` + clean `instruction.md` (linted against path/answer leakage and bug-fix framing). Reference patching (`patch_synthesizer.py`) and feature test writing (`test_synthesizer.py`) are **strictly separated** — tests are written solely from `instruction.md` and `BehavioralContract`, never seeing `solution.patch`.
4. **7-Operator AST Mutation Gate (`>= 80%`):** Deliberately injects faults (`ConditionNegate`, `CompareOpFlip`, `BoolOpFlip`, `BinOpFlip`, `ReturnNone`, `BoolConstFlip`, `IntConstTweak`) onto modified source lines (excluding docstrings) inside isolated git checkouts, requiring tests to kill at least 80% of mutants before packaging.
5. **Harbor `0.25.0` Container Verification:** Exports complete `schema_version = "1.4"` Harbor bundles and validates both `harbor run -a nop` (`0.0`) and `harbor run -a oracle` (`1.0`) inside isolated `python:3.12-slim` Docker containers.

---

## End-to-End Architecture

```mermaid
flowchart TD
    A["pallets/click @ 8.5.1<br/>(2,356 baseline tests pass)"] --> B["Stage 2: AST Cartographer & Planner<br/>17 modules, 8 seams, 35 upstream commits<br/>5-axis plan + TF-IDF diversity gate <= 0.35"]
    B --> C["Stage 3A: Contract & Spec Writer<br/>BehavioralContract + clean instruction.md<br/>Anti-leakage & anti-bugfix lint"]
    C --> D["Stage 3B: Reference Patch Synthesizer<br/>AST-sliced context + verbatim EditPlan<br/>Targeted regression + git apply check"]
    C --> E["Stage 4: Decoupled Test Synthesizer<br/>Zero patch exposure<br/>Security AST audit + nop=0.0 + oracle=1.0"]
    D --> E
    E --> F["Stage 4B: 7-Operator AST Mutation Gate<br/>Must kill >= 80% mutants on added code"]
    F --> G["Stage 5: Realized Variation Audit<br/>Instruction cos <= 0.42 | Patch cos <= 0.45"]
    G --> H["Stage 6: Harbor 0.25.0 Packager & Docker Run<br/>outputs/tasks/ + nop=0.0 & oracle=1.0"]
```

---

## Portfolio Showcase: The 5 Validated Harbor `0.25.0` Tasks

Every generated task adds a genuine, previously non-existent feature to `pallets/click` `8.5.1` (zero bug fixes):

| # | Task Slug | Behavioral Axis | New Feature & Public API Added | Target Module (+Lines) | Feature / Regression Tests | AST Mutation | Docker `nop` → `oracle` |
| :---: | :--- | :--- | :--- | :--- | :---: | :---: | :---: |
| **1** | [`custom-regex-param-type`](outputs/tasks/custom-regex-param-type) | `parameter_parsing_types` | Introduces `RegExPattern(ParamType)` compiling regex strings or precompiled patterns with optional `group_dict=True` named capture extraction ([spec](outputs/tasks/custom-regex-param-type/instruction.md), [patch](outputs/tasks/custom-regex-param-type/solution/solution.patch), [tests](outputs/tasks/custom-regex-param-type/tests/test_feature_custom_regex_param_type.py)) | `src/click/types.py` (+50) | `7` feature / `80` reg (`200` host) | `88%` (`7/8`) | `0.0` → **`1.0`** |
| **2** | [`command-group-middleware-pipeline`](outputs/tasks/command-group-middleware-pipeline) | `command_dispatch_lifecycle` | Adds `@group.middleware` / `@group.middleware()` decorator and `Group(middlewares=...)` FIFO interception pipeline `(ctx, call_next)` ([spec](outputs/tasks/command-group-middleware-pipeline/instruction.md), [patch](outputs/tasks/command-group-middleware-pipeline/solution/solution.patch), [tests](outputs/tasks/command-group-middleware-pipeline/tests/test_feature_command_group_middleware_pipeline.py)) | `src/click/core.py` (+75) | `5` feature / `80` reg (`115` host) | `100%` (`8/8`) | `0.0` → **`1.0`** |
| **3** | [`context-parameter-source-alias-mapper`](outputs/tasks/context-parameter-source-alias-mapper) | `context_env_resolution` | Extends `Context` & `get_parameter_source` with `parameter_aliases` and `parameter_source_fallbacks`, priority conflict rules & child context inheritance ([spec](outputs/tasks/context-parameter-source-alias-mapper/instruction.md), [patch](outputs/tasks/context-parameter-source-alias-mapper/solution/solution.patch), [tests](outputs/tasks/context-parameter-source-alias-mapper/tests/test_feature_context_parameter_source_alias_mapper.py)) | `src/click/core.py` (+30) | `4` feature / `72` reg | `88%` (`7/8`) | `0.0` → **`1.0`** |
| **4** | [`structured-json-diagnostics-error`](outputs/tasks/structured-json-diagnostics-error) | `diagnostics_error_recovery` | Implements `to_dict()` across `ClickException`, `UsageError`, and `BadParameter` with error metadata, context paths & chained `__cause__`/`__context__` ([spec](outputs/tasks/structured-json-diagnostics-error/instruction.md), [patch](outputs/tasks/structured-json-diagnostics-error/solution/solution.patch), [tests](outputs/tasks/structured-json-diagnostics-error/tests/test_feature_structured_json_diagnostics_error.py)) | `src/click/exceptions.py` (+37) | `6` feature / `79 passed, 1 skipped` (`80` total) | `88%` (`7/8`) | `0.0` → **`1.0`** |
| **5** | [`tabular-grid-help-formatter`](outputs/tasks/tabular-grid-help-formatter) | `output_formatting_testing` | Adds `HelpFormatter.write_grid(rows, headers=..., border=True, col_spacing=2)` for boxed/borderless grids, multiline cells & width wrapping ([spec](outputs/tasks/tabular-grid-help-formatter/instruction.md), [patch](outputs/tasks/tabular-grid-help-formatter/solution/solution.patch), [tests](outputs/tasks/tabular-grid-help-formatter/tests/test_feature_tabular_grid_help_formatter.py)) | `src/click/formatting.py` (+103) | `8` feature / `38` reg | `88%` (`7/8`) | `0.0` → **`1.0`** |

> Full pairwise similarity table (10 pairs) and self-repair logs are documented in [outputs/variation_quality_report.md](outputs/variation_quality_report.md) and [docs/VALIDATION_EVIDENCE.md](docs/VALIDATION_EVIDENCE.md).

---

## Inside Every Harbor `0.25.0` Task Package

Each directory under [outputs/tasks/](outputs/tasks) follows the official Harbor `0.25.0` specification (`schema_version = "1.4"`):

```text
outputs/tasks/<slug>/
├── instruction.md                  # Sole specification visible to solver agents (anti-leakage linted)
├── task.toml                       # Harbor metadata: repo, full 40-char base_commit, release tag, timeouts
├── environment/
│   └── Dockerfile                  # Builds python:3.12-slim, clones pallets/click @ cf19179..., installs pytest==9.2.0 & click
├── solution/
│   ├── solution.patch              # Verified unified git diff reference patch
│   └── solve.sh                    # Applies /solution/solution.patch for Harbor oracle runs
└── tests/
    ├── test_feature_<slug>.py      # Decoupled pytest feature suite (mutation-verified >= 80%)
    ├── fail_to_pass.json           # Node IDs that must fail on nop and pass on oracle
    ├── pass_to_pass.json           # Targeted Click regression node IDs
    ├── grade.py                    # JUnit XML verifier writing /logs/verifier/reward.txt & grading_summary.json
    └── test.sh                     # Container test entrypoint
```

### Container Reward Formula (`tests/grade.py`)
- **`reward = 0.0`** if any `pass_to_pass` regression test fails, or if 0 feature tests pass / collection fails without a solution (`nop`).
- **`reward = 1.0`** only when **all** `fail_to_pass` feature tests AND **all** `pass_to_pass` regression tests pass (`oracle`).
- **Fractional reward** (`round(feat_passed / feat_total, 4)`) when regressions pass cleanly and a subset of feature tests pass.

---

## Quickstart & Reproduction Guide (Windows PowerShell)

### Prerequisites
1. **Python `3.12+`**, **`uv`**, and **Git**
2. **Docker Desktop** running (Linux containers mode — required for `verify-harbor` / `harbor run`)
3. A **`$0` Free-Tier API key** (`GEMINI_API_KEY` or `GROQ_API_KEY`) **or** local **Ollama** (`ollama/qwen2.5-coder:3b`)

### 1. Setup & Environment Check
```powershell
# Create virtual environment and install taskfactory + harbor==0.25.*
uv venv --python 3.12 .venv
uv pip install --python .venv\Scripts\python.exe -e .

# Create local .env from template and configure your free-tier key (never commit .env!)
Copy-Item .env.example .env

# Verify Python, Git, uv, Harbor CLI 0.25.0, Docker daemon, LLM config, and repo cache
.venv\Scripts\taskfactory.exe doctor
```

### 2. Reproduce Pipeline, Audit & Live Docker Matrix
```powershell
# Run full Track 1 pipeline end-to-end (omit --fresh to resume cached verified tasks)
.venv\Scripts\taskfactory.exe run-pipeline --count 5 --skip-harbor --fresh

# Audit cross-task behavioral & code variation
.venv\Scripts\taskfactory.exe audit-variation

# Statically lint all 5 packaged tasks using Harbor CLI 0.25.0
foreach ($d in Get-ChildItem -Directory outputs\tasks) { .venv\Scripts\harbor.exe lint $d.FullName }

# Run all 5 tasks in live Docker containers (nop=0.0 & oracle=1.0 -> saves outputs/harbor_validation_report.json)
.venv\Scripts\taskfactory.exe verify-harbor --delete-containers
```

### 3. Run Individual Harbor `0.25.0` Commands Directly (What Judges Run)
```powershell
# Baseline check inside Docker (expected reward: 0.0)
.venv\Scripts\harbor.exe run -p outputs\tasks\custom-regex-param-type -a nop -k 1 -o jobs --no-delete -y

# Oracle check inside Docker (expected reward: 1.0)
.venv\Scripts\harbor.exe run -p outputs\tasks\custom-regex-param-type -a oracle -k 1 -o jobs --no-delete -y
```

### 4. Step-by-Step Modular CLI Commands
```powershell
.venv\Scripts\taskfactory.exe init-repo            # Clone & pin Click 8.5.1, run 2,356 baseline tests
.venv\Scripts\taskfactory.exe inspect-repo         # AST cartography -> workspaces/cartography.json
.venv\Scripts\taskfactory.exe generate-portfolio   # Propose & diversity-gate 5 orthogonal tasks
.venv\Scripts\taskfactory.exe synthesize-solution  # Contracts, instruction.md & regression-safe patches
.venv\Scripts\taskfactory.exe synthesize-tests     # Decoupled feature tests + >=80% AST mutation gate
.venv\Scripts\taskfactory.exe audit-variation      # Realized instruction, patch code & AST variation report
.venv\Scripts\taskfactory.exe package-tasks        # Export Harbor 0.25.0 bundles under outputs/tasks/
.venv\Scripts\taskfactory.exe verify-harbor        # Docker nop (0.0) & oracle (1.0) matrix validation
```

### 5. Launch the Interactive Web Prototype (or Deploy to Hugging Face Spaces)
```powershell
# Launch local web UI + REST API (/docs) on http://localhost:7860
.venv\Scripts\taskfactory.exe serve --port 7860
```
- **Hugging Face Spaces (Docker SDK):** Ready out of the box via root [Dockerfile](Dockerfile) (`USER 1000`, `app_port: 7860`, pre-warmed `pallets/click @ 8.5.1` cache + `cartography.json`) and YAML frontmatter at the top of this `README.md`. Configure `GEMINI_API_KEY` (and optional `TASKFACTORY_DEMO_MAX_LIVE_RUNS=5`) in Space Secrets; evaluators can also test with their own key (BYOK).

### 6. Run Automated Unit & Offline Integration Tests
```powershell
.venv\Scripts\python.exe -m pytest -v
```

---

## Declared Models, Tools & Security Controls

In accordance with Innodata Hackathon documentation rules:
- **LLM Model & SDK:** `gemini/gemini-3.5-flash-lite` via `litellm` (free-tier `GEMINI_API_KEY`; optional `GROQ_API_KEY`, `openai_compatible`, or local offline `ollama/qwen2.5-coder:3b` via [.env.example](.env.example)).
- **Evaluation & Packaging:** `harbor==0.25.0` (`harbor lint`, `harbor run`), Docker Desktop `29.10.1` (`python:3.12-slim`), `pytest==9.2.0`.
- **Core Python & Web Stack:** Python `3.12.13`, `fastapi`, `uvicorn`, `typer`, `pydantic`, `scikit-learn` (`TfidfVectorizer`), `tomli-w`, `uv`.
- **Security & Isolation Guardrails:**
  - [build_sanitized_env()](src/taskfactory/config.py) strips secret/API environment variables before running subprocesses, Click tests, or `harbor run`.
  - [security_gate.py](src/taskfactory/security_gate.py) rejects network imports/calls (`requests`, `urllib`, `socket`), `subprocess(..., shell=True)`, `eval`/`exec`, path traversals, and empty/trivial test assertions.
  - [web_service.py](src/taskfactory/web_service.py) isolates live web verification/synthesis in temporary checkouts with sliding-window demo quota and BYOK secret redaction.

---

## Documentation & Repository Index

- **[docs/TECHNICAL_EXPLANATION.md](docs/TECHNICAL_EXPLANATION.md)** — Detailed architecture, AST-sliced patching rationale, two-stage variation checks, mutation testing mechanics, declared models/tools, and design assumptions.
- **[docs/VALIDATION_EVIDENCE.md](docs/VALIDATION_EVIDENCE.md)** — Complete Docker Harbor validation tables, per-task mutation results, offline `pytest` coverage, recorded self-repair logs, and engineering fixes made during integration.
- **[docs/DEMO_AND_SUBMISSION_CHECKLIST.md](docs/DEMO_AND_SUBMISSION_CHECKLIST.md)** — Ready-to-run terminal demo script and pre-submission checklist for Hack2Skill.

```text
├── src/taskfactory/
│   ├── cli.py                  # Typer CLI entrypoints (doctor -> run-pipeline -> serve)
│   ├── config.py               # .env loader & build_sanitized_env() secret stripping
│   ├── environment_check.py    # Python/Git/uv/Harbor/Docker/LLM diagnostics
│   ├── repo_manager.py         # Git clone, release tag resolution & isolated worktrees
│   ├── repo_adapter.py         # Python AST cartographer, seams & upstream commit scanner
│   ├── planner.py              # 5-axis diversity planner & upstream conflict filter
│   ├── llm.py                  # LiteLLM wrapper + structured JSON parsing + retry/fallback
│   ├── spec_generator.py       # BehavioralContract synthesis + instruction.md linting
│   ├── patch_synthesizer.py    # AST-sliced verbatim EditPlan synthesizer + regression check
│   ├── test_synthesizer.py     # Decoupled fail_to_pass / pass_to_pass synthesizer & dual check
│   ├── mutation_tester.py      # 7-operator AST mutation engine (>= 80% kill gate)
│   ├── security_gate.py        # Static AST audit blocking unsafe code/trivial tests
│   ├── variation_quality.py    # Realized instruction, patch code & AST diversity audit
│   ├── harbor_schema.py        # Harbor 0.25.0 task.toml & directory layout schema validator
│   ├── packager.py             # Generates Harbor 0.25.0 task directories & grade.py verifier
│   ├── harbor_runner.py        # Subprocess runner for Docker `harbor run` nop/oracle trials
│   ├── pipeline.py             # End-to-end Stages 1–6 orchestrator with resumable caching
│   ├── web_service.py          # Isolated web execution, zip packaging & rate-limited quota
│   ├── web.py                  # FastAPI prototype server & REST API (/docs)
│   └── static/index.html       # Self-contained evaluator web UI
├── tests/                      # Unit & offline integration tests (Stages 1–7)
├── docs/                       # Technical explanation, validation proof & demo checklist
├── outputs/
│   ├── tasks/                  # 5 validated, inspectable Harbor 0.25.0 sample task packages
│   ├── harbor_validation_report.json
│   ├── pipeline_execution_report.json
│   ├── variation_quality_report.json
│   └── variation_quality_report.md
├── Dockerfile                  # Hugging Face Spaces Docker SDK container (UID 1000, port 7860)
├── .dockerignore               # Excludes .env, .venv, local worktrees, and temp logs
├── .env.example                # Zero-secret environment configuration template
├── .gitignore                  # Excludes .env, .venv/, workspaces/, jobs/; keeps outputs/ inspectable
└── pyproject.toml              # Package metadata & Harbor 0.25.* + FastAPI dependencies
```
