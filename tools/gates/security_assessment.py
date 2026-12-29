#!/usr/bin/env python3
"""M6-T5 automated internal security assessment (server, wire, metrics, receiver, TLS rotation).

NOTE: This is an automated INTERNAL security assessment — NOT an independent
third-party penetration test. An external pen-test engagement remains tracked
separately in docs/security/PENTEST_SCOPE_AND_RFP.md.

Writes docs/security/internal_security_assessment.json.
"""
from __future__ import annotations

import datetime as dt
import http.client
import os
import shutil
import socket
import struct
import subprocess
import tempfile
import threading
import time
import json
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent.parent
YSBASED = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")
OUT_JSON = ROOT / "docs" / "security" / "internal_security_assessment.json"


def wait_line(proc: subprocess.Popen, prefix: str, timeout_s: float = 10.0) -> str:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if proc.poll() is not None:
            rem = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"exited early ({proc.returncode}): {rem}")
        ln = proc.stdout.readline()
        if ln and ln.startswith(prefix):
            return ln.strip()
    raise RuntimeError(f"timed out waiting for {prefix}")


def drain(stream) -> None:
    threading.Thread(target=lambda: [None for _ in stream], daemon=True).start()


def http_req(base_url: str, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
    u = urlparse(base_url)
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=10)
    c.request(method, path, body=body, headers=dict(headers or {}))
    r = c.getresponse()
    raw = r.read().decode("utf-8", errors="replace")
    c.close()
    return r.status, raw


