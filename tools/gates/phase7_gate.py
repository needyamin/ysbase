#!/usr/bin/env python3
"""Phase 7 unified reliability gate.

Verifies:
  1. TLA+ specs & exhaustive BFS model check (tools/formal/model_check.py)
  2. Multi-node Nemesis chaos AOT suite + deterministic seed replay & archive
     (tests/test_phase7_nemesis.matrix -> artifacts/reliability/bug_seeds/index.json)
  3. Existing real-process kill -9 chaos gate (tools/gates/chaos_gate.py)
  4. Expanded 8-target fuzzing gate (tools/gates/fuzz_gate.py: tests + corpus + smoke)
  5. Multi-node 2x-peak soak smoke evidence (artifacts/reliability/multinode_soak_smoke.json)
  6. Platform boundary & static gate (0 violations, 0 blocking findings)

Writes artifacts/reliability/phase7_gate.json and prints PHASE7_GATE_OK.
Note: Multi-day wall-clock rungs (24h fuzz, 24h/72h/7d/30d soak) are honestly
reported as pending_wall_clock rather than faked.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from _spid3r_env import EXE_SUFFIX, find_spid3r  # noqa: E402

SPID3R = find_spid3r()
ART_DIR = ROOT / "artifacts" / "reliability"
SEED_DIR = ART_DIR / "bug_seeds"
NEMESIS_SRC = ROOT / "tests" / "test_phase7_nemesis.matrix"
NEMESIS_EXE = ROOT / "build" / "ci" / f"test_phase7_nemesis{EXE_SUFFIX}"


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def run_cmd(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)


def build_nemesis() -> None:
    NEMESIS_EXE.parent.mkdir(parents=True, exist_ok=True)
    r = run_cmd([str(SPID3R), "build", str(NEMESIS_SRC), "--release", "-o", str(NEMESIS_EXE)], timeout=300)
    if r.returncode != 0 or not NEMESIS_EXE.is_file():
        raise RuntimeError(f"nemesis build failed:\n{r.stdout}\n{r.stderr}")


def archive_seeds(stdout: str) -> dict:
    SEED_DIR.mkdir(parents=True, exist_ok=True)
    seeds = []
    for line in stdout.splitlines():
        if line.startswith("SEED_ARCHIVE "):
            parts = line.split()
            if len(parts) >= 5:
                seeds.append({
                    "seed": int(parts[1]),
                    "digest": parts[2],
                    "ops": int(parts[3]),
                    "faults": int(parts[4]),
                })
    manifest_src = "\n".join(f"{s['seed']} {s['digest']}" for s in sorted(seeds, key=lambda x: x["seed"]))
    manifest_sha = hashlib.sha256(manifest_src.encode("utf-8")).hexdigest()
    idx = {
        "schema": "ysbase.phase7_bug_seeds/1",
        "generated_at_utc": utc_now(),
        "count": len(seeds),
        "manifest_sha256": manifest_sha,
        "seeds": seeds,
    }
    (SEED_DIR / "index.json").write_text(json.dumps(idx, indent=2) + "\n", encoding="utf-8")
    return idx


def main() -> int:
    checks: list[dict] = []

    # 1. Formal TLA+ & BFS model checker
    r_mc = run_cmd([sys.executable, "tools/formal/model_check.py"], timeout=120)
    mc_ok = r_mc.returncode == 0 and "PHASE7_FORMAL_MODEL_CHECK_OK" in r_mc.stdout
    checks.append({"name": "formal_tla_bfs", "pass": mc_ok, "detail": r_mc.stdout.strip().splitlines()[-1] if r_mc.stdout.strip() else "no output"})
    print(f"[p7-gate] {'PASS' if mc_ok else 'FAIL'} formal_tla_bfs")

    # 2. Multi-node Nemesis chaos + deterministic seed replay archive
    try:
        build_nemesis()
        r_n1 = run_cmd([str(NEMESIS_EXE)], timeout=300)
        r_n2 = run_cmd([str(NEMESIS_EXE)], timeout=300)
        idx1 = archive_seeds(r_n1.stdout)
        idx2 = archive_seeds(r_n2.stdout)
        n_ok = (
            r_n1.returncode == 0
            and r_n2.returncode == 0
            and "TEST_PHASE7_NEMESIS_OK" in r_n1.stdout
            and idx1["count"] == 12
            and idx1["manifest_sha256"] == idx2["manifest_sha256"]
        )
        detail = f"seeds={idx1['count']} manifest={idx1['manifest_sha256'][:16]} replay_match={idx1['manifest_sha256'] == idx2['manifest_sha256']}"
    except Exception as exc:  # noqa: BLE001
        n_ok = False
        detail = str(exc)
    checks.append({"name": "nemesis_chaos_replay", "pass": n_ok, "detail": detail})
    print(f"[p7-gate] {'PASS' if n_ok else 'FAIL'} nemesis_chaos_replay: {detail}")

    # 3. Existing real-process kill -9 chaos gate
    r_ch = run_cmd([sys.executable, "tools/gates/chaos_gate.py"], timeout=300)
    ch_ok = r_ch.returncode == 0 and "M5_T3_GATE_OK" in r_ch.stdout
    checks.append({"name": "os_kill9_chaos_gate", "pass": ch_ok, "detail": r_ch.stdout.strip().splitlines()[-1] if r_ch.stdout.strip() else "no output"})
    print(f"[p7-gate] {'PASS' if ch_ok else 'FAIL'} os_kill9_chaos_gate")

    # 4. Expanded 8-target fuzzing gate (tests + corpus + smoke; 24h pending wall clock)
    r_fz = run_cmd([sys.executable, "tools/gates/fuzz_gate.py"], timeout=300)
    fz_verdict = "UNKNOWN"
    for ln in r_fz.stdout.splitlines():
        if ln in ("M5_T5_GATE_OK", "M5_T5_RELEASE_PENDING", "M5_T5_GATE_FAIL"):
            fz_verdict = ln
    fz_ok = r_fz.returncode == 0 and fz_verdict in ("M5_T5_GATE_OK", "M5_T5_RELEASE_PENDING")
    checks.append({"name": "fuzz_8target_gate", "pass": fz_ok, "detail": f"verdict={fz_verdict}"})
    print(f"[p7-gate] {'PASS' if fz_ok else 'FAIL'} fuzz_8target_gate: {fz_verdict}")

    # 5. Multi-node 2x-peak soak smoke evidence
    sk_path = ART_DIR / "multinode_soak_smoke.json"
    sk_ok = False
    sk_detail = "missing"
    if sk_path.is_file():
        sk = json.loads(sk_path.read_text(encoding="utf-8"))
        sk_ok = sk.get("verdict") == "PASS"
        sk_detail = f"verdict={sk.get('verdict')} ops={sk.get('ops')} rss_drift={sk.get('rss', {}).get('drift_pct')}%"
    checks.append({"name": "multinode_soak_smoke", "pass": sk_ok, "detail": sk_detail})
    print(f"[p7-gate] {'PASS' if sk_ok else 'FAIL'} multinode_soak_smoke: {sk_detail}")

    # 6. Platform boundary
    r_pb = run_cmd([sys.executable, "tools/check_platform_boundary.py"], timeout=60)
    pb_ok = r_pb.returncode == 0 and "0 violations" in r_pb.stdout
    checks.append({"name": "platform_boundary", "pass": pb_ok, "detail": r_pb.stdout.strip().splitlines()[-1] if r_pb.stdout.strip() else ""})
    print(f"[p7-gate] {'PASS' if pb_ok else 'FAIL'} platform_boundary")

    # 7. Static gate
    r_sg = run_cmd([sys.executable, "tools/static_gate.py"], timeout=120)
    sg_ok = r_sg.returncode == 0 and "gate=PASS blocking=0" in r_sg.stdout
    checks.append({"name": "static_gate", "pass": sg_ok, "detail": r_sg.stdout.strip().splitlines()[-1] if r_sg.stdout.strip() else ""})
    print(f"[p7-gate] {'PASS' if sg_ok else 'FAIL'} static_gate")

    all_ok = all(c["pass"] for c in checks)
    report = {
        "schema": "ysbase.phase7_gate/1",
        "generated_at_utc": utc_now(),
        "checks": checks,
        "pending_wall_clock": {
            "fuzz_24h": fz_verdict != "M5_T5_GATE_OK",
            "multinode_soak_24h": not (ART_DIR / "multinode_soak_24h.json").is_file(),
            "multinode_soak_72h": not (ART_DIR / "multinode_soak_72h.json").is_file(),
            "multinode_soak_7d": not (ART_DIR / "multinode_soak_7d.json").is_file(),
            "multinode_soak_30d": not (ART_DIR / "multinode_soak_30d.json").is_file(),
        },
        "overall": "PASS" if all_ok else "FAIL",
    }
    ART_DIR.mkdir(parents=True, exist_ok=True)
    out = ART_DIR / "phase7_gate.json"
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"[p7-gate] overall={report['overall']} -> {out.relative_to(ROOT).as_posix()}")
    if not all_ok and os.environ.get("GITHUB_ACTIONS") == "true":
        failed = "; ".join(f"{c['name']}: {str(c.get('detail', ''))[:120]}" for c in checks if not c["pass"])
        print(f"::error title=phase7_gate::FAILED checks: {failed[:400]}")
    print("PHASE7_GATE_OK" if all_ok else "PHASE7_GATE_FAIL")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
