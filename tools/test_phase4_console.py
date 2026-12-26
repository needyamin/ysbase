#!/usr/bin/env python3
"""Phase 4 end-to-end verification suite for YSBASE Console (p4-g1).

Starts live `build/ysbased.exe serve --listen 127.0.0.1:0` and
`build/ysbase-console.exe --listen 127.0.0.1:0 --db <db_addr>` and tests:
  1. Static assets & strict CSP / security headers (zero unsafe-inline / CDN).
  2. Non-loopback bind without --tls-cert fails closed (exit 2).
  3. Unauthenticated access fails closed (401).
  4. Owner/superuser logins fail closed (403).
  5. Login rate limit & lockout (401 x 3 -> 429 + Retry-After).
  6. Cookie flags (HttpOnly; SameSite=Strict) & CSRF enforcement (403).
  7. Cross-role isolation (ys_readonly, ys_editor, ys_admin) enforced end-to-end.
  8. Full admin workflow: create table (MODE CACHE TTL), schema browser,
     create index, multi-stmt insert, paged select + history, EXPLAIN FastPath,
     PK-guarded row SQL preview/update/delete, CSV/JSON export, live status
     metrics, active sessions & cancel, no-PK guard rejection, drop index/table.
  9. Zero backdoor imports inside src/console/*.matrix.
"""

from __future__ import annotations

import http.client
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
YSBASED = ROOT / "build" / "ysbased.exe"
CONSOLE = ROOT / "build" / "ysbase-console.exe"


def req(base_url: str, method: str, path: str, body=None, headers=None):
    u = urlparse(base_url)
    conn = http.client.HTTPConnection(u.hostname, u.port, timeout=10)
    hdrs = dict(headers or {})
    payload = None
    if body is not None:
        payload = json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    conn.request(method, path, body=payload, headers=hdrs)
    resp = conn.getresponse()
    raw = resp.read().decode("utf-8", errors="replace")
    resp_hdrs = {k.lower(): v for k, v in resp.getheaders()}
    set_cookies = resp.headers.get_all("Set-Cookie") or []
    conn.close()
    try:
        data = json.loads(raw) if raw else {}
    except Exception:
        data = raw
    return resp.status, resp_hdrs, set_cookies, data


def wait_line(proc: subprocess.Popen, prefix: str, timeout_s: float = 10.0) -> str:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if proc.poll() is not None:
            rem = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"process exited early ({proc.returncode}): {rem}")
        line = proc.stdout.readline()
        if line and line.startswith(prefix):
            return line.strip()
    raise RuntimeError(f"timed out waiting for prefix '{prefix}'")


def drain_pipe(stream) -> None:
    def _runner():
        try:
            for _ in stream:
                pass
        except Exception:
            pass
    t = threading.Thread(target=_runner, daemon=True)
    t.start()


def check_no_backdoor_imports() -> None:
    forbidden = re.compile(
        r"""\bimport\s+["'](?:catalog|exec|plan|fastpath|storage|memtier|txn|wire)/"""
    )
    console_dir = ROOT / "src" / "console"
    scanned = 0
    for f in sorted(console_dir.glob("*.matrix")):
        scanned += 1
        text = f.read_text(encoding="utf-8")
        for lineno, line in enumerate(text.splitlines(), start=1):
            if forbidden.search(line):
                raise AssertionError(
                    f"backdoor engine import in {f.name}:{lineno}: {line.strip()}"
                )
    print(f"[OK] Zero backdoor imports across {scanned} src/console/*.matrix files")


