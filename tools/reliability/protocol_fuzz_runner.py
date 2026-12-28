#!/usr/bin/env python3
"""Phase 7 6-target fuzz runner (supports --iterations N and --duration-s 86400)."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
FUZZ_BIN = ROOT / "build" / "test_protocol_fuzz.exe"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--iterations", type=int, default=5000, help="Iterations per round per target")
    ap.add_argument("--duration-s", type=int, default=0, help="Wall-clock seconds (use 86400 for 24h gate)")
    args = ap.parse_args()

    if not FUZZ_BIN.is_file():
        raise FileNotFoundError(f"missing {FUZZ_BIN}; build tests/test_protocol_fuzz.matrix first")

    res = subprocess.run(
        [str(FUZZ_BIN), str(args.iterations), str(args.duration_s)],
        cwd=str(ROOT),
        text=True,
        capture_output=True,
    )
    print(res.stdout.strip())
    if res.stderr.strip():
        print(res.stderr.strip())
    return res.returncode


if __name__ == "__main__":
    raise SystemExit(main())
