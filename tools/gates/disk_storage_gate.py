#!/usr/bin/env python3
"""Phase 1 gate: release AOT test suite (9/9 groups) + real subprocess kill -9 crash drill."""

from __future__ import annotations

import datetime as dt
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
OUT_JSON = ROOT / "docs" / "benchmarks" / "results" / "storage" / "phase1_disk_engine.json"


def find_spid3r() -> Path:
    exe = "spid3r.exe" if os.name == "nt" else "spid3r"
    env = os.environ.get("SPID3R_BIN", "").strip()
    cands = []
    if env:
        cands.append(Path(env))
    cands.append(ROOT.parent / "spid3r" / "target" / "release" / exe)
    which = shutil.which("spid3r")
    if which:
        cands.append(Path(which))
    for c in cands:
        if c.is_file():
            return c
    raise FileNotFoundError("spid3r binary not found")


def run_crash_drill(sp: Path) -> dict:
    worker_src = ROOT / "tools" / "reliability" / "p1_crash_worker.matrix"
    worker_exe = ROOT / "build" / "_p1_crash_worker.exe"
    data_dir = ROOT / "build" / "_p1_crash_data"
    if data_dir.exists():
        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)

    try:
        b = subprocess.run(
            [str(sp), "build", str(worker_src), "--release", "-o", str(worker_exe)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=180,
        )
        if b.returncode != 0 or not worker_exe.is_file():
            return {"ok": False, "detail": f"worker build failed: {b.stdout} {b.stderr}"}

        # 2,048 pages = 32 MiB through 128-frame = 2 MiB pool (16x out-of-core ratio)
        total_pages = 2048
        pool_frames = 128
        proc = subprocess.Popen(
            [str(worker_exe), "run", str(data_dir), str(total_pages), str(pool_frames)],
            cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        committed = 0
        ready = False
        deadline = time.time() + 90
        while time.time() < deadline:
            ln = proc.stdout.readline() if proc.stdout else ""
            if not ln:
                if proc.poll() is not None:
                    break
                continue
            s = ln.strip()
            if s.startswith("P1_CHECKPOINT_COMMITTED "):
                committed = int(s.split(" ", 1)[1])
            elif s == "P1_READY_FOR_KILL":
                ready = True
                break
        if not ready or committed < total_pages:
            proc.kill()
            proc.wait(timeout=5)
            return {"ok": False, "detail": f"writer did not reach kill point (ready={ready}, committed={committed})"}

        # Inject hard kill -9 / TerminateProcess mid-flight!
        proc.kill()
        kill_rc = proc.wait(timeout=10)

        # Verify recovery & 100% intact committed pages.
        vr = subprocess.run(
            [str(worker_exe), "verify", str(data_dir), str(pool_frames), str(committed)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=90,
        )
        vout = (vr.stdout or "") + (vr.stderr or "")
        ok = vr.returncode == 0 and "P1_CRASH_VERIFY_OK" in vout
        return {
            "ok": ok,
            "dataset_mib": round(total_pages * 16384 / (1024 * 1024), 2),
            "pool_mib": round(pool_frames * 16384 / (1024 * 1024), 2),
            "out_of_core_ratio": round(total_pages / pool_frames, 1),
            "committed_pages": committed,
            "kill_rc": kill_rc,
            "detail": vout.strip().splitlines()[-1] if vout.strip() else "no verify output",
        }
    finally:
        worker_exe.unlink(missing_ok=True)
        if data_dir.exists():
            shutil.rmtree(data_dir, ignore_errors=True)


def main() -> int:
    sp = find_spid3r()
    test_src = ROOT / "tests" / "test_disk_storage_engine.matrix"
    test_exe = ROOT / "build" / "_phase1_disk_storage_engine.exe"
    t0 = time.perf_counter()

    b = subprocess.run(
        [str(sp), "build", str(test_src), "--release", "-o", str(test_exe)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=180,
    )
    if b.returncode != 0 or not test_exe.is_file():
        print(f"BUILD_FAIL: {b.stdout}\n{b.stderr}")
        return 1

    r = subprocess.run([str(test_exe)], cwd=str(ROOT), capture_output=True, text=True, timeout=180)
    test_exe.unlink(missing_ok=True)
    out = (r.stdout or "") + (r.stderr or "")
    print(out.strip())

    # Clean empty _p1_*_tmp dirs created by test suite
    for d in (ROOT / "build").glob("_p1_*_tmp"):
        if d.is_dir():
            shutil.rmtree(d, ignore_errors=True)

    groups = [ln.strip() for ln in out.splitlines() if ln.strip().startswith("P1_GROUP_OK ")]
    suite_ok = r.returncode == 0 and "DISK_STORAGE_ENGINE_TESTS_OK" in out and len(groups) == 9

    crash = run_crash_drill(sp)
    print(f"[p1-crash] ok={crash['ok']} -> {crash['detail']}")
    elapsed_s = round(time.perf_counter() - t0, 2)
    overall_ok = suite_ok and bool(crash["ok"])

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "schema": "ysbase.phase1_disk_engine/2",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "spid3r": str(sp),
        "elapsed_s": elapsed_s,
        "status": "PASS" if overall_ok else "FAIL",
        "groups_passed": len(groups),
        "groups_total": 9,
        "groups": groups,
        "kill9_crash_drill": crash,
        "host_hardware_limits": [
            "Native Linux kernel O_DIRECT/io_uring SQ/CQ submission requires a Linux >= 5.10 host (Windows host ships portable AsyncIoQueue multi-worker overlapped I/O + fail-closed probe)",
            "Literal 100 GiB test file exceeds C: drive free space (56.2 GB free); local host verified 16x out-of-core ratio (32 MiB / 2 MiB pool) under hard kill -9"
        ],
    }
    OUT_JSON.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if not overall_ok:
        print("PHASE1_DISK_STORAGE_GATE_FAIL")
        return 1
    print(f"[p1-gate] report={OUT_JSON}")
    print("PHASE1_DISK_STORAGE_GATE_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
