#!/usr/bin/env python3
"""M5-G2 gate check: Jepsen/Elle histories + live failover drill (RPO 0, RTO, zero split-brain).

Criterion (masterplan.html M5-G2):
  "Jepsen/Elle reports pass 100% of checked histories; failover drill shows
   RPO 0, automated RTO <= 30 s (operator-assisted <= 5 min), zero split-brain writes."

Note on automated vs operator-assisted failover:
  YSBASE intentionally implements explicit operator-assisted promotion
  (`src/repl/failover.matrix`: "Never performs silent auto-failover; verifies
  data integrity before promotion"). Therefore the operator-assisted RTO gate
  (<= 300,000 ms / 5 min) applies to real promote drills, and we additionally
  report whether measured RTO also fits within 30,000 ms.

Writes docs/benchmarks/results/reliability/m5_g2_gate.json (M5_G2_GATE_OK / M5_G2_GATE_FAIL).
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
HARNESS = ROOT / "docs" / "benchmarks" / "results" / "reliability"
T2_REPORT = HARNESS / "m5_t2_jepsen.json"
T2_GATE = HARNESS / "m5_t2_gate.json"
T3_REPORT = HARNESS / "m5_t3_chaos.json"
HIST_INDEX = HARNESS / "histories" / "index.json"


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


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_ha_binary(spid3r: Path) -> Path:
    src = ROOT / "tests" / "test_ha_failover.matrix"
    for cand in (ROOT / "build" / "ci" / "test_ha_failover.exe", ROOT / "build" / "test_ha_failover.exe"):
        if cand.is_file():
            em = cand.stat().st_mtime
            stale = src.stat().st_mtime > em
            if not stale:
                for p in (ROOT / "src").rglob("*.matrix"):
                    if p.stat().st_mtime > em:
                        stale = True
                        break
            if not stale:
                return cand
    exe = ROOT / "build" / "ci" / "test_ha_failover.exe"
    exe.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([str(spid3r), "build", str(src), "--release", "-o", str(exe)],
                       cwd=str(ROOT), capture_output=True, text=True, timeout=600)
    if r.returncode != 0 or not exe.is_file():
        raise RuntimeError(f"build failed: {r.stdout[-300:]} {r.stderr[-300:]}")
    return exe


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HARNESS / "m5_g2_gate.json"))
    args = ap.parse_args()

    checks: list[dict] = []
    details: dict = {}

    # 1. Jepsen/Elle 100% pass + failover invariants
    t2g = json.loads(T2_GATE.read_text(encoding="utf-8")) if T2_GATE.is_file() else None
    t2r = json.loads(T2_REPORT.read_text(encoding="utf-8")) if T2_REPORT.is_file() else None
    if t2g is None or t2r is None:
        checks.append({"name": "jepsen_elle_histories", "pass": False, "detail": "m5_t2 artifacts missing"})
    else:
        s = t2r.get("summary") or {}
        fo = t2g.get("details", {}).get("jepsen_report", {}).get("failover", {})
        ok1 = (
            t2g.get("overall") == "PASS"
            and t2r.get("overall") == "PASS"
            and int(s.get("histories_total", 0)) == 66
            and int(s.get("histories_passed", 0)) == 66
            and int(s.get("negative_controls_passed", 0)) == int(s.get("negative_controls_total", 0))
            and int(fo.get("split_brain_writes", 1)) == 0
            and int(fo.get("rpo_lost", 1)) == 0
            and bool(fo.get("fenced_after_promote_all"))
            and bool(fo.get("new_epoch_all_2"))
            and int(fo.get("rto_ms_max", 999999)) <= 30000
        )
        checks.append({
            "name": "jepsen_elle_histories",
            "pass": ok1,
            "detail": f"histories={s.get('histories_passed')}/{s.get('histories_total')} "
                      f"lin={s.get('linearizability_histories')} elle={s.get('elle_histories')} "
                      f"neg={s.get('negative_controls_passed')}/{s.get('negative_controls_total')} "
                      f"replicated={fo.get('histories')} split_brain={fo.get('split_brain_writes')} "
                      f"rpo_lost={fo.get('rpo_lost')} sim_rto_ms={fo.get('rto_ms_min')}..{fo.get('rto_ms_max')}",
        })
        details["jepsen_elle"] = {"summary": s, "failover": fo}

    # 2. Archived history SHA-256 verification
    idx = json.loads(HIST_INDEX.read_text(encoding="utf-8")) if HIST_INDEX.is_file() else None
    if idx is None:
        checks.append({"name": "archived_histories_sha256", "pass": False, "detail": "histories/index.json missing"})
    else:
        entries = idx.get("histories", [])
        bad = 0
        for e in entries:
            fp = ROOT / e["file"]
            if not fp.is_file():
                bad += 1
                continue
            data = json.loads(fp.read_text(encoding="utf-8"))
            if data.get("history_sha256") != e.get("history_sha256"):
                bad += 1
        ok2 = len(entries) == 66 and bad == 0
        checks.append({
            "name": "archived_histories_sha256",
            "pass": ok2,
            "detail": f"verified={len(entries) - bad}/{len(entries)} bad={bad}",
        })
        details["archived_histories"] = {"count": len(entries), "bad": bad}

    # 3. Chaos matrix real-TCP network partition failover drill
    t3r = json.loads(T3_REPORT.read_text(encoding="utf-8")) if T3_REPORT.is_file() else None
    if t3r is None:
        checks.append({"name": "chaos_tcp_failover", "pass": False, "detail": "m5_t3_chaos.json missing"})
    else:
        rows = {r["name"]: r for r in t3r.get("matrix", [])}
        net = rows.get("net_partition_failover", {}).get("observed", {})
        ok3 = (
            rows.get("net_partition_failover", {}).get("pass") is True
            and int(net.get("rpo_lost", 1)) == 0
            and int(net.get("split_brain_writes", 1)) == 0
            and bool(net.get("stale_refused"))
            and bool(net.get("fenced_refused"))
            and int(net.get("new_epoch", 0)) == 2
            and bool(net.get("verify_ok"))
            and 0 <= int(net.get("rto_ms", -1)) <= 300000
        )
        checks.append({
            "name": "chaos_tcp_failover",
            "pass": ok3,
            "detail": f"mode=operator_assisted rpo_lost={net.get('rpo_lost')} "
                      f"split_brain={net.get('split_brain_writes')} new_epoch={net.get('new_epoch')} "
                      f"rto_ms={net.get('rto_ms')} (limit<=300000ms) verify_ok={net.get('verify_ok')}",
        })
        details["chaos_tcp_failover"] = net

    # 4. Live fresh HA failover drill execution (RPO 0, 57P03 fencing, rebuild-as-standby)
    try:
        exe = ensure_ha_binary(find_spid3r())
        r = subprocess.run([str(exe)], cwd=str(ROOT), capture_output=True, text=True, timeout=180)
        txt = (r.stdout or "") + "\n" + (r.stderr or "")
        m = re.search(r"PHASE6_HA_FAILOVER_TESTS_OK\s+rto_ms=(\d+)", txt)
        rto_ms = int(m.group(1)) if m else -1
        ok4 = r.returncode == 0 and m is not None and 0 <= rto_ms <= 300000
        checks.append({
            "name": "live_ha_failover_drill",
            "pass": ok4,
            "detail": f"mode=operator_assisted rc={r.returncode} rto_ms={rto_ms} "
                      f"(<=300000ms operator limit; <=30000ms={rto_ms <= 30000}) exe={exe.name}",
        })
        details["live_ha_failover_drill"] = {
            "exe": str(exe).replace("\\", "/"),
            "rc": r.returncode,
            "rto_ms": rto_ms,
            "within_30s": 0 <= rto_ms <= 30000,
            "within_5min": 0 <= rto_ms <= 300000,
        }
    except Exception as exc:  # noqa: BLE001
        checks.append({"name": "live_ha_failover_drill", "pass": False, "detail": str(exc)})

    overall = all(c["pass"] for c in checks)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    out_obj = {
        "schema": "ysbase.m5_g2_gate/1",
        "gate": "M5-G2",
        "generated_at_utc": now,
        "failover_mode": "operator_assisted (explicit promote_standby; silent auto-failover intentionally disabled)",
        "criteria": [
            "Jepsen/Elle reports pass 100% of checked histories (66/66 + 13/13 negative controls)",
            "Archived histories SHA-256 integrity verified (66/66)",
            "Real-TCP network partition failover drill: RPO 0, zero split-brain writes, 57P03 fencing, RTO <= 5 min",
            "Live HA failover drill (Primary + Sync Standby + Async Replica): RPO 0, zero split-brain, rebuild checksum match, RTO <= 5 min",
        ],
        "verdict": "OK" if overall else "FAIL",
        "ok": overall,
        "checks": checks,
        "details": details,
        "artifacts": {
            "jepsen_report": "docs/benchmarks/results/reliability/m5_t2_jepsen.json",
            "chaos_report": "docs/benchmarks/results/reliability/m5_t3_chaos.json",
            "histories_index": "docs/benchmarks/results/reliability/histories/index.json",
            "ha_test": "tests/test_ha_failover.matrix",
        },
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(out_obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for c in checks:
        print(f"[m5-g2-gate] {'PASS' if c['pass'] else 'FAIL'} {c['name']}: {c['detail']}")
    print(f"[m5-g2-gate] overall={out_obj['verdict']} -> {out}")
    print("M5_G2_GATE_OK" if overall else "M5_G2_GATE_FAIL")
    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(main())
