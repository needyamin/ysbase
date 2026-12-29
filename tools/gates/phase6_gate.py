#!/usr/bin/env python3
"""Phase 6 verification gate: FIPS 140-3 crypto gate & KATs, HSM/KMS + rotation
+ citizen crypto-shredding, enterprise identity federation + dual-CA rotation,
dynamic PII masking / ABAC / WORM audit / signed exports, SBOM + SLSA v1.0 provenance."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
from _spid3r_env import find_spid3r  # noqa: E402

SPID3R = find_spid3r()


def run(cmd: list[str], label: str, timeout: int = 300) -> None:
    print(f"\n=== [{label}] {' '.join(cmd)} ===", flush=True)
    r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)
    if r.stdout:
        print(r.stdout.rstrip(), flush=True)
    if r.stderr:
        print(r.stderr.rstrip(), file=sys.stderr, flush=True)
    if r.returncode != 0:
        raise RuntimeError(f"Step failed ({label}) rc={r.returncode}")


def windows_fips_enabled() -> str:
    if os.name != "nt":
        return "n/a"
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Lsa\FipsAlgorithmPolicy") as k:
            val, _ = winreg.QueryValueEx(k, "Enabled")
            return str(bool(val))
    except Exception:
        return "unknown"


def main() -> int:
    if not SPID3R.exists():
        raise RuntimeError(f"Spid3r compiler not found at {SPID3R}")
    td = ROOT / "build" / "tmp_p6_audit_worm"
    if td.exists():
        shutil.rmtree(td, ignore_errors=True)
    build_tmp = Path(tempfile.mkdtemp(prefix="ysbase_p6_aot_"))
    try:
        exe = build_tmp / ("test_phase6_security" + (".exe" if os.name == "nt" else ""))
        run([str(SPID3R), "build", "tests/test_phase6_security.matrix", "-o", str(exe), "--release"], "build test_phase6_security")
        run([str(exe)], "run test_phase6_security", timeout=180)
    finally:
        shutil.rmtree(build_tmp, ignore_errors=True)
        td = ROOT / "build" / "tmp_p6_audit_worm"
        if td.exists():
            shutil.rmtree(td, ignore_errors=True)

    run([sys.executable, "-B", "tools/security/sbom_slsa.py", "--verify"], "sbom_slsa")
    print(f"OS_FIPS_MODE_ENABLED={windows_fips_enabled()}")
    run([sys.executable, "-B", "tools/check_platform_boundary.py"], "check_platform_boundary")
    run([sys.executable, "-B", "tools/static_gate.py"], "static_gate")
    print("\nPHASE6_GATE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
