#!/usr/bin/env python3
"""Run YSBASE Phase 3 6-driver matrix live against `ysbased serve`.

Drivers tested live (with zero skips when build/drv_cache + Docker are present):
  1. Spid3r db.matrix (loopback plaintext)
  2. psycopg (Python, loopback + raw pgwire v3 compliance suite)
  3. node-postgres `pg` (Node.js, loopback)
  4. psql (Docker postgres:16-alpine, TLS over host.docker.internal)
  5. pgx v5 (Docker golang:1.23-alpine, TLS over host.docker.internal)
  6. PostgreSQL JDBC 42.7.5 (Docker eclipse-temurin:21-jdk-alpine, TLS over host.docker.internal)
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
YSBASED = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")
DRV_CACHE = ROOT / "build" / "drv_cache"
TLS_P12 = ROOT / "build" / "driver_dev.p12"
TLS_PASS = "ysbase"


def find_spid3r() -> Path:
    """Locate the Spid3r binary (SPID3R_BIN env, sibling repo, CI checkout, or PATH)."""
    exe = "spid3r.exe" if os.name == "nt" else "spid3r"
    cands: list[Path] = []
    env = os.environ.get("SPID3R_BIN", "").strip()
    if env:
        cands.append(Path(env))
    cands.extend([
        ROOT / "spid3r-bin" / exe,
        ROOT.parent / "spid3r" / "target" / "release" / exe,
        ROOT / "spid3r-src" / "target" / "release" / exe,
        ROOT / "spid3r" / "target" / "release" / exe,
    ])
    which = shutil.which("spid3r")
    if which:
        cands.append(Path(which))
    for c in cands:
        if c.is_file():
            return c
    raise FileNotFoundError("spid3r binary not found; set SPID3R_BIN")


SPID3R = find_spid3r()


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def _find_openssl() -> str | None:
    found = shutil.which("openssl")
    if found:
        return found
    for cand in (
        Path(r"C:\Program Files\Git\usr\bin\openssl.exe"),
        Path(r"C:\Program Files\Git\mingw64\bin\openssl.exe"),
        Path(r"C:\Program Files\OpenSSL-Win64\bin\openssl.exe"),
    ):
        if cand.is_file():
            return str(cand)
    return None


def ensure_tls_cert() -> None:
    if TLS_P12.is_file():
        return
    openssl = _find_openssl()
    if openssl:
        import tempfile
        tmp = Path(tempfile.mkdtemp(prefix="ysbase_tls_"))
        key, crt = tmp / "drv.key", tmp / "drv.crt"
        subprocess.run(
            [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(crt),
             "-days", "7", "-subj", "/CN=localhost",
             "-addext", "subjectAltName=DNS:localhost,DNS:host.docker.internal,IP:127.0.0.1"],
            check=True, capture_output=True,
        )
        subprocess.run(
            [openssl, "pkcs12", "-export", "-out", str(TLS_P12), "-inkey", str(key), "-in", str(crt),
             "-passout", f"pass:{TLS_PASS}"],
            check=True, capture_output=True,
        )
        shutil.rmtree(tmp, ignore_errors=True)
        return
    cmd = [
        "docker", "run", "--rm", "-v", f"{ROOT}:/ysbase", "yamos-ci:local", "sh", "-c",
        "openssl req -x509 -newkey rsa:2048 -nodes -keyout /tmp/drv.key -out /tmp/drv.crt -days 7 "
        "-subj /CN=localhost -addext subjectAltName=DNS:localhost,DNS:host.docker.internal,IP:127.0.0.1 >/dev/null 2>&1 "
        "&& openssl pkcs12 -export -out /ysbase/build/driver_dev.p12 -inkey /tmp/drv.key -in /tmp/drv.crt "
        f"-passout pass:{TLS_PASS}",
    ]
    subprocess.run(cmd, check=True)


def main() -> int:
    if not YSBASED.is_file():
        print(f"ERROR: missing {YSBASED}")
        return 1

    ensure_tls_cert()
    port = free_port()
    local_addr = f"127.0.0.1:{port}"
    if sys.platform.startswith("linux"):
        docker_net_args = ["--network", "host"]
        docker_addr = local_addr
    else:
        docker_net_args = ["--add-host=host.docker.internal:host-gateway"]
        docker_addr = f"host.docker.internal:{port}"

    workers = 0
    if "--workers" in sys.argv:
        workers = int(sys.argv[sys.argv.index("--workers") + 1])
    serve_cmd = [
        str(YSBASED), "serve",
        "--listen", f"0.0.0.0:{port}",
        "--tls-cert", str(TLS_P12),
        "--tls-pass", TLS_PASS,
        "--allow-plaintext-loopback",
    ]
    if workers > 0:
        serve_cmd += ["--workers", str(workers)]
    srv = subprocess.Popen(
        serve_cmd,
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    try:
        assert srv.stdout is not None
        line = ""
        t0 = time.monotonic()
        while time.monotonic() - t0 < 10:
            line = srv.stdout.readline().strip()
            if line.startswith("YSBASE_LISTENING "):
                break
        if not line.startswith("YSBASE_LISTENING "):
            err = srv.stderr.read() if srv.stderr else ""
            raise RuntimeError(f"server failed to start: {line!r} stderr={err!r}")
        print(f"=== LIVE YSBASED SERVE ON {line.split(' ', 1)[1]} (TLS enabled, loopback plain allowed, workers={workers}) ===", flush=True)

        results: list[tuple[str, str]] = []
        failed = 0

        # 1. Spid3r db.matrix
        r_sp = subprocess.run(
            [str(SPID3R), "run", "--engine", "vm", "tests/drivers/driver_spid3r_db.matrix", local_addr],
            cwd=str(ROOT), capture_output=True, text=True, timeout=30,
        )
        if r_sp.returncode == 0 and "DRIVER_SPID3R_DB_OK" in r_sp.stdout:
            results.append(("spid3r db.matrix", "PASS"))
        else:
            results.append(("spid3r db.matrix", f"FAIL ({r_sp.stdout.strip()} | {r_sp.stderr.strip()})"))
            failed += 1

        # 2. Python raw pgwire v3 + psycopg
        py_env = os.environ.copy()
        py_dir = DRV_CACHE / "py"
        if py_dir.is_dir():
            py_env["PYTHONPATH"] = str(py_dir) + (os.pathsep + py_env["PYTHONPATH"] if py_env.get("PYTHONPATH") else "")
        py_env["YSBASE_SSLMODE"] = "disable"
        r_py = subprocess.run(
            [sys.executable, "tests/drivers/driver_pgwire_py.py", local_addr],
            cwd=str(ROOT), env=py_env, capture_output=True, text=True, timeout=30,
        )
        if r_py.returncode == 0 and "DRIVER_PYTHON_PGWIRE_OK" in r_py.stdout:
            results.append(("python pgwire v3", "PASS"))
            if "DRIVER_PSYCOPG_OK" in r_py.stdout:
                results.append(("psycopg", "PASS"))
            else:
                results.append(("psycopg", f"FAIL ({r_py.stdout.strip()} | {r_py.stderr.strip()})"))
                failed += 1
        else:
            results.append(("python pgwire v3", f"FAIL ({r_py.stdout.strip()} | {r_py.stderr.strip()})"))
            failed += 1

        # 3. Node.js node-postgres (`pg`)
        js_env = os.environ.copy()
        nm = DRV_CACHE / "node" / "node_modules"
        if nm.is_dir():
            js_env["NODE_PATH"] = str(nm)
        js_env["YSBASE_SSLMODE"] = "disable"
        r_js = subprocess.run(
            ["node", "tests/drivers/driver_node_pg.js", local_addr],
            cwd=str(ROOT), env=js_env, capture_output=True, text=True, timeout=30,
        )
        if r_js.returncode == 0 and "DRIVER_NODE_PG_OK" in r_js.stdout:
            results.append(("node-postgres (pg)", "PASS"))
        else:
            results.append(("node-postgres (pg)", f"FAIL ({r_js.stdout.strip()} | {r_js.stderr.strip()})"))
            failed += 1

        # 4. psql (Docker postgres:16-alpine over TLS)
        try:
            r_ps = subprocess.run(
                [
                    "docker", "run", "--rm",
                    *docker_net_args,
                    "-v", f"{ROOT}:/ysbase:ro",
                    "postgres:16-alpine",
                    "psql",
                    f"host={docker_addr.split(':')[0]} port={port} user=ysbase dbname=ysbase sslmode=require",
                    "-f", "/ysbase/tests/drivers/driver_psql.sql",
                ],
                capture_output=True, text=True, timeout=180,
            )
            if r_ps.returncode == 0:
                results.append(("psql (TLS)", "PASS"))
            else:
                results.append(("psql (TLS)", f"FAIL ({r_ps.stdout.strip()[-200:]} | {r_ps.stderr.strip()[-300:]})"))
                failed += 1
        except subprocess.TimeoutExpired:
            results.append(("psql (TLS)", "FAIL (timeout 180s)"))
            failed += 1

        # 5. Go pgx v5 (Docker golang:1.23-alpine over TLS, cached go mod volume)
        go_cache = DRV_CACHE / "go"
        go_cache.mkdir(parents=True, exist_ok=True)
        try:
            r_go = subprocess.run(
                [
                    "docker", "run", "--rm",
                    *docker_net_args,
                    "-v", f"{ROOT / 'tests' / 'drivers' / 'driver_pgx.go'}:/work/main.go:ro",
                    "-v", f"{go_cache}:/go/pkg/mod",
                    "-e", "YSBASE_SSLMODE=require",
                    "-w", "/work",
                    "golang:1.23-alpine",
                    "sh", "-c",
                    "go mod init ysbdrv >/dev/null 2>&1 && go get github.com/jackc/pgx/v5@v5.7.2 >/dev/null 2>&1 && go run main.go " + docker_addr,
                ],
                capture_output=True, text=True, timeout=180,
            )
            if r_go.returncode == 0 and "DRIVER_PGX_OK" in r_go.stdout:
                results.append(("pgx v5 (Go, TLS)", "PASS"))
            else:
                results.append(("pgx v5 (Go, TLS)", f"FAIL ({r_go.stdout.strip()[-200:]} | {r_go.stderr.strip()[-300:]})"))
                failed += 1
        except subprocess.TimeoutExpired:
            results.append(("pgx v5 (Go, TLS)", "FAIL (timeout 180s)"))
            failed += 1

        # 6. PostgreSQL JDBC (Docker eclipse-temurin:21-jdk-alpine over TLS)
        jdbc_jar = DRV_CACHE / "jdbc" / "postgresql.jar"
        try:
            r_jv = subprocess.run(
                [
                    "docker", "run", "--rm",
                    *docker_net_args,
                    "-v", f"{ROOT / 'tests' / 'drivers' / 'DriverJdbc.java'}:/work/DriverJdbc.java:ro",
                    "-v", f"{jdbc_jar}:/work/postgresql.jar:ro",
                    "-e", "YSBASE_SSLMODE=require",
                    "-w", "/work",
                    "eclipse-temurin:21-jdk-alpine",
                    "sh", "-c",
                    "javac -d /tmp DriverJdbc.java && java -cp /tmp:/work/postgresql.jar DriverJdbc " + docker_addr,
                ],
                capture_output=True, text=True, timeout=180,
            )
            if r_jv.returncode == 0 and "DRIVER_JDBC_OK" in r_jv.stdout:
                results.append(("JDBC (Java, TLS)", "PASS"))
            else:
                results.append(("JDBC (Java, TLS)", f"FAIL ({r_jv.stdout.strip()[-200:]} | {r_jv.stderr.strip()[-300:]})"))
                failed += 1
        except subprocess.TimeoutExpired:
            results.append(("JDBC (Java, TLS)", "FAIL (timeout 180s)"))
            failed += 1

        print("\n=== DRIVER MATRIX RESULTS ===", flush=True)
        for name, status in results:
            print(f"  {name:<22} : {status}", flush=True)
            if status != "PASS" and os.environ.get("GITHUB_ACTIONS") == "true":
                clean = status.replace("\r", " ").replace("\n", " ")[:300]
                print(f"::error title=driver_matrix::{name}: {clean}", flush=True)
        if failed > 0:
            srv.kill()
            try:
                so, se = srv.communicate(timeout=5)
            except Exception:
                so, se = "", ""
            srv_lines = [ln.strip() for ln in (so + "\n" + se).splitlines() if ln.strip() and not ln.startswith("YSBASE_LISTENING")]
            if srv_lines:
                print("\n=== YSBASED SERVER LOGS ===", flush=True)
                for ln in srv_lines[-20:]:
                    print(" ", ln, flush=True)
                if os.environ.get("GITHUB_ACTIONS") == "true":
                    joined = " | ".join(srv_lines[-6:])[:400]
                    print(f"::error title=driver_matrix_srv::{joined}", flush=True)
        return 1 if failed else 0
    finally:
        if srv.poll() is None:
            srv.kill()
            srv.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
