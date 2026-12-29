#!/usr/bin/env python3
"""Phase 9 unified verification gate: Language Runtime Hardening & Ecosystem Maturity.

Verifies:
  1. AOT test suite tests/test_phase9_runtime_ecosystem.matrix (memory governor + <1ms GC SLA)
  2. Read-only unsafe FFI audit (tools/security/unsafe_ffi_audit.py)
  3. SBOM/SLSA refresh & verification + signed LTS release pipeline (tools/release/lts_release.py)
  4. All 4 official integration connectors (tools/gates/test_integrations.py)
  5. Platform boundary check (0 violations) & static gate (gate=PASS blocking=0)

Writes artifacts/ecosystem/phase9_gate.json and prints PHASE9_GATE_OK.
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
TEST_SRC = ROOT / "tests" / "test_phase9_runtime_ecosystem.matrix"
TEST_EXE = ROOT / "build" / "ci" / f"test_phase9_runtime_ecosystem{EXE_SUFFIX}"
OUT_PATH = ROOT / "artifacts" / "ecosystem" / "phase9_gate.json"


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def run_cmd(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)


def main() -> int:
    checks: list[dict] = []

    # 1. AOT runtime governor & GC SLA suite
    TEST_EXE.parent.mkdir(parents=True, exist_ok=True)
    r_b = run_cmd([str(SPID3R), "build", str(TEST_SRC), "--release", "-o", str(TEST_EXE)], timeout=300)
    if r_b.returncode != 0 or not TEST_EXE.is_file():
        t_ok = False
        t_detail = (r_b.stdout + "\n" + r_b.stderr).strip()[-300:]
    else:
        r_t = run_cmd([str(TEST_EXE)], timeout=300)
        t_ok = r_t.returncode == 0 and "TEST_PHASE9_RUNTIME_ECOSYSTEM_OK" in r_t.stdout
        t_detail = " | ".join(r_t.stdout.strip().splitlines()[-3:]) if r_t.stdout.strip() else r_t.stderr.strip()[-300:]
    checks.append({"name": "aot_test_phase9", "pass": t_ok, "detail": t_detail})
    print(f"[p9-gate] {'PASS' if t_ok else 'FAIL'} aot_test_phase9: {t_detail}")

    # 2. Unsafe FFI audit (read-only on Spid3r)
    r_ua = run_cmd([sys.executable, "tools/security/unsafe_ffi_audit.py"], timeout=120)
    ua_ok = r_ua.returncode == 0 and "UNSAFE_FFI_AUDIT_OK" in r_ua.stdout
    checks.append({"name": "unsafe_ffi_audit", "pass": ua_ok, "detail": r_ua.stdout.strip().splitlines()[0] if r_ua.stdout.strip() else r_ua.stderr.strip()})
    print(f"[p9-gate] {'PASS' if ua_ok else 'FAIL'} unsafe_ffi_audit")

    # 3. Build & verify signed LTS release (refreshes SBOM/SLSA linkage automatically)
    r_lts = run_cmd([sys.executable, "tools/release/lts_release.py", "--build", "--verify"], timeout=120)
    lts_ok = r_lts.returncode == 0 and "LTS_RELEASE_VERIFIED_OK" in r_lts.stdout
    checks.append({"name": "lts_signed_release", "pass": lts_ok, "detail": " | ".join(r_lts.stdout.strip().splitlines())[:220]})
    print(f"[p9-gate] {'PASS' if lts_ok else 'FAIL'} lts_signed_release")

    # 4. Official integration connectors suite
    r_in = run_cmd([sys.executable, "tools/gates/test_integrations.py"], timeout=120)
    in_ok = r_in.returncode == 0 and "INTEGRATIONS_TEST_OK" in r_in.stdout
    checks.append({"name": "official_integrations", "pass": in_ok, "detail": r_in.stdout.strip().splitlines()[-1] if r_in.stdout.strip() else r_in.stderr.strip()})
    print(f"[p9-gate] {'PASS' if in_ok else 'FAIL'} official_integrations")

    # 5. Platform boundary
    r_pb = run_cmd([sys.executable, "tools/check_platform_boundary.py"], timeout=60)
    pb_ok = r_pb.returncode == 0 and "0 violations" in r_pb.stdout
    checks.append({"name": "platform_boundary", "pass": pb_ok, "detail": r_pb.stdout.strip().splitlines()[-1] if r_pb.stdout.strip() else ""})
    print(f"[p9-gate] {'PASS' if pb_ok else 'FAIL'} platform_boundary")

    # 6. Static gate
    r_sg = run_cmd([sys.executable, "tools/static_gate.py"], timeout=120)
    sg_ok = r_sg.returncode == 0 and "gate=PASS blocking=0" in r_sg.stdout
    checks.append({"name": "static_gate", "pass": sg_ok, "detail": r_sg.stdout.strip().splitlines()[-1] if r_sg.stdout.strip() else ""})
    print(f"[p9-gate] {'PASS' if sg_ok else 'FAIL'} static_gate")

    all_ok = all(c["pass"] for c in checks)
    report = {
        "schema": "ysbase.phase9_gate/1",
        "generated_at_utc": utc_now(),
        "checks": checks,
        "overall": "PASS" if all_ok else "FAIL",
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"[p9-gate] overall={report['overall']} -> {OUT_PATH.relative_to(ROOT).as_posix()}")
    if not all_ok and os.environ.get("GITHUB_ACTIONS") == "true":
        failed = "; ".join(f"{c['name']}: {str(c.get('detail', ''))[:120]}" for c in checks if not c["pass"])
        print(f"::error title=phase9_gate::FAILED checks: {failed[:400]}")
    print("PHASE9_GATE_OK" if all_ok else "PHASE9_GATE_FAIL")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
