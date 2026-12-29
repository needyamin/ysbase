#!/usr/bin/env python3
"""YSBASE line-coverage measurement (M1).

Uses Spid3r's native VM line-coverage instrumentation:
    spid3r run --engine vm --coverage tests/test_*.matrix

Every test suite is executed from the repository root, per-file covered/total
lines are parsed from the coverage table, and results are aggregated per
src/<module>. Outputs:

  docs/quality/coverage_latest.json     machine-readable snapshot
  docs/quality/coverage_history.jsonl   append-only trend history (one line/run)
  docs/quality/COVERAGE.md              generated report

Core-module thresholds are blocking; non-core modules are reported for
visibility. Coverage is line coverage on the VM engine; the suites are
differential across tree / VM / AOT (AOT pass is verified separately by CI).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_JSON = ROOT / "docs" / "quality" / "coverage_latest.json"
DEFAULT_HISTORY = ROOT / "docs" / "quality" / "coverage_history.jsonl"
DEFAULT_MD = ROOT / "docs" / "quality" / "COVERAGE.md"

# M1 baseline thresholds for core modules (regression floors set just below the
# M1 measured baseline; ratcheted in later phases).
CORE_THRESHOLDS = {
    "storage": 62.0,
    "txn": 62.0,
    "sql": 50.0,
    "wire": 38.0,
    "crypto": 78.0,
    "repl": 50.0,
    "backup": 85.0,
}

# Spid3r BUG-001 (`--coverage` missing spawned-task lines) was fixed in v1.7.5;
# `wire` is now a blocking gated core module (measured 42.96%, 1,310/3,049 lines
# with spawned pgwire servers recorded; floor set to 38.0%).
EXCLUDED_FROM_GATE = {}

LINE_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)%\s+(\d+)/(\d+)\s+(.+?)\s*$")


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def run(cmd: list[str], timeout: int = 60) -> tuple[int, str, str]:
    try:
        p = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout or "", p.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"


def find_spid3r(explicit: str | None) -> Path:
    exe = "spid3r.exe" if os.name == "nt" else "spid3r"
    cands: list[Path] = []
    if explicit:
        cands.append(Path(explicit))
    env = os.environ.get("SPID3R_BIN", "").strip()
    if env:
        cands.append(Path(env))
    cands.extend([
        ROOT.parent / "spid3r" / "target" / "release" / exe,
        ROOT / "spid3r-src" / "target" / "release" / exe,
        ROOT / "spid3r" / "target" / "release" / exe,
    ])
    which = shutil.which("spid3r")
    if which:
        cands.append(Path(which))
    for c in cands:
        if c.is_file():
            return c
    raise FileNotFoundError("spid3r binary not found; pass --spid3r or set SPID3R_BIN")


def classify(path_str: str) -> tuple[str, str]:
    """Return (kind, normalized_path). kind: src_module name, 'tests', or 'other'."""
    try:
        p = Path(path_str).resolve()
        rel = p.relative_to(ROOT.resolve()).as_posix()
    except Exception:
        return "other", path_str
    if rel.startswith("src/"):
        parts = rel.split("/")
        return (parts[1] if len(parts) > 2 else "src"), rel
    if rel.startswith("tests/"):
        return "tests", rel
    return "other", rel


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spid3r", default=None)
    ap.add_argument("--out-json", default=str(DEFAULT_JSON))
    ap.add_argument("--history", default=str(DEFAULT_HISTORY))
    ap.add_argument("--out-md", default=str(DEFAULT_MD))
    ap.add_argument("--timeout", type=int, default=360)
    ap.add_argument("--skip-run", action="store_true", help="regenerate report from existing coverage_latest.json")
    args = ap.parse_args()

    out_json = Path(args.out_json)
    history_path = Path(args.history)

    if args.skip_run:
        report = json.loads(out_json.read_text(encoding="utf-8"))
    else:
        spid3r = find_spid3r(args.spid3r)
        _, ver_out, _ = run([str(spid3r), "version"], timeout=30)
        m = re.search(r"Version\s+([0-9][^\s]*)", ver_out)
        spid3r_ver = m.group(1) if m else "unknown"

        suites = []
        files: dict[str, dict] = {}
        suite_rows = []
        for t in sorted((ROOT / "tests").glob("test_*.matrix")):
            rel = t.relative_to(ROOT).as_posix()
            t0 = time.perf_counter()
            try:
                p = subprocess.run(
                    [str(spid3r), "run", "--engine", "vm", "--coverage", rel],
                    cwd=str(ROOT), capture_output=True, text=True, timeout=args.timeout,
                )
                rc, out, err = p.returncode, p.stdout or "", p.stderr or ""
            except subprocess.TimeoutExpired:
                rc, out, err = 124, "", "timeout"
            dur = round(time.perf_counter() - t0, 2)
            combined = out + "\n" + err
            passed = rc == 0 and "assertion failed" not in combined.lower() and "_OK" in combined
            tail = [ln.strip() for ln in combined.splitlines() if ln.strip() and not LINE_RE.match(ln)]
            suites.append({"suite": rel, "rc": rc, "passed": passed, "duration_s": dur, "tail": tail[-1][:160] if tail else ""})
            parsed_any = False
            # Spid3r writes the coverage table to stderr; parse both streams defensively.
            for ln in (out + "\n" + err).splitlines():
                mm = LINE_RE.match(ln)
                if not mm:
                    continue
                if mm.group(4).strip() == "(total)":
                    continue
                covered, total, path_str = int(mm.group(2)), int(mm.group(3)), mm.group(4).strip()
                kind, norm = classify(path_str)
                parsed_any = True
                rec = files.setdefault(norm, {"path": norm, "kind": kind, "covered": 0, "total": 0, "suites": []})
                # max across suites (a line covered by any suite counts once)
                rec["covered"] = max(rec["covered"], covered)
                rec["total"] = max(rec["total"], total)
                rec["suites"].append(rel)
            if not parsed_any:
                suites[-1]["note"] = "no coverage table parsed"

        modules: dict[str, dict] = {}
        for norm, rec in sorted(files.items()):
            kind = rec["kind"]
            mod = modules.setdefault(kind, {"module": kind, "files": 0, "covered": 0, "total": 0})
            mod["files"] += 1
            mod["covered"] += rec["covered"]
            mod["total"] += rec["total"]
        for name, mod in modules.items():
            mod["pct"] = round(100.0 * mod["covered"] / mod["total"], 2) if mod["total"] else 0.0
            if name in CORE_THRESHOLDS:
                mod["threshold_pct"] = CORE_THRESHOLDS[name]
                mod["core"] = True
                if name in EXCLUDED_FROM_GATE:
                    mod["excluded_from_gate"] = True
                    mod["exclusion_reason"] = EXCLUDED_FROM_GATE[name]
                    mod["threshold_met"] = None
                else:
                    mod["excluded_from_gate"] = False
                    mod["threshold_met"] = mod["pct"] >= CORE_THRESHOLDS[name]
            else:
                mod["threshold_pct"] = None
                mod["threshold_met"] = None
                mod["core"] = False

        core_mods = [m for m in modules.values() if m["core"] and not m.get("excluded_from_gate")]
        excluded_mods = [m for m in modules.values() if m.get("excluded_from_gate")]
        core_covered = sum(m["covered"] for m in core_mods)
        core_total = sum(m["total"] for m in core_mods)
        src_mods = [m for m in modules.values() if m["module"] not in ("tests", "other")]
        src_covered = sum(m["covered"] for m in src_mods)
        src_total = sum(m["total"] for m in src_mods)

        report = {
            "schema": "ysbase.coverage/1",
            "generated_at_utc": utc_now().isoformat().replace("+00:00", "Z"),
            "spid3r_version": spid3r_ver,
            "method": "spid3r run --engine vm --coverage tests/test_*.matrix (native line coverage); per-file max across suites, aggregated per src/<module>",
            "suites": suites,
            "suites_passed": sum(1 for s in suites if s["passed"]),
            "suites_total": len(suites),
            "modules": modules,
            "files": list(files.values()),
            "summary": {
                "src_covered": src_covered,
                "src_total": src_total,
                "src_pct": round(100.0 * src_covered / src_total, 2) if src_total else 0.0,
                "core_covered": core_covered,
                "core_total": core_total,
                "core_pct": round(100.0 * core_covered / core_total, 2) if core_total else 0.0,
                "core_thresholds_met": sum(1 for m in core_mods if m["threshold_met"]),
                "core_thresholds_total": len(core_mods),
                "excluded_from_gate": [m["module"] for m in excluded_mods],
            },
            "gate": {
                "verdict": "PASS" if files and all(s["passed"] for s in suites) and all(m["threshold_met"] for m in core_mods) else "FAIL",
                "failed_suites": [s["suite"] for s in suites if not s["passed"]],
                "failed_modules": [m["module"] for m in core_mods if not m["threshold_met"]],
                "coverage_files_parsed": len(files),
            },
        }
        out_json.parent.mkdir(parents=True, exist_ok=True)
        out_json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

        # Append-only trend history
        hist = {
            "generated_at_utc": report["generated_at_utc"],
            "src_pct": report["summary"]["src_pct"],
            "core_pct": report["summary"]["core_pct"],
            "modules": {k: v["pct"] for k, v in modules.items() if v["core"]},
            "suites_passed": report["suites_passed"],
            "suites_total": report["suites_total"],
        }
        with history_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(hist) + "\n")

    # ---- Markdown report ----
    s = report
    prev = None
    try:
        lines_hist = [json.loads(x) for x in history_path.read_text(encoding="utf-8").splitlines() if x.strip()]
        if len(lines_hist) >= 2 and lines_hist[-1]["generated_at_utc"] == s["generated_at_utc"]:
            prev = lines_hist[-2]
        elif lines_hist and lines_hist[-1]["generated_at_utc"] != s["generated_at_utc"]:
            prev = lines_hist[-1]
    except Exception:
        prev = None

    md = [
        "# YSBASE Line Coverage Report (M1)",
        "",
        f"- **Generated (UTC):** `{s['generated_at_utc']}`",
        f"- **Spid3r:** `{s['spid3r_version']}`",
        f"- **Method:** {s['method']}",
        f"- **Suites:** {s['suites_passed']} / {s['suites_total']} passed with coverage",
        f"- **Gate:** **{s['gate']['verdict']}** — failed suites: {s['gate']['failed_suites'] or 'none'}; core modules below threshold: {s['gate']['failed_modules'] or 'none'}",
        "",
        "## Core modules (blocking thresholds)",
        "",
        "| Module | Files | Lines covered | Lines total | Line coverage | Threshold | Status |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | :---: |",
    ]
    for name in CORE_THRESHOLDS:
        m = s["modules"].get(name)
        if not m:
            md.append(f"| `{name}` | 0 | 0 | 0 | 0.00% | {CORE_THRESHOLDS[name]:.0f}% | FAIL |")
            continue
        delta = ""
        if prev and name in prev.get("modules", {}):
            d = m["pct"] - prev["modules"][name]
            delta = f" ({d:+.2f} pts)" if abs(d) >= 0.005 else " (±0.00)"
        if m.get("excluded_from_gate"):
            status = "n/a (excluded — BUG-001)"
            thr = "—"
        else:
            status = "PASS" if m["threshold_met"] else "FAIL"
            thr = f"{m['threshold_pct']:.0f}%"
        md.append(
            f"| `{name}` | {m['files']} | {m['covered']:,} | {m['total']:,} | **{m['pct']:.2f}%**{delta} | {thr} | {status} |"
        )
    md.extend([
        "",
        f"- **Core modules total:** {s['summary']['core_covered']:,} / {s['summary']['core_total']:,} lines = **{s['summary']['core_pct']:.2f}%**",
        *[f"- **Excluded from gate:** `{m['module']}` — {m.get('exclusion_reason', '')}" for m in s['modules'].values() if m.get('excluded_from_gate')],
        f"- **All `src/` modules total:** {s['summary']['src_covered']:,} / {s['summary']['src_total']:,} lines = **{s['summary']['src_pct']:.2f}%**",
        "",
        "## All modules (informational)",
        "",
        "| Module | Files | Covered | Total | Line coverage |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ])
    for name, m in sorted(s["modules"].items(), key=lambda kv: -kv[1]["pct"]):
        md.append(f"| `{name}` | {m['files']} | {m['covered']:,} | {m['total']:,} | {m['pct']:.2f}% |")
    md.extend([
        "",
        "## Suites executed with coverage",
        "",
        "| Suite | Result | Duration (s) | Last line |",
        "| :--- | :---: | ---: | :--- |",
    ])
    for su in s["suites"]:
        md.append(f"| `{su['suite']}` | {'PASS' if su['passed'] else 'FAIL'} | {su['duration_s']} | `{su['tail']}` |")
    md.extend([
        "",
        "## Notes",
        "",
        "- Coverage is **native Spid3r VM line coverage** (`--coverage`). The test suites are differential across tree / VM / AOT; AOT pass is verified separately by `tools/ci_gate.py`.",
        "- Per-file numbers take the maximum covered/total across suites so a line covered by any suite counts once; totals are summed per `src/<module>`.",
        "- Thresholds are M1 baseline floors for core modules (set just below the measured baseline) and are ratcheted upward in later phases; non-core modules are informational at M1.",
        "- Known gap: `src/storage/sql_wal.matrix` (0/145 lines) is exercised only by the live server persistence test (`tools/e2e/persistence_e2e.py`), not by the VM suites; closing this gap is tracked for M5.",
        "- `wire` is now gated at `38%` after Spid3r v1.7.5 fixed BUG-001 (spawned-task lines are now recorded in VM coverage; measured `42.96%`, `1,310 / 3,049` lines).",
        "- Trend history is appended to `docs/quality/coverage_history.jsonl`; the delta vs the previous entry is shown next to each core module.",
        "",
        "## Reproduce",
        "",
        "```bash",
        "python tools/coverage_report.py",
        "```",
        "",
    ])
    Path(args.out_md).write_text("\n".join(md), encoding="utf-8")

    print(f"[coverage] suites {s['suites_passed']}/{s['suites_total']} passed | src {s['summary']['src_pct']:.2f}% | core {s['summary']['core_pct']:.2f}%")
    for name in CORE_THRESHOLDS:
        m = s["modules"].get(name)
        if m:
            if m.get("excluded_from_gate"):
                print(f"  {name:10s} {m['pct']:6.2f}%  excluded from gate (Spid3r BUG-001: spawn-task coverage gap)")
            else:
                print(f"  {name:10s} {m['pct']:6.2f}%  threshold {m['threshold_pct']:.0f}%  {'PASS' if m['threshold_met'] else 'FAIL'}")
    print(f"[coverage] gate={s['gate']['verdict']}")
    if s["gate"]["verdict"] != "PASS" and os.environ.get("GITHUB_ACTIONS") == "true":
        failed_suites = s["gate"].get("failed_suites", [])
        failed_modules = s["gate"].get("failed_modules", [])
        print(f"::error title=coverage_report::failed_suites={failed_suites} failed_modules={failed_modules}")
        for su in s.get("suites", []):
            if not su.get("passed"):
                print(f"::error title=coverage_suite::{su.get('suite')} rc={su.get('rc')} tail={su.get('tail', '')}")
    return 0 if s["gate"]["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
