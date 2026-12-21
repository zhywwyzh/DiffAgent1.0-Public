---
name: env-setup
description: "Create an isolated uv virtual environment for a cloned GitHub repo and install all dependencies. Use when user says \"安装依赖\", \"setup env\", \"create venv\", \"环境配置\", or as a sub-skill called by /github-reproduce."
argument-hint: [repo-path]
allowed-tools: Bash(*), Read, Grep, Glob, Write, Edit
---

# Env Setup

Create isolated uv environment and install dependencies for: **$ARGUMENTS**

## Overview

This skill creates a self-contained Python environment using `uv` for a cloned repository. It reads dependency manifests in priority order, resolves conflicts, and verifies the environment is functional. Always uses `uv` — never pip, conda, or poetry directly.

## Constants

- **UV_PYTHON = "3.10"** — default Python version if repo does not specify one
- **MAX_INSTALL_RETRIES = 2** — retry count on transient install failures
- **TIMEOUT_SECONDS = 300** — max time for a single `uv pip install` call before aborting

## Workflow

### Step 1: Locate the Repo Root

If `$ARGUMENTS` is provided, use it as the repo path. Otherwise check:
1. Current working directory contains `pyproject.toml` / `setup.py` / `requirements.txt`
2. Ask the user for the path

```bash
REPO_PATH="$ARGUMENTS"
cd "$REPO_PATH"
```

### Step 2: Detect Python Version Requirement

Check in order:
1. `.python-version` file → use that exact version
2. `pyproject.toml` → `[project] requires-python` field
3. `setup.py` / `setup.cfg` → `python_requires`
4. `README.md` — scan for "Python 3.X" mentions
5. Fall back to `UV_PYTHON` (3.10)

```bash
# Example reads
cat .python-version 2>/dev/null
grep -m1 'requires-python' pyproject.toml 2>/dev/null
```

Record the resolved Python version as `$PY_VER`.

### Step 3: Detect Dependency Manifests

Scan the repo root (and `requirements/` subdirectory if it exists) for:

| Priority | File | Notes |
|----------|------|-------|
| 1 | `pyproject.toml` | Modern standard; use `uv pip install -e .` |
| 2 | `setup.py` / `setup.cfg` | Legacy; use `uv pip install -e .` |
| 3 | `requirements.txt` | Plain list |
| 4 | `requirements/base.txt` | Split layout |
| 5 | `requirements/train.txt` | Optional extras |
| 6 | `requirements/eval.txt` | Optional extras |
| 7 | `environment.yml` | conda spec — extract `pip:` section only |

Collect all found manifests. Log which ones were found:
```
📦 Dependency manifests found:
  ✓ pyproject.toml
  ✓ requirements.txt
  - requirements/train.txt
```

### Step 4: Create uv Virtual Environment

```bash
# Create venv with the resolved Python version
uv venv .venv --python "$PY_VER"

# Activate (for subsequent commands in this skill)
source .venv/bin/activate
```

If `uv` is not installed:
```bash
pip install uv --quiet
```

Venv path: `$REPO_PATH/.venv` — always local to the repo, never system-wide.

### Step 5: Install Dependencies

Install in order of manifest priority. For each manifest:

#### pyproject.toml or setup.py present → editable install first
```bash
uv pip install -e ".[all]" 2>/dev/null || \
uv pip install -e ".[train,eval]" 2>/dev/null || \
uv pip install -e "." 
```

#### requirements files → install each
```bash
uv pip install -r requirements.txt
uv pip install -r requirements/train.txt   # if exists
uv pip install -r requirements/eval.txt    # if exists
```

#### environment.yml → extract pip section only
```bash
# Parse pip: section from environment.yml and install
python -c "
import yaml, subprocess, sys
env = yaml.safe_load(open('environment.yml'))
deps = env.get('dependencies', [])
pip_deps = []
for d in deps:
    if isinstance(d, dict) and 'pip' in d:
        pip_deps.extend(d['pip'])
if pip_deps:
    subprocess.run(['uv', 'pip', 'install'] + pip_deps, check=True)
"
```

**On install failure:**
1. Read the error message carefully
2. Common fixes:
   - `No matching distribution` for a pinned version → try unpinned: `uv pip install <pkg>`
   - CUDA version mismatch for torch → install correct wheel:
     ```bash
     uv pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu121
     ```
   - C extension build failure → install system headers or use pre-built wheel
   - Conflicting versions → install with `--resolution=lowest-direct` or relax pin
3. Retry up to `MAX_INSTALL_RETRIES` times with fixes applied
4. If still failing after retries → record the failing package and continue with remaining deps

### Step 6: Install Common ML Extras (if detected in codebase)

Scan imports to detect optional deps not listed in manifests:

```bash
# Quick scan for common unlisted imports
grep -r "import wandb" . --include="*.py" -l 2>/dev/null && uv pip install wandb -q
grep -r "import tensorboard" . --include="*.py" -l 2>/dev/null && uv pip install tensorboard -q
grep -r "from accelerate" . --include="*.py" -l 2>/dev/null && uv pip install accelerate -q
grep -r "import deepspeed" . --include="*.py" -l 2>/dev/null && uv pip install deepspeed -q
```

Only install extras that are missing — skip if already satisfied.

### Step 7: Verify Environment

```bash
source .venv/bin/activate

# Python version check
python --version

# Key import checks (based on detected project type)
python -c "import torch; print('torch', torch.__version__, 'cuda:', torch.cuda.is_available())"
python -c "import numpy; print('numpy', numpy.__version__)"

# Run the repo's own check if available
[ -f "check_install.py" ] && python check_install.py
[ -f "test_install.py" ] && python test_install.py
```

If PyTorch is installed but `cuda: False` when GPU is available:
```bash
# Reinstall torch with correct CUDA version
nvidia-smi | grep "CUDA Version"   # get host CUDA version
uv pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu<VERSION>
```

### Step 8: Write Environment Summary

Write `$REPO_PATH/.venv_info.json`:
```json
{
  "python_version": "3.10.12",
  "venv_path": ".venv",
  "installed_packages": ["torch==2.1.0", "numpy==1.26.0", "..."],
  "failed_packages": [],
  "cuda_available": true,
  "setup_timestamp": "2026-06-09T12:00:00"
}
```

Output summary:
```
✅ Environment ready
- Python: 3.10.12
- venv: .venv/
- Packages installed: 42
- Failed: 0
- CUDA: ✓ (12.1)
- Activate: source .venv/bin/activate
```

If any packages failed:
```
⚠️  Environment partially ready — X packages failed to install:
  - package_a==1.2.3 → [error summary]
  - package_b → [error summary]
These may not be required for the core reproduction steps.
```

## Key Rules

- **Always use uv** — never fall back to `pip install` directly (defeats isolation purpose)
- **Never modify system Python** — all installs go into `.venv` inside the repo
- **Do not install conda packages** — extract pip deps from `environment.yml` only
- **Partial success is OK** — record failures in `.venv_info.json` and continue; let `/github-reproduce` decide whether to abort
- **GPU torch mismatch is critical** — always verify CUDA availability after torch install; a CPU-only torch will silently slow training 100×
- **Venv is repo-local** — path is always `$REPO_PATH/.venv`, never a shared location
