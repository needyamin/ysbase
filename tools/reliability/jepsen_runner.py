#!/usr/bin/env python3
"""M5-T2 Jepsen/Elle verification evidence runner.

Builds tools/reliability/jepsen_worker.matrix (Spid3r AOT) and drives the M5-T2
workloads (src/sim/jepsen.matrix + history/lin/elle checkers):

  * register linearizability on a single-node durable engine (write/read,
    plus a close+reopen restart mid-history) and on the MVCC shard (write/
    read/cas)
  * list append/read linearizability on the 2-shard 2PC MVCC engine
  * Elle-style list-append transactions under READ COMMITTED and REPEATABLE
    READ on the single-node engine and on a replicated topology with
    partition, fencing and promotion (in-flight txns abort, refused txns are
    not recorded, committed txns replicate synchronously)
  * register and list linearizability across a durable primary + sync standby
    failover (witness lease, fencing epoch 2, promotion, stale-primary probe,
    RPO 0 on the promoted standby)
  * every history is archived under docs/benchmarks/results/reliability/histories/ and
    re-run to confirm it is reproducible byte-for-byte
  * negative controls: corrupted/synthetic histories must be rejected (or
    classified) by the same checkers

Writes docs/benchmarks/results/reliability/m5_t2_jepsen.json and prints
M5_T2_JEPSEN_OK on success.

Usage: python tools/reliability/jepsen_runner.py [--out ...]
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
RUNNER_SRC = ROOT / "tools" / "reliability" / "jepsen_worker.matrix"
RUNNER_EXE = ROOT / "build" / "jepsen_worker.exe"
OUT_DIR = ROOT / "docs" / "benchmarks" / "results" / "reliability"
HIST_DIR = OUT_DIR / "histories"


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


def run_commands(cmds: list[dict], tmp_path: Path) -> dict[int, dict]:
    lines = "\n".join(json.dumps(c) for c in cmds) + "\n"
    tmp_path.write_text(lines, encoding="utf-8")
    r = subprocess.run(
        [str(RUNNER_EXE), str(tmp_path)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=900,
    )
    if r.returncode != 0:
        raise RuntimeError(f"jepsen runner failed rc={r.returncode}: {r.stderr[-400:]} {r.stdout[-400:]}")
    out: dict[int, dict] = {}
    for ln in r.stdout.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        d = json.loads(ln)
        if "id" not in d:
            raise RuntimeError(f"runner line without id: {ln[:200]}")
        out[int(d["id"])] = d
    if len(out) != len(cmds):
        raise RuntimeError(f"runner returned {len(out)} lines for {len(cmds)} commands")
    return out


def canonical_hash(obj) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def strip_result(d: dict) -> dict:
    return {k: v for k, v in d.items() if k not in ("id", "mode", "history", "trace")}


# ------------------------------------------------------------------ workload matrix


def build_specs() -> list[dict]:
    specs: list[dict] = []

    def add(group: str, name: str, spec: dict) -> None:
        specs.append({"group": group, "name": name, "spec": spec})

    for s in range(1, 9):
        add("register_single", f"reg_single_s{s}", {"name": "reg_single", "seed": s, "procs": 3, "ops_per": 6, "max_delay": 3})
    add("register_single", "reg_single_restart5_s1", {"name": "reg_single", "seed": 1, "procs": 3, "ops_per": 6, "max_delay": 3, "restart_at": 5})
    add("register_single", "reg_single_restart9_s2", {"name": "reg_single", "seed": 2, "procs": 3, "ops_per": 6, "max_delay": 3, "restart_at": 9})

    for s in range(1, 7):
        add("register_cas_single", f"reg_cas_s{s}", {"name": "reg_cas", "seed": s, "procs": 3, "ops_per": 6, "max_delay": 3})

    for s in range(1, 9):
        add("list_single", f"list_single_s{s}", {"name": "list_single", "seed": s, "procs": 3, "ops_per": 5, "max_delay": 3})

    for s in range(1, 9):
        add("elle_single_rc", f"elle_single_rc_s{s}", {"name": "elle_single", "seed": s, "iso": "RC", "procs": 3, "txns_per": 5})
        add("elle_single_rr", f"elle_single_rr_s{s}", {"name": "elle_single", "seed": s, "iso": "RR", "procs": 3, "txns_per": 5})

    for s in range(1, 9):
        add("register_repl", f"reg_repl_s{s}", {
            "name": "reg_repl", "seed": s, "procs": 3, "ops_per": 6, "max_delay": 3,
            "failover_step": 12 + (s % 5), "promote_delay": 5,
        })
    for s in range(1, 7):
        add("list_repl", f"list_repl_s{s}", {
            "name": "list_repl", "seed": s, "procs": 3, "ops_per": 5, "max_delay": 3,
            "failover_step": 12 + (s % 5), "promote_delay": 5,
        })
    for s in range(1, 7):
        add("elle_repl_rc", f"elle_repl_rc_s{s}", {
            "name": "elle_repl", "seed": s, "iso": "RC", "procs": 3, "txns_per": 5,
            "failover_step": 14 + (s % 5), "promote_delay": 3,
        })
        add("elle_repl_rr", f"elle_repl_rr_s{s}", {
            "name": "elle_repl", "seed": s, "iso": "RR", "procs": 3, "txns_per": 5,
            "failover_step": 14 + (s % 5), "promote_delay": 3,
        })
    return specs


def check_verdict(d: dict) -> tuple[bool, str]:
    """Returns (ok, reason) for a workload result under its own contract."""
    if not d.get("ok"):
        return False, f"workload ok=false stats={json.dumps(d.get('stats', {}))[:300]}"
    chk = d.get("check", {})
    model = d.get("model", "")
    iso = d.get("iso", "")
    if model in ("register", "list"):
        if not chk.get("ok"):
            return False, f"linearizability check failed: {json.dumps({k: chk.get(k) for k in ('ok', 'checked', 'nodes', 'timeout')})}"
        if chk.get("timeout"):
            return False, "linearizability search timed out"
        return True, "linearizable"
    # Elle
    if iso == "RR":
        if not chk.get("si_ok"):
            return False, f"RR history violates snapshot isolation: {json.dumps({k: chk.get(k) for k in ('g0', 'g1a', 'g1b', 'g1c', 'g_single', 'non_repeatable')})}"
        return True, "si_ok (no G0/G1a/G1b/G1c/G-single/non-repeatable)"
    if not chk.get("ok"):
        return False, f"RC history has core anomaly: {json.dumps({k: chk.get(k) for k in ('g0', 'g1a', 'g1b', 'g1c')})}"
    return True, "core_ok (no G0/G1a/G1b/G1c; G2-item/G-single/non-repeatable allowed at RC)"


# ------------------------------------------------------------------ negative controls


def reg_event(t: str, op: int, proc: int, f: str, seq: int, value=None, result=None, error=None) -> dict:
    e = {"type": t, "op": op, "proc": proc, "f": f, "seq": seq}
    if t == "invoke":
        e["value"] = value if value is not None else 0
    elif t == "ok":
        e["result"] = result
    else:
        e["error"] = error or "fail"
    return e


def elle_tx(tx: int, appends, committed: bool, start: int, end: int, read, read1=None, read2=None, iso="RR") -> dict:
    t = {
        "tx": tx, "proc": 0, "iso": iso, "appends": list(appends), "has_read": True,
        "read": list(read), "committed": committed, "start": start, "end": end,
    }
    if read1 is not None:
        t["read1"] = list(read1)
        t["read2"] = list(read2 if read2 is not None else read)
    return t


def build_negative_controls(specs_by_name: dict[str, dict], results_by_name: dict[str, dict]) -> list[dict]:
    """Each control: {"name","expect": {...}, "spec": {...}}."""
    controls: list[dict] = []

    # 1. Stale read after a completed write (register)
    controls.append({
        "name": "reg_stale_read",
        "expect": {"ok": False},
        "spec": {"kind": "register", "initial": 0, "events": [
            reg_event("invoke", 1, 0, "write", 1, value=5),
            reg_event("ok", 1, 0, "write", 2, result=5),
            reg_event("invoke", 2, 0, "read", 3, value=0),
            reg_event("ok", 2, 0, "read", 4, result=0),
        ]},
    })
    # 2. Impossible CAS success (register)
    controls.append({
        "name": "reg_impossible_cas",
        "expect": {"ok": False},
        "spec": {"kind": "register", "initial": 0, "events": [
            reg_event("invoke", 1, 0, "write", 1, value=5),
            reg_event("ok", 1, 0, "write", 2, result=5),
            reg_event("invoke", 2, 0, "cas", 3, value={"old": 0, "new": 9}),
            reg_event("ok", 2, 0, "cas", 4, result=True),
        ]},
    })
    # 3. Real register history with one read result corrupted
    base_reg = results_by_name["reg_single_s1"]["history"]["events"]
    corrupted = json.loads(json.dumps(base_reg))
    target = next(e for e in corrupted if e["type"] == "ok" and e["f"] == "read")
    target["result"] = 999999999
    controls.append({
        "name": "reg_real_read_corrupted",
        "expect": {"ok": False},
        "spec": {"kind": "register", "initial": 0, "events": corrupted},
    })
    # 4. Real CAS history with one CAS result flipped
    base_cas = results_by_name["reg_cas_s1"]["history"]["events"]
    corrupted_cas = json.loads(json.dumps(base_cas))
    tcas = next(e for e in corrupted_cas if e["type"] == "ok" and e["f"] == "cas")
    tcas["result"] = not tcas["result"]
    # flipping a false->true CAS may be satisfiable on another linearization;
    # flipping true->false with a concurrent reader of the new value is not
    # guaranteed either, so this control only asserts the checker still returns
    # a boolean verdict (recorded, not required to reject).
    controls.append({
        "name": "reg_cas_result_flipped_informational",
        "expect": {},
        "spec": {"kind": "register", "initial": 0, "events": corrupted_cas},
    })
    # 5. List wrong order
    controls.append({
        "name": "list_wrong_order",
        "expect": {"ok": False},
        "spec": {"kind": "list", "events": [
            reg_event("invoke", 1, 0, "append", 1, value=1),
            reg_event("ok", 1, 0, "append", 2, result=True),
            reg_event("invoke", 2, 0, "append", 3, value=2),
            reg_event("ok", 2, 0, "append", 4, result=True),
            reg_event("invoke", 3, 0, "read", 5, value=0),
            reg_event("ok", 3, 0, "read", 6, result=[2, 1]),
        ]},
    })
    # 6. List missing item
    controls.append({
        "name": "list_missing_item",
        "expect": {"ok": False},
        "spec": {"kind": "list", "events": [
            reg_event("invoke", 1, 0, "append", 1, value=1),
            reg_event("ok", 1, 0, "append", 2, result=True),
            reg_event("invoke", 2, 0, "append", 3, value=2),
            reg_event("ok", 2, 0, "append", 4, result=True),
            reg_event("invoke", 3, 0, "read", 5, value=0),
            reg_event("ok", 3, 0, "read", 6, result=[1]),
        ]},
    })
    # 7. Real list history with a phantom item appended to one read result
    base_list = results_by_name["list_single_s1"]["history"]["events"]
    corrupted_list = json.loads(json.dumps(base_list))
    treads = [e for e in corrupted_list if e["type"] == "ok" and e["f"] == "read"]
    treads[-1]["result"] = list(treads[-1]["result"]) + [999999999]
    controls.append({
        "name": "list_real_read_phantom_item",
        "expect": {"ok": False},
        "spec": {"kind": "list", "events": corrupted_list},
    })
    # 8. Real RR Elle history unmodified -> positive control (si_ok)
    base_elle = results_by_name["elle_single_rr_s1"]["history"]["txs"]
    controls.append({
        "name": "elle_real_rr_clean_positive",
        "expect": {"ok": True, "si_ok": True},
        "spec": {"kind": "elle", "txs": json.loads(json.dumps(base_elle))},
    })
    # 9. Injected G1a: a committed tx reads an item appended by an aborted tx
    g1a = json.loads(json.dumps(base_elle))
    aborted_items = [it for t in g1a if not t["committed"] for it in t["appends"]]
    comm_reader = next(t for t in g1a if t["committed"] and t["has_read"])
    if aborted_items:
        item = aborted_items[0]
        comm_reader["read"] = list(comm_reader["read"]) + [item]
        if "read1" in comm_reader:
            comm_reader["read1"] = list(comm_reader["read1"]) + [item]
            comm_reader["read2"] = list(comm_reader["read2"]) + [item]
        controls.append({
            "name": "elle_injected_g1a_aborted_read",
            "expect": {"ok": False, "g1a_min": 1},
            "spec": {"kind": "elle", "txs": g1a},
        })
    # 10. Injected non-repeatable read on a read-twice committed tx
    nr_tx = next((t for t in base_elle if t["committed"] and "read1" in t), None)
    if nr_tx is not None:
        nrh = json.loads(json.dumps(base_elle))
        tx2 = next(t for t in nrh if t["tx"] == nr_tx["tx"])
        tx2["read2"] = list(tx2["read2"]) + [888888888]
        tx2["read"] = list(tx2["read2"])
        controls.append({
            "name": "elle_injected_non_repeatable",
            "expect": {"si_ok": False, "non_repeatable_min": 1},
            "spec": {"kind": "elle", "txs": nrh},
        })
    # 11. Synthetic G2-item (write skew): allowed by SI, forbidden by serializability
    controls.append({
        "name": "elle_synthetic_g2_write_skew",
        "expect": {"ok": True, "si_ok": True, "g2_item_min": 1, "serializable_ok": False},
        "spec": {"kind": "elle", "txs": [
            elle_tx(1, [10], True, 1, 4, []),
            elle_tx(2, [20], True, 2, 3, []),
        ]},
    })
    # 12. Synthetic G-single (read skew)
    controls.append({
        "name": "elle_synthetic_g_single",
        "expect": {"ok": True, "si_ok": False, "g_single_min": 1, "non_repeatable_min": 1},
        "spec": {"kind": "elle", "txs": [
            elle_tx(1, [20], True, 1, 4, [10], read1=[], read2=[10], iso="RC"),
            elle_tx(2, [10], True, 2, 3, [], iso="RC"),
        ]},
    })
    # 13. Synthetic G1c circular write-read
    controls.append({
        "name": "elle_synthetic_g1c",
        "expect": {"ok": False, "g1c_min": 1},
        "spec": {"kind": "elle", "txs": [
            elle_tx(1, [10], True, 1, 4, [20]),
            elle_tx(2, [20], True, 2, 3, [10]),
        ]},
    })
    return controls


def evaluate_control(control: dict, res: dict) -> tuple[bool, str]:
    exp = control["expect"]
    if not exp:
        return True, "informational"
    for key, val in exp.items():
        if key.endswith("_min"):
            k = key[:-4]
            if int(res.get(k, 0)) < int(val):
                return False, f"{k}={res.get(k)} < {val}"
        else:
            if bool(res.get(key)) != bool(val):
                return False, f"{key}={res.get(key)} expected {val}"
    return True, "matched"


# ------------------------------------------------------------------ main


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(OUT_DIR / "m5_t2_jepsen.json"))
    args = ap.parse_args()

    t0 = time.time()
    spid3r = find_spid3r()
    ensure_runner(spid3r)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    HIST_DIR.mkdir(parents=True, exist_ok=True)
    tmp_script = ROOT / "build" / "jepsen_script.jsonl"
    tmp_script.parent.mkdir(parents=True, exist_ok=True)

    failures: list[str] = []
    specs = build_specs()

    def fail(msg: str) -> None:
        failures.append(msg)

    # ------------------------------------------------------------------
    # 1. Run every workload spec twice (original + duplicate for determinism).
    # ------------------------------------------------------------------
    cmds: list[dict] = []
    for idx, item in enumerate(specs):
        item["id"] = idx
        cmds.append({"id": idx, "mode": "run", "spec": item["spec"]})
    dup_base = len(specs)
    for idx, item in enumerate(specs):
        item["dup_id"] = dup_base + idx
        cmds.append({"id": dup_base + idx, "mode": "run", "spec": item["spec"]})
    results = run_commands(cmds, tmp_script)

    groups: dict[str, dict] = {}
    results_by_name: dict[str, dict] = {}
    determinism_checks = 0
    determinism_passed = 0
    archived: list[dict] = []
    anomaly_totals = {"RC": {}, "RR": {}}
    failover_stats = {
        "histories": 0, "split_brain_writes": 0, "rpo_lost": 0,
        "fenced_after_promote_all": True, "new_epoch_all_2": True,
        "rto_ms": [], "refused": 0, "failover_aborted": 0, "shipped": 0,
        "promo_ok_all": True, "buffered": 0,
    }

    for item in specs:
        name = item["name"]
        group = item["group"]
        d = results[item["id"]]
        dd = results[item["dup_id"]]
        results_by_name[name] = d
        g = groups.setdefault(group, {"ok": True, "histories": 0, "passed": 0, "details": [], "totals": {}})
        g["histories"] += 1

        verdict_ok, verdict_reason = check_verdict(d)
        same_history = json.dumps(d.get("history"), sort_keys=True) == json.dumps(dd.get("history"), sort_keys=True)
        same_meta = strip_result(d) == strip_result(dd)
        deterministic = same_history and same_meta
        determinism_checks += 1
        if deterministic:
            determinism_passed += 1
        else:
            verdict_ok = False
            verdict_reason = "non-deterministic re-run (history differs)"
        if not verdict_ok:
            fail(f"{name}: {verdict_reason}")
        else:
            g["passed"] += 1
        if not verdict_ok:
            g["ok"] = False

        chk = d.get("check", {})
        st = d.get("stats", {})
        hist_obj = d.get("history", {})
        hsha = canonical_hash(hist_obj)
        rel_file = f"docs/benchmarks/results/reliability/histories/m5_t2_{name}.json"
        archive = {
            "schema": "ysbase.m5_t2_history/1",
            "name": name,
            "scenario": d.get("scenario"),
            "group": group,
            "topology": d.get("topology"),
            "model": d.get("model"),
            "iso": d.get("iso"),
            "seed": d.get("seed"),
            "spec": item["spec"],
            "verdict": {"ok": bool(d.get("ok")), "reason": verdict_reason},
            "check": chk,
            "stats": st,
            "history_sha256": hsha,
            "history": hist_obj,
        }
        (ROOT / rel_file).write_text(json.dumps(archive, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        # verify the archived file reads back to the same history hash
        back = json.loads((ROOT / rel_file).read_text(encoding="utf-8"))
        archive_ok = canonical_hash(back.get("history")) == hsha and back.get("history_sha256") == hsha
        if not archive_ok:
            fail(f"{name}: archived history hash mismatch")
        archived.append({
            "name": name, "group": group, "file": rel_file, "history_sha256": hsha,
            "archived_ok": archive_ok, "events": len(hist_obj.get("events", [])), "txs": len(hist_obj.get("txs", [])),
        })

        # per-group totals
        tot = g["totals"]
        for k in ("ok_ops", "fail_ops", "committed", "aborted", "refused", "failover_aborted", "shipped", "buffered"):
            if k in st:
                tot[k] = tot.get(k, 0) + int(st.get(k, 0))
        if "rto_ms" in st:
            tot.setdefault("rto_ms_max", 0)
            tot["rto_ms_max"] = max(tot["rto_ms_max"], int(st["rto_ms"]))

        # anomaly class totals for Elle
        if d.get("model") == "elle" and d.get("iso") in anomaly_totals:
            at = anomaly_totals[d["iso"]]
            for k in ("g0", "g1a", "g1b", "g1c", "g_single", "g2_item", "non_repeatable"):
                at[k] = at.get(k, 0) + int(chk.get(k, 0))

        # failover aggregates
        if d.get("topology") == "repl":
            failover_stats["histories"] += 1
            failover_stats["split_brain_writes"] += int(st.get("split_brain_writes", 0))
            failover_stats["rpo_lost"] += int(st.get("rpo_lost", 0))
            failover_stats["refused"] += int(st.get("refused", 0))
            failover_stats["failover_aborted"] += int(st.get("failover_aborted", 0))
            failover_stats["shipped"] += int(st.get("shipped", 0))
            failover_stats["buffered"] += int(st.get("buffered", 0))
            if not bool(st.get("fenced_after_promote", st.get("fenced_old_primary_probe", False))):
                failover_stats["fenced_after_promote_all"] = False
            if int(st.get("new_epoch", 0)) != 2:
                failover_stats["new_epoch_all_2"] = False
            if "promo_ok" in st and not bool(st.get("promo_ok")):
                failover_stats["promo_ok_all"] = False
            if "rto_ms" in st:
                failover_stats["rto_ms"].append(int(st["rto_ms"]))

        detail = {
            "name": name, "seed": d.get("seed"), "ok": verdict_ok, "reason": verdict_reason,
            "deterministic": deterministic, "history_file": rel_file, "history_sha256": hsha,
            "archived_ok": archive_ok,
            "check": {k: chk.get(k) for k in ("ok", "si_ok", "serializable_ok", "checked", "nodes", "timeout", "txs", "committed", "aborted", "g0", "g1a", "g1b", "g1c", "g_single", "g2_item", "non_repeatable") if k in chk},
            "stats": {k: st.get(k) for k in (
                "steps", "ok_ops", "fail_ops", "writes", "reads", "appends_ok", "appends_fail", "cas_true", "cas_false",
                "restarts", "committed", "aborted", "refused", "failover_aborted", "shipped", "buffered",
                "failed_over", "promoted", "promo_ok", "new_epoch", "rto_ms", "fenced_after_promote",
                "fenced_old_primary_probe", "split_brain_writes", "rpo_lost", "rpo_order_ok",
                "expected_items", "actual_items", "other_errs", "final_value", "last_write_val",
            ) if k in st},
        }
        g["details"].append(detail)

    # ------------------------------------------------------------------
    # 2. Negative controls (same checkers must reject corrupted histories).
    # ------------------------------------------------------------------
    controls = build_negative_controls({s["name"]: s["spec"] for s in specs}, results_by_name)
    ccmds = [{"id": i, "mode": "check", "spec": c["spec"]} for i, c in enumerate(controls)]
    cresults = run_commands(ccmds, tmp_script)
    negative: list[dict] = []
    neg_passed = 0
    for i, c in enumerate(controls):
        r = cresults[i]
        ok, why = evaluate_control(c, r)
        if ok:
            neg_passed += 1
        else:
            fail(f"negative control {c['name']}: {why}")
        negative.append({
            "name": c["name"], "passed": ok, "detail": why, "expect": c["expect"],
            "result": {k: r.get(k) for k in ("ok", "si_ok", "serializable_ok", "checked", "nodes", "timeout", "g0", "g1a", "g1b", "g1c", "g_single", "g2_item", "non_repeatable") if k in r},
        })

    # ------------------------------------------------------------------
    # 3. Report
    # ------------------------------------------------------------------
    groups_ok = sum(1 for g in groups.values() if g["ok"])
    archived_ok = sum(1 for a in archived if a["archived_ok"])
    lin_histories = sum(1 for d in results_by_name.values() if d.get("model") in ("register", "list"))
    elle_histories = sum(1 for d in results_by_name.values() if d.get("model") == "elle")
    failover_histories = failover_stats["histories"]
    all_ok = len(failures) == 0

    # write history index
    index = {
        "schema": "ysbase.m5_t2_history_index/1",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "count": len(archived),
        "histories": archived,
    }
    (HIST_DIR / "index.json").write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    report = {
        "schema": "ysbase.m5_t2_jepsen/1",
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
            "groups_ok": groups_ok,
            "groups_total": len(groups),
            "histories_total": len(specs),
            "histories_passed": sum(g["passed"] for g in groups.values()),
            "linearizability_histories": lin_histories,
            "elle_histories": elle_histories,
            "failover_histories": failover_histories,
            "determinism_checks": determinism_checks,
            "determinism_passed": determinism_passed,
            "archive_files": len(archived),
            "archive_verified": archived_ok,
            "negative_controls_total": len(controls),
            "negative_controls_passed": neg_passed,
        },
        "anomaly_classes": anomaly_totals,
        "failover": {
            "histories": failover_stats["histories"],
            "split_brain_writes": failover_stats["split_brain_writes"],
            "rpo_lost": failover_stats["rpo_lost"],
            "fenced_after_promote_all": failover_stats["fenced_after_promote_all"],
            "new_epoch_all_2": failover_stats["new_epoch_all_2"],
            "promo_ok_all": failover_stats["promo_ok_all"],
            "rto_ms_min": min(failover_stats["rto_ms"]) if failover_stats["rto_ms"] else None,
            "rto_ms_max": max(failover_stats["rto_ms"]) if failover_stats["rto_ms"] else None,
            "rto_ms_values": failover_stats["rto_ms"],
            "refused": failover_stats["refused"],
            "failover_aborted": failover_stats["failover_aborted"],
            "shipped": failover_stats["shipped"],
            "buffered": failover_stats["buffered"],
        },
        "negative_controls": negative,
        "groups": groups,
        "failures": failures,
    }
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    s = report["summary"]
    print(f"[m5-t2] histories: {s['histories_passed']}/{s['histories_total']} passed ({lin_histories} linearizability, {elle_histories} Elle)")
    print(f"[m5-t2] groups: {s['groups_ok']}/{s['groups_total']}")
    print(f"[m5-t2] determinism: {s['determinism_passed']}/{s['determinism_checks']} re-runs identical")
    print(f"[m5-t2] archives: {s['archive_verified']}/{s['archive_files']} verified under docs/benchmarks/results/reliability/histories/")
    print(f"[m5-t2] negative controls: {s['negative_controls_passed']}/{s['negative_controls_total']}")
    fo = report["failover"]
    print(f"[m5-t2] failover: {fo['histories']} histories, split_brain_writes={fo['split_brain_writes']}, rpo_lost={fo['rpo_lost']}, "
          f"fenced_all={fo['fenced_after_promote_all']}, epoch2_all={fo['new_epoch_all_2']}, rto_ms=[{fo['rto_ms_min']}..{fo['rto_ms_max']}], "
          f"refused={fo['refused']}, failover_aborted={fo['failover_aborted']}")
    ac = report["anomaly_classes"]
    print(f"[m5-t2] anomaly classes RC: {ac['RC']}")
    print(f"[m5-t2] anomaly classes RR: {ac['RR']}")
    print(f"[m5-t2] report: {out_path.relative_to(ROOT)}")
    if failures:
        for f in failures[:20]:
            print("[m5-t2] FAIL:", f)
        print("M5_T2_JEPSEN_FAIL")
        return 1
    print("M5_T2_JEPSEN_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
