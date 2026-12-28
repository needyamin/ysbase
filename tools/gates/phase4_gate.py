#!/usr/bin/env python3
"""Phase 4 verification gate: Multi-Raft, auto-sharding, distributed ACID,
distributed SQL coordinator, gossip/gateway, 9-node/3-AZ chaos + Elle Serializable."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPID3R = Path(r"C:\Users\needyamin\OneDrive\Desktop\spid3r\target\release\spid3r.exe")
if not SPID3R.exists():
    found = shutil.which("spid3r")
    if found:
        SPID3R = Path(found)
YSBASED = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")


def run(cmd: list[str], label: str, timeout: int = 300) -> None:
    print(f"\n=== [{label}] {' '.join(cmd)} ===", flush=True)
    r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)
    if r.stdout:
        print(r.stdout.rstrip(), flush=True)
    if r.stderr:
        print(r.stderr.rstrip(), file=sys.stderr, flush=True)
    if r.returncode != 0:
        raise RuntimeError(f"Step failed ({label}) rc={r.returncode}")


def main() -> int:
    if not SPID3R.exists():
        raise RuntimeError(f"Spid3r compiler not found at {SPID3R}")
    build_tmp = Path(tempfile.mkdtemp(prefix="ysbase_p4_aot_"))
    try:
        exe = build_tmp / ("test_phase4_distributed" + (".exe" if os.name == "nt" else ""))
        run([str(SPID3R), "build", "tests/test_phase4_distributed.matrix", "-o", str(exe), "--release"], "build test_phase4_distributed")
        run([str(exe)], "run test_phase4_distributed", timeout=180)
    finally:
        shutil.rmtree(build_tmp, ignore_errors=True)

    run([sys.executable, "-B", "tools/check_platform_boundary.py"], "check_platform_boundary")
    run([sys.executable, "-B", "tools/static_gate.py"], "static_gate")
    print("\nPHASE4_GATE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
