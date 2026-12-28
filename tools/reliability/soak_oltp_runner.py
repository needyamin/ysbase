#!/usr/bin/env python3
"""Phase 7 OLTP soak runner with external RSS tracking (supports --duration-s 86400)."""

from __future__ import annotations

import argparse
import ctypes
import ctypes.wintypes
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
SOAK_BIN = ROOT / "build" / "soak_oltp.exe"


def get_rss_mib(pid: int) -> float:
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", f"(Get-Process -Id {pid} -ErrorAction SilentlyContinue).WorkingSet64"],
            text=True,
            timeout=5,
        ).strip()
        if out:
            return int(out) / (1024.0 * 1024.0)
    except Exception:
        pass
    return 0.0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration-s", type=int, default=15, help="Soak duration seconds (86400 for 24h gate)")
    args = ap.parse_args()

    shutil.rmtree(ROOT / "bench_tmp" / "p7_soak", ignore_errors=True)

    proc = subprocess.Popen(
        [str(SOAK_BIN), str(args.duration_s)],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    samples = []
    while proc.poll() is None:
        m = get_rss_mib(proc.pid)
        if m > 0:
            samples.append(m)
        time.sleep(1.0)
    out = proc.stdout.read() if proc.stdout else ""
    print(out.strip())
    if samples:
        print(f"RSS_MIB start={samples[0]:.2f} end={samples[-1]:.2f} peak={max(samples):.2f} drift={samples[-1]-samples[0]:+.2f}")
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
