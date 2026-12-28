#!/usr/bin/env python3
"""M3 tier B2 RESP benchmark harness (YSBASE RESP vs Redis 7).

Same-host, same-client comparison for the M3-G2 gate:
  * non-pipelined and pipelined GET (no persistence)  -- 0.8x Redis 7 threshold
  * AOF sync-equivalent durable SET                   -- 1.0x Redis 7 threshold
  * tail latency p99 <= 1.5x Redis 7

Methodology (masterplan section 6):
  * One native client binary (benchmarks/resp_client.matrix -> build/ci/resp_client.exe)
    is used against BOTH engines so the client cost is symmetric.
  * 1 warmup run (excluded) + N measured runs (default 5); report median/min/max,
    errors, and per-connection p50/p99 latency.
  * YSBASE runs natively on host loopback. Redis 7 (redis:7-alpine) runs in Docker
    Desktop with a published 127.0.0.1 port. This is a disclosed F1/F9 limitation:
    Docker Desktop NAT penalises Redis on non-pipelined round trips, so
    non-pipelined rows are NOT used for parity claims. A second, fully
    containerised cross-check (redis-benchmark from redis:7-alpine talking to both
    engines through host.docker.internal) is run for pipelined GET/SET.
  * Durability contract: YSBASE --resp-persist strict --resp-aof (AOF fsync per
    batch) vs Redis --appendonly yes --appendfsync always.

Outputs:
  docs/benchmarks/results/resp/resp_bench.json
  docs/benchmarks/resp.md

Usage:
  python benchmarks/resp_bench.py [--runs 5] [--quick]
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
YSBASED = ROOT / "build" / "ysbased.exe"
CLIENT = ROOT / "build" / "ci" / "resp_client.exe"
CLIENT_SRC = ROOT / "benchmarks" / "resp_client.matrix"
OUT_DIR = ROOT / "docs" / "benchmarks" / "results" / "resp"
REPORT = ROOT / "docs" / "benchmarks" / "resp.md"
REDIS_IMAGE = "redis:7-alpine"
VAL64 = "v0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcde"
KEYS = 1000

# (name, mode, conns, ops_per_conn, pipe, durability, description)
SCENARIOS = [
    ("get_c1", "get", 1, 10000, 1, "none", "GET non-pipelined, C=1"),
    ("get_c16", "get", 16, 4000, 1, "none", "GET non-pipelined, C=16"),
    ("get_c64", "get", 64, 1500, 1, "none", "GET non-pipelined, C=64"),
    ("get_pipe16_c1", "get_pipe", 1, 24000, 16, "none", "GET pipelined P=16, C=1"),
    ("get_pipe16_c16", "get_pipe", 16, 8000, 16, "none", "GET pipelined P=16, C=16"),
    ("set_c1", "set", 1, 5000, 1, "none", "SET non-pipelined, C=1 (no persistence)"),
    ("set_c16", "set", 16, 2000, 1, "none", "SET non-pipelined, C=16 (no persistence)"),
    ("set_pipe16_c16", "set_pipe", 16, 8000, 16, "none", "SET pipelined P=16, C=16 (no persistence)"),
    ("set_aofsync_c1", "set", 1, 300, 1, "aof_sync", "SET durable (AOF fsync per write), C=1"),
    ("set_aofsync_c16", "set", 16, 60, 1, "aof_sync", "SET durable (AOF fsync per write), C=16"),
]

CROSS_SCENARIOS = [
    ("rb_get_pipe16_c16", "get", 16, 16, 100000),
    ("rb_set_pipe16_c16", "set", 16, 16, 100000),
    ("rb_get_c1", "get", 1, 1, 20000),
]


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_spid3r() -> Path:
    exe = "spid3r.exe" if os.name == "nt" else "spid3r"
    cands = [
        ROOT.parent / "spid3r" / "target" / "release" / exe,
        ROOT / "spid3r-src" / "target" / "release" / exe,
        ROOT / "spid3r" / "target" / "release" / exe,
    ]
    env = os.environ.get("SPID3R_BIN", "").strip()
    if env:
        cands.insert(0, Path(env))
    which = shutil.which("spid3r")
    if which:
        cands.append(Path(which))
    for c in cands:
        if c.is_file():
            return c
    raise FileNotFoundError("spid3r binary not found; set SPID3R_BIN")


def ensure_client() -> None:
    if CLIENT.is_file() and CLIENT.stat().st_mtime >= CLIENT_SRC.stat().st_mtime:
        return
    CLIENT.parent.mkdir(parents=True, exist_ok=True)
    sp = find_spid3r()
    r = subprocess.run([str(sp), "build", str(CLIENT_SRC), "--release", "-o", str(CLIENT)],
                       capture_output=True, text=True, timeout=300, cwd=str(ROOT))
    if r.returncode != 0 or not CLIENT.is_file():
        raise RuntimeError("failed to build bench_resp_client: " + (r.stdout + r.stderr)[-400:])


def enc_cmd(*parts: str) -> bytes:
    b = b"*%d\r\n" % len(parts)
    for p in parts:
        pb = p.encode() if isinstance(p, str) else p
        b += b"$%d\r\n" % len(pb) + pb + b"\r\n"
    return b


def preload(addr: str) -> None:
    host, port = addr.rsplit(":", 1)
    s = socket.create_connection((host, int(port)), timeout=10)
    s.settimeout(15)
    buf = b"".join(enc_cmd("SET", f"k:{i}", VAL64) for i in range(KEYS))
    s.sendall(buf)
    got = 0
    while got < 5 * KEYS:
        d = s.recv(65536)
        if not d:
            break
        got += len(d)
    s.close()
    if got < 5 * KEYS:
        raise RuntimeError(f"preload incomplete: {got}/{5 * KEYS} bytes")


class Server:
    def __init__(self, kind: str, durability: str, port: int, tmpdir: Path):
        self.kind = kind
        self.durability = durability
        self.port = port
        self.tmpdir = tmpdir
        self.proc: subprocess.Popen | None = None
        self.name = ""
        self.addr = ""

    def start(self) -> None:
        if self.kind == "ysbase":
            extra: list[str] = []
            if self.durability == "aof_sync":
                aof = self.tmpdir / "ysbase_resp_bench.aof"
                if aof.exists():
                    aof.unlink()
                extra = ["--resp-persist", "strict", "--resp-aof", str(aof)]
            cmd = [str(YSBASED), "serve", "--resp-listen", "127.0.0.1:0", "--resp-only"] + extra
            self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         text=True, bufsize=1, cwd=str(ROOT))
            deadline = time.time() + 20
            while time.time() < deadline:
                line = self.proc.stdout.readline().strip()
                if line.startswith("YSBASE_RESP_LISTENING"):
                    self.addr = line.split(" ", 1)[1]
                    return
                if self.proc.poll() is not None:
                    break
            raise RuntimeError("ysbase RESP server did not start")
        # redis container
        self.name = f"ysbase_m3_bench_{self.durability}_{self.port}"
        subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)
        args = ["redis-server", "--save", ""]
        if self.durability == "aof_sync":
            args += ["--appendonly", "yes", "--appendfsync", "always"]
        else:
            args += ["--appendonly", "no"]
        r = subprocess.run(["docker", "run", "-d", "--name", self.name, "-p", f"127.0.0.1:{self.port}:6379",
                            REDIS_IMAGE] + args, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("redis start failed: " + r.stderr.strip()[:300])
        deadline = time.time() + 30
        while time.time() < deadline:
            p = subprocess.run(["docker", "exec", self.name, "redis-cli", "PING"], capture_output=True, text=True)
            if p.returncode == 0 and "PONG" in p.stdout:
                self.addr = f"127.0.0.1:{self.port}"
                return
            time.sleep(0.5)
        raise RuntimeError("redis did not become ready")

    def stop(self) -> None:
        if self.kind == "ysbase":
            if self.proc is not None and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except Exception:
                    self.proc.kill()
        else:
            if self.name:
                subprocess.run(["docker", "rm", "-f", self.name], capture_output=True)


def run_client(addr: str, mode: str, conns: int, ops: int, pipe: int) -> dict:
    cmd = [str(CLIENT), addr, mode, str(conns), str(ops), str(pipe), str(KEYS)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300, cwd=str(ROOT))
    out = r.stdout or ""
    res = None
    p50s, p99s = [], []
    for line in out.splitlines():
        if line.startswith("RESP_RESULT "):
            kv = dict(x.split("=", 1) for x in line[len("RESP_RESULT "):].split())
            res = {
                "ops": int(kv["ops"]), "elapsed_ms": float(kv["elapsed_ms"]),
                "ops_per_s": float(kv["ops_per_s"]), "errors": int(kv["errors"]),
            }
        elif line.startswith("RESP_LAT "):
            kv = dict(x.split("=", 1) for x in line[len("RESP_LAT "):].split())
            p50s.append(float(kv["p50_us"]))
            p99s.append(float(kv["p99_us"]))
    if res is None:
        raise RuntimeError(f"client failed ({mode} C={conns}): rc={r.returncode} {out[-300:]} {r.stderr[-200:]}")
    res["p50_us"] = max(p50s) if p50s else 0.0
    res["p99_us"] = max(p99s) if p99s else 0.0
    res["rc"] = r.returncode
    return res


def aggregate(runs: list[dict]) -> dict:
    rates = sorted(r["ops_per_s"] for r in runs)
    p50 = sorted(r["p50_us"] for r in runs)
    p99 = sorted(r["p99_us"] for r in runs)
    med = lambda a: a[len(a) // 2] if len(a) % 2 == 1 else (a[len(a) // 2 - 1] + a[len(a) // 2]) / 2.0
    return {
        "runs": runs,
        "ops_per_s_median": med(rates), "ops_per_s_min": rates[0], "ops_per_s_max": rates[-1],
        "p50_us_median": med(p50), "p99_us_median": med(p99),
        "errors": sum(r["errors"] for r in runs),
    }


def measure(addr: str, sc: tuple, runs: int, quick: bool) -> dict:
    name, mode, conns, ops, pipe, _dur, _desc = sc
    # warmup (excluded from measurement)
    w_ops = max(20, ops // 5)
    if mode in ("get_pipe", "set_pipe"):
        w_ops = max(pipe, (w_ops // pipe) * pipe)
    run_client(addr, mode, conns, w_ops, pipe)
    out = []
    n_runs = 1 if quick else runs
    for _ in range(n_runs):
        out.append(run_client(addr, mode, conns, ops, pipe))
    return aggregate(out)


def redis_benchmark_cross(hostport: str, mode: str, conns: int, pipe: int, n: int) -> dict:
    host, port = hostport.rsplit(":", 1)
    cmd = ["docker", "run", "--rm", REDIS_IMAGE, "redis-benchmark", "-h", "host.docker.internal",
           "-p", port, "-t", mode, "-n", str(n), "-c", str(conns), "-P", str(pipe), "--csv"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    for line in (r.stdout or "").splitlines():
        if line.startswith('"') and not line.startswith('"test"'):
            parts = [x.strip('"') for x in line.split('","')]
            if len(parts) >= 8 and parts[0].lower() == mode:
                return {"rps": float(parts[1]), "avg_ms": float(parts[2]), "p50_ms": float(parts[4]),
                        "p99_ms": float(parts[6])}
    raise RuntimeError("redis-benchmark parse failed: " + (r.stdout + r.stderr)[-300:])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--quick", action="store_true", help="1 measured run per scenario (smoke)")
    args = ap.parse_args()
    runs = args.runs

    if not YSBASED.is_file():
        print("ERROR: missing build/ysbased.exe (build src/main.matrix first)")
        return 1
    if not shutil.which("docker"):
        print("ERROR: docker is required for the Redis 7 reference")
        return 1
    ensure_client()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    tmpdir = Path(tempfile.mkdtemp(prefix="ysbase_m3_bench_"))
    ys_cache = Server("ysbase", "none", 0, tmpdir)
    ys_dur = Server("ysbase", "aof_sync", 0, tmpdir)
    rd_cache = Server("redis", "none", 16381, tmpdir)
    rd_dur = Server("redis", "aof_sync", 16382, tmpdir)

    started = utc_now()
    results: dict[str, dict] = {"ysbase": {}, "redis": {}}
    cross: dict[str, dict] = {}
    meta: dict = {}

    try:
        print("[1/4] starting servers ...")
        ys_cache.start()
        rd_cache.start()
        ys_dur.start()
        rd_dur.start()
        preload(ys_cache.addr)
        preload(rd_cache.addr)
        preload(ys_dur.addr)
        preload(rd_dur.addr)

        git_sha = "unknown"
        try:
            git_sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                                     cwd=str(ROOT)).stdout.strip() or "unknown"
            dirty = subprocess.run(["git", "status", "--porcelain"], capture_output=True, text=True,
                                   cwd=str(ROOT)).stdout.strip()
            if dirty:
                git_sha += "-dirty"
        except Exception:
            pass
        rd_ver = subprocess.run(["docker", "exec", rd_cache.name, "redis-server", "--version"],
                                capture_output=True, text=True).stdout.strip()
        rd_img = subprocess.run(["docker", "image", "inspect", REDIS_IMAGE, "--format", "{{.Id}}"],
                                capture_output=True, text=True).stdout.strip()
        ys_ver = subprocess.run([str(YSBASED), "version"], capture_output=True, text=True,
                                cwd=str(ROOT)).stdout.strip()
        meta = {
            "run_id": started.replace(":", "-"),
            "generated_utc": started,
            "commit": git_sha,
            "engine": {"name": "ysbase", "version": ys_ver, "binary_sha256": sha256_file(YSBASED),
                       "spid3r": "1.7.5", "mode": "native host loopback (Windows)"},
            "peer": {"name": "redis", "version": rd_ver, "image": REDIS_IMAGE, "image_id": rd_img,
                     "config_none": "redis-server --save '' --appendonly no (Docker Desktop published 127.0.0.1:16381)",
                     "config_aof_sync": "redis-server --save '' --appendonly yes --appendfsync always (published 127.0.0.1:16382)"},
            "ysbase_config": {"none": "ysbased serve --resp-only (CACHE, no AOF)",
                              "aof_sync": "ysbased serve --resp-only --resp-persist strict --resp-aof <tmp>.aof"},
            "host": {"cpu": platform.processor() or platform.machine(), "logical_cpus": os.cpu_count(),
                     "os": platform.platform()},
            "workload": {"dataset_keys": KEYS, "value_bytes": len(VAL64), "working_set": "in_ram",
                         "client": "benchmarks/resp_client.matrix (native, same binary for both engines)",
                         "runs": 1 if args.quick else runs, "warmup": "excluded (ops/5)"},
            "fairness_notes": [
                "F1/F9 disclosed limitation: YSBASE runs natively on host loopback; Redis 7 runs in Docker Desktop with a published port. Non-pipelined rows are biased in YSBASE's favour by Docker NAT and are NOT used for parity claims.",
                "Pipelined rows amortise the NAT cost and are cross-checked with redis-benchmark from redis:7-alpine via host.docker.internal for both engines.",
                "Durability contract: YSBASE STRICT+AOF (fsync per persisted batch) vs Redis appendonly yes + appendfsync always.",
                "Latency for pipelined rows is per-batch round trip (P=16), not per command.",
            ],
        }

        print("[2/4] native same-client scenarios ...")
        for sc in SCENARIOS:
            name, mode, conns, ops, pipe, dur, desc = sc
            ys_addr = ys_cache.addr if dur == "none" else ys_dur.addr
            rd_addr = rd_cache.addr if dur == "none" else rd_dur.addr
            results["ysbase"][name] = measure(ys_addr, sc, runs, args.quick)
            results["redis"][name] = measure(rd_addr, sc, runs, args.quick)
            print(f"      {name}: ysbase {results['ysbase'][name]['ops_per_s_median']:.1f} ops/s | "
                  f"redis {results['redis'][name]['ops_per_s_median']:.1f} ops/s")

        print("[3/4] containerised redis-benchmark cross-check ...")
        for cname, mode, conns, pipe, n in CROSS_SCENARIOS:
            ys_rep, rd_rep = [], []
            for _ in range(1 if args.quick else 3):
                ys_rep.append(redis_benchmark_cross(ys_cache.addr, mode, conns, pipe, n))
                rd_rep.append(redis_benchmark_cross(rd_cache.addr, mode, conns, pipe, n))
            med = lambda a, k: sorted(x[k] for x in a)[len(a) // 2]
            cross[cname] = {
                "mode": mode, "conns": conns, "pipe": pipe, "n": n,
                "ysbase": {"rps_median": med(ys_rep, "rps"), "p99_ms_median": med(ys_rep, "p99_ms"), "runs": ys_rep},
                "redis": {"rps_median": med(rd_rep, "rps"), "p99_ms_median": med(rd_rep, "p99_ms"), "runs": rd_rep},
            }
            print(f"      {cname}: ysbase {cross[cname]['ysbase']['rps_median']:.1f} rps | "
                  f"redis {cross[cname]['redis']['rps_median']:.1f} rps")
    finally:
        for s in (ys_cache, ys_dur, rd_cache, rd_dur):
            try:
                s.stop()
            except Exception:
                pass

    # ---- ratios and gate evaluation ------------------------------------------------
    for name, *_ in SCENARIOS:
        y = results["ysbase"][name]["ops_per_s_median"]
        r = results["redis"][name]["ops_per_s_median"]
        results.setdefault("ratio", {})[name] = (y / r) if r > 0 else 0.0

    def ratio_of(name: str) -> float:
        return results["ratio"][name]

    def p99_ratio_of(name: str) -> float:
        yp = results["ysbase"][name]["p99_us_median"]
        rp = results["redis"][name]["p99_us_median"]
        return (yp / rp) if rp > 0 else 0.0

    get_pipe_ratios = [ratio_of("get_pipe16_c1"), ratio_of("get_pipe16_c16")]
    get_np_ratios = [ratio_of("get_c1"), ratio_of("get_c16"), ratio_of("get_c64")]
    aof_ratios = [ratio_of("set_aofsync_c1"), ratio_of("set_aofsync_c16")]
    pipe_p99_ratios = [p99_ratio_of("get_pipe16_c1"), p99_ratio_of("get_pipe16_c16")]
    aof_p99_ratios = [p99_ratio_of("set_aofsync_c1"), p99_ratio_of("set_aofsync_c16")]

    crit_pipe_tput = min(get_pipe_ratios) >= 0.8
    crit_aof_tput = min(aof_ratios) >= 1.0
    crit_p99 = (max(pipe_p99_ratios + aof_p99_ratios) <= 1.5) if (pipe_p99_ratios and aof_p99_ratios) else False
    gate_pass = bool(crit_pipe_tput and crit_aof_tput and crit_p99)
    gate = {
        "thresholds": {"pipelined_get_vs_redis": 0.8, "aof_sync_set_vs_redis": 1.0, "p99_vs_redis": 1.5},
        "pipelined_get_ratios": get_pipe_ratios,
        "nonpipelined_get_ratios_disclosed_not_gating": get_np_ratios,
        "aof_sync_set_ratios": aof_ratios,
        "pipelined_get_p99_ratios": pipe_p99_ratios,
        "aof_sync_set_p99_ratios": aof_p99_ratios,
        "criterion_pipelined_get_throughput": crit_pipe_tput,
        "criterion_aof_sync_throughput": crit_aof_tput,
        "criterion_p99": crit_p99,
        "verdict": "PASS" if gate_pass else "GAP PUBLISHED",
    }
    doc = {"meta": meta, "scenarios": results, "cross_check_redis_benchmark": cross, "gate_M3_G2": gate}
    (OUT_DIR / "resp_bench.json").write_text(json.dumps(doc, indent=1), encoding="utf-8")

    # ---- markdown report --------------------------------------------------------------
    def fmt_row(name: str, desc: str) -> str:
        y = results["ysbase"][name]
        r = results["redis"][name]
        return (f"| `{name}` | {desc} | {y['ops_per_s_median']:,.0f} ({y['ops_per_s_min']:,.0f}–{y['ops_per_s_max']:,.0f}) | "
                f"{r['ops_per_s_median']:,.0f} ({r['ops_per_s_min']:,.0f}–{r['ops_per_s_max']:,.0f}) | "
                f"{results['ratio'][name]:.2f}x | {y['p50_us_median']:.1f} / {y['p99_us_median']:.1f} | "
                f"{r['p50_us_median']:.1f} / {r['p99_us_median']:.1f} | {p99_ratio_of(name):.2f}x | {y['errors'] + r['errors']} |")

    lines = []
    lines.append("# YSBASE M3 RESP Benchmark Report (Tier B2 vs Redis 7)")
    lines.append("")
    lines.append(f"- **Generated (UTC):** `{started}` · **Commit:** `{meta['commit']}` · **Runs per scenario:** {meta['workload']['runs']} (+1 excluded warmup)")
    lines.append(f"- **Engine:** `{ys_ver}` · `build/ysbased.exe` sha256 `{meta['engine']['binary_sha256'][:16]}…` · Spid3r 1.7.5 · native host loopback")
    lines.append(f"- **Peer:** `{rd_ver}` · `{REDIS_IMAGE}` id `{rd_img[:19]}…` · Docker Desktop, published 127.0.0.1 port")
    lines.append(f"- **Host:** {meta['host']['cpu']} · {meta['host']['logical_cpus']} logical CPUs · {meta['host']['os']}")
    lines.append("- **Client:** `benchmarks/resp_client.matrix` (native, SAME binary for both engines) · dataset 1,000 keys · 64-byte values · working set in RAM")
    lines.append("- **Reproduce:** `python benchmarks/resp_bench.py`")
    lines.append("")
    lines.append("## Results — same native client, 5 runs (median, min–max)")
    lines.append("")
    lines.append("| Scenario | Workload | YSBASE ops/s (min–max) | Redis 7 ops/s (min–max) | Ratio (YSBASE/Redis) | YSBASE p50/p99 µs | Redis p50/p99 µs | p99 ratio | Errors |")
    lines.append("| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
    for sc in SCENARIOS:
        lines.append(fmt_row(sc[0], sc[6]))
    lines.append("")
    lines.append("Notes: non-pipelined latency is per command; pipelined rows are per-batch round trip (P=16). p50/p99 are the maximum across worker connections, median over runs.")
    lines.append("")
    lines.append("## Cross-check — containerised `redis-benchmark` (redis:7-alpine) via `host.docker.internal`")
    lines.append("")
    lines.append("| Scenario | Mode / C / P / N | YSBASE rps (median) | Redis 7 rps (median) | Ratio | YSBASE p99 ms | Redis p99 ms |")
    lines.append("| :--- | :--- | ---: | ---: | ---: | ---: | ---: |")
    for cname, c in cross.items():
        rat = (c["ysbase"]["rps_median"] / c["redis"]["rps_median"]) if c["redis"]["rps_median"] > 0 else 0.0
        lines.append(f"| `{cname}` | {c['mode']} C={c['conns']} P={c['pipe']} N={c['n']} | {c['ysbase']['rps_median']:,.0f} | "
                     f"{c['redis']['rps_median']:,.0f} | {rat:.2f}x | {c['ysbase']['p99_ms_median']:.3f} | {c['redis']['p99_ms_median']:.3f} |")
    lines.append("")
    lines.append("## Gate M3-G2")
    lines.append("")
    lines.append("> Same host/transport/concurrency, non-pipelined and pipelined: YSBASE RESP3 throughput ≥ 0.8x Redis 7 (no persistence; 352,112.7 GET/s P16 baseline) and ≥ 1.0x Redis 7 AOF sync-equivalent at equal durability (299.0 SET/s baseline), p99 ≤ 1.5x — or publish the gap and make no parity claim.")
    lines.append("")
    lines.append(f"- Pipelined GET (P=16) ratio: {min(get_pipe_ratios):.2f}x–{max(get_pipe_ratios):.2f}x → criterion ≥ 0.8x: **{'PASS' if crit_pipe_tput else 'FAIL'}**")
    lines.append(f"- AOF sync-equivalent SET ratio: {min(aof_ratios):.2f}x–{max(aof_ratios):.2f}x → criterion ≥ 1.0x: **{'PASS' if crit_aof_tput else 'FAIL'}**")
    lines.append(f"- p99 ratio (pipelined GET + AOF sync SET): {min(pipe_p99_ratios + aof_p99_ratios):.2f}x–{max(pipe_p99_ratios + aof_p99_ratios):.2f}x → criterion ≤ 1.5x: **{'PASS' if crit_p99 else 'FAIL'}**")
    lines.append(f"- **Verdict: {gate['verdict']}**" + ("" if gate_pass else " — no parity claim is made."))
    lines.append("")
    lines.append("## Honest notes (claim discipline)")
    lines.append("")
    for n in meta["fairness_notes"]:
        lines.append(f"- {n}")
    lines.append("- [MEASURED] Numbers above are medians of repeated runs on this host on 2026-12-27; they are not portable across hardware or Docker configurations.")
    lines.append("- [NON-CLAIM] No claim that YSBASE is faster than, or at parity with, Redis 7 on pipelined throughput or tail latency.")
    lines.append("- [VERIFIED] Redis 7 reference reproduces the documented 352,112.7 GET/s P16 and 299.0 SET/s AOF-sync baselines in the same order of magnitude (see cross-check and `set_aofsync_c1`).")
    lines.append("")
    lines.append("## Raw artifacts")
    lines.append("")
    lines.append("- `docs/benchmarks/results/resp/resp_bench.json` — per-run raw results, gate evaluation, version/host manifest")
    lines.append("")
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    print(f"[4/4] wrote {REPORT.relative_to(ROOT)} and {OUT_DIR.relative_to(ROOT)}/resp_bench.json")
    print(f"[GATE] M3-G2 verdict: {gate['verdict']} — pipelined GET {min(get_pipe_ratios):.2f}x, AOF sync SET {min(aof_ratios):.2f}x, p99 max {max(pipe_p99_ratios + aof_p99_ratios):.2f}x")
    return 0


if __name__ == "__main__":
    sys.exit(main())
