#!/usr/bin/env python3
"""Python pgwire v3 compliance suite (+ psycopg test when installed)."""

from __future__ import annotations

import socket
import struct
import sys


def read_exact(sock: socket.socket, n: int) -> bytes:
    out = bytearray()
    while len(out) < n:
        chunk = sock.recv(n - len(out))
        if not chunk:
            raise EOFError("connection closed")
        out.extend(chunk)
    return bytes(out)


def read_msg(sock: socket.socket) -> tuple[bytes, bytes]:
    hdr = read_exact(sock, 5)
    tag = hdr[:1]
    length = struct.unpack(">I", hdr[1:5])[0]
    body = read_exact(sock, length - 4) if length > 4 else b""
    return tag, body


def send_msg(sock: socket.socket, tag: bytes, body: bytes) -> None:
    sock.sendall(tag + struct.pack(">I", 4 + len(body)) + body)


def startup(sock: socket.socket) -> tuple[socket.socket, int, int]:
    import ssl
    # SSLRequest -> accept 'N' (plaintext loopback) or 'S' (real TLS upgrade)
    sock.sendall(struct.pack(">II", 8, 80877103))
    reply = read_exact(sock, 1)
    assert reply in (b"N", b"S"), f"unexpected SSLRequest reply: {reply!r}"
    if reply == b"S":
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        sock = ctx.wrap_socket(sock, server_hostname="localhost")
    body = struct.pack(">I", 196608) + b"user\0ysbase\0database\0ysbase\0\0"
    sock.sendall(struct.pack(">I", 4 + len(body)) + body)
    pid, secret = 0, 0
    while True:
        tag, payload = read_msg(sock)
        if tag == b"K":
            pid, secret = struct.unpack(">II", payload)
        elif tag == b"Z":
            return sock, pid, secret


def simple_query(sock: socket.socket, sql: str) -> tuple[list[list[str | None]], str, str | None]:
    send_msg(sock, b"Q", sql.encode("utf-8") + b"\0")
    rows: list[list[str | None]] = []
    cmd_tag = ""
    err_code: str | None = None
    while True:
        tag, payload = read_msg(sock)
        if tag == b"D":
            ncols = struct.unpack(">H", payload[:2])[0]
            off = 2
            r: list[str | None] = []
            for _ in range(ncols):
                flen = struct.unpack(">i", payload[off:off + 4])[0]
                off += 4
                if flen < 0:
                    r.append(None)
                else:
                    r.append(payload[off:off + flen].decode("utf-8"))
                    off += flen
            rows.append(r)
        elif tag == b"C":
            cmd_tag = payload.rstrip(b"\0").decode("utf-8")
        elif tag == b"E":
            parts = payload.split(b"\0")
            for p in parts:
                if p.startswith(b"C"):
                    err_code = p[1:].decode("ascii")
        elif tag == b"Z":
            return rows, cmd_tag, err_code


