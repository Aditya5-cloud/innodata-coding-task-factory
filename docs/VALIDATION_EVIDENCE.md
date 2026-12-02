# Validation Evidence — Track 1: Coding Task Factory

All evidence below is directly recorded from actual command runs, JSON reports, and generated workspace artifacts in `e:\innodata-hackthon`.

---

## 1. Environment & Pinned Starter Repository Verification

- **Target Repository:** `pallets/click`
- **Release Tag:** `8.5.1`
- **Base Commit (`base_commit`):** `cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`
- **Baseline Upstream Test Suite ([pinned_repo.json](file:///e:/innodata-hackthon/workspaces/pinned_repo.json)):**
  - `2,356 passed`, `0 failed` (`return_code = 0`, duration `16.94s`)
- **Repository Cartography ([cartography.json](file:///e:/innodata-hackthon/workspaces/cartography.json)):**
  - `17` Python source modules indexed, `8` extension seams, `21` test files, `35` upstream commits indexed after `8.5.1`.
- **Docker Engine & Harbor:** Docker Desktop `29.10.1`, `harbor==0.25.0`, LLM model `gemini/gemini-3.5-flash-lite`.

---

## 2. Live Docker Harbor `0.25.0` Validation Matrix (`verify-harbor`)

Executed live inside isolated Linux Docker containers via `.venv\Scripts\taskfactory.exe verify-harbor --delete-containers`, saving [harbor_validation_report.json](file:///e:/innodata-hackthon/outputs/harbor_validation_report.json). Every packaged task also passed static `harbor lint` with exit code `0`.

| Task Slug | Behavioral Axis | Target Module (+Lines) | AST Mutation Kill Score | Docker `nop` Reward | `nop` Feature / Regression | Docker `oracle` Reward | `oracle` Feature / Regression | Overall |
| :--- | :--- | :--- | :---: | :---: | :--- | :---: | :--- | :---: |
| `custom-regex-param-type` | `parameter_parsing_types` | `src/click/types.py` (+50) | `0.875` (7/8, `88%`) | `0.0` | `0 passed, 1 err` / `80 passed` | `1.0` | `7 passed` / `80 passed` | **PASS** |
| `command-group-middleware-pipeline` | `command_dispatch_lifecycle` | `src/click/core.py` (+75) | `1.0` (8/8, `100%`) | `0.0` | `0 passed, 5 failed` / `80 passed` | `1.0` | `5 passed` / `80 passed` | **PASS** |
| `context-parameter-source-alias-mapper` | `context_env_resolution` | `src/click/core.py` (+30) | `0.875` (7/8, `88%`) | `0.0` | `0 passed, 4 failed` / `72 passed` | `1.0` | `4 passed` / `72 passed` | **PASS** |
| `structured-json-diagnostics-error` | `diagnostics_error_recovery` | `src/click/exceptions.py` (+37) | `0.875` (7/8, `88%`) | `0.0` | `0 passed, 6 failed` / `79 passed, 1 skipped` | `1.0` | `6 passed` / `79 passed, 1 skipped` | **PASS** |
| `tabular-grid-help-formatter` | `output_formatting_testing` | `src/click/formatting.py` (+103) | `0.875` (7/8, `88%`) | `0.0` | `0 passed, 8 failed` / `38 passed` | `1.0` | `8 passed` / `38 passed` | **PASS** |

*Note on `custom-regex-param-type` `nop`: failed at test collection with `ImportError: cannot import name 'RegExPattern' from 'click.types'` because `RegExPattern` is a brand-new class not present on unmodified Click `8.5.1` (`reward = 0.0`). Note on `structured-json-diagnostics-error` regression: 1 test in the targeted upstream suite (`tests/test_testing.py` / `tests/test_termui.py`) is skipped upstream on Linux cleanly (`rc = 0`, `79 passed, 1 skipped` in both `nop` and `oracle`).*

---

## 3. Realized Portfolio Variation Audit (`audit-variation`)

Recorded in [variation_quality_report.md](file:///e:/innodata-hackthon/outputs/variation_quality_report.md) and [variation_quality_report.json](file:///e:/innodata-hackthon/outputs/variation_quality_report.json):
- **Overall Gate:** `PASS`
- **Distinct Behavioral Axes:** `5/5`
- **Max Pairwise Instruction Cosine:** `0.1343` (gate threshold: `<= 0.42`)
- **Max Pairwise Patch Code Cosine:** `0.0325` (gate threshold: `<= 0.45`)
- **Min AST Mutation Score:** `0.875` (`88%`, gate threshold: `>= 0.80`)

Lowest and highest instruction similarities across all 10 pairs:
- `command-group-middleware-pipeline` vs `tabular-grid-help-formatter`: `instruction_cosine = 0.0338`, `patch_code_cosine = 0.0090` (**DISTINCT**)
- `command-group-middleware-pipeline` vs `context-parameter-source-alias-mapper`: `instruction_cosine = 0.0479`, `patch_code_cosine = 0.0118`, `file_jaccard = 1.0000` (**DISTINCT** — both modify `src/click/core.py` in separate subsystems: `Group` dispatch vs `Context` parameter source tracking)
- `context-parameter-source-alias-mapper` vs `structured-json-diagnostics-error`: `instruction_cosine = 0.1343`, `patch_code_cosine = 0.0083` (**DISTINCT** — highest pair across the entire portfolio, still well below `0.42`)

---

## 4. Pipeline Unit & Offline Integration Test Suite (`pytest -v`)

Executed after final source code edits via `.venv\Scripts\python.exe -m pytest -v`:
- **Result:** **`23 passed` in `143.12s`** (`0` failed, `0` skipped)
- Covered suites ([tests/](file:///e:/innodata-hackthon/tests)):
  - [test_stage1_foundation.py](file:///e:/innodata-hackthon/tests/test_stage1_foundation.py) (`5 passed`): secret stripping, Harbor `0.25.x` schema/lint roundtrip, 40-char SHA validation, repo manager checkout, CLI `doctor`
  - [test_stage2_cartographer_planner.py](file:///e:/innodata-hackthon/tests/test_stage2_cartographer_planner.py) (`4 passed`): AST cartography, diversity acceptance & duplicate/upstream rejection, live pinned Click checkout cartography
  - [test_stage3_synthesis.py](file:///e:/innodata-hackthon/tests/test_stage3_synthesis.py) (`6 passed`): JSON fence extraction, key-leak prevention, instruction anti-leakage/anti-bugfix lint, portfolio diversity repair loop, path-traversal/syntax guard, contract + patch repair loop
  - [test_stage4_validation_mutation.py](file:///e:/innodata-hackthon/tests/test_stage4_validation_mutation.py) (`4 passed`): AST security gate, official Harbor reward matrix calculation, AST mutation discrimination (weak vs strong tests), full decoupled dual-check + mutation gate
  - [test_stage5_variation_quality.py](file:///e:/innodata-hackthon/tests/test_stage5_variation_quality.py) (`3 passed`): patch footprint extraction, portfolio audit pass/fail discrimination
  - [test_stage6_integration.py](file:///e:/innodata-hackthon/tests/test_stage6_integration.py) (`1 passed`): full offline end-to-end orchestration + Harbor `0.25.0` packaging + lint

---

## 5. Documented Failure Cases, Automated Repairs & Manual Fixes

Track 1 requires documenting genuine failure cases and manual fixes rather than hiding them:

### A. Automatic In-Pipeline Self-Repair Cases (Recorded in `verified_tests.json`)
- **`custom-regex-param-type`**: Passed on initial test generation (`repair_attempts = 0`, `7/8` mutants killed, `score = 0.875`).
- **`command-group-middleware-pipeline` (final clean run)**: Passed on initial test generation (`repair_attempts = 0`, `8/8` mutants killed, `score = 1.0`).
- **`context-parameter-source-alias-mapper` (`repair_attempts = 3`)**:
  - Attempt 1 & 2 failed Oracle (`TypeError: Command.__init__() got an unexpected keyword argument 'context_class'` and `'context_settings'`).
  - Attempt 3 hit a `Baseline (nop)` gate rejection (`test_parameter_source_fallbacks_ordering` passed on unmodified Click, `3 failed, 1 passed` + `AttributeError: 'Result' object has no attribute 'context'`).
  - Attempt 4 fixed the baseline and Oracle checks cleanly and killed `7/8` mutants (`score = 0.875`).
- **`structured-json-diagnostics-error` (`repair_attempts = 1`)**:
  - Attempt 1 failed Oracle (`AssertionError`: expected `'some bad value'` instead of Click's formatted `'Invalid value: some bad value'`).
  - Attempt 2 aligned with `BadParameter.format_message()` and killed `7/8` mutants (`score = 0.875`).
- **`tabular-grid-help-formatter` (`repair_attempts = 3`)**:
  - Attempt 1 failed AST Mutation Testing (`score = 0.62 < 0.80`; 3 mutants survived: `ConditionNegate`, `BoolConstFlip`, `IntConstTweak` on `col_spacing=2`).
  - Attempt 2 improved to `0.75 < 0.80` (`BoolConstFlip` + `IntConstTweak` survived).
  - Attempt 3 tested explicit `col_spacing=2` vs `col_spacing=3` alignment spacing (`Oracle` caught an assertion spacing off-by-one: `'Key  Val'` vs `'Key    Val'`).
  - Attempt 4 passed Oracle, `nop`, and killed `7/8` mutants (`score = 0.875`).

### B. Engineering Fixes Applied During Live Integration Testing
1. **Model Configuration & Availability Alignment ([.env.example](file:///e:/innodata-hackthon/.env.example), [llm.py](file:///e:/innodata-hackthon/src/taskfactory/llm.py)):**
   `gemini/gemini-2.5-flash` returned HTTP `404` on the active API key and `gemini/gemini-3.5-flash` hit transient HTTP `503` saturation. Verified `gemini/gemini-3.5-flash-lite` worked reliably, updated default configuration to `gemini/gemini-3.5-flash-lite`, restored `.env.example`, and fixed `LiteLLMProvider` in `llm.py` to update `self._model` when a fallback model is used.
2. **Contract Signature & Execution Order Determinism ([spec_generator.py](file:///e:/innodata-hackthon/src/taskfactory/spec_generator.py)):**
   Initial synthesis of `command-group-middleware-pipeline` failed decoupled oracle checks because the contract described a middleware callable (`runner`/`next`) without locking positional argument order (`(ctx, call_next)` vs `(runner, ctx, args)`). Tightened `synthesize_behavioral_contract` prompts to mandate exact callback signatures, positional argument order, and FIFO/LIFO ordering while preserving zero solution/test leakage.
3. **Mutation-Aware & Import-Accurate Decoupled Test Repair ([test_synthesizer.py](file:///e:/innodata-hackthon/src/taskfactory/test_synthesizer.py)):**
   - Added explicit guidance not to import decorators (`command`, `group`, `option`) from `click.core` (they live in `click` / `click.decorators`).
   - Updated `_run_pytest_nodes` to run `pytest -rA --tb=short` (40 tail lines) during verbose `nop` checks so any test function accidentally passing on unmodified base code is explicitly named in `short test summary info`.
   - Retained `prev_test_code` and last 2 errors across repair attempts, and added general QA hints for `ReturnNone` (strict return/decorator checks without `or result.exit_code == 0`) and `BoolOpFlip` (parent inheritance vs explicit child override) without leaking patch internals.
4. **Targeted AST Context & Safe Oracle Fallback ([planner.py](file:///e:/innodata-hackthon/src/taskfactory/planner.py), [patch_synthesizer.py](file:///e:/innodata-hackthon/src/taskfactory/patch_synthesizer.py), [pipeline.py](file:///e:/innodata-hackthon/src/taskfactory/pipeline.py)):**
   - Generalized multi-class/large-module allowance in `planner.py` (`len(mod.classes) >= 2 or mod.line_count >= 500`), expanded module method summaries to `[:40]`, and raised `_extract_targeted_ast_context` file cap to `55000` chars with tail anchor lines.
   - Guarded `pipeline.py`'s oracle-to-patch fallback so reference patches are only re-synthesized on actual runtime/assertion `FAILED ` runs (never discarded when a test fails collection on an `ImportError`).
5. **Security & Mutation Edge-Case Fixes ([security_gate.py](file:///e:/innodata-hackthon/src/taskfactory/security_gate.py), [mutation_tester.py](file:///e:/innodata-hackthon/src/taskfactory/mutation_tester.py), [test_stage4_validation_mutation.py](file:///e:/innodata-hackthon/tests/test_stage4_validation_mutation.py)):**
   - Updated `audit_patch_additions` in `security_gate.py` to evaluate contiguous added diff hunks separately and fall back to line checks on partial block fragments.
   - Cleaned up redundant `IntConstTweak` ternary expression in `mutation_tester.py` and fixed case-insensitive substring assertion in `test_stage4_validation_mutation.py`.