def check_non_loopback_tls_guard() -> None:
    res = subprocess.run(
        [str(CONSOLE), "--listen", "0.0.0.0:18080"],
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert res.returncode == 2, f"expected exit 2 for non-loopback without TLS, got {res.returncode}: {res.stdout}"
    assert "requires --tls-cert" in res.stdout, f"unexpected msg: {res.stdout}"
    print("[OK] Non-loopback bind without --tls-cert fails closed (exit 2)")


def extract_cookie(set_cookies: list[str], name: str) -> tuple[str, str]:
    for sc in set_cookies:
        if sc.startswith(name + "="):
            val = sc.split(";", 1)[0]
            return val, sc
    return "", ""


def run_suite() -> int:
    assert YSBASED.is_file(), f"missing {YSBASED}"
    assert CONSOLE.is_file(), f"missing {CONSOLE}"

    check_no_backdoor_imports()
    check_non_loopback_tls_guard()

    db_proc = subprocess.Popen(
        [str(YSBASED), "serve", "--listen", "127.0.0.1:0"],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    console_proc = None
    try:
        db_line = wait_line(db_proc, "YSBASE_LISTENING ")
        drain_pipe(db_proc.stdout)
        db_addr = db_line.split("YSBASE_LISTENING ", 1)[1].strip()
        print(f"[INFO] ysbased listening on {db_addr}")

        console_proc = subprocess.Popen(
            [
                str(CONSOLE),
                "--listen",
                "127.0.0.1:0",
                "--db",
                db_addr,
                "--max-login-attempts",
                "3",
                "--lockout-ms",
                "2000",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        )
        c_line = wait_line(console_proc, "YSBASE_CONSOLE_LISTENING ")
        drain_pipe(console_proc.stdout)
        base_url = c_line.split("YSBASE_CONSOLE_LISTENING ", 1)[1].strip()
        print(f"[INFO] ysbase-console listening on {base_url}")

        # 1. Public assets & strict CSP headers
        st, hdrs, _, html = req(base_url, "GET", "/")
        assert st == 200, f"GET / returned {st}"
        csp = hdrs.get("content-security-policy", "")
        assert "default-src 'self'" in csp and "script-src 'self'" in csp, f"bad CSP: {csp}"
        assert "unsafe-inline" not in csp, f"CSP must not allow unsafe-inline: {csp}"
        assert hdrs.get("x-content-type-options") == "nosniff"
        assert hdrs.get("x-frame-options") == "DENY"
        assert "http://" not in html and "https://" not in html, "UI HTML must be zero-CDN"
        assert "<script>" not in html, "UI HTML must have no inline script"

        st_css, h_css, _, css = req(base_url, "GET", "/assets/app.css")
        assert st_css == 200 and "text/css" in h_css.get("content-type", "") and len(css) > 200
        st_js, h_js, _, js = req(base_url, "GET", "/assets/app.js")
        assert st_js == 200 and "javascript" in h_js.get("content-type", "") and len(js) > 500
        # Verify bundled app.js parses cleanly with Node
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as jf:
            jf.write(js)
            jpath = jf.name
        try:
            nc = subprocess.run(["node", "--check", jpath], capture_output=True, text=True, timeout=5)
            assert nc.returncode == 0, f"app.js syntax error: {nc.stderr}"
        finally:
            os.unlink(jpath)
        print("[OK] Bundled zero-CDN UI assets, strict CSP/headers & app.js syntax verified")

        # 2. Unauthenticated requests fail closed (401)
        for m, p, b in [
            ("GET", "/api/auth/me", None),
            ("GET", "/api/schema", None),
            ("GET", "/api/status", None),
            ("GET", "/api/history", None),
            ("POST", "/api/query", {"sql": "SELECT 1"}),
            ("POST", "/api/ddl/apply", {"sql": "CREATE TABLE x (id INT8 PRIMARY KEY)"}),
            ("POST", "/api/table/apply-row-sql", {"table": "x", "op": "delete", "pk_val": 1}),
        ]:
            st_u, _, _, _ = req(base_url, m, p, b)
            assert st_u == 401, f"expected 401 for unauth {m} {p}, got {st_u}"
        print("[OK] Unauthenticated endpoints fail closed (401)")

        # 3. Owner/superuser logins fail closed (403)
        for bad_owner in ("owner", "ysbase_owner", "postgres", "superuser", "ysbase"):
            st_o, _, _, _ = req(
                base_url, "POST", "/api/auth/login", {"username": bad_owner, "password": "x"}
            )
            assert st_o == 403, f"expected 403 for owner login '{bad_owner}', got {st_o}"
        print("[OK] Owner/superuser logins blocked (403)")

        # 4. Login rate limit & lockout (3 bad -> 429)
        for attempt in range(2):
            st_f, _, _, _ = req(
                base_url, "POST", "/api/auth/login", {"username": "analyst", "password": "wrong"}
            )
            assert st_f == 401, f"attempt {attempt+1}: expected 401, got {st_f}"
        st_l, h_l, _, _ = req(
            base_url, "POST", "/api/auth/login", {"username": "analyst", "password": "wrong"}
        )
        assert st_l == 429, f"attempt 3: expected 429 lockout, got {st_l}"
        assert h_l.get("retry-after"), "missing Retry-After header on 429"
        # Even correct password during lockout is rejected
        st_l2, _, _, _ = req(
            base_url,
            "POST",
            "/api/auth/login",
            {"username": "analyst", "password": "ysbase-analyst-dev"},
        )
        assert st_l2 == 429, f"expected 429 while locked out, got {st_l2}"
        print("[OK] Login rate limiting & temporary lockout verified (429 + Retry-After)")

        # 5. Admin login + cookie flags + CSRF checks
        st_a, h_a, sc_a, d_a = req(
            base_url,
            "POST",
            "/api/auth/login",
            {"username": "admin", "password": "ysbase-admin-dev"},
        )
        assert st_a == 200, f"admin login failed: {st_a} {d_a}"
        assert d_a["role"] == "ys_admin"
        assert h_a.get("cache-control") == "no-store"
        admin_cookie, raw_sc = extract_cookie(sc_a, "ysbase_sid")
        assert admin_cookie, f"missing ysbase_sid cookie: {sc_a}"
        assert "HttpOnly" in raw_sc and "SameSite=Strict" in raw_sc, f"weak cookie flags: {raw_sc}"
        admin_csrf = d_a["csrf_token"]
        admin_hdrs = {"Cookie": admin_cookie, "X-CSRF-Token": admin_csrf}

        # CSRF-less and wrong-CSRF mutating requests fail closed (403)
        st_nc, _, _, _ = req(
            base_url, "POST", "/api/query", {"sql": "SELECT 1"}, {"Cookie": admin_cookie}
        )
        assert st_nc == 403, f"expected 403 for CSRF-less POST, got {st_nc}"
        st_bc, _, _, _ = req(
            base_url,
            "POST",
            "/api/query",
            {"sql": "SELECT 1"},
            {"Cookie": admin_cookie, "X-CSRF-Token": "0" * 64},
        )
        assert st_bc == 403, f"expected 403 for invalid CSRF token, got {st_bc}"
        # Cross-origin Origin & Sec-Fetch-Site must fail closed even with valid cookie + CSRF
        st_xo, _, _, _ = req(
            base_url,
            "POST",
            "/api/query",
            {"sql": "SELECT 1"},
            {"Cookie": admin_cookie, "X-CSRF-Token": admin_csrf, "Origin": "https://evil.example"},
        )
        assert st_xo == 403, f"expected 403 for cross-origin Origin, got {st_xo}"
        st_sfs, _, _, _ = req(
            base_url,
            "POST",
            "/api/query",
            {"sql": "SELECT 1"},
            {"Cookie": admin_cookie, "X-CSRF-Token": admin_csrf, "Sec-Fetch-Site": "cross-site"},
        )
        assert st_sfs == 403, f"expected 403 for Sec-Fetch-Site: cross-site, got {st_sfs}"
        print("[OK] Cookie flags (HttpOnly; SameSite=Strict), CSRF & cross-origin protections verified")

        # 6. Full admin workflow: CREATE TABLE -> schema -> INDEX -> INSERT -> SELECT -> EXPLAIN -> row edit -> export -> status -> DROP
        st_ct, _, _, d_ct = req(
            base_url,
            "POST",
            "/api/ddl/apply",
            {"sql": "CREATE TABLE items (id INT8 PRIMARY KEY, name TEXT NOT NULL, qty INT4) MODE CACHE TTL 60 s"},
            admin_hdrs,
        )
        assert st_ct == 200, f"create table failed: {st_ct} {d_ct}"

        st_sc, _, _, sc_data = req(base_url, "GET", "/api/schema", headers={"Cookie": admin_cookie})
        assert st_sc == 200, f"schema failed: {st_sc} {sc_data}"
        tbl_names = [t["tablename"] for t in sc_data["tables"]]
        assert "items" in tbl_names, f"items missing in schema: {sc_data}"
        items_meta = [t for t in sc_data["tables"] if t["tablename"] == "items"][0]
        assert items_meta["mode"] == "CACHE" and int(items_meta["ttl_ms"]) == 60000 and items_meta["pk_column"] == "id"

        st_ix, _, _, d_ix = req(
            base_url,
            "POST",
            "/api/ddl/apply",
            {"sql": "CREATE INDEX idx_items_qty ON items (qty)"},
            admin_hdrs,
        )
        assert st_ix == 200, f"create index failed: {st_ix} {d_ix}"

        # Multi-statement insert
        st_ins, _, _, d_ins = req(
            base_url,
            "POST",
            "/api/query",
            {
                "sql": "INSERT INTO items (id, name, qty) VALUES (1, 'alpha', 10); INSERT INTO items (id, name, qty) VALUES (2, 'beta', 20); INSERT INTO items (id, name, qty) VALUES (3, 'gamma', 30);"
            },
            admin_hdrs,
        )
        assert st_ins == 200 and d_ins["stmt_count"] == 3, f"multi insert failed: {st_ins} {d_ins}"

        # Paged SELECT
        st_sel, _, _, d_sel = req(
            base_url,
            "POST",
            "/api/query",
            {"sql": "SELECT id, name, qty FROM items ORDER BY id", "page": 1, "page_size": 2},
            admin_hdrs,
        )
        assert st_sel == 200, f"select failed: {st_sel} {d_sel}"
        r_last = d_sel["results"][-1]
        assert r_last["total_rows"] == 3 and len(r_last["rows"]) == 2, f"paging wrong: {r_last}"

        # EXPLAIN + FastPath indicator
        st_ex, _, _, d_ex = req(
            base_url,
            "POST",
            "/api/explain",
            {"sql": "SELECT id, name FROM items WHERE id = 1"},
            admin_hdrs,
        )
        assert st_ex == 200 and d_ex["fastpath_eligible"] is True, f"explain fastpath failed: {d_ex}"

        # History populated
        st_hi, _, _, d_hi = req(base_url, "GET", "/api/history", headers={"Cookie": admin_cookie})
        assert st_hi == 200 and len(d_hi["history"]) >= 3, f"history empty: {d_hi}"

        # Export CSV & JSON
        st_csv, _, _, d_csv = req(
            base_url,
            "POST",
            "/api/export",
            {"format": "csv", "cols": r_last["cols"], "rows": r_last["rows"]},
            admin_hdrs,
        )
        assert st_csv == 200 and "alpha" in d_csv["content"], f"csv export failed: {d_csv}"
        st_jsn, _, _, d_jsn = req(
            base_url,
            "POST",
            "/api/export",
            {"format": "json", "cols": r_last["cols"], "rows": r_last["rows"]},
            admin_hdrs,
        )
        assert st_jsn == 200 and json.loads(d_jsn["content"])[0]["name"] == "alpha", f"json export failed: {d_jsn}"

        # Constraints introspection & ALTER TABLE ADD/DROP COLUMN structure editor
        assert len([c for c in sc_data["constraints"] if c["table_name"] == "items"]) >= 1, f"missing constraints: {sc_data}"
        assert req(base_url, "POST", "/api/ddl/apply", {"sql": "ALTER TABLE items ADD COLUMN note TEXT"}, admin_hdrs)[0] == 200
        assert req(base_url, "POST", "/api/ddl/apply", {"sql": "ALTER TABLE items DROP COLUMN note"}, admin_hdrs)[0] == 200

        # PK-guarded row preview & apply (INSERT + UPDATE + DELETE)
        st_pi, _, _, d_pi = req(
            base_url,
            "POST",
            "/api/table/preview-row-sql",
            {"table": "items", "op": "insert", "values": {"id": 99, "name": "temp", "qty": 5}},
            admin_hdrs,
        )
        assert st_pi == 200 and "INSERT INTO items" in d_pi["sql"], f"insert preview failed: {d_pi}"
        assert req(
            base_url,
            "POST",
            "/api/table/apply-row-sql",
            {"table": "items", "op": "insert", "values": {"id": 99, "name": "temp", "qty": 5}},
            admin_hdrs,
        )[0] == 200
        st_pv, _, _, d_pv = req(
            base_url,
            "POST",
            "/api/table/preview-row-sql",
            {"table": "items", "op": "update", "pk_col": "id", "pk_val": 2, "values": {"qty": 99}},
            admin_hdrs,
        )
        assert st_pv == 200 and "WHERE id = 2" in d_pv["sql"], f"preview failed: {d_pv}"
        st_ap, _, _, d_ap = req(
            base_url,
            "POST",
            "/api/table/apply-row-sql",
            {"table": "items", "op": "update", "pk_val": 2, "values": {"qty": 99}},
            admin_hdrs,
        )
        assert st_ap == 200, f"apply update failed: {d_ap}"
        st_pd, _, _, d_pd = req(
            base_url,
            "POST",
            "/api/table/preview-row-sql",
            {"table": "items", "op": "delete", "pk_col": "id", "pk_val": 99},
            admin_hdrs,
        )
        assert st_pd == 200 and "DELETE FROM items WHERE id = 99" in d_pd["sql"], f"delete preview failed: {d_pd}"
        assert req(
            base_url,
            "POST",
            "/api/table/apply-row-sql",
            {"table": "items", "op": "delete", "pk_val": 99},
            admin_hdrs,
        )[0] == 200

        # Verify updated row via /api/table/items/rows
        st_tr, _, _, d_tr = req(base_url, "GET", "/api/table/items/rows?page=1&page_size=10", headers={"Cookie": admin_cookie})
        assert st_tr == 200 and d_tr["total_rows"] == 3, f"table rows failed: {d_tr}"

        # Live status telemetry check
        st_st, _, _, d_st = req(base_url, "GET", "/api/status", headers={"Cookie": admin_cookie})
        assert st_st == 200, f"status failed: {st_st} {d_st}"
        srow = d_st["status"]
        assert int(srow["tables_count"]) >= 1 and int(srow["total_rows"]) == 3
        assert int(srow["wal_records"]) >= 1 and "page_cache_hit_rate" in srow and "bloom_skip_rate" in srow
        assert len(d_st["sessions"]) >= 1, f"expected live session in pg_stat_activity: {d_st}"

        # Cancel endpoint responds cleanly
        st_cn, _, _, d_cn = req(base_url, "POST", "/api/query/cancel", {}, admin_hdrs)
        assert st_cn == 200 and "canceled" in d_cn, f"cancel failed: {d_cn}"

        # Table without PK must reject PK-guarded row edit/delete preview & apply (400)
        assert req(
            base_url, "POST", "/api/ddl/apply", {"sql": "CREATE TABLE nopk (v TEXT)"}, admin_hdrs
        )[0] == 200
        st_np, _, _, d_np = req(
            base_url,
            "POST",
            "/api/table/preview-row-sql",
            {"table": "nopk", "op": "delete", "pk_val": "x"},
            admin_hdrs,
        )
        assert st_np == 400 and "PK guard" in str(d_np), f"expected PK guard 400, got {st_np} {d_np}"
        print("[OK] Full admin workflow (DDL/index/multi-stmt/paging/EXPLAIN/export/PK guard/status/cancel) verified")

        # 7. Cross-role isolation: editor (ys_editor) & analyst (ys_readonly)
        st_e, _, sc_e, d_e = req(
            base_url, "POST", "/api/auth/login", {"username": "editor", "password": "ysbase-editor-dev"}
        )
        assert st_e == 200 and d_e["role"] == "ys_editor"
        ed_cookie, _ = extract_cookie(sc_e, "ysbase_sid")
        ed_hdrs = {"Cookie": ed_cookie, "X-CSRF-Token": d_e["csrf_token"]}
        assert req(base_url, "POST", "/api/query", {"sql": "SELECT COUNT(*) AS c FROM items"}, ed_hdrs)[0] == 200
        assert req(base_url, "POST", "/api/query", {"sql": "INSERT INTO items (id, name, qty) VALUES (4, 'delta', 40)"}, ed_hdrs)[0] == 200
        # Editor MUST be denied DDL via BOTH /api/ddl/apply AND direct /api/query!
        assert req(base_url, "POST", "/api/ddl/apply", {"sql": "DROP TABLE items"}, ed_hdrs)[0] == 403
        st_ed_ddl, _, _, _ = req(base_url, "POST", "/api/query", {"sql": "DROP TABLE items"}, ed_hdrs)
        assert st_ed_ddl == 403, f"expected 403 when editor sends DDL via /api/query, got {st_ed_ddl}"
        print("[OK] Role 'ys_editor' isolation verified (DML allowed, DDL blocked via API & pgwire)")

        # Wait for analyst lockout to expire
        time.sleep(2.2)
        st_r, _, sc_r, d_r = req(
            base_url, "POST", "/api/auth/login", {"username": "analyst", "password": "ysbase-analyst-dev"}
        )
        assert st_r == 200 and d_r["role"] == "ys_readonly", f"analyst post-lockout login failed: {st_r} {d_r}"
        an_cookie, _ = extract_cookie(sc_r, "ysbase_sid")
        an_hdrs = {"Cookie": an_cookie, "X-CSRF-Token": d_r["csrf_token"]}
        assert req(base_url, "POST", "/api/query", {"sql": "SELECT id, name FROM items WHERE id = 1"}, an_hdrs)[0] == 200
        assert req(base_url, "POST", "/api/query", {"sql": "INSERT INTO items (id, name, qty) VALUES (9, 'bad', 1)"}, an_hdrs)[0] == 403
        assert req(base_url, "POST", "/api/query", {"sql": "DELETE FROM items WHERE id = 1"}, an_hdrs)[0] == 403
        assert req(base_url, "POST", "/api/table/apply-row-sql", {"table": "items", "op": "delete", "pk_val": 1}, an_hdrs)[0] == 403
        assert req(base_url, "POST", "/api/ddl/apply", {"sql": "DROP TABLE items"}, an_hdrs)[0] == 403
        assert req(base_url, "POST", "/api/query", {"sql": "SET role = 'ysbase'"}, an_hdrs)[0] == 403
        print("[OK] Role 'ys_readonly' isolation verified (SELECT allowed, DML/DDL/SET role blocked)")

        # Cleanup DDL + logout
        assert req(base_url, "POST", "/api/ddl/apply", {"sql": "DROP INDEX idx_items_qty"}, admin_hdrs)[0] == 200
        assert req(base_url, "POST", "/api/ddl/apply", {"sql": "DROP TABLE items"}, admin_hdrs)[0] == 200
        assert req(base_url, "POST", "/api/ddl/apply", {"sql": "DROP TABLE nopk"}, admin_hdrs)[0] == 200
        st_sc2, _, _, sc_data2 = req(base_url, "GET", "/api/schema", headers={"Cookie": admin_cookie})
        assert st_sc2 == 200 and len(sc_data2["tables"]) == 0
        assert req(base_url, "POST", "/api/auth/logout", {}, admin_hdrs)[0] == 200
        assert req(base_url, "GET", "/api/auth/me", headers={"Cookie": admin_cookie})[0] == 401
        print("[OK] Drop cleanup & logout invalidation verified")

        print("PHASE4_CONSOLE_E2E: PASS")
        return 0
    finally:
        if console_proc and console_proc.poll() is None:
            console_proc.terminate()
            try:
                console_proc.wait(timeout=3)
            except Exception:
                console_proc.kill()
        if db_proc.poll() is None:
            db_proc.terminate()
            try:
                db_proc.wait(timeout=3)
            except Exception:
                db_proc.kill()


if __name__ == "__main__":
    raise SystemExit(run_suite())
