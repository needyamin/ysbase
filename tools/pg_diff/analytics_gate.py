#!/usr/bin/env python3
"""M4-G2 differential gate: window, recursive CTE, trigger and procedure
workloads on YSBASE vs PostgreSQL 16.

Runs the same logical workload on YSBASE (tools/sql_batch_runner.matrix, AOT
built to build/sql_batch_runner.exe) and on a PostgreSQL 16 container
(postgres:16-alpine via Docker).  Procedural/trigger bodies are written in each
engine's own dialect (sandboxed Spid3r for YSBASE, PL/pgSQL for PostgreSQL);
all SQL-level DDL/DML, result rows, command tags and SQLSTATE codes must match
step by step.  Intentional divergences (dialect, budgets, unsupported 0A000
surface) are documented in tests/sql_known_divergences.json and checked by
tools/gates/sql_analytics_gate.py; they are not part of this matched corpus.

Usage:
  python tools/pg_diff/analytics_gate.py [--spid3r PATH] [--container NAME] [--report PATH]

Exit code 0 when every step matches; 1 on any divergence.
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
CONTAINER = "ysbase-m4g2-pg"
PG_DB = "ysbase_m4g2_diff"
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
    src_root = ROOT / "src"
    newest_src = 0.0
    for p in src_root.rglob("*.matrix"):
        m = p.stat().st_mtime
        if m > newest_src:
            newest_src = m
    stale = (not runner_exe.exists()) or runner_exe.stat().st_mtime < runner_src.stat().st_mtime \
        or runner_exe.stat().st_mtime < newest_src
    if stale:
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
         "-v", "VERBOSITY=verbose", "-v", "ON_ERROR_STOP=1", "-P", "null=NULL"],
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
        for cell in line.split("|"):
            if cell == "NULL":
                cells.append(None)
            elif re.fullmatch(r"-?\d+", cell):
                cells.append(int(cell))
            else:
                cells.append(cell)
        rows.append(cells)
    return rows


def norm_ys_rows(rows):
    out = []
    for r in rows:
        out.append([None if v is None else (v if isinstance(v, (int, str, bool)) else str(v)) for v in r])
    return out


def is_query(sql: str) -> bool:
    kw = sql.lstrip().split(None, 1)[0].upper() if sql.strip() else ""
    return kw in ("SELECT", "WITH", "VALUES", "TABLE")


def trgfn(name: str, ys_body: str, pg_body: str):
    """Trigger function pair: YSBASE returns INT (non-NULL), PG returns trigger."""
    ys = f"CREATE FUNCTION {name}() RETURNS INT LANGUAGE spid3r AS $$ {ys_body} $$"
    pg = f"CREATE FUNCTION {name}() RETURNS trigger LANGUAGE plpgsql AS $$ {pg_body} $$"
    return ys, pg


def fn_pair(name: str, params: str, ys_ret: str, ys_body: str, pg_ret: str, pg_body: str, pg_lang: str = "plpgsql"):
    ys = f"CREATE FUNCTION {name}({params}) RETURNS {ys_ret} LANGUAGE spid3r AS $$ {ys_body} $$"
    pg = f"CREATE FUNCTION {name}({params}) RETURNS {pg_ret} LANGUAGE {pg_lang} AS $$ {pg_body} $$"
    return ys, pg


# ---------------------------------------------------------------------------
# Scenario 1: window functions (M4-T1 surface)
# ---------------------------------------------------------------------------
def scenario_windows():
    s = []
    add = lambda label, ys, pg=None: s.append((label, ys, pg))

    add("create sales",
        "CREATE TABLE sales (id INT8 PRIMARY KEY, region TEXT, rep TEXT, amount INT8, qty INT8) MODE CACHE",
        "CREATE TABLE sales (id INT8 PRIMARY KEY, region TEXT, rep TEXT, amount INT8, qty INT8)")
    add("seed sales",
        "INSERT INTO sales VALUES "
        "(1,'east','ann',100,2),(2,'east','bob',200,1),(3,'east','cid',200,3),(4,'east','dan',300,1),(5,'east','eve',NULL,2),"
        "(6,'west','fay',150,2),(7,'west','gus',150,4),(8,'west','hal',300,1),"
        "(9,'north','ivy',400,1),(10,'north','jon',50,5),"
        "(11,NULL,'kim',75,2),(12,NULL,'lee',125,2)")
    add("create regions",
        "CREATE TABLE regions (region TEXT PRIMARY KEY, label TEXT) MODE CACHE",
        "CREATE TABLE regions (region TEXT PRIMARY KEY, label TEXT)")
    add("seed regions",
        "INSERT INTO regions VALUES ('east','East'),('west','West'),('north','North')")

    # ranking / numbering
    add("row_number partition", "SELECT id, ROW_NUMBER() OVER (PARTITION BY region ORDER BY amount DESC, id) FROM sales ORDER BY id")
    add("rank dense_rank ties",
        "SELECT id, RANK() OVER (PARTITION BY region ORDER BY amount DESC), DENSE_RANK() OVER (PARTITION BY region ORDER BY amount DESC) FROM sales ORDER BY id")
    add("rank qty ties",
        "SELECT id, RANK() OVER (ORDER BY qty DESC), DENSE_RANK() OVER (ORDER BY qty DESC), ROW_NUMBER() OVER (ORDER BY qty DESC, id) FROM sales ORDER BY id")
    add("nulls first window order", "SELECT id, RANK() OVER (ORDER BY amount NULLS FIRST) FROM sales ORDER BY id")
    add("row_number no order", "SELECT id, ROW_NUMBER() OVER () FROM sales ORDER BY id")

    # aggregates with frames
    add("sum default range peer frame", "SELECT id, SUM(amount) OVER (PARTITION BY region ORDER BY amount) FROM sales ORDER BY id")
    add("sum rows running", "SELECT id, SUM(amount) OVER (PARTITION BY region ORDER BY amount, id ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) FROM sales ORDER BY id")
    add("sum count 1 preceding following",
        "SELECT id, SUM(amount) OVER (ORDER BY id ROWS BETWEEN 1 PRECEDING AND 1 FOLLOWING), "
        "COUNT(amount) OVER (ORDER BY id ROWS BETWEEN 1 PRECEDING AND 1 FOLLOWING), "
        "COUNT(*) OVER (ORDER BY id ROWS BETWEEN 1 PRECEDING AND 1 FOLLOWING) FROM sales ORDER BY id")
    add("sum 2 preceding following partition",
        "SELECT id, SUM(amount) OVER (PARTITION BY region ORDER BY id ROWS BETWEEN 2 PRECEDING AND 2 FOLLOWING) FROM sales ORDER BY id")
    add("sum current to unbounded following",
        "SELECT id, SUM(amount) OVER (PARTITION BY region ORDER BY id ROWS BETWEEN CURRENT ROW AND UNBOUNDED FOLLOWING) FROM sales ORDER BY id")
    add("partition aggregates",
        "SELECT id, SUM(amount) OVER (PARTITION BY region), COUNT(*) OVER (PARTITION BY region), "
        "MIN(amount) OVER (PARTITION BY region), MAX(amount) OVER (PARTITION BY region) FROM sales ORDER BY id")
    add("avg partition exact",
        "SELECT id, CAST(AVG(amount) OVER (PARTITION BY region) AS INT8) FROM sales ORDER BY id")
    add("range unbounded both",
        "SELECT id, SUM(amount) OVER (PARTITION BY region ORDER BY id RANGE BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING) FROM sales ORDER BY id")
    add("frame ahead only",
        "SELECT id, SUM(amount) OVER (PARTITION BY region ORDER BY id ROWS BETWEEN 1 FOLLOWING AND 2 FOLLOWING) FROM sales ORDER BY id")
    add("window expression args",
        "SELECT id, SUM(amount * qty) OVER (PARTITION BY region ORDER BY id ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW), "
        "MAX(qty) OVER (PARTITION BY region ORDER BY id ROWS BETWEEN 1 PRECEDING AND CURRENT ROW) FROM sales ORDER BY id")
    add("two windows same partition",
        "SELECT id, SUM(amount) OVER (PARTITION BY region ORDER BY id ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW), "
        "SUM(amount) OVER (PARTITION BY region ORDER BY amount DESC NULLS LAST, id ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) FROM sales ORDER BY id")

    # value functions
    add("lag lead offsets defaults",
        "SELECT id, LAG(amount) OVER (PARTITION BY region ORDER BY id), LAG(amount, 2, -1) OVER (PARTITION BY region ORDER BY id), "
        "LEAD(amount, 1, 0) OVER (PARTITION BY region ORDER BY id), LEAD(rep, 2, 'none') OVER (PARTITION BY region ORDER BY id) FROM sales ORDER BY id")
    add("first last nth value",
        "SELECT id, FIRST_VALUE(rep) OVER (PARTITION BY region ORDER BY amount DESC NULLS LAST, id), "
        "LAST_VALUE(rep) OVER (PARTITION BY region ORDER BY amount DESC NULLS LAST, id ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING), "
        "NTH_VALUE(rep, 2) OVER (PARTITION BY region ORDER BY amount DESC NULLS LAST, id ROWS BETWEEN UNBOUNDED PRECEDING AND UNBOUNDED FOLLOWING) FROM sales ORDER BY id")
    add("nth value moving frame",
        "SELECT id, NTH_VALUE(amount, 2) OVER (ORDER BY id ROWS BETWEEN 1 PRECEDING AND 1 FOLLOWING) FROM sales ORDER BY id")

    # composition
    add("order by window alias",
        "SELECT id, ROW_NUMBER() OVER (ORDER BY amount DESC NULLS LAST, id) AS rn, "
        "SUM(amount) OVER (ORDER BY amount DESC NULLS LAST, id ROWS BETWEEN 1 PRECEDING AND 1 FOLLOWING) AS s FROM sales ORDER BY rn")
    add("aggregate over window subquery",
        "SELECT region, MAX(rn), SUM(total) FROM (SELECT region, ROW_NUMBER() OVER (PARTITION BY region ORDER BY id) AS rn, "
        "SUM(amount) OVER (PARTITION BY region) AS total FROM sales) t GROUP BY region ORDER BY region NULLS LAST")
    add("filter before window",
        "SELECT id, ROW_NUMBER() OVER (PARTITION BY region ORDER BY id) FROM sales WHERE amount >= 150 ORDER BY id")
    add("window with limit offset",
        "SELECT id, SUM(amount) OVER (ORDER BY id ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) FROM sales ORDER BY id LIMIT 4 OFFSET 3")
    add("empty input window",
        "SELECT id, COUNT(*) OVER (PARTITION BY region), COUNT(*) OVER () FROM sales WHERE id > 100 ORDER BY id")
    add("join with window",
        "SELECT s.id, r.label, SUM(s.amount) OVER (PARTITION BY r.label ORDER BY s.id ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) "
        "FROM sales s JOIN regions r ON r.region = s.region ORDER BY s.id")
    return s


# ---------------------------------------------------------------------------
# Scenario 2: WITH RECURSIVE (M4-T1 surface)
# ---------------------------------------------------------------------------
def scenario_recursive():
    s = []
    add = lambda label, ys, pg=None: s.append((label, ys, pg))

    add("create org",
        "CREATE TABLE org (id INT8 PRIMARY KEY, name TEXT, mgr INT8) MODE CACHE",
        "CREATE TABLE org (id INT8 PRIMARY KEY, name TEXT, mgr INT8)")
    add("seed org",
        "INSERT INTO org VALUES (1,'ceo',NULL),(2,'cto',1),(3,'cfo',1),(4,'dev1',2),(5,'dev2',2),(6,'acc1',3),(7,'intern',4)")
    add("create edges",
        "CREATE TABLE edges (src INT8, dst INT8, w INT8) MODE CACHE",
        "CREATE TABLE edges (src INT8, dst INT8, w INT8)")
    add("seed edges",
        "INSERT INTO edges VALUES (1,2,3),(2,3,5),(3,1,2),(3,4,7),(4,5,1),(5,2,4)")

    add("numbers union all",
        "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM t WHERE n < 10) SELECT n FROM t ORDER BY n")
    add("numbers descending",
        "WITH RECURSIVE t(n) AS (SELECT 10 UNION ALL SELECT n - 1 FROM t WHERE n > 1) SELECT n FROM t ORDER BY n")
    add("factorial",
        "WITH RECURSIVE f(n, v) AS (SELECT 1, 1 UNION ALL SELECT n + 1, v * (n + 1) FROM f WHERE n < 8) SELECT n, v FROM f ORDER BY n")
    add("fibonacci",
        "WITH RECURSIVE fib(a, b) AS (SELECT 1, 1 UNION ALL SELECT b, a + b FROM fib WHERE b < 60) SELECT a, b FROM fib ORDER BY a, b")
    add("string growth",
        "WITH RECURSIVE s(i, txt) AS (SELECT 1, 'a' UNION ALL SELECT i + 1, txt || 'a' FROM s WHERE i < 6) SELECT i, txt FROM s ORDER BY i")
    add("org tree depth",
        "WITH RECURSIVE tree(id, name, lvl) AS (SELECT id, name, 0 FROM org WHERE mgr IS NULL "
        "UNION ALL SELECT o.id, o.name, t.lvl + 1 FROM org o JOIN tree t ON o.mgr = t.id) SELECT id, name, lvl FROM tree ORDER BY lvl, id")
    add("org path",
        "WITH RECURSIVE tree(id, path) AS (SELECT id, name FROM org WHERE mgr IS NULL "
        "UNION ALL SELECT o.id, t.path || '/' || o.name FROM org o JOIN tree t ON o.mgr = t.id) SELECT id, path FROM tree ORDER BY path")
    add("org depth limited",
        "WITH RECURSIVE tree(id, depth) AS (SELECT id, 0 FROM org WHERE id = 1 "
        "UNION ALL SELECT o.id, t.depth + 1 FROM tree t JOIN org o ON o.mgr = t.id WHERE t.depth < 2) SELECT id, depth FROM tree ORDER BY depth, id")
    add("reach union dedup cyclic",
        "WITH RECURSIVE reach(node) AS (SELECT CAST(1 AS INT8) UNION SELECT e.dst FROM edges e JOIN reach r ON e.src = r.node) SELECT node FROM reach ORDER BY node")
    add("reach union all bounded",
        "WITH RECURSIVE walk(node, hops) AS (SELECT CAST(1 AS INT8), 0 UNION ALL SELECT e.dst, w.hops + 1 FROM edges e JOIN walk w ON e.src = w.node WHERE w.hops < 4) SELECT node, hops FROM walk ORDER BY hops, node")
    add("min hops per node",
        "WITH RECURSIVE reach(node, hops) AS (SELECT CAST(1 AS INT8), 0 UNION ALL SELECT e.dst, r.hops + 1 FROM edges e JOIN reach r ON e.src = r.node WHERE r.hops < 5) "
        "SELECT node, MIN(hops) FROM reach GROUP BY node ORDER BY node")
    add("weighted walks bounded",
        "WITH RECURSIVE walks(node, cost) AS (SELECT CAST(1 AS INT8), CAST(0 AS INT8) UNION ALL SELECT e.dst, w.cost + e.w FROM edges e JOIN walks w ON e.src = w.node WHERE w.cost + e.w <= 12) "
        "SELECT node, cost FROM walks ORDER BY cost, node")
    add("no column alias list",
        "WITH RECURSIVE t AS (SELECT 1 AS n UNION ALL SELECT n + 1 FROM t WHERE n < 5) SELECT n FROM t ORDER BY n")
    add("mixed cte and recursive",
        "WITH RECURSIVE base AS (SELECT id FROM org WHERE mgr = 1), "
        "tree(id, lvl) AS (SELECT id, 0 FROM base UNION ALL SELECT o.id, t.lvl + 1 FROM org o JOIN tree t ON o.mgr = t.id) SELECT id, lvl FROM tree ORDER BY lvl, id")
    add("recursive joined with base",
        "WITH RECURSIVE tree(id, lvl) AS (SELECT id, 0 FROM org WHERE mgr IS NULL "
        "UNION ALL SELECT o.id, t.lvl + 1 FROM org o JOIN tree t ON o.mgr = t.id) "
        "SELECT o.name, t.lvl FROM tree t JOIN org o ON o.id = t.id WHERE t.lvl >= 1 ORDER BY t.lvl, o.name")
    add("aggregate over recursive",
        "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM t WHERE n < 100) SELECT COUNT(*), SUM(n), MAX(n) FROM t")
    add("recursive limit offset",
        "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM t WHERE n < 10) SELECT n FROM t ORDER BY n LIMIT 3 OFFSET 2")
    add("union dedup numbers",
        "WITH RECURSIVE t(n) AS (SELECT 1 UNION SELECT n + 1 FROM t WHERE n < 6) SELECT n FROM t ORDER BY n")
    add("outer filter on recursive",
        "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM t WHERE n < 10) SELECT n FROM t WHERE n <> 3 AND n <> 7 ORDER BY n")
    add("recursive term filter stops chain",
        "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM t WHERE n < 10 AND n <> 3) SELECT n FROM t ORDER BY n")
    add("multiple anchors union all",
        "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT 5 UNION ALL SELECT n + 1 FROM t WHERE n < 8) SELECT n FROM t ORDER BY n")
    add("group by level",
        "WITH RECURSIVE tree(id, lvl) AS (SELECT id, 0 FROM org WHERE mgr IS NULL "
        "UNION ALL SELECT o.id, t.lvl + 1 FROM org o JOIN tree t ON o.mgr = t.id) SELECT lvl, COUNT(*) FROM tree GROUP BY lvl ORDER BY lvl")
    add("recursive in derived table",
        "SELECT MAX(lvl) FROM (WITH RECURSIVE tree(id, lvl) AS (SELECT id, 0 FROM org WHERE mgr IS NULL "
        "UNION ALL SELECT o.id, t.lvl + 1 FROM org o JOIN tree t ON o.mgr = t.id) SELECT id, lvl FROM tree) d")
    add("cte referenced twice",
        "WITH RECURSIVE t(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM t WHERE n < 5) SELECT (SELECT COUNT(*) FROM t), (SELECT SUM(n) FROM t)")
    return s


# ---------------------------------------------------------------------------
# Scenario 3: triggers (M4-T2 surface, workload-level)
# ---------------------------------------------------------------------------
def scenario_triggers():
    s = []
    add = lambda label, ys, pg=None: s.append((label, ys, pg))

    add("create accounts",
        "CREATE TABLE accounts (id INT8 PRIMARY KEY, owner TEXT, balance INT8, status TEXT) MODE CACHE",
        "CREATE TABLE accounts (id INT8 PRIMARY KEY, owner TEXT, balance INT8, status TEXT)")
    add("create ledger",
        "CREATE TABLE ledger (acct INT8, op TEXT, delta INT8, note TEXT) MODE CACHE",
        "CREATE TABLE ledger (acct INT8, op TEXT, delta INT8, note TEXT)")
    add("create stats",
        "CREATE TABLE stats (k TEXT PRIMARY KEY, v INT8) MODE CACHE",
        "CREATE TABLE stats (k TEXT PRIMARY KEY, v INT8)")
    add("seed stats", "INSERT INTO stats VALUES ('adj', 0), ('closes', 0), ('ledger', 0), ('opens', 0), ('stmts', 0)")

    # BEFORE INSERT triggers are created OUT of alphabetical order on purpose:
    # PostgreSQL fires same-event triggers in name order, so acc_b1_norm runs
    # first, then acc_b2_tag ('A'), then acc_b3_tag ('B').
    ys, pg = trgfn("acc_b2_tag",
                   "set new.status = new.status || 'A'; return 1;",
                   "BEGIN NEW.status := NEW.status || 'A'; RETURN NEW; END;")
    add("fn acc_b2_tag", ys, pg)
    add("trg acc_b2_tag", "CREATE TRIGGER acc_b2_tag BEFORE INSERT ON accounts FOR EACH ROW EXECUTE FUNCTION acc_b2_tag()")

    ys, pg = trgfn("acc_b1_norm",
                   "set new.owner = upper(new.owner); if new.status is null { set new.status = 'open'; } return 1;",
                   "BEGIN NEW.owner := upper(NEW.owner); IF NEW.status IS NULL THEN NEW.status := 'open'; END IF; RETURN NEW; END;")
    add("fn acc_b1_norm", ys, pg)
    add("trg acc_b1_norm", "CREATE TRIGGER acc_b1_norm BEFORE INSERT ON accounts FOR EACH ROW EXECUTE FUNCTION acc_b1_norm()")

    ys, pg = trgfn("acc_b3_tag",
                   "set new.status = new.status || 'B'; return 1;",
                   "BEGIN NEW.status := NEW.status || 'B'; RETURN NEW; END;")
    add("fn acc_b3_tag", ys, pg)
    add("trg acc_b3_tag", "CREATE TRIGGER acc_b3_tag BEFORE INSERT ON accounts FOR EACH ROW EXECUTE FUNCTION acc_b3_tag()")

    ys, pg = trgfn("acc_b4_guard",
                   "if new.balance < 0 { raise exception 'negative balance'; } return 1;",
                   "BEGIN IF NEW.balance < 0 THEN RAISE EXCEPTION 'negative balance'; END IF; RETURN NEW; END;")
    add("fn acc_b4_guard", ys, pg)
    add("trg acc_b4_guard", "CREATE TRIGGER acc_b4_guard BEFORE INSERT ON accounts FOR EACH ROW EXECUTE FUNCTION acc_b4_guard()")

    ys, pg = trgfn("acc_a1_open",
                   "insert into ledger (acct, op, delta, note) values (new.id, 'OPEN', new.balance, new.status); "
                   "update stats set v = v + 1 where k = 'opens'; return 1;",
                   "BEGIN INSERT INTO ledger(acct, op, delta, note) VALUES (NEW.id, 'OPEN', NEW.balance, NEW.status); "
                   "UPDATE stats SET v = v + 1 WHERE k = 'opens'; RETURN NEW; END;")
    add("fn acc_a1_open", ys, pg)
    add("trg acc_a1_open", "CREATE TRIGGER acc_a1_open AFTER INSERT ON accounts FOR EACH ROW EXECUTE FUNCTION acc_a1_open()")

    ys, pg = trgfn("acc_a2_big",
                   "insert into ledger (acct, op, delta, note) values (new.id, 'BIG', new.balance, 'high'); return 1;",
                   "BEGIN INSERT INTO ledger(acct, op, delta, note) VALUES (NEW.id, 'BIG', NEW.balance, 'high'); RETURN NEW; END;")
    add("fn acc_a2_big", ys, pg)
    add("trg acc_a2_big", "CREATE TRIGGER acc_a2_big AFTER INSERT ON accounts FOR EACH ROW WHEN (new.balance > 1000) EXECUTE FUNCTION acc_a2_big()")

    ys, pg = trgfn("acc_a3_stmt",
                   "insert into ledger (acct, op, delta, note) values (0, 'STMT_INS', 0, 'ins'); "
                   "update stats set v = v + 1 where k = 'stmts'; return 1;",
                   "BEGIN INSERT INTO ledger(acct, op, delta, note) VALUES (0, 'STMT_INS', 0, 'ins'); "
                   "UPDATE stats SET v = v + 1 WHERE k = 'stmts'; RETURN NULL; END;")
    add("fn acc_a3_stmt", ys, pg)
    add("trg acc_a3_stmt", "CREATE TRIGGER acc_a3_stmt AFTER INSERT ON accounts FOR EACH STATEMENT EXECUTE FUNCTION acc_a3_stmt()")

    # nested trigger: ledger insert updates the ledger counter
    ys, pg = trgfn("led_a1_cnt",
                   "update stats set v = v + 1 where k = 'ledger'; return 1;",
                   "BEGIN UPDATE stats SET v = v + 1 WHERE k = 'ledger'; RETURN NEW; END;")
    add("fn led_a1_cnt", ys, pg)
    add("trg led_a1_cnt", "CREATE TRIGGER led_a1_cnt AFTER INSERT ON ledger FOR EACH ROW EXECUTE FUNCTION led_a1_cnt()")

    ys, pg = trgfn("acc_bu1_guard",
                   "if new.balance < 0 { raise exception 'negative balance'; } "
                   "if old.status = 'frozen' and new.status <> 'frozen' { raise exception 'frozen account'; } "
                   "set new.owner = upper(new.owner); return 1;",
                   "BEGIN IF NEW.balance < 0 THEN RAISE EXCEPTION 'negative balance'; END IF; "
                   "IF OLD.status = 'frozen' AND NEW.status <> 'frozen' THEN RAISE EXCEPTION 'frozen account'; END IF; "
                   "NEW.owner := upper(NEW.owner); RETURN NEW; END;")
    add("fn acc_bu1_guard", ys, pg)
    add("trg acc_bu1_guard", "CREATE TRIGGER acc_bu1_guard BEFORE UPDATE ON accounts FOR EACH ROW EXECUTE FUNCTION acc_bu1_guard()")

    ys, pg = trgfn("acc_au1_adj",
                   "insert into ledger (acct, op, delta, note) values (new.id, 'ADJ', new.balance - old.balance, old.owner || '->' || new.owner); "
                   "update stats set v = v + 1 where k = 'adj'; return 1;",
                   "BEGIN INSERT INTO ledger(acct, op, delta, note) VALUES (NEW.id, 'ADJ', NEW.balance - OLD.balance, OLD.owner || '->' || NEW.owner); "
                   "UPDATE stats SET v = v + 1 WHERE k = 'adj'; RETURN NEW; END;")
    add("fn acc_au1_adj", ys, pg)
    add("trg acc_au1_adj", "CREATE TRIGGER acc_au1_adj AFTER UPDATE ON accounts FOR EACH ROW EXECUTE FUNCTION acc_au1_adj()")

    ys, pg = trgfn("acc_au2_stmt",
                   "insert into ledger (acct, op, delta, note) values (0, 'STMT_UPD', 0, 'upd'); return 1;",
                   "BEGIN INSERT INTO ledger(acct, op, delta, note) VALUES (0, 'STMT_UPD', 0, 'upd'); RETURN NULL; END;")
    add("fn acc_au2_stmt", ys, pg)
    add("trg acc_au2_stmt", "CREATE TRIGGER acc_au2_stmt AFTER UPDATE ON accounts FOR EACH STATEMENT EXECUTE FUNCTION acc_au2_stmt()")

    ys, pg = trgfn("acc_bd1_guard",
                   "if old.balance > 0 { return null; } return 1;",
                   "BEGIN IF OLD.balance > 0 THEN RETURN NULL; END IF; RETURN OLD; END;")
    add("fn acc_bd1_guard", ys, pg)
    add("trg acc_bd1_guard", "CREATE TRIGGER acc_bd1_guard BEFORE DELETE ON accounts FOR EACH ROW EXECUTE FUNCTION acc_bd1_guard()")

    ys, pg = trgfn("acc_ad1_del",
                   "insert into ledger (acct, op, delta, note) values (old.id, 'CLOSE', -old.balance, old.owner); "
                   "update stats set v = v + 1 where k = 'closes'; return 1;",
                   "BEGIN INSERT INTO ledger(acct, op, delta, note) VALUES (OLD.id, 'CLOSE', -OLD.balance, OLD.owner); "
                   "UPDATE stats SET v = v + 1 WHERE k = 'closes'; RETURN OLD; END;")
    add("fn acc_ad1_del", ys, pg)
    add("trg acc_ad1_del", "CREATE TRIGGER acc_ad1_del AFTER DELETE ON accounts FOR EACH ROW EXECUTE FUNCTION acc_ad1_del()")

    ys, pg = trgfn("acc_ad2_stmt",
                   "insert into ledger (acct, op, delta, note) values (0, 'STMT_DEL', 0, 'del'); return 1;",
                   "BEGIN INSERT INTO ledger(acct, op, delta, note) VALUES (0, 'STMT_DEL', 0, 'del'); RETURN NULL; END;")
    add("fn acc_ad2_stmt", ys, pg)
    add("trg acc_ad2_stmt", "CREATE TRIGGER acc_ad2_stmt AFTER DELETE ON accounts FOR EACH STATEMENT EXECUTE FUNCTION acc_ad2_stmt()")

    # workload DML
    add("insert multi", "INSERT INTO accounts (id, owner, balance) VALUES (1, 'alice', 100), (2, 'bob', 1200), (3, 'carol', 50)")
    add("select accounts after insert", "SELECT id, owner, balance, status FROM accounts ORDER BY id")
    add("select ledger after insert", "SELECT acct, op, delta, note FROM ledger ORDER BY acct, op, delta, note")
    add("select stats after insert", "SELECT k, v FROM stats ORDER BY k")

    # failing multi-row insert must be atomic (row 4 and its ledger rows rolled back)
    add("insert multi with failure", "INSERT INTO accounts (id, owner, balance) VALUES (4, 'dave', 10), (5, 'erin', -5), (6, 'frank', 20)")
    add("count accounts after failed insert", "SELECT COUNT(*) FROM accounts")
    add("count ledger after failed insert", "SELECT COUNT(*) FROM ledger")
    add("stats after failed insert", "SELECT k, v FROM stats ORDER BY k")

    add("update negative guard", "UPDATE accounts SET balance = -10 WHERE id = 1")
    add("account 1 unchanged", "SELECT id, owner, balance, status FROM accounts WHERE id = 1")
    add("update ok", "UPDATE accounts SET owner = 'alice2', balance = 150 WHERE id = 1")
    add("account 1 updated", "SELECT id, owner, balance, status FROM accounts WHERE id = 1")
    add("ledger adj after update", "SELECT acct, op, delta, note FROM ledger WHERE op = 'ADJ' ORDER BY acct, note")
    add("stats adj after update", "SELECT k, v FROM stats WHERE k = 'adj'")

    add("freeze account 3", "UPDATE accounts SET status = 'frozen' WHERE id = 3")
    add("unfreeze account 3 rejected", "UPDATE accounts SET status = 'open' WHERE id = 3")
    add("account 3 stays frozen", "SELECT id, owner, balance, status FROM accounts WHERE id = 3")

    add("update multi with failure", "UPDATE accounts SET balance = balance - 100 WHERE id IN (2, 3)")
    add("account 2 unchanged", "SELECT id, balance FROM accounts WHERE id = 2")

    add("update zero rows", "UPDATE accounts SET balance = balance WHERE id = 999")
    add("stats stmt upd fired", "SELECT k, v FROM stats WHERE k = 'stmts'")
    add("ledger stmt upd rows", "SELECT acct, op, delta, note FROM ledger WHERE op = 'STMT_UPD'")

    add("delete vetoed positive balance", "DELETE FROM accounts WHERE id = 1")
    add("account 1 still present", "SELECT COUNT(*) FROM accounts WHERE id = 1")
    add("ledger stmt del fired", "SELECT acct, op, delta, note FROM ledger WHERE op = 'STMT_DEL'")

    add("insert zero balance account", "INSERT INTO accounts (id, owner, balance) VALUES (7, 'zero', 0)")
    add("delete zero balance allowed", "DELETE FROM accounts WHERE id = 7")
    add("account 7 gone", "SELECT COUNT(*) FROM accounts WHERE id = 7")
    add("ledger close rows", "SELECT acct, op, delta, note FROM ledger WHERE op = 'CLOSE' ORDER BY acct")

    # INSTEAD OF triggers on a view
    add("create acct view", "CREATE VIEW acct_view AS SELECT id, owner, balance, status FROM accounts")
    ys, pg = trgfn("vw_ins",
                   "insert into accounts (id, owner, balance, status) values (new.id, new.owner, new.balance, new.status); return 1;",
                   "BEGIN INSERT INTO accounts(id, owner, balance, status) VALUES (NEW.id, NEW.owner, NEW.balance, NEW.status); RETURN NEW; END;")
    add("fn vw_ins", ys, pg)
    add("trg acct_view_ins", "CREATE TRIGGER acct_view_ins INSTEAD OF INSERT ON acct_view FOR EACH ROW EXECUTE FUNCTION vw_ins()")
    add("insert view row", "INSERT INTO acct_view (id, owner, balance, status) VALUES (10, 'zoe', 5, 'open')")
    add("account 10 after view insert", "SELECT id, owner, balance, status FROM accounts WHERE id = 10")

    ys, pg = trgfn("vw_upd",
                   "update accounts set owner = new.owner, balance = new.balance where id = old.id; return 1;",
                   "BEGIN UPDATE accounts SET owner = NEW.owner, balance = NEW.balance WHERE id = OLD.id; RETURN NEW; END;")
    add("fn vw_upd", ys, pg)
    add("trg acct_view_upd", "CREATE TRIGGER acct_view_upd INSTEAD OF UPDATE ON acct_view FOR EACH ROW EXECUTE FUNCTION vw_upd()")
    add("update view row", "UPDATE acct_view SET owner = 'zara', balance = 60 WHERE id = 10")
    add("account 10 after view update", "SELECT id, owner, balance, status FROM accounts WHERE id = 10")

    ys, pg = trgfn("vw_del",
                   "delete from accounts where id = old.id; return 1;",
                   "BEGIN DELETE FROM accounts WHERE id = OLD.id; RETURN OLD; END;")
    add("fn vw_del", ys, pg)
    add("trg acct_view_del", "CREATE TRIGGER acct_view_del INSTEAD OF DELETE ON acct_view FOR EACH ROW EXECUTE FUNCTION vw_del()")
    add("delete view row", "DELETE FROM acct_view WHERE id = 10")
    add("account 10 vetoed by base delete trigger", "SELECT COUNT(*) FROM accounts WHERE id = 10")

    add("select accounts final", "SELECT id, owner, balance, status FROM accounts ORDER BY id")
    add("select ledger final", "SELECT acct, op, delta, note FROM ledger ORDER BY acct, op, delta, note")
    add("select stats final", "SELECT k, v FROM stats ORDER BY k")

    # trigger DDL validation parity
    add("bad duplicate trigger", "CREATE TRIGGER acc_b1_norm AFTER INSERT ON accounts FOR EACH STATEMENT EXECUTE FUNCTION acc_a3_stmt()")
    add("bad before row on view", "CREATE TRIGGER bad_view BEFORE INSERT ON acct_view FOR EACH ROW EXECUTE FUNCTION vw_ins()")
    add("bad instead of on table", "CREATE TRIGGER bad_tbl INSTEAD OF INSERT ON accounts FOR EACH ROW EXECUTE FUNCTION vw_ins()")
    add("bad instead of statement", "CREATE TRIGGER bad_stmt INSTEAD OF INSERT ON acct_view FOR EACH STATEMENT EXECUTE FUNCTION vw_ins()")
    add("bad missing function", "CREATE TRIGGER bad_fn AFTER INSERT ON accounts FOR EACH ROW EXECUTE FUNCTION nope()")
    add("drop trigger wrong table", "DROP TRIGGER acc_b3_tag ON ledger")
    add("drop trigger missing", "DROP TRIGGER nope ON accounts")
    add("drop trigger acc_b2_tag", "DROP TRIGGER acc_b2_tag ON accounts")
    add("insert after drop", "INSERT INTO accounts (id, owner, balance) VALUES (11, 'x', 0)")
    add("account 11 status after drop", "SELECT id, owner, status FROM accounts WHERE id = 11")
    return s


# ---------------------------------------------------------------------------
# Scenario 4: procedures and functions (M4-T2 surface, workload-level)
# ---------------------------------------------------------------------------
def scenario_procs():
    s = []
    add = lambda label, ys, pg=None: s.append((label, ys, pg))

    add("create items",
        "CREATE TABLE items (id INT8 PRIMARY KEY, name TEXT, qty INT8, price INT8) MODE CACHE",
        "CREATE TABLE items (id INT8 PRIMARY KEY, name TEXT, qty INT8, price INT8)")
    add("create log",
        "CREATE TABLE log (id INT8, msg TEXT) MODE CACHE",
        "CREATE TABLE log (id INT8, msg TEXT)")

    ys, pg = fn_pair("f_add", "a INT, b INT", "INT", "return a + b;",
                     "INT", "SELECT a + b", pg_lang="sql")
    add("fn f_add", ys, pg)
    add("select f_add", "SELECT f_add(2, 3), f_add(-4, 10), f_add(NULL, 3)")

    ys, pg = fn_pair("f_sum", "n INT", "INT",
                     "let s = 0; let i = 1; while i <= n { set s = s + i; set i = i + 1; } return s;",
                     "INT",
                     "DECLARE s INT := 0; i INT := 1; BEGIN WHILE i <= n LOOP s := s + i; i := i + 1; END LOOP; RETURN s; END;")
    add("fn f_sum", ys, pg)
    add("select f_sum", "SELECT f_sum(10), f_sum(0), f_sum(100)")

    ys, pg = fn_pair("f_sign", "n INT", "TEXT",
                     "if n < 0 { return 'neg'; } else { if n = 0 { return 'zero'; } else { return 'pos'; } } return 'none';",
                     "TEXT",
                     "BEGIN IF n < 0 THEN RETURN 'neg'; ELSIF n = 0 THEN RETURN 'zero'; ELSE RETURN 'pos'; END IF; END;")
    add("fn f_sign", ys, pg)
    add("select f_sign", "SELECT f_sign(-5), f_sign(0), f_sign(7)")

    ys, pg = fn_pair("f_add3", "a INT, b INT, c INT", "INT", "return f_add(f_add(a, b), c);",
                     "INT", "BEGIN RETURN f_add(f_add(a, b), c); END;")
    add("fn f_add3", ys, pg)
    add("select f_add3", "SELECT f_add3(1, 2, 3), f_add3(10, 20, 30)")

    ys, pg = fn_pair("f_fact", "n INT", "INT",
                     "if n <= 1 { return 1; } return n * f_fact(n - 1);",
                     "INT", "BEGIN IF n <= 1 THEN RETURN 1; END IF; RETURN n * f_fact(n - 1); END;")
    add("fn f_fact", ys, pg)
    add("select f_fact", "SELECT f_fact(1), f_fact(5), f_fact(10)")

    ys, pg = fn_pair("f_count_even", "n INT", "INT",
                     "let i = 1; let c = 0; while i <= n { if i % 2 = 0 { set c = c + 1; } set i = i + 1; } return c;",
                     "INT",
                     "DECLARE i INT := 1; c INT := 0; BEGIN WHILE i <= n LOOP IF i % 2 = 0 THEN c := c + 1; END IF; i := i + 1; END LOOP; RETURN c; END;")
    add("fn f_count_even", ys, pg)
    add("select f_count_even", "SELECT f_count_even(10), f_count_even(7)")

    ys, pg = fn_pair("f_discount", "p INT8", "INT",
                     "if p >= 100 { return p - 10; } return p;",
                     "INT", "BEGIN IF p >= 100 THEN RETURN p - 10; END IF; RETURN p; END;")
    add("fn f_discount", ys, pg)
    add("select f_discount columns", "SELECT id, f_discount(price) FROM items ORDER BY id")

    ys, pg = fn_pair("f_heavy", "q INT8", "INT",
                     "if q >= 5 { return 1; } return 0;",
                     "INT", "BEGIN IF q >= 5 THEN RETURN 1; END IF; RETURN 0; END;")
    add("fn f_heavy", ys, pg)

    ys, pg = fn_pair("f_log_add", "k INT, m TEXT", "INT",
                     "insert into log (id, msg) values (k, m); return k;",
                     "INT", "BEGIN INSERT INTO log(id, msg) VALUES (k, m); RETURN k; END;")
    add("fn f_log_add", ys, pg)

    ys, pg = fn_pair("f_inf", "n INT", "INT", "return f_inf(n + 1);",
                     "INT", "BEGIN RETURN f_inf(n + 1); END;")
    add("fn f_inf", ys, pg)

    ys = "CREATE PROCEDURE p_add_item(k INT, nm TEXT, q INT, pr INT) LANGUAGE spid3r AS $$ insert into items (id, name, qty, price) values (k, nm, q, pr); $$"
    pg = "CREATE PROCEDURE p_add_item(k INT, nm TEXT, q INT, pr INT) LANGUAGE plpgsql AS $$ BEGIN INSERT INTO items(id, name, qty, price) VALUES (k, nm, q, pr); END; $$"
    add("proc p_add_item", ys, pg)
    add("call p_add_item", "CALL p_add_item(1, 'pen', 5, 120)")
    add("select items after call", "SELECT id, name, qty, price FROM items ORDER BY id")

    ys = "CREATE PROCEDURE p_seed_loop(n INT) LANGUAGE spid3r AS $$ let i = 1; while i <= n { insert into items (id, name, qty, price) values (100 + i, 'bulk', i, i * 10); set i = i + 1; } $$"
    pg = "CREATE PROCEDURE p_seed_loop(n INT) LANGUAGE plpgsql AS $$ DECLARE i INT := 1; BEGIN WHILE i <= n LOOP INSERT INTO items(id, name, qty, price) VALUES (100 + i, 'bulk', i, i * 10); i := i + 1; END LOOP; END; $$"
    add("proc p_seed_loop", ys, pg)
    add("call p_seed_loop", "CALL p_seed_loop(3)")
    add("select items after loop", "SELECT id, name, qty, price FROM items ORDER BY id")

    ys = "CREATE PROCEDURE p_checked(k INT) LANGUAGE spid3r AS $$ if k < 0 { raise exception 'negative id not allowed'; } raise notice 'inserting'; insert into items (id, name, qty) values (k, 'ok', 0); $$"
    pg = "CREATE PROCEDURE p_checked(k INT) LANGUAGE plpgsql AS $$ BEGIN IF k < 0 THEN RAISE EXCEPTION 'negative id not allowed'; END IF; RAISE NOTICE 'inserting'; INSERT INTO items(id, name, qty) VALUES (k, 'ok', 0); END; $$"
    add("proc p_checked", ys, pg)
    add("call p_checked bad", "CALL p_checked(-1)")
    add("call p_checked ok", "CALL p_checked(50)")
    add("select item 50", "SELECT id, name, qty, price FROM items WHERE id = 50")

    ys = "CREATE PROCEDURE p_partial(k INT) LANGUAGE spid3r AS $$ insert into items (id, name, qty, price) values (k, 'tmp', 1, 1); raise exception 'boom'; $$"
    pg = "CREATE PROCEDURE p_partial(k INT) LANGUAGE plpgsql AS $$ BEGIN INSERT INTO items(id, name, qty, price) VALUES (k, 'tmp', 1, 1); RAISE EXCEPTION 'boom'; END; $$"
    add("proc p_partial", ys, pg)
    add("call p_partial fails", "CALL p_partial(900)")
    add("call p_partial rolled back", "SELECT COUNT(*) FROM items WHERE id = 900")

    ys = "CREATE PROCEDURE p_transfer(k INT, delta INT) LANGUAGE spid3r AS $$ if delta = 0 { raise exception 'zero delta'; } update items set qty = qty + delta where id = k; $$"
    pg = "CREATE PROCEDURE p_transfer(k INT, delta INT) LANGUAGE plpgsql AS $$ BEGIN IF delta = 0 THEN RAISE EXCEPTION 'zero delta'; END IF; UPDATE items SET qty = qty + delta WHERE id = k; END; $$"
    add("proc p_transfer", ys, pg)
    add("call p_transfer ok", "CALL p_transfer(1, 5)")
    add("call p_transfer zero", "CALL p_transfer(1, 0)")
    add("item 1 qty", "SELECT id, qty FROM items WHERE id = 1")

    add("select f_log_add side effects", "SELECT f_log_add(1, 'hello'), f_log_add(2, 'world')")
    add("select log rows", "SELECT id, msg FROM log ORDER BY id")

    add("update using function", "UPDATE items SET price = f_discount(price) WHERE id IN (1, 101)")
    add("select after function update", "SELECT id, price FROM items WHERE id IN (1, 101) ORDER BY id")
    add("select function in where", "SELECT id, name FROM items WHERE f_heavy(qty) = 1 ORDER BY id")
    add("select function on column", "SELECT id, f_discount(price) FROM items ORDER BY id")

    add("call missing procedure", "CALL p_nope()")
    add("call function as procedure", "CALL f_add(1, 2)")
    add("select procedure as function", "SELECT p_add_item(2, 'x', 1, 1)")
    add("drop procedure as function", "DROP FUNCTION p_add_item")
    add("drop function missing", "DROP FUNCTION nope")
    add("drop function if exists missing", "DROP FUNCTION IF EXISTS nope")

    ys, pg = fn_pair("f_add", "a INT, b INT", "INT", "return a + b;", "INT", "SELECT a + b", pg_lang="sql")
    add("fn duplicate", ys, pg)
    ys, pg = fn_pair("f_add", "a INT, b INT", "INT", "return a + b + 1;", "INT", "SELECT a + b + 1", pg_lang="sql")
    add("fn replace", ys.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION"),
        pg.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION"))
    add("select f_add replaced", "SELECT f_add(2, 3)")

    add("select infinite recursion", "SELECT f_inf(1)")

    add("drop function f_add", "DROP FUNCTION f_add(a INT, b INT)")
    add("drop procedure p_checked", "DROP PROCEDURE p_checked(INT)")
    return s


SCENARIOS = {
    "window_workloads": scenario_windows,
    "recursive_cte_workloads": scenario_recursive,
    "trigger_workloads": scenario_triggers,
    "procedure_workloads": scenario_procs,
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spid3r", default=None)
    ap.add_argument("--container", default=CONTAINER)
    ap.add_argument("--report", default=str(ROOT / "docs" / "benchmarks" / "results" / "sql" / "m4_g2_pg16_diff.json"))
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
