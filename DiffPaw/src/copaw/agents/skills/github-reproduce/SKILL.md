---
name: github-reproduce
description: "End-to-end GitHub repository reproduction: clone → analyze → setup env → plan → execute steps → collect results. Use when user says \"复现\", \"reproduce\", \"跑一下这个repo\", \"帮我复现这篇论文\", or provides a GitHub URL and wants to run it."
argument-hint: [github-url-or-repo-name]
allowed-tools: Bash(*), Read, Write, Edit, Grep, Glob, Skill(repo-analyzer), Skill(env-setup), Skill(reproduction-planner), Skill(run-experiment), Skill(feishu-notify)
---

# GitHub Reproduce

End-to-end reproduction of GitHub repository: **$ARGUMENTS**

## Overview

This skill orchestrates sub-skills in topological order to clone, analyze, set up, plan, and execute a complete reproduction of a GitHub repository on the local GPU. State is persisted to `.copaw/reproduces/<repo_name>/REPRODUCE_STATE.json` so execution can survive session interruptions.

```
/github-reproduce
  ├─ Phase 1: git clone
  ├─ Phase 2: /repo-analyzer       → REPO_PROFILE.json
  ├─ Phase 3: /env-setup           → .venv/ + .venv_info.json
  ├─ Phase 4: /reproduction-planner → REPRODUCTION_PLAN.md
  └─ Phase 5: Execute steps (topological order)
       ├─ S0: Sanity check
       ├─ D*: Data preparation
       ├─ B*: Baseline runs
       └─ M*: Main result runs
  └─ Phase 6: Collect outputs → REPRODUCE_REPORT.md
```

## Constants

- **STATE_DIR = `.copaw/reproduces/`** — all state files live here (never inside the cloned repo)
- **CLONE_DIR = `./repos/`** — cloned repos go here (relative to CoPaw working dir)
- **MAX_FIX_RETRIES = 3** — max auto-fix attempts per failing step before giving up
- **SANITY_TIMEOUT_MIN = 15** — max minutes for sanity step before declaring timeout

## Workflow

### Phase 0: Load or Initialize State

Before doing anything, check for existing state:

```bash
STATE_FILE=".copaw/reproduces/<repo_name>/REPRODUCE_STATE.json"
```

If `REPRODUCE_STATE.json` exists for this repo → load it and resume from the last incomplete step. Print:
```
🔄 Resuming reproduction of <repo_name> from step <last_step>
```

If no state exists → initialize:
```json
{
  "repo_url": "<url>",
  "repo_name": "<name>",
  "repo_path": "./repos/<name>",
  "status": "in_progress",
  "current_phase": "clone",
  "steps": {},
  "started_at": "<timestamp>",
  "updated_at": "<timestamp>"
}
```

### Phase 1: Git Clone

```bash
mkdir -p ./repos
git clone "$REPO_URL" ./repos/"$REPO_NAME" --depth 1
```

Options:
- `--depth 1` — shallow clone for speed; omit if the repo requires git history (rare)
- If the repo is private → inform user: "This repo requires authentication. Run `git clone` manually and provide the local path."

After clone, update state:
```json
{ "current_phase": "analyze", "steps": { "clone": { "status": "done" } } }
```

Check the cloned size:
```bash
du -sh ./repos/"$REPO_NAME"
```
If > 5GB: warn the user and ask whether to continue.

### Phase 2: Analyze Repository

Call sub-skill:
```
/repo-analyzer ./repos/<repo_name>
```

Wait for completion. Read `REPO_PROFILE.json`.

**Abort conditions** (stop with error report):
- `project_types` is empty or only `["library"]` with no entry points — nothing to run
- `data_requirements.type == "manual"` with no download instructions — block on user action

For manual data prerequisites, prompt the user:
```
⚠️  Manual action required before continuing:

This repo requires data that cannot be downloaded automatically:
  → <description of what's needed and where to place it>

Once you've placed the data, reply "continue" to proceed.
```
Wait for user confirmation before proceeding.

Update state: `"current_phase": "env_setup"`

### Phase 3: Environment Setup

Call sub-skill:
```
/env-setup ./repos/<repo_name>
```

Wait for completion. Read `.venv_info.json`.

**Abort condition**: if `failed_packages` contains any of:
- `torch` / `tensorflow` / `jax` (core framework missing → cannot run anything)

In that case, stop and output error report (see Phase 6b).

**Warning condition**: if `cuda_available: false` but `gpu_required: true` in REPO_PROFILE.json:
```
⚠️  CUDA not available in the installed environment.
    torch was installed but GPU is not detected.
    Attempting to fix: reinstalling torch with CUDA support...
```
Auto-fix: reinstall torch with the correct CUDA wheel, then re-verify.

Update state: `"current_phase": "plan"`

### Phase 4: Generate Reproduction Plan

Call sub-skill:
```
/reproduction-planner <repo_name>
```

Wait for completion. Read `REPRODUCTION_PLAN.md`.

