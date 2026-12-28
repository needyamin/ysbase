#!/usr/bin/env python3
"""M5-T1 deterministic simulation harness evidence runner.

Builds tools/reliability/sim_worker.matrix (Spid3r AOT) and drives the deterministic
simulation harness (src/platform/sim.matrix + src/sim/*.matrix):

  * storage engine crash sweep: crash before every disk-op of the workload,
    in both "power" (durable data only) and "kill" (page cache survives) modes
  * programmable fault matrix: EIO (write/fsync/truncate/read), ENOSPC (op and
    capacity), short write, torn write, bit rot, slow fsync
  * seeded-scheduler 2PC transaction workloads (RC/RR, conflict aborts, crash
    with in-flight transactions rolled back, injected prepare failure)
  * replication/failover drill on two virtual disks (sync shipping, partition,
    fencing, promotion at epoch 2, rebuild as standby, RPO 0, zero split-brain)
  * determinism (same spec run twice -> identical digest/result) and replay
    (re-run from archived trace digest + snapshot digest reproduces them)

Writes docs/benchmarks/results/reliability/m5_t1_sim.json and archives selected
failure traces under docs/benchmarks/results/reliability/traces/.

Usage: python tools/reliability/sim_runner.py [--quick] [--out ...]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
RUNNER_SRC = ROOT / "tools" / "reliability" / "sim_worker.matrix"
RUNNER_EXE = ROOT / "build" / "sim_worker.exe"
OUT_DIR = ROOT / "docs" / "benchmarks" / "results" / "reliability"
TRACE_DIR = OUT_DIR / "traces"


def find_spid3r() -> Path:
    exe = "spid3r.exe" if os.name == "nt" else "spid3r"
    cands = []
    env = os.environ.get("SPID3R_BIN", "").strip()
    if env:
        cands.append(Path(env))
    cands.extend([
        ROOT.parent / "spid3r" / "target" / "release" / exe,
        ROOT / "spid3r-src" / "target" / "release" / exe,
        ROOT / "spid3r" / "target" / "release" / exe,
    ])
    which = shutil.which("spid3r")
    if which:
        cands.append(Path(which))
    for c in cands:
        if c.is_file():
            return c
    raise FileNotFoundError("spid3r binary not found; set SPID3R_BIN")


def ensure_runner(spid3r: Path) -> None:
    need = not RUNNER_EXE.is_file()
    if not need:
        exe_m = RUNNER_EXE.stat().st_mtime
        if RUNNER_SRC.stat().st_mtime > exe_m:
            need = True
        for p in list((ROOT / "src").rglob("*.matrix")) + list((ROOT / "tools").glob("*.matrix")):
            if p.stat().st_mtime > exe_m:
                need = True
                break
    if not need:
        return
    RUNNER_EXE.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        [str(spid3r), "build", str(RUNNER_SRC), "--release", "-o", str(RUNNER_EXE)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600,
    )
    if r.returncode != 0 or not RUNNER_EXE.is_file():
        raise RuntimeError(f"runner build failed:\n{r.stdout}\n{r.stderr}")


class SimScript:
    def __init__(self) -> None:
        self.cmds: list[dict] = []
        self.next_id = 0

    def add(self, mode: str, spec: dict) -> int:
        cid = self.next_id
        self.next_id += 1
        cmd = {"id": cid, "mode": mode, "spec": spec}
        self.cmds.append(cmd)
        return cid

    def add_replay(self, spec: dict, digest: int, snapshot: int) -> int:
        cid = self.next_id
        self.next_id += 1
        self.cmds.append({
            "id": cid, "mode": "replay", "spec": spec,
            "trace_digest": digest, "snapshot_digest": snapshot,
        })
        return cid


def run_script(script: SimScript, tmp_path: Path) -> dict[int, dict]:
    lines = "\n".join(json.dumps(c) for c in script.cmds) + "\n"
    tmp_path.write_text(lines, encoding="utf-8")
    r = subprocess.run(
        [str(RUNNER_EXE), str(tmp_path)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=900,
    )
    if r.returncode != 0:
        raise RuntimeError(f"sim runner failed rc={r.returncode}: {r.stderr[-400:]} {r.stdout[-400:]}")
    out: dict[int, dict] = {}
    for ln in r.stdout.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        d = json.loads(ln)
        if "id" not in d:
            raise RuntimeError(f"runner line without id: {ln[:200]}")
        out[int(d["id"])] = d
    if len(out) != len(script.cmds):
        raise RuntimeError(f"runner returned {len(out)} lines for {len(script.cmds)} commands")
    return out


def strip_for_compare(d: dict) -> dict:
    return {k: v for k, v in d.items() if k not in ("id", "mode", "trace")}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(OUT_DIR / "m5_t1_sim.json"))
    ap.add_argument("--quick", action="store_true", help="smaller sweep for smoke runs")
    args = ap.parse_args()

    t0 = time.time()
    spid3r = find_spid3r()
    ensure_runner(spid3r)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    TRACE_DIR.mkdir(parents=True, exist_ok=True)
    tmp_script = ROOT / "build" / "sim_script.jsonl"
    tmp_script.parent.mkdir(parents=True, exist_ok=True)

    failures: list[str] = []
    groups: dict[str, dict] = {}
    determinism_checks: list[dict] = []
    replay_checks: list[dict] = []
    archived_traces: list[dict] = []

    def fail(msg: str) -> None:
        failures.append(msg)

    # ------------------------------------------------------------------
    # 1. Baseline trace run: discover disk-op indices for fault targeting.
    # ------------------------------------------------------------------
    sc = SimScript()
    base_id = sc.add("run", {"name": "storage", "seed": 7, "ops": 4, "trace": True})
    res = run_script(sc, tmp_script)
    base = res[base_id]
    if not base.get("ok"):
        fail(f"baseline storage run not ok: {base}")
    trace_lines = str(base.get("trace", "")).split("\n")
    ops: list[tuple[int, str, str]] = []
    for ln in trace_lines:
        parts = ln.split("|", 3)
        if len(parts) >= 3 and parts[0].isdigit():
            ops.append((int(parts[0]), parts[2], parts[3] if len(parts) > 3 else ""))
    pwrite_ops = [i for i, k, _ in ops if k in ("pwrite", "write")]
    fdatasync_ops = [i for i, k, _ in ops if k in ("fdatasync", "fsync")]
    truncate_ops = [i for i, k, _ in ops if k == "truncate"]
    # Attribute each pread to the currently open file (the trace records
    # open|path|mode, then fd-based preads, then close). Manifest load reads
    # both 4 KiB slots, so positional indexing would mistake slot 1 for a WAL
    # header read.
    cur_path = ""
    pread_by_path: dict[str, list[int]] = {}
    for i, k, d in ops:
        if k == "open":
            cur_path = d.rsplit("|", 1)[0] if "|" in d else d
        elif k == "close":
            cur_path = ""
        elif k in ("pread", "read", "read_bytes") and cur_path:
            pread_by_path.setdefault(cur_path, []).append(i)
    manifest_preads = [i for p, lst in pread_by_path.items() if "MANIFEST" in p for i in lst]
    wal_preads = [i for p, lst in pread_by_path.items() if "wal" in p.lower() for i in lst]
    wal_pwrite_ops = [i for i in pwrite_ops if i >= 10]
    wal_fdatasync_ops = [i for i in fdatasync_ops if i >= 10]
    manifest_pwrite = pwrite_ops[0] if pwrite_ops else 4
    manifest_fsync = fdatasync_ops[0] if fdatasync_ops else 6
    wal_pwrite_first = wal_pwrite_ops[0] if wal_pwrite_ops else 12
    wal_pwrite_mid = wal_pwrite_ops[len(wal_pwrite_ops) // 2] if wal_pwrite_ops else 15
    wal_pwrite_last = wal_pwrite_ops[-1] if wal_pwrite_ops else 21
    wal_fsync_first = wal_fdatasync_ops[0] if wal_fdatasync_ops else 14
    trunc_op = truncate_ops[0] if truncate_ops else 3
    manifest_pread = manifest_preads[0] if manifest_preads else 25
    wal_pread_hdr = wal_preads[0] if wal_preads else 31
    wal_pread_rec = wal_preads[1] if len(wal_preads) > 1 else 32
    groups["baseline_trace"] = {
        "ok": bool(base.get("ok")),
        "ops_used": base.get("ops_used"),
        "trace_events": base.get("trace_events"),
        "trace_digest": base.get("trace_digest"),
        "snapshot_digest": base.get("snapshot_digest"),
        "fault_targets": {
            "manifest_pwrite": manifest_pwrite,
            "manifest_fsync": manifest_fsync,
            "wal_pwrite_first": wal_pwrite_first,
            "wal_pwrite_mid": wal_pwrite_mid,
            "wal_pwrite_last": wal_pwrite_last,
            "wal_fsync_first": wal_fsync_first,
            "truncate": trunc_op,
            "manifest_pread": manifest_pread,
            "wal_pread_hdr": wal_pread_hdr,
            "wal_pread_rec": wal_pread_rec,
        },
    }

    # ------------------------------------------------------------------
    # 2. Crash sweep: crash before every workload disk op, power + kill.
    # ------------------------------------------------------------------
    workloads = [
        ("wal_only", {"ops": 5, "checkpoint_every": 0}),
        ("checkpoint", {"ops": 5, "checkpoint_every": 2}),
    ]
    sweep_results: list[dict] = []
    sweep_summary: dict[str, dict] = {}
    for wname, wparams in workloads:
        sc_base = SimScript()
        bid = sc_base.add("run", {"name": "storage", "seed": 11, **wparams})
        b = run_script(sc_base, tmp_script)[bid]
        if not b.get("ok"):
            fail(f"sweep baseline {wname} not ok: {b}")
        total_ops = int(b["ops_used"])
        if args.quick:
            crash_points = sorted(set([1, 2, 3, total_ops // 2, total_ops]))
        else:
            crash_points = list(range(1, total_ops + 1))
        sc2 = SimScript()
        ids = []
        for mode in ("power", "kill"):
            for cp in crash_points:
                spec = {"name": "storage", "seed": 11, "crash_at": cp, "crash_mode": mode, **wparams}
                ids.append((mode, cp, sc2.add("run", spec)))
        r2 = run_script(sc2, tmp_script)
        ok_count = 0
        for mode, cp, cid in ids:
            d = r2[cid]
            good = bool(d.get("ok")) and bool(d.get("crashed")) and int(d.get("lost_acked", 1)) == 0 \
                and int(d.get("corrupt_acked", 1)) == 0 and bool(d.get("verify_ok")) and d.get("reopen_err") == ""
            if d.get("open_err"):
                good = good and int(d.get("acked", -1)) == 0
            if good:
                ok_count += 1
            else:
                fail(f"crash sweep {wname} mode={mode} crash_at={cp} failed: {json.dumps(strip_for_compare(d))[:400]}")
            sweep_results.append({
                "workload": wname, "crash_mode": mode, "crash_at": cp,
                "ok": good, "acked": d.get("acked"), "recovered_rows": d.get("recovered_rows"),
                "lost_acked": d.get("lost_acked"), "verify_ok": d.get("verify_ok"),
                "open_err": d.get("open_err"), "crashed": d.get("crashed"),
            })
        sweep_summary[wname] = {
            "baseline_ops": total_ops,
            "crash_points": len(crash_points),
            "modes": ["power", "kill"],
            "runs": len(ids),
            "passed": ok_count,
        }
    groups["crash_sweep"] = {
        "ok": all(s["passed"] == s["runs"] for s in sweep_summary.values()),
        "workloads": sweep_summary,
        "total_runs": sum(s["runs"] for s in sweep_summary.values()),
        "total_passed": sum(s["passed"] for s in sweep_summary.values()),
    }

    # ------------------------------------------------------------------
    # 3. Programmable fault matrix.
    # ------------------------------------------------------------------
    fault_cases = [
        ("eio_manifest_pwrite", {"fault_kind": "eio", "fault_op": manifest_pwrite, "fault_arg": 0, "ops": 4}),
        ("eio_manifest_fsync", {"fault_kind": "eio", "fault_op": manifest_fsync, "fault_arg": 0, "ops": 4}),
        ("eio_truncate", {"fault_kind": "eio", "fault_op": trunc_op, "fault_arg": 0, "ops": 4}),
        ("eio_wal_pwrite_first", {"fault_kind": "eio", "fault_op": wal_pwrite_first, "fault_arg": 0, "ops": 4}),
        ("eio_wal_pwrite_last", {"fault_kind": "eio", "fault_op": wal_pwrite_last, "fault_arg": 0, "ops": 4}),
        ("eio_wal_fsync_first", {"fault_kind": "eio", "fault_op": wal_fsync_first, "fault_arg": 0, "ops": 4}),
        ("read_eio_manifest", {"fault_kind": "read_eio", "fault_op": manifest_pread, "fault_arg": 0, "ops": 4}),
        ("read_eio_wal_header", {"fault_kind": "read_eio", "fault_op": wal_pread_hdr, "fault_arg": 0, "ops": 4}),
        ("read_eio_wal_record", {"fault_kind": "read_eio", "fault_op": wal_pread_rec, "fault_arg": 0, "ops": 4}),
        ("enospc_wal_pwrite", {"fault_kind": "enospc", "fault_op": wal_pwrite_mid, "fault_arg": 0, "ops": 4}),
        ("enospc_disk_cap", {"fault_kind": "enospc_cap", "fault_op": 0, "fault_arg": 8500, "ops": 4}),
        ("short_write_wal", {"fault_kind": "short_write", "fault_op": wal_pwrite_mid, "fault_arg": 7, "ops": 4}),
        ("torn_write_wal_mid", {"fault_kind": "torn_write", "fault_op": wal_pwrite_mid, "fault_arg": 11, "ops": 4}),
        ("torn_write_wal_first", {"fault_kind": "torn_write", "fault_op": wal_pwrite_first, "fault_arg": 5, "ops": 4}),
        ("bitrot_wal", {"fault_kind": "bitrot", "fault_op": 0, "fault_arg": 16, "ops": 4}),
        ("slow_fsync", {"fault_kind": "slow_fsync", "fault_op": 0, "fault_arg": 25, "ops": 4}),
    ]
    sc3 = SimScript()
    fids = []
    for fname, fparams in fault_cases:
        fids.append((fname, sc3.add("run", {"name": "fault", "seed": 7, **fparams})))
    r3 = run_script(sc3, tmp_script)
    fault_out: dict[str, dict] = {}
    for fname, cid in fids:
        d = r3[cid]
        good = bool(d.get("ok"))
        if not good:
            fail(f"fault case {fname} failed: {json.dumps(strip_for_compare(d))[:400]}")
        fault_out[fname] = {
            "ok": good,
            "fault_kind": d.get("fault_kind"),
            "fault_op": d.get("fault_op"),
            "acked": d.get("acked"),
            "errors": d.get("errors"),
            "last_err": str(d.get("last_err", ""))[:160],
            "open_err": str(d.get("open_err", ""))[:160],
            "first_reopen_err": str(d.get("first_reopen_err", ""))[:160],
            "fail_closed_retry": d.get("fail_closed_retry"),
            "recovered_rows": d.get("recovered_rows"),
            "lost_acked": d.get("lost_acked"),
            "corrupt_acked": d.get("corrupt_acked"),
            "verify_ok": d.get("verify_ok"),
            "verify_errors": d.get("verify_errors"),
            "bitrot_caught": d.get("bitrot_caught"),
            "clock_delta": d.get("clock_delta"),
            "crashed": d.get("crashed"),
        }
    groups["fault_matrix"] = {
        "ok": all(v["ok"] for v in fault_out.values()),
        "cases": fault_out,
        "passed": sum(1 for v in fault_out.values() if v["ok"]),
        "total": len(fault_out),
    }

    # ------------------------------------------------------------------
    # 4. Seeded-scheduler 2PC transaction workloads.
    # ------------------------------------------------------------------
    txn_specs: list[tuple[str, dict]] = []
    for seed in (1, 2, 3, 4, 5, 6, 7, 8):
        txn_specs.append((f"txn_seed{seed}", {"name": "txn", "seed": seed, "sessions": 3, "txns_per": 5}))
    for cs in (3, 7, 11):
        txn_specs.append((f"txn_crash_step{cs}", {"name": "txn", "seed": 5, "sessions": 3, "txns_per": 5, "crash_step": cs}))
    txn_specs.append(("txn_fail_shard0", {"name": "txn", "seed": 5, "sessions": 3, "txns_per": 5, "fail_shard": 0}))
    sc4 = SimScript()
    tids = []
    for tname, tspec in txn_specs:
        tids.append((tname, sc4.add("run", tspec)))
        tids.append((tname + "_dup", sc4.add("run", tspec)))
    r4 = run_script(sc4, tmp_script)
    txn_out: dict[str, dict] = {}
    for tname, tspec in txn_specs:
        cid = next(c for n, c in tids if n == tname)
        cid_dup = next(c for n, c in tids if n == tname + "_dup")
        d = r4[cid]
        dd = r4[cid_dup]
        same = strip_for_compare(d) == strip_for_compare(dd)
        good = bool(d.get("ok")) and same and int(d.get("total", -1)) == 600 and int(d.get("active_tx", -1)) == 0
        if not good:
            fail(f"txn case {tname} failed: ok={d.get('ok')} same={same} {json.dumps(strip_for_compare(d))[:300]}")
        if tspec.get("crash_step"):
            good = good and int(d.get("crash_aborted", 0)) > 0
            if not good:
                fail(f"txn crash case {tname} did not abort in-flight txns")
        if tspec.get("fail_shard", -1) >= 0:
            good = good and int(d.get("aborted", 0)) > 0
        determinism_checks.append({"case": tname, "same": same})
        txn_out[tname] = {
            "ok": good,
            "seed": d.get("seed"),
            "committed": d.get("committed"),
            "aborted": d.get("aborted"),
            "skipped": d.get("skipped"),
            "crash_aborted": d.get("crash_aborted"),
            "total": d.get("total"),
            "total_ok": d.get("total_ok"),
            "active_tx": d.get("active_tx"),
            "sched_picks": d.get("sched_picks"),
            "sched_rng_state": d.get("sched_rng_state"),
            "trace_digest": d.get("trace_digest"),
            "snapshot_digest": d.get("snapshot_digest"),
            "deterministic": same,
        }
    groups["txn_scheduler"] = {
        "ok": all(v["ok"] for v in txn_out.values()),
        "cases": txn_out,
        "passed": sum(1 for v in txn_out.values() if v["ok"]),
        "total": len(txn_out),
    }

    # ------------------------------------------------------------------
    # 5. Replication / failover drill on virtual disks.
    # ------------------------------------------------------------------
    repl_specs: list[tuple[str, dict]] = []
    for seed in (1, 2, 3, 4):
        repl_specs.append((f"repl_seed{seed}", {"name": "repl", "seed": seed, "ops": 8, "partition_after": 4}))
    repl_specs.append(("repl_no_partition", {"name": "repl", "seed": 1, "ops": 6, "partition_after": 0}))
    sc5 = SimScript()
    rids = []
    for rname, rspec in repl_specs:
        rids.append((rname, sc5.add("run", rspec)))
        rids.append((rname + "_dup", sc5.add("run", rspec)))
    r5 = run_script(sc5, tmp_script)
    repl_out: dict[str, dict] = {}
    for rname, rspec in repl_specs:
        cid = next(c for n, c in rids if n == rname)
        cid_dup = next(c for n, c in rids if n == rname + "_dup")
        d = r5[cid]
        dd = r5[cid_dup]
        same = strip_for_compare(d) == strip_for_compare(dd)
        good = bool(d.get("ok")) and same and int(d.get("lost_acked", -1)) == 0 \
            and int(d.get("split_brain_writes", -1)) == 0 and int(d.get("new_epoch", -1)) == 2 \
            and int(d.get("rebuilt_epoch", -1)) >= 2 and d.get("rebuilt_rows") == d.get("standby_rows")
        if not good:
            fail(f"repl case {rname} failed: ok={d.get('ok')} same={same} {json.dumps(strip_for_compare(d))[:400]}")
        determinism_checks.append({"case": rname, "same": same})
        repl_out[rname] = {
            "ok": good,
            "seed": d.get("seed"),
            "acked": d.get("acked"),
            "refused": d.get("refused"),
            "expected_refused": d.get("expected_refused"),
            "shipped": d.get("shipped"),
            "buffered": d.get("buffered"),
            "promo_ok": d.get("promo_ok"),
            "new_epoch": d.get("new_epoch"),
            "fenced_after_promote": d.get("fenced_after_promote"),
            "split_brain_writes": d.get("split_brain_writes"),
            "standby_rows": d.get("standby_rows"),
            "lost_acked": d.get("lost_acked"),
            "corrupt_acked": d.get("corrupt_acked"),
            "rebuild_ok": d.get("rebuild_ok"),
            "rebuilt_rows": d.get("rebuilt_rows"),
            "rebuilt_epoch": d.get("rebuilt_epoch"),
            "trace_digest": d.get("trace_digest"),
            "snapshot_digest": d.get("snapshot_digest"),
            "deterministic": same,
        }
    groups["repl_failover"] = {
        "ok": all(v["ok"] for v in repl_out.values()),
        "cases": repl_out,
        "passed": sum(1 for v in repl_out.values() if v["ok"]),
        "total": len(repl_out),
    }

    # ------------------------------------------------------------------
    # 6. Archived failure traces + replay verification.
    # ------------------------------------------------------------------
    archive_specs = [
        ("storage_crash_power_mid", {"name": "storage", "seed": 11, "crash_at": max(1, int(base["ops_used"]) // 2), "crash_mode": "power", "ops": 4}),
        ("storage_crash_kill_mid", {"name": "storage", "seed": 11, "crash_at": max(1, int(base["ops_used"]) // 2), "crash_mode": "kill", "ops": 4}),
        ("fault_torn_write", {"name": "fault", "seed": 7, "fault_kind": "torn_write", "fault_op": wal_pwrite_mid, "fault_arg": 11, "ops": 4}),
        ("fault_read_eio", {"name": "fault", "seed": 7, "fault_kind": "read_eio", "fault_op": wal_pread_hdr, "fault_arg": 0, "ops": 4}),
        ("fault_bitrot", {"name": "fault", "seed": 7, "fault_kind": "bitrot", "fault_op": 0, "fault_arg": 16, "ops": 4}),
        ("txn_seed1", {"name": "txn", "seed": 1, "sessions": 3, "txns_per": 5}),
        ("txn_crash_step7", {"name": "txn", "seed": 5, "sessions": 3, "txns_per": 5, "crash_step": 7}),
        ("repl_seed1", {"name": "repl", "seed": 1, "ops": 8, "partition_after": 4}),
    ]
    sc6 = SimScript()
    aid = []
    for aname, aspec in archive_specs:
        spec_t = dict(aspec)
        spec_t["trace"] = True
        aid.append((aname, aspec, sc6.add("run", spec_t)))
    r6 = run_script(sc6, tmp_script)
    sc7 = SimScript()
    replays = []
    for aname, aspec, cid in aid:
        d = r6[cid]
        trace_text = str(d.get("trace", ""))
        trace_file = TRACE_DIR / f"m5_t1_{aname}.log"
        trace_file.write_text(trace_text + "\n", encoding="utf-8")
        archived_traces.append({
            "name": aname, "file": str(trace_file.relative_to(ROOT)).replace("\\", "/"),
            "events": int(d.get("trace_events", 0)),
            "trace_digest": d.get("trace_digest"),
            "snapshot_digest": d.get("snapshot_digest"),
            "ok": bool(d.get("ok")),
        })
        if not d.get("ok"):
            fail(f"archive scenario {aname} not ok: {json.dumps(strip_for_compare(d))[:300]}")
        rp = sc7.add_replay(aspec, int(d["trace_digest"]), int(d["snapshot_digest"]))
        replays.append((aname, rp))
    r7 = run_script(sc7, tmp_script)
    for aname, rpid in replays:
        d = r7[rpid]
        good = bool(d.get("ok")) and bool(d.get("digest_match")) and bool(d.get("snapshot_match")) and bool(d.get("deterministic"))
        if not good:
            fail(f"replay check {aname} failed: {d}")
        replay_checks.append({
            "name": aname, "ok": good,
            "digest_match": d.get("digest_match"),
            "snapshot_match": d.get("snapshot_match"),
            "deterministic": d.get("deterministic"),
            "trace_digest": d.get("trace_digest"),
            "snapshot_digest": d.get("snapshot_digest"),
            "trace_len": d.get("trace_len"),
        })
    groups["trace_replay"] = {
        "ok": all(x["ok"] for x in replay_checks),
        "checks": replay_checks,
        "passed": sum(1 for x in replay_checks if x["ok"]),
        "total": len(replay_checks),
        "archived_traces": archived_traces,
    }

    # ------------------------------------------------------------------
    # 7. Report
    # ------------------------------------------------------------------
    total_checks = sum(1 for _ in determinism_checks)
    all_ok = len(failures) == 0
    report = {
        "schema": "ysbase.m5_t1_sim/1",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "duration_s": round(time.time() - t0, 2),
        "host": {
            "os": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "logical_cpus": os.cpu_count(),
        },
        "overall": "PASS" if all_ok else "FAIL",
        "summary": {
            "groups_ok": sum(1 for g in groups.values() if g.get("ok")),
            "groups_total": len(groups),
            "crash_sweep_runs": groups["crash_sweep"]["total_runs"],
            "crash_sweep_passed": groups["crash_sweep"]["total_passed"],
            "fault_cases_passed": groups["fault_matrix"]["passed"],
            "fault_cases_total": groups["fault_matrix"]["total"],
            "txn_cases_passed": groups["txn_scheduler"]["passed"],
            "txn_cases_total": groups["txn_scheduler"]["total"],
            "repl_cases_passed": groups["repl_failover"]["passed"],
            "repl_cases_total": groups["repl_failover"]["total"],
            "replay_checks_passed": groups["trace_replay"]["passed"],
            "replay_checks_total": groups["trace_replay"]["total"],
            "determinism_duplicate_checks": total_checks,
        },
        "failures": failures,
        "groups": groups,
    }
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    # machine-readable crash sweep detail kept separately (small summary in main json)
    sweep_path = out_path.parent / "m5_t1_crash_sweep.jsonl"
    with sweep_path.open("w", encoding="utf-8") as f:
        for row in sweep_results:
            f.write(json.dumps(row) + "\n")

    print(f"[m5-t1] crash sweep: {report['summary']['crash_sweep_passed']}/{report['summary']['crash_sweep_runs']} passed")
    print(f"[m5-t1] fault matrix: {report['summary']['fault_cases_passed']}/{report['summary']['fault_cases_total']} passed")
    print(f"[m5-t1] txn scheduler: {report['summary']['txn_cases_passed']}/{report['summary']['txn_cases_total']} passed")
    print(f"[m5-t1] repl failover: {report['summary']['repl_cases_passed']}/{report['summary']['repl_cases_total']} passed")
    print(f"[m5-t1] trace replay: {report['summary']['replay_checks_passed']}/{report['summary']['replay_checks_total']} passed")
    print(f"[m5-t1] report: {out_path.relative_to(ROOT)}")
    if failures:
        for f in failures[:20]:
            print("[m5-t1] FAIL:", f)
        print("M5_T1_SIM_FAIL")
        return 1
    print("M5_T1_SIM_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
