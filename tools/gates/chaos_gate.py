#!/usr/bin/env python3
"""M5-T3 gate check: chaos matrix evidence.

Verifies:
  1. tools/reliability/chaos_runner.py report (docs/benchmarks/results/reliability/m5_t3_chaos.json):
     overall PASS, zero failures, 7/7 groups ok, 66/66 rows pass; every
     required fault row is present and passed (disk faults, clock skew,
     memctrl, kill -9 step sweep 1..14 + control, kill -9 storm 18 rounds,
     network partition, asymmetric delay data/ACK, memory pressure in-process
     and over pgwire); failover invariants hold (RPO 0, split-brain 0,
     RTO <= 30 s); kill -9 rows show 0 lost / 0 corrupt / verify ok.
  2. AOT test suite tests/test_chaos_faults.matrix (binary prints M5_T3_TESTS_OK).

Writes docs/benchmarks/results/reliability/m5_t3_gate.json and prints M5_T3_GATE_OK on
pass (exit 0) or M5_T3_GATE_FAIL (exit 1).

Usage: python tools/gates/chaos_gate.py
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

REQUIRED_ROWS = [
    "enospc_wal_pwrite", "eio_wal_pwrite", "eio_wal_fsync", "short_write_wal",
    "torn_write_wal", "enospc_disk_cap", "slow_fsync_put", "eio_manifest_create",
    "bitrot_wal_record1", "bitrot_wal_record3",
    "enospc_checkpoint_seg_page", "eio_checkpoint_seg_page", "eio_checkpoint_seg_fsync",
    "short_write_checkpoint_seg", "torn_page_checkpoint_seg",
    "eio_checkpoint_manifest_pwrite", "enospc_checkpoint_manifest",
    "torn_write_manifest_slot", "eio_checkpoint_manifest_fsync",
    "eio_checkpoint_dir_fsync", "eio_checkpoint2_seg", "enospc_checkpoint2_manifest",
    "bitrot_segment_page", "bitrot_manifest_newest_slot",
    "read_eio_segment_page", "bitrot_segment_read",
    "lease_skew", "memctrl_policy",
    "kill9_steps_control",
    "net_partition_failover", "net_asym_delay_data", "net_asym_delay_ack",
    "sql_work_mem_oom_inproc", "serve_work_mem_oom",
]
REQUIRED_ROWS += [f"kill9_step_{k}" for k in range(1, 15)]
REQUIRED_ROWS += [f"kill9_{s}_r{r}" for s in ("wal_storm", "checkpoint_storm", "compact_storm") for r in range(1, 7)]


def load_json(path: Path):
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", default=str(HARNESS / "m5_t3_chaos.json"))
    ap.add_argument("--test-exe", default="")
    ap.add_argument("--out", default=str(HARNESS / "m5_t3_gate.json"))
    args = ap.parse_args()

    checks = []
    details = {}

    # ------------------------------------------------------------------
    # 1. Chaos matrix report
    # ------------------------------------------------------------------
    rep = load_json(Path(args.report))
    if rep is None:
        checks.append({"name": "chaos_report", "pass": False, "detail": "m5_t3_chaos.json missing"})
    else:
        s = rep.get("summary", {})
        groups = rep.get("groups", {})
        failures = rep.get("failures", [])
        rows = {r["name"]: r for r in rep.get("matrix", [])}
        missing = [n for n in REQUIRED_ROWS if n not in rows]
        failed_required = [n for n in REQUIRED_ROWS if n in rows and not rows[n].get("pass")]

        kill9_steps = [rows[n]["observed"] for n in REQUIRED_ROWS if n.startswith("kill9_step_") and n in rows]
        kill9_storm = [rows[n]["observed"] for n in REQUIRED_ROWS if n.startswith("kill9_") and "_r" in n and n in rows]
        kill9_ok = all(
            int(o.get("lost", 1)) == 0 and int(o.get("corrupt", 1)) == 0 and bool(o.get("verify_ok"))
            for o in kill9_steps + kill9_storm
        ) and all(o.get("kill_while_running", False) for o in kill9_steps + kill9_storm)
        replay_max = max([int(o.get("replay_ms", 0)) for o in kill9_steps + kill9_storm] or [0])

        net = rows.get("net_partition_failover", {}).get("observed", {})
        net_ok = (
            int(net.get("rpo_lost", 1)) == 0 and int(net.get("split_brain_writes", 1)) == 0
            and bool(net.get("stale_refused")) and bool(net.get("fenced_refused"))
            and int(net.get("new_epoch", 0)) == 2 and 0 <= int(net.get("rto_ms", -1)) <= 30000
            and bool(net.get("verify_ok"))
        )
        asym = [rows.get(n, {}).get("observed", {}) for n in ("net_asym_delay_data", "net_asym_delay_ack")]
        asym_ok = all(int(a.get("added_min_ms", 0)) >= 60 and bool(a.get("checksum_equal")) for a in asym)

        oom = [rows.get(n, {}).get("observed", {}) for n in ("sql_work_mem_oom_inproc", "serve_work_mem_oom")]
        oom_ok = all(str(o.get("oom_code")) == "53200" and bool(o.get("rolled_back")) and bool(o.get("retry_ok")) for o in oom)

        bitrot_ok = all(
            bool(rows[n]["observed"].get("bitrot_caught"))
            for n in REQUIRED_ROWS if n.startswith("bitrot_") and "manifest" not in n and n in rows
        )
        manifest_row = rows.get("bitrot_manifest_newest_slot", {}).get("observed", {})
        manifest_ok = int(manifest_row.get("recovered_rows", -1)) == 5 and int(manifest_row.get("lost_acked", 1)) == 0

        ok = (
            rep.get("overall") == "PASS"
            and not failures
            and int(s.get("groups_total", 0)) == 7
            and int(s.get("groups_ok", 0)) == 7
            and all(bool(g.get("ok")) for g in groups.values())
            and int(s.get("rows_total", 0)) >= 66
            and int(s.get("rows_passed", 0)) == int(s.get("rows_total", 0))
            and int(s.get("disk_fault_rows", 0)) >= 26
            and int(s.get("disk_fault_passed", 0)) == int(s.get("disk_fault_rows", 0))
            and int(s.get("kill9_step_kills", 0)) >= 14
            and int(s.get("kill9_step_passed", 0)) == int(s.get("kill9_step_kills", 0))
            and int(s.get("kill9_storm_kills", 0)) >= 18
            and int(s.get("kill9_storm_passed", 0)) == int(s.get("kill9_storm_kills", 0))
            and int(s.get("kill9_total_real_kills", 0)) >= 32
            and int(s.get("network_rows", 0)) >= 3
            and int(s.get("network_passed", 0)) == int(s.get("network_rows", 0))
            and int(s.get("clock_skew_rows", 0)) >= 1
            and int(s.get("memory_rows", 0)) >= 3
            and not missing
            and not failed_required
            and kill9_ok
            and net_ok
            and asym_ok
            and oom_ok
            and bitrot_ok
            and manifest_ok
        )
        checks.append({
            "name": "chaos_report",
            "pass": ok,
            "detail": f"overall={rep.get('overall')} groups={s.get('groups_ok')}/{s.get('groups_total')} "
                      f"rows={s.get('rows_passed')}/{s.get('rows_total')} disk={s.get('disk_fault_passed')}/{s.get('disk_fault_rows')} "
                      f"kill9_steps={s.get('kill9_step_passed')}/{s.get('kill9_step_kills')} "
                      f"kill9_storm={s.get('kill9_storm_passed')}/{s.get('kill9_storm_kills')} "
                      f"network={s.get('network_passed')}/{s.get('network_rows')} "
                      f"missing={len(missing)} failed_required={len(failed_required)} "
                      f"kill9_ok={kill9_ok} replay_ms_max={replay_max} net_ok={net_ok} asym_ok={asym_ok} "
                      f"oom_ok={oom_ok} bitrot_ok={bitrot_ok} manifest_ok={manifest_ok} failures={len(failures)}",
        })
        details["chaos_report"] = {
            "generated_at_utc": rep.get("generated_at_utc"),
            "duration_s": rep.get("duration_s"),
            "summary": s,
            "missing_rows": missing,
            "failed_required_rows": failed_required,
            "kill9_replay_ms_max": replay_max,
            "network_partition": net,
            "asymmetric_delay": asym,
            "memory_pressure": oom,
            "failures": failures,
        }

    # ------------------------------------------------------------------
    # 2. AOT test suite
    # ------------------------------------------------------------------
    exe = Path(args.test_exe) if args.test_exe else None
    if exe is None:
        suf = ".exe" if sys.platform == "win32" else ""
        for cand in (ROOT / "build" / "ci" / f"test_chaos_faults{suf}", ROOT / "build" / f"test_chaos_faults{suf}", ROOT / "build" / "ci" / "test_chaos_faults.exe", ROOT / "build" / "test_chaos_faults.exe"):
            if cand.is_file():
                exe = cand
                break
    if exe is None or not exe.is_file():
        checks.append({"name": "aot_test_chaos_faults", "pass": False, "detail": "test_chaos_faults binary not found"})
    else:
        try:
            proc = subprocess.run([str(exe)], cwd=str(ROOT), capture_output=True, text=True, timeout=300)
            out = (proc.stdout or "") + "\n" + (proc.stderr or "")
            ok = proc.returncode == 0 and "M5_T3_TESTS_OK" in out and "assertion failed" not in out.lower()
            tail = " | ".join(out.strip().splitlines()[-2:]) if out.strip() else "no output"
            checks.append({
                "name": "aot_test_m5_t3",
                "pass": ok,
                "detail": f"rc={proc.returncode} exe={exe.name} output={tail[:160]}",
            })
            details["aot_test_m5_t3"] = {"exe": str(exe).replace("\\", "/"), "rc": proc.returncode, "output_tail": tail[:300]}
        except Exception as exc:  # noqa: BLE001
            checks.append({"name": "aot_test_m5_t3", "pass": False, "detail": f"run failed: {exc}"})

    overall = all(c["pass"] for c in checks)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    report = {
        "schema": "ysbase.m5_t3_gate/1",
        "gate": "M5-T3",
        "generated_at_utc": now,
        "criteria": [
            "Chaos matrix with a declared expected outcome per fault, all rows passing",
            "kill -9 at every commit/WAL/checkpoint/compact step boundary (real OS processes) with 0 lost acked rows",
            "kill -9 mid-operation storm rounds across WAL/checkpoint/compact workloads with recovery verification",
            "ENOSPC, EIO, short write, torn page, bit rot, read EIO, slow fsync, disk cap handled per expected outcome",
            "Network partition: witness fencing (57P03), promotion epoch 2, RPO 0, zero split-brain writes, RTO <= 30 s",
            "Asymmetric delay on data and ACK paths increases commit latency while preserving RPO 0",
            "Clock skew: witness lease uses monotonic time; expiry and stale epoch refused",
            "Memory pressure/OOM: memctrl policy, SQL work_mem 53200 with statement rollback and retry (in-process and pgwire)",
            "AOT test suite tests/test_chaos_faults.matrix passes",
        ],
        "overall": "PASS" if overall else "FAIL",
        "checks": checks,
        "details": details,
        "artifacts": {
            "chaos_report": str(Path(args.report)).replace("\\", "/"),
            "aot_test": "tests/test_chaos_faults.matrix",
        },
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for c in checks:
        print(f"[m5-t3-gate] {'PASS' if c['pass'] else 'FAIL'} {c['name']}: {c['detail']}")
    print(f"[m5-t3-gate] overall={report['overall']} -> {out}")
    print("M5_T3_GATE_OK" if overall else "M5_T3_GATE_FAIL")
    return 0 if overall else 1


if __name__ == "__main__":
    sys.exit(main())
