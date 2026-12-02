# Technical Explanation — Track 1: Coding Task Factory (`pallets/click`)

## 1. Objective & Design Philosophy

The goal of Track 1 (`Coding Task Factory`) is **not** to hand-write 5 benchmark tasks, but to build an automated, repeatable software factory (`taskfactory`) that analyzes a pinned open-source repository (`pallets/click`) at a verified release commit and synthesizes **5 behaviorally distinct, feature-development Harbor `0.25.0` tasks** backed by deterministic verification gates.

Our core architectural choice is a **Contract-First, Decoupled Two-Branch Synthesis Pipeline**:
1. Inspect the pinned repository statically via Python's `ast` module and `git log` to map safe extension seams and avoid features already added upstream.
2. Plan 5 tasks pinned to 5 **orthogonal behavioral axes** (`BehavioralAxis`), enforcing low lexical/semantic overlap (`cosine_similarity <= 0.35`) and non-overlapping `target_symbols` before writing code.
3. Generate an unambiguous `BehavioralContract` and agent-facing `instruction.md` (checked by anti-leakage and anti-bugfix linting in `lint_instruction_md`).
4. Synthesize the **reference implementation (`solution.patch`)** from `BehavioralContract` + targeted AST source context in an isolated checkout, verifying targeted pytest regression tests and patch cleanliness (`git apply --check`).
5. Separately synthesize **feature tests (`tests/test_feature_*.py`)** using **only** `instruction.md` and `BehavioralContract` — **never exposing `solution.patch`** to the test generator so test creation remains truly decoupled from solution internals.
6. Prove test validity through four deterministic gates before packaging into Harbor `0.25.0`:
   - **AST Security & Quality Gate** ([security_gate.py](file:///e:/innodata-hackthon/src/taskfactory/security_gate.py))
   - **Baseline (`nop`) Check** (`reward = 0.0` on unmodified Click `8.5.1`)
   - **Oracle Check** (`reward = 1.0` with `solution.patch` applied + `pass_to_pass` regression checks)
   - **AST Mutation Testing** (`>= 80%` killed mutants on added/modified Python lines)
   - **Realized Portfolio Variation Audit** ([variation_quality.py](file:///e:/innodata-hackthon/src/taskfactory/variation_quality.py))
   - **Harbor `0.25.0` Containerized Verification** (`harbor run -a nop` -> `0.0`, `harbor run -a oracle` -> `1.0` inside Docker).

---

## 2. Declared Models, Frameworks, and Tools (Zero-Budget Local Stack)

Per the Innodata AI Hackathon guidelines requiring declaration of all models and tools:

| Component | Exact Choice / Version | Role |
| :--- | :--- | :--- |
| **Target Starter Repository** | `pallets/click` tagged at `8.5.1` (`base_commit = cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`) | Clean Python CLI library; verified `2,356` baseline pytest passes on Windows host checkout (`16.94s`) |
| **LLM Provider & Model** | `gemini/gemini-3.5-flash-lite` via `litellm` | Structured JSON generation for portfolio planning, behavioral contracts, targeted source edits (`EditPlan`), and decoupled pytest test synthesis (`$0` free tier via `GEMINI_API_KEY`) |
| **Local Offline LLM Fallback** | Configurable `ollama` (`ollama/qwen2.5-coder:3b`) via `.env` | Supported in [config.py](file:///e:/innodata-hackthon/src/taskfactory/config.py) & [llm.py](file:///e:/innodata-hackthon/src/taskfactory/llm.py) if no cloud API key is configured |
| **Packaging & Evaluation Harness** | `harbor==0.25.0` (`harbor lint`, `harbor run`) | Builds container environments (`environment/Dockerfile`), runs `nop` & `oracle` grading (`reward.txt`), enforces schema `1.4` (`task.toml`) |
| **Container Engine** | Docker Desktop `29.10.1` (`python:3.12-slim` base image) | Executes isolated Linux container trials for `nop` and `oracle` verification |
| **Python & Tooling** | Python `3.12.13`, `uv`, `pytest==9.2.0`, `typer`, `pydantic`, `scikit-learn` (`TfidfVectorizer`), `tomli-w` | CLI orchestration, strict schema validation, TF-IDF cosine diversity scoring, AST mutation & static checks |

---

## 3. Pipeline Architecture (Stage by Stage)

```
  pallets/click @ 8.5.1 (cf19179e8e2fd54c601378cec9e0d21bb12b6fb1)
         │
         ▼
  [Stage 2] Repo Cartographer & Planner (repo_adapter.py, planner.py)
   • Python AST indexing (17 modules, 8 seams, 21 test files)
   • Upstream commit indexing (35 post-8.5.1 commits) to block upstream overlaps
   • 5-axis portfolio proposal + TF-IDF diversity gate (cosine <= 0.35)
         │
         ▼
  [Stage 3] Contract + Solution Synthesis (spec_generator.py, patch_synthesizer.py)
   • BehavioralContract -> clean instruction.md (anti-leakage & anti-bugfix lint)
   • Verbatim search/replace EditPlan on AST-sliced module context
   • Security AST audit + targeted pytest regression + clean git apply check
         │
         ▼
  [Stage 4] Decoupled Tests + AST Mutation Gate (test_synthesizer.py, mutation_tester.py, security_gate.py)
   • Tests generated strictly from instruction.md + BehavioralContract (zero patch leakage)
   • nop check (all feature tests fail -> 0.0) & oracle check (all pass -> 1.0)
   • AST mutation engine injects ConditionNegate/CompareOpFlip/BoolOpFlip/ReturnNone/etc. (>= 80% killed)
         │
         ▼
  [Stage 5] Realized Variation & Quality Audit (variation_quality.py)
   • Instruction cosine <= 0.42 | Patch code cosine <= 0.45 | AST constructs | 5/5 axes
         │
         ▼
  [Stage 6] Harbor 0.25.0 Packaging & Docker Run (packager.py, harbor_schema.py, harbor_runner.py)
   • Exports outputs/tasks/<slug>/ ({instruction.md, task.toml, environment/, solution/, tests/})
   • Runs `harbor run -a nop` (0.0) & `harbor run -a oracle` (1.0) in Docker containers
```

---

## 4. Key Architectural Decisions & Assumptions

1. **Clean Stable Release Anchor (`8.5.1`) + Upstream Non-Existence Filter:**
   Instead of using an unstable `HEAD` or already-modified tree, [repo_manager.py](file:///e:/innodata-hackthon/src/taskfactory/repo_manager.py) resolves the stable Git release tag `8.5.1` (`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`), verifies baseline tests pass (`2,356 passed`), and records every post-tag commit (`35` upstream commits in `cartography.json`) so [planner.py](file:///e:/innodata-hackthon/src/taskfactory/planner.py) blocks features that already exist upstream.

2. **AST-Sliced Context + Exact Search/Replace Patching (for Compact Free-Tier LLMs):**
   `src/click/core.py` is nearly 4,000 lines (~150+ KB). Asking a lightweight `$0`-tier model (`gemini/gemini-3.5-flash-lite`) to output raw unified diffs against large files causes hunk offset errors and truncation. Instead, `_extract_targeted_ast_context` in [patch_synthesizer.py](file:///e:/innodata-hackthon/src/taskfactory/patch_synthesizer.py) slices only imports, exact AST spans for target symbols (`Group`, `Context`, etc.), and the module tail, then validates and applies structured `EditPlan` search/replace edits with `ast.parse` checks and automatically extracts an exact `git diff --binary` patch.

3. **Meaningful Variation Enforced at Two Independent Checkpoints:**
   - **Pre-Synthesis ([planner.py](file:///e:/innodata-hackthon/src/taskfactory/planner.py)):** Seeds 5 orthogonal behavioral axes (`PARAMETER_PARSING_TYPES`, `COMMAND_DISPATCH_LIFECYCLE`, `CONTEXT_ENV_RESOLUTION`, `DIAGNOSTICS_ERROR_RECOVERY`, `OUTPUT_FORMATTING_TESTING`), verifies distinct `target_symbols`, enforces TF-IDF cosine `<= 0.35`, and blocks upstream commit overlap (`token_overlap >= 3` or `cosine >= 0.35`).
   - **Post-Synthesis ([variation_quality.py](file:///e:/innodata-hackthon/src/taskfactory/variation_quality.py)):** Measures the *actual generated outputs* — rendered `instruction.md` cosine (`0.1343 <= 0.42`), added patch code identifier cosine (`0.0325 <= 0.45`), introduced AST constructs (`RegExPattern`, `to_dict`, `write_grid`, etc.), `fail_to_pass`/`pass_to_pass` counts, and AST mutation scores (`>= 0.80`). Notice tasks #2 and #3 both touch `src/click/core.py` (`File Jaccard = 1.0`) because `Group` dispatch and `Context` parameter aliases live in `core.py`, yet their patch code cosine is `0.0118` and their instruction cosine is `0.0479` (`verdict = DISTINCT`).

4. **Decoupled Test Synthesis + AST Mutation Gate (`>= 80%`):**
   - [test_synthesizer.py](file:///e:/innodata-hackthon/src/taskfactory/test_synthesizer.py) never receives `solution.patch`, preventing self-grading bias.
   - To make sure passing tests actually verify feature behavior deeply, [mutation_tester.py](file:///e:/innodata-hackthon/src/taskfactory/mutation_tester.py) identifies added/modified lines in `solution.patch`, generates up to 8 targeted AST mutants (`ConditionNegate`, `CompareOpFlip`, `BoolOpFlip`, `BinOpFlip`, `ReturnNone`, `BoolConstFlip`, `IntConstTweak`, excluding docstrings), runs pytest against each mutant in an isolated checkout, and requires `mutation_score >= 0.80`.

5. **Resilient Contract Determinism & Security Hygiene:**
   - [spec_generator.py](file:///e:/innodata-hackthon/src/taskfactory/spec_generator.py) requires exact callback signatures, positional argument ordering, and return/exception semantics in `BehavioralContract` so independent solution synthesis and test synthesis agree without leaking code across stages.
   - [config.py](file:///e:/innodata-hackthon/src/taskfactory/config.py) (`build_sanitized_env`) strips API keys/secret environment variables before invoking subprocesses, tests, or `harbor run`.
   - [security_gate.py](file:///e:/innodata-hackthon/src/taskfactory/security_gate.py) rejects network calls (`requests`, `urllib`, `socket`), `subprocess(..., shell=True)`, dynamic code execution (`eval`, `exec`), and empty/tautological test functions (`assert True`).

6. **Container-Isolated Harbor `0.25.0` Verification:**
   - Every task Dockerfile (`outputs/tasks/<slug>/environment/Dockerfile`) builds `python:3.12-slim`, clones `pallets/click`, checks out detached commit `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`, and runs `pip install --no-cache-dir pytest==9.2.0` and `pip install --no-cache-dir -e .`.
   - `tests/grade.py` executes `fail_to_pass` tests plus targeted `pass_to_pass` regression tests inside the container, enforcing `reward = 0.0` if any regression fails and fractional/binary reward on feature tests (`1.0` only when 100% pass), writing `/logs/verifier/reward.txt` and `grading_summary.json`.

---

## 5. Core Assumptions & Known Scope Boundaries

- **Targeted Regression Subset inside Container Grading:** Running all 2,356 Click tests in both `nop` and `oracle` for all 5 tasks (10 container runs) adds container test latency; `pass_to_pass.json` runs the contract's module-aligned Click regression files (38–80 tests per task), while baseline `init-repo` validates the full 2,356-test upstream Click suite. Users or judges can run full pytest inside any container if desired.
- **Docker Network Access During Image Build:** `Dockerfile` clones `pallets/click` and installs `pytest==9.2.0` from PyPI at image build time (while `network_mode = "public"` in `task.toml`, generated tests and solution patches themselves make zero network calls).
- **LLM Quotas & Determinism:** Results use `gemini/gemini-3.5-flash-lite`; transient free-tier rate limits or HTTP `503` errors trigger exponential-backoff retries or fallback inside [llm.py](file:///e:/innodata-hackthon/src/taskfactory/llm.py). Because synthesis caches clean verified artifacts in `workspaces/synthesized/` by default (`resume_cached=True`), partial multi-task runs resume cleanly; passing `--fresh` regenerates everything from scratch.
