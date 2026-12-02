# Demo Walkthrough Script & Hack2Skill Submission Checklist

## 1. End-to-End Walkthrough Demo Script (2–3 Minutes)

Run the following commands live on camera (terminal zoomed in clearly; **never** open or print `.env`):

### Step 1 — Environment Health & Repository Inspection (~30s)
```powershell
# Confirm Python, Git, uv, Harbor 0.25.x, Docker Desktop, and LLM configuration
.venv\Scripts\taskfactory.exe doctor

# Show pinned pallets/click 8.5.1 checkout & baseline 2,356 passing tests
.venv\Scripts\taskfactory.exe init-repo
```
Explain briefly: *"Everything starts from unmodified Click 8.5.1 at commit `cf19179e8e...` where all 2,356 baseline tests pass."*

### Step 2 — Run Automated Offline Pipeline Suite (~20s or show final output)
```powershell
.venv\Scripts\python.exe -m pytest -v
```
Explain briefly: *"23 automated tests verify secret stripping, diversity rejection, anti-leakage linting, AST security gating, mutation killing, variation auditing, and Harbor 0.25.0 packaging."*

### Step 3 — Generate, Mutation-Verify & Audit the 5 Diverse Tasks (~45s)
> Tip for smooth recording: If re-running live during recording, either run with cached verification or show `--count 5 --skip-harbor` after explaining how `cartography.json` + `portfolio_plan.json` enforce 5 orthogonal behavioral axes.

```powershell
# Show full pipeline (or fast cached/re-verified audit + Harbor packaging)
.venv\Scripts\taskfactory.exe run-pipeline --count 5 --skip-harbor

# Display realized behavioral & code variation metrics
.venv\Scripts\taskfactory.exe audit-variation
```
Highlight:
- `5/5` distinct behavioral axes
- `max_instruction_cosine = 0.1343`, `max_patch_code_cosine = 0.0325`
- Every task achieves `>= 88%` AST mutant kill rate (including `100%` on `command-group-middleware-pipeline`)

### Step 4 — Inspect a Harbor `0.25.0` Package & Run Live Docker Validation (~45s)
```powershell
# Show the 5 required Harbor 0.25.0 components inside a task folder
Get-ChildItem outputs\tasks\custom-regex-param-type -Recurse | Select-Object FullName

# Statically lint all 5 packaged tasks with Harbor CLI 0.25.0
foreach ($d in Get-ChildItem -Directory outputs\tasks) { .venv\Scripts\harbor.exe lint $d.FullName }

# Execute live Docker container nop (0.0) & oracle (1.0) validation
.venv\Scripts\taskfactory.exe verify-harbor --delete-containers
```
Show the final Rich validation matrix table proving **all 5 tasks score `0.0` on `nop` and `1.0` on `oracle` inside real Docker containers**.

---

## 2. Final Hack2Skill Submission Checklist (Track 1)

Check every item before uploading before **6 December 2026, 11:59 PM IST**:

- [x] **Starter Repository Rule:** Uses `pallets/click` pinned at clean release tag `8.5.1` (`cf19179e8e2fd54c601378cec9e0d21bb12b6fb1`), unmodified baseline passes `2,356` pytest tests.
- [x] **5 Substantively Different Feature Tasks:**
  1. `custom-regex-param-type` (`parameter_parsing_types`)
  2. `command-group-middleware-pipeline` (`command_dispatch_lifecycle`)
  3. `context-parameter-source-alias-mapper` (`context_env_resolution`)
  4. `structured-json-diagnostics-error` (`diagnostics_error_recovery`)
  5. `tabular-grid-help-formatter` (`output_formatting_testing`)
- [x] **No Bug Fixes / No Upstream Duplicates:** Verified via `check_upstream_conflicts` against 35 post-8.5.1 Click commits and `lint_instruction_md`.
- [x] **Harbor `0.25.0` Directory & Schema Compliance:** Every package in `outputs/tasks/<slug>/` contains `instruction.md`, `solution/` (`solution.patch`, `solve.sh`), `tests/` (`fail_to_pass.json`, `pass_to_pass.json`, `grade.py`, `test.sh`, `test_feature_*.py`), `environment/Dockerfile`, and `task.toml` with 40-char `base_commit`; `harbor lint` exits `0` on all 5.
- [x] **Docker Validation Matrix Passed (`nop = 0.0`, `oracle = 1.0`):** Recorded across all 5 tasks in `outputs/harbor_validation_report.json`.
- [x] **Mutation Testing Passed (`>= 80%`):** 4 tasks at `88%` (`0.875`), 1 task at `100%` (`1.0`).
- [x] **Deliverable Docs Complete:** [README.md](file:///e:/innodata-hackthon/README.md), [TECHNICAL_EXPLANATION.md](file:///e:/innodata-hackthon/docs/TECHNICAL_EXPLANATION.md), [VALIDATION_EVIDENCE.md](file:///e:/innodata-hackthon/docs/VALIDATION_EVIDENCE.md), and this checklist/demo script.
- [ ] **GitHub & Security Check (Participant Action):**
  - Confirm `.env` and `workspaces/` are **never** committed (`git status` shows no `.env`).
  - Push clean repository to GitHub (including `src/`, `tests/`, `docs/`, `outputs/`, `README.md`, `.env.example`, `.gitignore`, `pyproject.toml`).
- [ ] **Record & Upload Demo Video (Participant Action):** Record the 2–3 minute walkthrough above, upload/link in Hack2Skill, and double-check public link permissions before submitting.
