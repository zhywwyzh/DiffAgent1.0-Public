# -*- coding: utf-8 -*-
"""Coding mode skill routing and long-task workspace skeleton."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
import re
from pathlib import Path

from ..constant import ACTIVE_SKILLS_DIR, WORKING_DIR

_SKILL_INVOCATION_RE = re.compile(
    r"^\s*/(?P<name>[A-Za-z0-9][A-Za-z0-9_.-]*)(?P<rest>(?:\s+.*)?)$",
    re.DOTALL,
)
_RESUME_INVOCATION_RE = re.compile(
    r"^\s*/resume\s+(?P<task_id>[A-Za-z0-9_.-]+)(?P<rest>(?:\s+.*)?)?$",
    re.DOTALL,
)
_TASK_DETAIL_RE = re.compile(
    r"^\s*/task\s+(?P<task_id>[A-Za-z0-9_.-]+)\s*$",
    re.DOTALL,
)
_AUTO_COMMAND_RE = re.compile(
    r"^\s*/auto\s+(?P<task_id>[A-Za-z0-9_.-]+)\s+"
    r"(?P<action>start|status|stop)\s*$",
    re.DOTALL,
)
_LOOP_COMMAND_RE = re.compile(
    r"^\s*/loop\s+(?P<task_id>[A-Za-z0-9_.-]+)\s+"
    r"(?P<action>start|status|stop)\s*$",
    re.DOTALL,
)


@dataclass(frozen=True)
class SkillInvocation:
    """Parsed explicit skill invocation."""

    skill_name: str
    arguments: str
    raw_text: str


@dataclass(frozen=True)
class SkillResolution:
    """Resolved skill path and content."""

    invocation: SkillInvocation
    skill_dir: Path
    skill_md_path: Path
    skill_md: str
    shared_references: dict[str, str] | None = None


@dataclass(frozen=True)
class LongTaskWorkspace:
    """Created task workspace for a long-running skill task."""

    task_id: str
    path: Path
    plan_path: Path
    status_path: Path
    log_path: Path
    next_path: Path


@dataclass(frozen=True)
class ResumeInvocation:
    """Parsed `/resume task_id` invocation."""

    task_id: str
    arguments: str
    raw_text: str


@dataclass(frozen=True)
class TaskResumeContext:
    """Context injected when resuming an existing long task."""

    invocation: ResumeInvocation
    workspace: LongTaskWorkspace
    injected_text: str


@dataclass(frozen=True)
class TaskCommand:
    """Parsed task inspection command."""

    command: str
    task_id: str | None = None


@dataclass(frozen=True)
class AutoCommand:
    """Parsed background runner command."""

    task_id: str
    action: str


@dataclass(frozen=True)
class LoopCommand:
    """Parsed auto-loop command."""

    task_id: str
    action: str


@dataclass(frozen=True)
class SkillRuntimeContext:
    """Context injected into the agent for one explicit skill invocation."""

    resolution: SkillResolution
    workspace: LongTaskWorkspace
    injected_text: str


@dataclass(frozen=True)
class SkillRuntimeProbe:
    """Best-effort probe result for route logging."""

    invocation: SkillInvocation | None
    resolution: SkillResolution | None
    error: str | None = None


def parse_skill_invocation(text: str | None) -> SkillInvocation | None:
    """Parse ARIS-style `/skill-name ...` invocations."""
    if not text:
        return None
    match = _SKILL_INVOCATION_RE.match(text)
    if not match:
        return None
    skill_name = match.group("name").strip()
    arguments = (match.group("rest") or "").strip()
    return SkillInvocation(
        skill_name=skill_name,
        arguments=arguments,
        raw_text=text,
    )


def parse_resume_invocation(text: str | None) -> ResumeInvocation | None:
    """Parse `/resume task_id ...` invocations."""
    if not text:
        return None
    match = _RESUME_INVOCATION_RE.match(text)
    if not match:
        return None
    return ResumeInvocation(
        task_id=match.group("task_id").strip(),
        arguments=(match.group("rest") or "").strip(),
        raw_text=text,
    )


def parse_task_command(text: str | None) -> TaskCommand | None:
    """Parse `/tasks` and `/task task_id` inspection commands."""
    if not text:
        return None
    stripped = text.strip()
    if stripped == "/tasks":
        return TaskCommand(command="list")
    match = _TASK_DETAIL_RE.match(stripped)
    if match:
        return TaskCommand(
            command="detail",
            task_id=match.group("task_id").strip(),
        )
    return None


def parse_auto_command(text: str | None) -> AutoCommand | None:
    """Parse `/auto task_id start|status|stop` commands."""
    if not text:
        return None
    match = _AUTO_COMMAND_RE.match(text.strip())
    if not match:
        return None
    return AutoCommand(
        task_id=match.group("task_id").strip(),
        action=match.group("action").strip(),
    )


def parse_loop_command(text: str | None) -> LoopCommand | None:
    """Parse `/loop task_id start|status|stop` commands."""
    if not text:
        return None
    match = _LOOP_COMMAND_RE.match(text.strip())
    if not match:
        return None
    return LoopCommand(
        task_id=match.group("task_id").strip(),
        action=match.group("action").strip(),
    )


def get_skill_roots() -> list[Path]:
    """Return skill roots to search for explicit ARIS-style invocations."""
    roots: list[Path] = []

    env_roots = os.environ.get("COPAW_ARIS_SKILL_ROOTS", "")
    for item in env_roots.split(os.pathsep):
        item = item.strip()
        if item:
            roots.append(Path(item).expanduser().resolve())

    roots.extend(
        [
            ACTIVE_SKILLS_DIR,
            WORKING_DIR / "active_skills" / "aris",
            WORKING_DIR / "aris",
            Path("/tmp/aris"),
            Path.cwd() / ".agents" / "skills" / "aris",
            Path.cwd() / "third_party" / "aris",
            Path.cwd() / "vendor" / "aris",
        ],
    )

    deduped: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root)
        if key not in seen:
            seen.add(key)
            deduped.append(root)
    return deduped


def get_task_roots() -> list[Path]:
    """Return task workspace roots to search for `/resume`."""
    roots: list[Path] = []
    env_root = os.environ.get("COPAW_TASKS_DIR")
    if env_root:
        roots.append(Path(env_root).expanduser().resolve())
    roots.extend(
        [
            WORKING_DIR / "tasks",
            Path.cwd() / "data" / "tasks",
        ],
    )

    deduped: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root)
        if key not in seen:
            seen.add(key)
            deduped.append(root)
    return deduped


def _skill_candidates(root: Path, skill_name: str) -> list[Path]:
    """Return candidate skill directories for a root."""
    return [
        root / skill_name,
        root / "skills" / skill_name,
        root / "skills" / "skills-codex" / skill_name,
        root / "skills" / "skills-codex-claude-review" / skill_name,
        root / "skills" / "skills-codex-gemini-review" / skill_name,
    ]


def _shared_reference_dirs(skill_dir: Path) -> list[Path]:
    """Return likely ARIS shared-reference directories for a skill."""
    candidates: list[Path] = []
    for parent in [skill_dir, *skill_dir.parents]:
        candidates.extend(
            [
                parent / "shared-references",
                parent / "skills" / "shared-references",
            ],
        )
    deduped: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate)
        if key not in seen:
            seen.add(key)
            deduped.append(candidate)
    return deduped


def _read_shared_references(skill_dir: Path, *, max_files: int = 8) -> dict[str, str]:
    """Read a bounded set of ARIS shared-reference markdown files."""
    references: dict[str, str] = {}
    for directory in _shared_reference_dirs(skill_dir):
        if not directory.is_dir():
            continue
        for path in sorted(directory.glob("*.md")):
            if len(references) >= max_files:
                return references
            try:
                references[str(path)] = path.read_text(encoding="utf-8")
            except OSError:
                continue
        if references:
            return references
    return references


def resolve_skill(
    invocation: SkillInvocation,
    *,
    skill_roots: list[Path] | None = None,
) -> SkillResolution | None:
    """Resolve an invocation to a SKILL.md file."""
    roots = skill_roots if skill_roots is not None else get_skill_roots()
    for root in roots:
        if root.name == invocation.skill_name and (root / "SKILL.md").exists():
            skill_dir = root
            skill_md_path = skill_dir / "SKILL.md"
            return SkillResolution(
                invocation=invocation,
                skill_dir=skill_dir,
                skill_md_path=skill_md_path,
                skill_md=skill_md_path.read_text(encoding="utf-8"),
                shared_references=_read_shared_references(skill_dir),
            )
        for skill_dir in _skill_candidates(root, invocation.skill_name):
            skill_md_path = skill_dir / "SKILL.md"
            if skill_md_path.exists():
                return SkillResolution(
                    invocation=invocation,
                    skill_dir=skill_dir,
                    skill_md_path=skill_md_path,
                    skill_md=skill_md_path.read_text(encoding="utf-8"),
                    shared_references=_read_shared_references(skill_dir),
                )
    return None


def create_long_task_workspace(
    resolution: SkillResolution,
    *,
    session_id: str,
    user_id: str,
    base_dir: Path | None = None,
) -> LongTaskWorkspace:
    """Create a minimal long-task workspace with status files."""
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    safe_skill_name = re.sub(r"[^A-Za-z0-9_.-]+", "-", resolution.invocation.skill_name)
    if base_dir is not None:
        task_root = base_dir
    elif os.environ.get("COPAW_TASKS_DIR"):
        task_root = Path(os.environ["COPAW_TASKS_DIR"]).expanduser().resolve()
    else:
        task_root = WORKING_DIR / "tasks"
    try:
        task_root.mkdir(parents=True, exist_ok=True)
    except OSError:
        if base_dir is not None or os.environ.get("COPAW_TASKS_DIR"):
            raise
        task_root = Path.cwd() / "data" / "tasks"
        task_root.mkdir(parents=True, exist_ok=True)
    base_task_id = f"task_{timestamp}_{safe_skill_name}"
    task_id = base_task_id
    path = task_root / task_id
    suffix = 2
    while path.exists():
        task_id = f"{base_task_id}_{suffix}"
        path = task_root / task_id
        suffix += 1
    path.mkdir(parents=True, exist_ok=False)

    plan_path = path / "PLAN.md"
    status_path = path / "STATUS.md"
    log_path = path / "LOG.md"
    next_path = path / "NEXT.md"

    metadata = {
        "task_id": task_id,
        "session_id": session_id,
        "user_id": user_id,
        "skill_name": resolution.invocation.skill_name,
        "skill_md_path": str(resolution.skill_md_path),
        "created_at": timestamp,
        "state": "initialized",
    }

    plan_path.write_text(
        "# Plan\n\nPending model-generated plan from the invoked SKILL.md.\n",
        encoding="utf-8",
    )
    status_path.write_text(
        "# Status\n\n```json\n"
        + json.dumps(metadata, ensure_ascii=False, indent=2)
        + "\n```\n",
        encoding="utf-8",
    )
    log_path.write_text(
        "# Log\n\n"
        f"- Created task workspace for `/{resolution.invocation.skill_name}`.\n"
        f"- Original request: {resolution.invocation.raw_text}\n",
        encoding="utf-8",
    )
    next_path.write_text(
        "# Next\n\n"
        "Read the injected SKILL.md, produce or update PLAN.md, update STATUS.md "
        "and LOG.md, then write the concrete next resumable step here.\n",
        encoding="utf-8",
    )

    return LongTaskWorkspace(
        task_id=task_id,
        path=path,
        plan_path=plan_path,
        status_path=status_path,
        log_path=log_path,
        next_path=next_path,
    )


def resolve_task_workspace(
    task_id: str,
    *,
    task_roots: list[Path] | None = None,
) -> LongTaskWorkspace | None:
    """Resolve a task_id to an existing task workspace."""
    roots = task_roots if task_roots is not None else get_task_roots()
    for root in roots:
        path = root / task_id
        if not path.is_dir():
            continue
        return LongTaskWorkspace(
            task_id=task_id,
            path=path,
            plan_path=path / "PLAN.md",
            status_path=path / "STATUS.md",
            log_path=path / "LOG.md",
            next_path=path / "NEXT.md",
        )
    return None


def list_task_workspaces(
    *,
    task_roots: list[Path] | None = None,
) -> list[LongTaskWorkspace]:
    """List known task workspaces from all task roots."""
    roots = task_roots if task_roots is not None else get_task_roots()
    tasks: dict[str, LongTaskWorkspace] = {}
    for root in roots:
        if not root.is_dir():
            continue
        for path in sorted(root.iterdir()):
            if not path.is_dir() or not path.name.startswith("task_"):
                continue
            if path.name in tasks:
                continue
            tasks[path.name] = LongTaskWorkspace(
                task_id=path.name,
                path=path,
                plan_path=path / "PLAN.md",
                status_path=path / "STATUS.md",
                log_path=path / "LOG.md",
                next_path=path / "NEXT.md",
            )
    return sorted(
        tasks.values(),
        key=lambda task: task.path.stat().st_mtime if task.path.exists() else 0,
        reverse=True,
    )


def _read_task_file(path: Path, *, max_chars: int = 12000) -> str:
    """Read a task file for prompt injection with a simple size cap."""
    if not path.exists():
        return "(missing)"
    content = path.read_text(encoding="utf-8", errors="replace")
    if len(content) <= max_chars:
        return content
    return content[-max_chars:]


def _first_nonempty_line(content: str) -> str:
    for line in content.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and not stripped.startswith("```"):
            return stripped
    return ""


def render_task_list(
    *,
    task_roots: list[Path] | None = None,
    limit: int = 20,
) -> str:
    """Render task list for `/tasks`."""
    tasks = list_task_workspaces(task_roots=task_roots)
    if not tasks:
        return "当前没有找到长程任务。"

    lines = ["当前长程任务："]
    for task in tasks[:limit]:
        status = _first_nonempty_line(_read_task_file(task.status_path, max_chars=2000))
        next_line = _first_nonempty_line(_read_task_file(task.next_path, max_chars=2000))
        lines.append(f"- `{task.task_id}`")
        if status:
            lines.append(f"  状态：{status}")
        if next_line:
            lines.append(f"  下一步：{next_line}")
        lines.append(f"  目录：{task.path}")
    return "\n".join(lines)


def render_task_detail(
    task_id: str,
    *,
    task_roots: list[Path] | None = None,
) -> str:
    """Render task detail for `/task task_id`."""
    workspace = resolve_task_workspace(task_id, task_roots=task_roots)
    if workspace is None:
        return f"没有找到任务 `{task_id}`。"
    return (
        f"任务 `{workspace.task_id}`\n\n"
        f"目录：{workspace.path}\n\n"
        "## STATUS.md\n"
        f"{_read_task_file(workspace.status_path).strip()}\n\n"
        "## NEXT.md\n"
        f"{_read_task_file(workspace.next_path).strip()}\n\n"
        "## PLAN.md\n"
        f"{_read_task_file(workspace.plan_path).strip()}\n\n"
        "## LOG.md\n"
        f"{_read_task_file(workspace.log_path).strip()}"
    )


def build_task_resume_injection(
    invocation: ResumeInvocation,
    workspace: LongTaskWorkspace,
) -> str:
    """Build runtime context for resuming a task."""
    return (
        "[ARIS_TASK_RESUME]\n"
        f"task_id: {workspace.task_id}\n"
        f"task_workspace: {workspace.path}\n"
        "rules:\n"
        "- This is an explicit resume request in coding mode.\n"
        "- Use PLAN.md, STATUS.md, LOG.md, and NEXT.md as the task state.\n"
        "- Continue from NEXT.md and update task files when appropriate.\n"
        "- Before the final answer, write back STATUS.md, LOG.md, and NEXT.md.\n"
        "- Do not start unsafe or long-running execution unless explicitly requested.\n"
        "\n--- PLAN.md ---\n"
        f"{_read_task_file(workspace.plan_path).strip()}\n"
        "--- STATUS.md ---\n"
        f"{_read_task_file(workspace.status_path).strip()}\n"
        "--- LOG.md ---\n"
        f"{_read_task_file(workspace.log_path).strip()}\n"
        "--- NEXT.md ---\n"
        f"{_read_task_file(workspace.next_path).strip()}\n"
        "--- END TASK STATE ---\n"
        "[/ARIS_TASK_RESUME]"
    )


def prepare_task_resume_context(
    text: str | None,
    *,
    task_roots: list[Path] | None = None,
) -> TaskResumeContext | None:
    """Resolve `/resume task_id` and build task-state injection."""
    invocation = parse_resume_invocation(text)
    if invocation is None:
        return None
    workspace = resolve_task_workspace(
        invocation.task_id,
        task_roots=task_roots,
    )
    if workspace is None:
        return None
    return TaskResumeContext(
        invocation=invocation,
        workspace=workspace,
        injected_text=build_task_resume_injection(invocation, workspace),
    )


def build_skill_runtime_injection(
    resolution: SkillResolution,
    workspace: LongTaskWorkspace,
) -> str:
    """Build runtime context injected into the user request."""
    shared_refs = ""
    if resolution.shared_references:
        parts = ["\n--- ARIS SHARED REFERENCES ---"]
        for path, content in resolution.shared_references.items():
            parts.append(f"\n### {path}\n{content.strip()}")
        parts.append("--- END ARIS SHARED REFERENCES ---")
        shared_refs = "\n".join(parts) + "\n"

    return (
        "[ARIS_SKILL_RUNTIME]\n"
        f"task_id: {workspace.task_id}\n"
        f"task_workspace: {workspace.path}\n"
        f"skill_name: {resolution.invocation.skill_name}\n"
        f"skill_dir: {resolution.skill_dir}\n"
        f"skill_md_path: {resolution.skill_md_path}\n"
        "rules:\n"
        "- This is an explicit ARIS-style skill invocation in coding mode.\n"
        "- Follow the SKILL.md content below as the task contract.\n"
        "- Treat this turn as the planning/bootstrap phase of a long task.\n"
        "- Before the final answer, write back PLAN.md, STATUS.md, LOG.md, and NEXT.md.\n"
        "- NEXT.md must contain the concrete next resumable step.\n"
        "- Do not start unsafe or long-running execution unless explicitly requested.\n"
        "\n--- SKILL.md ---\n"
        f"{resolution.skill_md.strip()}\n"
        "--- END SKILL.md ---\n"
        f"{shared_refs}"
        "[/ARIS_SKILL_RUNTIME]"
    )


def prepare_skill_runtime_context(
    text: str | None,
    *,
    session_id: str,
    user_id: str,
    skill_roots: list[Path] | None = None,
    task_base_dir: Path | None = None,
) -> SkillRuntimeContext | None:
    """Resolve a `/skill` request and create its minimal task workspace."""
    invocation = parse_skill_invocation(text)
    if invocation is None:
        return None
    resolution = resolve_skill(invocation, skill_roots=skill_roots)
    if resolution is None:
        return None
    workspace = create_long_task_workspace(
        resolution,
        session_id=session_id,
        user_id=user_id,
        base_dir=task_base_dir,
    )
    return SkillRuntimeContext(
        resolution=resolution,
        workspace=workspace,
        injected_text=build_skill_runtime_injection(resolution, workspace),
    )


def probe_skill_runtime(
    text: str | None,
    *,
    skill_roots: list[Path] | None = None,
) -> SkillRuntimeProbe:
    """Probe explicit skill routing without creating a task workspace."""
    invocation = parse_skill_invocation(text)
    if invocation is None:
        return SkillRuntimeProbe(
            invocation=None,
            resolution=None,
            error="not_a_skill_invocation",
        )
    resolution = resolve_skill(invocation, skill_roots=skill_roots)
    if resolution is None:
        return SkillRuntimeProbe(
            invocation=invocation,
            resolution=None,
            error="skill_not_found",
        )
    return SkillRuntimeProbe(
        invocation=invocation,
        resolution=resolution,
        error=None,
    )


def inject_skill_runtime_into_msgs(
    msgs,
    context: SkillRuntimeContext,
):
    """Return a shallow-copied message list with runtime context on the last user msg."""
    if not msgs:
        return msgs
    original_text = context.resolution.invocation.raw_text
    injected = (
        f"{context.injected_text}\n\n"
        "Original user request:\n"
        f"{original_text}"
    )
    copied = list(msgs)
    last = copied[-1]
    if isinstance(last, dict):
        updated = dict(last)
        content = updated.get("content")
        if isinstance(content, str):
            updated["content"] = injected
        elif isinstance(content, list):
            updated["content"] = [
                {"type": "text", "text": injected},
            ]
        else:
            updated["text"] = injected
        copied[-1] = updated
        return copied

    from agentscope.message import Msg, TextBlock

    copied[-1] = Msg(
        name=getattr(last, "name", "user"),
        role=getattr(last, "role", "user"),
        content=[TextBlock(type="text", text=injected)],
    )
    return copied


def inject_task_resume_into_msgs(
    msgs,
    context: TaskResumeContext,
):
    """Return a copied message list with resume context on the last user msg."""
    if not msgs:
        return msgs
    injected = (
        f"{context.injected_text}\n\n"
        "Original user request:\n"
        f"{context.invocation.raw_text}"
    )
    copied = list(msgs)
    last = copied[-1]
    if isinstance(last, dict):
        updated = dict(last)
        content = updated.get("content")
        if isinstance(content, str):
            updated["content"] = injected
        elif isinstance(content, list):
            updated["content"] = [
                {"type": "text", "text": injected},
            ]
        else:
            updated["text"] = injected
        copied[-1] = updated
        return copied

    from agentscope.message import Msg, TextBlock

    copied[-1] = Msg(
        name=getattr(last, "name", "user"),
        role=getattr(last, "role", "user"),
        content=[TextBlock(type="text", text=injected)],
    )
    return copied