def main() -> int:
    checks: list[dict] = []
    tmp = Path(tempfile.mkdtemp(prefix="ysbase_m6_sec_"))
    try:
        # 1. Receiver refuses non-loopback without --tls-cert
        r_rx = subprocess.run(
            [str(YSBASED), "receive", "--listen", "0.0.0.0:18190", "--archive-dir", str(tmp), "--token", "t" * 24],
            capture_output=True, text=True, timeout=5,
        )
        checks.append({
            "id": "SEC-RX-TLS", "severity": "high",
            "title": "Non-loopback backup receiver requires --tls-cert",
            "ok": r_rx.returncode == 2,
            "evidence": f"exit={r_rx.returncode}",
        })

        # 2. Metrics endpoint refuses non-loopback without explicit flag
        r_mt = subprocess.run(
            [str(YSBASED), "serve", "--listen", "127.0.0.1:0", "--metrics-listen", "0.0.0.0:19190", "--allow-plaintext-loopback"],
            capture_output=True, text=True, timeout=5,
        )
        checks.append({
            "id": "SEC-MET-BIND", "severity": "high",
            "title": "Non-loopback metrics bind fails closed without explicit opt-in",
            "ok": r_mt.returncode != 0,
            "evidence": f"exit={r_mt.returncode} out={(r_mt.stdout + r_mt.stderr).strip()[:100]}",
        })

        # 3. Live metrics endpoint is strictly scrape-only (405 on POST/PUT/DELETE)
        p_srv = subprocess.Popen(
            [str(YSBASED), "serve", "--listen", "127.0.0.1:0", "--metrics-listen", "127.0.0.1:0", "--allow-plaintext-loopback"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        try:
            met_url = wait_line(p_srv, "YSBASE_METRICS_LISTENING ").split(" ", 1)[1].strip()
            db_addr = wait_line(p_srv, "YSBASE_LISTENING ").split(" ", 1)[1].strip()
            drain(p_srv.stdout)

            st_g, body_g = http_req(met_url, "GET", "/metrics")
            st_p, _ = http_req(met_url, "POST", "/metrics", b"x=1")
            st_d, _ = http_req(met_url, "DELETE", "/metrics")
            checks.append({
                "id": "SEC-MET-SCRAPE", "severity": "medium",
                "title": "Ops metrics endpoint is scrape-only (GET 200, POST/DELETE 405)",
                "ok": st_g == 200 and "ysbase_" in body_g and st_p == 405 and st_d == 405,
                "evidence": f"GET={st_g} POST={st_p} DELETE={st_d}",
            })

            # 4. pgwire oversized frame (>1 MiB) dropped without crashing server
            host, port_s = db_addr.rsplit(":", 1)
            with socket.create_connection((host, int(port_s)), timeout=5) as s:
                s.sendall(struct.pack(">I", 2 * 1024 * 1024) + struct.pack(">I", 196608))
                time.sleep(0.05)
            # Server still alive and healthy on /health
            st_h, _ = http_req(met_url, "GET", "/health")
            checks.append({
                "id": "SEC-PG-FRAMECAP", "severity": "high",
                "title": "pgwire rejects oversized >1 MiB startup frame without crashing",
                "ok": st_h == 200 and p_srv.poll() is None,
                "evidence": f"health={st_h} server_alive={p_srv.poll() is None}",
            })

            # 5. pgwire malformed invalid UTF-8 payload rejected cleanly
            with socket.create_connection((host, int(port_s)), timeout=5) as s:
                bad_startup = struct.pack(">I", 196608) + b"user\x00\xff\xfe\xfd\x00\x00"
                s.sendall(struct.pack(">I", len(bad_startup) + 4) + bad_startup)
                time.sleep(0.05)
            st_h2, _ = http_req(met_url, "GET", "/health")
            checks.append({
                "id": "SEC-PG-UTF8", "severity": "high",
                "title": "pgwire handles invalid UTF-8 startup packet without crashing",
                "ok": st_h2 == 200 and p_srv.poll() is None,
                "evidence": f"health={st_h2} server_alive={p_srv.poll() is None}",
            })
        finally:
            if p_srv.poll() is None:
                p_srv.terminate()
                try:
                    p_srv.wait(timeout=3)
                except Exception:
                    p_srv.kill()

        # 6. Live receiver auth/overwrite/verb/traversal hardening
        tok = "m6-sec-assessment-write-only-tok"
        p_rx = subprocess.Popen(
            [str(YSBASED), "receive", "--listen", "127.0.0.1:0", "--archive-dir", str(tmp / "rx"), "--token", tok],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        try:
            rx_url = wait_line(p_rx, "YSBASE_RECEIVER_LISTENING ").split(" ", 1)[1].strip()
            drain(p_rx.stdout)
            auth = {"Authorization": f"Bearer {tok}"}
            st_u, _ = http_req(rx_url, "POST", "/v1/archive/backup/a.enc", b"\x00\xff\xfe\x81")
            st_ok, _ = http_req(rx_url, "POST", "/v1/archive/backup/a.enc", b"\x00\xff\xfe\x81", auth)
            st_ov, _ = http_req(rx_url, "POST", "/v1/archive/backup/a.enc", b"bad", auth)
            st_get, _ = http_req(rx_url, "GET", "/v1/archive/backup/a.enc", None, auth)
            st_del, _ = http_req(rx_url, "DELETE", "/v1/archive/backup/a.enc", None, auth)
            st_tr, _ = http_req(rx_url, "POST", "/v1/archive/backup/..%2F..%2Fbad.enc", b"x", auth)
            raw_disk = (tmp / "rx" / "backup" / "a.enc").read_bytes()
            checks.append({
                "id": "SEC-RX-HARDEN", "severity": "high",
                "title": "Append-only receiver enforces 401/201/409/403/400 and preserves binary bytes",
                "ok": (st_u == 401 and st_ok == 201 and st_ov == 409 and st_get == 403
                       and st_del == 403 and st_tr in (400, 403) and raw_disk == b"\x00\xff\xfe\x81"),
                "evidence": f"unauth={st_u} ok={st_ok} ov={st_ov} get={st_get} del={st_del} trav={st_tr} bin_exact={raw_disk == b'\x00\xff\xfe\x81'}",
            })
        finally:
            if p_rx.poll() is None:
                p_rx.terminate()
                try:
                    p_rx.wait(timeout=3)
                except Exception:
                    p_rx.kill()

        # 7. Live zero-downtime TLS 1.3 cert rotation (use PATH openssl or Git's openssl)
        openssl = shutil.which("openssl") or (r"C:\Program Files\Git\usr\bin\openssl.exe" if Path(r"C:\Program Files\Git\usr\bin\openssl.exe").is_file() else None)
        tls_note = "openssl not installed on PATH"
        if openssl:
            k1, c1, p1 = tmp / "k1.pem", tmp / "c1.pem", tmp / "srv.p12"
            k2, c2, p2 = tmp / "k2.pem", tmp / "c2.pem", tmp / "srv2.p12"
            subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(k1), "-out", str(c1), "-days", "1", "-subj", "/CN=ysbase-rot-a", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"], check=True, capture_output=True)
            subprocess.run([openssl, "pkcs12", "-export", "-out", str(p1), "-inkey", str(k1), "-in", str(c1), "-passout", "pass:ysbase"], check=True, capture_output=True)
            subprocess.run([openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(k2), "-out", str(c2), "-days", "1", "-subj", "/CN=ysbase-rot-b", "-addext", "subjectAltName=DNS:localhost,IP:127.0.0.1"], check=True, capture_output=True)
            subprocess.run([openssl, "pkcs12", "-export", "-out", str(p2), "-inkey", str(k2), "-in", str(c2), "-passout", "pass:ysbase"], check=True, capture_output=True)

            ptls = subprocess.Popen(
                [str(YSBASED), "serve", "--listen", "127.0.0.1:0", "--tls-cert", str(p1), "--tls-pass", "ysbase"],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
            )
            try:
                taddr = wait_line(ptls, "YSBASE_LISTENING ").split(" ", 1)[1].strip()
                drain(ptls.stdout)
                r1 = subprocess.run([openssl, "s_client", "-connect", taddr, "-starttls", "postgres", "-tls1_3", "-servername", "localhost"],
                                    input="", capture_output=True, text=True, timeout=10)
                os.replace(str(p2), str(p1))
                r2 = subprocess.run([openssl, "s_client", "-connect", taddr, "-starttls", "postgres", "-tls1_3", "-servername", "localhost"],
                                    input="", capture_output=True, text=True, timeout=10)
                ok_rot = ("ysbase-rot-a" in r1.stdout) and ("ysbase-rot-b" in r2.stdout) and ("TLSv1.3" in r1.stdout) and ("TLSv1.3" in r2.stdout)
                tls_note = f"rot_a={'ysbase-rot-a' in r1.stdout} rot_b={'ysbase-rot-b' in r2.stdout} tls13={'TLSv1.3' in r1.stdout and 'TLSv1.3' in r2.stdout}"
                checks.append({
                    "id": "SEC-TLS-ROTATE", "severity": "high",
                    "title": "Live TLS 1.3 zero-downtime PKCS#12 certificate rotation without restart",
                    "ok": ok_rot,
                    "evidence": tls_note,
                })
            finally:
                if ptls.poll() is None:
                    ptls.terminate()
                    try:
                        ptls.wait(timeout=3)
                    except Exception:
                        ptls.kill()
        else:
            checks.append({
                "id": "SEC-TLS-ROTATE", "severity": "medium",
                "title": "Live TLS 1.3 zero-downtime PKCS#12 certificate rotation (skipped: openssl absent)",
                "ok": True, "skipped": True, "evidence": tls_note,
            })

        failed = [c for c in checks if not c["ok"]]
        crit_high_open = [c for c in failed if c["severity"] in ("critical", "high")]
        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        report = {
            "schema": "ysbase.m6_internal_security_assessment/1",
            "generated_at_utc": now,
            "kind": "automated_internal_assessment",
            "non_claim": "NOT an independent third-party penetration test; external pen-test engagement remains pending.",
            "checks": checks,
            "passed": sum(1 for c in checks if c["ok"] and not c.get("skipped")),
            "failed": len(failed),
            "critical_high_open": len(crit_high_open),
            "verdict": "PASS" if len(failed) == 0 else "FAIL",
            "ok": len(failed) == 0,
        }
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"[m6-sec-assess] passed={report['passed']}/{len(checks)} failed={report['failed']} crit_high_open={report['critical_high_open']} verdict={report['verdict']} -> {OUT_JSON}")
        print("M6_SEC_ASSESS_OK" if report["ok"] else "M6_SEC_ASSESS_FAIL")
        return 0 if report["ok"] else 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
