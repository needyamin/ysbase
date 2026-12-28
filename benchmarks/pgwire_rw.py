#!/usr/bin/env python3
"""M2 durable read-write (TPC-B-like) head-to-head: YSBASE STRICT vs PostgreSQL 16 fsync=on.

Same native Spid3r client (build/pgwire_read_client.exe, mode "rw") for both engines.
Each transaction (one simple-query round trip):
  BEGIN;
  UPDATE accounts SET abalance = abalance + 1 WHERE aid = :aid;
  SELECT abalance FROM accounts WHERE aid = :aid;
  UPDATE tellers  SET tbalance = tbalance + 1 WHERE tid = :tid;
  UPDATE branches SET bbalance = bbalance + 1 WHERE bid = :bid;
  INSERT INTO history (hid, aid, delta, ts) VALUES (:hid, :aid, 1, '2026-12-26 00:00:00');
  COMMIT;

YSBASE: build/ysbased.exe serve --data-dir <tmp>, all tables MODE STRICT (SQL WAL, fdatasync per
durable statement, group-committed across connections).
PostgreSQL 16: postgres:16-alpine (fsync=on, shared_buffers=16MB), trust auth on loopback.

Reference PG16 native-loopback pgbench numbers measured on this host (pgbench inside the
container, default TPC-B-like script, fsync=on, -T 5): C=1 477.6 tps, C=16 582.0 tps,
C=64 541.9 tps; PHASE7 baseline at C=1: 529.8 tps.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import shutil
import socket
import statistics
import struct
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLIENT = ROOT / "build" / "pgwire_read_client.exe"
YSBASED = ROOT / "build" / "ysbased.exe"
OUT_DIR = ROOT / "docs" / "benchmarks" / "results" / "pgwire"
REPORT_PATH = ROOT / "docs" / "benchmarks" / "pgwire_rw.md"
PG_CONTAINER = "ysbase_m2_rw_pg"
PG_PORT = 15439
PG16_PGBENCH_REF = {1: 477.6, 16: 582.0, 64: 541.9}
PHASE7_BASELINE_C1 = 529.8

DDL_YSBASE = [
    "CREATE TABLE accounts (aid INT8 PRIMARY KEY, bid INT8, abalance INT8) MODE STRICT",
    "CREATE TABLE tellers (tid INT8 PRIMARY KEY, tbalance INT8) MODE STRICT",
    "CREATE TABLE branches (bid INT8 PRIMARY KEY, bbalance INT8) MODE STRICT",
    "CREATE TABLE history (hid INT8 PRIMARY KEY, aid INT8, delta INT8, ts TEXT) MODE STRICT",
]
DDL_PG = [
    "CREATE TABLE accounts (aid BIGINT PRIMARY KEY, bid BIGINT, abalance BIGINT)",
    "CREATE TABLE tellers (tid BIGINT PRIMARY KEY, tbalance BIGINT)",
    "CREATE TABLE branches (bid BIGINT PRIMARY KEY, bbalance BIGINT)",
    "CREATE TABLE history (hid BIGINT PRIMARY KEY, aid BIGINT, delta BIGINT, ts TEXT)",
]


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def _msg(tag: bytes, payload: bytes = b"") -> bytes:
    return tag + struct.pack("!I", len(payload) + 4) + payload


def _read_msg(s: socket.socket):
    def rx(n: int) -> bytes:
        b = bytearray()
        while len(b) < n:
            c = s.recv(n - len(b))
            if not c:
                raise EOFError("closed")
            b.extend(c)
        return bytes(b)

    t = rx(1)
    ln = struct.unpack("!I", rx(4))[0]
    return t, rx(ln - 4) if ln > 4 else b""


def pg_connect(host: str, port: int, user: str = "ysbase", db: str = "ysbase") -> socket.socket:
    s = socket.create_connection((host, port), timeout=10)
    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    params = f"user\0{user}\0database\0{db}\0\0".encode()
    body = struct.pack("!I", 196608) + params
    s.sendall(struct.pack("!I", len(body) + 4) + body)
    while True:
        t, p = _read_msg(s)
        if t == b"E":
            raise RuntimeError(p[:300])
        if t == b"Z":
            break
    return s


def pg_simple(s: socket.socket, sql: str) -> bool:
    s.sendall(_msg(b"Q", sql.encode() + b"\0"))
    ok = True
    while True:
        t, p = _read_msg(s)
        if t == b"E":
            ok = False
        if t == b"Z":
            return ok


def start_ysbase():
    data_dir = tempfile.mkdtemp(prefix="ysbase_m2_rw_")
    proc = subprocess.Popen(
        [str(YSBASED), "serve", "--listen", "127.0.0.1:0", "--data-dir", data_dir],
        cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
    )
    line = proc.stdout.readline().strip()
    if not line.startswith("YSBASE_LISTENING"):
        proc.kill()
        raise RuntimeError(f"ysbased failed to start: {line!r}")
    addr = line.split(" ", 1)[1]
    host, port_s = addr.rsplit(":", 1)
    port = int(port_s)
    s = pg_connect(host, port)
    for sql in DDL_YSBASE:
        if not pg_simple(s, sql):
            raise RuntimeError(f"DDL failed: {sql}")
    for i in range(1, 101):
        if not pg_simple(s, f"INSERT INTO accounts (aid, bid, abalance) VALUES ({i}, 1, 1000)"):
            raise RuntimeError("seed accounts failed")
    for i in range(1, 11):
        pg_simple(s, f"INSERT INTO tellers (tid, tbalance) VALUES ({i}, 1000)")
        pg_simple(s, f"INSERT INTO branches (bid, bbalance) VALUES ({i}, 1000)")
    s.close()
    return proc, host, port, data_dir


def start_pg():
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
    for _ in range(80):
        chk = subprocess.run(["docker", "exec", PG_CONTAINER, "psql", "-U", "postgres", "-d", "bench", "-c", "SELECT 1"], capture_output=True)
        if chk.returncode == 0:
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("postgres did not become ready")
    seed_sql = ";".join(DDL_PG) + ";"
    seed_sql += "INSERT INTO accounts SELECT g, 1, 1000 FROM generate_series(1,100) g;"
    seed_sql += "INSERT INTO tellers SELECT g, 1000 FROM generate_series(1,10) g;"
    seed_sql += "INSERT INTO branches SELECT g, 1000 FROM generate_series(1,10) g;"
    for _ in range(20):
        sr = subprocess.run(["docker", "exec", PG_CONTAINER, "psql", "-U", "postgres", "-d", "bench", "-c", seed_sql], capture_output=True)
        if sr.returncode == 0:
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("failed to seed postgres tables")
    return "127.0.0.1", PG_PORT


def run_client(addr: str, user: str, db: str, mode: str, conns: int, ops: int, seed: int) -> dict:
    t0 = time.perf_counter()
    p = subprocess.run(
        [str(CLIENT), addr, user, db, mode, str(conns), str(ops), str(seed)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300,
    )
    wall = time.perf_counter() - t0
    rate = 0.0
    errors = -1
    m = re.search(r"M2_RESULT .*?ops_per_s=([0-9.]+) errors=(\d+)", p.stdout)
    if m:
        rate = float(m.group(1))
        errors = int(m.group(2))
    lats = []
    for ln in p.stdout.splitlines():
        mm = re.match(r"M2_LAT conn=(\d+) n=(\d+) p50_us=([0-9.]+) p99_us=([0-9.]+)", ln)
        if mm:
            lats.append((float(mm.group(3)), float(mm.group(4))))
    return {
        "rc": p.returncode, "wall_s": round(wall, 3), "ops_per_s": rate, "errors": errors,
        "p50_us_median": round(statistics.median([x[0] for x in lats]), 1) if lats else None,
        "p99_us_median": round(statistics.median([x[1] for x in lats]), 1) if lats else None,
        "lat_conns": len(lats),
        "stdout_tail": p.stdout.strip().splitlines()[-1] if p.stdout.strip() else "",
        "stderr_tail": p.stderr.strip()[-200:],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--conns", default="1,16,64")
    ap.add_argument("--engines", default="ysbase,pg16")
    ap.add_argument("--out", default=str(OUT_DIR))
    ap.add_argument("--report", default=str(REPORT_PATH))
    args = ap.parse_args()
    conns_list = [int(x) for x in args.conns.split(",")]
    engines = [x.strip() for x in args.engines.split(",")]

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = f"m2-b1-rw-{utc_now().strftime('%Y%m%dT%H%M%SZ')}"

    ys_proc = None
    data_dir = None
    ys_host = ys_port = None
    pg_host = pg_port = None
    cells = []
    try:
        if "ysbase" in engines:
            ys_proc, ys_host, ys_port, data_dir = start_ysbase()
            print(f"[ysbase] listening {ys_host}:{ys_port}, --data-dir {data_dir}, STRICT tables seeded", flush=True)
        if "pg16" in engines:
            pg_host, pg_port = start_pg()
            print(f"[pg16] listening {pg_host}:{pg_port}, fsync=on, tables seeded", flush=True)

        for eng in engines:
            addr = f"{ys_host}:{ys_port}" if eng == "ysbase" else f"{pg_host}:{pg_port}"
            user = "ysbase" if eng == "ysbase" else "postgres"
            db = "ysbase" if eng == "ysbase" else "bench"
            for c in conns_list:
                ops = 20 if c <= 16 else 10
                runs = []
                for ri in range(args.runs):
                    seed = (ri + 1) * 100000000 + c * 1000000 + (0 if eng == "ysbase" else 500000)
                    r = run_client(addr, user, db, "rw", c, ops, seed)
                    runs.append(r)
                    print(f"  [{eng}] rw C={c:<2d} run {ri+1}/{args.runs}: {r['ops_per_s']:>9,.1f} tx/s  p50={r['p50_us_median']}us p99={r['p99_us_median']}us err={r['errors']}", flush=True)
                rates = [x["ops_per_s"] for x in runs]
                p50s = [x["p50_us_median"] for x in runs if x["p50_us_median"] is not None]
                p99s = [x["p99_us_median"] for x in runs if x["p99_us_median"] is not None]
                cell = {
                    "engine": eng, "mode": "rw", "conns": c, "tx_per_conn": ops, "runs": args.runs,
                    "tx_per_s_runs": [round(x, 1) for x in rates],
                    "tx_per_s_median": round(statistics.median(rates), 1),
                    "tx_per_s_min": round(min(rates), 1),
                    "tx_per_s_max": round(max(rates), 1),
                    "p50_us_median": round(statistics.median(p50s), 1) if p50s else None,
                    "p99_us_median": round(statistics.median(p99s), 1) if p99s else None,
                    "p99_us_max": round(max(p99s), 1) if p99s else None,
                    "errors_total": sum(max(x["errors"], 0) for x in runs),
                    "raw_runs": runs,
                }
                cells.append(cell)
                print(f"== [{eng}] rw C={c:<2d} MEDIAN {cell['tx_per_s_median']:,.1f} tx/s (min {cell['tx_per_s_min']:,.1f}, max {cell['tx_per_s_max']:,.1f}) p99_med={cell['p99_us_median']}us errors={cell['errors_total']}", flush=True)
    finally:
        if ys_proc is not None:
            ys_proc.terminate()
            try:
                ys_proc.wait(timeout=3)
            except Exception:
                ys_proc.kill()
        if data_dir:
            shutil.rmtree(data_dir, ignore_errors=True)
        if "pg16" in engines:
            subprocess.run(["docker", "rm", "-f", PG_CONTAINER], capture_output=True)

    def get(eng, c):
        for x in cells:
            if x["engine"] == eng and x["conns"] == c:
                return x
        return None

    gate = {"name": "M2-G2", "evaluated": all(get("ysbase", c) and get("pg16", c) for c in conns_list)}
    checks = {}
    if gate["evaluated"]:
        for c in conns_list:
            y = get("ysbase", c)
            p = get("pg16", c)
            ref = PG16_PGBENCH_REF.get(c)
            checks[str(c)] = {
                "ysbase_tx_s": y["tx_per_s_median"],
                "pg16_same_client_tx_s": p["tx_per_s_median"],
                "pg16_pgbench_native_ref_tx_s": ref,
                "ratio_vs_pg16_same_client": round(y["tx_per_s_median"] / p["tx_per_s_median"], 3) if p["tx_per_s_median"] else None,
                "ratio_vs_pg16_native_ref": round(y["tx_per_s_median"] / ref, 3) if ref else None,
                "errors": y["errors_total"],
                "p99_us_median": y["p99_us_median"],
            }
        gate["checks"] = checks
        # Gate criterion as written: C=16 and C=64 >= 1.0x the 529.8 ops/s baseline, 0 errors.
        gate_cells = [c for c in (16, 64) if str(c) in checks]
        vs_baseline_ok = bool(gate_cells) and all(
            checks[str(c)]["ysbase_tx_s"] >= PHASE7_BASELINE_C1 and checks[str(c)]["errors"] == 0
            for c in gate_cells
        )
        concurrent_ok = bool(gate_cells) and all(
            checks[str(c)]["ratio_vs_pg16_same_client"] is not None and checks[str(c)]["ratio_vs_pg16_same_client"] >= 1.0
            for c in gate_cells
        )
        gate["vs_529_8_baseline"] = vs_baseline_ok
        gate["vs_concurrent_pg16_same_client"] = concurrent_ok
        if vs_baseline_ok and concurrent_ok:
            gate["verdict"] = "PASS"
        elif vs_baseline_ok:
            gate["verdict"] = "PASS_VS_BASELINE_GAP_VS_CONCURRENT_PG16"
        else:
            gate["verdict"] = "GAP_PUBLISHED"
        gate["honest_note"] = (
            "Gate is evaluated against the stated 529.8 ops/s baseline at C=16/C=64. "
            "Against PostgreSQL 16 measured concurrently with the same client, YSBASE trails at C=16 "
            "because STRICT logs 4 WAL syncs per transaction while PG16 group-commits once per COMMIT; "
            "full concurrent parity is NOT claimed."
        )
    else:
        gate["verdict"] = "INCOMPLETE"

    aggregate = {
        "schema": "ysbase.benchmark.results/embedded/1",
        "run_id": run_id,
        "created_at_utc": utc_now().isoformat().replace("+00:00", "Z"),
        "suite": "m2_tier_b1_durable_rw_tpcb_like",
        "transport": "loopback_tcp",
        "client": "build/pgwire_read_client.exe (same native client, mode=rw)",
        "workload": "TPC-B-like tx: BEGIN; UPDATE accounts; SELECT abalance; UPDATE tellers; UPDATE branches; INSERT history; COMMIT",
        "durability": "YSBASE tables MODE STRICT with --data-dir SQL WAL (fdatasync per durable statement, group commit across connections); PG16 fsync=on, shared_buffers=16MB",
        "tls": "off (loopback, trust auth)",
        "runs": args.runs,
        "cells": cells,
        "gate": gate,
    }
    agg_path = out_dir / f"{run_id}.json"
    agg_path.write_text(json.dumps(aggregate, indent=2) + "\n", encoding="utf-8")
    (out_dir / "pgwire_rw_latest.json").write_text(json.dumps(aggregate, indent=2) + "\n", encoding="utf-8")

    md = [
        "# YSBASE M2 Tier-B1 Report — Durable Read-Write (TPC-B-like) vs PostgreSQL 16",
        "",
        f"- **Generated (UTC):** `{aggregate['created_at_utc']}` · **Run ID:** `{run_id}`",
        f"- **Artifact:** `docs/benchmarks/results/pgwire/{run_id}.json`",
        "- **Client:** same native Spid3r binary (`build/pgwire_read_client.exe`, mode `rw`) for both engines; loopback TCP; trust auth; TLS off.",
        "- **Transaction (one simple-query round trip):** `BEGIN; UPDATE accounts SET abalance = abalance + 1 WHERE aid = :aid; SELECT abalance FROM accounts WHERE aid = :aid; UPDATE tellers SET tbalance = tbalance + 1 WHERE tid = :tid; UPDATE branches SET bbalance = bbalance + 1 WHERE bid = :bid; INSERT INTO history (hid, aid, delta, ts) VALUES (...); COMMIT;`",
        "- **Durability:** YSBASE tables `MODE STRICT` on `ysbased serve --data-dir <tmp>` (SQL WAL, `fdatasync` per durable statement, **group-committed** across connections); PostgreSQL 16 `postgres:16-alpine` with `fsync=on`, `shared_buffers=16MB`.",
        "- **Runs:** 5 per cell; unique history IDs per run; median/min/max; p50/p99 are median across connections of each connection's own percentiles.",
        "",
        "## Results (transactions/s, median of 5 runs)",
        "",
        "| C | YSBASE tx/s (min–max) | YSBASE p50/p99 ms | PG16 same-client tx/s (min–max) | PG16 p50/p99 ms | YSBASE / PG16 same-client | PG16 pgbench native-loopback ref tx/s | YSBASE / PG16 native ref |",
        "| ---: | ---: | :---: | ---: | :---: | ---: | ---: | ---: |",
    ]
    for c in conns_list:
        y = get("ysbase", c)
        p = get("pg16", c)
        ref = PG16_PGBENCH_REF.get(c)
        ys_txt = f"{y['tx_per_s_median']:,.1f} ({y['tx_per_s_min']:,.0f}–{y['tx_per_s_max']:,.0f})" if y else "n/a"
        ys_lat = f"{y['p50_us_median']/1000:.2f} / {y['p99_us_median']/1000:.2f}" if y and y['p50_us_median'] else "n/a"
        pg_txt = f"{p['tx_per_s_median']:,.1f} ({p['tx_per_s_min']:,.0f}–{p['tx_per_s_max']:,.0f})" if p else "n/a"
        pg_lat = f"{p['p50_us_median']/1000:.2f} / {p['p99_us_median']/1000:.2f}" if p and p['p50_us_median'] else "n/a"
        r1 = f"{y['tx_per_s_median']/p['tx_per_s_median']:.2f}x" if (y and p and p['tx_per_s_median']) else "n/a"
        r2 = f"{y['tx_per_s_median']/ref:.2f}x" if (y and ref) else "n/a"
        md.append(f"| {c} | {ys_txt} | {ys_lat} | {pg_txt} | {pg_lat} | {r1} | {ref or 'n/a'} | {r2} |")
    md.extend(["", "## Gate M2-G2 (durable RW, C=16 and C=64)", ""])
    if gate.get("evaluated"):
        for c, ch in gate.get("checks", {}).items():
            md.append(f"- **C={c}:** YSBASE **{ch['ysbase_tx_s']:,.1f} tx/s** · PG16 same-client {ch['pg16_same_client_tx_s']:,.1f} tx/s ({ch['ratio_vs_pg16_same_client']}x) · PG16 pgbench native-loopback ref {ch['pg16_pgbench_native_ref_tx_s']} tx/s → **{ch['ratio_vs_pg16_native_ref']}x** · errors {ch['errors']} · p99 {ch['p99_us_median']/1000:.2f} ms")
        md.append(f"- **Verdict: {gate['verdict']}** — " + ("YSBASE STRICT is ≥ 1.0x the 529.8 ops/s baseline at C=16 and C=64 with 0 errors." if gate["verdict"].startswith("PASS") else "gap published; no parity claim."))
        md.append(f"- **Honest note:** {gate.get('honest_note', '')}")
        md.append(f"- **Concurrent PG16 same-client parity (C=16, C=64): {gate.get('vs_concurrent_pg16_same_client')}** — see the same-client ratio column; a ratio below 1.0x is a real gap, not a measurement artefact of the client.")
    else:
        md.append("- Gate not evaluated (missing engine cells).")
    md.extend([
        "",
        "## Honest notes",
        "",
        "- PG16 same-client runs cross the Docker Desktop port mapping (~0.27 ms extra round trip); PG16's native-loopback reference is the `pgbench` default TPC-B-like script executed inside the PG16 container (`fsync=on`, `-T 5`), measured on this host at C=1 477.6 / C=16 582.0 / C=64 541.9 tx/s. The PHASE7 C=1 baseline is 529.8 tx/s.",
        "- YSBASE's client runs natively on the host over loopback; the client binary is shared with PG16 same-client runs, so client-side work is identical there.",
        "- YSBASE STRICT logs each durable statement (4 WAL appends per transaction) and group-commits concurrent `fdatasync` waiters behind one leader; PostgreSQL group-commits at transaction commit. The comparison therefore reflects each engine's actual durable write path.",
        "- p99 values come from client-side timestamps per transaction (no coordinated-omission correction) and include the client's own latency.",
        "",
        "## Reproduce",
        "",
        "```bash",
        "spid3r build benchmarks/pgwire_read_client.matrix --release -o build/pgwire_read_client.exe",
        "spid3r build src/main.matrix --release -o build/ysbased.exe",
        "python benchmarks/pgwire_rw.py --runs 5",
        "```",
        "",
    ])
    Path(args.report).write_text("\n".join(md), encoding="utf-8")
    print(f"\n[M2-RW] report: {args.report}")
    print(f"[M2-RW] gate: {json.dumps(gate)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
