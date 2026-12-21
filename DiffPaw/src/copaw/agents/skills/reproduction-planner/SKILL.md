---
name: reproduction-planner
description: "Read REPO_PROFILE.json and generate a structured REPRODUCTION_PLAN.md with ordered execution steps, config overrides, and success criteria. Use when user says \"生成复现计划\", \"make a plan\", \"reproduction plan\", or as a sub-skill called by /github-reproduce."
argument-hint: [repo-profile-path-or-repo-name]
allowed-tools: Bash(*), Read, Grep, Glob, Write, Edit
---

# Reproduction Planner

Generate a structured reproduction plan from: **$ARGUMENTS**

## Overview

This skill reads the `REPO_PROFILE.json` produced by `/repo-analyzer` and any config files in the repo to generate a `REPRODUCTION_PLAN.md`. The plan is a topologically ordered sequence of steps that `/github-reproduce` executes one by one. Each step has a clear command, expected output, and success criterion.

## Workflow

### Step 1: Load Inputs

1. Read `REPO_PROFILE.json` from `.copaw/reproduces/<repo_name>/REPO_PROFILE.json`
2. Read the repo's default config files (identified in `REPO_PROFILE.json`)
3. Read `README.md` sections describing expected results / metrics

```bash
cat .copaw/reproduces/*/REPO_PROFILE.json   # if repo name unknown
```

### Step 2: Resolve Config Overrides for Local GPU

The project's CLAUDE.md specifies local GPU hardware. Adapt the repo's default config to fit:

**GPU: NVIDIA GeForce RTX 5070 Ti (16GB VRAM)**

Common adaptations:
| Original setting | Local adaptation | Condition |
|-----------------|-----------------|-----------|
| `batch_size: 128` | Reduce to fit 16GB | If estimated > 16GB |
| `fp32` | Switch to `fp16` / `bf16` | Always, for speed |
| `num_gpus: 4` | `num_gpus: 1` | Local has 1 GPU |
| `DeepSpeed ZeRO-3` | Disable or ZeRO-1 | Single GPU |
| A100-specific flags | Remove | Different arch |
| `max_epochs: 100` | Keep or note full run time | Document if reduced |

Rules:
- **Never reduce epochs/steps without noting it** — partial training is OK for "can it run" validation, but note the gap vs paper results
- **Prefer bf16 over fp16** — RTX 5070 Ti (Blackwell) has good bf16 support
- **Do not change hyperparameters** that affect final accuracy (lr, weight decay, architecture) unless absolutely necessary for OOM

Generate the config override command or patched config file.

### Step 3: Plan Data Preparation Steps

Based on `data_requirements` in REPO_PROFILE.json:

**Auto-downloadable:**
```
Step D1: python scripts/download_data.py --data_dir ./data
         Expected: data/ directory with [N] files
         Est. time: ~5 min (download speed dependent)
```

**Manual download:**
```
Step D1: [MANUAL] Download dataset from <URL>
         Action required: user must download and place at ./data/
         Cannot proceed without this step
```

**HuggingFace datasets (auto via `load_dataset`):**
```
Step D1: [AUTO] HuggingFace dataset downloaded on first run
         No explicit step needed — handled by training script
```

**Gated models (e.g., llama, gemma):**
```
Step D0: [MANUAL] huggingface-cli login
         Action required: HF token with model access needed
         Gate: meta-llama/Llama-2-7b requires approval at https://huggingface.co/meta-llama
```

### Step 4: Build Topologically Ordered Execution Steps

Generate steps in this fixed order, skipping categories not applicable:

```
Phase 0: Sanity          — smallest possible run to verify setup (1 epoch, tiny data subset)
Phase 1: Data Prep       — download / preprocess / verify data integrity  
Phase 2: Baseline        — run the simplest/default configuration
Phase 3: Main Result     — reproduce the paper's primary reported result
Phase 4: Ablations       — optional, only if repo includes ablation configs
```

**Sanity step** — always generate this first:
- Use the smallest config variant (1 epoch, 10% data, or `--debug` flag if available)
- Purpose: verify imports work, data loads, training loop runs, metrics compute
- If no debug mode, construct: add `--max_steps 100` or `--max_epochs 1` override

For each step, specify:
```markdown
### Step [ID]: [Title]

**Phase**: [sanity|data|baseline|main|ablation]
**Command**:
```bash
source .venv/bin/activate
python train.py \
  --config configs/train.yaml \
  --output_dir ./reproduce_outputs/step_01 \
  --seed 42 \
  [config overrides]
