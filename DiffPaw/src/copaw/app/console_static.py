import os
from pathlib import Path

CONSOLE_STATIC_ENV = "COPAW_CONSOLE_STATIC_DIR"


def resolve_console_static_dir(
    cwd: Path | None = None,
    module_file: Path | None = None,
) -> str:
    env_dir = os.environ.get(CONSOLE_STATIC_ENV)
    if env_dir:
        return env_dir

    cwd = (cwd or Path.cwd()).resolve()
    module_file = (module_file or Path(__file__)).resolve()
    pkg_dir = module_file.parent.parent

    for candidate in _iter_console_candidates(cwd, pkg_dir):
        if candidate.is_dir() and (candidate / "index.html").exists():
            return str(candidate)

    if cwd.name == "console":
        return str(cwd / "dist")
    return str(cwd / "console" / "dist")


def _iter_console_candidates(cwd: Path, pkg_dir: Path):
    seen: set[Path] = set()

    # Packaged static assets live in src/copaw/console/.
    packaged_dir = pkg_dir / "console"
    seen.add(packaged_dir)
    yield packaged_dir

    for root in [cwd, *cwd.parents, pkg_dir, *pkg_dir.parents]:
        if root.name == "console":
            dist_dir = root / "dist"
            if dist_dir not in seen:
                seen.add(dist_dir)
                yield dist_dir

        for candidate in (root / "console" / "dist", root / "console_dist"):
            if candidate in seen:
                continue
            seen.add(candidate)
            yield candidate
