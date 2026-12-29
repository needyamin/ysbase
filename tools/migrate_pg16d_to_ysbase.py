#!/usr/bin/env python3
"""Cutover & rollback migration tool: SQLite-backed pg16d -> YSBASE (Phase 8, p8-t8).

Features:
  - Reads SQLite database schema & rows (pg16d storage format)
  - Emits deterministic YSBASE CREATE TABLE + INSERT statements
  - Loads into live `ysbased` over pgwire v3
  - Verifies exact row counts & canonical SHA-256 checksum per table
  - Writes a rollback manifest JSON recording source DB path, SHA-256, and row counts
  - Supports `--self-test` spinning up a temp SQLite pg16d DB + live `build/ysbased.exe`
"""

from __future__ import annotations

import os
import argparse
import hashlib
import json
import shutil
import socket
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
YSBASED = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")


def sqlite_type_to_ysbase(stype: str) -> str:
    u = (stype or "TEXT").upper()
    if "INT" in u:
        return "INT8"
    if "REAL" in u or "FLOA" in u or "DOUB" in u:
        return "FLOAT8"
    if "BOOL" in u:
        return "BOOL"
    if "BLOB" in u:
        return "BYTEA"
    return "TEXT"


def sql_lit(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        return str(v)
    s = str(v).replace("'", "''")
    return f"'{s}'"


def canonical_table_checksum(rows: list[tuple]) -> str:
    h = hashlib.sha256()
    for r in sorted(rows, key=lambda x: json.dumps(list(x), sort_keys=True, default=str)):
        h.update(json.dumps(list(r), sort_keys=True, default=str).encode("utf-8"))
        h.update(b"\n")
    return h.hexdigest()


def pg_startup(user: str = "ysbase") -> bytes:
    params = f"user\0{user}\0database\0ysbase\0\0".encode()
    body = struct.pack("!I", 196608) + params
    return struct.pack("!I", len(body) + 4) + body


def pg_query(sql: str) -> bytes:
    p = sql.encode("utf-8") + b"\0"
    return b"Q" + struct.pack("!I", len(p) + 4) + p


def read_exact(sock: socket.socket, n: int) -> bytes:
    b = bytearray()
    while len(b) < n:
        c = sock.recv(n - len(b))
        if not c:
            raise EOFError("socket closed")
        b.extend(c)
    return bytes(b)


def pg_exec(sock: socket.socket, sql: str) -> list[list[str | None]]:
    sock.sendall(pg_query(sql))
    rows: list[list[str | None]] = []
    err_msg = ""
    while True:
        tag = read_exact(sock, 1)
        mlen = struct.unpack("!I", read_exact(sock, 4))[0]
        payload = read_exact(sock, mlen - 4)
        if tag == b"D":
            ncols = struct.unpack("!H", payload[:2])[0]
            pos = 2
            row: list[str | None] = []
            for _ in range(ncols):
                flen = struct.unpack("!i", payload[pos:pos + 4])[0]
                pos += 4
                if flen < 0:
                    row.append(None)
                else:
                    row.append(payload[pos:pos + flen].decode("utf-8"))
                    pos += flen
            rows.append(row)
        elif tag == b"E":
            err_msg = payload.decode("utf-8", errors="replace")
        elif tag == b"Z":
            if err_msg:
                raise RuntimeError(f"pgwire error on '{sql}': {err_msg}")
            return rows


def migrate_sqlite_to_ysbase(sqlite_path: Path, db_addr: str, manifest_path: Path) -> dict:
    src_sha = hashlib.sha256(sqlite_path.read_bytes()).hexdigest()
    con = sqlite3.connect(str(sqlite_path))
    cur = con.cursor()
    tables = [
        r[0] for r in cur.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        ).fetchall()
    ]

    host, port_s = db_addr.rsplit(":", 1)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(10.0)
    sock.connect((host, int(port_s)))
    sock.sendall(pg_startup("ysbase"))
    while True:
        t = read_exact(sock, 1)
        l = struct.unpack("!I", read_exact(sock, 4))[0]
        _p = read_exact(sock, l - 4)
        if t == b"Z":
            break

    report = {
        "source_sqlite": str(sqlite_path),
        "source_sha256": src_sha,
        "target_ysbase": db_addr,
        "rollback_service": "pg16d.service",
        "tables": {},
    }
    try:
        for tname in tables:
            cols_info = cur.execute(f"PRAGMA table_info({tname})").fetchall()
            col_defs = []
            col_names = []
            col_types = []
            for cid, cname, ctype, notnull, dflt, is_pk in cols_info:
                yt = sqlite_type_to_ysbase(ctype)
                col_names.append(cname)
                col_types.append(yt)
                part = f"{cname} {yt}"
                if is_pk:
                    part += " PRIMARY KEY"
                elif notnull:
                    part += " NOT NULL"
                col_defs.append(part)

            ddl = f"CREATE TABLE {tname} ({', '.join(col_defs)}) MODE STRICT"
            pg_exec(sock, ddl)

            src_rows = cur.execute(f"SELECT {', '.join(col_names)} FROM {tname}").fetchall()
            for r in src_rows:
                vals = ", ".join(sql_lit(v) for v in r)
                pg_exec(sock, f"INSERT INTO {tname} ({', '.join(col_names)}) VALUES ({vals})")

            # Verify round-trip row count & canonical checksum!
            dst_raw = pg_exec(sock, f"SELECT {', '.join(col_names)} FROM {tname}")
            dst_typed = []
            for dr in dst_raw:
                conv = []
                for val, yt in zip(dr, col_types):
                    if val is None:
                        conv.append(None)
                    elif yt == "INT8":
                        conv.append(int(val))
                    elif yt == "FLOAT8":
                        conv.append(float(val))
                    else:
                        conv.append(val)
                dst_typed.append(tuple(conv))

            src_csum = canonical_table_checksum(src_rows)
            dst_csum = canonical_table_checksum(dst_typed)
            if len(src_rows) != len(dst_typed) or src_csum != dst_csum:
                raise RuntimeError(
                    f"checksum mismatch on '{tname}': src={len(src_rows)}/{src_csum} dst={len(dst_typed)}/{dst_csum}"
                )
            report["tables"][tname] = {
                "rows": len(src_rows),
                "checksum": src_csum,
                "verified": True,
            }

        manifest_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return report
    finally:
        try:
            sock.sendall(b"X" + struct.pack("!I", 4))
            sock.close()
        except Exception:
            pass
        con.close()


