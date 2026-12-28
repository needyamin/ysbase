#!/usr/bin/env python3
"""M2-T3 COPY IN/OUT throughput harness: YSBASE vs PostgreSQL 16.

Both engines are driven by the SAME native Spid3r pgwire client binary
(build/ci/pgwire_copy_client.exe):
  in  : COPY bench_copy (id, v) FROM STDIN; client streams <rows> TSV lines
        ("<id>\\tval_<id>\\n") in CopyData chunks of <chunk_rows> lines, then CopyDone.
  out : COPY bench_copy TO STDOUT; client reads all CopyData until CopyDone.

Fairness disclosures (masterplan §6):
  - same host, same client binary, loopback TCP for both engines;
  - YSBASE: native build/ysbased.exe on host, table MODE CACHE, no TLS, no auth;
  - PostgreSQL 16: postgres:16-alpine container (shared_buffers=16MB, fsync=on),
    trust auth on loopback, port 127.0.0.1:15439; the host->container path crosses
    Docker Desktop port mapping, which inflates per-round-trip latency (the COPY
    stream itself is bulk, so the effect is smaller than for OLTP);
  - table is reset before every COPY IN run so each run loads <rows> into an empty table;
  - COPY OUT runs against a table seeded once with <rows>;
  - 5 runs per cell; report median / min / max; throughput is measured client-side
    (mono_ns around the COPY exchange, connection setup excluded).
  - informational PG16 native reference: psql \\copy inside the container with
    \\timing on (client process and server share the container; not strictly
    like-for-like with the host native client, shown for orientation only).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import statistics
import subprocess
import time
from pathlib import Path

import pgwire_read as base

ROOT = Path(__file__).resolve().parent.parent
CLIENT = ROOT / "build" / "ci" / "pgwire_copy_client.exe"
YSBASED = ROOT / "build" / "ysbased.exe"
OUT_DIR = ROOT / "docs" / "benchmarks" / "results" / "pgwire"
REPORT_PATH = ROOT / "docs" / "benchmarks" / "pgwire_copy.md"
PG_CONTAINER = "ysbase_m2_pg_copy"
PG_PORT = 15439


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def start_ysbase_copy() -> tuple[subprocess.Popen, str, int]:
    proc = subprocess.Popen(
        [str(YSBASED), "serve", "--listen", "127.0.0.1:0"],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
    )
    line = proc.stdout.readline().strip()
    if not line.startswith("YSBASE_LISTENING"):
        proc.kill()
        raise RuntimeError(f"ysbased failed to start: {line!r}")
    addr = line.split(" ", 1)[1]
    host, port_s = addr.rsplit(":", 1)
    port = int(port_s)
    s = base.pg_connect(host, port)
    assert base.pg_simple(s, "DROP TABLE IF EXISTS bench_copy")
    assert base.pg_simple(s, "CREATE TABLE bench_copy (id INT8 PRIMARY KEY, v TEXT) MODE CACHE")
    s.close()
    return proc, host, port


def reset_ysbase(host: str, port: int) -> None:
    s = base.pg_connect(host, port)
    ok1 = base.pg_simple(s, "DROP TABLE IF EXISTS bench_copy")
    ok2 = base.pg_simple(s, "CREATE TABLE bench_copy (id INT8 PRIMARY KEY, v TEXT) MODE CACHE")
    s.close()
    if not (ok1 and ok2):
        raise RuntimeError("ysbase bench_copy reset failed")


def start_pg_copy() -> tuple[str, int]:
    subprocess.run(["docker", "rm", "-f", PG_CONTAINER], capture_output=True)
    r = subprocess.run(
        [
            "docker", "run", "-d", "--name", PG_CONTAINER,
            "-e", "POSTGRES_HOST_AUTH_METHOD=trust",
            "-e", "POSTGRES_DB=bench",
            "-p", f"127.0.0.1:{PG_PORT}:5432",
            "postgres:16-alpine",
            "-c", "shared_buffers=16MB", "-c", "fsync=on", "-c", "max_connections=200",
        ],
        capture_output=True, text=True,
    )
    if r.returncode != 0:
        raise RuntimeError(f"docker run postgres failed: {r.stderr.strip()}")
    ready = False
    for _ in range(60):
        chk = subprocess.run(["docker", "exec", PG_CONTAINER, "pg_isready", "-U", "postgres"], capture_output=True)
        if chk.returncode == 0:
            ready = True
            break
        time.sleep(0.5)
    if not ready:
        raise RuntimeError("postgres:16-alpine did not become ready")
    seed = "DROP TABLE IF EXISTS bench_copy; CREATE TABLE bench_copy (id BIGINT PRIMARY KEY, v TEXT);"
    for _ in range(20):
        sr = subprocess.run(["docker", "exec", PG_CONTAINER, "psql", "-U", "postgres", "-d", "bench", "-c", seed], capture_output=True)
        if sr.returncode == 0:
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("failed to create postgres bench_copy")
    return "127.0.0.1", PG_PORT


def reset_pg() -> None:
    sr = subprocess.run(
        ["docker", "exec", PG_CONTAINER, "psql", "-U", "postgres", "-d", "bench", "-c", "TRUNCATE bench_copy"],
        capture_output=True, text=True,
    )
    if sr.returncode != 0:
        raise RuntimeError(f"pg truncate failed: {sr.stderr.strip()}")


def run_client(addr: str, user: str, db: str, mode: str, rows: int, chunk_rows: int, id_base: int) -> dict:
    t0 = time.perf_counter()
    try:
        p = subprocess.run(
            [str(CLIENT), addr, user, db, mode, str(rows), str(chunk_rows), str(id_base)],
            cwd=str(ROOT), capture_output=True, text=True, timeout=600,
        )
        rc, out, err, timed_out = p.returncode, p.stdout, p.stderr, False
    except subprocess.TimeoutExpired as ex:
        rc, out, err, timed_out = -9, (ex.stdout or "") if isinstance(ex.stdout, str) else "", "timeout", True
    wall = time.perf_counter() - t0
    res = {
        "rc": rc, "wall_s": round(wall, 3), "timeout": timed_out,
        "rows": 0, "bytes": 0, "elapsed_ms": 0.0, "rows_per_s": 0.0, "mb_per_s": 0.0,
        "cmd": "", "errors": -1, "stdout_tail": out.strip().splitlines()[-1] if out.strip() else "",
        "stderr_tail": err.strip()[-200:],
    }
    m = re.search(
        r"COPY_RESULT mode=(\w+) rows=(\d+) bytes=(\d+) elapsed_ms=([0-9.]+) rows_per_s=([0-9.]+) "
        r"mb_per_s=([0-9.]+) cmd=(.*?) errors=(\d+)", out,
    )
    if m:
        res.update({
            "rows": int(m.group(2)), "bytes": int(m.group(3)), "elapsed_ms": float(m.group(4)),
            "rows_per_s": float(m.group(5)), "mb_per_s": float(m.group(6)),
            "cmd": m.group(7), "errors": int(m.group(8)),
        })
    return res


def pg_native_psql_copy(mode: str, rows: int) -> dict | None:
    """Informational PG16 in-container psql \\copy reference (psql \\timing, ms)."""
    if mode == "in":
        gen = (
            "awk 'BEGIN{for(i=1;i<=%d;i++) printf \"%%d\\tval_%%d\\n\", i, i}' > /tmp/copy_in.tsv" % rows
        )
        subprocess.run(["docker", "exec", PG_CONTAINER, "sh", "-c", gen], capture_output=True)
        cmd = ["docker", "exec", PG_CONTAINER, "psql", "-U", "postgres", "-d", "bench", "-q",
               "-c", "TRUNCATE bench_copy", "-c", "\\timing on", "-c", "\\copy bench_copy FROM '/tmp/copy_in.tsv'"]
    else:
        cmd = ["docker", "exec", PG_CONTAINER, "psql", "-U", "postgres", "-d", "bench", "-q",
               "-c", "\\timing on", "-c", "\\copy bench_copy TO '/tmp/copy_out.tsv'"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    m = re.search(r"Time:\s*([0-9.]+)\s*ms", r.stdout + "\n" + r.stderr)
    if r.returncode != 0 or not m:
        return None
    ms = float(m.group(1))
    size = 0
    if mode == "in":
        st = subprocess.run(["docker", "exec", PG_CONTAINER, "stat", "-c", "%s", "/tmp/copy_in.tsv"], capture_output=True, text=True)
        if st.returncode == 0 and st.stdout.strip().isdigit():
            size = int(st.stdout.strip())
    dt_s = ms / 1000.0
    return {
        "mode": mode, "elapsed_ms": ms, "rows": rows, "bytes": size,
        "rows_per_s": round(rows / dt_s, 1) if dt_s > 0 else 0.0,
        "mb_per_s": round((size / 1048576.0) / dt_s, 3) if (dt_s > 0 and size) else None,
        "method": "psql \\copy in-container, \\timing on",
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--rows", type=int, default=200000)
    ap.add_argument("--chunk-rows", type=int, default=2000)
    ap.add_argument("--modes", default="in,out")
    ap.add_argument("--engines", default="ysbase,pg16")
    ap.add_argument("--no-psql-ref", action="store_true")
    ap.add_argument("--out", default=str(OUT_DIR))
    ap.add_argument("--report", default=str(REPORT_PATH))
    args = ap.parse_args()
    modes = [x.strip() for x in args.modes.split(",")]
    engines = [x.strip() for x in args.engines.split(",")]
    rows = args.rows
    chunk = args.chunk_rows

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = f"m2-copy-{utc_now().strftime('%Y%m%dT%H%M%SZ')}"

    ys_proc = None
    ys_host = ys_port = None
    pg_host = pg_port = None
    cells = []
    psql_ref = []
    try:
        if "ysbase" in engines:
            ys_proc, ys_host, ys_port = start_ysbase_copy()
            print(f"[ysbase] listening {ys_host}:{ys_port}, bench_copy created (MODE CACHE)", flush=True)
        if "pg16" in engines:
            pg_host, pg_port = start_pg_copy()
            print(f"[pg16] listening {pg_host}:{pg_port}, bench_copy created", flush=True)

        for eng in engines:
            addr = f"{ys_host}:{ys_port}" if eng == "ysbase" else f"{pg_host}:{pg_port}"
            user = "ysbase" if eng == "ysbase" else "postgres"
            db = "ysbase" if eng == "ysbase" else "bench"
            for mode in modes:
                # Seed for COPY OUT (once, untimed) or reset before each IN run.
                if mode == "out":
                    if eng == "ysbase":
                        reset_ysbase(ys_host, ys_port)
                    else:
                        reset_pg()
                    seed = run_client(addr, user, db, "in", rows, chunk, 1)
                    if seed["errors"] != 0 or seed["rows"] != rows:
                        raise RuntimeError(f"[{eng}] COPY OUT seed failed: {seed}")
                    print(f"  [{eng}] seeded bench_copy with {rows} rows for COPY OUT", flush=True)
                runs = []
                for ri in range(args.runs):
                    if mode == "in":
                        if eng == "ysbase":
                            reset_ysbase(ys_host, ys_port)
                        else:
                            reset_pg()
                    r = run_client(addr, user, db, mode, rows, chunk, 1)
                    runs.append(r)
                    print(
                        f"  [{eng}] copy-{mode} run {ri+1}/{args.runs}: {r['rows_per_s']:>12,.1f} rows/s  "
                        f"{r['mb_per_s']:>7.2f} MiB/s  elapsed={r['elapsed_ms']:.1f} ms  rows={r['rows']} err={r['errors']}",
                        flush=True,
                    )
                good = [x for x in runs if x["errors"] == 0 and x["rc"] == 0]
                rates = [x["rows_per_s"] for x in good]
                mbs = [x["mb_per_s"] for x in good]
                ms = [x["elapsed_ms"] for x in good]
                cell = {
                    "engine": eng, "mode": mode, "rows": rows, "chunk_rows": chunk,
                    "runs": args.runs, "ok_runs": len(good),
                    "rows_per_s_runs": [round(x, 1) for x in rates],
                    "rows_per_s_median": round(statistics.median(rates), 1) if rates else 0.0,
                    "rows_per_s_min": round(min(rates), 1) if rates else 0.0,
                    "rows_per_s_max": round(max(rates), 1) if rates else 0.0,
                    "mb_per_s_median": round(statistics.median(mbs), 3) if mbs else 0.0,
                    "mb_per_s_min": round(min(mbs), 3) if mbs else 0.0,
                    "mb_per_s_max": round(max(mbs), 3) if mbs else 0.0,
                    "elapsed_ms_median": round(statistics.median(ms), 1) if ms else 0.0,
                    "bytes_median": int(statistics.median([x["bytes"] for x in good])) if good else 0,
                    "errors_total": sum(max(x["errors"], 0) for x in runs),
                    "raw_runs": runs,
                }
                cells.append(cell)
                print(
                    f"== [{eng}] copy-{mode} MEDIAN {cell['rows_per_s_median']:,.1f} rows/s "
                    f"({cell['mb_per_s_median']:.2f} MiB/s), min {cell['rows_per_s_min']:,.1f}, max {cell['rows_per_s_max']:,.1f}, "
                    f"errors={cell['errors_total']}",
                    flush=True,
                )
        if not args.no_psql_ref and "pg16" in engines:
            for mode in modes:
                if mode == "in":
                    # seed for OUT reference later
                    pass
                ref = pg_native_psql_copy(mode, rows)
                if ref:
                    psql_ref.append(ref)
                    print(f"  [pg16-psql-ref] copy-{mode}: {ref['rows_per_s']:,.1f} rows/s ({ref['elapsed_ms']:.1f} ms)", flush=True)
    finally:
        if ys_proc is not None:
            ys_proc.terminate()
            try:
                ys_proc.wait(timeout=3)
            except Exception:
                ys_proc.kill()
        if "pg16" in engines:
            subprocess.run(["docker", "rm", "-f", PG_CONTAINER], capture_output=True)

    def get(eng, mode):
        for x in cells:
            if x["engine"] == eng and x["mode"] == mode:
                return x
        return None

    def pref(mode):
        for x in psql_ref:
            if x["mode"] == mode:
                return x
        return None

    aggregate = {
        "schema": "ysbase.benchmark.results/embedded/1",
        "run_id": run_id,
        "created_at_utc": utc_now().isoformat().replace("+00:00", "Z"),
        "suite": "m2_t3_copy_throughput",
        "transport": "loopback_tcp",
        "client": "build/ci/pgwire_copy_client.exe (same native client for both engines)",
        "workload": f"COPY bench_copy (id INT8/BIGINT PRIMARY KEY, v TEXT) IN/OUT, {rows} rows, CopyData chunk = {chunk} rows",
        "durability": "table reset before each COPY IN run; PG fsync=on, shared_buffers=16MB; YSBASE table MODE CACHE",
        "tls": "off (loopback, trust auth)",
        "runs": args.runs,
        "cells": cells,
        "pg16_psql_reference": psql_ref,
    }
    agg_path = out_dir / f"{run_id}.json"
    agg_path.write_text(json.dumps(aggregate, indent=2) + "\n", encoding="utf-8")
    (out_dir / "copy_latest.json").write_text(json.dumps(aggregate, indent=2) + "\n", encoding="utf-8")

    md = [
        "# YSBASE M2-T3 Report — COPY IN/OUT Throughput vs PostgreSQL 16 (loopback TCP)",
        "",
        f"- **Generated (UTC):** `{aggregate['created_at_utc']}` · **Run ID:** `{run_id}`",
        f"- **Artifact:** `docs/benchmarks/results/pgwire/{run_id}.json`",
        "- **Client:** same native Spid3r binary (`build/ci/pgwire_copy_client.exe`) for both engines; loopback TCP; trust auth; TLS off.",
        f"- **Workload:** `COPY bench_copy (id, v) FROM STDIN` / `COPY bench_copy TO STDOUT`, {rows:,} rows of `\"<id>\\tval_<id>\\n\"`, CopyData chunk = {chunk:,} rows. `in` starts from an empty table (table dropped/recreated or truncated before each run); `out` reads a table seeded once with {rows:,} rows.",
        "- **Setup:** YSBASE native `build/ysbased.exe serve` on host, table `MODE CACHE`; PostgreSQL 16 `postgres:16-alpine` container (`shared_buffers=16MB`, `fsync=on`), port 127.0.0.1:15439.",
        "- **Runs:** 5 per cell; median/min/max; throughput is client-side `mono_ns` around the COPY exchange (connection setup excluded).",
        "",
        "## Results (median of 5 runs)",
        "",
        "| Direction | Engine | Rows/s (min–max) | MiB/s (median) | Elapsed ms (median) | Errors |",
        "| :--- | :--- | ---: | ---: | ---: | ---: |",
    ]
    for mode in modes:
        for eng in engines:
            c = get(eng, mode)
            if not c:
                continue
            md.append(
                f"| COPY {mode.upper()} | {eng} | {c['rows_per_s_median']:,.1f} ({c['rows_per_s_min']:,.0f}–{c['rows_per_s_max']:,.0f}) | "
                f"{c['mb_per_s_median']:.2f} | {c['elapsed_ms_median']:.1f} | {c['errors_total']} |"
            )
    md.extend(["", "## Same-client ratio (YSBASE / PG16)", ""])
    for mode in modes:
        y = get("ysbase", mode)
        p = get("pg16", mode)
        if y and p and p["rows_per_s_median"]:
            md.append(f"- **COPY {mode.upper()}:** YSBASE {y['rows_per_s_median']:,.1f} rows/s vs PG16 same-client {p['rows_per_s_median']:,.1f} rows/s → **{y['rows_per_s_median'] / p['rows_per_s_median']:.2f}x**")
    if psql_ref:
        md.extend(["", "## Informational PG16 native reference (psql `\\copy` in-container, `\\timing on`)", "",
                   "| Direction | Rows/s | Elapsed ms | Method |", "| :--- | ---: | ---: | :--- |"])
        for r in psql_ref:
            md.append(f"| COPY {r['mode'].upper()} | {r['rows_per_s']:,.1f} | {r['elapsed_ms']:.1f} | {r['method']} |")
    md.extend([
        "",
        "## Honest notes",
        "",
        "- **Docker Desktop port mapping** adds per-round-trip latency to the PG16 same-client path. COPY is bulk-streamed, so the effect is smaller than for OLTP, but PG16 same-client numbers are still slightly penalised. The in-container psql `\\copy` reference is shown for orientation only: psql runs inside the same container as the server and reads/writes a local file, so it is not strictly like-for-like with the host native client streaming over TCP.",
        "- YSBASE COPY OUT streams: `CopyOutCursor` scans table slots in 256-row batches under the read lock and rows are packed into ≤32 KiB CopyData frames (previously the whole table was materialised by a SELECT, which hit the 4 MiB work_mem cap at ~32,832 rows, and each row was sent as its own CopyData message). Memory is O(batch); cancel flag and statement_timeout are still enforced every 256 slots. COPY IN applies rows one at a time through the regular INSERT executor under the table write lock (per-row statement build) — the main remaining optimisation target (tracked under M2-T2 zero-allocation pipeline).",
        "- COPY IN is atomic when not inside an explicit transaction: a mid-stream failure (bad row, constraint violation, client CopyFail, or I/O error) rolls back every row of the COPY and stray CopyData/CopyDone/CopyFail messages are dropped deterministically — verified by `tests/test_copy_recovery.matrix` (`COPY_RECOVERY_OK`).",
        "- Both engines are single-connection, single-threaded clients for this benchmark (C=1 per direction); concurrency scaling of COPY is not measured here.",
        "",
        "## Reproduce",
        "",
        "```bash",
        "spid3r build benchmarks/pgwire_copy_client.matrix --release -o build/ci/pgwire_copy_client.exe",
        "spid3r build src/main.matrix --release -o build/ysbased.exe",
        "python benchmarks/pgwire_copy.py --runs 5 --rows 200000 --chunk-rows 2000",
        "```",
        "",
    ])
    Path(args.report).write_text("\n".join(md), encoding="utf-8")
    print(f"\n[M2-T3] report: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
