#!/usr/bin/env python3
"""M8 gate check: YamOS, Hardware Acceleration & Platform Parity (local checks).

Verifies:
  1. AOT test suites tests/test_platform_parity.matrix & tests/test_yamos_contracts.matrix
  2. Platform boundary check (0 violations outside src/platform/)
  3. Measured JSON benchmarks: m8_nvme.json & m8_ipc_vs_tcp.json
  4. Docs & workflow: PLATFORM_PARITY_MATRIX.md, nvme_and_platform.md, platform-matrix.yml

Writes docs/benchmarks/results/platform/m8_gate.json (M8_LOCAL_GATE_OK / M8_LOCAL_GATE_FAIL).
"""
from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
HARNESS = ROOT / "docs" / "benchmarks" / "results" / "platform"


def find_spid3r() -> Path:
    env = os.environ.get("SPID3R_BIN", "").strip()
    cands = [Path(env)] if env else []
    cands.extend([
        ROOT.parent / "spid3r" / "target" / "release" / "spid3r.exe",
        ROOT.parent / "spid3r" / "target" / "release" / "spid3r",
    ])
    which = shutil.which("spid3r")
    if which:
        cands.append(Path(which))
    for c in cands:
        if c.is_file():
            return c
    raise RuntimeError("spid3r binary not found")


def run_aot(name: str, marker: str, sp: Path) -> dict:
    src = ROOT / "tests" / f"{name}.matrix"
    exe = ROOT / "build" / "ci" / f"{name}.exe"
    if not exe.is_file():
        exe.parent.mkdir(parents=True, exist_ok=True)
        rb = subprocess.run([str(sp), "build", str(src), "--release", "-o", str(exe)],
                            cwd=str(ROOT), capture_output=True, text=True, timeout=300)
        if rb.returncode != 0:
            return {"name": name, "pass": False, "detail": rb.stderr[-200:]}
    r = subprocess.run([str(exe)], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    txt = (r.stdout or "") + "\n" + (r.stderr or "")
    ok = r.returncode == 0 and marker in txt and "assertion failed" not in txt.lower()
    return {"name": name, "pass": ok, "detail": " | ".join(txt.strip().splitlines()[-2:])[:160]}


def main() -> int:
    sp = find_spid3r()
    checks = [
        run_aot("test_platform_parity", "M8_PLATFORM_TESTS_OK", sp),
        run_aot("test_yamos_contracts", "PHASE8_YAMOS_CONTRACTS_OK", sp),
    ]

    rb = subprocess.run([sys.executable, str(ROOT / "tools" / "check_platform_boundary.py")],
                        cwd=str(ROOT), capture_output=True, text=True, timeout=30)
    checks.append({"name": "platform_boundary", "pass": rb.returncode == 0, "detail": (rb.stdout + rb.stderr).strip()[:160]})

    nvme_ok = False
    ipc_ok = False
    if (HARNESS / "m8_nvme.json").is_file():
        nv = json.loads((HARNESS / "m8_nvme.json").read_text(encoding="utf-8"))
        nvme_ok = nv.get("schema") == "ysbase.m8_nvme_bench/1" and len(nv.get("group_commit_curve", [])) == 5
    if (HARNESS / "m8_ipc_vs_tcp.json").is_file():
        ip = json.loads((HARNESS / "m8_ipc_vs_tcp.json").read_text(encoding="utf-8"))
        ipc_ok = ip.get("schema") == "ysbase.m8_ipc_vs_tcp/1" and float(ip.get("throughput_speedup_x", 0)) > 1.0
    checks.append({"name": "m8_benchmarks", "pass": nvme_ok and ipc_ok, "detail": f"nvme_ok={nvme_ok} ipc_ok={ipc_ok}"})

    req = [
        "docs/operations/PLATFORM_PARITY_MATRIX.md",
        "docs/benchmarks/nvme_and_platform.md",
        ".github/workflows/platform-matrix.yml",
        "src/platform/iouring_adapter.matrix",
    ]
    missing = [f for f in req if not (ROOT / f).is_file()]
    checks.append({"name": "m8_docs_and_workflow", "pass": len(missing) == 0, "detail": f"{len(req) - len(missing)}/{len(req)} present"})

    overall = all(c["pass"] for c in checks)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    out_obj = {
        "schema": "ysbase.m8_gate/1",
        "gate": "M8",
        "generated_at_utc": now,
        "local_engineering_verdict": "OK" if overall else "FAIL",
        "external_pending": [
            "Live mbedTLS 3.6.2 encrypted hostfwd pgwire traffic on YamOS QEMU (m8-t1)",
            "Bare-metal Linux/YamOS NVMe + NUMA + O_DIRECT benchmark (m8-t3)",
            "Physical TPM 2.0 unsealing & live kernel io_uring benchmark on Linux >= 5.10 (m8-t4, m8-t6)",
            "ARM64 Linux & macOS CI runner execution (m8-t5)",
        ],
        "ok": overall,
        "checks": checks,
    }
    HARNESS.mkdir(parents=True, exist_ok=True)
    out = HARNESS / "m8_gate.json"
    out.write_text(json.dumps(out_obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for c in checks:
        print(f"[m8-gate] {'PASS' if c['pass'] else 'FAIL'} {c['name']}: {c['detail']}")
    print(f"[m8-gate] local_engineering={out_obj['local_engineering_verdict']} -> {out}")
    print("M8_LOCAL_GATE_OK" if overall else "M8_LOCAL_GATE_FAIL")
    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(main())
