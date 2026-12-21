# -*- coding: utf-8 -*-
import importlib.machinery
import logging
import os
from pathlib import Path
import sys
import sysconfig
import time
import types

from .utils.logging import setup_logger

# Fallback before we can safely read canonical constant definitions.
LOG_LEVEL_ENV = "COPAW_LOG_LEVEL"


def _prefer_current_env_site_packages() -> None:
    """Keep the active env's site-packages ahead of system dist-packages.

    Users sometimes export system package paths such as
    ``/usr/lib/python3/dist-packages`` before starting CoPaw, or source ROS
    setup files that inject ``dist-packages`` entries early. That can cause old
    system packages (for example protobuf) to shadow the newer versions inside
    the active uv/venv environment.
    """

    env_site_packages: list[str] = []
    for path in (
        sysconfig.get_paths().get("purelib"),
        sysconfig.get_paths().get("platlib"),
    ):
        if path and path in sys.path and path not in env_site_packages:
            env_site_packages.append(path)
    if not env_site_packages:
        return

    dist_packages = [
        path
        for path in sys.path
        if "dist-packages" in path and path not in env_site_packages
    ]
    if not dist_packages:
        return

    env_site_package_set = set(env_site_packages)
    dist_package_set = set(dist_packages)
    reordered: list[str] = []
    inserted_env_site_packages = False

    for entry in sys.path:
        if entry in env_site_package_set:
            continue
        if entry in dist_package_set:
            if not inserted_env_site_packages:
                reordered.extend(env_site_packages)
                inserted_env_site_packages = True
            continue
        reordered.append(entry)

    if not inserted_env_site_packages:
        reordered.extend(env_site_packages)
    reordered.extend(dist_packages)
    sys.path[:] = reordered


def _prefer_a2a_sdk_namespace() -> None:
    """Avoid the unrelated ``a2a`` package shadowing ``a2a-sdk``.

    Some environments accidentally contain both distributions:
    - ``a2a``: an unrelated scrapy-based package
    - ``a2a-sdk``: the Agent2Agent SDK expected by agentscope-runtime

    Both install into the same ``a2a`` namespace. If the wrong ``__init__.py``
    wins, importing ``a2a.types`` crashes during CLI startup. When that mixed
    install is detected, pre-seed a minimal package module that lets Python
    resolve submodules from the shared namespace directory without executing the
    unrelated ``a2a/__init__.py``.
    """

    if "a2a" in sys.modules:
        return

    package_dirs: list[str] = []
    has_wrong_a2a = False
    has_a2a_sdk = False

    for entry in sys.path:
        if not entry:
            continue
        base = Path(entry)
        if not base.is_dir():
            continue

        if any(base.glob("a2a-*.dist-info")):
            has_wrong_a2a = True
        if any(base.glob("a2a_sdk-*.dist-info")):
            has_a2a_sdk = True

        package_dir = base / "a2a"
        if package_dir.is_dir():
            package_dirs.append(str(package_dir))

    if not (has_wrong_a2a and has_a2a_sdk and package_dirs):
        return

    spec = importlib.machinery.ModuleSpec("a2a", loader=None, is_package=True)
    spec.submodule_search_locations = package_dirs

    module = types.ModuleType("a2a")
    module.__package__ = "a2a"
    module.__path__ = package_dirs
    module.__file__ = str(Path(package_dirs[0]) / "__init__.py")
    module.__spec__ = spec
    sys.modules["a2a"] = module

    logging.getLogger(__name__).warning(
        "copaw: detected conflicting a2a/a2a-sdk installs; "
        "preferring the a2a-sdk namespace shim",
    )

_bootstrap_err: Exception | None = None
try:
    # Load persisted env vars before importing modules that read env-backed
    # constants at import time (e.g., WORKING_DIR).
    from .envs import load_envs_into_environ

    load_envs_into_environ()
except Exception as exc:
    # Best effort: package import should not fail if env bootstrap fails.
    _bootstrap_err = exc

_t0 = time.perf_counter()
setup_logger(os.environ.get(LOG_LEVEL_ENV, "info"))
_prefer_current_env_site_packages()
_prefer_a2a_sdk_namespace()
if _bootstrap_err is not None:
    logging.getLogger(__name__).warning(
        "copaw: failed to load persisted envs on init: %s",
        _bootstrap_err,
    )
logging.getLogger(__name__).debug(
    "%.3fs package init",
    time.perf_counter() - _t0,
)
