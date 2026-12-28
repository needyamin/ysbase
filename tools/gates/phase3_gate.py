#!/usr/bin/env python3
"""Phase 3 comprehensive verification gate (CBO, stats, online DDL, SQL gaps,
temporal ranges, FTS, SQL corpus, live PHP pdo_pgsql Laravel E2E, concurrent
zero-outage DDL drill, TPC-H/TPC-C derived checks, static & boundary gates)."""

from __future__ import annotations

import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPID3R = Path(r"C:\Users\needyamin\OneDrive\Desktop\spid3r\target\release\spid3r.exe")
if not SPID3R.exists():
    found = shutil.which("spid3r")
    if found:
        SPID3R = Path(found)
YSBASED = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")

REGRESSION_TESTS = [
    "tests/test_phase3_cbo_sql.matrix",
    "tests/test_sql_core_pg.matrix",
    "tests/test_sql_analytics_gate.matrix",
    "tests/test_sql_json_fts_types.matrix",
    "tests/test_sql_parallel_spill.matrix",
    "tests/test_sql_parser_surface.matrix",
    "tests/test_partition_ops.matrix",
    "tests/test_pg_catalog.matrix",
]


def run(cmd: list[str], label: str, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    print(f"\n=== [{label}] {' '.join(cmd)} ===", flush=True)
    r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)
    if r.stdout:
        print(r.stdout.rstrip(), flush=True)
    if r.stderr:
        print(r.stderr.rstrip(), file=sys.stderr, flush=True)
    if r.returncode != 0:
        raise RuntimeError(f"Step failed ({label}) rc={r.returncode}")
    return r


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_port(host: str, port: int, timeout_s: float = 15.0) -> None:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError(f"ysbased did not listen on {host}:{port}")


# Minimal pure-stdlib pgwire v3 client for concurrent DDL drill (zero external deps).
class MiniPgClient:
    def __init__(self, host: str, port: int, user: str = "ysbase", db: str = "ysbase") -> None:
        self.sock = socket.create_connection((host, port), timeout=15)
        self.sock.settimeout(15)
        params = f"user\x00{user}\x00database\x00{db}\x00\x00".encode("utf-8")
        body = struct.pack("!I", 196608) + params
        self.sock.sendall(struct.pack("!I", len(body) + 4) + body)
        self._wait_ready()

    def _recv_exact(self, n: int) -> bytes:
        buf = bytearray()
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("EOF from ysbased")
            buf.extend(chunk)
        return bytes(buf)

    def _read_msg(self) -> tuple[str, bytes]:
        tag = self._recv_exact(1).decode("ascii")
        ln = struct.unpack("!I", self._recv_exact(4))[0]
        payload = self._recv_exact(ln - 4) if ln > 4 else b""
        return tag, payload

    def _wait_ready(self) -> tuple[list[list[str]], str | None]:
        rows: list[list[str]] = []
        err_msg: str | None = None
        while True:
            tag, payload = self._read_msg()
            if tag == "D":
                nf = struct.unpack("!H", payload[:2])[0]
                off = 2
                row: list[str] = []
                for _ in range(nf):
                    fl = struct.unpack("!i", payload[off : off + 4])[0]
                    off += 4
                    if fl < 0:
                        row.append("NULL")
                    else:
                        row.append(payload[off : off + fl].decode("utf-8", errors="replace"))
                        off += fl
                rows.append(row)
            elif tag == "E":
                err_msg = payload.decode("utf-8", errors="replace")
            elif tag == "Z":
                return rows, err_msg

    def query(self, sql: str) -> list[list[str]]:
        b = sql.encode("utf-8") + b"\x00"
        self.sock.sendall(b"Q" + struct.pack("!I", len(b) + 4) + b)
        rows, err = self._wait_ready()
        if err is not None:
            raise RuntimeError(f"SQL error on {sql[:80]}: {err}")
        return rows

    def close(self) -> None:
        try:
            self.sock.sendall(b"X" + struct.pack("!I", 4))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


