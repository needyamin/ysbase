#!/usr/bin/env python3
"""Phase 5 end-to-end verification suite against live ysbased + ysbase-console.

Verifies:
  1. Live pgwire v3 --require-tls rejects plaintext with SQLSTATE 28000.
  2. Live pgwire v3 rejects NOLOGIN owner role 'ysbase_owner' with SQLSTATE 28000.
  3. Live pgwire v3 SCRAM-SHA-256 handshake (RFC 5802/7677) succeeds for right
     password and rejects wrong password with SQLSTATE 28P01.
  4. Live Console Security tab APIs (/api/security/roles, /api/security/rls,
     /api/security/rls/test, /api/security/audit, /api/security/audit/seal).
  5. Live 1-byte tamper in an older audit segment on disk is caught immediately
     by /api/security/audit (ok == False).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import http.client
import json
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent.parent
YSBASED = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")
CONSOLE = ROOT / "build" / "ysbase-console.exe"


def wait_line(proc: subprocess.Popen, prefix: str, timeout_s: float = 10.0) -> str:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if proc.poll() is not None:
            rem = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"process exited early ({proc.returncode}): {rem}")
        line = proc.stdout.readline()
        if line and line.startswith(prefix):
            return line.strip()
    raise RuntimeError(f"timed out waiting for '{prefix}'")


def drain_pipe(stream) -> None:
    threading.Thread(target=lambda: [None for _ in stream], daemon=True).start()


def recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        ch = sock.recv(n - len(buf))
        if not ch:
            raise EOFError("socket closed")
        buf += ch
    return buf


def recv_msg(sock: socket.socket) -> tuple[bytes, bytes]:
    hdr = recv_exact(sock, 5)
    tag = hdr[:1]
    mlen = struct.unpack(">I", hdr[1:5])[0]
    body = recv_exact(sock, mlen - 4) if mlen > 4 else b""
    return tag, body


def send_startup(sock: socket.socket, user: str, db: str = "ysbase") -> None:
    body = struct.pack(">I", 196608) + f"user\0{user}\0database\0{db}\0\0".encode("utf-8")
    sock.sendall(struct.pack(">I", len(body) + 4) + body)


def parse_err_code(body: bytes) -> str:
    parts = body.split(b"\0")
    for p in parts:
        if p.startswith(b"C"):
            return p[1:].decode("ascii", errors="replace")
    return ""


def scram_handshake(host: str, port: int, user: str, password: str) -> tuple[bool, str]:
    with socket.create_connection((host, port), timeout=5) as s:
        send_startup(s, user)
        tag, body = recv_msg(s)
        if tag == b"E":
            return False, parse_err_code(body)
        assert tag == b"R" and struct.unpack(">I", body[:4])[0] == 10, f"expected AuthSASL, got {tag} {body!r}"

        cnonce = "rOprNGfwEbeRWgbNEkqO"
        cf_bare = f"n={user},r={cnonce}"
        cf = f"n,,{cf_bare}".encode("utf-8")
        sasl_init = b"SCRAM-SHA-256\0" + struct.pack(">I", len(cf)) + cf
        s.sendall(b"p" + struct.pack(">I", len(sasl_init) + 4) + sasl_init)

        tag, body = recv_msg(s)
        if tag == b"E":
            return False, parse_err_code(body)
        assert tag == b"R" and struct.unpack(">I", body[:4])[0] == 11
        sf = body[4:].decode("utf-8")
        kv = dict(item.split("=", 1) for item in sf.split(","))
        salt = base64.b64decode(kv["s"])
        iters = int(kv["i"])
        salted = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iters, dklen=32)
        client_key = hmac.new(salted, b"Client Key", hashlib.sha256).digest()
        stored_key = hashlib.sha256(client_key).digest()
        server_key = hmac.new(salted, b"Server Key", hashlib.sha256).digest()
        cf_wo = f"c=biws,r={kv['r']}"
        auth_msg = f"{cf_bare},{sf},{cf_wo}".encode("utf-8")
        client_sig = hmac.new(stored_key, auth_msg, hashlib.sha256).digest()
        proof = bytes(a ^ b for a, b in zip(client_key, client_sig))
        cfin = f"{cf_wo},p={base64.b64encode(proof).decode()}".encode("utf-8")
        s.sendall(b"p" + struct.pack(">I", len(cfin) + 4) + cfin)

        tag, body = recv_msg(s)
        if tag == b"E":
            return False, parse_err_code(body)
        assert tag == b"R" and struct.unpack(">I", body[:4])[0] == 12
        srv_sig = body[4:].decode("utf-8")
        exp_sig = "v=" + base64.b64encode(hmac.new(server_key, auth_msg, hashlib.sha256).digest()).decode()
        assert srv_sig == exp_sig, f"server sig mismatch: {srv_sig} != {exp_sig}"
        s.sendall(b"X\x00\x00\x00\x04")
        return True, "OK"


def http_req(base_url: str, method: str, path: str, body=None, headers=None):
    u = urlparse(base_url)
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=10)
    hdrs = dict(headers or {})
    pl = None
    if body is not None:
        pl = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    c.request(method, path, body=pl, headers=hdrs)
    r = c.getresponse()
    raw = r.read().decode("utf-8", errors="replace")
    sc = r.headers.get_all("Set-Cookie") or []
    c.close()
    return r.status, sc, json.loads(raw) if raw else {}


def stop_proc(p: subprocess.Popen | None) -> None:
    if p and p.poll() is None:
        p.terminate()
        try:
            p.wait(timeout=3)
        except Exception:
            p.kill()


def main() -> int:
    # 1. Live --require-tls rejects plaintext with SQLSTATE 28000
    p_tls = subprocess.Popen(
        [str(YSBASED), "serve", "--listen", "127.0.0.1:0", "--require-tls"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
    )
    try:
        addr = wait_line(p_tls, "YSBASE_LISTENING ").split(" ", 1)[1].strip()
        drain_pipe(p_tls.stdout)
        h, pt = addr.split(":")
        with socket.create_connection((h, int(pt)), timeout=5) as s:
            send_startup(s, "ysbase")
            tag, body = recv_msg(s)
            assert tag == b"E" and parse_err_code(body) == "28000", f"expected 28000, got {tag} {body!r}"
        print("[OK] --require-tls rejects plaintext connection (SQLSTATE 28000)")
    finally:
        stop_proc(p_tls)

    # 2. Live SCRAM-SHA-256 auth + NOLOGIN owner rejection
    p_sc = subprocess.Popen(
        [str(YSBASED), "serve", "--listen", "127.0.0.1:0", "--auth-scram", "--scram-user", "scram_u", "--scram-pass", "TopSecret!99"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
    )
    try:
        addr = wait_line(p_sc, "YSBASE_LISTENING ").split(" ", 1)[1].strip()
        drain_pipe(p_sc.stdout)
        h, pt = addr.split(":")
        ok_auth, code = scram_handshake(h, int(pt), "scram_u", "TopSecret!99")
        assert ok_auth, f"SCRAM right password failed: {code}"
        bad_auth, bcode = scram_handshake(h, int(pt), "scram_u", "WrongPassword")
        assert not bad_auth and bcode == "28P01", f"expected 28P01, got {bad_auth} {bcode}"
        # NOLOGIN owner rejected
        with socket.create_connection((h, int(pt)), timeout=5) as s:
            send_startup(s, "ysbase_owner")
            tag, body = recv_msg(s)
            assert tag == b"E" and parse_err_code(body) == "28000", f"expected NOLOGIN 28000, got {tag} {body!r}"
        print("[OK] Live SCRAM-SHA-256 RFC 7677 handshake & NOLOGIN owner rejection verified")
    finally:
        stop_proc(p_sc)

    # 3. Live Console Security UI APIs + live audit tamper detection
    audit_tmp = tempfile.mkdtemp(prefix="ysbase_p5_audit_")
    p_db = subprocess.Popen(
        [str(YSBASED), "serve", "--listen", "127.0.0.1:0", "--audit-dir", audit_tmp],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
    )
    p_con = None
    try:
        db_addr = wait_line(p_db, "YSBASE_LISTENING ").split(" ", 1)[1].strip()
        drain_pipe(p_db.stdout)
        p_con = subprocess.Popen(
            [str(CONSOLE), "--listen", "127.0.0.1:0", "--db", db_addr],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        base_url = wait_line(p_con, "YSBASE_CONSOLE_LISTENING ").split(" ", 1)[1].strip()
        drain_pipe(p_con.stdout)

        st, sc, d = http_req(base_url, "POST", "/api/auth/login", {"username": "admin", "password": "admin"})
        assert st == 200
        ck = sc[0].split(";", 1)[0]
        hdrs = {"Cookie": ck, "X-CSRF-Token": d["csrf_token"]}

        # Roles & grants view
        st_r, _, d_r = http_req(base_url, "GET", "/api/security/roles", headers={"Cookie": ck})
        assert st_r == 200
        rnames = [x["rolname"] for x in d_r["roles"]]
        assert "ysbase_owner" in rnames and "ys_admin" in rnames

        # Create multi-tenant table + FORCE RLS + policy + seed rows
        for q in [
            "CREATE TABLE docs (id INT8 PRIMARY KEY, tenant_id TEXT NOT NULL, title TEXT)",
            "INSERT INTO docs (id, tenant_id, title) VALUES (1, 'acme', 'doc-a')",
            "INSERT INTO docs (id, tenant_id, title) VALUES (2, 'globex', 'doc-g')",
            "ALTER TABLE docs ENABLE ROW LEVEL SECURITY",
            "ALTER TABLE docs FORCE ROW LEVEL SECURITY",
            "CREATE POLICY doc_iso ON docs FOR ALL TO PUBLIC USING (tenant_id = current_setting('app.tenant_id', true))",
        ]:
            assert http_req(base_url, "POST", "/api/ddl/apply", {"sql": q}, hdrs)[0] == 200

        st_p, _, d_p = http_req(base_url, "GET", "/api/security/rls", headers={"Cookie": ck})
        assert st_p == 200 and len(d_p["policies"]) == 1 and d_p["policies"][0]["rls_forced"] is True

        # Tenant isolation tester via Console API
        st_it, _, d_it = http_req(
            base_url, "POST", "/api/security/rls/test",
            {"table": "docs", "tenant_a": "acme", "tenant_b": "globex"}, hdrs,
        )
        assert st_it == 200, f"rls test failed: {d_it}"
        assert d_it["tenant_a_count"] == 1 and d_it["tenant_b_count"] == 1 and d_it["unset_count"] == 0, f"RLS leak! {d_it}"
        print("[OK] Console Security Roles, Grants, RLS Policies & Tenant-Isolation Tester verified")

        # Seal Ed25519 Merkle checkpoint & verify clean
        st_sl, _, d_sl = http_req(base_url, "POST", "/api/security/audit/seal", {}, hdrs)
        assert st_sl == 200 and d_sl["sealed"] is True
        st_au, _, d_au = http_req(base_url, "GET", "/api/security/audit", headers={"Cookie": ck})
        assert st_au == 200 and d_au["status"]["ok"] is True and len(d_au["checkpoints"]) >= 1

        # Flip 1 byte in older audit segment audit_seg_1.jsonl -> MUST fail verification!
        seg1 = Path(audit_tmp) / "audit_seg_1.jsonl"
        data = bytearray(seg1.read_bytes())
        pos = data.find(b"ys_admin")
        assert pos > 0
        data[pos] ^= 1
        seg1.write_bytes(bytes(data))

        st_au2, _, d_au2 = http_req(base_url, "GET", "/api/security/audit", headers={"Cookie": ck})
        assert st_au2 == 200 and d_au2["status"]["ok"] is False and len(d_au2["status"]["error_summary"]) > 0
        print("[OK] Live Audit Chain Ed25519 Merkle checkpoint & 1-byte tamper detection verified")

        print("PHASE5_E2E: PASS")
        return 0
    finally:
        stop_proc(p_con)
        stop_proc(p_db)
        shutil.rmtree(audit_tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
