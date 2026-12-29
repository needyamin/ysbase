#!/usr/bin/env python3
"""End-to-end test for `ysbased serve --data-dir <DIR>` SQL WAL durability & recovery.

Verifies:
  1. STRICT / default durable DDL & DML persist across hard process kill + restart.
  2. Extended query parameterized INSERT/UPDATE persist with literal substitution.
  3. CACHE (UNLOGGED) tables are NOT persisted across restart.
  4. Torn EOF garbage bytes appended to `<data_dir>/sql.wal` are safely truncated
     via CRC32C check while preserving 100% of prior committed rows.
"""
from __future__ import annotations

import os
import shutil
import socket
import struct
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
YSBASED = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")


def _recv_exact(s: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        c = s.recv(n - len(buf))
        if not c:
            raise EOFError("closed")
        buf.extend(c)
    return bytes(buf)


def pg_connect(addr: str) -> socket.socket:
    host, port_s = addr.rsplit(":", 1)
    s = socket.create_connection((host, int(port_s)), timeout=10)
    s.settimeout(10)
    body = struct.pack("!I", 196608) + b"user\0ysbase\0database\0ysbase\0\0"
    s.sendall(struct.pack("!I", len(body) + 4) + body)
    while True:
        hdr = _recv_exact(s, 5)
        mlen = struct.unpack("!I", hdr[1:5])[0]
        if mlen > 4:
            _recv_exact(s, mlen - 4)
        if hdr[0:1] == b"Z":
            return s


def pg_query(s: socket.socket, sql: str) -> tuple[list[list[str | None]], str | None]:
    p = sql.encode("utf-8") + b"\0"
    s.sendall(b"Q" + struct.pack("!I", len(p) + 4) + p)
    rows: list[list[str | None]] = []
    err_code: str | None = None
    while True:
        hdr = _recv_exact(s, 5)
        tag = hdr[0:1]
        mlen = struct.unpack("!I", hdr[1:5])[0]
        body = _recv_exact(s, mlen - 4) if mlen > 4 else b""
        if tag == b"D":
            ncols = struct.unpack_from("!H", body, 0)[0]
            off = 2
            row: list[str | None] = []
            for _ in range(ncols):
                flen = struct.unpack_from("!i", body, off)[0]
                off += 4
                if flen < 0:
                    row.append(None)
                else:
                    row.append(body[off:off + flen].decode("utf-8"))
                    off += flen
            rows.append(row)
        elif tag == b"E":
            for part in body.split(b"\0"):
                if part.startswith(b"C"):
                    err_code = part[1:].decode("ascii", errors="replace")
        elif tag == b"Z":
            return rows, err_code


def pg_exec_params(s: socket.socket, sql: str, params: list[str]) -> None:
    def msg(t: bytes, b: bytes) -> None:
        s.sendall(t + struct.pack("!I", len(b) + 4) + b)
    msg(b"P", b"\0" + sql.encode("utf-8") + b"\0" + struct.pack("!H", 0))
    bind = b"\0\0" + struct.pack("!HH", 0, len(params))
    for prm in params:
        pb = prm.encode("utf-8")
        bind += struct.pack("!i", len(pb)) + pb
    bind += struct.pack("!H", 0)
    msg(b"B", bind)
    msg(b"E", b"\0" + struct.pack("!I", 0))
    msg(b"S", b"")
    while True:
        hdr = _recv_exact(s, 5)
        mlen = struct.unpack("!I", hdr[1:5])[0]
        body = _recv_exact(s, mlen - 4) if mlen > 4 else b""
        if hdr[0:1] == b"E":
            raise RuntimeError(f"extended query error: {body!r}")
        if hdr[0:1] == b"Z":
            return


def start_server(data_dir: Path) -> tuple[subprocess.Popen, str]:
    proc = subprocess.Popen(
        [str(YSBASED), "serve", "--listen", "127.0.0.1:0", "--data-dir", str(data_dir)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    assert proc.stdout is not None
    t0 = time.monotonic()
    while time.monotonic() - t0 < 10:
        line = proc.stdout.readline().strip()
        if line.startswith("YSBASE_LISTENING "):
            return proc, line.split(" ", 1)[1]
    err = proc.stderr.read() if proc.stderr else ""
    proc.kill()
    raise RuntimeError(f"ysbased failed to start: {err}")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="ysbase_persist_"))
    try:
        # Run 1: write STRICT + parameterized + CACHE tables
        p1, addr1 = start_server(tmp)
        try:
            s = pg_connect(addr1)
            _, e = pg_query(s, "CREATE TABLE orders (id INT8 PRIMARY KEY, customer TEXT, total INT8) MODE STRICT")
            assert e is None, f"create orders failed: {e}"
            _, e = pg_query(s, "INSERT INTO orders (id, customer, total) VALUES (1, 'Alice', 100)")
            assert e is None
            pg_exec_params(s, "INSERT INTO orders (id, customer, total) VALUES ($1, $2, $3)", ["2", "Bob O'Neil", "250"])
            _, e = pg_query(s, "UPDATE orders SET total = 150 WHERE id = 1")
            assert e is None
            _, e = pg_query(s, "CREATE TABLE ephemeral_cache (k INT8 PRIMARY KEY, v TEXT) MODE CACHE")
            assert e is None
            _, e = pg_query(s, "INSERT INTO ephemeral_cache (k, v) VALUES (99, 'gone')")
            assert e is None
            s.close()
        finally:
            p1.kill()
            p1.wait(timeout=5)

        wal_file = tmp / "sql.wal"
        assert wal_file.is_file() and wal_file.stat().st_size > 0, "sql.wal was not created"

        # Inject 17 bytes of torn EOF garbage into sql.wal
        with open(wal_file, "ab") as f:
            f.write(b"TORN_TAIL_GARBAGE")

        # Run 2: restart and verify STRICT rows survived, torn tail truncated, CACHE table gone
        p2, addr2 = start_server(tmp)
        try:
            s2 = pg_connect(addr2)
            rows, e = pg_query(s2, "SELECT id, customer, total FROM orders ORDER BY id")
            assert e is None, f"select orders failed after restart: {e}"
            assert rows == [["1", "Alice", "150"], ["2", "Bob O'Neil", "250"]], f"unexpected rows: {rows}"

            _, e_cache = pg_query(s2, "SELECT k, v FROM ephemeral_cache")
            assert e_cache is not None, "CACHE table unexpectedly survived restart!"

            # Confirm further durable writes work cleanly after torn-tail truncation
            _, e = pg_query(s2, "INSERT INTO orders (id, customer, total) VALUES (3, 'Carol', 400)")
            assert e is None
            s2.close()
        finally:
            p2.kill()
            p2.wait(timeout=5)

        # Run 3: verify post-recovery write also persisted
        p3, addr3 = start_server(tmp)
        try:
            s3 = pg_connect(addr3)
            rows3, e = pg_query(s3, "SELECT id, customer, total FROM orders ORDER BY id")
            assert e is None
            assert rows3 == [["1", "Alice", "150"], ["2", "Bob O'Neil", "250"], ["3", "Carol", "400"]], rows3
            s3.close()
        finally:
            p3.kill()
            p3.wait(timeout=5)

        print("SERVE_PERSISTENCE_OK (STRICT+params persisted, CACHE skipped, torn tail recovered)")
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
