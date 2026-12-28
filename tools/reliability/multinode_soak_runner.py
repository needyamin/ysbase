#!/usr/bin/env python3
"""Phase 7 (p7-t3): Multi-node 2x-peak soak ladder runner.

Builds tools/reliability/multinode_soak_worker.matrix with Spid3r AOT --release
and drives:
  - calibrate : closed-loop peak ops/s measurement on 3-node / 3-AZ cluster
  - rung      : open-loop paced run at 2x peak with OS RSS/FD/thread sampling

Rungs: smoke (30 s default), 24h (86400 s), 72h (259200 s), 7d (604800 s), 30d (2592000 s).
Writes artifacts/reliability/multinode_soak_calibration.json and
artifacts/reliability/multinode_soak_<stage>.json.
"""
from __future__ import annotations

import argparse
import json
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "tools" / "reliability"))
import soak_runner as sr  # noqa: E402

WORKER_SRC = ROOT / "tools" / "reliability" / "multinode_soak_worker.matrix"
WORKER_EXE = ROOT / "build" / "multinode_soak_worker.exe"
ART_DIR = ROOT / "artifacts" / "reliability"
WORK_ROOT = ROOT / "bench_tmp" / "p7_multinode_soak"
CALIB_PATH = ART_DIR / "multinode_soak_calibration.json"

STAGES = {
    "smoke": 30,
    "24h": 86400,
    "72h": 259200,
    "7d": 604800,
    "30d": 2592000,
}

SPID3R = Path(r"C:\Users\needyamin\OneDrive\Desktop\spid3r\target\release\spid3r.exe")


def ensure_worker() -> Path:
    sp = SPID3R if SPID3R.is_file() else sr.find_spid3r()
    sr.ensure_binary(sp, WORKER_SRC, WORKER_EXE)
    return WORKER_EXE


def calc_rss_stats(samples: list[dict]) -> dict:
    if not samples:
        return {"baseline_kib": 0.0, "final_kib": 0.0, "peak_kib": 0.0, "drift_pct": 0.0, "abs_delta_kib": 0.0}
    n = len(samples)
    b_lo = int(n * 0.2)
    b_hi = max(b_lo + 1, int(n * 0.5))
    f_lo = max(0, int(n * 0.8))
    base = statistics.median(float(s["rss_kib"]) for s in samples[b_lo:b_hi])
    final = statistics.median(float(s["rss_kib"]) for s in samples[f_lo:])
    peak = max(float(s["rss_kib"]) for s in samples)
    drift = ((final - base) / base * 100.0) if base > 0 else 0.0
    return {
        "baseline_kib": round(base, 1),
        "final_kib": round(final, 1),
        "peak_kib": round(peak, 1),
        "drift_pct": round(drift, 3),
        "abs_delta_kib": round(final - base, 1),
    }


def cmd_calibrate(duration_s: int) -> int:
    exe = ensure_worker()
    ART_DIR.mkdir(parents=True, exist_ok=True)
    data_dir = WORK_ROOT / "calib"
    if data_dir.exists():
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    out_raw = WORK_ROOT / "calib_raw.json"
    rel_data = data_dir.relative_to(ROOT).as_posix()
    rel_out = out_raw.relative_to(ROOT).as_posix()
    r = subprocess.run([str(exe), "calibrate", rel_data, rel_out, str(duration_s)], cwd=str(ROOT), capture_output=True, text=True, timeout=duration_s + 120)
    print(r.stdout.strip())
    if r.returncode != 0 or not out_raw.is_file():
        print(r.stderr.strip())
        return 1
    raw = json.loads(out_raw.read_text(encoding="utf-8"))
    raw["generated_at_utc"] = sr.utc_now()
    raw["host"] = sr.host_info()
    CALIB_PATH.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
    print(f"[p7-soak] calibration peak={raw['peak_ops_s']:.1f} ops/s offered_2x={raw['offered_2x_ops_s']:.1f} ops/s -> {CALIB_PATH.relative_to(ROOT).as_posix()}")
    return 0


