#!/usr/bin/env python3
"""Phase 8 unified verification gate: Enterprise Observability, Self-Healing Ops
& Zero-Downtime Upgrades.

Verifies:
  1. Kubernetes Operator reconciler self-test (deploy/k8s/operator/reconciler.py --self-test)
  2. IaC & observability artifact hygiene (K8s CRD/Operator, Ansible, Terraform,
     Prometheus SLO burn-rate rules, Grafana >= 12 panels strict JSON)
  3. AOT suite tests/test_phase8_ops_upgrades.matrix (TEST_PHASE8_OPS_UPGRADES_OK)
  4. M7 regression gate tools/gates/ops_scale_gate.py (M7_LOCAL_GATE_OK)
  5. Platform boundary check (0 violations) & static gate (gate=PASS blocking=0)

Writes artifacts/ops/phase8_gate.json and prints PHASE8_GATE_OK.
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
TEST_SRC = ROOT / "tests" / "test_phase8_ops_upgrades.matrix"
TEST_EXE = ROOT / "build" / "ci" / f"test_phase8_ops_upgrades{EXE_SUFFIX}"
OUT_PATH = ROOT / "artifacts" / "ops" / "phase8_gate.json"

REQUIRED_FILES = [
    "deploy/k8s/crd-ysbasecluster.yaml",
    "deploy/k8s/operator.yaml",
    "deploy/k8s/operator/reconciler.py",
    "deploy/ansible/inventory.ini",
    "deploy/ansible/site.yml",
    "deploy/ansible/roles/ysbase/tasks/main.yml",
    "deploy/terraform/main.tf",
    "deploy/terraform/variables.tf",
    "deploy/terraform/outputs.tf",
    "deploy/observability/prometheus-slo-rules.yml",
    "deploy/observability/grafana-ysbase-dashboard.json",
]


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def run_cmd(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)


def main() -> int:
    checks: list[dict] = []

    # 1. Operator reconciler self-test
    r_op = run_cmd([sys.executable, "deploy/k8s/operator/reconciler.py", "--self-test"], timeout=60)
    op_ok = r_op.returncode == 0 and "OPERATOR_RECONCILER_OK" in r_op.stdout
    checks.append({"name": "k8s_operator_reconciler", "pass": op_ok, "detail": r_op.stdout.strip().splitlines()[0] if r_op.stdout.strip() else r_op.stderr.strip()})
    print(f"[p8-gate] {'PASS' if op_ok else 'FAIL'} k8s_operator_reconciler")

    # 2. IaC & observability files
    missing = [f for f in REQUIRED_FILES if not (ROOT / f).is_file()]
    prom_txt = (ROOT / "deploy/observability/prometheus-slo-rules.yml").read_text(encoding="utf-8") if not missing else ""
    prom_ok = all(a in prom_txt for a in ("YsbaseSloFastBurnCritical", "YsbaseSloSlowBurnWarning", "YsbaseEmergencyReadOnly", "YsbaseNodeQuarantined"))
    dash_panels = 0
    dash_ok = False
    if not missing:
        dash = json.loads((ROOT / "deploy/observability/grafana-ysbase-dashboard.json").read_text(encoding="utf-8"))
        dash_panels = len(dash.get("panels", []))
        dash_ok = dash_panels >= 12
    iac_ok = not missing and prom_ok and dash_ok
    checks.append({"name": "iac_and_observability", "pass": iac_ok, "detail": f"files={len(REQUIRED_FILES) - len(missing)}/{len(REQUIRED_FILES)} prom_ok={prom_ok} panels={dash_panels}"})
    print(f"[p8-gate] {'PASS' if iac_ok else 'FAIL'} iac_and_observability: files={len(REQUIRED_FILES) - len(missing)}/{len(REQUIRED_FILES)} panels={dash_panels}")

    # 3. AOT suite
    TEST_EXE.parent.mkdir(parents=True, exist_ok=True)
    r_b = run_cmd([str(SPID3R), "build", str(TEST_SRC), "--release", "-o", str(TEST_EXE)], timeout=300)
    if r_b.returncode != 0 or not TEST_EXE.is_file():
        aot_ok = False
        aot_detail = (r_b.stdout + "\n" + r_b.stderr).strip()[-300:]
    else:
        r_t = run_cmd([str(TEST_EXE)], timeout=300)
        aot_ok = r_t.returncode == 0 and "TEST_PHASE8_OPS_UPGRADES_OK" in r_t.stdout
        aot_detail = " | ".join(r_t.stdout.strip().splitlines()[-3:]) if r_t.stdout.strip() else r_t.stderr.strip()[-300:]
    checks.append({"name": "aot_test_phase8", "pass": aot_ok, "detail": aot_detail})
    print(f"[p8-gate] {'PASS' if aot_ok else 'FAIL'} aot_test_phase8: {aot_detail}")

    # 4. M7 regression gate
    r_m7 = run_cmd([sys.executable, "tools/gates/ops_scale_gate.py"], timeout=300)
    m7_ok = r_m7.returncode == 0 and "M7_LOCAL_GATE_OK" in r_m7.stdout
    checks.append({"name": "m7_ops_scale_gate", "pass": m7_ok, "detail": r_m7.stdout.strip().splitlines()[-1] if r_m7.stdout.strip() else ""})
    print(f"[p8-gate] {'PASS' if m7_ok else 'FAIL'} m7_ops_scale_gate")

    # 5. Platform boundary
    r_pb = run_cmd([sys.executable, "tools/check_platform_boundary.py"], timeout=60)
    pb_ok = r_pb.returncode == 0 and "0 violations" in r_pb.stdout
    checks.append({"name": "platform_boundary", "pass": pb_ok, "detail": r_pb.stdout.strip().splitlines()[-1] if r_pb.stdout.strip() else ""})
    print(f"[p8-gate] {'PASS' if pb_ok else 'FAIL'} platform_boundary")

    # 6. Static gate
    r_sg = run_cmd([sys.executable, "tools/static_gate.py"], timeout=120)
    sg_ok = r_sg.returncode == 0 and "gate=PASS blocking=0" in r_sg.stdout
    checks.append({"name": "static_gate", "pass": sg_ok, "detail": r_sg.stdout.strip().splitlines()[-1] if r_sg.stdout.strip() else ""})
    print(f"[p8-gate] {'PASS' if sg_ok else 'FAIL'} static_gate")

    all_ok = all(c["pass"] for c in checks)
    report = {
        "schema": "ysbase.phase8_gate/1",
        "generated_at_utc": utc_now(),
        "checks": checks,
        "overall": "PASS" if all_ok else "FAIL",
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"[p8-gate] overall={report['overall']} -> {OUT_PATH.relative_to(ROOT).as_posix()}")
    if not all_ok and os.environ.get("GITHUB_ACTIONS") == "true":
        failed = "; ".join(f"{c['name']}: {str(c.get('detail', ''))[:120]}" for c in checks if not c["pass"])
        print(f"::error title=phase8_gate::FAILED checks: {failed[:400]}")
    print("PHASE8_GATE_OK" if all_ok else "PHASE8_GATE_FAIL")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
