# -*- coding: utf-8 -*-
"""Setup and initialization utilities for agent configuration.

This module handles copying markdown configuration files to
the working directory.
"""
import logging
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)


def copy_md_files(
    language: str,
    skip_existing: bool = False,
) -> list[str]:
    """Copy md files from agents/md_files to working directory.

    Copies drone/<lang> → ~/.copaw/drone-<lang>/,
    general/<lang> → ~/.copaw/general-<lang>/, and
    coding/<lang> → ~/.copaw/coding-<lang>/.

    Args:
        language: Language code (e.g. 'en', 'zh')
        skip_existing: If True, skip files that already exist in target dir.

    Returns:
        List of copied file relative paths (e.g. "drone-zh/AGENTS.md").
    """
    from ...constant import WORKING_DIR

    md_files_root = Path(__file__).parent.parent / "md_files"
    copied_files: list[str] = []

    for mode in ("drone", "general", "coding"):
        src_dir = md_files_root / language / mode
        if not src_dir.exists():
            logger.warning("MD files not found for lang=%s mode=%s, falling back to 'en'", language, mode)
            src_dir = md_files_root / "en" / mode
        if not src_dir.exists():
            logger.error("MD files dir not found for mode=%s lang=%s", mode, language)
            continue

        target_dir = WORKING_DIR / f"{mode}-{language}"
        target_dir.mkdir(parents=True, exist_ok=True)

        for md_file in src_dir.glob("*.md"):
            target_file = target_dir / md_file.name
            if skip_existing and target_file.exists():
                logger.debug("Skipped existing md file: %s/%s", target_dir.name, md_file.name)
                continue
            try:
                shutil.copy2(md_file, target_file)
                rel = f"{target_dir.name}/{md_file.name}"
                copied_files.append(rel)
            except Exception as e:
                logger.error("Failed to copy md file '%s': %s", md_file.name, e)

    return copied_files
