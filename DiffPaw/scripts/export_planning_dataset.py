#!/usr/bin/env python3
"""Export planner outputs for a query list into reusable evaluation data."""
from __future__ import annotations

import argparse
import asyncio
import importlib
import importlib.machinery
import json
import os
import re
import sys
import types
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[1]
RUNNER_DIR = REPO_ROOT / "src" / "copaw" / "app" / "runner"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "data" / "planning" / "eval"


def _ensure_repo_on_path() -> None:
    repo_root = str(REPO_ROOT)
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)


def _load_planning_module():
    _ensure_repo_on_path()

    import copaw.app

    if "copaw.app.runner" not in sys.modules:
        spec = importlib.machinery.ModuleSpec(
            "copaw.app.runner",
            loader=None,
            is_package=True,
        )
        spec.submodule_search_locations = [str(RUNNER_DIR)]
        module = types.ModuleType("copaw.app.runner")
        module.__package__ = "copaw.app.runner"
        module.__path__ = [str(RUNNER_DIR)]
        module.__file__ = str(RUNNER_DIR / "__init__.py")
        module.__spec__ = spec
        sys.modules["copaw.app.runner"] = module

    return importlib.import_module("copaw.app.runner.planning")


def _strip_markdown_prefix(text: str) -> str:
    stripped = text.strip()
    stripped = re.sub(r"^[-*+]\s+", "", stripped)
    stripped = re.sub(r"^\d+\.\s+", "", stripped)
    return stripped.strip()


def _read_queries(path: Path) -> list[tuple[int, str]]:
    queries: list[tuple[int, str]] = []
    for line_no, raw_line in enumerate(
        path.read_text(encoding="utf-8").splitlines(),
        start=1,
    ):
        line = _strip_markdown_prefix(raw_line)
        if not line or line.startswith("#"):
            continue
        queries.append((line_no, line))
    return queries


def _build_dispatch_payload(step: Any) -> dict[str, Any]:
    tool_name = step.tool_name or None
    tool_input = dict(step.tool_input or {})
    return {
        "kind": "tool_call" if tool_name else "vla_prompt",
        "prompt": step.string,
        "tool_name": tool_name,
        "tool_input": tool_input,
        "replan_instruction": step.replan_instruction or "",
    }


def _build_step_signature(step: Any) -> str:
    dispatch = _build_dispatch_payload(step)
    if dispatch["kind"] == "tool_call":
        payload = json.dumps(dispatch["tool_input"], ensure_ascii=False, sort_keys=True)
        return f"{step.task_id}|{dispatch['tool_name']}|{payload}"
    return f"{step.task_id}|{dispatch['prompt']}"


def _build_record(
    *,
    case_id: str,
    source_line: int,
    user_query: str,
    plan: Any,
    input_path: Path,
    max_steps: int,
    env_context: str,
) -> dict[str, Any]:
    steps = []
    for index, step in enumerate(plan.steps, start=1):
        dispatch = _build_dispatch_payload(step)
        steps.append(
            {
                "index": index,
                "title": step.title,
                "details": step.details,
                "task_id": step.task_id,
                "dispatch": dispatch,
                "comparison_key": _build_step_signature(step),
            }
        )

    return {
        "case_id": case_id,
        "input_file": str(input_path),
        "source_line": source_line,
        "user_query": user_query,
        "planner_args": {
            "env_context": env_context,
            "max_steps": max_steps,
        },
        "plan_title": plan.title,
        "plan_goal": plan.goal,
        "requires_confirmation": plan.requires_confirmation,
        "risks": list(plan.risks),
        "steps": steps,
        "action_signature": [step["comparison_key"] for step in steps],
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    }


async def _generate_dataset(
    *,
    planning_module: Any,
    queries: list[tuple[int, str]],
    input_path: Path,
    output_path: Path,
    env_context: str,
    max_steps: int,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for case_index, (line_no, query) in enumerate(queries, start=1):
        plan = await planning_module.generate_execution_plan(
            query,
            env_context=env_context,
            max_steps=max_steps,
        )
        record = _build_record(
            case_id=f"{input_path.stem}_{case_index:03d}",
            source_line=line_no,
            user_query=query,
            plan=plan,
            input_path=input_path,
            max_steps=max_steps,
            env_context=env_context,
        )
        records.append(record)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as file:
        for record in records:
            file.write(json.dumps(record, ensure_ascii=False))
            file.write("\n")
    return records


def _default_output_paths(input_path: Path) -> tuple[Path, Path]:
    stem = input_path.stem
    return (
        DEFAULT_OUTPUT_DIR / f"{stem}_plan_dataset.jsonl",
        DEFAULT_OUTPUT_DIR / f"{stem}_planning_context.jsonl",
    )


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Export planner outputs from a markdown/plain-text query file.",
    )
    parser.add_argument(
        "input_file",
        type=Path,
        help="Markdown or plain-text file containing one user query per line.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output JSONL path for the distilled dataset.",
    )
    parser.add_argument(
        "--debug-output",
        type=Path,
        default=None,
        help="Output JSONL path for raw planner debug dump records.",
    )
    parser.add_argument(
        "--env-context",
        default="",
        help="Environment context passed into `generate_execution_plan`.",
    )
    parser.add_argument(
        "--max-steps",
        type=int,
        default=8,
        help="Maximum number of planner steps per query.",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    input_path = args.input_file.expanduser().resolve()
    if not input_path.is_file():
        raise FileNotFoundError(f"Input file not found: {input_path}")

    output_path, debug_path = _default_output_paths(input_path)
    if args.output is not None:
        output_path = args.output.expanduser().resolve()
    if args.debug_output is not None:
        debug_path = args.debug_output.expanduser().resolve()

    queries = _read_queries(input_path)
    if not queries:
        raise ValueError(f"No usable queries found in {input_path}")

    debug_path.parent.mkdir(parents=True, exist_ok=True)
    if output_path.exists():
        output_path.unlink()
    if debug_path.exists():
        debug_path.unlink()

    os.environ["COPAW_PLANNING_DEBUG_DUMP_ENABLED"] = "1"
    os.environ["COPAW_PLANNING_DEBUG_DUMP_FILE"] = str(debug_path)

    planning_module = _load_planning_module()
    records = asyncio.run(
        _generate_dataset(
            planning_module=planning_module,
            queries=queries,
            input_path=input_path,
            output_path=output_path,
            env_context=args.env_context,
            max_steps=args.max_steps,
        )
    )

    print(f"Input file: {input_path}")
    print(f"Queries exported: {len(records)}")
    print(f"Dataset JSONL: {output_path}")
    print(f"Planner debug dump: {debug_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
