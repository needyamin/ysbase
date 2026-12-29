#!/usr/bin/env python3
"""Cross-platform Spid3r toolchain and YSBASE binary path discovery helpers."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXE_SUFFIX = ".exe" if os.name == "nt" else ""


def bin_path(directory: Path, stem: str) -> Path:
    """Return path to a built binary inside `directory`, checking OS suffix."""
    p = directory / f"{stem}{EXE_SUFFIX}"
    if p.is_file():
        return p
    alt = directory / f"{stem}.exe"
    if alt.is_file():
        return alt
    return p


def ysbased_path() -> Path:
    return bin_path(ROOT / "build", "ysbased")


def find_spid3r(explicit: str | None = None) -> Path:
    """Locate the Spid3r compiler binary across CI runners and dev hosts."""
    cands: list[Path] = []
    if explicit:
        cands.append(Path(explicit))
    env = os.environ.get("SPID3R_BIN", "").strip()
    if env:
        cands.append(Path(env))
    which = shutil.which("spid3r")
    if which:
        cands.append(Path(which))
    cands.extend([
        ROOT / "spid3r-bin" / f"spid3r{EXE_SUFFIX}",
        ROOT / "spid3r-src" / "target" / "release" / f"spid3r{EXE_SUFFIX}",
        ROOT.parent / "spid3r" / "target" / "release" / f"spid3r{EXE_SUFFIX}",
        ROOT.parent / "spid3r" / "target" / "debug" / f"spid3r{EXE_SUFFIX}",
    ])
    for c in cands:
        if c.is_file():
            return c
    raise FileNotFoundError(
        "spid3r binary not found; set SPID3R_BIN, add spid3r to PATH, or pass --spid3r"
    )
