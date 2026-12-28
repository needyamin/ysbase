#!/usr/bin/env python3
"""M5-T2 gate check: Jepsen/Elle verification evidence.

Verifies:
  1. tools/reliability/jepsen_runner.py report (docs/benchmarks/results/reliability/m5_t2_jepsen.json):
     overall PASS, zero failures, all 9 workload groups ok, every history
     passes its own contract (linearizability for register/list; core_ok for
     Elle RC; si_ok for Elle RR), re-runs are byte-identical, all archived
     history files exist and hash-verify, negative controls pass, and the
     failover aggregates show zero split-brain writes / zero RPO loss.
  2. AOT test suite tests/test_jepsen_elle.matrix (binary prints M5_T2_TESTS_OK).

Writes docs/benchmarks/results/reliability/m5_t2_gate.json and prints M5_T2_GATE_OK on
pass (exit 0) or M5_T2_GATE_FAIL (exit 1).

Usage: python tools/gates/jepsen_gate.py
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
HARNESS = ROOT / "docs" / "benchmarks" / "results" / "reliability"


def load_json(path: Path):
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def canonical_hash(obj) -> str:
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", default=str(HARNESS / "m5_t2_jepsen.json"))
    ap.add_argument("--test-exe", default="")
    ap.add_argument("--out", default=str(HARNESS / "m5_t2_gate.json"))
    args = ap.parse_args()

    checks = []
    details = {}

    # ------------------------------------------------------------------
    # 1. Jepsen/Elle report
    # ------------------------------------------------------------------
    rep = load_json(Path(args.report))
    if rep is None:
        checks.append({"name": "jepsen_report", "pass": False, "detail": "m5_t2_jepsen.json missing"})
    else:
        s = rep.get("summary", {})
        groups = rep.get("groups", {})
        failures = rep.get("failures", [])
        fo = rep.get("failover", {})
        ac = rep.get("anomaly_classes", {})
        rc = ac.get("RC", {})
        rr = ac.get("RR", {})
        core_keys = ("g0", "g1a", "g1b", "g1c")
        si_keys = ("g0", "g1a", "g1b", "g1c", "g_single", "g2_item", "non_repeatable")

        ok = (
            rep.get("overall") == "PASS"
            and not failures
            and int(s.get("groups_total", 0)) == 9
            and int(s.get("groups_ok", 0)) == 9
            and all(bool(g.get("ok")) for g in groups.values())
            and int(s.get("histories_total", 0)) >= 66
            and int(s.get("histories_passed", 0)) == int(s.get("histories_total", 0))
            and int(s.get("linearizability_histories", 0)) >= 38
            and int(s.get("elle_histories", 0)) >= 28
            and int(s.get("failover_histories", 0)) >= 26
            and int(s.get("determinism_checks", 0)) >= 66
            and int(s.get("determinism_passed", 0)) == int(s.get("determinism_checks", 0))
            and int(s.get("archive_files", 0)) == int(s.get("histories_total", 0))
            and int(s.get("archive_verified", 0)) == int(s.get("archive_files", 0))
            and int(s.get("negative_controls_total", 0)) >= 13
            and int(s.get("negative_controls_passed", 0)) == int(s.get("negative_controls_total", 0))
            # failover aggregates: zero split-brain writes, zero RPO loss,
            # fencing holds everywhere, epoch 2 everywhere, measured RTO <= 30 s
            and int(fo.get("split_brain_writes", 1)) == 0
            and int(fo.get("rpo_lost", 1)) == 0
            and bool(fo.get("fenced_after_promote_all"))
            and bool(fo.get("new_epoch_all_2"))
            and bool(fo.get("promo_ok_all"))
            and int(fo.get("refused", 0)) > 0
            and int(fo.get("failover_aborted", 0)) > 0
            and fo.get("rto_ms_max") is not None
            and 0 < int(fo.get("rto_ms_max")) <= 30000
            # isolation-level separation: RC has no core anomaly but shows the
            # classes RC permits; RR shows none of the SI-forbidden classes
            and all(int(rc.get(k, 1)) == 0 for k in core_keys)
            and all(int(rr.get(k, 1)) == 0 for k in si_keys)
            and int(rc.get("g2_item", 0)) > 0
            and int(rc.get("non_repeatable", 0)) > 0
        )
        checks.append({
            "name": "jepsen_report",
            "pass": ok,
            "detail": f"overall={rep.get('overall')} groups={s.get('groups_ok')}/{s.get('groups_total')} "
                      f"histories={s.get('histories_passed')}/{s.get('histories_total')} "
                      f"(lin={s.get('linearizability_histories')}, elle={s.get('elle_histories')}) "
                      f"determinism={s.get('determinism_passed')}/{s.get('determinism_checks')} "
                      f"archives={s.get('archive_verified')}/{s.get('archive_files')} "
                      f"neg_controls={s.get('negative_controls_passed')}/{s.get('negative_controls_total')} "
                      f"failover_histories={fo.get('histories')} split_brain={fo.get('split_brain_writes')} "
                      f"rpo_lost={fo.get('rpo_lost')} rto_ms_max={fo.get('rto_ms_max')} failures={len(failures)}",
        })
        details["jepsen_report"] = {
            "generated_at_utc": rep.get("generated_at_utc"),
            "duration_s": rep.get("duration_s"),
            "summary": s,
            "failover": fo,
            "anomaly_classes": ac,
            "failures": failures,
        }

    # ------------------------------------------------------------------
    # 2. Archived histories: every file exists and hash-verifies
    # ------------------------------------------------------------------
    if rep is not None:
        checked = 0
        problems = []
        for gname, g in rep.get("groups", {}).items():
            for d in g.get("details", []):
                rel = d.get("history_file", "")
                fp = ROOT / rel
                if not rel or not fp.is_file():
                    problems.append(f"{d.get('name')}: missing file {rel}")
                    continue
                try:
                    arch = json.loads(fp.read_text(encoding="utf-8"))
                except Exception as exc:  # noqa: BLE001
                    problems.append(f"{d.get('name')}: unreadable archive ({exc})")
                    continue
                h = arch.get("history", {})
                hsha = canonical_hash(h)
                if hsha != arch.get("history_sha256") or hsha != d.get("history_sha256"):
                    problems.append(f"{d.get('name')}: sha256 mismatch")
                    continue
                if arch.get("name") != d.get("name"):
                    problems.append(f"{d.get('name')}: name mismatch in archive")
                    continue
                # archive must carry the workload kind and a verdict
                if arch.get("model") not in ("register", "list", "elle"):
                    problems.append(f"{d.get('name')}: bad model")
                    continue
                if not isinstance(h, dict):
                    problems.append(f"{d.get('name')}: history missing")
                    continue
                checked += 1
        idx = load_json(HARNESS / "histories" / "index.json")
        idx_ok = idx is not None and int(idx.get("count", 0)) == checked and len(idx.get("histories", [])) == checked
        if not idx_ok:
            problems.append("histories/index.json count mismatch")
        ok = checked >= 66 and not problems
        checks.append({
            "name": "archived_histories",
            "pass": ok,
            "detail": f"verified={checked} index_ok={idx_ok} problems={len(problems)}"
                      + (f" first={problems[0]}" if problems else ""),
        })
        details["archived_histories"] = {"verified": checked, "problems": problems[:10], "index_ok": idx_ok}

    # ------------------------------------------------------------------
    # 3. AOT test suite
    # ------------------------------------------------------------------
    exe = Path(args.test_exe) if args.test_exe else None
    if exe is None:
        for cand in (ROOT / "build" / "ci" / "test_jepsen_elle.exe", ROOT / "build" / "test_jepsen_elle.exe"):
            if cand.is_file():
                exe = cand
                break
    if exe is None or not exe.is_file():
        checks.append({"name": "aot_test_m5_t2", "pass": False, "detail": "test_m5_t2 binary not found"})
    else:
        try:
            proc = subprocess.run([str(exe)], cwd=str(ROOT), capture_output=True, text=True, timeout=300)
            out = (proc.stdout or "") + "\n" + (proc.stderr or "")
            ok = proc.returncode == 0 and "M5_T2_TESTS_OK" in out and "assertion failed" not in out.lower()
            tail = " | ".join(out.strip().splitlines()[-2:]) if out.strip() else "no output"
            checks.append({
                "name": "aot_test_m5_t2",
                "pass": ok,
                "detail": f"rc={proc.returncode} exe={exe.name} output={tail[:160]}",
            })
            details["aot_test_m5_t2"] = {"exe": str(exe).replace("\\", "/"), "rc": proc.returncode, "output_tail": tail[:300]}
        except Exception as exc:  # noqa: BLE001
            checks.append({"name": "aot_test_m5_t2", "pass": False, "detail": f"run failed: {exc}"})

    overall = all(c["pass"] for c in checks)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    report = {
        "schema": "ysbase.m5_t2_gate/1",
        "gate": "M5-T2",
        "generated_at_utc": now,
        "criteria": [
            "Jepsen-style linearizability checks for registers and lists (single-node and replication/failover topologies)",
            "Elle-style snapshot-isolation and RC/RR anomaly checks (single-node and replication/failover topologies)",
            "All checked histories pass their isolation contract; RC/RR classes are distinguished",
            "Histories are archived with sha256 hashes and reproduce byte-identically on re-run",
            "Negative controls: corrupted/synthetic histories are rejected or classified as expected",
            "Failover histories: zero split-brain writes, RPO 0 on promoted standby, fencing holds, measured RTO <= 30 s",
            "AOT test suite tests/test_jepsen_elle.matrix passes",
        ],
        "overall": "PASS" if overall else "FAIL",
        "checks": checks,
        "details": details,
        "artifacts": {
            "jepsen_report": str(Path(args.report)).replace("\\", "/"),
            "histories_dir": "docs/benchmarks/results/reliability/histories/",
            "histories_index": "docs/benchmarks/results/reliability/histories/index.json",
            "aot_test": "tests/test_jepsen_elle.matrix",
        },
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for c in checks:
        print(f"[m5-t2-gate] {'PASS' if c['pass'] else 'FAIL'} {c['name']}: {c['detail']}")
    print(f"[m5-t2-gate] overall={report['overall']} -> {out}")
    print("M5_T2_GATE_OK" if overall else "M5_T2_GATE_FAIL")
    return 0 if overall else 1


if __name__ == "__main__":
    sys.exit(main())