Display the plan summary to the user and list any manual prerequisites:
```
📋 Reproduction plan ready for <repo_name>:

Steps to execute:
  [S0] Sanity check (~2 min)
  [D1] Prepare data (~10 min)
  [B1] Baseline training (~45 min)
  [M1] Main result eval (~15 min)

Manual prerequisites: NONE

Estimated total time: ~72 min on RTX 5070 Ti

Starting execution...
```

If there are manual prerequisites not yet resolved → prompt user and wait.

Update state: `"current_phase": "execute"`

### Phase 5: Execute Steps

Execute each step from `REPRODUCTION_PLAN.md` in topological order (S → D → B → M → A).

For each step:

#### 5a: Run the Step

```bash
cd ./repos/<repo_name>
source .venv/bin/activate

# Run the command from REPRODUCTION_PLAN.md
<command> 2>&1 | tee .copaw/reproduces/<repo_name>/logs/<step_id>.log
EXIT_CODE=$?
```

Run with `run_in_background: false` for sanity (need to watch output).
For longer steps (baseline, main), run with background monitoring:
```bash
# Launch in screen for long-running steps
screen -dmS reproduce_<step_id> bash -c '<command> 2>&1 | tee <log_file>'
# Monitor via tail
tail -f <log_file> &
```

Update state after launching:
```json
{ "steps": { "<step_id>": { "status": "running", "started_at": "<ts>", "log": "<log_path>" } } }
```

#### 5b: Check Success Criterion

After step completes (exit code received or screen session ends):

```bash
# Check exit code
echo "Exit code: $EXIT_CODE"

# Check expected output files exist
ls <expected_output_path>

# For eval steps: extract metric from output
python -c "import json; r=json.load(open('<results_json>')); print(r.get('<metric_key>'))"
```

Compare against success criterion from `REPRODUCTION_PLAN.md`.

**Success** → update state, print:
```
✅ Step <step_id> passed
   - Runtime: X min (estimated: Y min)
   - Output: <key metric or file>
```

**Failure** → enter auto-fix loop (5c).

#### 5c: Auto-Fix Loop (on failure)

Attempt to diagnose and fix. Max `MAX_FIX_RETRIES` attempts.

**Attempt 1: Diagnose from logs**

```bash
tail -100 .copaw/reproduces/<repo_name>/logs/<step_id>.log
```

Classify the error:

| Error type | Auto-fix |
|-----------|---------|
| `OOM / CUDA out of memory` | Halve `batch_size`, enable `gradient_checkpointing`, switch to bf16 |
| `ModuleNotFoundError: <pkg>` | `uv pip install <pkg>` in the venv |
| `FileNotFoundError: <path>` | Check if data path arg needs adjustment; fix `--data_dir` |
| `CUDA error: device-side assert` | Add `CUDA_LAUNCH_BLOCKING=1` for better traceback; rerun |
| `RuntimeError: expected scalar type Float but found Half` | Add `--fp32` or remove mixed-precision flag |
| `KeyError / AttributeError` | Likely version mismatch; check repo's pinned versions vs installed |
| `Connection refused / 404` | Data download failed; check network or use cached data |
| `NaN loss` | Reduce learning rate by 10×; check data preprocessing |

Apply the fix, update the command in the plan, re-run.

**Attempt 2: Deeper diagnosis**

Re-read the full traceback and relevant source code around the error line. Check if the fix requires:
- Patching a source file (e.g., hardcoded path, wrong default arg)
- Updating a config file
- A different command sequence

Apply fix, re-run.

**Attempt 3: Final attempt**

Apply any remaining obvious fixes. Re-run once more.

**After MAX_FIX_RETRIES exhausted** → stop execution and go to Phase 6b (failure report). Do not attempt further steps — downstream steps likely depend on this one.

Update state on each attempt:
```json
{ "steps": { "<step_id>": { "status": "failed", "attempts": 3, "last_error": "..." } } }
```

#### 5d: Collect Step Output

After each successful step, collect key outputs:

```bash
# Find result files written by this step
find <output_dir> -name "*.json" -o -name "*.csv" -o -name "results*.txt" | head -20

# Extract primary metric
python -c "
import json, glob
for f in glob.glob('<output_dir>/**/*.json', recursive=True):
    try:
        d = json.load(open(f))
        print(f, d)
    except: pass
" 2>/dev/null | head -50
```

Store extracted metrics in state:
```json
{ "steps": { "<step_id>": { "status": "done", "metrics": { "f1": 83.7, "accuracy": 91.2 } } } }
```

### Phase 6a: Success Report

After all steps complete successfully, write `REPRODUCE_REPORT.md` to `.copaw/reproduces/<repo_name>/`:

