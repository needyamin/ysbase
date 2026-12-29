#!/usr/bin/env python3
"""Phase 10 unified verification gate: Shadow Rollout, Governance & Tiered Migration.

Verifies:
  1. AOT suite tests/test_phase10_rollout.matrix (TEST_PHASE10_ROLLOUT_OK)
  2. Host-feasible national registry benchmark (tools/benchmarks/national_registry_bench.py --scale host-smoke)
  3. Shadow-parity daemon self-test (tools/rollout/shadow_parity_daemon.py --self-test)
  4. Governance & accreditation packs explicitly marked PENDING EXTERNAL SIGN-OFF
  5. Platform boundary check (0 violations) & static gate (gate=PASS blocking=0)

Writes artifacts/rollout/phase10_gate.json and prints PHASE10_GATE_OK.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from _spid3r_env import EXE_SUFFIX, find_spid3r  # noqa: E402

SPID3R = find_spid3r()
TEST_SRC = ROOT / "tests" / "test_phase10_rollout.matrix"
TEST_EXE = ROOT / "build" / "ci" / f"test_phase10_rollout{EXE_SUFFIX}"
OUT_PATH = ROOT / "artifacts" / "rollout" / "phase10_gate.json"


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def run_cmd(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)


def main() -> int:
    checks: list[dict] = []

    # 1. AOT suite
    TEST_EXE.parent.mkdir(parents=True, exist_ok=True)
    r_b = run_cmd([str(SPID3R), "build", str(TEST_SRC), "--release", "-o", str(TEST_EXE)], timeout=300)
    if r_b.returncode != 0 or not TEST_EXE.is_file():
        t_ok = False
        t_detail = (r_b.stdout + "\n" + r_b.stderr).strip()[-300:]
    else:
        r_t = run_cmd([str(TEST_EXE)], timeout=300)
        t_ok = r_t.returncode == 0 and "TEST_PHASE10_ROLLOUT_OK" in r_t.stdout
        t_detail = " | ".join(r_t.stdout.strip().splitlines()[-3:]) if r_t.stdout.strip() else r_t.stderr.strip()[-300:]
    checks.append({"name": "aot_test_phase10", "pass": t_ok, "detail": t_detail})
    print(f"[p10-gate] {'PASS' if t_ok else 'FAIL'} aot_test_phase10: {t_detail}")

    # 2. National registry bench host-smoke
    r_nb = run_cmd([sys.executable, "tools/benchmarks/national_registry_bench.py", "--scale", "host-smoke"], timeout=300)
    nb_ok = r_nb.returncode == 0 and "NATIONAL_REGISTRY_BENCH_SMOKE_OK" in r_nb.stdout
    checks.append({"name": "national_registry_bench_smoke", "pass": nb_ok, "detail": r_nb.stdout.strip().splitlines()[0] if r_nb.stdout.strip() else r_nb.stderr.strip()})
    print(f"[p10-gate] {'PASS' if nb_ok else 'FAIL'} national_registry_bench_smoke")

    # 3. Shadow-parity daemon self-test
    r_sd = run_cmd([sys.executable, "tools/rollout/shadow_parity_daemon.py", "--self-test"], timeout=60)
    sd_ok = r_sd.returncode == 0 and "SHADOW_PARITY_DAEMON_OK" in r_sd.stdout
    checks.append({"name": "shadow_parity_daemon", "pass": sd_ok, "detail": r_sd.stdout.strip().splitlines()[0] if r_sd.stdout.strip() else r_sd.stderr.strip()})
    print(f"[p10-gate] {'PASS' if sd_ok else 'FAIL'} shadow_parity_daemon")

    # 4. Governance packs honest PENDING EXTERNAL SIGN-OFF check
    g1 = ROOT / "docs/governance/SRE_TEAM_AND_INCIDENT_SLAS.md"
    g2 = ROOT / "docs/governance/NATIONAL_ACCREDITATION_PACK.md"
    gov_ok = (
        g1.is_file()
        and g2.is_file()
        and "PENDING EXTERNAL SIGN-OFF" in g1.read_text(encoding="utf-8")
        and "PENDING EXTERNAL SIGN-OFF" in g2.read_text(encoding="utf-8")
    )
    checks.append({"name": "governance_accreditation_packs", "pass": gov_ok, "detail": "honestly marked PENDING EXTERNAL SIGN-OFF" if gov_ok else "missing or invalid"})
    print(f"[p10-gate] {'PASS' if gov_ok else 'FAIL'} governance_accreditation_packs")

    # 5. Platform boundary
    r_pb = run_cmd([sys.executable, "tools/check_platform_boundary.py"], timeout=60)
    pb_ok = r_pb.returncode == 0 and "0 violations" in r_pb.stdout
    checks.append({"name": "platform_boundary", "pass": pb_ok, "detail": r_pb.stdout.strip().splitlines()[-1] if r_pb.stdout.strip() else ""})
    print(f"[p10-gate] {'PASS' if pb_ok else 'FAIL'} platform_boundary")

    # 6. Static gate
    r_sg = run_cmd([sys.executable, "tools/static_gate.py"], timeout=120)
    sg_ok = r_sg.returncode == 0 and "gate=PASS blocking=0" in r_sg.stdout
    checks.append({"name": "static_gate", "pass": sg_ok, "detail": r_sg.stdout.strip().splitlines()[-1] if r_sg.stdout.strip() else ""})
    print(f"[p10-gate] {'PASS' if sg_ok else 'FAIL'} static_gate")

    all_ok = all(c["pass"] for c in checks)
    report = {
        "schema": "ysbase.phase10_gate/1",
        "generated_at_utc": utc_now(),
        "checks": checks,
        "external_pending": [
            "p10-t1: bare-metal multi-TB 100M-200M citizen row audited benchmark",
            "p10-t2: 90-180 days continuous live shadow traffic parity",
            "p10-t4: 24/7 follow-the-sun SRE staffing & quarterly fire drills",
            "p10-t5: formal legal, cybersecurity, and national-infrastructure sign-off",
        ],
        "overall": "PASS" if all_ok else "FAIL",
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"[p10-gate] overall={report['overall']} -> {OUT_PATH.relative_to(ROOT).as_posix()}")
    if not all_ok and os.environ.get("GITHUB_ACTIONS") == "true":
        failed = "; ".join(f"{c['name']}: {str(c.get('detail', ''))[:120]}" for c in checks if not c["pass"])
        print(f"::error title=phase10_gate::FAILED checks: {failed[:400]}")
    print("PHASE10_GATE_OK" if all_ok else "PHASE10_GATE_FAIL")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
