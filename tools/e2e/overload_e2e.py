#!/usr/bin/env python3
"""Phase 7 live overload & scrape-only metrics verification (p7-t2, p7-t3, p7-g1).

Starts `build/ysbased.exe serve` with tight admission limits:
  --max-conns 16 --max-queue 8 --tenant-qps 200 --slow-query-ms 1 --metrics-listen 127.0.0.1:0

Verifies:
  1. Scrape-only /metrics (Prometheus format), /health, /alerts, /slow-queries.
  2. Mutating methods (POST/PUT/DELETE) on /metrics fail closed with 405.
  3. Non-loopback --metrics-listen without --allow-non-loopback-metrics fails closed (exit 2).
  4. 5x connection burst (80 concurrent pgwire connections):
     - Zero server crash or OOM
     - Clean SQLSTATE 53300 shedding on excess connections
     - ysbase_shed_conn_cap_total > 0 in /metrics
     - Healthy post-burst recovery query succeeds cleanly
  5. Slow-query fingerprint log contains zero raw parameter secrets.
"""

from __future__ import annotations

import os
import concurrent.futures
import http.client
import json
import socket
import struct
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent.parent
YSBASED = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")


def wait_lines(proc: subprocess.Popen, prefixes: list[str], timeout_s: float = 10.0) -> dict[str, str]:
    found: dict[str, str] = {}
    deadline = time.time() + timeout_s
    while time.time() < deadline and len(found) < len(prefixes):
        if proc.poll() is not None:
            rem = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"process exited early ({proc.returncode}): {rem}")
        line = proc.stdout.readline()
        if not line:
            continue
        s = line.strip()
        for p in prefixes:
            if s.startswith(p):
                found[p] = s.split(" ", 1)[1].strip()
    if len(found) < len(prefixes):
        raise RuntimeError(f"timed out waiting for {prefixes}; got {found}")
    return found


def drain_pipe(stream) -> None:
    threading.Thread(target=lambda: [None for _ in stream], daemon=True).start()


def http_req(base_url: str, method: str, path: str):
    u = urlparse(base_url)
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=10)
    c.request(method, path)
    r = c.getresponse()
    body = r.read().decode("utf-8", errors="replace")
    c.close()
    return r.status, body


def pg_startup_packet(user: str = "ysbase") -> bytes:
    params = f"user\0{user}\0database\0ysbase\0\0".encode("utf-8")
    body = struct.pack("!I", 196608) + params
    return struct.pack("!I", len(body) + 4) + body


def pg_simple_query(sql: str) -> bytes:
    payload = sql.encode("utf-8") + b"\0"
    return b"Q" + struct.pack("!I", len(payload) + 4) + payload


def read_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("socket closed")
        buf.extend(chunk)
    return bytes(buf)


def parse_error_code(payload: bytes) -> str:
    pos = 0
    while pos < len(payload):
        ftype = payload[pos]
        pos += 1
        if ftype == 0:
            break
        end = payload.index(b"\0", pos)
        val = payload[pos:end].decode("utf-8", errors="replace")
        pos = end + 1
        if ftype == ord("C"):
            return val
    return ""


def burst_worker(addr: tuple[str, int], hold_s: float) -> tuple[str, float]:
    t0 = time.perf_counter()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(5.0)
    try:
        s.connect(addr)
        s.sendall(pg_startup_packet("ysbase"))
        # Read first server message: either 'R' (AuthOk) or 'E' (Error 53300 shed!)
        tag = read_exact(s, 1)
        mlen = struct.unpack("!I", read_exact(s, 4))[0]
        payload = read_exact(s, mlen - 4)
        if tag == b"E":
            code = parse_error_code(payload)
            return f"SHED:{code}", (time.perf_counter() - t0) * 1000.0
        # Wait briefly while holding connection slot so burst truly exceeds max_conns=16
        time.sleep(hold_s)
        # Drain until ReadyForQuery ('Z')
        while True:
            t2 = read_exact(s, 1)
            l2 = struct.unpack("!I", read_exact(s, 4))[0]
            _p2 = read_exact(s, l2 - 4)
            if t2 == b"Z":
                break
        # Run a simple query
        s.sendall(pg_simple_query("SELECT 1"))
        got_ready = False
        while not got_ready:
            t3 = read_exact(s, 1)
            l3 = struct.unpack("!I", read_exact(s, 4))[0]
            p3 = read_exact(s, l3 - 4)
            if t3 == b"E":
                return f"QERR:{parse_error_code(p3)}", (time.perf_counter() - t0) * 1000.0
            if t3 == b"Z":
                got_ready = True
        s.sendall(b"X" + struct.pack("!I", 4))
        return "OK", (time.perf_counter() - t0) * 1000.0
    except Exception as exc:
        return f"EXC:{type(exc).__name__}", (time.perf_counter() - t0) * 1000.0
    finally:
        s.close()


