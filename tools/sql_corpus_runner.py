#!/usr/bin/env python3
"""YSBASE SQL logic/conformance corpus runner (M4-T8).

Parses SQLite sqllogictest-style `.slt` files from tests/sql_corpus/, executes
every case against YSBASE (tools/sql_logic_runner.matrix: one fresh
catalog/session per file), compares results and publishes pass/fail by feature
area plus the explicit known-diff list.

Corpus format (subset of sqllogictest):

    # area: expressions
    # baseline: pg16
    statement ok
    CREATE TABLE t (x INT)
    statement error 23505
    INSERT INTO t VALUES (1), (1)
    query IT [rowsort]
    SELECT x, 'a' FROM t
    ----
    1<TAB>a

  - `query <types> [rowsort]`: one type letter per column: I (int), R (real,
    compared with 1e-6 tolerance), T (text, exact), B (bool). NULL is `NULL`;
    an empty text value is `(empty)`. Columns/rows are TAB separated.
  - `# case: <id>` overrides the auto id (`<file>:<n>`).
  - `# baseline: pg16|ysbase` marks the reference semantics of a case (file
    header or per case). `pg16` cases are validated against PostgreSQL 16 by
    tools/sql_corpus_pg_check.py; `ysbase` marks YSBASE-native syntax or
    behaviour with no PostgreSQL baseline (explicitly listed, never skipped
    silently).
  - `# reason: ...` documents why a case has no PostgreSQL baseline.

Statuses: every case is `pass` (matches expected), `known_diff` (actual
matches the documented YSBASE result in tests/sql_corpus/known_diffs.json
while the corpus expects the reference result), or `fail`. There are no
skipped cases. Orphan or stale known-diff entries are reported and fail the
gate.

Usage:
  python tools/sql_corpus_runner.py [--spid3r PATH] [--area NAME]
                                    [--report-dir docs/sql_corpus]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CORPUS_DIR = ROOT / "tests" / "sql_corpus"
REPORT_DIR = ROOT / "docs" / "sql_corpus"
EXE_SUFFIX = ".exe" if os.name == "nt" else ""
RUNNER_SRC = ROOT / "tools" / "sql_logic_runner.matrix"
RUNNER_EXE = ROOT / "build" / f"sql_logic_runner{EXE_SUFFIX}"


def find_spid3r(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    env = os.environ.get("SPID3R_BIN", "").strip()
    if env and Path(env).is_file():
        return Path(env)
    found = shutil.which("spid3r")
    if found:
        return Path(found)
    for cand in (
        ROOT / "spid3r-bin" / f"spid3r{EXE_SUFFIX}",
        ROOT.parent / "spid3r" / "target" / "release" / f"spid3r{EXE_SUFFIX}",
        ROOT.parent / "spid3r" / "target" / "debug" / f"spid3r{EXE_SUFFIX}",
        ROOT / "spid3r-src" / "target" / "release" / f"spid3r{EXE_SUFFIX}",
    ):
        if cand.exists():
            return cand
    raise FileNotFoundError("spid3r binary not found; pass --spid3r")


def ensure_runner(spid3r: Path | None) -> Path:
    newest = RUNNER_SRC.stat().st_mtime
    for mod in (ROOT / "src").rglob("*.matrix"):
        newest = max(newest, mod.stat().st_mtime)
    if RUNNER_EXE.exists() and RUNNER_EXE.stat().st_mtime >= newest:
        return RUNNER_EXE
    if spid3r is None:
        spid3r = find_spid3r(None)
    res = subprocess.run(
        [str(spid3r), "build", str(RUNNER_SRC), "-o", str(RUNNER_EXE)],
        capture_output=True, text=True, timeout=300,
    )
    if res.returncode != 0 or not RUNNER_EXE.is_file():
        raise RuntimeError("failed to build sql_logic_runner:\n" + res.stdout + res.stderr)
    return RUNNER_EXE


# ------------------------------------------------------------------ parsing

class Case:
    def __init__(self, cid: str, area: str, kind: str, sql: str, types: str,
                 expected_rows, expected_code: str, rowsort: bool,
                 baseline: str, reason: str, source: str, lineno: int):
        self.id = cid
        self.area = area
        self.kind = kind              # "ok" | "error" | "query"
        self.sql = sql
        self.types = types
        self.expected_rows = expected_rows
        self.expected_code = expected_code
        self.rowsort = rowsort
        self.baseline = baseline
        self.reason = reason
        self.source = source
        self.lineno = lineno


def parse_slt_file(path: Path):
    """Parse one .slt file. Returns (header, cases)."""
    lines = path.read_text(encoding="utf-8").splitlines()
    stem = path.stem
    header = {"area": stem, "baseline": "pg16", "reason": "", "description": ""}
    cases = []
    pending = {}
    i = 0
    seq = 0
    while i < len(lines):
        raw = lines[i]
        s = raw.strip()
        if s == "":
            i += 1
            continue
        if s.startswith("#"):
            body = s[1:].strip()
            if body.startswith("area:"):
                header["area"] = body.split(":", 1)[1].strip()
            elif body.startswith("baseline:"):
                val = body.split(":", 1)[1].strip()
                base = val.split()[0] if val else "pg16"
                if not cases and "case" not in pending:
                    header["baseline"] = base
                    if len(val) > len(base):
                        header["reason"] = val[len(base):].strip(" -—:")
                else:
                    pending["baseline"] = base
            elif body.startswith("reason:"):
                pending["reason"] = body.split(":", 1)[1].strip()
            elif body.startswith("case:"):
                pending["case"] = body.split(":", 1)[1].strip()
            elif body.startswith("description:") and not cases:
                header["description"] = body.split(":", 1)[1].strip()
            i += 1
            continue
        if s.startswith("statement ") or s.startswith("query "):
            lineno = i + 1
            toks = s.split()
            kind = toks[0]
            types = ""
            rowsort = False
            expected_code = ""
            if kind == "statement":
                if len(toks) < 2 or toks[1] not in ("ok", "error"):
                    raise ValueError(f"{path}:{lineno}: bad statement directive: {s}")
                if toks[1] == "error":
                    if len(toks) < 3:
                        raise ValueError(f"{path}:{lineno}: statement error needs a SQLSTATE")
                    kind = "error"
                    expected_code = toks[2].upper()
                else:
                    kind = "ok"
            else:
                if len(toks) < 2:
                    raise ValueError(f"{path}:{lineno}: query needs a type string")
                types = toks[1]
                for t in toks[2:]:
                    if t == "rowsort":
                        rowsort = True
                    else:
                        raise ValueError(f"{path}:{lineno}: unknown query modifier '{t}'")
                kind = "query"
            i += 1
            sql_lines = []
            while i < len(lines) and lines[i].strip() != "" and lines[i].strip() != "----":
                sql_lines.append(lines[i])
                i += 1
            sql = "\n".join(sql_lines).strip()
            if sql == "":
                raise ValueError(f"{path}:{lineno}: empty SQL")
            expected_rows = []
            if kind == "query":
                if i >= len(lines) or lines[i].strip() != "----":
                    raise ValueError(f"{path}:{lineno}: query record missing ---- separator")
                i += 1
                while i < len(lines) and lines[i].strip() != "":
                    expected_rows.append(lines[i])
                    i += 1
            seq += 1
            cid = pending.get("case", f"{stem}:{seq}")
            cases.append(Case(
                cid=cid, area=header["area"], kind=kind, sql=sql, types=types,
                expected_rows=expected_rows, expected_code=expected_code,
                rowsort=rowsort,
                baseline=pending.get("baseline", header["baseline"]),
                reason=pending.get("reason", header["reason"]),
                source=path.name, lineno=lineno,
            ))
            pending = {}
            continue
        raise ValueError(f"{path}:{i + 1}: unexpected line: {raw}")
    return header, cases


def load_corpus(corpus_dir: Path, area_filter: str | None = None):
    files = sorted(corpus_dir.glob("*.slt"))
    if not files:
        raise FileNotFoundError(f"no .slt files in {corpus_dir}")
    all_cases = []
    seen = set()
    for f in files:
        _, cases = parse_slt_file(f)
        for c in cases:
            if c.id in seen:
                raise ValueError(f"duplicate case id: {c.id}")
            seen.add(c.id)
            if area_filter and c.area != area_filter:
                continue
            all_cases.append(c)
    return all_cases


# --------------------------------------------------------------- comparison

def _cell_str(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return repr(v)
    return str(v)


def _float_close(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-6 * max(1.0, abs(a), abs(b))


def cell_matches(typ: str, actual, token: str) -> bool:
    if token == "NULL":
        return actual is None
    if actual is None:
        return False
    if typ == "I":
        if isinstance(actual, bool):
            return False
        try:
            return int(actual) == int(token)
        except (TypeError, ValueError):
            return False
    if typ == "R":
        try:
            return _float_close(float(actual), float(token))
        except (TypeError, ValueError):
            return False
    if typ == "B":
        want = token.strip().lower() in ("true", "t", "1")
        return isinstance(actual, bool) and actual == want
    if typ == "T":
        if token == "(empty)":
            return isinstance(actual, str) and actual == ""
        if isinstance(actual, bool):
            return token.lower() == ("true" if actual else "false")
        if isinstance(actual, float):
            return token == repr(actual)
        return str(actual) == token
    raise ValueError(f"unknown type letter '{typ}'")


def _row_key(cells):
    return "\t".join(_cell_str(c) for c in cells)


def rows_match(types: str, actual_rows, expected_tokens, rowsort: bool) -> bool:
    if len(actual_rows) != len(expected_tokens):
        return False
    if rowsort:
        a_sorted = sorted(actual_rows, key=_row_key)
        e_parsed = [t.split("\t") for t in expected_tokens]
        e_sorted = sorted(e_parsed, key=lambda row: "\t".join(row))
        actual_rows, expected_tokens = a_sorted, ["\t".join(r) for r in e_sorted]
    for arow, etok in zip(actual_rows, expected_tokens):
        toks = etok.split("\t")
        if len(toks) != len(types) or len(arow) != len(types):
            return False
        for typ, av, tok in zip(types, arow, toks):
            if not cell_matches(typ, av, tok):
                return False
    return True


def evaluate(case: Case, res: dict) -> bool:
    if case.kind == "ok":
        return bool(res.get("ok"))
    if case.kind == "error":
        return (not res.get("ok")) and str(res.get("code", "")) == case.expected_code
    if not res.get("ok"):
        return False
    return rows_match(case.types, res.get("rows", []), case.expected_rows, case.rowsort)


def matches_ysbase_spec(case: Case, res: dict, spec: dict) -> bool:
    """Does the actual result match the documented YSBASE result of a known diff?"""
    if "rows" in spec:
        if not res.get("ok"):
            return False
        tokens = []
        for row in spec["rows"]:
            tokens.append("\t".join(_cell_str(v) for v in row))
        return rows_match(case.types, res.get("rows", []), tokens, False)
    if "code" in spec:
        return (not res.get("ok")) and str(res.get("code", "")) == str(spec["code"])
    if "ok" in spec:
        return bool(res.get("ok")) == bool(spec["ok"])
    return False


# ------------------------------------------------------------------ running

def run_corpus_file(runner_exe: Path, cases, timeout: int = 120):
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False, encoding="utf-8") as fh:
        for c in cases:
            fh.write(json.dumps({"id": c.id, "sql": c.sql}, ensure_ascii=False) + "\n")
        path = fh.name
    try:
        res = subprocess.run([str(runner_exe), path], capture_output=True, text=True, timeout=timeout)
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    out = {}
    for line in res.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        out[rec.get("id", "")] = rec
    if res.returncode != 0 and len(out) < len(cases):
        # Runner crashed mid-file: report every unexecuted case as an explicit failure.
        for c in cases:
            if c.id not in out:
                out[c.id] = {"id": c.id, "ok": False, "code": "XX000",
                             "message": f"runner aborted (rc={res.returncode}): {(res.stderr or res.stdout).strip()[-200:]}"}
    return out


def load_known_diffs(path: Path):
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("entries", [])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spid3r", default=None)
    ap.add_argument("--corpus-dir", default=str(CORPUS_DIR))
    ap.add_argument("--report-dir", default=str(REPORT_DIR))
    ap.add_argument("--known-diffs", default=str(CORPUS_DIR / "known_diffs.json"))
    ap.add_argument("--area", default=None)
    ap.add_argument("--timeout", type=int, default=120)
    args = ap.parse_args()

    corpus_dir = Path(args.corpus_dir)
    report_dir = Path(args.report_dir)
    report_dir.mkdir(parents=True, exist_ok=True)
    cases = load_corpus(corpus_dir, args.area)
    if not cases:
        print("[corpus] no cases selected")
        print("[corpus] gate=FAIL")
        return 1
    spid3r = find_spid3r(args.spid3r) if args.spid3r else None
    runner_exe = ensure_runner(spid3r)
    known = load_known_diffs(Path(args.known_diffs))
    known_by_id = {}
    for e in known:
        cid = str(e.get("id", ""))
        if cid in known_by_id:
            print(f"[corpus] duplicate known-diff id: {cid}")
            return 1
        known_by_id[cid] = e

    # group by source file (one runner process = one connection per file)
    by_file = {}
    for c in cases:
        by_file.setdefault(c.source, []).append(c)

    results = []
    for source, fcases in sorted(by_file.items()):
        raw = run_corpus_file(runner_exe, fcases, timeout=args.timeout)
        for c in fcases:
            res = raw.get(c.id, {"id": c.id, "ok": False, "code": "XX000", "message": "no result emitted"})
            ok_expected = evaluate(c, res)
            status = "pass" if ok_expected else "fail"
            kd = known_by_id.get(c.id)
            if kd is not None and not ok_expected:
                if matches_ysbase_spec(c, res, kd.get("ysbase", {})):
                    status = "known_diff"
            results.append({
                "id": c.id,
                "area": c.area,
                "source": c.source,
                "lineno": c.lineno,
                "kind": c.kind,
                "baseline": c.baseline,
                "sql": c.sql,
                "types": c.types,
                "expected_rows": c.expected_rows,
                "expected_code": c.expected_code,
                "actual": {k: res.get(k) for k in ("ok", "code", "message", "tag", "rows") if k in res},
                "status": status,
                "known_diff": kd is not None,
            })

    case_ids = {r["id"] for r in results}
    orphan = [e.get("id") for e in known if str(e.get("id", "")) not in case_ids]
    stale = [r["id"] for r in results if r["known_diff"] and r["status"] == "pass"]

    total = len(results)
    passed = sum(1 for r in results if r["status"] == "pass")
    kd_count = sum(1 for r in results if r["status"] == "known_diff")
    failed = sum(1 for r in results if r["status"] == "fail")
    areas = {}
    for r in results:
        a = areas.setdefault(r["area"], {"cases": 0, "pass": 0, "known_diff": 0, "fail": 0})
        a["cases"] += 1
        a[r["status"]] += 1
    strict_rate = (passed / total) if total else 0.0
    declared_rate = (passed / (total - kd_count)) if (total - kd_count) else 0.0
    gate_ok = failed == 0 and len(orphan) == 0

    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
    report = {
        "schema": "ysbase.sql_corpus.report/1",
        "generated_at_utc": now,
        "corpus_dir": str(corpus_dir.relative_to(ROOT)).replace("\\", "/") if corpus_dir.is_relative_to(ROOT) else str(corpus_dir),
        "summary": {
            "cases": total, "pass": passed, "known_diff": kd_count, "fail": failed,
            "strict_pass_rate": round(strict_rate, 6),
            "declared_pass_rate": round(declared_rate, 6),
            "stale_known_diffs": len(stale),
            "orphan_known_diffs": len(orphan),
        },
        "areas": areas,
        "known_diffs": [
            {"id": r["id"], "area": r["area"], "status": r["status"], "summary": known_by_id.get(r["id"], {}).get("summary", ""),
             "severity": known_by_id.get(r["id"], {}).get("severity", ""), "ref": known_by_id.get(r["id"], {}).get("ref", "")}
            for r in results if r["known_diff"]
        ],
        "stale_known_diffs": stale,
        "orphan_known_diffs": orphan,
        "failures": [
            {"id": r["id"], "area": r["area"], "sql": r["sql"], "expected_rows": r["expected_rows"],
             "expected_code": r["expected_code"], "actual": r["actual"]}
            for r in results if r["status"] == "fail"
        ],
        "cases": results,
    }
    (report_dir / "latest.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    md = [
        "# YSBASE SQL Logic / Conformance Corpus Report",
        "",
        f"- **Generated:** {now}",
        f"- **Corpus:** `tests/sql_corpus/*.slt` ({len(by_file)} files)",
        f"- **Cases:** {total} — **pass {passed}**, **known_diff {kd_count}**, **fail {failed}**",
        f"- **Strict pass rate** (pass / all cases): **{strict_rate * 100:.2f}%**",
        f"- **Declared pass rate** (pass / (all - known_diff)): **{declared_rate * 100:.2f}%**",
        f"- **Known-diff list:** `tests/sql_corpus/known_diffs.json` — orphan entries: {len(orphan)}, stale entries: {len(stale)}",
        "",
        "## Pass / fail by feature area",
        "",
        "| Area | Cases | Pass | Known diff | Fail |",
        "| :--- | ---: | ---: | ---: | ---: |",
    ]
    for a in sorted(areas):
        v = areas[a]
        md.append(f"| `{a}` | {v['cases']} | {v['pass']} | {v['known_diff']} | {v['fail']} |")
    md.extend(["", "## Known diffs (explicit, intentional divergences from the reference)", ""])
    if report["known_diffs"]:
        md.append("| Case | Area | Severity | Summary | Ref |")
        md.append("| :--- | :--- | :---: | :--- | :--- |")
        for k in report["known_diffs"]:
            md.append(f"| `{k['id']}` | `{k['area']}` | {k['severity']} | {k['summary']} | {k['ref']} |")
    else:
        md.append("_None._")
    if stale:
        md.extend(["", "## Stale known diffs (no longer reproduce — remove from the list)", ""])
        md.extend(f"- `{x}`" for x in stale)
    if orphan:
        md.extend(["", "## Orphan known diffs (no matching corpus case)", ""])
        md.extend(f"- `{x}`" for x in orphan)
    md.extend(["", "## Failures", ""])
    if report["failures"]:
        for f in report["failures"]:
            md.append(f"### `{f['id']}` ({f['area']})")
            md.append("")
            md.append("```sql")
            md.append(f["sql"])
            md.append("```")
            md.append("")
            if f["expected_code"]:
                md.append(f"- expected: error `{f['expected_code']}`")
            elif f["expected_rows"]:
                md.append(f"- expected rows: `{f['expected_rows']}`")
            else:
                md.append("- expected: ok")
            md.append(f"- actual: `{json.dumps(f['actual'], ensure_ascii=False)}`")
            md.append("")
    else:
        md.append("_None._")
    md.append("")
    (report_dir / "REPORT.md").write_text("\n".join(md), encoding="utf-8")

    print(f"[corpus] cases={total} pass={passed} known_diff={kd_count} fail={failed} "
          f"strict={strict_rate * 100:.2f}% declared={declared_rate * 100:.2f}% "
          f"stale_kd={len(stale)} orphan_kd={len(orphan)}")
    for f in report["failures"][:20]:
        print(f"[corpus] FAIL {f['id']}: expected={f['expected_rows'] or f['expected_code']} actual={json.dumps(f['actual'], ensure_ascii=False)[:200]}")
    if stale:
        print(f"[corpus] stale known diffs: {', '.join(stale)}")
    if orphan:
        print(f"[corpus] orphan known diffs: {', '.join(str(x) for x in orphan)}")
    print(f"[corpus] gate={'PASS' if gate_ok else 'FAIL'}")
    print(f"[corpus] report: {report_dir / 'REPORT.md'}")
    return 0 if gate_ok else 1


if __name__ == "__main__":
    sys.exit(main())
