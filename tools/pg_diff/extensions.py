#!/usr/bin/env python3
"""M4-T7 differential check: YSBASE native geospatial primitives (PostgreSQL
`point` / `box` types, `<->` distance, `@>` / `<@` containment) vs PostgreSQL 16.

The `vector` type and IVFFlat/HNSW indexes are a YSBASE-native surface (the
pgvector extension is intentionally not loadable in v1.x, see ADR-006), so
there is no PostgreSQL 16 baseline for them; they are covered by
tests/test_sql_extensions.matrix and the M4-T7 report.

Usage:
  python tools/pg_diff/extensions.py [--spid3r PATH] [--container NAME] [--report PATH]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
CONTAINER = "ysbase-m4t7-pg"
PG_DB = "ysbase_m4t7_diff"
SQLSTATE_RE = re.compile(r"ERROR:\s+([0-9A-Z]{5}):")


def find_spid3r(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit)
    exe = "spid3r.exe" if os.name == "nt" else "spid3r"
    for cand in (
        ROOT.parent / "spid3r" / "target" / "release" / exe,
        ROOT.parent / "spid3r" / "target" / "debug" / exe,
        ROOT / "spid3r-src" / "target" / "release" / exe,
    ):
        if cand.exists():
            return cand
    found = shutil.which("spid3r")
    if found:
        return Path(found)
    raise FileNotFoundError("spid3r binary not found; pass --spid3r")


def run(cmd, *, input_text: str | None = None, timeout: int = 120):
    return subprocess.run(
        cmd,
        input=input_text.encode("utf-8") if input_text is not None else None,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
    )


def ensure_runner(spid3r: Path) -> Path:
    runner_src = ROOT / "tools" / "sql_batch_runner.matrix"
    runner_exe = ROOT / "build" / "sql_batch_runner.exe"
    newest = runner_src.stat().st_mtime
    for mod in (ROOT / "src").rglob("*.matrix"):
        newest = max(newest, mod.stat().st_mtime)
    if not runner_exe.exists() or runner_exe.stat().st_mtime < newest:
        res = run([str(spid3r), "build", str(runner_src), "-o", str(runner_exe)])
        if res.returncode != 0:
            sys.stderr.write(res.stdout.decode("utf-8", "replace") + res.stderr.decode("utf-8", "replace"))
            raise RuntimeError("failed to build sql_batch_runner")
    return runner_exe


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
    for _ in range(60):
        chk = run(["docker", "exec", container, "pg_isready", "-U", "postgres"])
        if chk.returncode == 0:
            return
        time.sleep(0.5)
    raise RuntimeError("postgres container did not become ready")


def reset_pg_db(container: str) -> None:
    run(["docker", "exec", container, "psql", "-U", "postgres", "-X", "-q", "-c",
         f"DROP DATABASE IF EXISTS {PG_DB};"])
    res = None
    for _ in range(40):
        res = run(["docker", "exec", container, "psql", "-U", "postgres", "-X", "-q", "-c",
                   f"CREATE DATABASE {PG_DB};"])
        if res.returncode == 0:
            return
        time.sleep(0.5)
    raise RuntimeError("failed to create diff database: " + res.stderr.decode("utf-8", "replace"))


def pg_exec(container: str, sql: str):
    res = run(
        ["docker", "exec", "-i", container, "psql", "-U", "postgres", "-d", PG_DB, "-X", "-A", "-t",
         "-F", "\t", "-v", "VERBOSITY=verbose", "-v", "ON_ERROR_STOP=1", "-P", "null=NULL"],
        input_text=sql + "\n",
    )
    out = res.stdout.decode("utf-8", "replace")
    err = res.stderr.decode("utf-8", "replace")
    if res.returncode != 0:
        m = SQLSTATE_RE.search(err)
        return {"ok": False, "code": m.group(1) if m else "XXXXX", "message": err.strip()}
    return {"ok": True, "raw": out.strip()}


def parse_pg_rows(raw: str):
    rows = []
    if raw == "":
        return rows
    for line in raw.splitlines():
        cells = []
        for cell in line.split("\t"):
            if cell == "NULL":
                cells.append(None)
            elif cell in ("t", "f"):
                cells.append(cell == "t")
            else:
                cells.append(cell)
        rows.append(cells)
    return rows


def norm_ys_rows(rows):
    out = []
    for r in rows:
        cells = []
        for v in r:
            if v is None:
                cells.append(None)
            elif isinstance(v, bool):
                cells.append(v)
            elif isinstance(v, (int, float)):
                cells.append(str(v))
            else:
                cells.append(v)
        out.append(cells)
    return out


def _as_float(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v))
    except ValueError:
        return None


def rows_match(ys_rows, pg_rows) -> bool:
    """Exact for text/NULL/bool; float8 cells compare numerically (1e-9 rel)."""
    if len(ys_rows) != len(pg_rows):
        return False
    for yr, pr in zip(ys_rows, pg_rows):
        if len(yr) != len(pr):
            return False
        for a, b in zip(yr, pr):
            if a is None or b is None:
                if a is not None or b is not None:
                    return False
                continue
            if isinstance(a, bool) or isinstance(b, bool):
                if a is not b:
                    return False
                continue
            fa, fb = _as_float(a), _as_float(b)
            if fa is not None and fb is not None:
                if abs(fa - fb) > 1e-9 * max(1.0, abs(fa), abs(fb)):
                    return False
                continue
            if str(a) != str(b):
                return False
    return True


def is_query(sql: str) -> bool:
    return sql.lstrip().upper().startswith("SELECT ")


def scenario_geo_point_box():
    s = []
    add = lambda label, sql: s.append((label, sql, sql))
    # point / box text parsing and canonical output
    add("point literal", "SELECT '(1,2)'::point")
    add("point spaces", "SELECT '( 1.5 , -2 )'::point")
    add("point negative float", "SELECT '(-0.25,3.75)'::point")
    add("point constructor", "SELECT point(0.5, -1)")
    add("point constructor text", "SELECT point(1, 2)::text")
    add("box literal normalized", "SELECT '((1,2),(3,4))'::box")
    add("box reversed normalized", "SELECT '((3,4),(1,2))'::box")
    add("box constructor", "SELECT box(point(1,2), point(4,6))")
    # Euclidean point distance
    add("point distance 3-4-5", "SELECT '(0,0)'::point <-> '(3,4)'::point")
    add("point distance fractional", "SELECT '(1,2)'::point <-> '(4,6)'::point")
    add("point distance zero", "SELECT '(2,2)'::point <-> '(2,2)'::point")
    # containment
    add("box contains interior point", "SELECT '((1,1),(5,5))'::box @> '(2,2)'::point")
    add("box contains boundary point", "SELECT '((1,1),(5,5))'::box @> '(1,1)'::point, '((1,1),(5,5))'::box @> '(5,5)'::point")
    add("point contained by box", "SELECT '(2,2)'::point <@ '((1,1),(5,5))'::box, '(6,2)'::point <@ '((1,1),(5,5))'::box")
    add("box contains box", "SELECT '((0,0),(10,10))'::box @> '((2,2),(3,3))'::box, '((2,2),(30,3))'::box <@ '((0,0),(10,10))'::box")
    add("box contained by box", "SELECT '((2,2),(3,3))'::box <@ '((0,0),(10,10))'::box, '((0,0),(10,10))'::box <@ '((2,2),(3,3))'::box")
    # predicate in WHERE
    add("create places", "CREATE TABLE places (id INT8 PRIMARY KEY, loc point)")
    add("insert places", "INSERT INTO places VALUES (1, '(1,1)'::point), (2, '(4,6)'::point), (3, '(8,8)'::point)")
    add("where box contains", "SELECT id FROM places WHERE loc <@ '((0,0),(5,5))'::box ORDER BY id")
    add("order by distance", "SELECT id FROM places ORDER BY loc <-> '(0,0)'::point LIMIT 2")
    add("distance expression", "SELECT id, loc <-> '(0,0)'::point AS d FROM places ORDER BY id")
    # catalog type oids
    add("pg_type point box", "SELECT oid, typname FROM pg_type WHERE oid IN (600, 603) ORDER BY oid")
    # error SQLSTATEs
    add("invalid point text", "SELECT 'abc'::point")
    add("invalid box text", "SELECT '(1,2'::box")
    add("invalid box text 2", "SELECT '((1,2),(3))'::box")
    return s


SCENARIOS = {
    "geo_point_box": scenario_geo_point_box,
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spid3r", default=None)
    ap.add_argument("--container", default=CONTAINER)
    ap.add_argument("--report", default=str(ROOT / "docs" / "benchmarks" / "results" / "sql" / "m4_t7_pg16_diff.json"))
    ap.add_argument("--keep-container", action="store_true")
    args = ap.parse_args()

    spid3r = find_spid3r(args.spid3r)
    runner = ensure_runner(spid3r)
    ensure_container(args.container)

    report = {"engines": {"ysbase": "sql_batch_runner (src/exec/executor.matrix)",
                          "postgres": "postgres:16-alpine (PG 16.16)"},
              "scenarios": {}, "totals": {"steps": 0, "matched": 0, "diverged": 0}}
    all_ok = True
    try:
        for sname, builder in SCENARIOS.items():
            steps = builder()
            reset_pg_db(args.container)
            ys_lines = [ys_sql for _, ys_sql, _ in steps]
            with tempfile.NamedTemporaryFile("w", suffix=".sql", delete=False, encoding="utf-8") as fh:
                fh.write("\n".join(ys_lines) + "\n")
                ys_path = fh.name
            try:
                res = run([str(runner), ys_path])
            finally:
                try:
                    os.unlink(ys_path)
                except OSError:
                    pass
            ys_out = [json.loads(l) for l in res.stdout.decode("utf-8", "replace").strip().splitlines() if l.strip()]
            if len(ys_out) != len(steps):
                raise RuntimeError(f"{sname}: runner returned {len(ys_out)} results for {len(steps)} steps")
            srep = []
            for idx, (label, ys_sql, pg_sql) in enumerate(steps):
                ys_res = ys_out[idx]
                pg_res = pg_exec(args.container, pg_sql)
                if ys_res.get("ok") and pg_res.get("ok"):
                    if is_query(ys_sql):
                        ys_val = {"rows": norm_ys_rows(ys_res.get("rows", []))}
                        pg_val = {"rows": parse_pg_rows(pg_res["raw"])}
                        matched = rows_match(ys_val["rows"], pg_val["rows"])
                    else:
                        ys_val = {"tag": ys_res.get("tag", "")}
                        pg_lines = [l for l in pg_res["raw"].splitlines() if l.strip()]
                        pg_val = {"tag": pg_lines[-1] if pg_lines else ""}
                        matched = ys_val == pg_val
                    detail = {"ys": ys_val, "pg": pg_val}
                elif (not ys_res.get("ok")) and (not pg_res.get("ok")):
                    matched = ys_res.get("code") == pg_res.get("code")
                    detail = {"ys_code": ys_res.get("code"), "pg_code": pg_res.get("code"),
                              "ys_msg": ys_res.get("message"), "pg_msg": pg_res.get("message")}
                else:
                    matched = False
                    detail = {"ys": ys_res, "pg": pg_res}
                srep.append({"step": idx + 1, "label": label, "matched": matched,
                             "ys_sql": ys_sql, "pg_sql": pg_sql, **detail})
                if not matched:
                    all_ok = False
                    print(f"[DIVERGE] {sname} #{idx + 1} {label}: {json.dumps(detail, ensure_ascii=False)}")
            matched_n = sum(1 for r in srep if r["matched"])
            report["scenarios"][sname] = {"steps": len(srep), "matched": matched_n,
                                          "diverged": len(srep) - matched_n, "results": srep}
            report["totals"]["steps"] += len(srep)
            report["totals"]["matched"] += matched_n
            report["totals"]["diverged"] += len(srep) - matched_n
            print(f"[{sname}] {matched_n}/{len(srep)} steps matched PostgreSQL 16")
    finally:
        if not args.keep_container:
            run(["docker", "rm", "-f", args.container])

    report["all_matched"] = all_ok
    rp = Path(args.report)
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps(report, indent=2), encoding="utf-8")
    t = report["totals"]
    print(f"TOTAL {t['matched']}/{t['steps']} matched, {t['diverged']} diverged -> {rp}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
