#!/usr/bin/env python3
"""Minimal raw pgwire v3 simple-query client (text protocol) used by the
native YSBASE migration tools (ysbase_dump / ysbase_restore / cdc_apply).

No third-party dependencies; keeps server text representations verbatim.
"""
from __future__ import annotations

import socket
import struct


class PgError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message


class PgConn:
    def __init__(self, host: str, port: int, user: str = "ysbase", dbname: str = "ysbase", timeout: float = 30.0):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self._buf = bytearray()
        params = f"user\0{user}\0database\0{dbname}\0\0".encode()
        body = struct.pack("!I", 196608) + params
        self.sock.sendall(struct.pack("!I", len(body) + 4) + body)
        self._read_until_ready()

    def close(self) -> None:
        try:
            self.sock.sendall(b"X" + struct.pack("!I", 4))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self._buf)))
            if not chunk:
                raise ConnectionError("connection closed by server")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _read_msg(self):
        hdr = self._recv_exact(5)
        mtype = chr(hdr[0])
        mlen = struct.unpack("!I", hdr[1:5])[0]
        payload = self._recv_exact(mlen - 4)
        return mtype, payload

    @staticmethod
    def _cstr(data: bytes, pos: int):
        end = data.index(b"\0", pos)
        return data[pos:end].decode("utf-8", "replace"), end + 1

    def _read_until_ready(self):
        cols = []
        rows = []
        tag = ""
        err = None
        while True:
            mtype, payload = self._read_msg()
            if mtype == "T":
                n = struct.unpack("!H", payload[:2])[0]
                pos = 2
                cols = []
                for _ in range(n):
                    name, pos = self._cstr(payload, pos)
                    _tbl = struct.unpack("!I", payload[pos:pos + 4])[0]
                    _att = struct.unpack("!h", payload[pos + 4:pos + 6])[0]
                    oid = struct.unpack("!I", payload[pos + 6:pos + 10])[0]
                    pos += 18
                    cols.append((name, oid))
            elif mtype == "D":
                n = struct.unpack("!H", payload[:2])[0]
                pos = 2
                row = []
                for _ in range(n):
                    ln = struct.unpack("!i", payload[pos:pos + 4])[0]
                    pos += 4
                    if ln < 0:
                        row.append(None)
                    else:
                        row.append(payload[pos:pos + ln].decode("utf-8", "replace"))
                        pos += ln
                rows.append(row)
            elif mtype == "C":
                tag, _ = self._cstr(payload, 0)
            elif mtype == "E":
                code = "XX000"
                msg = ""
                pos = 0
                while pos < len(payload) and payload[pos] != 0:
                    ftype = chr(payload[pos])
                    val, pos = self._cstr(payload, pos + 1)
                    if ftype == "C":
                        code = val
                    elif ftype == "M":
                        msg = val
                err = PgError(code, msg)
            elif mtype in ("N", "S", "I", "n"):
                pass
            elif mtype == "Z":
                return cols, rows, tag, err
            elif mtype == "R":
                pass
            elif mtype == "K":
                pass
            else:
                pass

    def query(self, sql: str):
        """Run one SQL statement; returns (cols, rows, tag). Raises PgError on error."""
        data = sql.encode("utf-8") + b"\0"
        self.sock.sendall(b"Q" + struct.pack("!I", len(data) + 4) + data)
        cols, rows, tag, err = self._read_until_ready()
        if err is not None:
            raise err
        return cols, rows, tag

    def query_rows(self, sql: str):
        _cols, rows, _tag = self.query(sql)
        return rows


def parse_addr(addr: str):
    if ":" not in addr:
        raise ValueError(f"expected host:port, got {addr!r}")
    host, port = addr.rsplit(":", 1)
    return host, int(port)


if __name__ == "__main__":
    import sys
    host, port = parse_addr(sys.argv[1])
    conn = PgConn(host, port)
    try:
        cols, rows, tag = conn.query(" ".join(sys.argv[2:]) if len(sys.argv) > 2 else "SELECT 1")
        print("cols:", [c[0] for c in cols])
        print("rows:", rows)
        print("tag:", tag)
    finally:
        conn.close()
