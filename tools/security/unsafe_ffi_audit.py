#!/usr/bin/env python3
"""Phase 9 (p9-t2): Read-only unsafe FFI boundary audit for YSBASE & Spid3r.

Verifies:
  1. YSBASE platform boundary check (0 raw OS/FFI leaks outside src/platform/).
  2. Read-only invocation of Spid3r's tools/ci/check_unsafe_safety.py when the
     sibling spid3r repo is available (never modifies Spid3r source).

Writes artifacts/ecosystem/unsafe_ffi_audit.json and prints UNSAFE_FFI_AUDIT_OK.
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
OUT_PATH = ROOT / "artifacts" / "ecosystem" / "unsafe_ffi_audit.json"


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def find_spid3r_repo() -> Path | None:
    for cand in (ROOT.parent / "spid3r", ROOT / "spid3r-src"):
        if (cand / "tools" / "ci" / "check_unsafe_safety.py").is_file():
            return cand
    return None


def main() -> int:
    # 1. YSBASE platform boundary check
    r_pb = subprocess.run([sys.executable, "tools/check_platform_boundary.py"], cwd=str(ROOT), capture_output=True, text=True, timeout=60)
    pb_ok = r_pb.returncode == 0 and "0 violations" in r_pb.stdout

    # 2. Spid3r read-only unsafe allowlist & // SAFETY: comment audit
    sp_repo = find_spid3r_repo()
    if sp_repo is not None:
        r_sp = subprocess.run([sys.executable, "tools/ci/check_unsafe_safety.py"], cwd=str(sp_repo), capture_output=True, text=True, timeout=60)
        sp_ok = r_sp.returncode == 0
        sp_detail = (r_sp.stdout + " " + r_sp.stderr).strip()[:300]
        sp_checked = True
    else:
        sp_ok = True
        sp_checked = False
        sp_detail = "sibling spid3r repo not present; skipped"

    overall = pb_ok and sp_ok
    report = {
        "schema": "ysbase.unsafe_ffi_audit/1",
        "generated_at_utc": utc_now(),
        "ysbase_platform_boundary": {
            "ok": pb_ok,
            "detail": r_pb.stdout.strip().splitlines()[-1] if r_pb.stdout.strip() else r_pb.stderr.strip(),
        },
        "spid3r_unsafe_allowlist": {
            "checked": sp_checked,
            "ok": sp_ok,
            "detail": sp_detail,
            "note": "read-only automated check; formal independent third-party audit remains external",
        },
        "overall": "PASS" if overall else "FAIL",
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"[unsafe-audit] ysbase_boundary={pb_ok} spid3r_checked={sp_checked} spid3r_ok={sp_ok} -> {OUT_PATH.relative_to(ROOT).as_posix()}")
    if overall:
        print("UNSAFE_FFI_AUDIT_OK")
        return 0
    print("UNSAFE_FFI_AUDIT_FAIL")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
