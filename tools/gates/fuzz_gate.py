#!/usr/bin/env python3
"""M5-T5 gate check: continuous fuzzing (6 targets, corpus management, >= 24 h per release).

Verifies:
  1. AOT test suite tests/test_fuzz_corpus.matrix (binary prints M5_T5_TESTS_OK).
  2. Corpus integrity: docs/benchmarks/results/reliability/fuzz/corpus/index.json and every
     entry file listed in <target>/index.tsv (size + sha256 + manifest digest).
  3. Stage evidence docs/benchmarks/results/reliability/fuzz/smoke.json (harness check) and
     docs/benchmarks/results/reliability/fuzz/24h.json (release rung): recomputes the gates
     from the stored per-target results (all 6 targets, 0 runtime faults, 0
     crashes, 0 hangs, 0 replay signature diffs, iterations > 0, RSS bounded).
  4. Release rung: 24h evidence must cover >= 86,400 s in one contiguous run.

Verdicts:
  M5_T5_GATE_OK           smoke + 24 h release rung complete and all gates pass
  M5_T5_RELEASE_PENDING   smoke passes, no failures; 24 h rung missing/short (gap published)
  M5_T5_GATE_FAIL         a check failed (tests, corpus integrity, smoke, or a failed rung)

Writes docs/benchmarks/results/reliability/m5_t5_gate.json.

Usage: python tools/gates/fuzz_gate.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools" / "reliability"))
import soak_runner as soakrun  # noqa: E402

HARNESS = ROOT / "docs" / "benchmarks" / "results" / "reliability"
FUZZ_DIR = HARNESS / "fuzz"
CORPUS_DIR = FUZZ_DIR / "corpus"
TARGETS = ["sql", "wal", "page", "bloom", "pgwire", "resp", "columnar", "raft"]
RELEASE_S = 86400
RSS_DRIFT_PCT_MAX = 10.0
RSS_ABS_KIB_MAX = 8192.0
RSS_PEAK_DELTA_KIB_MAX = 16384.0


def load_json(path: Path):
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_test_binary(spid3r: Path, test_src: Path, exe: Path) -> None:
    need = not exe.is_file()
    if not need:
        exe_m = exe.stat().st_mtime
        if test_src.stat().st_mtime > exe_m:
            need = True
        for p in list((ROOT / "src").rglob("*.matrix")) + list((ROOT / "tools").glob("*.matrix")):
            if p.stat().st_mtime > exe_m:
                need = True
                break
    if not need:
        return
    exe.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        [str(spid3r), "build", str(test_src), "--release", "-o", str(exe)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300,
    )
    if r.returncode != 0 or not exe.is_file():
        raise RuntimeError(f"build failed for {test_src.name}:\n{r.stdout}\n{r.stderr}")


def check_corpus(corpus_dir: Path) -> dict:
    idx = load_json(corpus_dir / "index.json")
    out = {"present": idx is not None, "ok": False, "problems": [], "targets": {}}
    if idx is None:
        out["problems"].append("corpus/index.json missing or unreadable")
        return out
    for t in TARGETS:
        ev = corpus_dir / t
        tsv = ev / "index.tsv"
        rows = []
        if tsv.is_file():
            for ln in tsv.read_text(encoding="utf-8").splitlines():
                f = ln.split("\t")
                if len(f) >= 7:
                    rows.append({"fnv": f[0], "sig": f[1], "sha256": f[2], "size": int(f[3]), "origin": f[4], "iter": int(f[5]), "stage": f[6]})
        bad = 0
        total_bytes = 0
        for r in rows:
            fp = ev / f"{r['fnv']}.bin"
            if not fp.is_file():
                out["problems"].append(f"{t}: entry file missing {fp.name}")
                bad += 1
                continue
            if fp.stat().st_size != r["size"]:
                out["problems"].append(f"{t}: size mismatch {fp.name}")
                bad += 1
                continue
            if sha256_file(fp) != r["sha256"]:
                out["problems"].append(f"{t}: sha256 mismatch {fp.name}")
                bad += 1
                continue
            total_bytes += r["size"]
        # no unindexed files left behind
        listed = {r["fnv"] for r in rows}
        for fp in ev.glob("*.bin"):
            if fp.stem not in listed:
                out["problems"].append(f"{t}: unindexed corpus file {fp.name}")
                bad += 1
        manifest_src = "\n".join(f"{r['fnv']} {r['sha256']}" for r in sorted(rows, key=lambda x: x["fnv"]))
        manifest_sha = hashlib.sha256(manifest_src.encode("utf-8")).hexdigest()
        declared = (idx.get("targets", {}) or {}).get(t, {})
        digest_ok = declared.get("manifest_sha256") == manifest_sha and int(declared.get("entries", -1)) == len(rows)
        if not digest_ok:
            out["problems"].append(f"{t}: index.json manifest mismatch")
            bad += 1
        out["targets"][t] = {
            "entries": len(rows), "bytes": total_bytes, "bad": bad,
            "manifest_sha256": manifest_sha, "digest_ok": digest_ok,
        }
    out["ok"] = len(out["problems"]) == 0
    return out


def evaluate_stage(ev: dict | None, stage: str, required_s: int) -> dict:
    info = {"stage": stage, "present": ev is not None, "required_s": required_s, "ok": False, "failed": []}
    if ev is None:
        info["failed"].append("evidence missing")
        return info
    targets = ev.get("targets", {}) or {}
    totals = ev.get("totals", {}) or {}
    failed = info["failed"]
    # per-target recomputation (does not trust the stored gates block)
    bad_targets = []
    iters = 0
    faults = 0
    replay_diff = 0
    for t in TARGETS:
        te = targets.get(t)
        if not te:
            bad_targets.append(t)
            continue
        if int(te.get("iterations", 0)) <= 0:
            bad_targets.append(t)
        if int(te.get("runtime_faults", 1)) != 0:
            bad_targets.append(t)
        if int(te.get("replay_sig_diff", 1)) != 0:
            bad_targets.append(t)
        if int(te.get("pair_failures", 0)) != 0:
            bad_targets.append(t)
        if int(te.get("worker_exit", 1)) != 0:
            bad_targets.append(t)
        rss = te.get("rss", {}) or {}
        rel_ok = float(rss.get("drift_pct", 0.0)) <= RSS_DRIFT_PCT_MAX
        abs_ok = float(rss.get("abs_delta_kib", 0.0)) <= RSS_ABS_KIB_MAX
        peak_ok = (float(rss.get("peak_kib", 0.0)) - float(rss.get("baseline_kib", 0.0))) <= RSS_PEAK_DELTA_KIB_MAX
        if not ((rel_ok or abs_ok) and peak_ok):
            bad_targets.append(t)
        iters += int(te.get("iterations", 0))
        faults += int(te.get("runtime_faults", 0))
        replay_diff += int(te.get("replay_sig_diff", 0))
    if bad_targets:
        failed.append("targets failing: " + ",".join(sorted(set(bad_targets))))
    if int(totals.get("crashes", 1)) != 0 or len(ev.get("crashes", []) or []) != 0:
        failed.append("crashes")
    if int(totals.get("hangs", 1)) != 0 or len(ev.get("hangs", []) or []) != 0:
        failed.append("hangs")
    if int(totals.get("runtime_faults", 1)) != faults or faults != 0:
        failed.append("runtime_faults")
    if int(totals.get("replay_sig_diff", 1)) != replay_diff or replay_diff != 0:
        failed.append("replay_sig_diff")
    duration_s = float(ev.get("duration_s", 0.0))
    contiguous = bool(ev.get("contiguous"))
    if stage == "24h":
        if duration_s + 1.0 < float(required_s):
            failed.append(f"duration {duration_s:.1f}s < {required_s}s")
        if not contiguous:
            failed.append("not contiguous")
    info.update({
        "duration_s": duration_s,
        "contiguous": contiguous,
        "iterations": iters,
        "runtime_faults": faults,
        "replay_sig_diff": replay_diff,
        "pair_failures": sum(int(targets.get(t, {}).get("pair_failures", 0) or 0) for t in TARGETS),
        "pair_waits": sum(int(targets.get(t, {}).get("pair_waits", 0) or 0) for t in TARGETS),
        "crashes": int(totals.get("crashes", 0)),
        "hangs": int(totals.get("hangs", 0)),
        "corpus_entries_added": int(totals.get("corpus_entries_added", 0)),
        "ops_per_s": totals.get("ops_per_s"),
        "targets": {
            t: {
                "iterations": targets.get(t, {}).get("iterations"),
                "ops_per_s": targets.get(t, {}).get("ops_per_s"),
                "runtime_faults": targets.get(t, {}).get("runtime_faults"),
                "replay_sig_diff": targets.get(t, {}).get("replay_sig_diff"),
                "pair_failures": targets.get(t, {}).get("pair_failures", 0),
                "signatures_seen": targets.get(t, {}).get("signatures_seen"),
                "corpus_replayed": targets.get(t, {}).get("corpus_replayed"),
                "corpus_added": targets.get(t, {}).get("corpus_added"),
                "rss": targets.get(t, {}).get("rss"),
            } for t in TARGETS if t in targets
        },
    })
    info["ok"] = len(failed) == 0
    return info


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(FUZZ_DIR))
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    fdir = Path(args.dir)
    out = Path(args.out) if args.out else (HARNESS / "m5_t5_gate.json")
    checks: list[dict] = []

    spid3r = soakrun.find_spid3r()

    # 1. AOT test suite
    test_src = ROOT / "tests" / "test_fuzz_corpus.matrix"
    suf = ".exe" if sys.platform == "win32" else ""
    exe = ROOT / "build" / "ci" / f"test_fuzz_corpus{suf}"
    if not exe.is_file():
        exe = ROOT / "build" / f"test_fuzz_corpus{suf}"
    test_ok = False
    test_tail = ""
    try:
        ensure_test_binary(spid3r, test_src, exe)
        proc = subprocess.run([str(exe)], cwd=str(ROOT), capture_output=True, text=True, timeout=300)
        out_txt = (proc.stdout or "") + "\n" + (proc.stderr or "")
        test_ok = proc.returncode == 0 and "M5_T5_TESTS_OK" in out_txt and "GROUP_FAIL" not in out_txt and "assertion failed" not in out_txt.lower()
        test_tail = " | ".join(out_txt.strip().splitlines()[-2:]) if out_txt.strip() else "no output"
    except Exception as exc:  # noqa: BLE001
        test_tail = f"run failed: {exc}"
    checks.append({"name": "aot_test_m5_t5", "pass": test_ok, "detail": test_tail[:200]})

    # 2. corpus integrity
    corpus = check_corpus(fdir / "corpus")
    checks.append({
        "name": "corpus_integrity",
        "pass": bool(corpus.get("ok")),
        "detail": "entries=" + ",".join(f"{t}:{corpus['targets'].get(t, {}).get('entries', 0)}" for t in TARGETS)
        + ("" if corpus.get("ok") else " problems=" + "; ".join(corpus.get("problems", [])[:3])),
    })

    # 3. stages
    smoke_ev = load_json(fdir / "smoke.json")
    smoke = evaluate_stage(smoke_ev, "smoke", 0)
    checks.append({
        "name": "stage_smoke",
        "pass": bool(smoke["ok"]),
        "detail": f"iters={smoke.get('iterations')} faults={smoke.get('runtime_faults')} replay_diff={smoke.get('replay_sig_diff')} "
                  f"pair_fail={smoke.get('pair_failures')} pair_waits={smoke.get('pair_waits')} "
                  f"crashes={smoke.get('crashes')} hangs={smoke.get('hangs')} failed={smoke['failed']}",
    })
    r24_ev = load_json(fdir / "24h.json")
    r24 = evaluate_stage(r24_ev, "24h", RELEASE_S)
    checks.append({
        "name": "stage_24h",
        "pass": bool(r24["ok"]),
        "detail": f"present={r24['present']} duration_s={r24.get('duration_s')} contiguous={r24.get('contiguous')} "
                  f"iters={r24.get('iterations')} failed={r24['failed']}",
    })

    hard_fail = (not test_ok) or (not corpus.get("ok")) or (not smoke["ok"]) or (r24["present"] and not r24["ok"])
    if hard_fail:
        verdict = "FAIL"
    elif r24["ok"]:
        verdict = "OK"
    else:
        verdict = "PENDING"

    report = {
        "schema": "ysbase.m5_t5_gate/1",
        "gate": "M5-T5",
        "generated_at_utc": soakrun.utc_now(),
        "criteria": [
            "AOT test suite tests/test_fuzz_corpus.matrix passes",
            "Corpus integrity: index.json + per-entry size/sha256 + manifest digest for all 6 targets",
            "Stage smoke: 6 targets (sql, wal, page, bloom, pgwire, resp), 0 runtime faults, 0 crashes, 0 hangs, 0 replay signature diffs, 0 loopback pair failures after retry, RSS bounded (drift <= 10% or <= 8 MiB absolute; peak - baseline <= 16 MiB), iterations > 0",
            "Stage 24h: one contiguous run >= 86,400 s covering all 6 targets with the same gates (release requirement)",
        ],
        "verdict": verdict,
        "ok": verdict == "OK",
        "checks": checks,
        "corpus": corpus,
        "smoke": smoke,
        "release_24h": r24,
        "artifacts": {
            "stage_smoke": "docs/benchmarks/results/reliability/fuzz/smoke.json",
            "stage_24h": "docs/benchmarks/results/reliability/fuzz/24h.json",
            "corpus": "docs/benchmarks/results/reliability/fuzz/corpus/",
            "aot_test": "tests/test_fuzz_corpus.matrix",
        },
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for c in checks:
        print(f"[m5-t5-gate] {'PASS' if c['pass'] else 'FAIL'} {c['name']}: {c['detail']}")
    print(f"[m5-t5-gate] overall={verdict} -> {out}")
    if verdict == "OK":
        print("M5_T5_GATE_OK")
        return 0
    if verdict == "PENDING":
        print("M5_T5_RELEASE_PENDING")
        return 0
    print("M5_T5_GATE_FAIL")
    return 1


if __name__ == "__main__":
    sys.exit(main())
