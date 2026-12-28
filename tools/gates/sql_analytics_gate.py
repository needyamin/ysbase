#!/usr/bin/env python3
"""M4-G2 gate check: window, recursive CTE, trigger and procedure workloads
match PostgreSQL 16 on the differential corpus, with every intentional
divergence documented.

Reads:
  - docs/benchmarks/results/sql/m4_g2_pg16_diff.json   (tools/pg_diff/analytics_gate.py)
  - tests/sql_known_divergences.json               (intentional divergences)

Writes docs/benchmarks/results/sql/m4_g2_gate.json and prints M4_G2_GATE_OK on
pass (exit 0) or M4_G2_GATE_FAIL (exit 1).

Usage: python tools/gates/sql_analytics_gate.py
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
HARNESS = ROOT / "docs" / "benchmarks" / "results" / "sql"
REQUIRED_SCENARIOS = [
    "window_workloads",
    "recursive_cte_workloads",
    "trigger_workloads",
    "procedure_workloads",
]
REQUIRED_ENTRY_FIELDS = [
    "id", "area", "severity", "status", "summary",
    "ysbase_behavior", "postgres_behavior", "rationale", "corpus_handling",
]


def load_json(path: Path):
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--diff-report", default=str(HARNESS / "m4_g2_pg16_diff.json"))
    ap.add_argument("--divergences", default=str(ROOT / "tests" / "sql_known_divergences.json"))
    ap.add_argument("--min-steps", type=int, default=150)
    ap.add_argument("--out", default=str(HARNESS / "m4_g2_gate.json"))
    args = ap.parse_args()

    checks = []
    details = {}

    # 1. differential corpus: all 4 workload areas present and 100% matched
    diff = load_json(Path(args.diff_report))
    if diff is None:
        checks.append({"name": "differential_corpus", "pass": False, "detail": "differential report missing"})
    else:
        scen = diff.get("scenarios", {})
        t = diff.get("totals", {})
        missing = [s for s in REQUIRED_SCENARIOS if s not in scen]
        per = {}
        scen_ok = True
        for s in REQUIRED_SCENARIOS:
            if s not in scen:
                continue
            e = scen[s]
            ok_s = int(e.get("steps", 0)) > 0 and int(e.get("matched", 0)) == int(e.get("steps", -1)) \
                and int(e.get("diverged", 1)) == 0
            per[s] = {"steps": int(e.get("steps", 0)), "matched": int(e.get("matched", 0)),
                      "diverged": int(e.get("diverged", 0)), "pass": ok_s}
            if not ok_s:
                scen_ok = False
        total_steps = int(t.get("steps", 0))
        total_matched = int(t.get("matched", 0))
        total_diverged = int(t.get("diverged", 1))
        ok = (
            not missing
            and scen_ok
            and diff.get("all_matched") is True
            and total_steps >= args.min_steps
            and total_matched == total_steps
            and total_diverged == 0
        )
        checks.append({
            "name": "differential_corpus", "pass": ok,
            "detail": f"scenarios={len(per)}/{len(REQUIRED_SCENARIOS)} missing={missing} "
                      f"steps={total_steps} matched={total_matched} diverged={total_diverged} "
                      f"all_matched={diff.get('all_matched')} min_steps={args.min_steps}",
        })
        details["differential"] = {
            "scenarios": per,
            "totals": {"steps": total_steps, "matched": total_matched, "diverged": total_diverged},
            "all_matched": diff.get("all_matched"),
            "engines": diff.get("engines"),
        }

    # 2. every intentional divergence documented
    div = load_json(Path(args.divergences))
    if div is None:
        checks.append({"name": "divergences_documented", "pass": False, "detail": "divergences file missing"})
    else:
        entries = div.get("entries", [])
        required_areas = div.get("required_areas", [])
        problems = []
        ids = set()
        areas = set()
        for i, e in enumerate(entries):
            for f in REQUIRED_ENTRY_FIELDS:
                if not str(e.get(f, "")).strip():
                    problems.append(f"entry[{i}] ({e.get('id', '?')}) missing field '{f}'")
            eid = e.get("id", "")
            if eid in ids:
                problems.append(f"duplicate id '{eid}'")
            ids.add(eid)
            areas.add(e.get("area", ""))
            st = str(e.get("status", "")).lower()
            if st not in ("intentional", "known-limit"):
                problems.append(f"{eid} status '{e.get('status')}' is not intentional/known-limit")
            sev = str(e.get("severity", "")).upper()
            if sev in ("P0", "P1") and st != "closed":
                problems.append(f"{eid} is an open {sev} divergence")
        missing_areas = [a for a in required_areas if a not in areas]
        if missing_areas:
            problems.append(f"required areas not documented: {missing_areas}")
        ok = len(entries) > 0 and not problems
        checks.append({
            "name": "divergences_documented", "pass": ok,
            "detail": f"entries={len(entries)} areas={sorted(areas)} missing_areas={missing_areas} "
                      f"problems={len(problems)}",
        })
        details["divergences"] = {
            "entries": len(entries),
            "areas": sorted(areas),
            "required_areas": required_areas,
            "missing_areas": missing_areas,
            "problems": problems,
            "ids": [e.get("id") for e in entries],
        }

    overall = all(c["pass"] for c in checks)
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    report = {
        "schema": "ysbase.m4_g2_gate/1",
        "gate": "M4-G2",
        "generated_at_utc": now,
        "criteria": [
            "Window, recursive CTE, trigger and procedure workloads match PostgreSQL 16 results on the differential corpus",
            "Every intentional divergence is documented",
        ],
        "overall": "PASS" if overall else "FAIL",
        "checks": checks,
        "details": details,
        "artifacts": {
            "diff_report": str(Path(args.diff_report)).replace("\\", "/"),
            "divergences": str(Path(args.divergences)).replace("\\", "/"),
        },
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for c in checks:
        print(f"[m4-g2] {'PASS' if c['pass'] else 'FAIL'} {c['name']}: {c['detail']}")
    print(f"[m4-g2] overall={report['overall']} -> {out}")
    print("M4_G2_GATE_OK" if overall else "M4_G2_GATE_FAIL")
    return 0 if overall else 1


if __name__ == "__main__":
    sys.exit(main())