def test_raw_pgwire(host: str, port: int) -> None:
    s = socket.create_connection((host, port), timeout=5)
    try:
        s, pid, secret = startup(s)
        assert pid > 0 and secret > 0

        # 1. DDL + multi-statement Simple Query
        _, tag, err = simple_query(
            s,
            "DROP TABLE IF EXISTS drv_py; "
            "CREATE TABLE drv_py (id INT8 PRIMARY KEY, name TEXT, score INT4) MODE CACHE; "
            "INSERT INTO drv_py (id, name, score) VALUES (1, 'Alice', 42)",
        )
        assert err is None, f"DDL failed: {err}"

        # 2. Extended Query (Parse / Bind / Describe / Execute / Sync)
        parse_body = b"\0" + b"SELECT name, score FROM drv_py WHERE id = $1\0" + struct.pack(">H", 0)
        send_msg(s, b"P", parse_body)
        bind_body = (
            b"\0\0"
            + struct.pack(">HH", 0, 1)
            + struct.pack(">i", 1) + b"1"
            + struct.pack(">H", 0)
        )
        send_msg(s, b"B", bind_body)
        send_msg(s, b"D", b"P\0")
        send_msg(s, b"E", b"\0" + struct.pack(">I", 0))
        send_msg(s, b"S", b"")
        got_row = False
        while True:
            t, p = read_msg(s)
            if t == b"D":
                assert b"Alice" in p and b"42" in p
                got_row = True
            elif t == b"E":
                raise AssertionError(f"Extended query error: {p!r}")
            elif t == b"Z":
                break
        assert got_row, "Extended query returned no row"

        # 3. COPY IN + COPY OUT
        send_msg(s, b"Q", b"COPY drv_py FROM STDIN\0")
        t, _ = read_msg(s)
        assert t == b"G", f"expected CopyInResponse G, got {t!r}"
        send_msg(s, b"d", b"2\tBob\t99\n3\tCara\t77\n")
        send_msg(s, b"c", b"")
        t1, p1 = read_msg(s)
        assert t1 == b"C" and b"COPY 2" in p1
        t2, _ = read_msg(s)
        assert t2 == b"Z"

        send_msg(s, b"Q", b"COPY drv_py TO STDOUT\0")
        assert read_msg(s)[0] == b"H"
        copied_data = b""
        while True:
            t, p = read_msg(s)
            if t == b"d":
                copied_data += p
            elif t == b"c":
                continue
            elif t == b"C":
                assert b"COPY 3" in p
            elif t == b"Z":
                break
        assert b"Bob" in copied_data and b"Cara" in copied_data

        # 4. Deterministic SQLSTATE 0A000 check (M4-T1 window functions and M4-T3
        #    full-text search are supported; ts_rank remains an unsupported 0A000 construct)
        _, _, e0 = simple_query(s, "SELECT ts_rank('a:1'::tsvector, 'a'::tsquery)")
        assert e0 == "0A000", f"expected 0A000, got {e0}"

        # 5. Cleanup
        _, _, ec = simple_query(s, "DROP TABLE drv_py")
        assert ec is None
        send_msg(s, b"X", b"")
    finally:
        s.close()

    # 6. Oversized frame (> 1 MiB) MUST be rejected with 08P01 before allocation!
    s2 = socket.create_connection((host, port), timeout=5)
    try:
        s2, _, _ = startup(s2)
        s2.sendall(b"Q" + struct.pack(">I", 2 * 1024 * 1024))
        t, p = read_msg(s2)
        assert t == b"E" and b"08P01" in p, f"expected 08P01 on oversized frame, got {t!r} {p!r}"
    finally:
        s2.close()

    # 7. CancelRequest frame accepted cleanly without crashing server
    s3 = socket.create_connection((host, port), timeout=5)
    try:
        s3.sendall(struct.pack(">IIII", 16, 80877102, 1234, 5678))
    finally:
        s3.close()

    print("DRIVER_PYTHON_PGWIRE_OK")


def test_psycopg(host: str, port: int) -> None:
    import os
    try:
        import psycopg  # type: ignore
    except ImportError:
        print("DRIVER_PSYCOPG_SKIP (not installed)")
        return
    sslmode = os.environ.get("YSBASE_SSLMODE", "disable")
    with psycopg.connect(f"host={host} port={port} user=ysbase dbname=ysbase sslmode={sslmode}") as conn:
        with conn.cursor() as cur:
            cur.execute("CREATE TABLE drv_psy (id INT8 PRIMARY KEY, v TEXT) MODE CACHE")
            cur.execute("INSERT INTO drv_psy (id, v) VALUES (%s, %s)", (1, "ok"))
            cur.execute("SELECT v FROM drv_psy WHERE id = %s", (1,))
            assert cur.fetchone() == ("ok",)
            cur.execute("DROP TABLE drv_psy")
    print("DRIVER_PSYCOPG_OK")


def main() -> int:
    host, port_s = (sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1:5432").rsplit(":", 1)
    port = int(port_s)
    test_raw_pgwire(host, port)
    test_psycopg(host, port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
