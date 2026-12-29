#!/usr/bin/env python3
"""M4-T6 ecosystem verification: native dump/restore round-trip + logical
replication/CDC between two live YSBASE servers.

Scenarios:
  1. dump_restore: load a rich fixture (tables, ALTERs, generated column,
     constraints, indexes, view, function, trigger, MODE COLUMN table,
     partitioned table, special values) into server A -> ysbase_dump ->
     ysbase_restore into fresh server B -> ysbase_dump B -> compare canonical
     per-table SHA-256 checksums and dump text. Also restores the same dump
     with psql (postgres:16-alpine client over TLS) into fresh server C.
  2. cdc_replication: two servers; source publication; autocommit DML,
     committed and rolled-back transactions, multi-row inserts; apply with
     tools/ysbase_cdc_apply.py; verify target row-for-row equality, unpublished
     tables excluded, checkpoint resume and incremental second pass.

Usage: python tools/gates/ecosystem_gate.py [--report PATH]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
YSBASED = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")
TMPDIR = ROOT / "build" / "m4t6_tmp"
TLS_P12 = ROOT / "build" / "driver_dev.p12"
TLS_PASS = "ysbase"

sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools"))
from ysbase_pgwire import PgConn  # noqa: E402


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _find_openssl():
    found = shutil.which("openssl")
    if found:
        return found
    for cand in (r"C:\Program Files\Git\usr\bin\openssl.exe", r"C:\Program Files\Git\mingw64\bin\openssl.exe"):
        if Path(cand).is_file():
            return cand
    return None


def ensure_tls_cert() -> bool:
    if TLS_P12.is_file():
        return True
    openssl = _find_openssl()
    if not openssl:
        return False
    tmp = Path(TMPDIR) / "tls"
    tmp.mkdir(parents=True, exist_ok=True)
    key, crt = tmp / "drv.key", tmp / "drv.crt"
    subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(crt),
                    "-days", "7", "-subj", "/CN=localhost",
                    "-addext", "subjectAltName=DNS:localhost,DNS:host.docker.internal,IP:127.0.0.1"],
                   check=True, capture_output=True)
    subprocess.run([openssl, "pkcs12", "-export", "-out", str(TLS_P12), "-inkey", str(key), "-in", str(crt),
                    "-passout", f"pass:{TLS_PASS}"], check=True, capture_output=True)
    return True


class Server:
    def __init__(self, tls: bool = False):
        self.port = free_port()
        self.tls = tls
        cmd = [str(YSBASED), "serve", "--listen", f"127.0.0.1:{self.port}", "--allow-plaintext-loopback"]
        if tls:
            cmd += ["--tls-cert", str(TLS_P12), "--tls-pass", TLS_PASS]
        self.proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def __enter__(self):
        assert self.proc.stdout is not None
        t0 = time.time()
        line = ""
        while time.time() - t0 < 10:
            line = self.proc.stdout.readline().strip()
            if line.startswith("YSBASE_LISTENING"):
                return self
        err = self.proc.stderr.read() if self.proc.stderr else ""
        raise RuntimeError(f"server did not start: {line!r} {err[:300]}")

    def __exit__(self, *exc):
        try:
            self.proc.kill()
            self.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            pass

    @property
    def addr(self) -> str:
        return f"127.0.0.1:{self.port}"


def run_tool(script: str, args: list[str], timeout: int = 120):
    r = subprocess.run([sys.executable, str(ROOT / "tools" / script)] + args,
                       cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout.strip(), r.stderr.strip()


FIXTURE_SQL = [
    "CREATE TABLE cust (id INT8 PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE, active BOOL DEFAULT TRUE, note TEXT) MODE CACHE",
    "ALTER TABLE cust ADD COLUMN tier INT8 DEFAULT 1",
    "ALTER TABLE cust RENAME COLUMN note TO remarks",
    "INSERT INTO cust (id, name, email, remarks) VALUES (1, 'Alice', 'a@x', 'it''s a \\ backslash'), (2, 'Bob', NULL, NULL)",
    "INSERT INTO cust (id, name, email, remarks, active) VALUES (3, 'Cara', 'c@x', 'line1\nline2', FALSE)",
    "CREATE INDEX idx_cust_name ON cust (name)",
    "CREATE TABLE orders (oid INT8 PRIMARY KEY, cid INT8 REFERENCES cust(id), amount INT8, qty INT8 CHECK (qty > 0), total INT8 GENERATED ALWAYS AS (amount * qty) STORED) MODE CACHE",
    "INSERT INTO orders (oid, cid, amount, qty) VALUES (100, 1, 50, 2), (101, 1, 200, 3), (102, 2, 30, 4)",
    "CREATE TABLE audit (msg TEXT) MODE CACHE",
    "CREATE TABLE docs (did INT8 PRIMARY KEY, kind TEXT, payload JSONB, tags TEXT[], raw BYTEA, score FLOAT8) MODE COLUMN",
    "INSERT INTO docs (did, kind, payload, tags, raw, score) VALUES (1, 'a', '{\"k\": \"v''s\", \"n\": [1, 2]}', '{x,\"b c\"}', '\\x68656c6c6f', 1.5), (2, 'b', NULL, '{}', NULL, NULL)",
    "CREATE TABLE sales (id INT8, region TEXT) PARTITION BY RANGE (id)",
    "CREATE TABLE sales_p1 PARTITION OF sales FOR VALUES FROM (1) TO (100)",
    "CREATE TABLE sales_p2 PARTITION OF sales FOR VALUES FROM (100) TO (200)",
    "INSERT INTO sales VALUES (1, 'east'), (50, 'east'), (150, 'west')",
    "CREATE VIEW big_orders AS SELECT oid, cid, amount FROM orders WHERE amount > 100",
    "CREATE FUNCTION double_it(x INT) RETURNS INT LANGUAGE spid3r AS $$ return x * 2; $$",
    "CREATE FUNCTION audit_fn() RETURNS INT LANGUAGE spid3r AS $$ insert into audit (msg) values ('cust:' || new.name); return 1; $$",
    "CREATE TRIGGER trg_cust AFTER INSERT ON cust FOR EACH ROW EXECUTE FUNCTION audit_fn()",
    "INSERT INTO cust (id, name, email) VALUES (4, 'Dora', 'd@x')",
]

PROBE_QUERIES = [
    "SELECT id, name, email, active, remarks, tier FROM cust ORDER BY id",
    "SELECT oid, cid, amount, qty, total FROM orders ORDER BY oid",
    "SELECT did, kind, payload, tags, raw, score FROM docs ORDER BY did",
    "SELECT id, region FROM sales ORDER BY id",
    "SELECT * FROM big_orders ORDER BY oid",
    "SELECT double_it(21)",
    "SELECT msg FROM audit ORDER BY msg",
]


def scenario_dump_restore() -> dict:
    res: dict = {"ok": False}
    TMPDIR.mkdir(parents=True, exist_ok=True)
    dump1 = TMPDIR / "dump1.sql"
    dump2 = TMPDIR / "dump2.sql"
    dump3 = TMPDIR / "dump3.sql"
    m1p, m2p, m3p = TMPDIR / "m1.json", TMPDIR / "m2.json", TMPDIR / "m3.json"

    probes_a = []
    with Server() as a:
        conn = PgConn("127.0.0.1", a.port)
        try:
            for sql in FIXTURE_SQL:
                conn.query(sql)
            for q in PROBE_QUERIES:
                probes_a.append(conn.query_rows(q))
        finally:
            conn.close()
        rc, out, err = run_tool("ysbase_dump.py", ["--port", str(a.port), "--out", str(dump1), "--manifest", str(m1p)])
        if rc != 0 or "DUMP_OK" not in out:
            res["error"] = f"dump A failed: {out} {err}"
            return res
        res["dump_a"] = out
        res["dump1_sha256"] = hashlib.sha256(dump1.read_bytes()).hexdigest()

    with Server() as b:
        rc, out, err = run_tool("ysbase_restore.py", ["--port", str(b.port), "--file", str(dump1)])
        if rc != 0 or "RESTORE_OK" not in out:
            res["error"] = f"restore B failed: {out} {err}"
            return res
        res["restore_b"] = out
        conn = PgConn("127.0.0.1", b.port)
        try:
            probes_b = [conn.query_rows(q) for q in PROBE_QUERIES]
        finally:
            conn.close()
        rc, out, err = run_tool("ysbase_dump.py", ["--port", str(b.port), "--out", str(dump2), "--manifest", str(m2p)])
        if rc != 0 or "DUMP_OK" not in out:
            res["error"] = f"dump B failed: {out} {err}"
            return res
        # trigger restored? insert a row on B and verify the trigger fires
        conn = PgConn("127.0.0.1", b.port)
        try:
            conn.query("INSERT INTO cust (id, name, email) VALUES (99, 'Zed', 'z@x')")
            trig_rows = conn.query_rows("SELECT msg FROM audit WHERE msg = 'cust:Zed'")
        finally:
            conn.close()

    m1 = json.loads(m1p.read_text(encoding="utf-8"))
    m2 = json.loads(m2p.read_text(encoding="utf-8"))
    # B has one extra cust row (trigger test) -> compare original tables only
    checks = {}
    for t, info in m1["tables"].items():
        checks[t] = {"rows": info["rows"], "checksum_equal": m2["tables"].get(t, {}).get("checksum") == info["checksum"]}
    # compare dump text ignoring header comments
    def norm(path: Path) -> list[str]:
        return [l for l in path.read_text(encoding="utf-8").splitlines() if not l.startswith("--")]

    dump_text_equal = norm(dump1) == norm(dump2)
    probes_equal = probes_a == probes_b
    res["tables"] = checks
    res["all_checksums_equal"] = all(v["checksum_equal"] for v in checks.values())
    res["dump_text_equal_after_restore"] = dump_text_equal
    res["probe_queries_equal"] = probes_equal
    res["trigger_restored"] = trig_rows == [["cust:Zed"]]

    # ---- restore the same dump with psql (postgres:16-alpine client over TLS)
    psql_ok = False
    psql_detail = "skipped (TLS cert unavailable)"
    if ensure_tls_cert():
        with Server(tls=True) as c:
            rel_dump = dump1.relative_to(ROOT).as_posix()
            r = subprocess.run(
                ["docker", "run", "--rm", "--add-host=host.docker.internal:host-gateway",
                 "-v", f"{ROOT}:/ysbase:ro", "postgres:16-alpine", "psql",
                 f"host=host.docker.internal port={c.port} user=ysbase dbname=ysbase sslmode=require",
                 "-v", "ON_ERROR_STOP=1", "-q", "-f", f"/ysbase/{rel_dump}"],
                capture_output=True, text=True, timeout=120,
            )
            if r.returncode == 0 and "ERROR" not in (r.stderr or ""):
                rc3, out3, err3 = run_tool("ysbase_dump.py", ["--port", str(c.port), "--out", str(dump3), "--manifest", str(m3p)])
                if rc3 == 0:
                    m3 = json.loads(m3p.read_text(encoding="utf-8"))
                    psql_ok = all(m3["tables"].get(t, {}).get("checksum") == info["checksum"] for t, info in m1["tables"].items())
                    psql_detail = "psql restored dump; checksums equal" if psql_ok else "psql restored but checksums differ"
                else:
                    psql_detail = f"dump after psql failed: {out3} {err3}"
            else:
                psql_detail = f"psql restore failed rc={r.returncode}: {(r.stderr or r.stdout)[-400:]}"
    res["psql_restore_checksums_equal"] = psql_ok
    res["psql_restore_detail"] = psql_detail
    res["ok"] = bool(res["all_checksums_equal"] and probes_equal and dump_text_equal and res["trigger_restored"])
    return res


CDC_SCHEMA = [
    "CREATE TABLE accounts (id INT8 PRIMARY KEY, name TEXT NOT NULL, bal INT8) MODE CACHE",
    "CREATE TABLE ledger (lid INT8 PRIMARY KEY, acct INT8, delta INT8) MODE CACHE",
    "CREATE TABLE secrets (sid INT8 PRIMARY KEY, v TEXT) MODE CACHE",
]


def scenario_cdc() -> dict:
    res: dict = {"ok": False}
    TMPDIR.mkdir(parents=True, exist_ok=True)
    ckpt = TMPDIR / "cdc_checkpoint.json"
    if ckpt.exists():
        ckpt.unlink()
    with Server() as src, Server() as tgt:
        sconn = PgConn("127.0.0.1", src.port)
        tconn = PgConn("127.0.0.1", tgt.port)
        try:
            for sql in CDC_SCHEMA:
                sconn.query(sql)
                tconn.query(sql)
            sconn.query("CREATE PUBLICATION pub_main FOR TABLE accounts, ledger")
            # phase 1: autocommit + transactional DML on source
            sconn.query("INSERT INTO accounts VALUES (1, 'a', 100), (2, 'b', 200)")
            sconn.query("INSERT INTO ledger VALUES (1, 1, 100), (2, 2, 200)")
            sconn.query("INSERT INTO secrets VALUES (1, 'hidden')")
            sconn.query("UPDATE accounts SET bal = 150 WHERE id = 1")
            sconn.query("DELETE FROM accounts WHERE id = 2")
            sconn.query("BEGIN")
            sconn.query("INSERT INTO accounts VALUES (10, 'tx', 10)")
            sconn.query("UPDATE accounts SET name = 'tx2' WHERE id = 10")
            sconn.query("INSERT INTO ledger VALUES (10, 10, 10)")
            sconn.query("COMMIT")
            sconn.query("BEGIN")
            sconn.query("INSERT INTO accounts VALUES (11, 'rolled-back', 11)")
            sconn.query("UPDATE accounts SET bal = 999 WHERE id = 1")
            sconn.query("DELETE FROM ledger WHERE lid = 1")
            sconn.query("ROLLBACK")
            sconn.query("INSERT INTO accounts VALUES (20, 'm1', 20), (21, 'm2', 21)")
            cdc_rows = sconn.query_rows("SELECT COUNT(*), MAX(lsn) FROM ys_cdc_changes('pub_main', 0)")
            res["source_changes_phase1"] = int(cdc_rows[0][0])
            res["source_max_lsn_phase1"] = int(cdc_rows[0][1])

            rc, out, err = run_tool("ysbase_cdc_apply.py", [
                "--source", src.addr, "--target", tgt.addr, "--publication", "pub_main", "--checkpoint", str(ckpt)])
            if rc != 0 or "CDC_APPLY_OK" not in out:
                res["error"] = f"cdc apply phase1 failed: {out} {err}"
                return res
            res["apply_phase1"] = out
            ck1 = json.loads(ckpt.read_text(encoding="utf-8"))["last_lsn"]
            res["checkpoint_lsn_phase1"] = ck1

            def snapshot(conn, tables):
                out_snap = {}
                for t, order in tables:
                    out_snap[t] = conn.query_rows(f"SELECT * FROM {t} ORDER BY {order}")
                return out_snap

            tables = [("accounts", "id"), ("ledger", "lid")]
            snap_s = snapshot(sconn, tables)
            snap_t = snapshot(tconn, tables)
            res["phase1_rows_equal"] = snap_s == snap_t
            res["phase1_accounts_rows"] = len(snap_s["accounts"])
            res["phase1_ledger_rows"] = len(snap_s["ledger"])
            res["unpublished_not_replicated"] = tconn.query_rows("SELECT COUNT(*) FROM secrets")[0][0] == "0"
            res["rolled_back_absent"] = all(r[0] != "11" for r in snap_t["accounts"])

            # phase 2: no new changes -> idempotent resume from checkpoint
            rc, out, err = run_tool("ysbase_cdc_apply.py", [
                "--source", src.addr, "--target", tgt.addr, "--publication", "pub_main", "--checkpoint", str(ckpt)])
            res["apply_phase2"] = out
            res["phase2_no_changes"] = "changes=0" in out

            # phase 3: incremental changes
            sconn.query("INSERT INTO accounts VALUES (30, 'inc', 30)")
            sconn.query("UPDATE ledger SET delta = 155 WHERE lid = 1")
            sconn.query("DELETE FROM accounts WHERE id = 20")
            rc, out, err = run_tool("ysbase_cdc_apply.py", [
                "--source", src.addr, "--target", tgt.addr, "--publication", "pub_main", "--checkpoint", str(ckpt)])
            res["apply_phase3"] = out
            res["phase3_incremental"] = "changes=3" in out
            snap_s2 = snapshot(sconn, tables)
            snap_t2 = snapshot(tconn, tables)
            res["phase3_rows_equal"] = snap_s2 == snap_t2
            res["checkpoint_lsn_final"] = json.loads(ckpt.read_text(encoding="utf-8"))["last_lsn"]
        finally:
            sconn.close()
            tconn.close()
    res["ok"] = bool(res.get("phase1_rows_equal") and res.get("unpublished_not_replicated") and res.get("rolled_back_absent")
                     and res.get("phase2_no_changes") and res.get("phase3_incremental") and res.get("phase3_rows_equal"))
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", default=str(ROOT / "docs" / "benchmarks" / "results" / "sql" / "m4_t6_ecosystem.json"))
    args = ap.parse_args()
    if not YSBASED.is_file():
        print(f"ERROR: missing {YSBASED}")
        return 1
    dr = scenario_dump_restore()
    print(f"dump_restore: ok={dr['ok']} tables={len(dr.get('tables', {}))} checksums_equal={dr.get('all_checksums_equal')} "
          f"dump_text_equal={dr.get('dump_text_equal_after_restore')} probes_equal={dr.get('probe_queries_equal')} "
          f"trigger={dr.get('trigger_restored')} psql_restore={dr.get('psql_restore_checksums_equal')} ({dr.get('psql_restore_detail')})")
    if not dr["ok"]:
        print("  detail:", json.dumps(dr, ensure_ascii=False)[:1200])
    cd = scenario_cdc()
    print(f"cdc_replication: ok={cd['ok']} phase1_rows_equal={cd.get('phase1_rows_equal')} "
          f"accounts={cd.get('phase1_accounts_rows')} ledger={cd.get('phase1_ledger_rows')} "
          f"unpublished_excluded={cd.get('unpublished_not_replicated')} rollback_excluded={cd.get('rolled_back_absent')} "
          f"resume_no_changes={cd.get('phase2_no_changes')} incremental={cd.get('phase3_incremental')} "
          f"final_equal={cd.get('phase3_rows_equal')} lsn={cd.get('checkpoint_lsn_final')}")
    if not cd["ok"]:
        print("  detail:", json.dumps(cd, ensure_ascii=False)[:1200])
    report = {"dump_restore": dr, "cdc_replication": cd}
    rp = Path(args.report)
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"REPORT {rp}")
    ok = dr["ok"] and cd["ok"]
    print("M4_T6_ECOSYSTEM_OK" if ok else "M4_T6_ECOSYSTEM_FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
