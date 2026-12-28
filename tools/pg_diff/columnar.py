#!/usr/bin/env python3
"""M4-T5 differential check: YSBASE MODE COLUMN (columnar segments, zone maps,
late materialisation) query results vs PostgreSQL 16 on a TPC-H-derived subset.

Runs the same SQL workload on YSBASE (tools/sql_batch_runner.matrix) and on a
PostgreSQL 16 container (postgres:16-alpine). Result rows, command tags and
SQLSTATE codes must match step by step.

Usage:
  python tools/pg_diff/columnar.py [--spid3r PATH] [--container NAME] [--report PATH]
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
CONTAINER = "ysbase-m4t5-pg"
PG_DB = "ysbase_m4t5_diff"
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
    if not runner_exe.exists() or runner_exe.stat().st_mtime < runner_src.stat().st_mtime:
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
    res = run(["docker", "exec", container, "psql", "-U", "postgres", "-X", "-q", "-c",
               f"CREATE DATABASE {PG_DB};"])
    if res.returncode != 0:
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
    # Scalars are compared as text (jsonb numbers are text on the wire);
    # YSBASE booleans map to PG's t/f representation.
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


def is_query(sql: str) -> bool:
    return sql.lstrip().upper().startswith("SELECT ")


def _insert_line(table, rows):
    vals = ", ".join("(" + ", ".join("NULL" if v is None else (f"'{v}'" if isinstance(v, str) else str(v)) for v in r) + ")" for r in rows)
    return f"INSERT INTO {table} VALUES {vals}"


def _b5_data():
    segs = ["BUILDING", "AUTOMOBILE", "MACHINERY", "HOUSEHOLD"]
    prio = ["1-URGENT", "2-HIGH", "3-MEDIUM", "4-NOT SPECIFIED", "5-LOW"]
    cust = [(k, segs[k % 4]) for k in range(1, 25)]
    orders = [(o, (o % 24) + 1, f"199{4 + o % 5}-{1 + o % 12:02d}-{1 + o % 28:02d}", prio[o % 5]) for o in range(1, 121)]
    lines = []
    for i in range(1, 1201):
        lines.append((
            (i % 120) + 1, i % 40, i % 20, 1 + (i % 50), 1000 + (i * 37) % 5000, i % 10, i % 8,
            ["A", "N", "R"][i % 3], ["F", "O"][i % 2],
            f"199{4 + i % 5}-{1 + i % 12:02d}-{1 + i % 28:02d}",
        ))
    return cust, orders, lines


def scenario_b5_columnar():
    s = []
    add = lambda label, ys, pg=None: s.append((label, ys, pg))
    cust, orders, lines = _b5_data()
    add("create customer",
        "CREATE TABLE customer (c_custkey INT8 PRIMARY KEY, c_mktsegment TEXT) MODE CACHE",
        "CREATE TABLE customer (c_custkey INT8 PRIMARY KEY, c_mktsegment TEXT)")
    add("create orders",
        "CREATE TABLE orders (o_orderkey INT8 PRIMARY KEY, o_custkey INT8, o_orderdate TEXT, o_orderpriority TEXT) MODE CACHE",
        "CREATE TABLE orders (o_orderkey INT8 PRIMARY KEY, o_custkey INT8, o_orderdate TEXT, o_orderpriority TEXT)")
    add("create lineitem columnar",
        "CREATE TABLE lineitem (l_orderkey INT8, l_partkey INT8, l_suppkey INT8, l_quantity INT8, l_extendedprice INT8, l_discount INT8, l_tax INT8, l_returnflag TEXT, l_linestatus TEXT, l_shipdate TEXT) MODE COLUMN",
        "CREATE TABLE lineitem (l_orderkey INT8, l_partkey INT8, l_suppkey INT8, l_quantity INT8, l_extendedprice INT8, l_discount INT8, l_tax INT8, l_returnflag TEXT, l_linestatus TEXT, l_shipdate TEXT)")
    add("insert customer", _insert_line("customer", cust))
    add("insert orders", _insert_line("orders", orders))
    add("insert lineitem", _insert_line("lineitem", lines))
    # derived TPC-H Q1-like pricing summary
    add("q1 derived", "SELECT l_returnflag, l_linestatus, COUNT(*), SUM(l_quantity), SUM(l_extendedprice), SUM(l_extendedprice * (100 - l_discount) / 100), MIN(l_shipdate), MAX(l_shipdate) FROM lineitem WHERE l_shipdate <= '1997-12-31' GROUP BY l_returnflag, l_linestatus ORDER BY l_returnflag, l_linestatus")
    # derived TPC-H Q6-like revenue scan
    add("q6 derived", "SELECT SUM(l_extendedprice * l_discount) FROM lineitem WHERE l_shipdate >= '1995-01-01' AND l_shipdate < '1996-01-01' AND l_discount >= 5 AND l_discount <= 7 AND l_quantity < 24")
    # derived TPC-H Q3-like join
    add("q3 derived", "SELECT o.o_orderpriority, COUNT(*), SUM(l.l_extendedprice) FROM customer c JOIN orders o ON c.c_custkey = o.o_custkey JOIN lineitem l ON o.o_orderkey = l.l_orderkey WHERE o.o_orderdate < '1995-03-15' AND l.l_shipdate > '1995-03-15' AND c.c_mktsegment = 'BUILDING' GROUP BY o.o_orderpriority ORDER BY o.o_orderpriority")
    # columnar fast path: filter + order + limit / offset / reversed operand
    add("filter order limit", "SELECT l_orderkey, l_quantity FROM lineitem WHERE l_shipdate >= '1997-01-01' ORDER BY l_orderkey, l_quantity LIMIT 10")
    add("filter offset", "SELECT l_orderkey FROM lineitem WHERE l_quantity >= 45 AND l_discount = 3 ORDER BY l_orderkey LIMIT 5 OFFSET 2")
    add("reversed operand", "SELECT COUNT(*) FROM lineitem WHERE 45 <= l_quantity AND l_partkey = 7")
    add("no match", "SELECT l_orderkey FROM lineitem WHERE l_quantity = 999 ORDER BY l_orderkey")
    add("group by low card", "SELECT l_returnflag, COUNT(*), SUM(l_extendedprice) FROM lineitem GROUP BY l_returnflag ORDER BY l_returnflag")
    add("having", "SELECT l_linestatus, SUM(l_quantity) AS s FROM lineitem WHERE l_partkey < 20 GROUP BY l_linestatus HAVING SUM(l_quantity) > 1000 ORDER BY s")
    add("expression projection", "SELECT l_orderkey * 2 AS k2, l_quantity FROM lineitem WHERE l_orderkey = 5 ORDER BY l_quantity LIMIT 3")
    # DML invalidates columnar segments
    add("update row", "UPDATE lineitem SET l_quantity = 99 WHERE l_orderkey = 1 AND l_partkey = 1")
    add("after update", "SELECT SUM(l_quantity) FROM lineitem WHERE l_orderkey = 1 AND l_partkey = 1")
    add("delete rows", "DELETE FROM lineitem WHERE l_partkey = 0")
    add("count after delete", "SELECT COUNT(*) FROM lineitem")
    add("q6 after dml", "SELECT SUM(l_extendedprice * l_discount) FROM lineitem WHERE l_shipdate >= '1995-01-01' AND l_shipdate < '1996-01-01' AND l_discount >= 5 AND l_discount <= 7 AND l_quantity < 24")
    add("insert row", "INSERT INTO lineitem VALUES (999, 0, 0, 10, 5000, 5, 1, 'A', 'F', '1996-06-15')")
    add("count after insert", "SELECT COUNT(*) FROM lineitem")
    return s


SCENARIOS = {
    "b5_columnar": scenario_b5_columnar,
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spid3r", default=None)
    ap.add_argument("--container", default=CONTAINER)
    ap.add_argument("--report", default=str(ROOT / "docs" / "benchmarks" / "results" / "sql" / "m4_t5_pg16_diff.json"))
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
                if pg_sql is None:
                    pg_sql = ys_sql
                ys_res = ys_out[idx]
                pg_res = pg_exec(args.container, pg_sql)
                if ys_res.get("ok") and pg_res.get("ok"):
                    if is_query(ys_sql):
                        ys_val = {"rows": norm_ys_rows(ys_res.get("rows", []))}
                        pg_val = {"rows": parse_pg_rows(pg_res["raw"])}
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