def run_self_test() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ysbase_pg16d_mig_"))
    proc = None
    try:
        src_db = tmp / "pg16d.sqlite"
        con = sqlite3.connect(str(src_db))
        con.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, email TEXT NOT NULL, score INTEGER)")
        con.executemany(
            "INSERT INTO users (id, email, score) VALUES (?, ?, ?)",
            [(1, "alice@yamos.local", 100), (2, "bob@yamos.local", 250), (3, "carol@yamos.local", 400)],
        )
        con.execute("CREATE TABLE sessions (sid TEXT PRIMARY KEY, uid INTEGER NOT NULL)")
        con.executemany(
            "INSERT INTO sessions (sid, uid) VALUES (?, ?)",
            [("s1", 1), ("s2", 2)],
        )
        con.commit()
        con.close()

        proc = subprocess.Popen(
            [str(YSBASED), "serve", "--listen", "127.0.0.1:0"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        line = proc.stdout.readline().strip()
        db_addr = line.split(" ", 1)[1].strip()
        threading.Thread(target=lambda: [None for _ in proc.stdout], daemon=True).start()

        manifest = tmp / "rollback_manifest.json"
        rep = migrate_sqlite_to_ysbase(src_db, db_addr, manifest)
        assert manifest.is_file()
        assert rep["tables"]["users"]["rows"] == 3 and rep["tables"]["users"]["verified"] is True
        assert rep["tables"]["sessions"]["rows"] == 2 and rep["tables"]["sessions"]["verified"] is True
        print("PG16D_MIGRATION_SELF_TEST: PASS", json.dumps(rep["tables"]))
        return 0
    finally:
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--sqlite", type=Path)
    ap.add_argument("--ysbase", type=str, default="127.0.0.1:5432")
    ap.add_argument("--manifest", type=Path, default=Path("pg16d_rollback_manifest.json"))
    args = ap.parse_args()
    if args.self_test:
        return run_self_test()
    if not args.sqlite:
        ap.error("--sqlite <path> is required unless --self-test is passed")
    rep = migrate_sqlite_to_ysbase(args.sqlite, args.ysbase, args.manifest)
    print(json.dumps(rep, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
