#!/usr/bin/env python3
"""M5-T7 gate check: quarterly backup/restore/PITR game day evidence.

Verifies:
  1. AOT test suite tests/test_backup_dr_gameday.matrix passes (prints M5_T7_TESTS_OK).
  2. Game day drill evidence docs/benchmarks/results/reliability/m5_t7_gameday.json:
     verdict PASS, 5/5 restore drills (RPO 0, checksum match), 9/9 corruption
     detection checks caught, 12/12 receiver refusal checks passed.
  3. Published post-drill report docs/operations/BACKUP_DR_GAMEDAY_REPORT.md exists.

Writes docs/benchmarks/results/reliability/m5_t7_gate.json (M5_T7_GATE_OK / M5_T7_GATE_FAIL).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
HARNESS = ROOT / "docs" / "benchmarks" / "results" / "reliability"
EVIDENCE = HARNESS / "m5_t7_gameday.json"
REPORT = ROOT / "docs" / "operations" / "BACKUP_DR_GAMEDAY_REPORT.md"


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


def ensure_test_binary(spid3r: Path) -> Path:
    src = ROOT / "tests" / "test_backup_dr_gameday.matrix"
    exe = ROOT / "build" / "ci" / "test_backup_dr_gameday.exe"
    need = not exe.is_file()
    if not need:
        em = exe.stat().st_mtime
        if src.stat().st_mtime > em:
            need = True
        else:
            for p in (ROOT / "src").rglob("*.matrix"):
                if p.stat().st_mtime > em:
                    need = True
                    break
    if need:
        exe.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run([str(spid3r), "build", str(src), "--release", "-o", str(exe)],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=600)
        if r.returncode != 0 or not exe.is_file():
            raise RuntimeError(f"build failed: {r.stdout[-300:]} {r.stderr[-300:]}")
    return exe


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HARNESS / "m5_t7_gate.json"))
    args = ap.parse_args()

    checks: list[dict] = []

    # 1. AOT suite
    try:
        exe = ensure_test_binary(find_spid3r())
        r = subprocess.run([str(exe)], cwd=str(ROOT), capture_output=True, text=True, timeout=300)
        txt = (r.stdout or "") + "\n" + (r.stderr or "")
        ok = r.returncode == 0 and "M5_T7_TESTS_OK" in txt and "assertion failed" not in txt.lower()
        tail = " | ".join(txt.strip().splitlines()[-2:])[:200]
        checks.append({"name": "aot_test_m5_t7", "pass": ok, "detail": tail})
    except Exception as exc:  # noqa: BLE001
        checks.append({"name": "aot_test_m5_t7", "pass": False, "detail": str(exc)})

    # 2. Evidence JSON
    if not EVIDENCE.is_file():
        checks.append({"name": "gameday_evidence", "pass": False, "detail": "m5_t7_gameday.json missing"})
    else:
        ev = json.loads(EVIDENCE.read_text(encoding="utf-8"))
        s = ev.get("summary") or {}
        ev_ok = (
            ev.get("schema") == "ysbase.m5_t7_gameday/1"
            and ev.get("verdict") == "PASS"
            and ev.get("ok") is True
            and int(s.get("restore_drills_total", 0)) >= 5
            and int(s.get("restore_drills_passed", 0)) == int(s.get("restore_drills_total", 0))
            and int(s.get("corruption_total", 0)) >= 9
            and int(s.get("corruption_caught", 0)) == int(s.get("corruption_total", 0))
            and int(s.get("receiver_total", 0)) >= 12
            and int(s.get("receiver_passed", 0)) == int(s.get("receiver_total", 0))
            and int(s.get("max_rpo_lost_rows", 1)) == 0
        )
        checks.append({
            "name": "gameday_evidence",
            "pass": ev_ok,
            "detail": f"restores={s.get('restore_drills_passed')}/{s.get('restore_drills_total')} "
                      f"corruption={s.get('corruption_caught')}/{s.get('corruption_total')} "
                      f"receiver={s.get('receiver_passed')}/{s.get('receiver_total')} "
                      f"max_rpo_lost={s.get('max_rpo_lost_rows')} max_cli_rto_ms={s.get('max_cli_rto_ms')}",
        })

    # 3. Post-drill report
    if not REPORT.is_file():
        checks.append({"name": "post_drill_report", "pass": False, "detail": "BACKUP_DR_GAMEDAY_REPORT.md missing"})
    else:
        txt = REPORT.read_text(encoding="utf-8")
        missing = [k for k in ("RPO", "RTO", "Quarterly", "Corrupted", "Receiver", "Sign-off") if k.lower() not in txt.lower()]
        checks.append({
            "name": "post_drill_report",
            "pass": len(missing) == 0,
            "detail": "present" if not missing else f"missing sections: {missing}",
        })

    overall = all(c["pass"] for c in checks)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    out_obj = {
        "schema": "ysbase.m5_t7_gate/1",
        "gate": "M5-T7",
        "generated_at_utc": now,
        "verdict": "OK" if overall else "FAIL",
        "ok": overall,
        "checks": checks,
        "artifacts": {
            "evidence": "docs/benchmarks/results/reliability/m5_t7_gameday.json",
            "report": "docs/operations/BACKUP_DR_GAMEDAY_REPORT.md",
            "aot_test": "tests/test_backup_dr_gameday.matrix",
        },
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(out_obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for c in checks:
        print(f"[m5-t7-gate] {'PASS' if c['pass'] else 'FAIL'} {c['name']}: {c['detail']}")
    print(f"[m5-t7-gate] overall={out_obj['verdict']} -> {out}")
    print("M5_T7_GATE_OK" if overall else "M5_T7_GATE_FAIL")
    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(main())
