#!/usr/bin/env python3
"""M4-G1 gate check: declared SQL:2023-subset conformance corpus >= 98% pass
with 0 known wrong-result P0/P1 defects; 8/8 ORM matrix PASS; dump/restore
round-trip checksum-equal.

Reads the machine-readable artifacts produced by:
  - tools/sql_corpus_runner.py   -> docs/sql_corpus/latest.json
  - tools/run_orm_matrix.py      -> docs/benchmarks/results/sql/m4_g1_orm_matrix.json
  - tools/gates/ecosystem_gate.py -> docs/benchmarks/results/sql/m4_g1_ecosystem.json
  - tests/sql_corpus/known_diffs.json

Writes docs/benchmarks/results/sql/m4_g1_gate.json and prints M4_G1_GATE_OK on
pass (exit 0) or M4_G1_GATE_FAIL (exit 1).

Usage: python tools/gates/sql_conformance_gate.py
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
HARNESS = ROOT / "docs" / "benchmarks" / "results" / "sql"


def load_json(path: Path):
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--corpus-report", default=str(ROOT / "docs" / "sql_corpus" / "latest.json"))
    ap.add_argument("--known-diffs", default=str(ROOT / "tests" / "sql_corpus" / "known_diffs.json"))
    ap.add_argument("--orm-report", default=str(HARNESS / "m4_g1_orm_matrix.json"))
    ap.add_argument("--ecosystem-report", default=str(HARNESS / "m4_g1_ecosystem.json"))
    ap.add_argument("--out", default=str(HARNESS / "m4_g1_gate.json"))
    args = ap.parse_args()

    checks = []
    details = {}

    # 1. conformance corpus >= 98% pass, 0 fails, no known wrong-result P0/P1
    corpus = load_json(Path(args.corpus_report))
    kd_doc = load_json(Path(args.known_diffs)) or {"entries": []}
    if corpus is None:
        checks.append({"name": "conformance_corpus", "pass": False, "detail": "corpus report missing"})
    else:
        s = corpus.get("summary", {})
        cases = int(s.get("cases", 0))
        passed = int(s.get("pass", 0))
        known = int(s.get("known_diff", 0))
        failed = int(s.get("fail", 0))
        rate = (passed / cases) if cases else 0.0
        bad_kd = [e.get("id") for e in kd_doc.get("entries", []) if str(e.get("severity", "")).upper() in ("P0", "P1")]
        ok = cases > 0 and failed == 0 and rate >= 0.98 and len(bad_kd) == 0
        checks.append({
            "name": "conformance_corpus", "pass": ok,
            "detail": f"cases={cases} pass={passed} known_diff={known} fail={failed} strict_rate={rate * 100:.2f}% "
                      f"known_P0_P1={len(bad_kd)} threshold=98%",
        })
        details["corpus"] = {
            "cases": cases, "pass": passed, "known_diff": known, "fail": failed,
            "strict_pass_rate": round(rate, 6),
            "declared_pass_rate": s.get("declared_pass_rate"),
            "stale_known_diffs": s.get("stale_known_diffs", 0),
            "orphan_known_diffs": s.get("orphan_known_diffs", 0),
            "known_diffs": [
                {"id": e.get("id"), "severity": e.get("severity"), "summary": e.get("summary")}
                for e in kd_doc.get("entries", [])
            ],
            "known_wrong_result_P0_P1": len(bad_kd),
        }

    # 2. 8/8 ORM matrix PASS
    orm = load_json(Path(args.orm_report))
    if orm is None:
        checks.append({"name": "orm_matrix", "pass": False, "detail": "ORM matrix report missing"})
    else:
        orms = orm.get("orms", [])
        passed_n = sum(1 for o in orms if str(o.get("status", "")).upper() == "PASS")
        ok = len(orms) == 8 and passed_n == 8 and int(orm.get("failed", 1)) == 0
        checks.append({
            "name": "orm_matrix", "pass": ok,
            "detail": f"{passed_n}/{len(orms)} ORM/tool entries PASS (report total={orm.get('total')} passed={orm.get('passed')} failed={orm.get('failed')})",
        })
        details["orm_matrix"] = {
            "passed": passed_n, "total": len(orms),
            "entries": [{"orm": o.get("orm"), "status": o.get("status"), "version": o.get("version")} for o in orms],
        }

    # 3. dump/restore round-trip checksum-equal
    eco = load_json(Path(args.ecosystem_report))
    if eco is None:
        checks.append({"name": "dump_restore_roundtrip", "pass": False, "detail": "ecosystem report missing"})
    else:
        dr = eco.get("dump_restore", {})
        ok = (
            dr.get("ok") is True
            and dr.get("all_checksums_equal") is True
            and dr.get("dump_text_equal_after_restore") is True
            and dr.get("psql_restore_checksums_equal") is True
            and dr.get("trigger_restored") is True
            and dr.get("probe_queries_equal") is True
        )
        checks.append({
            "name": "dump_restore_roundtrip", "pass": ok,
            "detail": f"ok={dr.get('ok')} checksums_equal={dr.get('all_checksums_equal')} "
                      f"dump_text_equal={dr.get('dump_text_equal_after_restore')} "
                      f"psql_restore_equal={dr.get('psql_restore_checksums_equal')} "
                      f"trigger_restored={dr.get('trigger_restored')}",
        })
        details["dump_restore"] = {
            "ok": dr.get("ok"),
            "dump_a": dr.get("dump_a"),
            "restore_b": dr.get("restore_b"),
            "dump1_sha256": dr.get("dump1_sha256"),
            "tables": {k: v.get("checksum_equal") for k, v in (dr.get("tables") or {}).items()},
            "all_checksums_equal": dr.get("all_checksums_equal"),
            "dump_text_equal_after_restore": dr.get("dump_text_equal_after_restore"),
            "psql_restore_checksums_equal": dr.get("psql_restore_checksums_equal"),
            "trigger_restored": dr.get("trigger_restored"),
        }

    overall = all(c["pass"] for c in checks)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    report = {
        "schema": "ysbase.m4_g1_gate/1",
        "gate": "M4-G1",
        "generated_at_utc": now,
        "criteria": [
            "Declared SQL:2023-subset conformance corpus >= 98% pass with 0 known wrong-result P0/P1 defects",
            "8/8 ORM matrix PASS",
            "dump/restore round-trip checksum-equal",
        ],
        "overall": "PASS" if overall else "FAIL",
        "checks": checks,
        "details": details,
        "artifacts": {
            "corpus_report": str(Path(args.corpus_report)).replace("\\", "/"),
            "known_diffs": str(Path(args.known_diffs)).replace("\\", "/"),
            "orm_report": str(Path(args.orm_report)).replace("\\", "/"),
            "ecosystem_report": str(Path(args.ecosystem_report)).replace("\\", "/"),
        },
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for c in checks:
        print(f"[m4-g1] {'PASS' if c['pass'] else 'FAIL'} {c['name']}: {c['detail']}")
    print(f"[m4-g1] overall={report['overall']} -> {out}")
    print("M4_G1_GATE_OK" if overall else "M4_G1_GATE_FAIL")
    return 0 if overall else 1


if __name__ == "__main__":
    sys.exit(main())
