#!/usr/bin/env python3
"""M4-T6 8-ORM/tool matrix live against `ysbased serve`.

ORMs / tools exercised (all with the same scenario: ORM-generated or explicit
DDL, INSERT x3, filtered+ordered SELECT, aggregate SUM, primary-key lookup,
UPDATE, transaction ROLLBACK, DELETE):
  1. SQLAlchemy 2.x (Python, psycopg 3, host loopback plaintext)
  2. Django 5/6 ORM (Python, psycopg 3, host loopback plaintext)
  3. Prisma Client 6 (Node.js, host loopback plaintext)
  4. TypeORM (Node.js, pg, host loopback plaintext)
  5. Sequelize 6 (Node.js, pg, host loopback plaintext)
  6. GORM v2 (Go, gorm.io/driver/postgres -> pgx, Docker golang:1.23-alpine, TLS)
  7. Hibernate ORM 6 (Java 21, pgjdbc, Docker maven image, TLS)
  8. Dapper 2 + Npgsql 8 (.NET 9, Docker dotnet/sdk:9.0, TLS)

Dependencies are cached under build/orm_cache (pip --target, npm, maven repo,
nuget packages, go module cache) so re-runs are offline-friendly.

Usage: python tools/run_orm_matrix.py [--only name1,name2] [--report PATH]
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
YSBASED = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")
if not YSBASED.is_file():
    YSBASED = ROOT / "build" / "ysbased"
TLS_P12 = ROOT / "build" / "driver_dev.p12"
TLS_PASS = "ysbase"
ORM_CACHE = ROOT / "build" / "orm_cache"
DRV_CACHE = ROOT / "build" / "drv_cache"
ORM_DIR = ROOT / "tests" / "orm"
REPORT_DEFAULT = ROOT / "docs" / "benchmarks" / "results" / "sql" / "m4_t6_orm_matrix.json"

ALL_ORMS = ["sqlalchemy", "django", "prisma", "typeorm", "sequelize", "gorm", "hibernate", "dapper"]


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class Server:
    def __init__(self):
        self.port = free_port()
        cmd = [
            str(YSBASED), "serve",
            "--listen", f"0.0.0.0:{self.port}",
            "--tls-cert", str(TLS_P12),
            "--tls-pass", TLS_PASS,
            "--allow-plaintext-loopback",
        ]
        self.proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def __enter__(self):
        assert self.proc.stdout is not None
        t0 = time.time()
        line = ""
        while time.time() - t0 < 15:
            line = self.proc.stdout.readline().strip()
            if line.startswith("YSBASE_LISTENING"):
                return self
        err = self.proc.stderr.read() if self.proc.stderr else ""
        raise RuntimeError(f"server did not start: {line!r} {err[:300]}")

    def __exit__(self, *exc):
        try:
            self.proc.kill()
            self.proc.wait(timeout=5)
        except Exception:  # noqa: BLE001
            pass


def run_cmd(cmd: list[str], env: dict | None = None, timeout: int = 120, cwd: Path | None = None) -> tuple[int, str]:
    try:
        r = subprocess.run(cmd, cwd=str(cwd or ROOT), env=env, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        return r.returncode, (r.stdout or "") + ("\n" + r.stderr if r.stderr else "")
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or "") if isinstance(e.stdout, str) else ""
        return 124, f"timeout after {timeout}s {out[-300:]}"


def py_env() -> dict:
    env = os.environ.copy()
    parts = [str(DRV_CACHE / "py"), str(ORM_CACHE / "py")]
    if env.get("PYTHONPATH"):
        parts.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(parts)
    env["YSBASE_SSLMODE"] = "disable"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def node_env(extra: dict | None = None) -> dict:
    env = os.environ.copy()
    env["NODE_PATH"] = str(ORM_CACHE / "node" / "node_modules")
    if extra:
        env.update(extra)
    return env


def docker(cmd: str, mounts: list[str], image: str = "golang:1.23-alpine",
           extra_args: list[str] | None = None, timeout: int = 300,
           envs: dict | None = None) -> tuple[int, str]:
    args = ["docker", "run", "--rm", "--add-host=host.docker.internal:host-gateway"]
    for m in mounts:
        args += ["-v", m]
    for k, v in (envs or {}).items():
        args += ["-e", f"{k}={v}"]
    args += extra_args or []
    args += [image, "sh", "-c", cmd]
    return run_cmd(args, timeout=timeout)


def orm_sqlalchemy(port: int) -> tuple[int, str]:
    url = f"postgresql+psycopg://ysbase@127.0.0.1:{port}/ysbase"
    return run_cmd([sys.executable, str(ORM_DIR / "orm_sqlalchemy.py"), url], env=py_env(), timeout=60)


def orm_django(port: int) -> tuple[int, str]:
    url = f"postgresql://ysbase@127.0.0.1:{port}/ysbase"
    return run_cmd([sys.executable, str(ORM_DIR / "orm_django.py"), url], env=py_env(), timeout=60)


def orm_prisma(port: int) -> tuple[int, str]:
    url = f"postgresql://ysbase@127.0.0.1:{port}/ysbase?schema=public&sslmode=disable"
    env = node_env({"DATABASE_URL": url})
    prisma_cli = ORM_CACHE / "node" / "node_modules" / "prisma" / "build" / "index.js"
    schema = ORM_DIR / "prisma" / "schema.prisma"
    rc, out = run_cmd(["node", str(prisma_cli), "generate", "--schema", str(schema)], env=env, timeout=180)
    if rc != 0:
        return rc, f"prisma generate failed: {out[-500:]}"
    rc, out = run_cmd(["node", str(prisma_cli), "db", "push", "--schema", str(schema), "--skip-generate", "--accept-data-loss"],
                      env=env, timeout=60)
    if rc != 0:
        return rc, f"prisma db push failed: {out[-600:]}"
    rc2, out2 = run_cmd(["node", str(ORM_DIR / "orm_prisma.js"), url], env=env, timeout=90)
    return rc2, out2 + ("\n[schema=db-push]" if rc2 == 0 else "")


def orm_typeorm(port: int) -> tuple[int, str]:
    url = f"postgresql://ysbase@127.0.0.1:{port}/ysbase"
    return run_cmd(["node", str(ORM_DIR / "orm_typeorm.js"), url], env=node_env(), timeout=90)


def orm_sequelize(port: int) -> tuple[int, str]:
    url = f"postgresql://ysbase@127.0.0.1:{port}/ysbase"
    return run_cmd(["node", str(ORM_DIR / "orm_sequelize.js"), url], env=node_env(), timeout=90)


def orm_gorm(port: int) -> tuple[int, str]:
    url = f"postgres://ysbase@host.docker.internal:{port}/ysbase?sslmode=require"
    cmd = (
        "mkdir -p /work && cp /src/main.go /work/ && cd /work && "
        "go mod init ormtest >/dev/null 2>&1; "
        "go get gorm.io/gorm@v1.25.12 gorm.io/driver/postgres@v1.5.11 >/tmp/get.log 2>&1 || { cat /tmp/get.log; exit 1; }; "
        f"go run main.go '{url}'"
    )
    return docker(cmd, [
        f"{ORM_DIR / 'orm_gorm' / 'main.go'}:/src/main.go:ro",
        f"{DRV_CACHE / 'go'}:/go/pkg/mod",
    ], extra_args=["-e", "GOPROXY=https://proxy.golang.org,direct", "-e", "GOSUMDB=sum.golang.org",
                   "-e", "CGO_ENABLED=0"], image="golang:1.23-alpine", timeout=420, envs={"GOTOOLCHAIN": "local"})


def orm_hibernate(port: int) -> tuple[int, str]:
    url = f"jdbc:postgresql://host.docker.internal:{port}/ysbase?sslmode=require"
    (ORM_CACHE / "m2").mkdir(parents=True, exist_ok=True)
    cmd = f'mvn -q -B -DskipTests compile exec:java -Dexec.args="{url}"'
    return docker(cmd, [
        f"{ORM_DIR / 'orm_hibernate'}:/work",
        f"{ORM_CACHE / 'm2'}:/root/.m2",
    ], extra_args=["-w", "/work"], image="maven:3.9-eclipse-temurin-21-alpine", timeout=600)


def orm_dapper(port: int) -> tuple[int, str]:
    cs = (f"Host=host.docker.internal;Port={port};Username=ysbase;Database=ysbase;"
          "SSL Mode=Require;Trust Server Certificate=true;No Reset On Close=true")
    (ORM_CACHE / "nuget").mkdir(parents=True, exist_ok=True)
    cmd = f"cd /src && dotnet run -c Release -- '{cs}'"
    return docker(cmd, [
        f"{ORM_DIR / 'orm_dapper'}:/src",
        f"{ORM_CACHE / 'nuget'}:/root/.nuget/packages",
    ], image="mcr.microsoft.com/dotnet/sdk:9.0", envs={"DOTNET_CLI_TELEMETRY_OPTOUT": "1", "DOTNET_NOLOGO": "1"}, timeout=600)


RUNNERS = {
    "sqlalchemy": (orm_sqlalchemy, "Python / psycopg 3", "loopback-plaintext", "create_all"),
    "django": (orm_django, "Python / psycopg 3", "loopback-plaintext", "schema_editor"),
    "prisma": (orm_prisma, "Node.js", "loopback-plaintext", "db push"),
    "typeorm": (orm_typeorm, "Node.js / pg", "loopback-plaintext", "synchronize"),
    "sequelize": (orm_sequelize, "Node.js / pg", "loopback-plaintext", "sync"),
    "gorm": (orm_gorm, "Go / pgx", "TLS", "AutoMigrate"),
    "hibernate": (orm_hibernate, "Java 21 / pgjdbc", "TLS", "hbm2ddl create"),
    "dapper": (orm_dapper, ".NET 9 / Npgsql", "TLS", "explicit DDL"),
}

VERSIONS = {
    "sqlalchemy": "SQLAlchemy 2.1.10",
    "django": "Django 6.1.4",
    "prisma": "Prisma Client 6.19.0",
    "typeorm": "TypeORM 1.1.4",
    "sequelize": "Sequelize 6.37.8",
    "gorm": "GORM v1.25.12 / driver/postgres v1.5.11",
    "hibernate": "Hibernate ORM 6.6.4.Final / pgjdbc 42.7.5",
    "dapper": "Dapper 2.1.35 / Npgsql 8.0.6",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    ap.add_argument("--report", default=str(REPORT_DEFAULT))
    args = ap.parse_args()
    names = [n.strip() for n in args.only.split(",") if n.strip()] or ALL_ORMS

    if not YSBASED.is_file():
        print(f"ERROR: missing {YSBASED}")
        return 1
    if not TLS_P12.is_file():
        print(f"ERROR: missing {TLS_P12} (run tools/run_driver_matrix.py once to create it)")
        return 1

    results: list[dict] = []
    with Server() as srv:
        print(f"=== ORM MATRIX against ysbased serve (port {srv.port}, TLS + loopback plaintext) ===", flush=True)
        for name in names:
            fn, stack, transport, schema = RUNNERS[name]
            t0 = time.time()
            rc, out = fn(srv.port)
            dur = round(time.time() - t0, 1)
            marker = f"ORM_{name.upper()}_OK"
            passed = rc == 0 and marker in out
            tail = "\n".join(l for l in out.strip().splitlines() if l.strip())[-700:]
            results.append({
                "orm": name,
                "status": "PASS" if passed else "FAIL",
                "version": VERSIONS[name],
                "stack": stack,
                "transport": transport,
                "schema_creation": schema,
                "duration_s": dur,
                "detail": tail if not passed else (f"{marker} " + tail.split(marker)[-1].strip()).strip(),
            })
            print(f"  {name:<11} {'PASS' if passed else 'FAIL'}  ({dur}s)  {results[-1]['detail'][:160].replace(chr(10), ' | ')}",
                  flush=True)

    passed_n = sum(1 for r in results if r["status"] == "PASS")
    report = {
        "task": "m4-t6",
        "kind": "orm_tool_matrix",
        "server": "ysbased serve (TLS + loopback plaintext)",
        "scenario": [
            "schema creation (ORM DDL generation where the tool provides it; explicit DDL for micro-ORM Dapper)",
            "INSERT 3 rows", "SELECT WHERE active=true ORDER BY id", "aggregate SUM(qty)",
            "primary-key lookup", "UPDATE row 1", "transaction INSERT then ROLLBACK (row absent)",
            "DELETE row 2",
        ],
        "total": len(results),
        "passed": passed_n,
        "failed": len(results) - passed_n,
        "orms": results,
    }
    rp = Path(args.report)
    rp.parent.mkdir(parents=True, exist_ok=True)
    rp.write_text(json.dumps(report, indent=2), encoding="utf-8", newline="\n")
    print(f"\nORM MATRIX: {passed_n}/{len(results)} PASS -> {rp}")
    if passed_n == len(results):
        print("ORM_MATRIX_OK")
        return 0
    print("ORM_MATRIX_PARTIAL")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
