---
name: repo-analyzer
description: "Analyze a cloned GitHub repository: detect project type, entry points, config files, data requirements, and generate a structured project profile. Use when user says \"分析项目\", \"analyze repo\", \"项目结构\", or as a sub-skill called by /github-reproduce."
argument-hint: [repo-path]
allowed-tools: Bash(*), Read, Grep, Glob, Write
---

# Repo Analyzer

Analyze repository structure and generate project profile for: **$ARGUMENTS**

## Overview

This skill reads a cloned repository's documentation and source code to produce a structured `REPO_PROFILE.json` and human-readable analysis. It classifies the project type, identifies all runnable entry points, detects required data, and extracts the key execution steps from README/docs. Output is consumed by `/reproduction-planner`.

## Workflow

### Step 1: Read Documentation

Read documentation files in priority order. Stop as soon as sufficient context is gathered (project type + steps identified).

**Priority order:**
1. `README.md` / `README.rst` / `README.txt`
2. `docs/INSTALL.md` / `docs/installation.md`
3. `REPRODUCE.md` / `docs/REPRODUCE.md` / `docs/reproduce.md`
4. `docs/quickstart.md` / `docs/getting_started.md`
5. `CONTRIBUTING.md`
6. Any `.md` file in `docs/` mentioning "train", "eval", "run", or "reproduce"

For each file read, extract:
- Installation commands (code blocks with `pip install`, `bash`, `python`)
- Data download / preparation steps
- Training commands
- Evaluation / inference commands
- Expected outputs / metrics

### Step 2: Classify Project Type

Determine one or more of:

| Type | Indicators |
|------|-----------|
| **training** | `train.py`, `trainer.py`, `run_training.py`, mentions of epochs/loss/optimizer |
| **inference** | `inference.py`, `predict.py`, `generate.py`, model loading without training loop |
| **evaluation** | `eval.py`, `evaluate.py`, `benchmark.py`, metric computation scripts |
| **data** | `preprocess.py`, `prepare_data.py`, data download scripts, dataset loaders only |
| **library** | `setup.py`/`pyproject.toml` with package structure, no standalone scripts |
| **demo** | `app.py`, `gradio`, `streamlit`, `flask`/`fastapi` app |

A project can be multiple types (e.g., training + evaluation).

```bash
# Quick scan for type indicators
find . -maxdepth 3 -name "train*.py" -o -name "eval*.py" -o -name "inference*.py" \
  -o -name "predict*.py" -o -name "run_*.py" | head -30
```

### Step 3: Enumerate Entry Points

Find all runnable scripts and their purposes:

```bash
# Top-level Python scripts
find . -maxdepth 2 -name "*.py" -not -path "./.venv/*" -not -path "./build/*" | \
  xargs grep -l "if __name__" 2>/dev/null

# Shell scripts
find . -maxdepth 3 -name "*.sh" -not -path "./.venv/*" | head -20

# Makefile targets
[ -f Makefile ] && grep "^[a-zA-Z].*:" Makefile | head -20
```

For each entry point, determine:
- **Purpose**: train / eval / preprocess / demo / test / utility
- **Key arguments**: parse `argparse` or `click` definitions, or read `--help`
- **Config file**: does it accept `--config`? What format (YAML/JSON/TOML)?
- **Output**: where does it write results?

```bash
# Quick argparse scan for a script
python script.py --help 2>/dev/null | head -40
```

### Step 4: Detect Config System

Identify how the project is configured:

| System | Indicators | Notes |
|--------|-----------|-------|
| **argparse** | `import argparse` in scripts | Args passed on CLI |
| **YAML configs** | `configs/` or `config/` directory, `.yaml`/`.yml` files | Pass via `--config` |
| **Hydra** | `@hydra.main`, `conf/` directory | Override with `key=value` |
| **JSON configs** | `.json` in `configs/` | Pass via `--config` |
| **dataclass/pydantic** | `@dataclass` config objects | May need editing |
| **hardcoded** | No config system | Modify script directly |

```bash
ls configs/ 2>/dev/null || ls config/ 2>/dev/null
grep -r "hydra.main\|DictConfig\|OmegaConf" . --include="*.py" -l 2>/dev/null | head -5
```

Identify the **default/example config** for training and evaluation.

### Step 5: Detect Data Requirements

Scan for data download, preparation, or expected data paths:

```bash
# Data download scripts
find . -maxdepth 3 -name "download*.py" -o -name "download*.sh" \
  -o -name "prepare_data*" -o -name "get_data*" | head -10

# Hardcoded data paths
grep -r "data_dir\|dataset_path\|data_root\|DATA_PATH" . --include="*.py" \
  --include="*.yaml" --include="*.yml" -h 2>/dev/null | \
  grep -v "^#" | grep -v ".venv" | sort -u | head -20
```