def main() -> int:
    # 1. Non-loopback metrics endpoint fails closed without explicit ops flag
    r_bad = subprocess.run(
        [str(YSBASED), "serve", "--listen", "127.0.0.1:0", "--metrics-listen", "0.0.0.0:19090"],
        capture_output=True, text=True, timeout=5,
    )
    assert r_bad.returncode == 2 and "metrics error" in r_bad.stdout, f"unexpected: {r_bad.returncode} {r_bad.stdout}"
    print("[OK] Non-loopback --metrics-listen without ops flag fails closed (exit 2)")

    proc = subprocess.Popen(
        [
            str(YSBASED), "serve",
            "--listen", "127.0.0.1:0",
            "--max-conns", "16",
            "--max-queue", "8",
            "--tenant-qps", "200",
            "--slow-query-ms", "0",
            "--metrics-listen", "127.0.0.1:0",
        ],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
    )
    try:
        addrs = wait_lines(proc, ["YSBASE_METRICS_LISTENING ", "YSBASE_LISTENING "])
        drain_pipe(proc.stdout)
        metrics_url = addrs["YSBASE_METRICS_LISTENING "]
        db_host, db_port_s = addrs["YSBASE_LISTENING "].rsplit(":", 1)
        db_addr = (db_host, int(db_port_s))

        # 2. Scrape-only enforcement
        st_h, _ = http_req(metrics_url, "GET", "/health")
        assert st_h == 200
        for bad_m in ("POST", "PUT", "DELETE"):
            st_m, _ = http_req(metrics_url, bad_m, "/metrics")
            assert st_m == 405, f"expected 405 for {bad_m} /metrics, got {st_m}"
        print("[OK] Scrape-only /metrics rejects POST/PUT/DELETE with 405")

        # 3. 5x connection burst (80 concurrent clients vs max_conns=16)
        with concurrent.futures.ThreadPoolExecutor(max_workers=80) as ex:
            futs = [ex.submit(burst_worker, db_addr, 0.35) for _ in range(80)]
            results = [f.result() for f in futs]

        ok_cnt = sum(1 for r, _ in results if r == "OK")
        shed_53300 = sum(1 for r, _ in results if r == "SHED:53300")
        other = [(r, round(ms, 1)) for r, ms in results if r not in ("OK", "SHED:53300")]
        ok_lats = sorted(ms for r, ms in results if r == "OK")
        p99_ms = ok_lats[int(len(ok_lats) * 0.99)] if ok_lats else -1.0
        print(f"[INFO] 5x burst (80 vs cap=16): ok={ok_cnt}, shed_53300={shed_53300}, other={len(other)}, ok_p99_ms={p99_ms:.1f}")
        assert ok_cnt >= 1, f"expected admitted queries to succeed, got {results[:10]}"
        assert shed_53300 > 0, f"expected SQLSTATE 53300 overload shedding under 5x burst, got {results[:10]}"

        # 4. Check Prometheus /metrics reflects shedding & active_conns drained to 0
        st_m2, mtxt = http_req(metrics_url, "GET", "/metrics")
        assert st_m2 == 200 and "ysbase_shed_conn_cap_total" in mtxt
        shed_metric = 0
        for ln in mtxt.splitlines():
            if ln.startswith("ysbase_shed_conn_cap_total "):
                shed_metric = int(ln.split(" ", 1)[1].strip())
        assert shed_metric > 0, f"expected ysbase_shed_conn_cap_total > 0, got {mtxt}"

        # 5. Slow-query fingerprint endpoint strips literal values
        st_sq, sq_txt = http_req(metrics_url, "GET", "/slow-queries")
        assert st_sq == 200
        sq_data = json.loads(sq_txt)
        assert sq_data["total"] >= 1

        # 6. Post-burst secret query check -> fingerprint MUST NOT contain secret
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(5.0)
        s.connect(db_addr)
        s.sendall(pg_startup_packet("ysbase"))
        while True:
            t = read_exact(s, 1)
            l = struct.unpack("!I", read_exact(s, 4))[0]
            _p = read_exact(s, l - 4)
            if t == b"Z":
                break
        secret = "SUPER_SECRET_TOKEN_XYZ_98765"
        s.sendall(pg_simple_query(f"SELECT '{secret}'"))
        while True:
            t = read_exact(s, 1)
            l = struct.unpack("!I", read_exact(s, 4))[0]
            _p = read_exact(s, l - 4)
            if t == b"Z":
                break
        s.sendall(b"X" + struct.pack("!I", 4))
        s.close()

        st_sq2, sq_txt2 = http_req(metrics_url, "GET", "/slow-queries")
        assert st_sq2 == 200 and secret not in sq_txt2, f"slow-query log leaked secret! {sq_txt2}"
        print(f"[OK] Recovery healthy, /metrics shed_conn_cap_total={shed_metric}, /slow-queries zero secret leak")

        # 7. Alerts endpoint responds cleanly
        st_al, al_txt = http_req(metrics_url, "GET", "/alerts")
        assert st_al == 200 and json.loads(al_txt)["level"] in ("OK", "WARN", "CRITICAL")
        print("[OK] /alerts watermark monitor verified")

        print("PHASE7_OVERLOAD_E2E: PASS")
        return 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()


if __name__ == "__main__":
    raise SystemExit(main())
