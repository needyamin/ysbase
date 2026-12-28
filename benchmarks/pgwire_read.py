#!/usr/bin/env python3
"""M2 tier-B1 head-to-head harness: YSBASE vs PostgreSQL 16 over loopback TCP.

Both engines are driven by the SAME native Spid3r pgwire client binary
(build/pgwire_read_client.exe):
  - simple   : Query('Q') per op  (pgbench -S -M simple shape)
  - prepared : Parse+Describe once per connection, Bind+Execute+Sync per op
               (pgbench -S -M prepared shape)
Workload: SELECT val FROM bench_kv WHERE id = <0..999> (1000-row table, 1 row returned).

Fairness disclosures (masterplan §6):
  - same host, same client binary, loopback TCP for both engines;
  - equal client concurrency C = 1 / 16 / 64, equal dataset (1000 rows in RAM);
  - YSBASE: native build/ysbased.exe on host, table MODE CACHE, no TLS, no auth;
  - PostgreSQL 16: postgres:16-alpine container (shared_buffers=16MB, fsync=on),
    trust auth on loopback, port 127.0.0.1:15439;
  - 5 runs per cell; report median / min / max and p50/p99 from the client.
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
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLIENT = ROOT / "build" / "pgwire_read_client.exe"
YSBASED = ROOT / "build" / "ysbased.exe"
OUT_DIR = ROOT / "docs" / "benchmarks" / "results" / "pgwire"
REPORT_PATH = ROOT / "docs" / "benchmarks" / "pgwire_read.md"
PG_CONTAINER = "ysbase_m2_pg"
PG_PORT = 15439
PHASE7_PG16_BASELINE = 16719.1
# PG16 native-loopback reference (pgbench inside postgres:16-alpine container, -T 5, -c C -j C,
# fsync=on, shared_buffers=16MB), measured on this host 26 Dec 2026.
PG16_PGBENCH_REF = {
    ("simple", 1): 12886.8, ("prepared", 1): 16377.0,
    ("simple", 16): 123897.3, ("prepared", 16): 89845.7,
    ("simple", 64): 144746.5, ("prepared", 64): 170572.2,
}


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
    s = pg_connect(host, port)
    assert pg_simple(s, "DROP TABLE IF EXISTS bench_kv")
    assert pg_simple(s, "CREATE TABLE bench_kv (id INT8 PRIMARY KEY, val TEXT) MODE CACHE")
    for i in range(1000):
        if not pg_simple(s, f"INSERT INTO bench_kv (id, val) VALUES ({i}, 'val_{i}')"):
            raise RuntimeError(f"seed insert failed at {i}")
    s.close()
    return proc, host, port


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
    ready = False
    for _ in range(60):
        chk = subprocess.run(["docker", "exec", PG_CONTAINER, "pg_isready", "-U", "postgres"], capture_output=True)
        if chk.returncode == 0:
            ready = True
            break
        time.sleep(0.5)
    if not ready:
        raise RuntimeError("postgres:16-alpine did not become ready")
    seed = (
        "DROP TABLE IF EXISTS bench_kv;"
        "CREATE TABLE bench_kv (id BIGINT PRIMARY KEY, val TEXT);"
        "INSERT INTO bench_kv SELECT g, 'val_' || g FROM generate_series(0, 999) g;"
    )
    for _ in range(20):
        sr = subprocess.run(["docker", "exec", PG_CONTAINER, "psql", "-U", "postgres", "-d", "bench", "-c", seed], capture_output=True)
        if sr.returncode == 0:
            break
        time.sleep(0.5)
    else:
        raise RuntimeError("failed to seed postgres bench_kv")
    return "127.0.0.1", PG_PORT


def run_client(addr: str, user: str, db: str, mode: str, conns: int, ops: int) -> dict:
    t0 = time.perf_counter()
    p = subprocess.run(
        [str(CLIENT), addr, user, db, mode, str(conns), str(ops)],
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
            lats.append({"conn": int(mm.group(1)), "n": int(mm.group(2)), "p50_us": float(mm.group(3)), "p99_us": float(mm.group(4))})
    return {
        "rc": p.returncode, "wall_s": round(wall, 3), "ops_per_s": rate, "errors": errors,
        "p50_us_median": round(statistics.median([x["p50_us"] for x in lats]), 2) if lats else None,
        "p99_us_median": round(statistics.median([x["p99_us"] for x in lats]), 2) if lats else None,
        "p99_us_max": round(max([x["p99_us"] for x in lats]), 2) if lats else None,
        "lat_conns": len(lats),
        "stdout_tail": p.stdout.strip().splitlines()[-1] if p.stdout.strip() else "",
        "stderr_tail": p.stderr.strip()[-200:],
    }


def ops_for(conns: int) -> int:
    if conns <= 1:
        return 20000
    if conns <= 16:
        return 2500
    return 1200


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--conns", default="1,16,64")
    ap.add_argument("--modes", default="simple,prepared")
    ap.add_argument("--engines", default="ysbase,pg16")
    ap.add_argument("--out", default=str(OUT_DIR))
    ap.add_argument("--report", default=str(REPORT_PATH))
    args = ap.parse_args()
    conns_list = [int(x) for x in args.conns.split(",")]
    modes = [x.strip() for x in args.modes.split(",")]
    engines = [x.strip() for x in args.engines.split(",")]

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    run_id = f"m2-b1-read-{utc_now().strftime('%Y%m%dT%H%M%SZ')}"

    ys_proc = None
    ys_host = ys_port = None
    pg_host = pg_port = None
    try:
        if "ysbase" in engines:
            ys_proc, ys_host, ys_port = start_ysbase()
            print(f"[ysbase] listening {ys_host}:{ys_port}, bench_kv seeded (1000 rows, CACHE)", flush=True)
        if "pg16" in engines:
            pg_host, pg_port = start_pg()
            print(f"[pg16] listening {pg_host}:{pg_port}, bench_kv seeded (1000 rows)", flush=True)

        cells = []
        for eng in engines:
            addr = f"{ys_host}:{ys_port}" if eng == "ysbase" else f"{pg_host}:{pg_port}"
            user = "ysbase" if eng == "ysbase" else "postgres"
            db = "ysbase" if eng == "ysbase" else "bench"
            for mode in modes:
                for c in conns_list:
                    ops = ops_for(c)
                    runs = []
                    for ri in range(args.runs):
                        r = run_client(addr, user, db, mode, c, ops)
                        runs.append(r)
                        print(f"  [{eng}] {mode:8s} C={c:<2d} run {ri+1}/{args.runs}: {r['ops_per_s']:>12,.1f} ops/s  p50={r['p50_us_median']}us p99={r['p99_us_median']}us err={r['errors']}", flush=True)
                    rates = [x["ops_per_s"] for x in runs]
                    p50s = [x["p50_us_median"] for x in runs if x["p50_us_median"] is not None]
                    p99s = [x["p99_us_median"] for x in runs if x["p99_us_median"] is not None]
                    cell = {
                        "engine": eng, "mode": mode, "conns": c, "ops_per_conn": ops,
                        "total_ops_per_run": ops * c, "runs": args.runs,
                        "ops_per_s_runs": [round(x, 1) for x in rates],
                        "ops_per_s_median": round(statistics.median(rates), 1),
                        "ops_per_s_min": round(min(rates), 1),
                        "ops_per_s_max": round(max(rates), 1),
                        "p50_us_median": round(statistics.median(p50s), 2) if p50s else None,
                        "p99_us_median": round(statistics.median(p99s), 2) if p99s else None,
                        "p99_us_max": round(max(p99s), 2) if p99s else None,
                        "errors_total": sum(max(x["errors"], 0) for x in runs),
                        "raw_runs": runs,
                    }
                    cells.append(cell)
                    print(f"== [{eng}] {mode:8s} C={c:<2d} MEDIAN {cell['ops_per_s_median']:,.1f} ops/s (min {cell['ops_per_s_min']:,.1f}, max {cell['ops_per_s_max']:,.1f}) p99_med={cell['p99_us_median']}us errors={cell['errors_total']}", flush=True)
    finally:
        if ys_proc is not None:
            ys_proc.terminate()
            try:
                ys_proc.wait(timeout=3)
            except Exception:
                ys_proc.kill()
        if "pg16" in engines:
            subprocess.run(["docker", "rm", "-f", PG_CONTAINER], capture_output=True)

    def get(eng, mode, c):
        for x in cells:
            if x["engine"] == eng and x["mode"] == mode and x["conns"] == c:
                return x
        return None

    # ---- gate evaluation (M2-G1) ----
    # Primary reference: PG16 native-loopback pgbench (the same method as the PHASE7 baseline).
    # Same-client host-loopback numbers are reported for transparency but PG16 is penalised by
    # Docker Desktop port-mapping latency, so they are NOT used to claim parity.
    ys1 = get("ysbase", "prepared", 1)
    pg1 = get("pg16", "prepared", 1)
    pg1_simple = get("pg16", "simple", 1)
    ref_prep_c1 = PG16_PGBENCH_REF[("prepared", 1)]
    gate = {"name": "M2-G1", "evaluated": bool(ys1 and pg1)}
    if ys1 and pg1:
        ratio_ref = ys1["ops_per_s_median"] / ref_prep_c1
        vs_baseline = ys1["ops_per_s_median"] / PHASE7_PG16_BASELINE
        same_client_ratio = ys1["ops_per_s_median"] / pg1["ops_per_s_median"] if pg1["ops_per_s_median"] else None
        gate.update({
            "ysbase_prepared_c1": ys1["ops_per_s_median"],
            "ysbase_p99_us_c1": ys1["p99_us_median"],
            "pg16_pgbench_prepared_c1_ref": ref_prep_c1,
            "phase7_pg16_baseline": PHASE7_PG16_BASELINE,
            "ratio_vs_pgbench_ref": round(ratio_ref, 3),
            "ratio_vs_phase7_baseline": round(vs_baseline, 3),
            "pg16_same_client_prepared_c1": pg1["ops_per_s_median"],
            "ratio_vs_pg16_same_client": round(same_client_ratio, 3) if same_client_ratio is not None else None,
            "pg16_same_client_p99_us_c1": pg1["p99_us_median"],
            "same_client_note": "PG16 same-client runs cross Docker Desktop port mapping (~0.27 ms extra RTT); not used for parity claims.",
            "throughput_parity_vs_native_ref": bool(ratio_ref >= 1.0),
            "p99_note": "pgbench does not report p99; same-client PG16 p99 is Docker-NAT-inflated, so p99 parity is not claimed at C=1.",
        })
        gate["verdict"] = "PASS" if gate["throughput_parity_vs_native_ref"] else "GAP_PUBLISHED"
    else:
        gate["verdict"] = "INCOMPLETE"

    aggregate = {
        "schema": "ysbase.benchmark.results/embedded/1",
        "run_id": run_id,
        "created_at_utc": utc_now().isoformat().replace("+00:00", "Z"),
        "suite": "m2_tier_b1_read_oltp",
        "transport": "loopback_tcp",
        "client": "build/pgwire_read_client.exe (same native client for both engines)",
        "workload": "SELECT val FROM bench_kv WHERE id = <0..999>; 1000-row table",
        "durability": "READ-ONLY (no WAL/fsync in workload); PostgreSQL fsync=on, shared_buffers=16MB; YSBASE table MODE CACHE",
        "tls": "off (loopback, trust auth)",
        "runs": args.runs,
        "cells": cells,
        "gate": gate,
    }
    agg_path = out_dir / f"{run_id}.json"
    agg_path.write_text(json.dumps(aggregate, indent=2) + "\n", encoding="utf-8")
    (out_dir / "pgwire_read_latest.json").write_text(json.dumps(aggregate, indent=2) + "\n", encoding="utf-8")

    # ---- markdown report ----
    md = [
        "# YSBASE M2 Tier-B1 Report — pgwire Head-to-Head vs PostgreSQL 16 (loopback TCP)",
        "",
        f"- **Generated (UTC):** `{aggregate['created_at_utc']}` · **Run ID:** `{run_id}`",
        f"- **Artifact:** `docs/benchmarks/results/pgwire/{run_id}.json`",
        "- **Client:** same native Spid3r binary (`build/pgwire_read_client.exe`) for both engines; loopback TCP; trust auth; TLS off.",
        "- **Workload:** `SELECT val FROM bench_kv WHERE id = <0..999>` (1000-row table, 1 row returned). `simple` = one Query('Q') per op; `prepared` = Parse+Describe once per connection, then Bind+Execute+Sync per op.",
        "- **Setup:** YSBASE native `build/ysbased.exe serve` on host, table `MODE CACHE`; PostgreSQL 16 `postgres:16-alpine` container (`shared_buffers=16MB`, `fsync=on`), port 127.0.0.1:15439.",
        "- **Runs:** 5 per cell; median/min/max; p50/p99 are the median across connections of each connection's own percentiles (client-side `mono_ns` around each round trip).",
        "",
        "## Results (ops/s, median of 5 runs)",
        "",
        "| Mode | C | YSBASE ops/s (min–max) | YSBASE p50/p99 µs | PG16 same-client ops/s (min–max) | PG16 same-client p50/p99 µs | YSBASE / PG16 same-client | PG16 pgbench native-loopback ref ops/s | YSBASE / PG16 native ref |",
        "| :--- | ---: | ---: | :---: | ---: | :---: | ---: | ---: | ---: |",
    ]
    for mode in modes:
        for c in conns_list:
            y = get("ysbase", mode, c)
            p = get("pg16", mode, c)
            ref = PG16_PGBENCH_REF.get((mode, c))
            if not y and not p:
                continue
            ys_txt = f"{y['ops_per_s_median']:,.1f} ({y['ops_per_s_min']:,.0f}–{y['ops_per_s_max']:,.0f})" if y else "n/a"
            ys_lat = f"{y['p50_us_median']:.1f} / {y['p99_us_median']:.1f}" if y and y['p50_us_median'] else "n/a"
            pg_txt = f"{p['ops_per_s_median']:,.1f} ({p['ops_per_s_min']:,.0f}–{p['ops_per_s_max']:,.0f})" if p else "n/a"
            pg_lat = f"{p['p50_us_median']:.1f} / {p['p99_us_median']:.1f}" if p and p['p50_us_median'] else "n/a"
            ratio = f"{y['ops_per_s_median'] / p['ops_per_s_median']:.2f}x" if (y and p and p['ops_per_s_median']) else "n/a"
            ref_ratio = f"{y['ops_per_s_median'] / ref:.2f}x" if (y and ref) else "n/a"
            md.append(f"| `{mode}` | {c} | {ys_txt} | {ys_lat} | {pg_txt} | {pg_lat} | {ratio} | {ref or 'n/a'} | {ref_ratio} |")
    md.extend(["", "## Gate M2-G1 (C=1 prepared read OLTP)", ""])
    if gate.get("evaluated"):
        md.extend([
            f"- YSBASE prepared C=1: **{gate['ysbase_prepared_c1']:,.1f} ops/s** (p99 {gate['ysbase_p99_us_c1']:.1f} µs)",
            f"- PG16 pgbench native-loopback reference: **{gate['pg16_pgbench_prepared_c1_ref']:,.1f} ops/s** (prepared C=1, measured on this host) · PHASE7 baseline: {gate['phase7_pg16_baseline']:,.1f} ops/s",
            f"- **Ratio vs PG16 native reference: {gate['ratio_vs_pgbench_ref']:.2f}x** · vs PHASE7 baseline: {gate['ratio_vs_phase7_baseline']:.2f}x",
            f"- Same-client (Docker-NAT-penalised) PG16 C=1 prepared: {gate['pg16_same_client_prepared_c1']:,.1f} ops/s (YSBASE/PG16 = {gate['ratio_vs_pg16_same_client']:.2f}x — **not used for parity claims**)",
            f"- **Verdict: {gate['verdict']}**" + (" — throughput parity met against the native-loopback reference." if gate["verdict"] == "PASS" else f" — single-connection throughput gap published ({gate['ratio_vs_pgbench_ref']:.2f}x of PG16 prepared C=1); **no C=1 parity claim is made**. At C=16/C=64 prepared, see the table above."),
            "",
        ])
    else:
        md.append("- Gate not evaluated (missing YSBASE or PG16 cells).")
    md.extend([
        "",
        "## Honest notes",
        "",
        "- **Two comparisons are shown and they answer different questions.** (1) *Same-client*: identical native client binary on the host for both engines; PG16 is reached through Docker Desktop port mapping, which adds ~0.27 ms per round trip — that penalises PG16 and is not a fair parity basis. (2) *Native-loopback reference*: PG16 numbers from `pgbench` running inside the PG16 container (the same method as the PHASE7 baseline); YSBASE numbers from the native client on host loopback. The client implementations differ (pgbench vs Spid3r native client), so high-concurrency ratios are indicative, not strictly like-for-like.",
        (f"- M2-G1 is evaluated against the native-loopback reference: YSBASE prepared C=1 is **{gate['ratio_vs_pgbench_ref']:.2f}x** of PG16 prepared C=1 ({gate['pg16_pgbench_prepared_c1_ref']:,.1f} ops/s) and {gate['ratio_vs_phase7_baseline']:.2f}x of the PHASE7 baseline ({gate['phase7_pg16_baseline']:,.1f} ops/s). The gap is published; no C=1 parity claim is made." if gate.get("evaluated") else "- M2-G1 not evaluated."),
        (lambda y16, y64: (
            f"- YSBASE prepared C=16 ({y16['ops_per_s_median']:,.0f} ops/s) is {y16['ops_per_s_median'] / PG16_PGBENCH_REF[('prepared', 16)]:.2f}x the PG16 prepared C=16 native reference ({PG16_PGBENCH_REF[('prepared', 16)]:,.0f})"
            + (f"; C=64 ({y64['ops_per_s_median']:,.0f} ops/s) is {y64['ops_per_s_median'] / PG16_PGBENCH_REF[('prepared', 64)]:.2f}x the PG16 prepared C=64 reference ({PG16_PGBENCH_REF[('prepared', 64)]:,.0f})" if y64 else "")
            + ". Client difference caveat applies."
        ))(get("ysbase", "prepared", 16), get("ysbase", "prepared", 64)) if get("ysbase", "prepared", 16) else "- High-concurrency prepared cells missing.",
        (lambda ys, ps: f"- Simple-query C=1 is slower than prepared (parsing + planning per query, no FastPath for most simple shapes) — {ys['ops_per_s_median']:,.0f} ops/s vs PG16 simple native reference {PG16_PGBENCH_REF[('simple', 1)]:,.0f}." if ys else "- Simple-query C=1 cell missing.")(get("ysbase", "simple", 1), get("pg16", "simple", 1)),
        "- p99 values come from per-connection client-side latency samples (no coordinated-omission correction); they are comparable between engines only in the same-client rows.",
        "- This is a read-only workload: it does not exercise WAL/fsync. Durable read-write (TPC-B-like) results are in `pgwire_rw.md`.",
        "",
        "## Reproduce",
        "",
        "```bash",
        "spid3r build benchmarks/pgwire_read_client.matrix --release -o build/pgwire_read_client.exe",
        "spid3r build src/main.matrix --release -o build/ysbased.exe",
        "python benchmarks/pgwire_read.py --runs 5",
        "```",
        "",
    ])
    Path(args.report).write_text("\n".join(md), encoding="utf-8")
    print(f"\n[M2] report: {args.report}")
    print(f"[M2] gate: {gate}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
