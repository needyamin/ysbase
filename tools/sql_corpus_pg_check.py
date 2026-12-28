#!/usr/bin/env python3
"""M4-T8 reference validation: run the SQL logic corpus (pg16-baseline cases)
against PostgreSQL 16.16 and check that the corpus expectations match.

Each corpus file is executed as one psql session (one connection), with
`\\echo` markers around every case so result rows, command tags and SQLSTATE
codes can be attributed to the individual cases.

Cases whose `# baseline: ysbase` marks YSBASE-native syntax/behaviour (MODE
COLUMN, IVFFlat/HNSW DDL, LANGUAGE spid3r, CREATE EXTENSION boundary, ...)
have no PostgreSQL baseline; they are listed explicitly in the output JSON
under `no_pg_baseline` with their reason (never silently skipped).

Usage:
  python tools/sql_corpus_pg_check.py [--container NAME] [--report PATH]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from sql_corpus_runner import load_corpus, cell_matches  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CONTAINER = "ysbase-m4t8-pg"
PG_DB = "ysbase_m4t8_corpus"
SQLSTATE_RE = re.compile(r"ERROR:\s+([0-9A-Z]{5}):")
TAG_RE = re.compile(r"^(INSERT|UPDATE|DELETE|MERGE) \d+( \d+)?$")


def run(cmd, *, input_text: str | None = None, timeout: int = 120):
    return subprocess.run(
        cmd,
        input=input_text.encode("utf-8") if input_text is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )


def ensure_container(container: str) -> None:
    insp = run(["docker", "inspect", "-f", "{{.State.Running}}", container])
    if insp.returncode == 0 and insp.stdout.decode().strip() == "true":
        return
    run(["docker", "rm", "-f", container])
    res = run([
        "docker", "run", "-d", "--rm", "--name", container,
        "-e", "POSTGRES_PASSWORD=pg", "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
        "postgres:16-alpine",
    ])
    if res.returncode != 0:
        sys.stderr.write(res.stderr.decode("utf-8", "replace"))
        raise RuntimeError("failed to start postgres:16-alpine container")
    for _ in range(80):
        chk = run(["docker", "exec", container, "pg_isready", "-U", "postgres"])
        if chk.returncode == 0:
            break
        time.sleep(0.5)


def reset_pg_db(container: str) -> None:
    run(["docker", "exec", container, "psql", "-U", "postgres", "-X", "-q", "-c",
         f"DROP DATABASE IF EXISTS {PG_DB};"])
    res = None
    for _ in range(60):
        res = run(["docker", "exec", container, "psql", "-U", "postgres", "-X", "-q", "-c",
                   f"CREATE DATABASE {PG_DB};"])
        if res.returncode == 0:
            return
        time.sleep(0.5)
    raise RuntimeError("failed to create database: " + res.stderr.decode("utf-8", "replace"))


def pg_run_session(container: str, script: str) -> str:
    """Run a whole marker-delimited script in one psql session; stdout+stderr merged."""
    res = run(
        ["docker", "exec", "-i", container, "sh", "-c",
         "psql -U postgres -d " + PG_DB + " -X -A -t -F '\t' -v VERBOSITY=verbose "
         "-v ON_ERROR_STOP=0 -P null=NULL 2>&1"],
        input_text=script + "\n", timeout=180,
    )
    return res.stdout.decode("utf-8", "replace")


def split_sections(out: str, ids):
    """Split merged psql output into per-case sections using @@CASE/@@ENDCASE markers."""
    lines = out.split("\n")
    sections = {}
    cur = None
    buf = []
    id_set = set(ids)
    for ln in lines:
        s = ln.strip()
        if s.startswith("@@CASE:"):
            cur = s[len("@@CASE:"):].strip()
            buf = []
            continue
        if s.startswith("@@ENDCASE:"):
            cid = s[len("@@ENDCASE:"):].strip()
            if cur == cid:
                sections[cur] = buf
            cur = None
            buf = []
            continue
        if cur is not None:
            buf.append(ln)
    return {cid: sections.get(cid, []) for cid in id_set}


def parse_pg_rows(lines):
    rows = []
    for ln in lines:
        if ln.strip() == "":
            continue
        if TAG_RE.match(ln.strip()):
            continue
        cells = []
        for cell in ln.split("\t"):
            if cell == "NULL":
                cells.append(None)
            elif cell in ("t", "f"):
                cells.append(cell == "t")
            else:
                cells.append(cell)
        rows.append(cells)
    return rows


def pg_matches(case, lines) -> tuple[bool, dict]:
    err = None
    for ln in lines:
        m = SQLSTATE_RE.search(ln)
        if m:
            err = m.group(1)
            break
    if case.kind == "ok":
        return (err is None), {"ok": err is None, "code": err}
    if case.kind == "error":
        return (err == case.expected_code), {"code": err}
    if err is not None:
        return False, {"ok": False, "code": err}
    rows = parse_pg_rows(lines)
    expected = case.expected_rows
    if case.rowsort:
        rows = sorted(rows, key=lambda r: "\t".join("NULL" if c is None else (str(c).lower() if isinstance(c, bool) else str(c)) for c in r))
        expected = sorted(expected)
    if len(rows) != len(expected):
        return False, {"rows": rows}
    for arow, etok in zip(rows, expected):
        toks = etok.split("\t")
        if len(toks) != len(case.types) or len(arow) != len(case.types):
            return False, {"rows": rows}
        for typ, av, tok in zip(case.types, arow, toks):
            if not cell_matches(typ, av, tok):
                return False, {"rows": rows}
    return True, {"rows": rows}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--container", default=CONTAINER)
    ap.add_argument("--report", default=str(ROOT / "docs" / "sql_corpus" / "pg16_validation.json"))
    ap.add_argument("--keep-container", action="store_true")
    args = ap.parse_args()

    cases = load_corpus(ROOT / "tests" / "sql_corpus")
    ensure_container(args.container)

    by_file = {}
    for c in cases:
        by_file.setdefault(c.source, []).append(c)

    report = {"reference": "postgres:16-alpine (PG 16.16)", "totals": {
        "cases": len(cases), "pg16_baseline": 0, "matched": 0, "diverged": 0, "no_pg_baseline": 0},
        "files": {}, "diverged": [], "no_pg_baseline": []}
    all_ok = True
    try:
        for source, fcases in sorted(by_file.items()):
            reset_pg_db(args.container)
            pg_cases = [c for c in fcases if c.baseline == "pg16"]
            f_rep = {"matched": 0, "diverged": 0, "no_pg_baseline": 0}
            for c in fcases:
                if c.baseline != "pg16":
                    report["totals"]["no_pg_baseline"] += 1
                    f_rep["no_pg_baseline"] += 1
                    report["no_pg_baseline"].append({"id": c.id, "area": c.area, "reason": c.reason or "YSBASE-native case"})
            if pg_cases:
                script_lines = ["\\set VERBOSITY verbose", "\\set ON_ERROR_STOP off"]
                for c in pg_cases:
                    script_lines.append(f"\\echo @@CASE:{c.id}")
                    script_lines.append(c.sql.rstrip(";") + ";")
                    script_lines.append(f"\\echo @@ENDCASE:{c.id}")
                out = pg_run_session(args.container, "\n".join(script_lines))
                sections = split_sections(out, [c.id for c in pg_cases])
                for c in pg_cases:
                    report["totals"]["pg16_baseline"] += 1
                    ok, detail = pg_matches(c, sections.get(c.id, []))
                    if ok:
                        report["totals"]["matched"] += 1
                        f_rep["matched"] += 1
                    else:
                        all_ok = False
                        report["totals"]["diverged"] += 1
                        f_rep["diverged"] += 1
                        entry = {"id": c.id, "area": c.area, "sql": c.sql,
                                 "expected_rows": c.expected_rows, "expected_code": c.expected_code, "pg": detail}
                        report["diverged"].append(entry)
                        print(f"[PG DIVERGE] {c.id}: expected={c.expected_rows or c.expected_code} pg={json.dumps(detail, ensure_ascii=False)[:200]}")
            report["files"][source] = f_rep
    finally:
        if not args.keep_container:
            run(["docker", "rm", "-f", args.container])

    report["all_pg16_matched"] = all_ok
    rp = Path(args.report)
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    t = report["totals"]
    print(f"[pg16] baseline_cases={t['pg16_baseline']} matched={t['matched']} diverged={t['diverged']} no_pg_baseline={t['no_pg_baseline']} -> {rp}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
