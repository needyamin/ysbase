#!/usr/bin/env python3
"""Phase 2 Gate p2-g1 & p2-g2: Real kill-9 crash recovery harness + CLI bit-flip test."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
WORKER = ROOT / "build" / "crash_worker.exe"
YSBASED = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")


def run_crash_scenario(scenario: str, target_acks: int) -> None:
    tmp = Path(tempfile.mkdtemp(prefix=f"ysbase_crash_{scenario}_"))
    data_dir = tmp / "data"
    ack_file = tmp / "acks.csv"
    try:
        proc = subprocess.Popen(
            [str(WORKER), "run", str(data_dir), str(ack_file), scenario],
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        seen_acks = 0
        t0 = time.monotonic()
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("ACKED "):
                seen_acks = int(line.split()[1])
                if seen_acks >= target_acks:
                    break
            elif "ERR" in line:
                proc.kill()
                raise RuntimeError(f"{scenario}: worker error: {line}")

        # Abrupt kill-9 (TerminateProcess on Windows / SIGKILL on POSIX)
        proc.kill()
        proc.wait(timeout=5)
        kill_elapsed = time.monotonic() - t0
        if seen_acks < target_acks:
            raise RuntimeError(
                f"{scenario}: only reached {seen_acks} acks (wanted >= {target_acks})"
            )

        # Recover & verify 0 lost STRICT committed transactions
        rec = subprocess.run(
            [str(WORKER), "recover", str(data_dir), str(ack_file)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        print(f"[{scenario}] kill_after={kill_elapsed:.2f}s acked>={seen_acks} -> {rec.stdout.strip()}")
        if rec.returncode != 0 or "RECOVER_OK" not in rec.stdout:
            raise RuntimeError(f"{scenario}: recovery FAILED: {rec.stdout} {rec.stderr}")

        # Run read-only CLI verify on crashed/recovered directory
        ver = subprocess.run(
            [str(YSBASED), "verify", str(data_dir)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        if ver.returncode != 0:
            raise RuntimeError(f"{scenario}: ysbased verify FAILED after recovery:\n{ver.stdout}\n{ver.stderr}")
        print(f"[{scenario}] ysbased verify: OK")

        # Live CLI bit-flip test on wal_storm / checkpoint_storm
        if scenario == "checkpoint_storm":
            segs = sorted(data_dir.glob("seg_*.seg"))
            if not segs:
                raise RuntimeError("expected at least one .seg file for bit-flip test")
            sp = segs[0]
            orig = sp.read_bytes()
            # Flip 1 bit inside first page payload
            tampered = bytearray(orig)
            tampered[128] ^= 0x01
            sp.write_bytes(bytes(tampered))
            bad_v = subprocess.run(
                [str(YSBASED), "verify", str(data_dir)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            if bad_v.returncode != 1 or "CORRUPT" not in bad_v.stdout:
                raise RuntimeError(f"expected verify exit 1 on bit-flipped .seg, got {bad_v.returncode}: {bad_v.stdout}")
            sp.write_bytes(orig)
            ok_v = subprocess.run(
                [str(YSBASED), "verify", str(data_dir)],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            if ok_v.returncode != 0:
                raise RuntimeError(f"expected verify exit 0 after restoring .seg: {ok_v.stdout}")
            print(f"[{scenario}] CLI bit-flip .seg check: CAUGHT & RESTORED OK")

            wals = sorted(data_dir.glob("wal_*.wal"))
            if wals and wals[0].stat().st_size > 20:
                wp = wals[0]
                worig = wp.read_bytes()
                wtamp = bytearray(worig)
                wtamp[16] ^= 0x01
                wp.write_bytes(bytes(wtamp))
                bad_w = subprocess.run(
                    [str(YSBASED), "verify", str(data_dir)],
                    cwd=str(ROOT),
                    capture_output=True,
                    text=True,
                )
                if bad_w.returncode != 1 or "CORRUPT" not in bad_w.stdout:
                    raise RuntimeError(f"expected verify exit 1 on bit-flipped .wal, got {bad_w.returncode}: {bad_w.stdout}")
                wp.write_bytes(worig)
                print(f"[{scenario}] CLI bit-flip .wal check: CAUGHT & RESTORED OK")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    if not WORKER.is_file() or not YSBASED.is_file():
        print(f"ERROR: missing binaries ({WORKER}, {YSBASED})")
        return 1
    print("=== PHASE 2 REAL KILL-9 CRASH RECOVERY & CLI BIT-FLIP HARNESS ===")
    run_crash_scenario("wal_storm", 120)
    run_crash_scenario("checkpoint_storm", 120)
    run_crash_scenario("compact_storm", 120)
    print("CRASH_RECOVERY_GATE: PASS (0 lost STRICT committed txns across all 3 scenarios)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
