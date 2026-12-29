#!/usr/bin/env python3
"""M5-T5 continuous fuzzing runner.

Drives six AOT fuzz workers (tools/reliability/fuzz_worker.matrix) concurrently, one per
target: sql (lexer -> parser -> planner -> explain -> partition pruner), wal
(real wal_scan on mutated WAL files), page (real segment_open / scan_all_rows /
lookup_pk on mutated 16 KiB-page segments), bloom (real bloom_deserialize +
may_contain), pgwire (real wr_read_msg + wr_read_cstr over loopback TCP) and
resp (real RespConn.read_command over loopback TCP).

Each worker loads the seed corpus (tests/fuzz_corpus/<target>/) plus the evolved
corpus (docs/benchmarks/results/reliability/fuzz/corpus/<target>/), replays every entry
against the signature recorded in index.tsv, then mutates (CRC repair for
wal/page/bloom), records outcome signatures, saves inputs that produce a new
signature as new corpus entries, and reports runtime faults (caught exceptions
inside a target executor) as findings. This runner samples RSS / fds / threads
per worker, merges new corpus entries into index.tsv + index.json (sha256
manifest), archives crash/hang inputs, and writes stage evidence:

  docs/benchmarks/results/reliability/fuzz/<stage>.json

Stages:
  smoke   harness check (default 120 s; not release evidence)
  24h     release gate rung: >= 86,400 s contiguous per release on CI hardware

Usage:
  python tools/reliability/fuzz_runner.py run --stage smoke --duration-s 600
  python tools/reliability/fuzz_runner.py run --stage 24h
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import soak_runner as soakrun  # noqa: E402

OUT_DIR = ROOT / "docs" / "benchmarks" / "results" / "reliability" / "fuzz"
SEED_ROOT = ROOT / "tests" / "fuzz_corpus"
EXE_SUFFIX = ".exe" if os.name == "nt" else ""
WORKER_SRC = ROOT / "tools" / "reliability" / "fuzz_worker.matrix"
WORKER_EXE = ROOT / "build" / f"fuzz_worker{EXE_SUFFIX}"
SEEDGEN_SRC = ROOT / "tools" / "reliability" / "fuzz_seedgen.matrix"
SEEDGEN_EXE = ROOT / "build" / f"fuzz_seedgen{EXE_SUFFIX}"

TARGETS = ["sql", "wal", "page", "bloom", "pgwire", "resp", "columnar", "raft"]
STAGES = {
    "smoke": {"required_s": 0, "ladder": False, "default_s": 120},
    "24h": {"required_s": 86400, "ladder": True, "default_s": 86400},
}
RSS_DRIFT_PCT_MAX = 10.0
RSS_ABS_KIB_MAX = 8192.0
RSS_PEAK_DELTA_KIB_MAX = 16384.0
RSS_RULE = (
    "pass if (drift_pct <= 10% or abs_delta <= 8 MiB) and (peak - baseline <= 16 MiB); "
    "the absolute tolerance covers allocator working-set oscillation of small workers "
    "(e.g. resp allocates transient buffers for mutated length fields up to the 8 MiB bulk cap)"
)


def rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(p)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_seeds(spid3r: Path) -> None:
    missing = []
    for t in TARGETS:
        d = SEED_ROOT / t
        if not d.is_dir() or not any(p.is_file() for p in d.iterdir()):
            missing.append(t)
    if not missing:
        return
    soakrun.ensure_binary(spid3r, SEEDGEN_SRC, SEEDGEN_EXE)
    for t in missing:
        (SEED_ROOT / t).mkdir(parents=True, exist_ok=True)
    r = subprocess.run([str(SEEDGEN_EXE), rel(SEED_ROOT)], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    if r.returncode != 0 or "M5_FUZZ_SEEDGEN_OK" not in r.stdout:
        raise RuntimeError(f"seedgen failed: {r.stdout}\n{r.stderr}")


def median_of(samples: list[dict], key: str, lo_pct: float, hi_pct: float) -> float:
    n = len(samples)
    if n == 0:
        return 0.0
    lo = int(n * lo_pct / 100.0)
    hi = int(n * hi_pct / 100.0)
    if hi <= lo:
        hi = min(n, lo + 1)
    if lo >= n:
        lo = n - 1
        hi = n
    vals = [float(samples[i][key]) for i in range(lo, hi)]
    return statistics.median(vals) if vals else 0.0


def rss_stats(samples: list[dict]) -> dict:
    if not samples:
        return {"baseline_kib": 0.0, "final_kib": 0.0, "peak_kib": 0.0, "drift_pct": 0.0, "abs_delta_kib": 0.0}
    base = median_of(samples, "rss_kib", 20.0, 50.0)
    final = median_of(samples, "rss_kib", 90.0, 100.0)
    peak = float(max(int(s["rss_kib"]) for s in samples))
    drift = ((final - base) / base * 100.0) if base > 0 else 0.0
    return {
        "baseline_kib": round(base, 1),
        "final_kib": round(final, 1),
        "peak_kib": peak,
        "drift_pct": round(drift, 3),
        "abs_delta_kib": round(final - base, 1),
    }


def count_stats(samples: list[dict], key: str) -> dict:
    if not samples:
        return {"start": 0, "end": 0, "max": 0}
    return {
        "start": int(samples[0][key]),
        "end": int(samples[-1][key]),
        "max": int(max(int(s[key]) for s in samples)),
    }


def merge_index(evolved_root: Path, stage: str, targets: list[str]) -> dict:
    """Merge new_entries.tsv rows into <target>/index.tsv + index.json with sha256."""
    out = {}
    for t in targets:
        ev = evolved_root / t
        ev.mkdir(parents=True, exist_ok=True)
        index_tsv = ev / "index.tsv"
        rows: dict[str, dict] = {}
        if index_tsv.is_file():
            for ln in index_tsv.read_text(encoding="utf-8").splitlines():
                f = ln.split("\t")
                if len(f) >= 7:
                    rows[f[0]] = {"fnv": f[0], "sig": f[1], "sha256": f[2], "size": int(f[3]),
                                  "origin": f[4], "iter": int(f[5]), "stage": f[6]}
        new_file = WORK_ROOT_GLOBAL / t / "new_entries.tsv"
        added = 0
        if new_file.is_file():
            for ln in new_file.read_text(encoding="utf-8").splitlines():
                f = ln.split("\t")
                if len(f) < 5:
                    continue
                fnv, sig, size_s, origin, iter_s = f[0], f[1], f[2], f[3], f[4]
                fp = ev / f"{fnv}.bin"
                if not fp.is_file():
                    continue
                if fnv in rows:
                    continue
                rows[fnv] = {
                    "fnv": fnv, "sig": sig, "sha256": sha256_file(fp), "size": fp.stat().st_size,
                    "origin": origin, "iter": int(iter_s), "stage": stage,
                }
                added += 1
        # adopt unindexed files (e.g. worker crashed before flushing new_entries.tsv)
        for fp in sorted(ev.glob("*.bin")):
            fnv = fp.stem
            if fnv not in rows:
                rows[fnv] = {"fnv": fnv, "sig": "", "sha256": sha256_file(fp), "size": fp.stat().st_size,
                             "origin": "unindexed", "iter": 0, "stage": stage}
                added += 1
        ordered = [rows[k] for k in sorted(rows.keys())]
        tsv_lines = [
            f"{r['fnv']}\t{r['sig']}\t{r['sha256']}\t{r['size']}\t{r['origin']}\t{r['iter']}\t{r['stage']}"
            for r in ordered
        ]
        index_tsv.write_text("\n".join(tsv_lines) + ("\n" if tsv_lines else ""), encoding="utf-8")
        manifest_src = "\n".join(f"{r['fnv']} {r['sha256']}" for r in ordered)
        manifest_sha = hashlib.sha256(manifest_src.encode("utf-8")).hexdigest()
        total_bytes = sum(r["size"] for r in ordered)
        out[t] = {"entries": len(ordered), "bytes": total_bytes, "added": added, "manifest_sha256": manifest_sha}
    idx_json = {
        "schema": "ysbase.m5_t5_corpus/1",
        "updated_at_utc": soakrun.utc_now(),
        "stage": stage,
        "targets": out,
    }
    (evolved_root / "index.json").write_text(json.dumps(idx_json, indent=2) + "\n", encoding="utf-8")
    return out


WORK_ROOT_GLOBAL = ROOT / "bench_tmp" / "m5_fuzz"


def run_stage(args) -> int:
    stage = args.stage
    if stage not in STAGES:
        print(f"unknown stage {stage}")
        return 2
    st = STAGES[stage]
    duration_s = int(args.duration_s) if args.duration_s is not None else int(st["default_s"])
    if stage == "24h" and duration_s < 0:
        duration_s = 86400
    max_iters = int(args.max_iters)
    max_new = int(args.max_new)
    seed = int(args.seed)
    targets = [t.strip() for t in args.targets.split(",") if t.strip()]
    for t in targets:
        if t not in TARGETS:
            print(f"unknown target {t}")
            return 2

    spid3r = soakrun.find_spid3r()
    soakrun.ensure_binary(spid3r, WORKER_SRC, WORKER_EXE)
    ensure_seeds(spid3r)

    global WORK_ROOT_GLOBAL
    work_root = Path(args.work_root) if args.work_root else (WORK_ROOT_GLOBAL / stage)
    WORK_ROOT_GLOBAL = work_root
    evolved_root = Path(args.evolved_dir) if args.evolved_dir else (OUT_DIR / "corpus")
    out_path = Path(args.out) if args.out else (OUT_DIR / f"{stage}.json")
    work_root.mkdir(parents=True, exist_ok=True)
    evolved_root.mkdir(parents=True, exist_ok=True)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    sampler = soakrun.ProcSampler()
    started_utc = soakrun.utc_now()
    t0 = time.monotonic()
    procs: dict[str, dict] = {}
    for idx, t in enumerate(targets):
        work_t = work_root / t
        if work_t.exists():
            shutil.rmtree(work_t)
        work_t.mkdir(parents=True, exist_ok=True)
        ev_t = evolved_root / t
        ev_t.mkdir(parents=True, exist_ok=True)
        out_t = work_t / "out.json"
        cmd = [
            str(WORKER_EXE), t, rel(SEED_ROOT / t), rel(ev_t), rel(work_t), rel(out_t),
            str(seed + idx), str(duration_s), str(max_iters), str(max_new),
        ]
        p = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        procs[t] = {"p": p, "out": out_t, "work": work_t, "ev": ev_t, "samples": [], "cmd": cmd, "killed": False}
    print(f"[fuzz {stage}] started {len(targets)} workers duration_s={duration_s} max_iters={max_iters} seed={seed}", flush=True)

    # adaptive sampling: <= ~2000 samples per target per run
    sample_s = float(args.sample_s) if args.sample_s else 1.0
    if duration_s > 0 and duration_s / sample_s > 2000:
        sample_s = duration_s / 2000.0
    timeout_s = (duration_s + 180.0) if duration_s > 0 else (max_iters * 0.25 + 180.0)
    sample_next = t0
    last_print = t0
    while True:
        now = time.monotonic()
        alive = [t for t, d in procs.items() if d["p"].poll() is None]
        if not alive:
            break
        if now - t0 > timeout_s:
            for t in alive:
                procs[t]["killed"] = True
                try:
                    procs[t]["p"].kill()
                except OSError:
                    pass
            break
        if now >= sample_next:
            elapsed = now - t0
            for t in alive:
                ps = sampler.sample(procs[t]["p"].pid)
                if ps is not None:
                    procs[t]["samples"].append({
                        "t_ms": int(elapsed * 1000), "rss_kib": ps["rss_kib"],
                        "fds": ps["fds"], "threads": ps["threads"],
                    })
            sample_next = now + sample_s
        if now - last_print >= 15.0:
            parts = []
            for t in targets:
                d = procs[t]
                if d["p"].poll() is None:
                    s = d["samples"][-1] if d["samples"] else None
                    parts.append(f"{t}:{s['rss_kib'] // 1024 if s else 0}MiB")
                else:
                    parts.append(f"{t}:done")
            print(f"[fuzz {stage}] t={now - t0:6.1f}s " + " ".join(parts), flush=True)
            last_print = now
        time.sleep(0.05)

    # collect
    target_ev: dict[str, dict] = {}
    crashes: list[dict] = []
    hangs: list[dict] = []
    total_iters = 0
    total_faults = 0
    total_replay_diff = 0
    total_pair_fail = 0
    total_pair_waits = 0
    for t in targets:
        d = procs[t]
        p = d["p"]
        out_txt = ""
        try:
            out_txt = p.stdout.read() if p.stdout else ""
        except Exception:  # noqa: BLE001
            pass
        rc = p.returncode
        tail = [ln for ln in out_txt.strip().splitlines()[-3:]]
        ev = None
        if d["out"].is_file():
            try:
                ev = json.loads(d["out"].read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                ev = None
        samples = d["samples"]
        if d["killed"]:
            hangs.append({"target": t, "worker_exit": rc, "tail": tail})
        if ev is None:
            # worker died before writing evidence: archive last captured input
            cur = d["work"] / "current.bin"
            meta = d["work"] / "current.meta"
            meta_txt = meta.read_text(encoding="utf-8", errors="replace") if meta.is_file() else ""
            art = None
            if cur.is_file():
                crash_dir = out_path.parent / "crashes"
                crash_dir.mkdir(parents=True, exist_ok=True)
                data = cur.read_bytes()
                h = hashlib.sha256(data).hexdigest()[:12]
                art = crash_dir / f"{stage}_{t}_{h}.bin"
                art.write_bytes(data)
                (crash_dir / f"{stage}_{t}_{h}.meta").write_text(meta_txt, encoding="utf-8")
            crashes.append({"target": t, "worker_exit": rc, "tail": tail, "artifact": rel(art) if art else None, "meta": meta_txt.strip()})
            target_ev[t] = {
                "ok": False, "worker_exit": rc, "worker_output_tail": tail, "evidence_missing": True,
                "samples": samples, "rss": rss_stats(samples),
            }
            continue
        outcomes = ev.get("outcomes", {})
        top = sorted(outcomes.items(), key=lambda kv: -kv[1])[:16]
        ok = (
            rc == 0
            and int(ev.get("runtime_faults", 1)) == 0
            and int(ev.get("replay_sig_diff", 1)) == 0
            and int(ev.get("pair_failures", 0)) == 0
            and int(ev.get("iterations", 0)) > 0
            and not d["killed"]
        )
        rss = rss_stats(samples)
        target_ev[t] = {
            "ok": ok,
            "worker_exit": rc,
            "worker_output_tail": tail,
            "duration_ms": ev.get("duration_ms"),
            "iterations": ev.get("iterations"),
            "ops_per_s": round(float(ev.get("ops_per_s", 0.0)), 2),
            "corpus_seed": ev.get("corpus_seed"),
            "corpus_evolved": ev.get("corpus_evolved"),
            "corpus_replayed": ev.get("corpus_replayed"),
            "replay_sig_diff": ev.get("replay_sig_diff"),
            "replay_faults": ev.get("replay_faults"),
            "signatures_seen": ev.get("signatures_seen"),
            "new_signatures": ev.get("new_signatures"),
            "corpus_added": ev.get("corpus_added"),
            "corpus_capped": ev.get("corpus_capped"),
            "runtime_faults": ev.get("runtime_faults"),
            "pair_waits": ev.get("pair_waits", 0),
            "pair_failures": ev.get("pair_failures", 0),
            "outcomes_top": [[str(k), int(v)] for k, v in top],
            "outcomes_other": ev.get("outcomes_other", 0),
            "gc": ev.get("gc", {}),
            "load_ms": ev.get("load_ms"),
            "replay_ms": ev.get("replay_ms"),
            "fuzz_ms": ev.get("fuzz_ms"),
            "rss": rss,
            "fds": count_stats(samples, "fds"),
            "threads": count_stats(samples, "threads"),
            "samples": samples,
        }
        total_iters += int(ev.get("iterations", 0))
        total_faults += int(ev.get("runtime_faults", 0))
        total_replay_diff += int(ev.get("replay_sig_diff", 0))
        total_pair_fail += int(ev.get("pair_failures", 0))
        total_pair_waits += int(ev.get("pair_waits", 0))

    wall_s = time.monotonic() - t0
    ended_utc = soakrun.utc_now()
    corpus_summary = merge_index(evolved_root, stage, targets)
    corpus_entries_added = sum(int(corpus_summary[t]["added"]) for t in targets)

    all_targets_ok = all(target_ev.get(t, {}).get("ok") for t in targets) and len(targets) == len(TARGETS)
    rss_fail = []
    for t in targets:
        r = target_ev.get(t, {}).get("rss", {})
        if not r:
            continue
        rel_ok = float(r.get("drift_pct", 0.0)) <= RSS_DRIFT_PCT_MAX
        abs_ok = float(r.get("abs_delta_kib", 0.0)) <= RSS_ABS_KIB_MAX
        peak_ok = (float(r.get("peak_kib", 0.0)) - float(r.get("baseline_kib", 0.0))) <= RSS_PEAK_DELTA_KIB_MAX
        if not ((rel_ok or abs_ok) and peak_ok):
            rss_fail.append(t)
    gates = {
        "targets_complete": len(targets) == len(TARGETS),
        "all_targets_ok": bool(all_targets_ok),
        "no_runtime_faults": total_faults == 0,
        "no_crashes": len(crashes) == 0,
        "no_hangs": len(hangs) == 0,
        "no_replay_sig_diff": total_replay_diff == 0,
        "no_pair_failures": total_pair_fail == 0,
        "rss_bounded": len(rss_fail) == 0,
        "corpus_indexed": all(corpus_summary[t]["entries"] >= 0 for t in targets),
    }
    failed = [k for k, v in gates.items() if not v]
    evidence = {
        "schema": "ysbase.m5_t5_fuzz_stage/1",
        "stage": stage,
        "ladder": bool(st["ladder"]),
        "required_s": int(st["required_s"]),
        "started_utc": started_utc,
        "ended_utc": ended_utc,
        "wall_s": round(wall_s, 2),
        "duration_s": round(wall_s, 2),
        "contiguous": len(hangs) == 0 and len(crashes) == 0,
        "params": {
            "duration_s": duration_s, "max_iters": max_iters, "max_new": max_new,
            "seed": seed, "targets": targets, "sample_s": sample_s,
        },
        "thresholds": {
            "rss_drift_pct": RSS_DRIFT_PCT_MAX, "rss_abs_kib": RSS_ABS_KIB_MAX,
            "rss_peak_delta_kib": RSS_PEAK_DELTA_KIB_MAX, "rss_rule": RSS_RULE,
        },
        "host": soakrun.host_info(),
        "targets": target_ev,
        "totals": {
            "targets_run": len(targets),
            "iterations": total_iters,
            "runtime_faults": total_faults,
            "replay_sig_diff": total_replay_diff,
            "pair_waits": total_pair_waits,
            "pair_failures": total_pair_fail,
            "crashes": len(crashes),
            "hangs": len(hangs),
            "corpus_entries_added": corpus_entries_added,
            "ops_per_s": round(sum(float(target_ev[t].get("ops_per_s", 0.0)) for t in targets), 2),
        },
        "corpus": {
            "dir": rel(evolved_root),
            "targets": corpus_summary,
        },
        "crashes": crashes,
        "hangs": hangs,
        "gates": gates,
        "failed_gates": failed,
        "all_pass": len(failed) == 0,
        "verdict": "PASS" if len(failed) == 0 else "FAIL",
    }
    out_path.write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    for t in targets:
        te = target_ev[t]
        print(
            f"[fuzz {stage}] {t:6s} ok={te.get('ok')} iters={te.get('iterations')} ops/s={te.get('ops_per_s')} "
            f"faults={te.get('runtime_faults')} replay={te.get('corpus_replayed')} diff={te.get('replay_sig_diff')} "
            f"sigs={te.get('signatures_seen')} added={te.get('corpus_added')} "
            f"rss={te.get('rss', {}).get('baseline_kib', 0) / 1024.0:.1f}->{te.get('rss', {}).get('final_kib', 0) / 1024.0:.1f}MiB "
            f"({te.get('rss', {}).get('drift_pct', 0):+.2f}%)",
            flush=True,
        )
    print(
        f"[fuzz {stage}] totals: iterations={total_iters} faults={total_faults} crashes={len(crashes)} hangs={len(hangs)} "
        f"replay_diff={total_replay_diff} corpus_added={corpus_entries_added} wall_s={wall_s:.1f}",
        flush=True,
    )
    if failed:
        print(f"[fuzz {stage}] FAILED GATES: {', '.join(failed)}")
    print(f"[fuzz {stage}] evidence: {out_path}")
    print(f"M5_T5_{stage.upper()}_{'PASS' if len(failed) == 0 else 'FAIL'}")
    return 0 if len(failed) == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="M5-T5 continuous fuzzing runner")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run one fuzz stage across targets")
    r.add_argument("--stage", required=True, choices=list(STAGES))
    r.add_argument("--duration-s", type=int, default=None, help="wall-clock seconds per target (default: stage default)")
    r.add_argument("--max-iters", type=int, default=0, help="iteration cap per target (0 = duration only)")
    r.add_argument("--max-new", type=int, default=128, help="cap on new corpus entries per target")
    r.add_argument("--seed", type=int, default=20261228)
    r.add_argument("--targets", default=",".join(TARGETS))
    r.add_argument("--out", default="")
    r.add_argument("--evolved-dir", default="")
    r.add_argument("--work-root", default="")
    r.add_argument("--sample-s", type=float, default=1.0)
    args = ap.parse_args()
    if args.cmd == "run":
        return run_stage(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
