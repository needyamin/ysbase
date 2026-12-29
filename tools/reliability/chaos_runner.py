#!/usr/bin/env python3
"""M5-T3 chaos matrix evidence runner.

Builds the M5-T3 AOT helpers and drives the full chaos matrix with a declared
expected outcome per fault:

  * disk faults on the durable StorageEngine (deterministic simulation
    backend): ENOSPC, EIO (write/fsync/dir_fsync), short write, torn page,
    bit rot (WAL record, segment page, newest MANIFEST slot), slow fsync,
    read EIO on a segment page, disk capacity cap
  * real kill -9 at every step of a commit/WAL/checkpoint/compact workload
    (real OS process terminated at each step boundary) plus mid-operation
    kill -9 storm rounds across wal/checkpoint/compact workloads, each
    followed by real recovery verification of every acknowledged STRICT row
  * real TCP network partition and asymmetric delay over live WAL streaming
    (primary + sync standby through a Python TCP proxy): partition blackhole,
    witness fencing (57P03), promotion to epoch 2 with measured RTO, stale
    primary refusal, RPO 0; data-path and ACK-path 120 ms asymmetric delay
  * clock skew on the witness lease (monotonic lease clock unaffected by
    wall-clock jumps; lease expiry and stale epoch still refused)
  * memory pressure / OOM: cooperative memctrl policy, SQL work_mem OOM
    (53200) in-process and over real pgwire against `ysbased serve` with
    statement rollback and recovery

Writes docs/benchmarks/results/reliability/m5_t3_chaos.json and prints
M5_T3_CHAOS_OK on success.

Usage: python tools/reliability/chaos_runner.py [--out ...]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import queue
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
OUT_DIR = ROOT / "docs" / "benchmarks" / "results" / "reliability"
SIM_SRC = ROOT / "tools" / "reliability" / "chaos_driver.matrix"
SIM_EXE = ROOT / "build" / "chaos_driver.exe"
WORKER_SRC = ROOT / "tools" / "reliability" / "chaos_worker.matrix"
WORKER_EXE = ROOT / "build" / "chaos_worker.exe"
NET_SRC = ROOT / "tools" / "reliability" / "chaos_net_worker.matrix"
NET_EXE = ROOT / "build" / "chaos_net_worker.exe"
YSBASED = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")


# ------------------------------------------------------------------ build helpers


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


def ensure_binary(spid3r: Path, src: Path, exe: Path) -> None:
    need = not exe.is_file()
    if not need:
        exe_m = exe.stat().st_mtime
        if src.stat().st_mtime > exe_m:
            need = True
        for p in list((ROOT / "src").rglob("*.matrix")) + list((ROOT / "tools").glob("*.matrix")):
            if p.stat().st_mtime > exe_m:
                need = True
                break
    if not need:
        return
    exe.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        [str(spid3r), "build", str(src), "--release", "-o", str(exe)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600,
    )
    if r.returncode != 0 or not exe.is_file():
        raise RuntimeError(f"build failed for {src.name}:\n{r.stdout}\n{r.stderr}")


def ensure_engine(spid3r: Path) -> None:
    if not YSBASED.is_file():
        r = subprocess.run(
            [str(spid3r), "build", str(ROOT / "src" / "main.matrix"), "--release", "-o", str(YSBASED)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=600,
        )
        if r.returncode != 0 or not YSBASED.is_file():
            raise RuntimeError(f"ysbased build failed:\n{r.stdout}\n{r.stderr}")


# ------------------------------------------------------------------ expectation evaluator


def eval_expect(obs: dict, exp: dict) -> tuple[bool, list[str]]:
    """Evaluates a declarative expectation against observed fields.

    Operators (suffixes): exact equality (default), __nonempty, __contains,
    __not_contains, __min, __max, __in, __list_contains.
    """
    bad: list[str] = []
    for key, want in exp.items():
        if key.endswith("__nonempty"):
            k = key[: -len("__nonempty")]
            if not str(obs.get(k, "")):
                bad.append(f"{k} expected non-empty, got {obs.get(k)!r}")
        elif key.endswith("__contains"):
            k = key[: -len("__contains")]
            if str(want) not in str(obs.get(k, "")):
                bad.append(f"{k} expected to contain {want!r}, got {str(obs.get(k, ''))[:120]!r}")
        elif key.endswith("__not_contains"):
            k = key[: -len("__not_contains")]
            if str(want) in str(obs.get(k, "")):
                bad.append(f"{k} expected NOT to contain {want!r}, got {str(obs.get(k, ''))[:120]!r}")
        elif key.endswith("__min"):
            k = key[: -len("__min")]
            if int(obs.get(k, -10**18)) < int(want):
                bad.append(f"{k} expected >= {want}, got {obs.get(k)}")
        elif key.endswith("__max"):
            k = key[: -len("__max")]
            if int(obs.get(k, 10**18)) > int(want):
                bad.append(f"{k} expected <= {want}, got {obs.get(k)}")
        elif key.endswith("__in"):
            k = key[: -len("__in")]
            if obs.get(k) not in want:
                bad.append(f"{k} expected in {want!r}, got {obs.get(k)!r}")
        elif key.endswith("__list_contains"):
            k = key[: -len("__list_contains")]
            if not any(str(want) in str(x) for x in (obs.get(k) or [])):
                bad.append(f"{k} expected list to contain {want!r}, got {obs.get(k)!r}")
        else:
            if obs.get(key) != want:
                bad.append(f"{key} expected {want!r}, got {obs.get(key)!r}")
    return (len(bad) == 0), bad


# ------------------------------------------------------------------ simulation chaos


def run_sim(specs: list[dict]) -> list[dict]:
    lines = "\n".join(json.dumps({"id": i, "spec": s}) for i, s in enumerate(specs)) + "\n"
    p = ROOT / "build" / "chaos_script.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(lines, encoding="utf-8")
    r = subprocess.run([str(SIM_EXE), str(p)], cwd=str(ROOT), capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise RuntimeError(f"chaos_driver failed rc={r.returncode}: {r.stderr[-400:]}")
    out = [json.loads(ln) for ln in r.stdout.splitlines() if ln.strip()]
    if len(out) != len(specs):
        raise RuntimeError(f"chaos_driver returned {len(out)} lines for {len(specs)} commands")
    return out


def attribute_trace(trace_text: str) -> list[dict]:
    """Attributes pwrite/pread/fsync ops to file paths by tracking open fds."""
    fds: dict[int, str] = {}
    next_fd = 1
    ops: list[dict] = []
    for ln in trace_text.strip().split("\n"):
        p = ln.split("|", 3)
        if len(p) < 3 or not p[0].isdigit():
            continue
        op = int(p[0])
        kind = p[2]
        det = p[3] if len(p) > 3 else ""
        path = ""
        off = -1
        length = -1
        if kind == "open":
            path = det.rsplit("|", 1)[0]
            fds[next_fd] = path
            next_fd += 1
        elif kind in ("pwrite", "pread"):
            parts = det.split("|")
            fd = int(parts[0].replace("fd=", ""))
            path = fds.get(fd, "?")
            off = int(parts[1])
            length = int(parts[2])
        elif kind in ("fdatasync", "fsync", "close", "flush", "truncate"):
            parts = det.split("|")
            fd = int(parts[0].replace("fd=", ""))
            path = fds.get(fd, "?")
            if kind == "truncate":
                length = int(parts[1])
        elif kind in ("size", "delete", "mkdir", "dir_fsync", "rename"):
            path = det
        ops.append({"op": op, "kind": kind, "path": path, "off": off, "len": length})
    return ops


def discover_targets() -> dict:
    base = run_sim([
        {"name": "wal_put", "seed": 7, "trace": True},
        {"name": "engine_cp", "seed": 7, "trace": True},
        {"name": "engine_read", "seed": 7, "trace": True},
    ])
    t = {b["scenario"]: attribute_trace(b["trace"]) for b in base}

    def find(scen: str, kind: str, fname: str, exact: bool = False, **kw) -> list[int]:
        out = []
        for o in t[scen]:
            if o["kind"] != kind:
                continue
            if exact:
                if not o["path"].endswith("/" + fname):
                    continue
            elif fname not in o["path"]:
                continue
            if "len" in kw and o["len"] != kw["len"]:
                continue
            if "off" in kw and o["off"] != kw["off"]:
                continue
            out.append(o["op"])
        return out

    w, c, r = "wal_put", "engine_cp", "engine_read"
    seg1_pw = find(c, "pwrite", "seg_1.seg")
    seg2_pw = find(c, "pwrite", "seg_2.seg")
    dirfs = [o["op"] for o in t[c] if o["kind"] == "dir_fsync" and o["op"] > seg1_pw[0]]
    return {
        "w_wal_pw": find(w, "pwrite", "wal_1.wal"),
        "w_wal_fs": find(w, "fdatasync", "wal_1.wal"),
        "w_man_pw": find(w, "pwrite", "MANIFEST.tmp"),
        "w_man_fs": find(w, "fdatasync", "MANIFEST.tmp"),
        "c_seg1_pw": seg1_pw,
        "c_seg1_fs": find(c, "fdatasync", "seg_1.seg"),
        "c_seg2_pw": seg2_pw,
        "c_seg2_fs": find(c, "fdatasync", "seg_2.seg"),
        "c_man_pw": find(c, "pwrite", "MANIFEST", exact=True),
        "c_man_fs": find(c, "fdatasync", "MANIFEST", exact=True),
        "c_dirfs": dirfs,
        "r_page": find(r, "pread", "seg_1.seg", len=16384),
    }


def build_sim_rows(tg: dict) -> list[dict]:
    rows: list[dict] = []

    def add(group: str, name: str, spec: dict, expect: dict) -> None:
        rows.append({"group": group, "name": name, "scenario": spec["name"], "spec": spec, "expect": expect})

    # ---------------- disk faults: WAL / manifest create / capacity
    base_ok = {"lost_acked": 0, "corrupt_acked": 0, "verify_ok": True, "reopen_err": "", "retry_put_ok": True}
    add("disk_faults", "enospc_wal_pwrite", {"name": "wal_put", "seed": 7, "fault_kind": "enospc", "fault_op": tg["w_wal_pw"][0]},
        {"put_err__nonempty": True, "acked": 0, **base_ok})
    add("disk_faults", "eio_wal_pwrite", {"name": "wal_put", "seed": 7, "fault_kind": "eio", "fault_op": tg["w_wal_pw"][0]},
        {"put_err__nonempty": True, "acked": 0, **base_ok})
    add("disk_faults", "eio_wal_fsync", {"name": "wal_put", "seed": 7, "fault_kind": "eio", "fault_op": tg["w_wal_fs"][0]},
        {"put_err__nonempty": True, "acked": 0, **base_ok})
    add("disk_faults", "short_write_wal", {"name": "wal_put", "seed": 7, "fault_kind": "short_write", "fault_op": tg["w_wal_pw"][1], "fault_arg": 7},
        {"put_err__contains": "wal_short_write", "acked": 1, **base_ok})
    add("disk_faults", "torn_write_wal", {"name": "wal_put", "seed": 7, "fault_kind": "torn_write", "fault_op": tg["w_wal_pw"][1], "fault_arg": 11},
        {"crashed": True, "put_err__nonempty": True, "acked": 1, "lost_acked": 0, "corrupt_acked": 0, "verify_ok": True, "reopen_err": ""})
    add("disk_faults", "enospc_disk_cap", {"name": "wal_put", "seed": 7, "fault_kind": "enospc_cap", "fault_arg": 600},
        {"open_err__nonempty": True, "fail_closed_retry": True, "lost_acked": 0, "corrupt_acked": 0, "verify_ok": True})
    add("disk_faults", "slow_fsync_put", {"name": "wal_put", "seed": 7, "fault_kind": "slow_fsync", "fault_arg": 25},
        {"acked": 4, "lost_acked": 0, "corrupt_acked": 0, "verify_ok": True, "retry_put_ok": True})
    add("disk_faults", "eio_manifest_create", {"name": "wal_put", "seed": 7, "fault_kind": "eio", "fault_op": tg["w_man_pw"][0]},
        {"open_err__nonempty": True, "reopen_err": "", "lost_acked": 0, "corrupt_acked": 0, "verify_ok": True, "retry_put_ok": True})
    add("disk_faults", "bitrot_wal_record1", {"name": "wal_put", "seed": 7, "fault_kind": "bitrot", "bitrot_path": "chaosdb/wal_1.wal", "bitrot_off": 16, "bitrot_mask": 1},
        {"bitrot_caught": True, "verify_pre_ok": False, "verify_pre_errors__list_contains": "wal_crc_mismatch",
         "recovered_rows": 0, "lost_acked": 4, "corrupt_acked": 0, "verify_ok": True})
    add("disk_faults", "bitrot_wal_record3", {"name": "wal_put", "seed": 7, "fault_kind": "bitrot", "bitrot_path": "chaosdb/wal_1.wal", "bitrot_off": 208 + 16, "bitrot_mask": 1},
        {"bitrot_caught": True, "verify_pre_ok": False, "verify_pre_errors__list_contains": "wal_crc_mismatch",
         "recovered_rows": 2, "lost_acked": 2, "corrupt_acked": 0, "verify_ok": True})

    # ---------------- disk faults: checkpoint segment / manifest / compact
    add("disk_faults", "enospc_checkpoint_seg_page", {"name": "engine_cp", "seed": 7, "fault_kind": "enospc", "fault_op": tg["c_seg1_pw"][0]},
        {"cp1_err__nonempty": True, "acked": 3, **base_ok})
    add("disk_faults", "eio_checkpoint_seg_page", {"name": "engine_cp", "seed": 7, "fault_kind": "eio", "fault_op": tg["c_seg1_pw"][0]},
        {"cp1_err__nonempty": True, "acked": 3, **base_ok})
    add("disk_faults", "eio_checkpoint_seg_fsync", {"name": "engine_cp", "seed": 7, "fault_kind": "eio", "fault_op": tg["c_seg1_fs"][0]},
        {"cp1_err__nonempty": True, "acked": 3, **base_ok})
    add("disk_faults", "short_write_checkpoint_seg", {"name": "engine_cp", "seed": 7, "fault_kind": "short_write", "fault_op": tg["c_seg1_pw"][0], "fault_arg": 100},
        {"cp1_err__nonempty": True, "acked": 3, **base_ok})
    add("disk_faults", "torn_page_checkpoint_seg", {"name": "engine_cp", "seed": 7, "fault_kind": "torn_write", "fault_op": tg["c_seg1_pw"][0], "fault_arg": 4096},
        {"crashed": True, "cp1_err__nonempty": True, "acked": 3, "lost_acked": 0, "corrupt_acked": 0, "verify_ok": True, "reopen_err": ""})
    add("disk_faults", "eio_checkpoint_manifest_pwrite", {"name": "engine_cp", "seed": 7, "fault_kind": "eio", "fault_op": tg["c_man_pw"][0]},
        {"cp1_err__nonempty": True, "acked": 3, **base_ok})
    add("disk_faults", "enospc_checkpoint_manifest", {"name": "engine_cp", "seed": 7, "fault_kind": "enospc", "fault_op": tg["c_man_pw"][0]},
        {"cp1_err__nonempty": True, "acked": 3, **base_ok})
    add("disk_faults", "torn_write_manifest_slot", {"name": "engine_cp", "seed": 7, "fault_kind": "torn_write", "fault_op": tg["c_man_pw"][0], "fault_arg": 1000},
        {"crashed": True, "cp1_err__nonempty": True, "acked": 3, "lost_acked": 0, "corrupt_acked": 0, "verify_ok": True, "reopen_err": ""})
    add("disk_faults", "eio_checkpoint_manifest_fsync", {"name": "engine_cp", "seed": 7, "fault_kind": "eio", "fault_op": tg["c_man_fs"][0]},
        {"cp1_err__nonempty": True, "acked": 3, **base_ok})
    add("disk_faults", "eio_checkpoint_dir_fsync", {"name": "engine_cp", "seed": 7, "fault_kind": "eio", "fault_op": tg["c_dirfs"][0]},
        {"cp1_err__nonempty": True, "acked": 3, **base_ok})
    add("disk_faults", "eio_checkpoint2_seg", {"name": "engine_cp", "seed": 7, "fault_kind": "eio", "fault_op": tg["c_seg2_pw"][0]},
        {"cp2_err__nonempty": True, "acked": 5, **base_ok})
    add("disk_faults", "enospc_checkpoint2_manifest", {"name": "engine_cp", "seed": 7, "fault_kind": "enospc", "fault_op": tg["c_man_pw"][1]},
        {"cp2_err__nonempty": True, "acked": 5, **base_ok})
    add("disk_faults", "bitrot_segment_page", {"name": "engine_cp", "seed": 7, "fault_kind": "bitrot", "bitrot_path": "chaosdb/seg_1.seg", "bitrot_off": 200, "bitrot_mask": 1},
        {"bitrot_caught": True, "verify_pre_ok": False, "verify_pre_errors__list_contains": "page_crc_mismatch",
         "verify_ok": False, "recovered_rows": 2, "lost_acked": 3, "corrupt_acked": 0})
    add("disk_faults", "bitrot_manifest_newest_slot", {"name": "engine_cp", "seed": 7, "fault_kind": "bitrot", "bitrot_path": "chaosdb/MANIFEST", "bitrot_off": 100, "bitrot_mask": 1},
        {"recovered_rows": 5, "lost_acked": 0, "corrupt_acked": 0, "verify_pre_ok": True,
         "verify_pre_warnings__list_contains": "manifest_slot_0_invalid_or_empty", "verify_ok": True})
    add("disk_faults", "read_eio_segment_page", {"name": "engine_read", "seed": 7, "fault_kind": "read_eio", "fault_op": tg["r_page"][1]},
        {"get1_err__nonempty": True, "get1_val": -1, "get4_val": 407, "verify_ok": True, "reopen_err": ""})
    add("disk_faults", "bitrot_segment_read", {"name": "engine_read", "seed": 7, "fault_kind": "bitrot", "bitrot_path": "chaosdb/seg_1.seg", "bitrot_off": 200, "bitrot_mask": 1},
        {"get1_err__contains": "page_crc_mismatch", "get4_err__contains": "page_crc_mismatch", "get1_val": -1,
         "bitrot_caught": True, "verify_pre_ok": False, "verify_ok": False})

    # ---------------- clock skew
    add("clock_skew", "lease_skew", {"name": "lease_skew", "seed": 7, "ttl_ms": 1000},
        {"renew_pos_ok": True, "lease_pos_ok": True, "expired_refused": True, "renew_neg_ok": True,
         "stale_epoch_refused": True, "mono_delta_pos": 0, "wall_delta_pos": 30000, "wall_delta_neg__max": -1})

    # ---------------- memory pressure policy
    add("memory_pressure", "memctrl_policy", {"name": "memctrl", "seed": 7},
        {"shrink_normal": 0, "shrink_warn": 25, "shrink_high": 50, "shrink_critical": 75,
         "warn_sweep_ttl": True, "high_force_gc": True, "critical_madvise": True,
         "psi_mem_level": 3, "psi_mem_shrink": 75, "psi_io_stall": True})
    return rows


def run_disk_and_policy(rows: list[dict]) -> list[dict]:
    results = run_sim([r["spec"] for r in rows])
    out = []
    for row, obs in zip(rows, results):
        ok, bad = eval_expect(obs, row["expect"])
        out.append({
            "name": row["name"], "group": row["group"], "scenario": row["scenario"],
            "fault": row["spec"].get("fault_kind", row["scenario"]),
            "target": {k: row["spec"][k] for k in ("fault_op", "fault_arg", "bitrot_path", "bitrot_off") if k in row["spec"]},
            "expected": row["expect"], "observed": obs, "pass": ok, "mismatches": bad,
        })
    return out


# ------------------------------------------------------------------ real kill -9


def kill9_steps(work_root: Path) -> list[dict]:
    rows = []
    base = work_root / "kill9_steps"
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True)

    # control run without kill
    d = base / "control"
    d.mkdir()
    data_dir = d / "data"
    ack = d / "acks.csv"
    proc = subprocess.run([str(WORKER_EXE), "steps", str(data_dir), str(ack), "1"], capture_output=True, text=True, timeout=60)
    rec = subprocess.run([str(WORKER_EXE), "recover", str(data_dir), str(ack)], capture_output=True, text=True, timeout=60)
    rj = json.loads(rec.stdout.strip().splitlines()[-1]) if rec.stdout.strip() else {}
    obs = {"scenario": "control", "killed": False, "steps_done": "STEPS_DONE" in proc.stdout, "rc": proc.returncode, **rj}
    exp = {"steps_done": True, "rc": 0, "recover_ok": True, "verified": 9, "lost": 0, "corrupt": 0, "recovered_rows": 9, "verify_ok": True}
    ok, bad = eval_expect(obs, exp)
    rows.append({"name": "kill9_steps_control", "group": "kill9_steps", "scenario": "commit_wal_checkpoint", "fault": "none (control)",
                 "expected": exp, "observed": obs, "pass": ok, "mismatches": bad})

    for k in range(1, 15):
        d = base / f"step_{k}"
        d.mkdir()
        data_dir = d / "data"
        ack = d / "acks.csv"
        proc = subprocess.Popen(
            [str(WORKER_EXE), "steps", str(data_dir), str(ack), "30"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        lines: list[str] = []
        acked_seen = 0
        killed = False
        kill_while_running = False
        t0 = time.time()
        while time.time() - t0 < 20:
            ln = proc.stdout.readline()
            if not ln:
                break
            lines.append(ln.rstrip())
            if ln.startswith("ACKED "):
                acked_seen += 1
            if ln.startswith(f"STEP {k} "):
                kill_while_running = proc.poll() is None
                proc.kill()
                killed = True
                break
        proc.wait(timeout=5)
        rec = subprocess.run([str(WORKER_EXE), "recover", str(data_dir), str(ack)], capture_output=True, text=True, timeout=60)
        rj = json.loads(rec.stdout.strip().splitlines()[-1]) if rec.stdout.strip() else {}
        obs = {
            "scenario": "commit_wal_checkpoint", "kill_step": k, "killed": killed,
            "kill_while_running": kill_while_running, "acked_seen": acked_seen,
            "acked_rows": len([x for x in ack.read_text().splitlines() if x.strip()]) if ack.exists() else 0,
            "rc": proc.returncode, **rj,
        }
        exp = {
            "killed": True, "kill_while_running": True, "acked_rows": acked_seen,
            "recover_ok": True, "lost": 0, "corrupt": 0, "verify_ok": True,
            "verified": acked_seen, "recovered_rows__min": acked_seen,
        }
        ok, bad = eval_expect(obs, exp)
        rows.append({"name": f"kill9_step_{k}", "group": "kill9_steps", "scenario": "commit_wal_checkpoint",
                     "fault": f"kill -9 at step {k} ({lines[-1] if lines else ''})",
                     "expected": exp, "observed": obs, "pass": ok, "mismatches": bad})
    return rows


def kill9_storm(work_root: Path, rounds: int = 6) -> list[dict]:
    rows = []
    base = work_root / "kill9_storm"
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True)
    delays = [0.0, 0.0005, 0.001, 0.002, 0.003, 0.004]
    thresholds = {"wal_storm": 2, "checkpoint_storm": 3, "compact_storm": 5}
    for scen in ("wal_storm", "checkpoint_storm", "compact_storm"):
        d = base / scen
        d.mkdir()
        data_dir = d / "data"
        ack = d / "acks.csv"
        start_pk = 1
        for r in range(rounds):
            proc = subprocess.Popen(
                [str(WORKER_EXE), "storm", str(data_dir), str(ack), scen, str(start_pk)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
            )
            acked_lines = 0
            t0 = time.time()
            while time.time() - t0 < 20:
                ln = proc.stdout.readline()
                if not ln:
                    break
                if ln.startswith("ACKED "):
                    acked_lines += 1
                    if acked_lines >= thresholds[scen]:
                        break
            delay = delays[r % len(delays)]
            if delay > 0:
                time.sleep(delay)
            kill_while_running = proc.poll() is None
            proc.kill()
            proc.wait(timeout=5)
            ack_rows = 0
            max_pk = start_pk
            if ack.exists():
                for line in ack.read_text(encoding="utf-8", errors="replace").splitlines():
                    parts = line.strip().split(",")
                    if len(parts) == 2:
                        ack_rows += 1
                        try:
                            max_pk = max(max_pk, int(parts[0]))
                        except ValueError:
                            pass
            rec = subprocess.run([str(WORKER_EXE), "recover", str(data_dir), str(ack)], capture_output=True, text=True, timeout=60)
            rj = json.loads(rec.stdout.strip().splitlines()[-1]) if rec.stdout.strip() else {}
            obs = {
                "scenario": scen, "round": r + 1, "delay_ms": round(delay * 1000, 2),
                "kill_while_running": kill_while_running, "acked_printed": acked_lines,
                "ack_rows": ack_rows, "unparsed_ack_lines": max(0, ack_rows - int(rj.get("verified", 0))), **rj,
            }
            exp = {
                "kill_while_running": True, "acked_printed__min": thresholds[scen], "ack_rows__min": 1,
                "unparsed_ack_lines__max": 1, "recover_ok": True, "lost": 0, "corrupt": 0,
                "verify_ok": True, "verified__min": 1,
            }
            ok, bad = eval_expect(obs, exp)
            rows.append({"name": f"kill9_{scen}_r{r + 1}", "group": "kill9_storm", "scenario": scen,
                         "fault": f"kill -9 mid-operation (delay {obs['delay_ms']} ms)",
                         "expected": exp, "observed": obs, "pass": ok, "mismatches": bad})
            start_pk = max_pk + 1
    return rows


# ------------------------------------------------------------------ real TCP network chaos


class ChaosProxy:
    def __init__(self, upstream: tuple[str, int]):
        self.upstream = upstream
        self.delay_up = 0.0     # standby -> primary (ACK path)
        self.delay_down = 0.0   # primary -> standby (WAL data path)
        self.blackhole = False
        self.lock = threading.Lock()
        self.closed = False
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def _accept_loop(self) -> None:
        while not self.closed:
            try:
                c, _ = self.srv.accept()
            except OSError:
                return
            try:
                u = socket.create_connection(self.upstream, timeout=5)
            except OSError:
                c.close()
                continue
            threading.Thread(target=self._pump, args=(c, u, "up"), daemon=True).start()
            threading.Thread(target=self._pump, args=(u, c, "down"), daemon=True).start()

    def _pump(self, src: socket.socket, dst: socket.socket, direction: str) -> None:
        while True:
            try:
                data = src.recv(65536)
            except OSError:
                break
            if not data:
                break
            with self.lock:
                bh = self.blackhole
                delay = self.delay_up if direction == "up" else self.delay_down
            if bh:
                continue
            if delay > 0:
                time.sleep(delay)
                with self.lock:
                    bh = self.blackhole
                if bh:
                    continue
            try:
                dst.sendall(data)
            except OSError:
                break

    def close(self) -> None:
        self.closed = True
        try:
            self.srv.close()
        except OSError:
            pass


class NetWorker:
    def __init__(self, work_dir: Path):
        self.dir_p = work_dir / "pri"
        self.dir_s = work_dir / "syn"
        for d in (self.dir_p, self.dir_s):
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True)
        self.cmd_file = work_dir / "cmds.jsonl"
        if self.cmd_file.exists():
            self.cmd_file.unlink()
        self.cmd_file.touch()
        self.proc = subprocess.Popen(
            [str(NET_EXE), str(self.dir_p), str(self.dir_s), str(self.cmd_file)],
            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.q: queue.Queue[str] = queue.Queue()
        threading.Thread(target=self._reader, daemon=True).start()
        self.start_event = self.recv()

    def _reader(self) -> None:
        for line in self.proc.stdout:
            line = line.strip()
            if line:
                self.q.put(line)

    def recv(self, timeout: float = 20.0) -> dict:
        return json.loads(self.q.get(timeout=timeout))

    def send(self, obj: dict, timeout: float = 20.0) -> dict:
        with self.cmd_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(obj) + "\n")
        return self.recv(timeout)

    def close(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
            try:
                self.proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                pass


def run_net_partition(work_root: Path) -> list[dict]:
    wd = work_root / "net_partition"
    shutil.rmtree(wd, ignore_errors=True)
    wd.mkdir(parents=True)
    w = NetWorker(wd)
    proxy = None
    try:
        addr = w.start_event.get("addr", "")
        host, port = addr.rsplit(":", 1)
        proxy = ChaosProxy((host, int(port)))
        conn = w.send({"cmd": "connect_standby", "addr": f"127.0.0.1:{proxy.port}"})
        baseline_puts = []
        for pk in range(1, 6):
            r = w.send({"cmd": "put", "pk": pk, "val": pk * 100})
            baseline_puts.append(r)
        cs1 = w.send({"cmd": "checksum"})
        proxy.blackhole = True
        t0 = time.time()
        r6 = w.send({"cmd": "put", "pk": 6, "val": 600})
        wall6 = time.time() - t0
        w.send({"cmd": "partition_witness"})
        r7 = w.send({"cmd": "put", "pk": 7, "val": 700})
        stop = w.send({"cmd": "stop_stream"})
        promo = w.send({"cmd": "promote"})
        open_new = w.send({"cmd": "open_new_primary"})
        new_puts = [w.send({"cmd": "new_put", "pk": pk, "val": pk * 100}) for pk in (8, 9)]
        rpo_lost = 0
        for pk in range(1, 6):
            g = w.send({"cmd": "new_get", "pk": pk})
            if not g.get("found") or int(g.get("val", -1)) != pk * 100:
                rpo_lost += 1
        g8 = w.send({"cmd": "new_get", "pk": 8})
        g9 = w.send({"cmd": "new_get", "pk": 9})
        stale = w.send({"cmd": "stale_probe"})
        verify = w.send({"cmd": "verify"})
        w.send({"cmd": "quit"})
        split_brain = 0 if stale.get("refused") else 1
        obs = {
            "connected": bool(conn.get("ok")),
            "baseline_puts_ok": sum(1 for r in baseline_puts if r.get("ok")),
            "baseline_equal": bool(cs1.get("equal")),
            "baseline_rows": int(cs1.get("pri_rows", -1)),
            "in_doubt_refused": (not r6.get("ok")) and ("sync standby ACK timeout" in str(r6.get("err", ""))),
            "in_doubt_wait_ms": int(r6.get("latency_ms", -1)),
            "in_doubt_wall_s": round(wall6, 2),
            "fenced_refused": (not r7.get("ok")) and ("57P03" in str(r7.get("err", ""))),
            "promo_ok": bool(promo.get("ok")),
            "new_epoch": int(promo.get("new_epoch", -1)),
            "rto_ms": int(promo.get("rto_ms", -1)),
            "new_primary_ok": bool(open_new.get("ok")) and int(open_new.get("epoch", -1)) == 2,
            "new_writes_ok": sum(1 for r in new_puts if r.get("ok")),
            "new_rows_readable": (1 if g8.get("found") and int(g8.get("val", -1)) == 800 else 0)
                                 + (1 if g9.get("found") and int(g9.get("val", -1)) == 900 else 0),
            "rpo_lost": rpo_lost,
            "stale_refused": bool(stale.get("refused")),
            "split_brain_writes": split_brain,
            "verify_pri_ok": bool(verify.get("pri_ok")),
            "verify_syn_ok": bool(verify.get("syn_ok")),
            "verify_ok": bool(verify.get("pri_ok")) and bool(verify.get("syn_ok")),
        }
        exp = {
            "connected": True, "baseline_puts_ok": 5, "baseline_equal": True, "baseline_rows": 5,
            "in_doubt_refused": True, "fenced_refused": True, "promo_ok": True, "new_epoch": 2,
            "rto_ms__min": 0, "rto_ms__max": 30000, "new_primary_ok": True, "new_writes_ok": 2,
            "new_rows_readable": 2, "rpo_lost": 0, "stale_refused": True, "split_brain_writes": 0,
            "verify_ok": True,
        }
        ok, bad = eval_expect(obs, exp)
        return [{
            "name": "net_partition_failover", "group": "network_partition", "scenario": "tcp_proxy_partition",
            "fault": "blackhole partition + witness fencing + promote",
            "expected": exp, "observed": obs, "pass": ok, "mismatches": bad,
        }]
    finally:
        if proxy is not None:
            proxy.close()
        w.close()


def run_net_asym_delay(work_root: Path, direction: str, delay_s: float = 0.12) -> list[dict]:
    wd = work_root / f"net_asym_{direction}"
    shutil.rmtree(wd, ignore_errors=True)
    wd.mkdir(parents=True)
    w = NetWorker(wd)
    proxy = None
    try:
        addr = w.start_event.get("addr", "")
        host, port = addr.rsplit(":", 1)
        proxy = ChaosProxy((host, int(port)))
        conn = w.send({"cmd": "connect_standby", "addr": f"127.0.0.1:{proxy.port}"})
        base_lat = []
        base_ok = 0
        for pk in range(1, 4):
            r = w.send({"cmd": "put", "pk": pk, "val": pk * 100})
            base_ok += 1 if r.get("ok") else 0
            base_lat.append(int(r.get("latency_ms", -1)))
        if direction == "data":
            proxy.delay_down = delay_s
        else:
            proxy.delay_up = delay_s
        del_lat = []
        del_ok = 0
        for pk in range(4, 7):
            r = w.send({"cmd": "put", "pk": pk, "val": pk * 100})
            del_ok += 1 if r.get("ok") else 0
            del_lat.append(int(r.get("latency_ms", -1)))
        proxy.delay_down = 0.0
        proxy.delay_up = 0.0
        cs = w.send({"cmd": "checksum"})
        w.send({"cmd": "quit"})
        obs = {
            "connected": bool(conn.get("ok")),
            "baseline_ok": base_ok, "delayed_ok": del_ok,
            "baseline_max_ms": max(base_lat) if base_lat else -1,
            "delayed_min_ms": min(del_lat) if del_lat else -1,
            "delayed_max_ms": max(del_lat) if del_lat else -1,
            "added_min_ms": (min(del_lat) - max(base_lat)) if (base_lat and del_lat) else -1,
            "rows": int(cs.get("pri_rows", -1)),
            "checksum_equal": bool(cs.get("equal")),
        }
        exp = {
            "connected": True, "baseline_ok": 3, "delayed_ok": 3, "rows": 6, "checksum_equal": True,
            "delayed_min_ms__min": int(delay_s * 1000 * 0.75), "added_min_ms__min": 60,
        }
        ok, bad = eval_expect(obs, exp)
        return [{
            "name": f"net_asym_delay_{direction}", "group": "asymmetric_delay", "scenario": f"tcp_proxy_delay_{direction}",
            "fault": f"{'primary->standby data' if direction == 'data' else 'standby->primary ACK'} path delayed {int(delay_s * 1000)} ms",
            "expected": exp, "observed": obs, "pass": ok, "mismatches": bad,
        }]
    finally:
        if proxy is not None:
            proxy.close()
        w.close()


# ------------------------------------------------------------------ memory pressure (real process)


def pg_startup_packet(user: str = "ysbase") -> bytes:
    params = f"user\0{user}\0database\0ysbase\0\0".encode("utf-8")
    body = struct.pack("!I", 196608) + params
    return struct.pack("!I", len(body) + 4) + body


def pg_simple_query(sql: str) -> bytes:
    payload = sql.encode("utf-8") + b"\0"
    return b"Q" + struct.pack("!I", len(payload) + 4) + payload


def read_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("socket closed")
        buf.extend(chunk)
    return bytes(buf)


def parse_error_code(payload: bytes) -> str:
    pos = 0
    while pos < len(payload):
        ftype = payload[pos]
        pos += 1
        if ftype == 0:
            break
        end = payload.index(b"\0", pos)
        val = payload[pos:end].decode("utf-8", errors="replace")
        pos = end + 1
        if ftype == ord("C"):
            return val
    return ""


def pg_query(sock: socket.socket, sql: str) -> tuple[str | None, list[list[str | None]]]:
    sock.sendall(pg_simple_query(sql))
    err_code = None
    rows: list[list[str | None]] = []
    while True:
        tag = read_exact(sock, 1)
        mlen = struct.unpack("!I", read_exact(sock, 4))[0]
        payload = read_exact(sock, mlen - 4)
        if tag == b"E":
            err_code = parse_error_code(payload)
        elif tag == b"D":
            nf = struct.unpack("!H", payload[:2])[0]
            off = 2
            row: list[str | None] = []
            for _ in range(nf):
                ln = struct.unpack("!i", payload[off:off + 4])[0]
                off += 4
                if ln < 0:
                    row.append(None)
                else:
                    row.append(payload[off:off + ln].decode("utf-8", errors="replace"))
                    off += ln
            rows.append(row)
        elif tag == b"Z":
            break
    return err_code, rows


def run_serve_work_mem_oom(work_root: Path) -> list[dict]:
    proc = subprocess.Popen(
        [str(YSBASED), "serve", "--listen", "127.0.0.1:0"],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
    )
    try:
        addr = None
        t0 = time.time()
        while time.time() - t0 < 10:
            ln = proc.stdout.readline()
            if not ln:
                break
            if ln.startswith("YSBASE_LISTENING "):
                addr = ln.split(" ", 1)[1].strip()
                break
        if not addr:
            raise RuntimeError("ysbased serve did not print YSBASE_LISTENING")
        threading.Thread(target=lambda: [None for _ in proc.stdout], daemon=True).start()
        host, port = addr.rsplit(":", 1)
        s = socket.create_connection((host, int(port)), timeout=10)
        s.settimeout(10)
        s.sendall(pg_startup_packet("ysbase"))
        while True:
            tag = read_exact(s, 1)
            mlen = struct.unpack("!I", read_exact(s, 4))[0]
            _p = read_exact(s, mlen - 4)
            if tag == b"Z":
                break
        e_ddl, _ = pg_query(s, "CREATE TABLE mt (id INT8 PRIMARY KEY, v INT8) MODE CACHE")
        ins_errs = 0
        for i in range(100):
            e_ins, _ = pg_query(s, f"INSERT INTO mt (id, v) VALUES ({i}, 10)")
            if e_ins:
                ins_errs += 1
        _, rows0 = pg_query(s, "SELECT SUM(v) FROM mt")
        sum0 = int(rows0[0][0]) if rows0 else -1
        pg_query(s, "SET work_mem = 1024")
        oom_code, _ = pg_query(s, "UPDATE mt SET v = v + 1")
        _, rows1 = pg_query(s, "SELECT SUM(v) FROM mt")
        sum1 = int(rows1[0][0]) if rows1 else -1
        pg_query(s, "SET work_mem = 4194304")
        e_retry, _ = pg_query(s, "UPDATE mt SET v = v + 1")
        _, rows2 = pg_query(s, "SELECT SUM(v) FROM mt")
        sum2 = int(rows2[0][0]) if rows2 else -1
        alive = proc.poll() is None
        s.sendall(b"X" + struct.pack("!I", 4))
        s.close()
        obs = {
            "ddl_ok": e_ddl is None, "insert_errs": ins_errs, "oom_code": oom_code or "",
            "sum_before": sum0, "sum_after_oom": sum1, "rolled_back": sum0 == sum1 and sum0 > 0,
            "retry_ok": e_retry is None, "sum_after_retry": sum2, "server_alive": alive,
        }
        exp = {"ddl_ok": True, "insert_errs": 0, "oom_code": "53200", "rolled_back": True,
               "retry_ok": True, "sum_after_retry": 1100, "server_alive": True}
        ok, bad = eval_expect(obs, exp)
        return [{
            "name": "serve_work_mem_oom", "group": "memory_pressure", "scenario": "ysbased_serve_pgwire",
            "fault": "SET work_mem=1024 + UPDATE 100 rows (real process)",
            "expected": exp, "observed": obs, "pass": ok, "mismatches": bad,
        }]
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:  # noqa: BLE001
                proc.kill()


def run_sql_mem_inproc() -> list[dict]:
    r = subprocess.run([str(WORKER_EXE), "sql_mem", "1024"], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    obs = json.loads(r.stdout.strip().splitlines()[-1]) if r.stdout.strip() else {"error": r.stderr[-200:]}
    exp = {"ok": True, "oom_code": "53200", "rolled_back": True, "retry_ok": True,
           "sum_before": 1000, "sum_after_oom": 1000, "sum_after_retry": 1100}
    ok, bad = eval_expect(obs, exp)
    return [{
        "name": "sql_work_mem_oom_inproc", "group": "memory_pressure", "scenario": "sql_engine_work_mem",
        "fault": "work_mem=1024 UPDATE 100 rows (in-process)",
        "expected": exp, "observed": obs, "pass": ok, "mismatches": bad,
    }]


# ------------------------------------------------------------------ main


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(OUT_DIR / "m5_t3_chaos.json"))
    args = ap.parse_args()

    t0 = time.time()
    spid3r = find_spid3r()
    ensure_binary(spid3r, SIM_SRC, SIM_EXE)
    ensure_binary(spid3r, WORKER_SRC, WORKER_EXE)
    ensure_binary(spid3r, NET_SRC, NET_EXE)
    ensure_engine(spid3r)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    work_root = ROOT / "build" / "m5_t3"
    shutil.rmtree(work_root, ignore_errors=True)
    work_root.mkdir(parents=True)

    failures: list[str] = []
    all_rows: list[dict] = []

    def add_rows(rows: list[dict]) -> None:
        for r in rows:
            all_rows.append(r)
            if not r["pass"]:
                failures.append(f"{r['name']}: {'; '.join(r.get('mismatches', []))[:300]}")

    # 1. deterministic disk faults + clock skew + memctrl policy
    tg = discover_targets()
    sim_rows = build_sim_rows(tg)
    add_rows(run_disk_and_policy(sim_rows))

    # 2. real kill -9 at every step + mid-operation storms
    add_rows(kill9_steps(work_root))
    add_rows(kill9_storm(work_root, rounds=6))

    # 3. real TCP network partition + asymmetric delay
    add_rows(run_net_partition(work_root))
    add_rows(run_net_asym_delay(work_root, "data", 0.12))
    add_rows(run_net_asym_delay(work_root, "ack", 0.12))

    # 4. memory pressure / OOM (real process + in-process)
    add_rows(run_sql_mem_inproc())
    add_rows(run_serve_work_mem_oom(work_root))

    # 5. report
    groups: dict[str, dict] = {}
    for r in all_rows:
        g = groups.setdefault(r["group"], {"ok": True, "rows": 0, "passed": 0})
        g["rows"] += 1
        if r["pass"]:
            g["passed"] += 1
        else:
            g["ok"] = False
    groups_ok = sum(1 for g in groups.values() if g["ok"])
    rows_passed = sum(1 for r in all_rows if r["pass"])
    kill9_step_rows = [r for r in all_rows if r["group"] == "kill9_steps" and r["name"] != "kill9_steps_control"]
    kill9_storm_rows = [r for r in all_rows if r["group"] == "kill9_storm"]
    disk_rows = [r for r in all_rows if r["group"] == "disk_faults"]
    net_rows = [r for r in all_rows if r["group"] in ("network_partition", "asymmetric_delay")]
    all_ok = len(failures) == 0

    summary = {
        "groups_ok": groups_ok,
        "groups_total": len(groups),
        "rows_total": len(all_rows),
        "rows_passed": rows_passed,
        "disk_fault_rows": len(disk_rows),
        "disk_fault_passed": sum(1 for r in disk_rows if r["pass"]),
        "kill9_step_kills": len(kill9_step_rows),
        "kill9_step_passed": sum(1 for r in kill9_step_rows if r["pass"]),
        "kill9_storm_kills": len(kill9_storm_rows),
        "kill9_storm_passed": sum(1 for r in kill9_storm_rows if r["pass"]),
        "kill9_total_real_kills": len(kill9_step_rows) + len(kill9_storm_rows),
        "network_rows": len(net_rows),
        "network_passed": sum(1 for r in net_rows if r["pass"]),
        "clock_skew_rows": sum(1 for r in all_rows if r["group"] == "clock_skew"),
        "memory_rows": sum(1 for r in all_rows if r["group"] == "memory_pressure"),
    }
    report = {
        "schema": "ysbase.m5_t3_chaos/1",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "duration_s": round(time.time() - t0, 2),
        "host": {
            "os": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "logical_cpus": os.cpu_count(),
        },
        "overall": "PASS" if all_ok else "FAIL",
        "summary": summary,
        "fault_targets": tg,
        "groups": groups,
        "matrix": all_rows,
        "failures": failures,
    }
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"[m5-t3] rows: {rows_passed}/{len(all_rows)} passed across {groups_ok}/{len(groups)} groups")
    print(f"[m5-t3] disk faults: {summary['disk_fault_passed']}/{summary['disk_fault_rows']}  "
          f"kill -9 steps: {summary['kill9_step_passed']}/{summary['kill9_step_kills']}  "
          f"kill -9 storm: {summary['kill9_storm_passed']}/{summary['kill9_storm_kills']}  "
          f"network: {summary['network_passed']}/{summary['network_rows']}")
    for name, g in groups.items():
        print(f"[m5-t3]   {name}: {g['passed']}/{g['rows']} {'OK' if g['ok'] else 'FAIL'}")
    print(f"[m5-t3] report: {out_path.relative_to(ROOT)}")
    if failures:
        for f in failures[:25]:
            print("[m5-t3] FAIL:", f)
        print("M5_T3_CHAOS_FAIL")
        return 1
    print("M5_T3_CHAOS_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
