#!/usr/bin/env python3
"""YSBASE Capacity-Planning Calculator (M7-T5).

Matches src/ops/throttle.matrix capacity_estimate() formulas.
"""
from __future__ import annotations

import argparse
import json


def estimate(hot_rows: int, avg_row_bytes: int, cold_rows: int, write_qps: int, retention_days: int, replicas: int) -> dict:
    hot_raw_mb = (hot_rows * avg_row_bytes) / 1048576.0
    ram_mb = hot_raw_mb * 1.45 + 512.0
    cold_disk_mb = ((cold_rows * avg_row_bytes) / 1048576.0) * 0.35
    wal_day_mb = (write_qps * 160.0 * 86400.0) / 1048576.0
    node_disk_gb = ((hot_raw_mb + cold_disk_mb + wal_day_mb * 2.0) * 1.5) / 1024.0
    backup_gb = (node_disk_gb * 0.8 + (wal_day_mb * retention_days) / 1024.0) * 1.1
    return {
        "inputs": {
            "hot_rows": hot_rows,
            "avg_row_bytes": avg_row_bytes,
            "cold_rows": cold_rows,
            "write_qps": write_qps,
            "retention_days": retention_days,
            "replicas": replicas,
        },
        "estimate": {
            "ram_gb_per_node": round(ram_mb / 1024.0, 2),
            "disk_gb_per_node": round(node_disk_gb, 2),
            "cluster_disk_gb_total": round(node_disk_gb * replicas, 2),
            "wal_gb_per_day": round(wal_day_mb / 1024.0, 2),
            "backup_storage_gb": round(backup_gb, 2),
        },
        "note": "Model estimate (1.45x RAM index/MVCC overhead, ~3x deflate cold estimate, 160 B WAL/write, 1.5x compaction headroom).",
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hot-rows", type=int, required=True)
    ap.add_argument("--avg-row-bytes", type=int, default=256)
    ap.add_argument("--cold-rows", type=int, default=0)
    ap.add_argument("--write-qps", type=int, default=1000)
    ap.add_argument("--retention-days", type=int, default=30)
    ap.add_argument("--replicas", type=int, default=3)
    args = ap.parse_args()
    print(json.dumps(estimate(args.hot_rows, args.avg_row_bytes, args.cold_rows, args.write_qps, args.retention_days, args.replicas), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