```
**Config overrides**: [list of changed values and why]
**Expected output**: [what files/dirs should exist after this step]
**Success criterion**: [specific checkable condition]
**Est. runtime**: [X min / X hours on RTX 5070 Ti 16GB]
**On failure**: [what to check first]
```

### Step 5: Define Success Criteria

For each step, define a machine-checkable success criterion:

| Step type | Success criterion |
|-----------|-----------------|
| Sanity train | Exit code 0, loss decreased from step 0 to step 100, no NaN |
| Data prep | Output directory exists, file count > 0, no error in stderr |
| Baseline train | Checkpoint saved, final loss < initial loss, metrics JSON exists |
| Main eval | Metric value within ±5% of paper-reported value (if known) |
| Full train | All checkpoints saved, eval metrics logged |

Extract paper-reported numbers from README if available:
```
README claims: "Our method achieves 84.2 F1 on CoNLL-2003"
Success criterion for main eval: F1 >= 79.99 (95% of reported)
```

If no paper numbers available: success criterion is "runs to completion without error".

### Step 6: Estimate Runtime

Estimate each step's wall-clock time on RTX 5070 Ti (16GB):

```python
# Rough heuristics
# Transformer training: ~1-3 min per epoch per 10K samples at batch_size=32, fp16
# CNN training: ~0.5-1 min per epoch per 10K samples
# Inference: ~10× faster than training
# Data prep: usually I/O bound, 1-10 min
```

If the README mentions training time on a specific GPU, scale accordingly:
- vs A100 80GB: RTX 5070 Ti ≈ 0.5–0.6× speed
- vs V100 32GB: RTX 5070 Ti ≈ 0.7–0.9× speed
- vs RTX 3090: RTX 5070 Ti ≈ 1.2–1.5× speed

Mark estimates as `[estimated]` — they will be updated with actual times during execution.

### Step 7: Write REPRODUCTION_PLAN.md

Write to `.copaw/reproduces/<repo_name>/REPRODUCTION_PLAN.md`:

```markdown
# Reproduction Plan: <repo_name>

**Generated**: 2026-06-09
**Repo**: <github_url>
**Target GPU**: NVIDIA GeForce RTX 5070 Ti (16GB)
**Python**: 3.10 (.venv)

## Project Summary
<2-3 sentence description of what the repo does>

## Paper Results (from README)
| Metric | Reported | Target (95%) |
|--------|---------|-------------|
| Metric A | X.XX | Y.YY |

## Config Adaptations
| Setting | Original | Adapted | Reason |
|---------|---------|---------|--------|
| fp32 | → bf16 | Speed / memory |
| batch_size | 128 → 64 | VRAM fit |

## Manual Prerequisites
- [ ] [MANUAL] Download dataset from <URL> (if applicable)
- [ ] [MANUAL] HF login: `huggingface-cli login` (if gated model)

## Execution Steps

### Step S0: Sanity Check
**Phase**: sanity
**Command**:
```bash
source .venv/bin/activate && python train.py --config configs/train.yaml --max_steps 100 --output_dir ./reproduce_outputs/sanity
```
**Success criterion**: exit code 0, loss.json exists, no NaN in logs
**Est. runtime**: ~2 min

### Step D1: Prepare Data
...

### Step B1: Baseline
...

### Step M1: Main Result
...

## Result Collection
Results are written to `./reproduce_outputs/` in JSON format.
Final summary will be in `.copaw/reproduces/<repo_name>/REPRODUCE_REPORT.md`.
```

Output:
```
📋 Reproduction plan generated: <repo_name>
- Phases: sanity → data(1) → baseline(1) → main(1)
- Total steps: 4
- Manual prerequisites: 0
- Estimated total time: ~3.5 hours
- Config adaptations: 2 (bf16, batch_size)

Plan: .copaw/reproduces/<repo_name>/REPRODUCTION_PLAN.md
```

## Key Rules

- **Sanity step is mandatory** — always generate a minimal smoke-test step even if README does not mention one
- **Preserve paper hyperparameters** — only change what is strictly required for hardware fit; document every deviation
- **Topological order** — data must precede training; baseline before ablations
- **Machine-checkable criteria** — every success criterion must be verifiable by checking exit code, file existence, or a numeric threshold; no subjective criteria
- **Runtime estimates are rough** — label them `[estimated]` and note the reference GPU when scaling from README claims
- **Flag manual prerequisites upfront** — anything requiring human action (login, download) must appear in the `Manual Prerequisites` section so `/github-reproduce` can prompt the user before starting
