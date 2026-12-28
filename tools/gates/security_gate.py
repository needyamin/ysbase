#!/usr/bin/env python3
"""M6 gate check: Enterprise Security, Privacy & Compliance local engineering evidence.

Verifies every locally executable M6 control:
  1. AOT suite tests/test_enterprise_security.matrix (M6_SECURITY_TESTS_OK)
  2. Existing Phase 5 security suites (crypto/audit + TLS/SCRAM/RBAC/RLS)
  3. SBOM & secret/weak-crypto scan (docs/security/sbom_scan_report.json)
  4. Automated internal security assessment (docs/security/internal_security_assessment.json)
  5. Standalone audit checkpoint verifier (tools/verify_audit_checkpoint.py) positive + tamper drill
  6. All required M6 docs & proxy template present WITH explicit NON-CLAIM labels

Honesty note:
  This gate verifies LOCAL engineering controls only. It explicitly records
  remaining external/owner-gated items: independent third-party pen test,
  owner compliance sign-off, and Stage-1 native-tls mTLS (Spid3r OBS-002).

Writes docs/benchmarks/results/security/m6_gate.json.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
HARNESS = ROOT / "docs" / "benchmarks" / "results" / "security"
SBOM_REP = ROOT / "docs" / "security" / "sbom_scan_report.json"
SEC_REP = ROOT / "docs" / "security" / "internal_security_assessment.json"

REQUIRED_DOCS = [
    ("docs/security/KEY_HIERARCHY_AND_KMS.md", ["NON-CLAIM"]),
    ("docs/security/COMPLIANCE_CONTROL_MATRIX.md", ["NON-CLAIM", "27001", "27017", "27018", "27701", "27040"]),
    ("docs/security/PENTEST_SCOPE_AND_RFP.md", ["NON-CLAIM", "EXTERNAL / PENDING"]),
    ("docs/security/FIPS_140_3_GAP_ANALYSIS.md", ["NON-CLAIM", "FIPS 140-3"]),
    ("docs/security/TLS_POLICY.md", ["TLS 1.3", "OBS-002"]),
    ("SECURITY.md", ["NON-CLAIM", "security.txt", "CVE"]),
    (".well-known/security.txt", ["Contact:", "Expires:"]),
    ("deploy/mtls/nginx-mtls.conf", ["TLSv1.3", "ssl_verify_client"]),
]


def find_spid3r() -> Path:
    env = os.environ.get("SPID3R_BIN", "").strip()
    cands = [Path(env)] if env else []
    cands.extend([
        ROOT.parent / "spid3r" / "target" / "release" / "spid3r.exe",
        ROOT.parent / "spid3r" / "target" / "release" / "spid3r",
        ROOT / "spid3r-src" / "target" / "release" / "spid3r.exe",
    ])
    which = shutil.which("spid3r")
    if which:
        cands.append(Path(which))
    for c in cands:
        if c.is_file():
            return c
    raise RuntimeError("spid3r compiler binary not found")


def ensure_and_run_test(name: str, marker: str, spid3r: Path) -> dict:
    src = ROOT / "tests" / f"{name}.matrix"
    exe = ROOT / "build" / "ci" / f"{name}.exe"
    if not exe.is_file():
        exe.parent.mkdir(parents=True, exist_ok=True)
        rb = subprocess.run([str(spid3r), "build", str(src), "--release", "-o", str(exe)],
                            cwd=str(ROOT), capture_output=True, text=True, timeout=600)
        if rb.returncode != 0 or not exe.is_file():
            return {"name": name, "pass": False, "detail": f"build failed: {rb.stderr[-200:]}"}
    r = subprocess.run([str(exe)], cwd=str(ROOT), capture_output=True, text=True, timeout=300)
    txt = (r.stdout or "") + "\n" + (r.stderr or "")
    ok = r.returncode == 0 and marker in txt and "assertion failed" not in txt.lower()
    tail = " | ".join(txt.strip().splitlines()[-2:])[:180]
    return {"name": name, "pass": ok, "detail": tail}


def audit_verifier_drill() -> dict:
    tmp = Path(tempfile.mkdtemp(prefix="ysbase_m6_aud_"))
    try:
        gen = "0" * 64
        canon = "1|1766900000000|ys_admin|acme|r1|SELECT|abc123|ok"
        eh = hashlib.sha256(f"{gen}|{canon}".encode()).hexdigest()
        rec = {
            "seq": 1, "ts_ms": 1766900000000, "role": "ys_admin", "tenant_id": "acme",
            "req_id": "r1", "stmt_kind": "SELECT", "fingerprint": "abc123",
            "outcome": "ok", "prev_hash": gen, "entry_hash": eh,
        }
        seg = tmp / "audit_seg_1.jsonl"
        seg.write_text(json.dumps(rec) + "\n", encoding="utf-8")
        mr = eh
        cp = {
            "checkpoint_id": 1, "first_seq": 1, "last_seq": 1, "leaf_count": 1,
            "merkle_root": mr, "ts_ms": 1766900000000, "signature": "a" * 128,
        }
        (tmp / "audit_checkpoints.jsonl").write_text(json.dumps(cp) + "\n", encoding="utf-8")
        acanon = f"{gen}|1|1|1|{mr}|{'a' * 128}"
        ah = hashlib.sha256(acanon.encode()).hexdigest()
        anc = tmp / "anchor.jsonl"
        anc.write_text(json.dumps({
            "checkpoint_id": 1, "first_seq": 1, "last_seq": 1, "leaf_count": 1,
            "merkle_root": mr, "signature": "a" * 128,
            "prev_anchor_hash": gen, "anchor_hash": ah,
        }) + "\n", encoding="utf-8")

        tool = ROOT / "tools" / "verify_audit_checkpoint.py"
        r_ok = subprocess.run([sys.executable, str(tool), str(tmp), "--anchor", str(anc)],
                              capture_output=True, text=True, timeout=30)
        # Tamper 1 byte in segment -> MUST exit 1
        seg.write_text(json.dumps(rec).replace("ys_admin", "evil_usr") + "\n", encoding="utf-8")
        r_bad = subprocess.run([sys.executable, str(tool), str(tmp), "--anchor", str(anc)],
                               capture_output=True, text=True, timeout=30)
        ok = r_ok.returncode == 0 and "AUDIT_CHECKPOINT_OK" in r_ok.stdout and r_bad.returncode == 1 and "AUDIT_CHECKPOINT_FAIL" in r_bad.stdout
        return {"name": "audit_checkpoint_verifier_drill", "pass": ok, "detail": f"clean_rc={r_ok.returncode} tamper_rc={r_bad.returncode}"}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HARNESS / "m6_gate.json"))
    args = ap.parse_args()

    sp = find_spid3r()
    checks = [
        ensure_and_run_test("test_enterprise_security", "M6_SECURITY_TESTS_OK", sp),
        ensure_and_run_test("test_crypto_audit", "PHASE5_CRYPTO_AUDIT_TESTS_OK", sp),
        ensure_and_run_test("test_security_rls", "PHASE5_SECURITY_RLS_TESTS_OK", sp),
        audit_verifier_drill(),
    ]

    if not SBOM_REP.is_file():
        checks.append({"name": "sbom_scan", "pass": False, "detail": "sbom_scan_report.json missing"})
    else:
        sr = json.loads(SBOM_REP.read_text(encoding="utf-8"))
        checks.append({
            "name": "sbom_scan",
            "pass": sr.get("verdict") == "PASS" and int(sr.get("critical_high_count", 1)) == 0,
            "detail": f"files={sr.get('src_files_scanned')} deps={sr.get('engine_runtime_deps_count')} crit_high={sr.get('critical_high_count')}",
        })

    if not SEC_REP.is_file():
        checks.append({"name": "internal_security_assessment", "pass": False, "detail": "internal_security_assessment.json missing"})
    else:
        ar = json.loads(SEC_REP.read_text(encoding="utf-8"))
        checks.append({
            "name": "internal_security_assessment",
            "pass": ar.get("verdict") == "PASS" and int(ar.get("critical_high_open", 1)) == 0,
            "detail": f"passed={ar.get('passed')} failed={ar.get('failed')} crit_high_open={ar.get('critical_high_open')}",
        })

    doc_probs = []
    for rel, tokens in REQUIRED_DOCS:
        fp = ROOT / rel
        if not fp.is_file():
            doc_probs.append(f"missing:{rel}")
            continue
        txt = fp.read_text(encoding="utf-8")
        for tok in tokens:
            if tok not in txt:
                doc_probs.append(f"{rel}:missing({tok})")
    checks.append({
        "name": "m6_docs_and_non_claims",
        "pass": len(doc_probs) == 0,
        "detail": f"{len(REQUIRED_DOCS)}/{len(REQUIRED_DOCS)} docs valid" if not doc_probs else "; ".join(doc_probs),
    })

    overall = all(c["pass"] for c in checks)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    out_obj = {
        "schema": "ysbase.m6_gate/1",
        "gate": "M6",
        "generated_at_utc": now,
        "local_engineering_verdict": "OK" if overall else "FAIL",
        "external_pending": [
            "Independent third-party penetration test & signed summary letter (m6-t5)",
            "Owner sign-off on COMPLIANCE_CONTROL_MATRIX.md (m6-t4 / M6-G1)",
            "Stage-1 native-tls server-side mTLS client_ca (upstream Spid3r OBS-002; proxy template provided)",
            "Production Ed25519 release signing key ceremony & security.txt live email",
            "FIPS 140-3 CAVP/CMVP lab evaluation if required (NON-CLAIM)",
        ],
        "ok": overall,
        "checks": checks,
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(out_obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for c in checks:
        print(f"[m6-gate] {'PASS' if c['pass'] else 'FAIL'} {c['name']}: {c['detail']}")
    print(f"[m6-gate] local_engineering={out_obj['local_engineering_verdict']} -> {out}")
    print("M6_LOCAL_GATE_OK" if overall else "M6_LOCAL_GATE_FAIL")
    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(main())
