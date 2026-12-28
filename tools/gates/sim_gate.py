#!/usr/bin/env python3
"""M5-T1 gate check: deterministic simulation harness evidence.

Verifies:
  1. tools/reliability/sim_runner.py report (docs/benchmarks/results/reliability/m5_t1_sim.json):
     overall PASS, all 6 groups ok, zero failures, and non-trivial coverage:
       - crash-point sweep: every disk op x {power, kill} x 2 workloads, all pass
       - fault matrix: all fault kinds pass with the expected outcome
       - seeded txn scheduler: conservation + crash abort + determinism
       - replication failover: zero split-brain writes, RPO 0, rebuild
       - trace replay: archived trace + snapshot digests reproduce
  2. AOT test suite tests/test_sim_deterministic.matrix (binary run prints M5_T1_TESTS_OK).

Writes docs/benchmarks/results/reliability/m5_t1_gate.json and prints M5_T1_GATE_OK on
pass (exit 0) or M5_T1_GATE_FAIL (exit 1).

Usage: python tools/gates/sim_gate.py
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
HARNESS = ROOT / "docs" / "benchmarks" / "results" / "reliability"


def load_json(path: Path):
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim-report", default=str(HARNESS / "m5_t1_sim.json"))
    ap.add_argument("--test-exe", default="")
    ap.add_argument("--out", default=str(HARNESS / "m5_t1_gate.json"))
    args = ap.parse_args()

    checks = []
    details = {}

    # 1. Simulator evidence report
    rep = load_json(Path(args.sim_report))
    if rep is None:
        checks.append({"name": "sim_report", "pass": False, "detail": "m5_t1_sim.json missing"})
    else:
        summary = rep.get("summary", {})
        groups = rep.get("groups", {})
        failures = rep.get("failures", [])
        g_total = int(summary.get("groups_total", 0))
        g_ok = int(summary.get("groups_ok", 0))
        crash_runs = int(summary.get("crash_sweep_runs", 0))
        crash_pass = int(summary.get("crash_sweep_passed", 0))
        fault_total = int(summary.get("fault_cases_total", 0))
        fault_pass = int(summary.get("fault_cases_passed", 0))
        txn_total = int(summary.get("txn_cases_total", 0))
        txn_pass = int(summary.get("txn_cases_passed", 0))
        repl_total = int(summary.get("repl_cases_total", 0))
        repl_pass = int(summary.get("repl_cases_passed", 0))
        replay_total = int(summary.get("replay_checks_total", 0))
        replay_pass = int(summary.get("replay_checks_passed", 0))
        det_checks = int(summary.get("determinism_duplicate_checks", 0))
        # Every disk op of every sweep workload x {power, kill} must be covered.
        # (The checkpoint workload dropped from 72 to 71 trace ops after the
        # M5-T3 WAL-retention fix stopped deleting a non-existent wal_0 file,
        # so the expected run count is derived from the report itself.)
        sweep_workloads = groups.get("crash_sweep", {}).get("workloads", {})
        expected_sweep_runs = sum(int(w.get("baseline_ops", 0)) * len(w.get("modes", [])) for w in sweep_workloads.values())
        sweep_covers_all_ops = expected_sweep_runs >= 194 and crash_runs == expected_sweep_runs
        ok = (
            rep.get("overall") == "PASS"
            and not failures
            and g_total == 6
            and g_ok == 6
            and all(bool(g.get("ok")) for g in groups.values())
            and sweep_covers_all_ops
            and crash_pass == crash_runs
            and fault_total >= 16
            and fault_pass == fault_total
            and txn_total >= 12
            and txn_pass == txn_total
            and repl_total >= 5
            and repl_pass == repl_total
            and replay_total >= 8
            and replay_pass == replay_total
            and det_checks >= 17
        )
        checks.append({
            "name": "sim_report",
            "pass": ok,
            "detail": f"overall={rep.get('overall')} groups={g_ok}/{g_total} "
                      f"crash_sweep={crash_pass}/{crash_runs} (expected={expected_sweep_runs}) faults={fault_pass}/{fault_total} "
                      f"txn={txn_pass}/{txn_total} repl={repl_pass}/{repl_total} "
                      f"replay={replay_pass}/{replay_total} determinism_checks={det_checks} "
                      f"failures={len(failures)}",
        })
        details["sim_report"] = {
            "generated_at_utc": rep.get("generated_at_utc"),
            "duration_s": rep.get("duration_s"),
            "summary": summary,
            "baseline_trace": groups.get("baseline_trace"),
            "failures": failures,
        }

    # 2. AOT test suite
    exe = Path(args.test_exe) if args.test_exe else None
    if exe is None:
        for cand in (ROOT / "build" / "ci" / "test_sim_deterministic.exe", ROOT / "build" / "test_sim_deterministic.exe"):
            if cand.is_file():
                exe = cand
                break
    if exe is None or not exe.is_file():
        checks.append({"name": "aot_test_m5_t1", "pass": False, "detail": "test_m5_t1 binary not found"})
    else:
        try:
            proc = subprocess.run([str(exe)], cwd=str(ROOT), capture_output=True, text=True, timeout=300)
            out = (proc.stdout or "") + "\n" + (proc.stderr or "")
            ok = proc.returncode == 0 and "M5_T1_TESTS_OK" in out and "assertion failed" not in out.lower()
            tail = " | ".join(out.strip().splitlines()[-2:]) if out.strip() else "no output"
            checks.append({
                "name": "aot_test_m5_t1",
                "pass": ok,
                "detail": f"rc={proc.returncode} exe={exe.name} output={tail[:160]}",
            })
            details["aot_test_m5_t1"] = {"exe": str(exe).replace("\\", "/"), "rc": proc.returncode, "output_tail": tail[:300]}
        except Exception as exc:  # noqa: BLE001
            checks.append({"name": "aot_test_m5_t1", "pass": False, "detail": f"run failed: {exc}"})

    overall = all(c["pass"] for c in checks)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    report = {
        "schema": "ysbase.m5_t1_gate/1",
        "gate": "M5-T1",
        "generated_at_utc": now,
        "criteria": [
            "Deterministic simulation harness: virtual clock, virtual disk with programmable faults, seeded scheduler, replayable failure traces",
            "Crash-point sweep over every disk op in power-loss and kill modes passes with 0 lost/corrupt acked rows",
            "Fault matrix passes with the expected outcome per fault kind",
            "Seeded 2PC bank workload conserves balance under RC/RR with crash aborts and is digest-deterministic",
            "Replication failover: zero split-brain writes, fencing holds, RPO 0 on promoted standby, rebuild parity",
            "Archived trace and snapshot digests reproduce on replay",
            "AOT test suite tests/test_sim_deterministic.matrix passes",
        ],
        "overall": "PASS" if overall else "FAIL",
        "checks": checks,
        "details": details,
        "artifacts": {
            "sim_report": str(Path(args.sim_report)).replace("\\", "/"),
            "crash_sweep": "docs/benchmarks/results/reliability/m5_t1_crash_sweep.jsonl",
            "traces": "docs/benchmarks/results/reliability/traces/",
            "aot_test": "tests/test_sim_deterministic.matrix",
        },
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for c in checks:
        print(f"[m5-t1-gate] {'PASS' if c['pass'] else 'FAIL'} {c['name']}: {c['detail']}")
    print(f"[m5-t1-gate] overall={report['overall']} -> {out}")
    print("M5_T1_GATE_OK" if overall else "M5_T1_GATE_FAIL")
    return 0 if overall else 1


if __name__ == "__main__":
    sys.exit(main())
