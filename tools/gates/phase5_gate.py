#!/usr/bin/env python3
"""Phase 5 verification gate: multi-region locality/residency pinning,
cluster-wide consistent microsecond PITR, WORM immutable vault & weekly drills,
active-passive async DR + failback, and full primary-DC blackout drill."""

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


def main() -> int:
    if not SPID3R.exists():
        raise RuntimeError(f"Spid3r compiler not found at {SPID3R}")
    for td in ("build/tmp_p5_worm_test", "build/tmp_p5_g1_worm"):
        p = ROOT / td
        if p.exists():
            shutil.rmtree(p, ignore_errors=True)
    build_tmp = Path(tempfile.mkdtemp(prefix="ysbase_p5_aot_"))
    try:
        exe = build_tmp / ("test_phase5_multiregion_dr" + (".exe" if os.name == "nt" else ""))
        run([str(SPID3R), "build", "tests/test_phase5_multiregion_dr.matrix", "-o", str(exe), "--release"], "build test_phase5_multiregion_dr")
        run([str(exe)], "run test_phase5_multiregion_dr", timeout=180)
    finally:
        shutil.rmtree(build_tmp, ignore_errors=True)
        for td in ("build/tmp_p5_worm_test", "build/tmp_p5_g1_worm"):
            p = ROOT / td
            if p.exists():
                shutil.rmtree(p, ignore_errors=True)

    free_gb = shutil.disk_usage(ROOT).free / (1024 ** 3)
    print(f"DISK_FREE_GIB={free_gb:.1f} literal_multi_tb_fits={free_gb >= 2048.0}")
    run([sys.executable, "-B", "tools/check_platform_boundary.py"], "check_platform_boundary")
    run([sys.executable, "-B", "tools/static_gate.py"], "static_gate")
    print("\nPHASE5_GATE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
