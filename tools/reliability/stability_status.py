#!/usr/bin/env python3
"""Print a unified, honest status summary of all 9 M5 items from gate JSONs."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
HARNESS = ROOT / "docs" / "benchmarks" / "results" / "reliability"

ITEMS = [
    ("m5-t1", "Deterministic simulation harness", "m5_t1_gate.json", ("PASS", "OK")),
    ("m5-t2", "Jepsen/Elle linearizability & RC/RR", "m5_t2_gate.json", ("PASS", "OK")),
    ("m5-t3", "Chaos matrix (disk, kill -9, net, skew, OOM)", "m5_t3_gate.json", ("PASS", "OK")),
    ("m5-t4", "Soak ladder (24h -> 72h -> 7d -> 30d @ 2x)", "m5_t4_gate.json", ("PASS", "OK")),
    ("m5-t5", "Continuous fuzzing (6 targets, >= 24h)", "m5_t5_gate.json", ("PASS", "OK")),
    ("m5-t6", "Format versioning & prior-release upgrade", "m5_t6_gate.json", ("PASS", "OK")),
    ("m5-t7", "Backup/restore/PITR Game Day drill", "m5_t7_gate.json", ("PASS", "OK")),
    ("M5-G1", "30-day soak gate (derived from m5-t4 30d rung)", "m5_t4_gate.json", ("PASS", "OK")),
    ("M5-G2", "Jepsen/Elle 100% + failover RPO 0 / RTO", "m5_g2_gate.json", ("PASS", "OK")),
]


def main() -> int:
    done = 0
    pending = 0
    failed = 0
    print("M5 — Stability, Durability & Chaos Proof Status")
    print("-" * 74)
    for item_id, desc, fname, ok_vals in ITEMS:
        fp = HARNESS / fname
        if not fp.is_file():
            state = "MISSING"
            failed += 1
        else:
            obj = json.loads(fp.read_text(encoding="utf-8"))
            raw = str(obj.get("verdict") or obj.get("overall") or "UNKNOWN").upper()
            if item_id == "M5-G1":
                rung = (obj.get("rungs") or {}).get("30d") or {}
                if not rung.get("present"):
                    state = "PENDING_WALL_CLOCK (30d rung not yet run)"
                    pending += 1
                elif rung.get("verdict") in ok_vals:
                    state = "DONE"
                    done += 1
                else:
                    state = f"FAIL ({rung.get('verdict')})"
                    failed += 1
            elif raw in ok_vals:
                state = "DONE"
                done += 1
            elif raw == "PENDING":
                state = "PENDING_WALL_CLOCK"
                pending += 1
            else:
                state = f"FAIL ({raw})"
                failed += 1
        print(f"  {item_id:<6} [{state:<42}] {desc}")
    print("-" * 74)
    print(f"Summary: {done} DONE | {pending} PENDING_WALL_CLOCK | {failed} FAILED/MISSING")
    if failed > 0:
        return 2
    return 0 if pending == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
