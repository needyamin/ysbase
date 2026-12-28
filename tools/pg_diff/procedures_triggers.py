#!/usr/bin/env python3
"""M4-T2 differential check: YSBASE procedural/trigger/view semantics vs PostgreSQL 16.

Runs the same logical workload on YSBASE (tools/sql_batch_runner.matrix, AOT
built to build/sql_batch_runner.exe) and on a PostgreSQL 16 container
(postgres:16-alpine via Docker).  Trigger/procedure bodies are written in each
engine's own dialect (sandboxed Spid3r for YSBASE, PL/pgSQL for PostgreSQL);
all SQL-level DML/DDL, command tags, result rows and SQLSTATE codes must match.

Usage:
  python tools/pg_diff/procedures_triggers.py [--spid3r PATH] [--container NAME] [--report PATH]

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
CONTAINER = "ysbase-m4t2-pg"
PG_DB = "ysbase_m4t2_diff"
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
         "-v", "VERBOSITY=verbose", "-v", "ON_ERROR_STOP=1", "-P", "null=NULL"],
        input_text=sql + "\n",
    )
    out = res.stdout.decode("utf-8", "replace")
    err = res.stderr.decode("utf-8", "replace")
    if res.returncode != 0:
        m = SQLSTATE_RE.search(err)
        return {"ok": False, "code": m.group(1) if m else "XXXXX", "message": err.strip()}
    return {"ok": True, "raw": out.strip()}


def ys_exec(runner: Path, sql: str):
    with tempfile.NamedTemporaryFile("w", suffix=".sql", delete=False, encoding="utf-8") as fh:
        fh.write(sql + "\n")
        path = fh.name
    try:
        res = run([str(runner), path])
    finally:
        try:
            os.unlink(path)
        except OSError:
            pass
    out = res.stdout.decode("utf-8", "replace").strip().splitlines()
    if not out:
        return {"ok": False, "code": "XXXXX", "message": res.stderr.decode("utf-8", "replace")}
    try:
        return json.loads(out[-1])
    except json.JSONDecodeError:
        return {"ok": False, "code": "XXXXX", "message": out[-1]}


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
            elif cell in ("t", "f") and False:
                cells.append(cell == "t")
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
    return sql.lstrip().upper().startswith("SELECT ")


def scenario_views():
    steps = []
    steps.append(("create emp",
                  "CREATE TABLE emp (id INT8 PRIMARY KEY, name TEXT, dept TEXT) MODE CACHE",
                  "CREATE TABLE emp (id INT8 PRIMARY KEY, name TEXT, dept TEXT)"))
    steps.append(("seed emp",
                  "INSERT INTO emp VALUES (1, 'a', 'eng'), (2, 'b', 'eng'), (3, 'c', 'sales')",
                  None))
    steps.append(("create view with check option",
                  "CREATE VIEW eng AS SELECT id, name, dept FROM emp WHERE dept = 'eng' WITH CHECK OPTION",
                  None))
    steps.append(("select view", "SELECT id, name, dept FROM eng ORDER BY id", None))
    steps.append(("insert visible row", "INSERT INTO eng (id, name, dept) VALUES (4, 'd', 'eng')", None))
    steps.append(("insert invisible row", "INSERT INTO eng (id, name, dept) VALUES (5, 'e', 'sales')", None))
    steps.append(("insert null predicate", "INSERT INTO eng (id, name) VALUES (6, 'f')", None))
    steps.append(("update out of view", "UPDATE eng SET dept = 'sales' WHERE id = 1", None))
    steps.append(("update in view", "UPDATE eng SET name = 'aa' WHERE id = 1", None))
    steps.append(("update invisible row", "UPDATE eng SET name = 'x' WHERE id = 3", None))
    steps.append(("delete invisible row", "DELETE FROM eng WHERE id = 3", None))
    steps.append(("delete visible row", "DELETE FROM eng WHERE id = 4", None))
    steps.append(("select base", "SELECT id, name, dept FROM emp ORDER BY id", None))
    steps.append(("create reordered view",
                  "CREATE VIEW reord AS SELECT name, id, dept FROM emp WHERE dept = 'eng' WITH LOCAL CHECK OPTION",
                  None))
    steps.append(("insert positional reordered", "INSERT INTO reord VALUES ('zed', 30, 'eng')", None))
    steps.append(("select base 2", "SELECT id, name, dept FROM emp ORDER BY id", None))
    steps.append(("create view no check", "CREATE VIEW allv AS SELECT id, name, dept FROM emp", None))
    steps.append(("insert outside predicate", "INSERT INTO allv (id, name, dept) VALUES (10, 'x', 'sales')", None))
    steps.append(("create narrow view",
                  "CREATE VIEW eng2 AS SELECT id, name FROM emp WHERE dept = 'eng' WITH CHECK OPTION",
                  None))
    steps.append(("insert unknown column", "INSERT INTO eng2 (id, name, dept) VALUES (11, 'y', 'eng')", None))
    steps.append(("update unknown column", "UPDATE eng2 SET dept = 'sales' WHERE id = 1", None))
    steps.append(("create join view",
                  "CREATE VIEW bad AS SELECT a.id, b.name FROM emp a JOIN emp b ON a.id = b.id",
                  None))
    steps.append(("insert join view", "INSERT INTO bad (id, name) VALUES (99, 'x')", None))
    steps.append(("replace view",
                  "CREATE OR REPLACE VIEW eng AS SELECT id, name, dept FROM emp WHERE dept = 'eng' WITH CHECK OPTION",
                  None))
    steps.append(("drop join view", "DROP VIEW bad", None))
    steps.append(("select view final", "SELECT id, name, dept FROM eng ORDER BY id", None))
    return steps


def scenario_triggers():
    steps = []
    steps.append(("create acc",
                  "CREATE TABLE acc (id INT8 PRIMARY KEY, name TEXT, bal INT8) MODE CACHE",
                  "CREATE TABLE acc (id INT8 PRIMARY KEY, name TEXT, bal INT8)"))
    steps.append(("create audit",
                  "CREATE TABLE audit (op TEXT, acc_id INT8, detail TEXT) MODE CACHE",
                  "CREATE TABLE audit (op TEXT, acc_id INT8, detail TEXT)"))
    steps.append(("fn trg_norm",
                  "CREATE FUNCTION trg_norm() RETURNS INT LANGUAGE spid3r AS $$ set new.name = upper(new.name); return 1; $$",
                  "CREATE FUNCTION trg_norm() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN NEW.name := upper(NEW.name); RETURN NEW; END; $$"))
    steps.append(("trg acc_norm",
                  "CREATE TRIGGER acc_norm BEFORE INSERT ON acc FOR EACH ROW EXECUTE FUNCTION trg_norm()", None))
    steps.append(("fn trg_suffix",
                  "CREATE FUNCTION trg_suffix() RETURNS INT LANGUAGE spid3r AS $$ set new.name = new.name || '!'; return 1; $$",
                  "CREATE FUNCTION trg_suffix() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN NEW.name := NEW.name || '!'; RETURN NEW; END; $$"))
    steps.append(("trg acc_suffix",
                  "CREATE TRIGGER acc_suffix BEFORE INSERT ON acc FOR EACH ROW EXECUTE FUNCTION trg_suffix()", None))
    steps.append(("fn trg_no_neg",
                  "CREATE FUNCTION trg_no_neg() RETURNS INT LANGUAGE spid3r AS $$ if new.bal < 0 { return null; } return 1; $$",
                  "CREATE FUNCTION trg_no_neg() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.bal < 0 THEN RETURN NULL; END IF; RETURN NEW; END; $$"))
    steps.append(("trg acc_no_neg",
                  "CREATE TRIGGER acc_no_neg BEFORE INSERT ON acc FOR EACH ROW EXECUTE FUNCTION trg_no_neg()", None))
    steps.append(("fn trg_audit_ins",
                  "CREATE FUNCTION trg_audit_ins() RETURNS INT LANGUAGE spid3r AS $$ insert into audit (op, acc_id, detail) values ('INS', new.id, new.name); return 1; $$",
                  "CREATE FUNCTION trg_audit_ins() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN INSERT INTO audit(op, acc_id, detail) VALUES ('INS', NEW.id, NEW.name); RETURN NEW; END; $$"))
    steps.append(("trg acc_audit_ins",
                  "CREATE TRIGGER acc_audit_ins AFTER INSERT ON acc FOR EACH ROW EXECUTE FUNCTION trg_audit_ins()", None))
    steps.append(("fn trg_big",
                  "CREATE FUNCTION trg_big() RETURNS INT LANGUAGE spid3r AS $$ insert into audit (op, acc_id, detail) values ('BIG', new.id, 'high'); return 1; $$",
                  "CREATE FUNCTION trg_big() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN INSERT INTO audit(op, acc_id, detail) VALUES ('BIG', NEW.id, 'high'); RETURN NEW; END; $$"))
    steps.append(("trg acc_big",
                  "CREATE TRIGGER acc_big AFTER INSERT ON acc FOR EACH ROW WHEN (new.bal > 1000) EXECUTE FUNCTION trg_big()", None))
    steps.append(("fn trg_stmt",
                  "CREATE FUNCTION trg_stmt() RETURNS INT LANGUAGE spid3r AS $$ insert into audit (op, acc_id, detail) values ('STMT', 0, 'ins'); return 1; $$",
                  "CREATE FUNCTION trg_stmt() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN INSERT INTO audit(op, acc_id, detail) VALUES ('STMT', 0, 'ins'); RETURN NULL; END; $$"))
    steps.append(("trg acc_stmt",
                  "CREATE TRIGGER acc_stmt AFTER INSERT ON acc FOR EACH STATEMENT EXECUTE FUNCTION trg_stmt()", None))
    steps.append(("insert multi",
                  "INSERT INTO acc VALUES (1, 'alice', 100), (2, 'bob', -5), (3, 'carol', 2000)", None))
    steps.append(("select acc", "SELECT id, name, bal FROM acc ORDER BY id", None))
    steps.append(("select audit",
                  "SELECT op, acc_id, detail FROM audit ORDER BY op, acc_id, detail", None))
    steps.append(("insert vetoed", "INSERT INTO acc VALUES (2, 'bob', -5)", None))
    steps.append(("fn trg_upd_guard",
                  "CREATE FUNCTION trg_upd_guard() RETURNS INT LANGUAGE spid3r AS $$ if new.bal < 0 { raise exception 'balance cannot be negative'; } set new.name = upper(new.name); return 1; $$",
                  "CREATE FUNCTION trg_upd_guard() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF NEW.bal < 0 THEN RAISE EXCEPTION 'balance cannot be negative'; END IF; NEW.name := upper(NEW.name); RETURN NEW; END; $$"))
    steps.append(("trg acc_upd_guard",
                  "CREATE TRIGGER acc_upd_guard BEFORE UPDATE ON acc FOR EACH ROW EXECUTE FUNCTION trg_upd_guard()", None))
    steps.append(("fn trg_audit_upd",
                  "CREATE FUNCTION trg_audit_upd() RETURNS INT LANGUAGE spid3r AS $$ insert into audit (op, acc_id, detail) values ('UPD', new.id, old.name || '->' || new.name); return 1; $$",
                  "CREATE FUNCTION trg_audit_upd() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN INSERT INTO audit(op, acc_id, detail) VALUES ('UPD', NEW.id, OLD.name || '->' || NEW.name); RETURN NEW; END; $$"))
    steps.append(("trg acc_audit_upd",
                  "CREATE TRIGGER acc_audit_upd AFTER UPDATE ON acc FOR EACH ROW EXECUTE FUNCTION trg_audit_upd()", None))
    steps.append(("fn trg_stmt_upd",
                  "CREATE FUNCTION trg_stmt_upd() RETURNS INT LANGUAGE spid3r AS $$ insert into audit (op, acc_id, detail) values ('USTMT', 0, 'upd'); return 1; $$",
                  "CREATE FUNCTION trg_stmt_upd() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN INSERT INTO audit(op, acc_id, detail) VALUES ('USTMT', 0, 'upd'); RETURN NULL; END; $$"))
    steps.append(("trg acc_stmt_upd",
                  "CREATE TRIGGER acc_stmt_upd AFTER UPDATE ON acc FOR EACH STATEMENT EXECUTE FUNCTION trg_stmt_upd()", None))
    steps.append(("update negative", "UPDATE acc SET bal = -1 WHERE id = 1", None))
    steps.append(("select acc after bad update", "SELECT name, bal FROM acc WHERE id = 1", None))
    steps.append(("update ok", "UPDATE acc SET name = 'alicia', bal = 120 WHERE id = 1", None))
    steps.append(("select acc after update", "SELECT name, bal FROM acc WHERE id = 1", None))
    steps.append(("select audit upd",
                  "SELECT op, acc_id, detail FROM audit WHERE op = 'UPD' AND acc_id = 1 ORDER BY detail", None))
    steps.append(("update zero rows", "UPDATE acc SET bal = bal WHERE id = 999", None))
    steps.append(("count ustmt", "SELECT COUNT(*) FROM audit WHERE op = 'USTMT'", None))
    steps.append(("fn trg_no_del_vip",
                  "CREATE FUNCTION trg_no_del_vip() RETURNS INT LANGUAGE spid3r AS $$ if old.id = 1 { return null; } return 1; $$",
                  "CREATE FUNCTION trg_no_del_vip() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN IF OLD.id = 1 THEN RETURN NULL; END IF; RETURN OLD; END; $$"))
    steps.append(("trg acc_del_guard",
                  "CREATE TRIGGER acc_del_guard BEFORE DELETE ON acc FOR EACH ROW EXECUTE FUNCTION trg_no_del_vip()", None))
    steps.append(("fn trg_audit_del",
                  "CREATE FUNCTION trg_audit_del() RETURNS INT LANGUAGE spid3r AS $$ insert into audit (op, acc_id, detail) values ('DEL', old.id, old.name); return 1; $$",
                  "CREATE FUNCTION trg_audit_del() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN INSERT INTO audit(op, acc_id, detail) VALUES ('DEL', OLD.id, OLD.name); RETURN OLD; END; $$"))
    steps.append(("trg acc_audit_del",
                  "CREATE TRIGGER acc_audit_del AFTER DELETE ON acc FOR EACH ROW EXECUTE FUNCTION trg_audit_del()", None))
    steps.append(("delete vetoed", "DELETE FROM acc WHERE id = 1", None))
    steps.append(("delete row 3", "DELETE FROM acc WHERE id = 3", None))
    steps.append(("select audit del",
                  "SELECT op, acc_id, detail FROM audit WHERE op = 'DEL' ORDER BY acc_id", None))
    steps.append(("create view acc_view", "CREATE VIEW acc_view AS SELECT id, name, bal FROM acc", None))
    steps.append(("fn trg_view_ins",
                  "CREATE FUNCTION trg_view_ins() RETURNS INT LANGUAGE spid3r AS $$ insert into acc (id, name, bal) values (new.id, new.name, new.bal); return 1; $$",
                  "CREATE FUNCTION trg_view_ins() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN INSERT INTO acc(id, name, bal) VALUES (NEW.id, NEW.name, NEW.bal); RETURN NEW; END; $$"))
    steps.append(("trg acc_view_ins",
                  "CREATE TRIGGER acc_view_ins INSTEAD OF INSERT ON acc_view FOR EACH ROW EXECUTE FUNCTION trg_view_ins()", None))
    steps.append(("insert view", "INSERT INTO acc_view (id, name, bal) VALUES (20, 'zoe', 7)", None))
    steps.append(("select acc 20", "SELECT name, bal FROM acc WHERE id = 20", None))
    steps.append(("fn trg_view_upd",
                  "CREATE FUNCTION trg_view_upd() RETURNS INT LANGUAGE spid3r AS $$ update acc set name = new.name, bal = new.bal where id = old.id; return 1; $$",
                  "CREATE FUNCTION trg_view_upd() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN UPDATE acc SET name = NEW.name, bal = NEW.bal WHERE id = OLD.id; RETURN NEW; END; $$"))
    steps.append(("trg acc_view_upd",
                  "CREATE TRIGGER acc_view_upd INSTEAD OF UPDATE ON acc_view FOR EACH ROW EXECUTE FUNCTION trg_view_upd()", None))
    steps.append(("update view", "UPDATE acc_view SET name = 'zara', bal = 9 WHERE id = 20", None))
    steps.append(("select acc 20 after update", "SELECT name, bal FROM acc WHERE id = 20", None))
    steps.append(("fn trg_view_del",
                  "CREATE FUNCTION trg_view_del() RETURNS INT LANGUAGE spid3r AS $$ delete from acc where id = old.id; return 1; $$",
                  "CREATE FUNCTION trg_view_del() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN DELETE FROM acc WHERE id = OLD.id; RETURN OLD; END; $$"))
    steps.append(("trg acc_view_del",
                  "CREATE TRIGGER acc_view_del INSTEAD OF DELETE ON acc_view FOR EACH ROW EXECUTE FUNCTION trg_view_del()", None))
    steps.append(("delete view", "DELETE FROM acc_view WHERE id = 20", None))
    steps.append(("count acc 20", "SELECT COUNT(*) FROM acc WHERE id = 20", None))
    # trigger DDL validation parity
    steps.append(("bad before row on view",
                  "CREATE TRIGGER bad1 BEFORE INSERT ON acc_view FOR EACH ROW EXECUTE FUNCTION trg_norm()", None))
    steps.append(("bad instead of on table",
                  "CREATE TRIGGER bad2 INSTEAD OF INSERT ON acc FOR EACH ROW EXECUTE FUNCTION trg_norm()", None))
    steps.append(("bad instead of statement",
                  "CREATE TRIGGER bad3 INSTEAD OF INSERT ON acc_view FOR EACH STATEMENT EXECUTE FUNCTION trg_norm()", None))
    steps.append(("bad missing function",
                  "CREATE TRIGGER bad4 AFTER INSERT ON acc FOR EACH ROW EXECUTE FUNCTION nope()", None))
    steps.append(("bad duplicate trigger",
                  "CREATE TRIGGER acc_norm AFTER INSERT ON acc FOR EACH ROW EXECUTE FUNCTION trg_norm()", None))
    steps.append(("statement trigger on view allowed",
                  "CREATE TRIGGER acc_view_stmt AFTER INSERT ON acc_view FOR EACH STATEMENT EXECUTE FUNCTION trg_stmt()", None))
    steps.append(("drop trigger", "DROP TRIGGER acc_norm ON acc", None))
    steps.append(("insert after drop", "INSERT INTO acc VALUES (30, 'test', 1)", None))
    steps.append(("select acc 30", "SELECT name FROM acc WHERE id = 30", None))
    steps.append(("drop trigger wrong table", "DROP TRIGGER acc_suffix ON audit", None))
    steps.append(("drop trigger missing", "DROP TRIGGER nope ON acc", None))
    return steps


def scenario_procs():
    steps = []
    steps.append(("create items",
                  "CREATE TABLE items (id INT8 PRIMARY KEY, name TEXT, qty INT8) MODE CACHE",
                  "CREATE TABLE items (id INT8 PRIMARY KEY, name TEXT, qty INT8)"))
    steps.append(("fn f_add",
                  "CREATE FUNCTION f_add(a INT, b INT) RETURNS INT LANGUAGE spid3r AS $$ return a + b; $$",
                  "CREATE FUNCTION f_add(a INT, b INT) RETURNS INT LANGUAGE sql AS 'SELECT a + b'"))
    steps.append(("select f_add", "SELECT f_add(2, 3), f_add(10, 20)", None))
    steps.append(("fn f_sum",
                  "CREATE FUNCTION f_sum(n INT) RETURNS INT LANGUAGE spid3r AS $$ let s = 0; let i = 1; while i <= n { set s = s + i; set i = i + 1; } return s; $$",
                  "CREATE FUNCTION f_sum(n INT) RETURNS INT LANGUAGE plpgsql AS $$ DECLARE s INT := 0; i INT := 1; BEGIN WHILE i <= n LOOP s := s + i; i := i + 1; END LOOP; RETURN s; END; $$"))
    steps.append(("select f_sum", "SELECT f_sum(100), f_sum(0)", None))
    steps.append(("fn f_sign",
                  "CREATE FUNCTION f_sign(n INT) RETURNS TEXT LANGUAGE spid3r AS $$ if n < 0 { return 'neg'; } else { if n = 0 { return 'zero'; } else { return 'pos'; } } return 'none'; $$",
                  "CREATE FUNCTION f_sign(n INT) RETURNS TEXT LANGUAGE plpgsql AS $$ BEGIN IF n < 0 THEN RETURN 'neg'; ELSIF n = 0 THEN RETURN 'zero'; ELSE RETURN 'pos'; END IF; END; $$"))
    steps.append(("select f_sign", "SELECT f_sign(-5), f_sign(0), f_sign(7)", None))
    steps.append(("proc p_add_item",
                  "CREATE PROCEDURE p_add_item(k INT, nm TEXT, q INT) LANGUAGE spid3r AS $$ insert into items (id, name, qty) values (k, nm, q); $$",
                  "CREATE PROCEDURE p_add_item(k INT, nm TEXT, q INT) LANGUAGE plpgsql AS $$ BEGIN INSERT INTO items(id, name, qty) VALUES (k, nm, q); END; $$"))
    steps.append(("call p_add_item", "CALL p_add_item(1, 'pen', 5)", None))
    steps.append(("select items", "SELECT id, name, qty FROM items ORDER BY id", None))
    steps.append(("proc p_checked",
                  "CREATE PROCEDURE p_checked(k INT) LANGUAGE spid3r AS $$ if k < 0 { raise exception 'negative id not allowed'; } raise notice 'inserting'; insert into items (id, name, qty) values (k, 'ok', 0); $$",
                  "CREATE PROCEDURE p_checked(k INT) LANGUAGE plpgsql AS $$ BEGIN IF k < 0 THEN RAISE EXCEPTION 'negative id not allowed'; END IF; RAISE NOTICE 'inserting'; INSERT INTO items(id, name, qty) VALUES (k, 'ok', 0); END; $$"))
    steps.append(("call p_checked bad", "CALL p_checked(-1)", None))
    steps.append(("call p_checked ok", "CALL p_checked(50)", None))
    steps.append(("select items 2", "SELECT id, name, qty FROM items ORDER BY id", None))
    steps.append(("call function", "CALL f_add(1, 2)", None))
    steps.append(("select procedure", "SELECT p_add_item(1, 'x', 2)", None))
    steps.append(("call missing", "CALL p_nope()", None))
    steps.append(("drop procedure as function", "DROP FUNCTION p_add_item", None))
    steps.append(("drop function missing", "DROP FUNCTION nope", None))
    steps.append(("drop function if exists missing", "DROP FUNCTION IF EXISTS nope", None))
    steps.append(("fn duplicate",
                  "CREATE FUNCTION f_add(a INT, b INT) RETURNS INT LANGUAGE spid3r AS $$ return a + b; $$",
                  "CREATE FUNCTION f_add(a INT, b INT) RETURNS INT LANGUAGE sql AS 'SELECT a + b'"))
    steps.append(("fn replace",
                  "CREATE OR REPLACE FUNCTION f_add(a INT, b INT) RETURNS INT LANGUAGE spid3r AS $$ return a + b + 1; $$",
                  "CREATE OR REPLACE FUNCTION f_add(a INT, b INT) RETURNS INT LANGUAGE sql AS 'SELECT a + b + 1'"))
    steps.append(("select f_add replaced", "SELECT f_add(2, 3)", None))
    steps.append(("drop function", "DROP FUNCTION f_add(a INT, b INT)", None))
    return steps


SCENARIOS = {
    "views_check_option": scenario_views,
    "triggers_dml": scenario_triggers,
    "procedures_functions": scenario_procs,
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spid3r", default=None)
    ap.add_argument("--container", default=CONTAINER)
    ap.add_argument("--report", default=str(ROOT / "docs" / "benchmarks" / "results" / "sql" / "m4_t2_pg16_diff.json"))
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
            # YSBASE: run the whole scenario in one process, one JSON line per step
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
