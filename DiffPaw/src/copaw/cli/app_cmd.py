# -*- coding: utf-8 -*-
from __future__ import annotations

import logging
import os
import shlex
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import Mapping, MutableMapping, Sequence

import click
import uvicorn

from ..constant import LOG_LEVEL_ENV
from ..config.utils import write_last_api
from ..utils.logging import setup_logger, SuppressPathAccessLogFilter

_AUTO_SETUP_DISABLED_ENV = "COPAW_DISABLE_AUTO_ENV_SETUP"
_SETUP_SCRIPTS_ENV = "COPAW_SOURCE_SETUP_SCRIPTS"
_AUTO_SETUP_DONE_ENV = "COPAW_APP_ENV_BOOTSTRAPPED"
_AUTO_SETUP_USED_ENV = "COPAW_APP_SETUP_SCRIPTS"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _normalize_setup_script(raw_path: str, repo_root: Path) -> Path:
    path = Path(raw_path).expanduser()
    if not path.is_absolute():
        path = repo_root / path
    return path


def _parse_setup_script_list(
    raw_value: str, repo_root: Path, *, required: bool = False
) -> list[Path]:
    scripts: list[Path] = []
    seen: set[str] = set()
    for entry in raw_value.split(os.pathsep):
        candidate = entry.strip()
        if not candidate:
            continue
        path = _normalize_setup_script(candidate, repo_root)
        key = str(path)
        if key in seen:
            continue
        if not path.is_file():
            if required:
                raise FileNotFoundError(f"{_SETUP_SCRIPTS_ENV}: setup script not found: {path}")
            continue
        seen.add(key)
        scripts.append(path)
    return scripts


def _resolve_setup_scripts(
    *,
    repo_root: Path | None = None,
    environ: Mapping[str, str] | None = None,
    system_ros_setup: Path | None = None,
) -> list[Path]:
    repo_root = repo_root or _repo_root()
    if environ is None:
        environ = os.environ
    override = environ.get(_SETUP_SCRIPTS_ENV, "").strip()
    if override:
        return _parse_setup_script_list(override, repo_root, required=True)

    system_ros_setup = system_ros_setup or Path("/opt/ros/noetic/setup.bash")
    candidates = [
        system_ros_setup,
        repo_root.parent / "DiffExec" / "ros_ws" / "ros_utils" / "devel" / "setup.bash",
    ]
    resolved: list[Path] = []
    seen: set[str] = set()
    for path in candidates:
        key = str(path)
        if key in seen or not path.is_file():
            continue
        seen.add(key)
        resolved.append(path)
    return resolved


def _capture_sourced_environment(
    setup_scripts: Sequence[Path],
    *,
    base_env: Mapping[str, str] | None = None,
) -> dict[str, str]:
    if not setup_scripts:
        return {}

    source_lines = [f"source {shlex.quote(str(path))} >/dev/null 2>&1" for path in setup_scripts]
    command = "\n".join(
        [
            "set -e",
            *source_lines,
            "env -0",
        ]
    )
    result = subprocess.run(
        ["bash", "-lc", command],
        check=True,
        capture_output=True,
        env=dict(base_env or os.environ),
    )
    captured: dict[str, str] = {}
    for item in result.stdout.split(b"\0"):
        if not item or b"=" not in item:
            continue
        key, value = item.split(b"=", 1)
        captured[key.decode("utf-8", errors="surrogateescape")] = value.decode(
            "utf-8",
            errors="surrogateescape",
        )
    return captured