Classify data requirements:
- **Auto-downloadable**: script handles download (HuggingFace datasets, torchvision, etc.)
- **Manual download**: requires user action (Kaggle, institutional data, gated HF datasets)
- **Already available**: standard datasets (MNIST, CIFAR, etc.) or path configurable
- **Unknown**: no clear indication

### Step 6: Detect GPU / Compute Requirements

```bash
# CUDA/GPU usage
grep -r "cuda\|CUDA_VISIBLE\|device.*cuda\|\.to(device)" . --include="*.py" \
  -l 2>/dev/null | grep -v ".venv" | head -5

# Multi-GPU
grep -r "DataParallel\|DistributedDataParallel\|torchrun\|deepspeed\|accelerate" \
  . --include="*.py" -l 2>/dev/null | grep -v ".venv" | head -5

# Memory hints in README
grep -i "GB\|memory\|VRAM\|A100\|V100\|RTX" README.md 2>/dev/null | head -10
```

### Step 7: Extract README Reproduction Steps

Parse the README for the canonical reproduction workflow. Look for sections named:
- "Quick Start", "Getting Started", "Usage", "Reproduce", "Training", "Evaluation"

Extract the **ordered list of commands** the README says to run. Preserve exact commands — do not paraphrase. Mark each with its category: `[install]`, `[data]`, `[train]`, `[eval]`, `[other]`.

Example extracted steps:
```
[install]  pip install -r requirements.txt
[data]     python scripts/download_data.py --dataset coco
[train]    python train.py --config configs/baseline.yaml --output_dir ./outputs
[eval]     python eval.py --checkpoint outputs/best.ckpt --split test
```

### Step 8: Write REPO_PROFILE.json

Write to the CoPaw working directory `.copaw/reproduces/<repo_name>/REPO_PROFILE.json`:

```json
{
  "repo_name": "example-repo",
  "repo_path": "/path/to/cloned/repo",
  "project_types": ["training", "evaluation"],
  "framework": "pytorch",
  "python_version_required": "3.10",
  "config_system": "yaml",
  "default_train_config": "configs/train.yaml",
  "default_eval_config": "configs/eval.yaml",
  "entry_points": [
    {
      "script": "train.py",
      "purpose": "train",
      "key_args": ["--config", "--output_dir", "--seed"],
      "config_arg": "--config"
    },
    {
      "script": "eval.py",
      "purpose": "eval",
      "key_args": ["--checkpoint", "--split"],
      "config_arg": null
    }
  ],
  "data_requirements": {
    "type": "auto-downloadable",
    "download_script": "scripts/download_data.py",
    "data_path_arg": "--data_dir",
    "estimated_size_gb": null
  },
  "gpu_required": true,
  "multi_gpu": false,
  "estimated_vram_gb": 8,
  "readme_steps": [
    {"category": "install", "command": "pip install -r requirements.txt"},
    {"category": "data", "command": "python scripts/download_data.py"},
    {"category": "train", "command": "python train.py --config configs/baseline.yaml"},
    {"category": "eval", "command": "python eval.py --checkpoint outputs/best.ckpt"}
  ],
  "analysis_notes": "Main paper result is Table 2 row 3. Default config reproduces baseline.",
  "analyzed_at": "2026-06-09T12:00:00"
}
```

Output summary:
```
🔍 Repo analysis complete: example-repo
- Type: training + evaluation
- Framework: PyTorch
- Entry points: train.py, eval.py, preprocess.py
- Config: YAML (configs/train.yaml)
- Data: auto-downloadable via scripts/download_data.py
- GPU: required (~8GB VRAM)
- README steps: 4 found

Profile: .copaw/reproduces/example-repo/REPO_PROFILE.json
```

## Key Rules

- **Read before scanning** — always read README fully before running `find`/`grep`; the README usually contains the exact commands needed
- **Preserve exact commands** — copy README commands verbatim into `readme_steps`; do not infer or rewrite them
- **Distinguish auto vs manual data** — HuggingFace `load_dataset()` calls are auto-downloadable; explicit download links are manual
- **Don't run anything** — this skill is analysis only; no installs, no script execution
- **Note gated models** — if the repo uses gated HuggingFace models (e.g., `meta-llama/`), flag this in `analysis_notes`; they require `huggingface-cli login`
- **Config system accuracy matters** — `/reproduction-planner` uses this to generate correct override commands
