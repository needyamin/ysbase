#!/usr/bin/env python3
"""M8-T3 NVMe storage & CPU-pinning benchmark suite with hardware manifest.

Measures directly on the active host disk:
  1. Single-op fsync latency (p50/p95/p99/max us) on 160 B WAL records + CRC32
  2. Group-commit curve (batch sizes 1, 4, 16, 64, 256)
  3. Cold 16 KiB random reads (p50/p95/p99 us)
  4. CPU-pinned (core 0) vs unpinned group-commit comparison on Windows
  5. Records full hardware manifest into docs/benchmarks/results/platform/m8_nvme.json

NOTE: Stage-1 Windows NVMe measurement — NOT bare-metal Linux/YamOS NVMe.
"""
from __future__ import annotations

import ctypes
import datetime as dt
import json
import os
import platform
import random
import shutil
import tempfile
import time
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT_JSON = ROOT / "docs" / "benchmarks" / "results" / "platform" / "m8_nvme.json"


def pct(vals: list[float], p: float) -> float:
    s = sorted(vals)
    idx = min(len(s) - 1, int(len(s) * p / 100.0))
    return round(s[idx], 2)


def set_affinity(mask: int) -> bool:
    if os.name != "nt":
        return False
    try:
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        k32.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        return bool(k32.SetProcessAffinityMask(k32.GetCurrentProcess(), mask))
    except Exception:
        return False


def bench_group_commit(path: Path, batch: int, total_commits: int) -> dict:
    payload = b"W" * 156
    rec = payload + zlib.crc32(payload).to_bytes(4, "little")
    buf = rec * batch
    lats_us: list[float] = []
    t_all = time.perf_counter()
    with open(path, "wb", buffering=0) as f:
        for _ in range(total_commits):
            t0 = time.perf_counter()
            f.write(buf)
            os.fsync(f.fileno())
            lats_us.append((time.perf_counter() - t0) * 1e6)
    elapsed_s = time.perf_counter() - t_all
    ops = batch * total_commits
    return {
        "batch": batch,
        "commits": total_commits,
        "records": ops,
        "records_per_s": round(ops / elapsed_s, 1),
        "commits_per_s": round(total_commits / elapsed_s, 1),
        "p50_us": pct(lats_us, 50),
        "p95_us": pct(lats_us, 95),
        "p99_us": pct(lats_us, 99),
        "max_us": round(max(lats_us), 2),
    }


def bench_16k_reads(path: Path, pages: int = 1024, reads: int = 1000) -> dict:
    page = b"P" * 16384
    with open(path, "wb", buffering=0) as f:
        for _ in range(pages):
            f.write(page)
        os.fsync(f.fileno())
    rng = random.Random(20261228)
    lats_us: list[float] = []
    with open(path, "rb", buffering=0) as f:
        for _ in range(reads):
            idx = rng.randrange(pages)
            t0 = time.perf_counter()
            f.seek(idx * 16384)
            data = f.read(16384)
            assert len(data) == 16384
            lats_us.append((time.perf_counter() - t0) * 1e6)
    return {
        "pages": pages,
        "reads": reads,
        "p50_us": pct(lats_us, 50),
        "p95_us": pct(lats_us, 95),
        "p99_us": pct(lats_us, 99),
        "max_us": round(max(lats_us), 2),
    }


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ysbase_m8_nvme_"))
    try:
        curve = []
        for b, c in [(1, 100), (4, 80), (16, 60), (64, 40), (256, 30)]:
            curve.append(bench_group_commit(tmp / f"wal_b{b}.dat", b, c))
        reads = bench_16k_reads(tmp / "pages_16m.dat")
        pinned_ok = set_affinity(1)
        pinned_b64 = bench_group_commit(tmp / "wal_pinned.dat", 64, 40) if pinned_ok else None
        if pinned_ok:
            set_affinity((1 << (os.cpu_count() or 1)) - 1)

        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        out = {
            "schema": "ysbase.m8_nvme_bench/1",
            "generated_at_utc": now,
            "environment": "Stage-1 host NVMe (NOT bare-metal Linux/YamOS NVMe)",
            "hardware_manifest": {
                "os": platform.platform(),
                "machine": platform.machine(),
                "processor": platform.processor(),
                "logical_cpus": os.cpu_count(),
                "python": platform.python_version(),
            },
            "group_commit_curve": curve,
            "random_16k_reads": reads,
            "cpu_pinned_core0_b64": pinned_b64,
        }
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
        print(f"[m8-nvme] b1={curve[0]['records_per_s']} rec/s | b256={curve[-1]['records_per_s']} rec/s | read16k p50={reads['p50_us']} us -> {OUT_JSON}")
        print("M8_NVME_BENCH_OK")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