def _sync_sys_path_from_pythonpath(environ: Mapping[str, str]) -> None:
    pythonpath = environ.get("PYTHONPATH", "")
    if not pythonpath:
        return
    entries = [entry for entry in pythonpath.split(os.pathsep) if entry]
    if not entries:
        return

    existing = {entry for entry in sys.path if entry}
    repo_root = _repo_root()
    preferred_prefixes = {
        str(repo_root / "src"),
        str(repo_root),
    }
    venv_site_packages = {
        path
        for path in (
            sysconfig.get_paths().get("purelib"),
            sysconfig.get_paths().get("platlib"),
        )
        if path
    }

    front_entries: list[str] = []
    tail_entries: list[str] = []
    for entry in entries:
        if entry in existing:
            continue
        if entry in preferred_prefixes:
            front_entries.append(entry)
        else:
            tail_entries.append(entry)
        existing.add(entry)

    # Keep the current interpreter's site-packages ahead of ROS/system
    # dist-packages imported from sourced setup.bash files. This prevents ROS
    # environment bootstrap from shadowing venv-installed packages such as
    # protobuf with older system copies.
    insertion_index = 0
    for index, current in enumerate(sys.path):
        if current in preferred_prefixes:
            insertion_index = index + 1
    for entry in reversed(front_entries):
        sys.path.insert(insertion_index, entry)

    if not tail_entries:
        return

    first_site_package_index = min(
        (sys.path.index(path) for path in venv_site_packages if path in sys.path),
        default=-1,
    )
    if first_site_package_index >= 0:
        tail_insert_index = first_site_package_index + 1
        for offset, entry in enumerate(tail_entries):
            sys.path.insert(tail_insert_index + offset, entry)
    else:
        sys.path.extend(tail_entries)


def _bootstrap_app_environment(
    *,
    repo_root: Path | None = None,
    environ: MutableMapping[str, str] | None = None,
) -> list[Path]:
    environ = environ or os.environ
    if environ.get(_AUTO_SETUP_DONE_ENV) == "1":
        return _parse_setup_script_list(environ.get(_AUTO_SETUP_USED_ENV, ""), _repo_root())
    if environ.get(_AUTO_SETUP_DISABLED_ENV) == "1":
        return []

    repo_root = repo_root or _repo_root()
    setup_scripts = _resolve_setup_scripts(repo_root=repo_root, environ=environ)
    if not setup_scripts:
        return []

    captured = _capture_sourced_environment(setup_scripts, base_env=environ)
    environ.update(captured)
    _sync_sys_path_from_pythonpath(environ)
    environ[_AUTO_SETUP_DONE_ENV] = "1"
    environ[_AUTO_SETUP_USED_ENV] = os.pathsep.join(str(path) for path in setup_scripts)
    return setup_scripts


@click.command("app")
@click.option(
    "--host",
    default="127.0.0.1",
    show_default=True,
    help="Bind host",
)
@click.option(
    "--port",
    default=8088,
    type=int,
    show_default=True,
    help="Bind port",
)
@click.option("--reload", is_flag=True, help="Enable auto-reload (dev only)")
@click.option(
    "--workers",
    default=1,
    type=int,
    show_default=True,
    help="Worker processes",
)
@click.option(
    "--log-level",
    default="info",
    type=click.Choice(
        ["critical", "error", "warning", "info", "debug", "trace"],
        case_sensitive=False,
    ),
    show_default=True,
    help="Log level",
)
@click.option(
    "--hide-access-paths",
    multiple=True,
    default=("/console/push-messages",),
    show_default=True,
    help="Path substrings to hide from uvicorn access log (repeatable).",
)
def app_cmd(
    host: str,
    port: int,
    reload: bool,
    workers: int,
    log_level: str,
    hide_access_paths: tuple[str, ...],
) -> None:
    """Run CoPaw FastAPI app."""
    auto_setup_scripts = _bootstrap_app_environment()

    # Persist last used host/port for other terminals
    write_last_api(host, port)
    os.environ[LOG_LEVEL_ENV] = log_level

    # Signal reload mode to browser_control.py for Windows
    # compatibility: use sync Playwright + ThreadPool only when reload=True
    if reload:
        os.environ["COPAW_RELOAD_MODE"] = "1"
    else:
        os.environ.pop("COPAW_RELOAD_MODE", None)

    setup_logger(log_level)
    if auto_setup_scripts:
        logging.getLogger(__name__).info(
            "Auto-sourced startup environment: %s",
            ", ".join(str(path) for path in auto_setup_scripts),
        )
    if log_level in ("debug", "trace"):
        from .main import log_init_timings

        log_init_timings()

    paths = [p for p in hide_access_paths if p]
    if paths:
        logging.getLogger("uvicorn.access").addFilter(
            SuppressPathAccessLogFilter(paths),
        )

    uvicorn.run(
        "copaw.app._app:app",
        host=host,
        port=port,
        reload=reload,
        workers=workers,
        log_level=log_level,
    )
