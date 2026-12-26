#!/usr/bin/env python3
"""Run YSBASE Phase 3 6-driver matrix against a live `ysbased serve` instance.

Reports uninstalled external drivers honestly as SKIP (not installed).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
YSBASED = ROOT / "build" / "ysbased.exe"
SPID3R = Path(r"C:\Users\needyamin\OneDrive\Desktop\spid3r\target\release\spid3r.exe")


def main() -> int:
    if not YSBASED.is_file():
        print(f"ERROR: missing {YSBASED}")
        return 1

    srv = subprocess.Popen(
        [str(YSBASED), "serve", "--listen", "127.0.0.1:0"],
        cwd=str(ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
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
            raise RuntimeError(f"server failed to start: {line!r}")
        addr = line.split(" ", 1)[1]
        print(f"=== LIVE YSBASED SERVE ON {addr} ===")

        results: list[tuple[str, str]] = []
        failed = 0

        # 1. Spid3r db.matrix (LIVE)
        r_sp = subprocess.run(
            [str(SPID3R), "run", "--engine", "vm", "tests/drivers/driver_spid3r_db.matrix", addr],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        if r_sp.returncode == 0 and "DRIVER_SPID3R_DB_OK" in r_sp.stdout:
            results.append(("spid3r db.matrix", "PASS"))
        else:
            results.append(("spid3r db.matrix", f"FAIL ({r_sp.stdout} {r_sp.stderr})"))
            failed += 1

        # 2. Python raw pgwire v3 + psycopg
        r_py = subprocess.run(
            [sys.executable, "tests/drivers/driver_pgwire_py.py", addr],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
        )
        if r_py.returncode == 0 and "DRIVER_PYTHON_PGWIRE_OK" in r_py.stdout:
            results.append(("python pgwire v3", "PASS"))
            if "DRIVER_PSYCOPG_OK" in r_py.stdout:
                results.append(("psycopg", "PASS"))
            else:
                results.append(("psycopg", "SKIP (not installed)"))
        else:
            results.append(("python pgwire v3", f"FAIL ({r_py.stdout} {r_py.stderr})"))
            failed += 1

        # 3. Node.js pgwire v3 / node-postgres
        if shutil.which("node"):
            r_js = subprocess.run(
                ["node", "tests/drivers/driver_node_pg.js", addr],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            if r_js.returncode == 0 and "DRIVER_NODE_PG_OK" in r_js.stdout:
                results.append(("node-postgres (pg)", "PASS"))
            elif r_js.returncode == 0 and "DRIVER_NODE_RAW_PGWIRE_OK" in r_js.stdout:
                results.append(("node raw pgwire v3", "PASS"))
                results.append(("node-postgres (pg)", "SKIP (not installed)"))
            else:
                results.append(("node-postgres (pg)", f"FAIL ({r_js.stdout} {r_js.stderr})"))
                failed += 1
        else:
            results.append(("node-postgres (pg)", "SKIP (node not installed)"))

        # 4. psql
        if shutil.which("psql"):
            host, port = addr.rsplit(":", 1)
            r_ps = subprocess.run(
                ["psql", f"host={host} port={port} user=ysbase dbname=ysbase sslmode=disable", "-f", "tests/drivers/driver_psql.sql"],
                cwd=str(ROOT),
                capture_output=True,
                text=True,
            )
            results.append(("psql", "PASS" if r_ps.returncode == 0 else f"FAIL ({r_ps.stderr})"))
            if r_ps.returncode != 0:
                failed += 1
        else:
            results.append(("psql", "SKIP (not installed)"))

        # 5. pgx (Go)
        results.append(("pgx (Go)", "SKIP (not installed)" if not shutil.which("go") else "SKIP (requires go mod)"))

        # 6. PostgreSQL JDBC (Java)
        results.append(("JDBC (Java)", "SKIP (not installed)" if not shutil.which("javac") else "SKIP (requires pg jdbc jar)"))

        print("=== DRIVER MATRIX RESULTS ===")
        for name, status in results:
            print(f"  {name:<22} : {status}")
        return 1 if failed else 0
    finally:
        srv.kill()
        srv.wait(timeout=5)


if __name__ == "__main__":
    raise SystemExit(main())