def cmd_rung(stage: str, duration_s: int | None, window_ms: int) -> int:
    exe = ensure_worker()
    if not CALIB_PATH.is_file():
        print("calibration missing; run calibrate first")
        return 2
    cal = json.loads(CALIB_PATH.read_text(encoding="utf-8"))
    offered = float(cal["offered_2x_ops_s"])
    dur = duration_s if duration_s is not None else STAGES[stage]
    req_s = STAGES[stage] if stage != "smoke" else 0
    ART_DIR.mkdir(parents=True, exist_ok=True)
    data_dir = WORK_ROOT / f"rung_{stage}"
    if data_dir.exists():
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    out_raw = WORK_ROOT / f"rung_{stage}_raw.json"
    rel_data = data_dir.relative_to(ROOT).as_posix()
    rel_out = out_raw.relative_to(ROOT).as_posix()

    sampler = sr.ProcSampler()
    t0 = time.monotonic()
    proc = subprocess.Popen(
        [str(exe), "rung", rel_data, rel_out, str(dur), f"{offered:.2f}", str(window_ms)],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    samples: list[dict] = []
    sample_s = 2.0
    if dur / sample_s > 2000:
        sample_s = dur / 2000.0
    next_s = t0
    killed = False
    while proc.poll() is None:
        now = time.monotonic()
        if now - t0 > dur + 180:
            killed = True
            proc.kill()
            break
        if now >= next_s:
            ps = sampler.sample(proc.pid)
            if ps is not None:
                samples.append({
                    "t_ms": int((now - t0) * 1000),
                    "rss_kib": ps["rss_kib"],
                    "fds": ps["fds"],
                    "threads": ps["threads"],
                })
            next_s = now + sample_s
        time.sleep(0.1)
    out_txt = proc.stdout.read() if proc.stdout else ""
    wall_s = time.monotonic() - t0
    print(out_txt.strip())

    raw = json.loads(out_raw.read_text(encoding="utf-8")) if out_raw.is_file() else {}
    rss = calc_rss_stats(samples)
    if len(samples) >= 4:
        ns = len(samples)
        b_lo = int(ns * 0.2)
        b_hi = max(b_lo + 1, int(ns * 0.5))
        f_lo = max(0, int(ns * 0.8))
        fd_base = statistics.median(float(s["fds"]) for s in samples[b_lo:b_hi])
        fd_final = statistics.median(float(s["fds"]) for s in samples[f_lo:])
        th_base = statistics.median(float(s["threads"]) for s in samples[b_lo:b_hi])
        th_final = statistics.median(float(s["threads"]) for s in samples[f_lo:])
        fd_delta = int(round(fd_final - fd_base))
        th_delta = int(round(th_final - th_base))
    else:
        fd_delta = (samples[-1]["fds"] - samples[0]["fds"]) if len(samples) >= 2 else 0
        th_delta = (samples[-1]["threads"] - samples[0]["threads"]) if len(samples) >= 2 else 0
    vr = raw.get("verify", {})
    windows = raw.get("windows", [])
    p99_ok = True
    if len(windows) >= 4:
        base_p99 = statistics.median(float(w["p99_us"]) for w in windows[: max(1, len(windows) // 3)])
        final_p99 = statistics.median(float(w["p99_us"]) for w in windows[-max(1, len(windows) // 3):])
        p99_ok = (base_p99 <= 0) or (final_p99 <= max(base_p99 * 1.5, base_p99 + 2000.0))

    rss_ok = (rss["drift_pct"] < 5.0) or (abs(rss["abs_delta_kib"]) <= 8192.0 and stage == "smoke")
    gates = {
        "worker_exit_zero": proc.returncode == 0 and not killed,
        "zero_errors": int(raw.get("errors", 1)) == 0,
        "zero_lost_commits": int(vr.get("lost_strict", 1)) == 0 and int(vr.get("corrupt", 1)) == 0,
        "storage_verify_ok": bool(vr.get("verify_ok")),
        "raft_safety_ok": bool(vr.get("raft_safety_ok")),
        "rss_drift_lt_5pct": rss_ok,
        "fd_delta_bounded": fd_delta <= 4,
        "thread_delta_bounded": th_delta <= 4,
        "p99_stable": p99_ok,
        "duration_met": stage == "smoke" or wall_s + 1.0 >= req_s,
    }
    failed = [k for k, v in gates.items() if not v]
    report = {
        "schema": "ysbase.phase7_multinode_soak_report/1",
        "stage": stage,
        "generated_at_utc": sr.utc_now(),
        "required_s": req_s,
        "wall_s": round(wall_s, 2),
        "offered_ops_s": offered,
        "nodes": int(raw.get("nodes", 3)),
        "ops": int(raw.get("ops", 0)),
        "shed": int(raw.get("shed", 0)),
        "errors": int(raw.get("errors", 0)),
        "served_ops_s": round(float(raw.get("served_ops_s", 0.0)), 2),
        "p50_us": raw.get("p50_us"),
        "p99_us": raw.get("p99_us"),
        "p999_us": raw.get("p999_us"),
        "gc_max_stw_us": raw.get("gc_max_stw_us"),
        "rss": rss,
        "fd_delta": fd_delta,
        "thread_delta": th_delta,
        "samples_count": len(samples),
        "verify": vr,
        "gates": gates,
        "failed_gates": failed,
        "verdict": "PASS" if not failed else "FAIL",
    }
    out_path = ART_DIR / f"multinode_soak_{stage}.json"
    out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"[p7-soak] stage={stage} verdict={report['verdict']} ops={report['ops']} rss_drift={rss['drift_pct']:+.2f}% fd_delta={fd_delta} th_delta={th_delta} failed={failed}")
    print(f"PHASE7_MULTINODE_SOAK_{stage.upper()}_{'PASS' if not failed else 'FAIL'}")
    return 0 if not failed else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("calibrate")
    c.add_argument("--duration-s", type=int, default=10)
    r = sub.add_parser("rung")
    r.add_argument("--stage", choices=list(STAGES), required=True)
    r.add_argument("--duration-s", type=int, default=None)
    r.add_argument("--window-ms", type=int, default=2000)
    args = ap.parse_args()
    if args.cmd == "calibrate":
        return cmd_calibrate(args.duration_s)
    return cmd_rung(args.stage, args.duration_s, args.window_ms)


if __name__ == "__main__":
    raise SystemExit(main())
