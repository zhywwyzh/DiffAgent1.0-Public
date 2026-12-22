#!/usr/bin/env python3
"""Collect the transitive ELF dependencies of the install tree, without headers/toolchains."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


def collect(root):
    root = root.resolve()
    dest = root / "lib/runtime"
    libraries = {}
    for p in root.rglob("*"):
        if not p.is_file() or dest in p.parents:
            continue
        with p.open("rb") as f:
            if f.read(4) != b"\x7fELF":
                continue
        result = subprocess.run(["ldd", str(p)], text=True, capture_output=True)
        if result.returncode:
            raise RuntimeError(f"ldd failed for {p}: {result.stderr}")
        if "not found" in result.stdout:
            raise RuntimeError(f"Unresolved ELF dependency: {p}\n{result.stdout}")
        for name in re.findall(r"(?:=>\s+)?(/[^\s]+)", result.stdout):
            source = Path(name)
            if root not in source.resolve().parents:
                libraries[source.name] = source
    dest.mkdir(parents=True, exist_ok=True)
    for name, source in libraries.items():
        shutil.copyfile(source, dest / name)
    (root / "runtime-libraries.json").write_text(json.dumps({k: str(v) for k, v in sorted(libraries.items())}, indent=2) + "\n")
    shutil.rmtree(root / "include", ignore_errors=True)
    for static_library in root.rglob("*.a"):
        static_library.unlink()
    # Legacy planner packages compile with -g. Keep debug symbols in dev builds,
    # but omit them from the independently built runtime install tree.
    for binary in root.rglob("*"):
        if not binary.is_file() or binary.is_symlink():
            continue
        with binary.open("rb") as stream:
            is_elf = stream.read(4) == b"\x7fELF"
        if is_elf:
            subprocess.run(["strip", "--strip-unneeded", str(binary)], check=True)
    print(f"Collected {len(libraries)} runtime libraries")


if __name__ == "__main__":
    collect(Path(sys.argv[1]))
