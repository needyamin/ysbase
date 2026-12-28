#!/usr/bin/env python3
"""M5-T4 gate check: soak ladder (24 h -> 72 h -> 7 d -> 30 d at 2x peak load).

Verifies:
  1. Calibration evidence docs/benchmarks/results/reliability/m5_t4_calibration.json:
     measured closed-loop peak P > 0, offered load = 2 x P, durability ok.
  2. AOT test suite tests/test_soak_stability.matrix (binary prints M5_T4_TESTS_OK).
  3. Rung evidence docs/benchmarks/results/reliability/soak/<stage>.json for the ladder
     stages 24h, 72h, 7d, 30d (plus the smoke harness check): each rung's
     gates are re-evaluated by the AOT gate evaluator (soak_gate_worker rung) and
     must match the stored verdict; the ladder verdict comes from the AOT
     ladder evaluator (soak_gate_worker ladder).

Verdicts:
  M5_T4_GATE_OK          all four ladder rungs complete, contiguous, all gates pass
  M5_T4_LADDER_PENDING   no failed rung; some rungs missing or short (gap published)
  M5_T4_GATE_FAIL        a completed rung failed a gate, or tests/calibration failed

Writes docs/benchmarks/results/reliability/m5_t4_gate.json.

Usage: python tools/gates/soak_gate.py
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools" / "reliability"))
import soak_runner as soakrun  # noqa: E402

HARNESS = ROOT / "docs" / "benchmarks" / "results" / "reliability"
LADDER_STAGES = ["24h", "72h", "7d", "30d"]
ALL_STAGES = ["smoke"] + LADDER_STAGES
REQUIRED_S = {"24h": 86400, "72h": 259200, "7d": 604800, "30d": 2592000}


def load_json(path: Path):
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=str(HARNESS))
    ap.add_argument("--test-exe", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    hdir = Path(args.dir)
    out = Path(args.out) if args.out else (hdir / "m5_t4_gate.json")
    checks: list[dict] = []
    details: dict = {}

    spid3r = soakrun.find_spid3r()
    soakrun.ensure_binary(spid3r, soakrun.WORKER_SRC, soakrun.WORKER_EXE)
    soakrun.ensure_binary(spid3r, soakrun.GATE_SRC, soakrun.GATE_EXE)

    # ------------------------------------------------------------------
    # 1. calibration
    # ------------------------------------------------------------------
    cal = load_json(hdir / "m5_t4_calibration.json")
    cal_info: dict = {}
    if cal is None:
        checks.append({"name": "calibration", "pass": False, "detail": "m5_t4_calibration.json missing"})
    else:
        m = cal.get("measurement", {})
        peak = float(cal.get("reference_peak_ops_s", 0.0))
        offered = float(cal.get("offered_ops_s", 0.0))
        mult = float(cal.get("offered_multiplier", 0.0))
        ver = m.get("verify", {})
        ok = (
            cal.get("schema") == "ysbase.m5_t4_calibration/1"
            and peak > 0.0
            and mult == 2.0
            and abs(offered - 2.0 * peak) < 0.01 * peak
            and int(m.get("errors", 1)) == 0
            and bool(ver.get("verify_ok")) and bool(ver.get("reopen_ok"))
            and int(ver.get("lost_strict", 1)) == 0
            and int(m.get("ops", 0)) > 0
        )
        cal_info = {
            "generated_at_utc": cal.get("generated_at_utc"),
            "reference_peak_ops_s": peak,
            "offered_multiplier": mult,
            "offered_ops_s": offered,
            "p50_us": m.get("p50_us"), "p99_us": m.get("p99_us"), "p999_us": m.get("p999_us"),
            "ops": m.get("ops"), "errors": m.get("errors"),
            "verify_ok": bool(ver.get("verify_ok")), "lost_strict": ver.get("lost_strict"),
            "host": cal.get("host", {}),
        }
        checks.append({
            "name": "calibration",
            "pass": ok,
            "detail": f"peak={peak:.2f} ops/s offered={offered:.2f} ops/s (2x) p99={m.get('p99_us')} us errors={m.get('errors')}",
        })
        details["calibration"] = cal_info

    # ------------------------------------------------------------------
    # 2. AOT test suite
    # ------------------------------------------------------------------
    test_src = ROOT / "tests" / "test_soak_stability.matrix"
    exe = Path(args.test_exe) if args.test_exe else (ROOT / "build" / "ci" / "test_soak_stability.exe")
    test_ok = False
    test_tail = ""
    try:
        ensure_test_binary(spid3r, test_src, exe)
        proc = subprocess.run([str(exe)], cwd=str(ROOT), capture_output=True, text=True, timeout=300)
        out_txt = (proc.stdout or "") + "\n" + (proc.stderr or "")
        test_ok = proc.returncode == 0 and "M5_T4_TESTS_OK" in out_txt and "assertion failed" not in out_txt.lower()
        test_tail = " | ".join(out_txt.strip().splitlines()[-2:]) if out_txt.strip() else "no output"
        checks.append({
            "name": "aot_test_m5_t4",
            "pass": test_ok,
            "detail": f"rc={proc.returncode} exe={exe.name} output={test_tail[:160]}",
        })
        details["aot_test"] = {"exe": str(exe).replace("\\", "/"), "rc": proc.returncode, "output_tail": test_tail[:300]}
    except Exception as exc:  # noqa: BLE001
        checks.append({"name": "aot_test_m5_t4", "pass": False, "detail": f"run failed: {exc}"})

    # ------------------------------------------------------------------
    # 3. rungs
    # ------------------------------------------------------------------
    soak_dir = hdir / "soak"
    rung_info: dict = {}
    rungs_for_ladder: dict = {}
    rung_consistency_ok = True
    smoke_failed = False
    tmp_dir = ROOT / "bench_tmp" / "m5_soak"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    for stage in ALL_STAGES:
        p = soak_dir / f"{stage}.json"
        ev = load_json(p)
        if ev is None:
            rung_info[stage] = {"present": False, "required_s": REQUIRED_S.get(stage, 0)}
            continue
        r = subprocess.run([str(soakrun.GATE_EXE), "rung", str(p)], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
        if r.returncode != 0 or not r.stdout.strip():
            rung_consistency_ok = False
            rung_info[stage] = {"present": True, "error": "gate re-evaluation failed"}
            continue
        gres = json.loads(r.stdout.strip().splitlines()[-1])
        stored_verdict = ev.get("verdict")
        consistent = (gres.get("verdict") == stored_verdict)
        if not consistent:
            rung_consistency_ok = False
        info = {
            "present": True,
            "required_s": ev.get("required_s"),
            "duration_s": ev.get("duration_s"),
            "contiguous": bool(ev.get("contiguous")),
            "worker_exit": ev.get("worker_exit"),
            "verdict": gres.get("verdict"),
            "stored_verdict": stored_verdict,
            "consistent": consistent,
            "failed_gates": gres.get("failed_gates", []),
            "derived": gres.get("derived", {}),
            "gates": {
                "rss_drift_pct": gres["gates"]["rss_drift"]["drift_pct"],
                "gc_max_stw_ms": gres["gates"]["gc_pause"]["max_stw_ms"],
                "gc_minor": gres["gates"]["gc_pause"]["minor_collections"],
                "gc_full": gres["gates"]["gc_pause"]["full_collections"],
                "fd_delta": gres["gates"]["fd_threads"]["fd_delta"],
                "thread_delta": gres["gates"]["fd_threads"]["thread_delta"],
                "disk_drift_pct": gres["gates"]["disk_growth"]["drift_pct"],
                "p99_baseline_us": gres["gates"]["tail_latency"]["p99_baseline_us"],
                "p99_final_us": gres["gates"]["tail_latency"]["p99_final_us"],
                "p99_regression_pct": gres["gates"]["tail_latency"]["p99_regression_pct"],
                "rate_baseline": gres["gates"]["throughput"]["rate_baseline"],
                "rate_final": gres["gates"]["throughput"]["rate_final"],
                "throughput_regression_pct": gres["gates"]["throughput"]["regression_pct"],
                "errors": gres["gates"]["errors"]["errors"],
                "crc_errors": gres["gates"]["errors"]["crc_errors"],
                "lost_strict": gres["gates"]["errors"]["lost_strict"],
                "verify_ok": gres["gates"]["errors"]["verify_ok"],
            },
            "host": ev.get("host", {}),
            "calibration": ev.get("calibration", {}),
            "params": ev.get("params", {}),
            "summary": {k: v for k, v in ev.get("summary", {}).items() if k != "verify"},
        }
        rung_info[stage] = info
        if stage in LADDER_STAGES:
            rungs_for_ladder[stage] = {
                "duration_s": ev.get("duration_s", 0.0),
                "contiguous": bool(ev.get("contiguous")),
                "rung_pass": bool(gres.get("all_pass")),
            }
        elif stage == "smoke" and not gres.get("all_pass"):
            smoke_failed = True

    rungs_json = tmp_dir / "ladder_rungs.json"
    rungs_json.write_text(json.dumps(rungs_for_ladder), encoding="utf-8")
    rl = subprocess.run([str(soakrun.GATE_EXE), "ladder", str(rungs_json)], cwd=str(ROOT), capture_output=True, text=True, timeout=60)
    ladder = json.loads(rl.stdout.strip().splitlines()[-1]) if rl.returncode == 0 and rl.stdout.strip() else {"verdict": "FAIL", "ok": False, "passed": [], "pending": LADDER_STAGES, "failed": []}

    # ------------------------------------------------------------------
    # verdict
    # ------------------------------------------------------------------
    checks_ok = all(c["pass"] for c in checks)
    ladder_verdict = ladder.get("verdict", "FAIL")
    if not checks_ok or not rung_consistency_ok or smoke_failed or ladder_verdict == "FAIL":
        verdict = "FAIL"
    elif ladder_verdict == "OK":
        verdict = "OK"
    else:
        verdict = "PENDING"

    now = soakrun.utc_now()
    report = {
        "schema": "ysbase.m5_t4_gate/1",
        "gate": "M5-T4",
        "generated_at_utc": now,
        "criteria": [
            "Calibration: closed-loop peak P measured; ladder offered load = 2 x P",
            "Automated gates per rung: errors/CRC/lost-STRICT/verify, RSS drift <= 1%, GC max STW pause <= 50 ms, fd/thread delta <= 2, post-checkpoint disk drift <= 1%, p99 regression <= 10%, served-throughput regression <= 10%",
            "Ladder rungs 24h (86,400 s) -> 72h (259,200 s) -> 7d (604,800 s) -> 30d (2,592,000 s), each one contiguous worker run at 2x peak",
            "AOT test suite tests/test_soak_stability.matrix passes",
        ],
        "verdict": verdict,
        "ok": verdict == "OK",
        "checks": checks,
        "calibration": cal_info,
        "rungs": rung_info,
        "ladder": ladder,
        "smoke_failed": smoke_failed,
        "rung_consistency_ok": rung_consistency_ok,
        "artifacts": {
            "calibration": "docs/benchmarks/results/reliability/m5_t4_calibration.json",
            "soak_dir": "docs/benchmarks/results/reliability/soak/",
            "aot_test": "tests/test_soak_stability.matrix",
        },
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for c in checks:
        print(f"[m5-t4-gate] {'PASS' if c['pass'] else 'FAIL'} {c['name']}: {c['detail']}")
    for stage in ALL_STAGES:
        ri = rung_info.get(stage, {})
        if not ri.get("present"):
            print(f"[m5-t4-gate] {stage}: missing (required_s={REQUIRED_S.get(stage, 0)})")
        else:
            print(
                f"[m5-t4-gate] {stage}: verdict={ri.get('verdict')} duration_s={ri.get('duration_s')} "
                f"contiguous={ri.get('contiguous')} failed_gates={ri.get('failed_gates')}"
            )
    print(f"[m5-t4-gate] ladder verdict={ladder_verdict} passed={ladder.get('passed')} pending={ladder.get('pending')} failed={ladder.get('failed')}")
    print(f"[m5-t4-gate] overall={verdict} -> {out}")
    if verdict == "OK":
        print("M5_T4_GATE_OK")
        return 0
    if verdict == "PENDING":
        print("M5_T4_LADDER_PENDING")
        return 0
    print("M5_T4_GATE_FAIL")
    return 1


if __name__ == "__main__":
    sys.exit(main())
