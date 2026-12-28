#!/usr/bin/env python3
"""Run YSBASE Phase 1 50M-op soak and monitor external RSS (WorkingSetSize)."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
BIN = ROOT / "build" / "soak_50m_ops.exe"


class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
        ("PrivateUsage", ctypes.c_size_t),
    ]


psapi = ctypes.WinDLL("psapi", use_last_error=True)
psapi.GetProcessMemoryInfo.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX),
    wintypes.DWORD,
]
psapi.GetProcessMemoryInfo.restype = wintypes.BOOL


def query_mem(handle: int) -> tuple[int, int, int] | None:
    pmc = PROCESS_MEMORY_COUNTERS_EX()
    pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS_EX)
    if psapi.GetProcessMemoryInfo(wintypes.HANDLE(handle), ctypes.byref(pmc), pmc.cb):
        return int(pmc.WorkingSetSize), int(pmc.PrivateUsage), int(pmc.PeakWorkingSetSize)
    return None


def mib(b: int) -> float:
    return b / (1024.0 * 1024.0)


def main() -> int:
    if not BIN.is_file():
        print(f"ERROR: binary not found: {BIN}")
        return 1

    samples: list[tuple[float, int, int, int]] = []
    t0 = time.monotonic()
    proc = subprocess.Popen(
        [str(BIN)],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    handle = int(proc._handle)  # Windows process HANDLE created by Popen

    while proc.poll() is None:
        m = query_mem(handle)
        if m is not None and m[0] > 0:
            samples.append((time.monotonic() - t0, m[0], m[1], m[2]))
        time.sleep(0.2)

    stdout, stderr = proc.communicate()
    print(stdout, end="")
    if stderr:
        print("STDERR:", stderr, file=sys.stderr)

    print("=== EXTERNAL RSS AUDIT ===")
    if len(samples) < 2:
        print(f"samples={len(samples)} (too few for steady-state drift)")
        return 1 if proc.returncode != 0 else 0

    idx_20 = max(1, int(len(samples) * 0.2))
    rss_start = samples[0][1]
    rss_20 = samples[idx_20][1]
    rss_end = samples[-1][1]
    priv_20 = samples[idx_20][2]
    priv_end = samples[-1][2]
    peak_rss = max(s[3] for s in samples)
    rss_drift_mib = mib(rss_end - rss_20)
    priv_drift_mib = mib(priv_end - priv_20)

    print(
        f"samples={len(samples)} duration_s={samples[-1][0]:.2f} "
        f"rss_init={mib(rss_start):.2f}MiB rss_20pct={mib(rss_20):.2f}MiB "
        f"rss_end={mib(rss_end):.2f}MiB peak_rss={mib(peak_rss):.2f}MiB"
    )
    print(
        f"steady_state_drift: rss_drift={rss_drift_mib:+.2f}MiB "
        f"private_drift={priv_drift_mib:+.2f}MiB (limit < +5.00MiB)"
    )

    ok_exit = proc.returncode == 0 and "SOAK_50M_GATE: PASS" in stdout
    ok_rss = rss_drift_mib < 5.0 and priv_drift_mib < 5.0
    if ok_exit and ok_rss:
        print("EXTERNAL_RSS_GATE: PASS")
        return 0
    print(f"EXTERNAL_RSS_GATE: FAIL (ok_exit={ok_exit}, ok_rss={ok_rss})")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
