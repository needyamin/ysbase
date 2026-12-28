#!/usr/bin/env python3
"""M4-T4 differential check: YSBASE hash join / hash aggregate / spill / parallel
query results vs PostgreSQL 16.

Runs the same SQL workload on YSBASE (tools/sql_batch_runner.matrix) and on a
PostgreSQL 16 container (postgres:16-alpine). Result rows, command tags and
SQLSTATE codes must match step by step.

Usage:
  python tools/pg_diff/parallel_spill.py [--spid3r PATH] [--container NAME] [--report PATH]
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
CONTAINER = "ysbase-m4t4-pg"
PG_DB = "ysbase_m4t4_diff"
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


def scenario_joins():
    s = []
    add = lambda label, ys, pg=None: s.append((label, ys, pg))
    add("create jl",
        "CREATE TABLE jl (id INT8 PRIMARY KEY, k INT8, v INT8) MODE CACHE",
        "CREATE TABLE jl (id INT8 PRIMARY KEY, k INT8, v INT8)")
    add("create jr",
        "CREATE TABLE jr (id INT8 PRIMARY KEY, k INT8, w INT8) MODE CACHE",
        "CREATE TABLE jr (id INT8 PRIMARY KEY, k INT8, w INT8)")
    add("insert jl", "INSERT INTO jl VALUES (1, 1, 10), (2, 2, 20), (3, 2, 30), (4, 4, 40), (5, NULL, 50)")
    add("insert jr", "INSERT INTO jr VALUES (1, 1, 100), (2, 2, 200), (3, 2, 300), (4, 5, 400), (5, NULL, 500)")
    add("inner join", "SELECT jl.id, jl.k, jr.id, jr.w FROM jl JOIN jr ON jl.k = jr.k ORDER BY jl.id, jr.id")
    add("left join", "SELECT jl.id, jr.id FROM jl LEFT JOIN jr ON jl.k = jr.k ORDER BY jl.id, jr.id")
    add("right join", "SELECT jl.id, jr.id FROM jl RIGHT JOIN jr ON jl.k = jr.k ORDER BY jr.id, jl.id")
    add("full join", "SELECT jl.id, jr.id FROM jl FULL OUTER JOIN jr ON jl.k = jr.k ORDER BY jl.id NULLS LAST, jr.id")
    add("using join", "SELECT jl.id, jr.id FROM jl JOIN jr USING (k) ORDER BY jl.id, jr.id")
    add("residual predicate", "SELECT jl.id, jr.id FROM jl JOIN jr ON jl.k = jr.k AND jr.w > 200 ORDER BY jl.id, jr.id")
    add("non-equi join", "SELECT jl.id, jr.id FROM jl JOIN jr ON jl.v < jr.w ORDER BY jl.id, jr.id LIMIT 5")
    add("cross join count", "SELECT COUNT(*) FROM jl CROSS JOIN jr")
    add("create mk1",
        "CREATE TABLE mk1 (a INT8, b INT8, tag TEXT) MODE CACHE",
        "CREATE TABLE mk1 (a INT8, b INT8, tag TEXT)")
    add("create mk2",
        "CREATE TABLE mk2 (a INT8, b INT8, tag2 TEXT) MODE CACHE",
        "CREATE TABLE mk2 (a INT8, b INT8, tag2 TEXT)")
    add("insert mk1", "INSERT INTO mk1 VALUES (1, 1, 'x'), (1, 2, 'y'), (2, 1, 'z')")
    add("insert mk2", "INSERT INTO mk2 VALUES (1, 1, 'p'), (1, 2, 'q'), (2, 2, 'r')")
    add("multi-key join", "SELECT mk1.tag, mk2.tag2 FROM mk1 JOIN mk2 ON mk1.a = mk2.a AND mk1.b = mk2.b ORDER BY mk1.tag")
    add("3-table join", "SELECT jl.id, jr.id, mk1.tag FROM jl JOIN jr ON jl.k = jr.k JOIN mk1 ON mk1.a = jl.k ORDER BY jl.id, jr.id, mk1.tag")
    add("subquery join", "SELECT jl.id, x.w FROM jl JOIN (SELECT k, w FROM jr WHERE w > 150) x ON jl.k = x.k ORDER BY jl.id, x.w")
    add("create je",
        "CREATE TABLE je (id INT8 PRIMARY KEY, k INT8) MODE CACHE",
        "CREATE TABLE je (id INT8 PRIMARY KEY, k INT8)")
    add("left join empty", "SELECT COUNT(*) FROM jl LEFT JOIN je ON jl.k = je.k")
    add("right join empty", "SELECT COUNT(*) FROM jl RIGHT JOIN je ON jl.k = je.k")
    add("full join empty", "SELECT COUNT(*) FROM jl FULL JOIN je ON jl.k = je.k")
    # big table for parallel / batch path (600 rows)
    add("create big",
        "CREATE TABLE big (id INT8 PRIMARY KEY, grp INT8, v INT8) MODE CACHE",
        "CREATE TABLE big (id INT8 PRIMARY KEY, grp INT8, v INT8)")
    big_rows = [(i, i % 7, i) for i in range(1, 601)]
    add("insert big", _insert_line("big", big_rows))
    add("batch filter limit", "SELECT id, v FROM big WHERE grp = 3 AND v > 100 ORDER BY id LIMIT 5")
    add("batch offset", "SELECT id FROM big WHERE grp = 3 AND v > 100 ORDER BY id LIMIT 3 OFFSET 2")
    add("batch reversed operand", "SELECT id FROM big WHERE 596 < v AND grp = 3 ORDER BY id")
    add("or predicate", "SELECT id FROM big WHERE grp = 3 OR id = 1 ORDER BY id LIMIT 3")
    add("parallel off", "SET max_parallel_workers_per_gather = 0")
    add("batch serial", "SELECT id, v FROM big WHERE grp = 3 AND v > 100 ORDER BY id LIMIT 5")
    add("agg serial", "SELECT grp, COUNT(*), SUM(v) FROM big GROUP BY grp ORDER BY grp")
    add("join serial", "SELECT COUNT(*) FROM big a JOIN big b ON a.id = b.id")
    add("parallel on", "SET max_parallel_workers_per_gather = 2")
    add("batch parallel", "SELECT id, v FROM big WHERE grp = 3 AND v > 100 ORDER BY id LIMIT 5")
    add("agg parallel", "SELECT grp, COUNT(*), SUM(v) FROM big GROUP BY grp ORDER BY grp")
    add("join parallel", "SELECT COUNT(*) FROM big a JOIN big b ON a.id = b.id")
    add("parallel join sample", "SELECT a.id, b.id FROM big a JOIN big b ON a.grp = b.grp AND a.id = b.id ORDER BY a.id LIMIT 10")
    return s


def scenario_aggregates():
    s = []
    add = lambda label, ys, pg=None: s.append((label, ys, pg))
    add("create al",
        "CREATE TABLE al (id INT8 PRIMARY KEY, k INT8, v INT8) MODE CACHE",
        "CREATE TABLE al (id INT8 PRIMARY KEY, k INT8, v INT8)")
    add("insert al", "INSERT INTO al VALUES (1, 1, 10), (2, 2, 20), (3, 2, 30), (4, 4, 40), (5, NULL, 50)")
    add("group aggregates", "SELECT k, COUNT(*), SUM(v), MIN(v), MAX(v) FROM al GROUP BY k ORDER BY k NULLS LAST")
    add("having", "SELECT k, SUM(v) AS s FROM al GROUP BY k HAVING SUM(v) > 20 ORDER BY s, k NULLS LAST")
    add("agg expressions", "SELECT k, SUM(v) + 1, COUNT(*) * 2, CASE WHEN SUM(v) > 45 THEN 'hi' ELSE 'lo' END FROM al GROUP BY k ORDER BY k NULLS LAST")
    add("group by expr", "SELECT v % 3 AS m, COUNT(*) FROM al GROUP BY v % 3 ORDER BY m")
    add("create an",
        "CREATE TABLE an (g TEXT, x INT8) MODE CACHE",
        "CREATE TABLE an (g TEXT, x INT8)")
    add("insert an", "INSERT INTO an VALUES ('a', 1), ('a', NULL), ('b', NULL)")
    add("count nulls", "SELECT g, COUNT(*), COUNT(x), SUM(x), MIN(x), MAX(x) FROM an GROUP BY g ORDER BY g")
    add("whole table", "SELECT COUNT(*), SUM(v), MIN(v), MAX(v) FROM al")
    add("empty aggregates", "SELECT COUNT(*), SUM(v), MIN(v), MAX(v) FROM al WHERE v > 9999")
    add("empty group by", "SELECT k, COUNT(*) FROM al WHERE v > 9999 GROUP BY k")
    add("rollup", "SELECT k, COUNT(*) AS c FROM al GROUP BY ROLLUP(k) ORDER BY k NULLS LAST, c")
    add("group by two cols", "SELECT k, v % 2 AS p, COUNT(*), SUM(v) FROM al GROUP BY k, v % 2 ORDER BY k NULLS LAST, p")
    add("group by parallel off", "SET max_parallel_workers_per_gather = 0")
    add("agg serial order", "SELECT k, COUNT(*), SUM(v), MIN(v), MAX(v) FROM al GROUP BY k ORDER BY k NULLS LAST")
    add("group by parallel on", "SET max_parallel_workers_per_gather = 2")
    add("agg parallel order", "SELECT k, COUNT(*), SUM(v), MIN(v), MAX(v) FROM al GROUP BY k ORDER BY k NULLS LAST")
    add("having parallel", "SELECT k, SUM(v) AS s FROM al GROUP BY k HAVING SUM(v) > 20 ORDER BY s, k NULLS LAST")
    return s


def scenario_spill():
    s = []
    add = lambda label, ys, pg=None: s.append((label, ys, pg))
    add("create j1",
        "CREATE TABLE j1 (id INT8 PRIMARY KEY, k INT8) MODE CACHE",
        "CREATE TABLE j1 (id INT8 PRIMARY KEY, k INT8)")
    add("create j2",
        "CREATE TABLE j2 (id INT8 PRIMARY KEY, k INT8) MODE CACHE",
        "CREATE TABLE j2 (id INT8 PRIMARY KEY, k INT8)")
    add("create j3",
        "CREATE TABLE j3 (id INT8 PRIMARY KEY, k INT8) MODE CACHE",
        "CREATE TABLE j3 (id INT8 PRIMARY KEY, k INT8)")
    rows1 = [(i, i % 20) for i in range(1, 301)]
    rows3 = [(i, i % 10) for i in range(1, 151)]
    add("insert j1", _insert_line("j1", rows1))
    add("insert j2", _insert_line("j2", rows1))
    add("insert j3", _insert_line("j3", rows3))
    add("mem join count", "SELECT COUNT(*) FROM j1 JOIN j2 ON j1.k = j2.k")
    add("mem full count", "SELECT COUNT(*) FROM j1 FULL JOIN j2 ON j1.k = j2.k")
    add("mem left count", "SELECT COUNT(*) FROM j3 LEFT JOIN j2 ON j3.k = j2.k")
    add("mem right count", "SELECT COUNT(*) FROM j3 RIGHT JOIN j2 ON j3.k = j2.k")
    add("mem agg", "SELECT k, COUNT(*), SUM(id) FROM j1 GROUP BY k ORDER BY k")
    add("tiny work_mem", "SET work_mem = 2048", "SET work_mem = '64kB'")
    add("spill join count", "SELECT COUNT(*) FROM j1 JOIN j2 ON j1.k = j2.k")
    add("spill full count", "SELECT COUNT(*) FROM j1 FULL JOIN j2 ON j1.k = j2.k")
    add("spill left count", "SELECT COUNT(*) FROM j3 LEFT JOIN j2 ON j3.k = j2.k")
    add("spill right count", "SELECT COUNT(*) FROM j3 RIGHT JOIN j2 ON j3.k = j2.k")
    add("spill left rows", "SELECT j3.id, j2.id FROM j3 LEFT JOIN j2 ON j3.k = j2.k WHERE j3.id <= 3 ORDER BY j3.id, j2.id")
    add("spill agg", "SELECT k, COUNT(*), SUM(id) FROM j1 GROUP BY k ORDER BY k")
    add("spill agg top", "SELECT k, COUNT(*), SUM(id) FROM j1 GROUP BY k ORDER BY k LIMIT 4")
    add("spill agg filter", "SELECT k, SUM(id) AS s FROM j1 WHERE k < 10 GROUP BY k HAVING SUM(id) > 2150 ORDER BY s")
    add("restore work_mem", "SET work_mem = 4194304", "SET work_mem = '4MB'")
    add("after restore", "SELECT k, COUNT(*), SUM(id) FROM j1 GROUP BY k ORDER BY k LIMIT 4")
    return s


SCENARIOS = {
    "joins_parallel": scenario_joins,
    "aggregates": scenario_aggregates,
    "spill_work_mem": scenario_spill,
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spid3r", default=None)
    ap.add_argument("--container", default=CONTAINER)
    ap.add_argument("--report", default=str(ROOT / "docs" / "benchmarks" / "results" / "sql" / "m4_t4_pg16_diff.json"))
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
