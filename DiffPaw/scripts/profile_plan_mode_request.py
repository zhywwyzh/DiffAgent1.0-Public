#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Profile the plan-mode model calls for one request and save prompts.

This script runs the plan-mode core pipeline:
1. safety assessment
2. planning
3. plan review

For each model call it saves the formatted prompt payload to disk and records
timings in a summary JSON for later manual review.
"""
from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import re
import sys
import time
import types
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any


def _slugify(text: str, limit: int = 48) -> str:
    normalized = re.sub(r"\s+", "_", text.strip())
    normalized = re.sub(r"[^\w\u4e00-\u9fff-]", "_", normalized)
    normalized = re.sub(r"_+", "_", normalized).strip("_")
    return normalized[:limit] or "request"


def _detect_stage(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False)
    if "flight-safety-judge 模式" in text:
        return "safety"
    if "planning-only 模式" in text:
        return "planning"
    if "plan-review 模式" in text:
        return "review"
    return "unknown"


def _json_default(value: Any) -> Any:
    if isinstance(value, Path):
        return str(value)
    if hasattr(value, "model_dump"):
        try:
            return value.model_dump(mode="json")
        except Exception:
            return str(value)
    return str(value)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default),
        encoding="utf-8",
    )


def _extract_response_text(response: Any) -> str:
    parts: list[str] = []
    for block in getattr(response, "content", None) or []:
        text = getattr(block, "text", None)
        if text is None and isinstance(block, dict):
            text = block.get("text")
        if text:
            parts.append(str(text))
    if parts:
        return "\n".join(parts).strip()
    text = getattr(response, "text", None)
    if isinstance(text, str) and text.strip():
        return text.strip()
    return str(response).strip()


@dataclass
class PromptRecord:
    stage: str
    sequence: int
    format_duration_ms: float
    chars: int
    tokens_est: int | None
    prompt_path: Path


def _import_plan_mode_modules(repo_root: Path) -> tuple[Any, Any, Any, Any, Any]:
    src_dir = repo_root / "src"
    sys.path.insert(0, str(src_dir))

    import copaw  # noqa: F401
    import copaw.app  # noqa: F401

    runner_pkg = types.ModuleType("copaw.app.runner")
    runner_pkg.__path__ = [str((src_dir / "copaw" / "app" / "runner").resolve())]
    sys.modules["copaw.app.runner"] = runner_pkg

    build_env_context = importlib.import_module("copaw.app.runner.utils").build_env_context
    planning = importlib.import_module("copaw.app.runner.planning")
    model_factory = importlib.import_module("copaw.agents.model_factory")
    token_counting = importlib.import_module("copaw.agents.utils.token_counting")
    providers = importlib.import_module("copaw.providers")
    return (
        build_env_context,
        planning,
        model_factory.create_model_and_formatter,
        token_counting.safe_count_message_tokens,
        providers.get_active_llm_config,
    )


async def _run_profile(args: argparse.Namespace) -> Path:
    repo_root = Path(args.repo_root).resolve()
    (
        build_env_context,
        planning,
        real_create_model_and_formatter,
        safe_count_message_tokens,
        get_active_llm_config,
    ) = _import_plan_mode_modules(repo_root)

    timestamp = datetime.now().strftime("%Y%m%dT%H%M%S")
    output_dir = Path(args.output_dir).resolve() if args.output_dir else (
        repo_root / "logs" / "plan_mode_profiles" / f"{timestamp}_{_slugify(args.query)}"
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    prompt_dir = output_dir / "prompts"
    response_dir = output_dir / "responses"
    prompt_dir.mkdir(parents=True, exist_ok=True)
    response_dir.mkdir(parents=True, exist_ok=True)

    _write_json(
        output_dir / "request.json",
        {
            "query": args.query,
            "session_id": args.session_id,
            "user_id": args.user_id,
            "channel": args.channel,
            "max_steps": args.max_steps,
            "repo_root": str(repo_root),
        },
    )

    stage_counts: dict[str, int] = defaultdict(int)
    pending_prompt_records: dict[str, deque[PromptRecord]] = defaultdict(deque)
    prompt_records: list[PromptRecord] = []
    model_call_records: list[dict[str, Any]] = []

    original_factory = planning.create_model_and_formatter

    class InstrumentedFormatter:
        def __init__(self, inner: Any):
            self._inner = inner

        async def format(self, messages: Any, **kwargs: Any) -> Any:
            started = time.perf_counter()
            result = await self._inner.format(messages, **kwargs)
            duration_ms = (time.perf_counter() - started) * 1000
            stage = _detect_stage(result)
            stage_counts[stage] += 1
            sequence = stage_counts[stage]
            prompt_path = prompt_dir / f"{sequence:02d}_{stage}_prompt.json"
            _write_json(prompt_path, result)

            chars = len(json.dumps(result, ensure_ascii=False))
            try:
                tokens_est = int(await safe_count_message_tokens(result))
            except Exception:
                tokens_est = None

            record = PromptRecord(
                stage=stage,
                sequence=sequence,
                format_duration_ms=duration_ms,
                chars=chars,
                tokens_est=tokens_est,
                prompt_path=prompt_path,
            )
            prompt_records.append(record)
            pending_prompt_records[stage].append(record)
            return result

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

    class InstrumentedModel:
        def __init__(self, inner: Any):
            object.__setattr__(self, "_inner", inner)
            object.__setattr__(self, "stream", getattr(inner, "stream", None))

        def __setattr__(self, name: str, value: Any) -> None:
            if name == "_inner":
                object.__setattr__(self, name, value)
                return
            if name == "stream":
                try:
                    setattr(self._inner, "stream", value)
                except Exception:
                    pass
            object.__setattr__(self, name, value)

        async def __call__(self, prompt: Any, **kwargs: Any) -> Any:
            stage = _detect_stage(prompt)
            prompt_record = (
                pending_prompt_records[stage].popleft()
                if pending_prompt_records[stage]
                else None
            )
            started = time.perf_counter()
            response_path: Path | None = None
            status = "ok"
            error_payload: dict[str, str] | None = None
            try:
                response = await self._inner(prompt, **kwargs)
                response_text = _extract_response_text(response)
                if prompt_record is not None:
                    response_path = response_dir / (
                        f"{prompt_record.sequence:02d}_{stage}_response.txt"
                    )
                    response_path.write_text(response_text, encoding="utf-8")
                return response
            except Exception as exc:
                status = "error"
                error_payload = {
                    "type": type(exc).__name__,
                    "message": str(exc),
                }
                raise
            finally:
                model_call_records.append(
                    {
                        "stage": stage,
                        "sequence": (
                            prompt_record.sequence if prompt_record is not None else None
                        ),
                        "prompt_path": (
                            str(prompt_record.prompt_path)
                            if prompt_record is not None
                            else None
                        ),
                        "response_path": (
                            str(response_path) if response_path is not None else None
                        ),
                        "duration_ms": (time.perf_counter() - started) * 1000,
                        "status": status,
                        "error": error_payload,
                    }
                )

        def __getattr__(self, name: str) -> Any:
            return getattr(self._inner, name)

    def instrumented_factory(*factory_args: Any, **factory_kwargs: Any) -> tuple[Any, Any]:
        model, formatter = real_create_model_and_formatter(*factory_args, **factory_kwargs)
        return InstrumentedModel(model), InstrumentedFormatter(formatter)

    planning.create_model_and_formatter = instrumented_factory
    try:
        total_started = time.perf_counter()
        env_context = build_env_context(
            session_id=args.session_id,
            user_id=args.user_id,
            channel=args.channel,
            working_dir=str((Path.home() / ".copaw").resolve()),
        )
        (output_dir / "env_context.txt").write_text(env_context, encoding="utf-8")

        safety_started = time.perf_counter()
        safety = await planning.assess_flight_request_safety(
            args.query,
            env_context=env_context,
        )
        safety_duration_ms = (time.perf_counter() - safety_started) * 1000

        plan = None
        pending_plan = None
        planning_duration_ms = None
        pending_duration_ms = None

        if safety.safe:
            planning_started = time.perf_counter()
            plan = await planning.generate_execution_plan(
                args.query,
                env_context=env_context,
                max_steps=args.max_steps,
            )
            planning_duration_ms = (time.perf_counter() - planning_started) * 1000

            pending_started = time.perf_counter()
            pending_plan = planning.create_pending_plan(
                user_query=args.query,
                channel=args.channel,
                plan=plan,
            )
            pending_duration_ms = (time.perf_counter() - pending_started) * 1000

        total_duration_ms = (time.perf_counter() - total_started) * 1000
    finally:
        planning.create_model_and_formatter = original_factory

    summary = {
        "query": args.query,
        "active_model_config": get_active_llm_config().model_dump(mode="json"),
        "timing_ms": {
            "assess_flight_request_safety_total": safety_duration_ms,
            "generate_execution_plan_total": planning_duration_ms,
            "create_pending_plan": pending_duration_ms,
            "plan_mode_total_pre_execution": total_duration_ms,
        },
        "prompt_records": [
            {
                "stage": record.stage,
                "sequence": record.sequence,
                "prompt_path": str(record.prompt_path),
                "format_duration_ms": record.format_duration_ms,
                "prompt_chars": record.chars,
                "prompt_tokens_est": record.tokens_est,
            }
            for record in prompt_records
        ],
        "model_calls": model_call_records,
        "safety_result": safety.model_dump(mode="json"),
        "final_plan_steps": (
            [
                {
                    "title": step.title,
                    "task_id": step.task_id,
                    "string": step.string,
                    "tool_name": step.tool_name,
                    "tool_input": step.tool_input,
                }
                for step in plan.steps
            ]
            if plan is not None
            else []
        ),
        "pending_plan_id": (
            pending_plan.approval_request_id if pending_plan is not None else None
        ),
    }
    _write_json(output_dir / "summary.json", summary)
    return output_dir


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Save plan-mode prompts and profile each model call.",
    )
    parser.add_argument("--query", required=True, help="User request to send.")
    parser.add_argument(
        "--repo-root",
        default=".",
        help="Repository root path. Defaults to current directory.",
    )
    parser.add_argument(
        "--output-dir",
        default="",
        help="Directory to store prompts and profile outputs.",
    )
    parser.add_argument("--session-id", default="profile-plan-mode-session")
    parser.add_argument("--user-id", default="profile-plan-mode-user")
    parser.add_argument("--channel", default="console")
    parser.add_argument("--max-steps", type=int, default=8)
    args = parser.parse_args()

    output_dir = asyncio.run(_run_profile(args))
    print(str(output_dir))


if __name__ == "__main__":
    main()