```markdown
# Reproduction Report: <repo_name>

**Status**: ✅ SUCCESS  
**Completed**: <timestamp>  
**Total runtime**: X hours Y min  
**GPU**: NVIDIA GeForce RTX 5070 Ti (16GB)  
**Repo**: <github_url>  

## Results vs Paper

| Metric | Paper Reported | Reproduced | Match |
|--------|---------------|-----------|-------|
| F1     | 84.2          | 83.7      | ✅ (within 5%) |
| Acc    | 91.5          | 91.2      | ✅ |

## Step Summary

| Step | Phase | Runtime | Status |
|------|-------|---------|--------|
| S0   | sanity | 1.8 min | ✅ |
| D1   | data   | 8.2 min | ✅ |
| B1   | baseline | 42 min | ✅ |
| M1   | main   | 14 min | ✅ |

## Config Adaptations Applied

- `fp32` → `bf16` (memory/speed)
- `batch_size: 128` → `64` (VRAM fit, no accuracy impact)

## Outputs

- Checkpoints: `./repos/<name>/reproduce_outputs/`
- Logs: `.copaw/reproduces/<name>/logs/`
- Results JSON: `./repos/<name>/reproduce_outputs/M1/results.json`

## Reproduce Command

```bash
cd ./repos/<repo_name>
source .venv/bin/activate
python train.py --config configs/train.yaml --output_dir ./reproduce_outputs/main --seed 42
```
```

Print to user:
```
🎉 Reproduction complete: <repo_name>

Results match paper claims (within 5% tolerance):
  - F1: 83.7 (paper: 84.2) ✅

Report: .copaw/reproduces/<repo_name>/REPRODUCE_REPORT.md
```

### Phase 6b: Failure Report

If any step fails after all retries, write `REPRODUCE_REPORT.md` with failure analysis:

```markdown
# Reproduction Report: <repo_name>

**Status**: ❌ FAILED at step <step_id>
**Failed phase**: <phase>
**Completed**: <timestamp>

## Failure Analysis

### Step <step_id>: <step_title>

**Error type**: <OOM | ImportError | ...>

**Full error (last attempt)**:
```
<last 50 lines of log>
```

**Fix attempts made**:
1. Attempt 1: <what was tried> → <result>
2. Attempt 2: <what was tried> → <result>
3. Attempt 3: <what was tried> → <result>

**Root cause assessment**:
<1-3 sentence analysis of why it failed and what would be needed to fix it>

**Suggested next steps**:
- [ ] <specific actionable suggestion>
- [ ] <alternative approach>

## Steps Completed Before Failure

| Step | Phase | Runtime | Status |
|------|-------|---------|--------|
| S0   | sanity | 1.8 min | ✅ |
| D1   | data   | 8.2 min | ✅ |
| B1   | baseline | — | ❌ |

## Environment Info

- Python: 3.10.12
- torch: 2.1.0+cu121
- CUDA: 12.1
- GPU: RTX 5070 Ti 16GB
- Failed packages during setup: <none / list>
```

Print to user:
```
❌ Reproduction failed at step B1 (baseline training)

Error: CUDA out of memory after 3 fix attempts
  - Tried: batch_size 128 → 64 → 32, gradient_checkpointing=True
  - Still OOM at batch_size=32 with the model's default architecture

Root cause: This model (~13B params) requires ~28GB VRAM; local GPU has 16GB.
Suggestion: Use /run-experiment with gpu: vast or gpu: modal to run on A100.

Full report: .copaw/reproduces/<repo_name>/REPRODUCE_REPORT.md
```

Update state: `"status": "failed"`

## State File Schema

`.copaw/reproduces/<repo_name>/REPRODUCE_STATE.json`:

```json
{
  "repo_url": "https://github.com/org/repo",
  "repo_name": "repo",
  "repo_path": "./repos/repo",
  "status": "in_progress",
  "current_phase": "execute",
  "phases_done": ["clone", "analyze", "env_setup", "plan"],
  "steps": {
    "S0": { "status": "done", "runtime_min": 1.8, "metrics": {} },
    "D1": { "status": "done", "runtime_min": 8.2, "metrics": {} },
    "B1": { "status": "failed", "attempts": 3, "last_error": "CUDA OOM" }
  },
  "started_at": "2026-06-09T12:00:00",
  "updated_at": "2026-06-09T14:23:00"
}
```

State is written after every phase and every step completion. If the session is interrupted mid-step, the step's status remains `"running"` and will be re-executed on resume.

## Key Rules

- **State-first** — always read `REPRODUCE_STATE.json` before doing anything; never re-run completed phases
- **Never modify the cloned repo's git history** — patch files directly, do not commit
- **Sanity step is non-negotiable** — if sanity fails after 3 retries, stop immediately; do not proceed to data/training
- **Auto-fix is narrow** — only fix errors with a clear mechanical cause (OOM, missing package, wrong path); do not attempt to rewrite the model architecture or training logic
- **Failure report over silence** — a clear failure report with root cause is more valuable than a partial success; never skip the report
- **GPU awareness** — if root cause of failure is insufficient VRAM (model > 16GB), note this explicitly and suggest `/run-experiment` with a cloud GPU
- **Preserve paper hyperparameters** — config adaptations (bf16, batch size) must not change optimizer settings, lr, or architecture

## Composing with Other Skills

```
/github-reproduce "https://github.com/org/repo"   ← you are here

If reproduction needs more GPU than local:
  → /run-experiment [main step command]            ← cloud GPU dispatch

If results need review:
  → /auto-review-loop "[topic]"                    ← Workflow 2
```
