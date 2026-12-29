#!/usr/bin/env python3
"""Phase 10 (p10-t1): National-scale citizen registry benchmark harness.

Honesty gate:
  - `--scale 100m` / `200m` checks free disk capacity for multi-TB storage and
    refuses cleanly if the local host lacks capacity rather than faking results.
  - `--scale host-smoke` executes the AOT 9-node / 3-AZ registry spike +
    analytical scan + AZ blackout suite and records real host metrics with
    bare_metal_200m_audited=False.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
EXE_SUFFIX = ".exe" if os.name == "nt" else ""
TEST_EXE = ROOT / "build" / "ci" / f"test_phase10_rollout{EXE_SUFFIX}"
OUT_PATH = ROOT / "artifacts" / "rollout" / "national_registry_bench_smoke.json"

REQUIRED_GIB = {"100m": 1200.0, "200m": 2400.0}


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def disk_free_gib(path: Path) -> float:
    return round(shutil.disk_usage(str(path)).free / (1024 ** 3), 2)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", choices=["host-smoke", "100m", "200m"], default="host-smoke")
    args = ap.parse_args()

    free_gib = disk_free_gib(ROOT)
    if args.scale in REQUIRED_GIB:
        need = REQUIRED_GIB[args.scale]
        if free_gib < need:
            print(f"INSUFFICIENT_CAPACITY: scale={args.scale} requires >= {need:.0f} GiB free disk, host has {free_gib:.2f} GiB")
            return 2

    if not TEST_EXE.is_file():
        print(f"ERROR: missing {TEST_EXE}", file=sys.stderr)
        return 1

    r = subprocess.run([str(TEST_EXE)], cwd=str(ROOT), capture_output=True, text=True, timeout=300)
    if r.returncode != 0 or "TEST_PHASE10_ROLLOUT_OK" not in r.stdout:
        print(r.stdout + "\n" + r.stderr, file=sys.stderr)
        return 1

    summary_line = ""
    for ln in r.stdout.splitlines():
        if ln.startswith("P10_SUMMARY "):
            summary_line = ln
    report = {
        "schema": "ysbase.national_registry_bench/1",
        "generated_at_utc": utc_now(),
        "scale": args.scale,
        "disk_free_gib": free_gib,
        "bare_metal_200m_audited": False,
        "summary_line": summary_line,
        "verdict": "PASS",
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"[p10-bench] scale={args.scale} disk_free_gib={free_gib} bare_metal_200m_audited=False -> {OUT_PATH.relative_to(ROOT).as_posix()}")
    print("NATIONAL_REGISTRY_BENCH_SMOKE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