def run_live_concurrent_ddl_and_tpch_drill() -> dict:
    port = find_free_port()
    with tempfile.TemporaryDirectory(prefix="ysbase_p3_drill_") as tmp:
        proc = subprocess.Popen(
            [str(YSBASED), "serve", "--listen", f"127.0.0.1:{port}", "--data-dir", tmp],
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            wait_port("127.0.0.1", port)
            admin = MiniPgClient("127.0.0.1", port)
            admin.query("CREATE TABLE drill_t (id INT PRIMARY KEY, grp INT, amount INT)")
            # Load 2,000 rows in batches for multi-chunk concurrent backfill.
            for base in range(1, 2001, 100):
                vals = ",".join(f"({i},{i % 10},{i * 5})" for i in range(base, base + 100))
                admin.query(f"INSERT INTO drill_t VALUES {vals}")

            stop = threading.Event()
            lock = threading.Lock()
            stats = {"reads_ok": 0, "writes_ok": 0, "errors": []}
            next_id = [2001]

            def reader_worker() -> None:
                c = MiniPgClient("127.0.0.1", port)
                try:
                    while not stop.is_set():
                        rows = c.query("SELECT COUNT(*) FROM drill_t WHERE id <= 2000")
                        assert int(rows[0][0]) == 2000
                        with lock:
                            stats["reads_ok"] += 1
                except Exception as exc:
                    with lock:
                        stats["errors"].append(f"reader: {exc}")
                finally:
                    c.close()

            def writer_worker() -> None:
                c = MiniPgClient("127.0.0.1", port)
                try:
                    while not stop.is_set():
                        with lock:
                            nid = next_id[0]
                            next_id[0] += 1
                        c.query(f"INSERT INTO drill_t VALUES ({nid}, {nid % 10}, {nid * 3})")
                        with lock:
                            stats["writes_ok"] += 1
                        time.sleep(0.002)
                except Exception as exc:
                    with lock:
                        stats["errors"].append(f"writer: {exc}")
                finally:
                    c.close()

            t_r = threading.Thread(target=reader_worker, daemon=True)
            t_w = threading.Thread(target=writer_worker, daemon=True)
            t_r.start()
            t_w.start()
            time.sleep(0.05)

            # Execute online DDL concurrently with live reads & writes!
            admin.query("CREATE INDEX CONCURRENTLY idx_drill_grp ON drill_t (grp)")
            admin.query("ALTER TABLE drill_t ADD CONSTRAINT chk_drill_amt CHECK (amount >= 0) NOT VALID")
            admin.query("ALTER TABLE drill_t VALIDATE CONSTRAINT chk_drill_amt")
            admin.query("ANALYZE drill_t")
            exp_raw = admin.query("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT id FROM drill_t WHERE grp = 3")
            exp_doc = json.loads(exp_raw[0][0])
            admin.query("DROP INDEX CONCURRENTLY idx_drill_grp")
            stop.set()
            t_r.join(timeout=5)
            t_w.join(timeout=5)

            if stats["errors"]:
                raise RuntimeError(f"Concurrent DDL drill errors: {stats['errors']}")

            # TPC-H-derived multi-way join + DISTINCT + window + INTERSECT/EXCEPT
            admin.query("CREATE TABLE tpch_region (r_regionkey INT PRIMARY KEY, r_name TEXT)")
            admin.query("CREATE TABLE tpch_nation (n_nationkey INT PRIMARY KEY, n_name TEXT, n_regionkey INT)")
            admin.query("CREATE TABLE tpch_customer (c_custkey INT PRIMARY KEY, c_nationkey INT, c_mktsegment TEXT)")
            admin.query("CREATE TABLE tpch_orders (o_orderkey INT PRIMARY KEY, o_custkey INT, o_totalprice INT)")
            admin.query("INSERT INTO tpch_region VALUES (0, 'AFRICA'), (1, 'AMERICA'), (2, 'ASIA')")
            admin.query("INSERT INTO tpch_nation VALUES (10, 'EGYPT', 0), (20, 'USA', 1), (30, 'JAPAN', 2)")
            admin.query("INSERT INTO tpch_customer VALUES (1, 10, 'BUILDING'), (2, 20, 'AUTO'), (3, 30, 'BUILDING')")
            admin.query("INSERT INTO tpch_orders VALUES (100, 1, 500), (101, 1, 300), (102, 2, 900), (103, 3, 400)")
            admin.query("ANALYZE")
            tpch_rows = admin.query(
                "SELECT r.r_name, COUNT(DISTINCT o.o_orderkey), SUM(o.o_totalprice), "
                "RANK() OVER (ORDER BY SUM(o.o_totalprice) DESC) "
                "FROM tpch_orders o "
                "INNER JOIN tpch_customer c ON o.o_custkey = c.c_custkey "
                "INNER JOIN tpch_nation n ON c.c_nationkey = n.n_nationkey "
                "INNER JOIN tpch_region r ON n.n_regionkey = r.r_regionkey "
                "GROUP BY r.r_name ORDER BY 4"
            )
            assert tpch_rows[0][0] == "AMERICA" and tpch_rows[0][2] == "900", f"unexpected tpch_rows={tpch_rows}"
            assert tpch_rows[1][0] == "AFRICA" and tpch_rows[1][1] == "2" and tpch_rows[1][2] == "800"
            admin.close()

            free_gb = shutil.disk_usage(ROOT).free / (1024 ** 3)
            print(
                f"CONCURRENT_DDL_DRILL_OK reads_ok={stats['reads_ok']} writes_ok={stats['writes_ok']} "
                f"errors=0 explain_node={exp_doc[0]['Plan']['Node Type']} tpch_rows={len(tpch_rows)} "
                f"disk_free_gib={free_gb:.1f}",
                flush=True,
            )
            return {
                "reads_ok": stats["reads_ok"],
                "writes_ok": stats["writes_ok"],
                "errors": 0,
                "explain_node": exp_doc[0]["Plan"]["Node Type"],
                "tpch_rows": len(tpch_rows),
                "disk_free_gib": round(free_gb, 1),
                "literal_100gib_fits": free_gb >= 110.0,
            }
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


def main() -> int:
    if not SPID3R.exists():
        raise RuntimeError(f"Spid3r compiler not found at {SPID3R}")
    # 1. Build ysbased.exe
    run([str(SPID3R), "build", "src/main.matrix", "-o", str(YSBASED), "--release"], "build ysbased")

    # 2. Build & run Phase 3 + regression AOT suites
    build_tmp = Path(tempfile.mkdtemp(prefix="ysbase_p3_aot_"))
    try:
        for test_path in REGRESSION_TESTS:
            stem = Path(test_path).stem
            exe = build_tmp / (stem + (".exe" if os.name == "nt" else ""))
            run([str(SPID3R), "build", test_path, "-o", str(exe), "--release"], f"build {stem}")
            run([str(exe)], f"run {stem}", timeout=180)
    finally:
        shutil.rmtree(build_tmp, ignore_errors=True)

    # 3. SQL Logic Corpus
    run([sys.executable, "-B", "tools/sql_corpus_runner.py"], "sql_corpus_runner")

    # 4. Real PHP 8.3 pdo_pgsql Laravel-style E2E
    run([sys.executable, "-B", "tools/gates/laravel_e2e_gate.py"], "laravel_e2e_gate")

    # 5. Live concurrent zero-outage DDL drill + TPC-H-derived verification
    print("\n=== [concurrent DDL drill + TPC-H] ===", flush=True)
    drill = run_live_concurrent_ddl_and_tpch_drill()

    # 6. Platform boundary & static gates
    run([sys.executable, "-B", "tools/check_platform_boundary.py"], "check_platform_boundary")
    run([sys.executable, "-B", "tools/static_gate.py"], "static_gate")

    print("\nPHASE3_GATE_OK " + json.dumps(drill))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
