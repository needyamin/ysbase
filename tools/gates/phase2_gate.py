#!/usr/bin/env python3
"""Phase 2 Verification Gate:
  1. Builds ysbased.exe + bench/stress clients via Spid3r release AOT
  2. Runs tests/test_phase2_wire_and_wal.matrix + core regression suites
  3. Runs 10,000-connection simultaneous hold + active query test (2 x 5,000 client procs)
  4. Writes docs/benchmarks/results/pgwire/phase2_gate.json
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "tools"))
from _spid3r_env import EXE_SUFFIX, find_spid3r  # noqa: E402

SPID3R = find_spid3r()
YSBASED = ROOT / "build" / f"ysbased{EXE_SUFFIX}"
CONN10K = ROOT / "build" / "ci" / f"conn10k_client{EXE_SUFFIX}"
OUT_JSON = ROOT / "docs" / "benchmarks" / "results" / "pgwire" / "phase2_gate.json"


def build_bin(src: Path, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        [str(SPID3R), "build", str(src), "--release", "-o", str(out)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=300,
    )
    if r.returncode != 0 or not out.is_file():
        raise RuntimeError(f"build failed {src}: {(r.stdout + r.stderr)[-800:]}")


def run_test(name: str, src: Path) -> dict:
    exe = ROOT / "build" / "ci" / f"_p2_{name}{EXE_SUFFIX}"
    build_bin(src, exe)
    try:
        r = subprocess.run([str(exe)], cwd=str(ROOT), capture_output=True, text=True, timeout=180)
        lines = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
        return {"name": name, "ok": r.returncode == 0, "rc": r.returncode, "tail": lines[-1] if lines else "", "stderr": (r.stderr or "")[-200:]}
    finally:
        if exe.exists():
            exe.unlink(missing_ok=True)


def get_process_rss_mib(pid: int) -> float:
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", f"(Get-Process -Id {pid} -ErrorAction SilentlyContinue).WorkingSet64"],
            capture_output=True, text=True, timeout=5,
        )
        val = r.stdout.strip()
        if val.isdigit():
            return round(int(val) / (1024 * 1024), 2)
    except Exception:
        pass
    return -1.0


def run_conn_scale(proto: str, total: int = 10000, procs: int = 2, active_each: int = 200, queries: int = 3) -> dict:
    args = [str(YSBASED), "serve", "--max-conns", "16384", "--resp-max-conns", "16384", "--workers", "8", "--mux-queue", "4096"]
    if proto == "resp":
        args += ["--resp-listen", "127.0.0.1:0", "--resp-only"]
        prefix = "YSBASE_RESP_LISTENING"
    else:
        args += ["--listen", "127.0.0.1:0"]
        prefix = "YSBASE_LISTENING"

    srv = subprocess.Popen(args, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    try:
        addr = ""
        deadline = time.time() + 15
        while time.time() < deadline:
            ln = srv.stdout.readline().strip()
            if ln.startswith(prefix):
                addr = ln.split(" ", 1)[1]
                break
            if srv.poll() is not None:
                break
        if not addr:
            return {"proto": proto, "ok": False, "error": "server failed to start"}

        rss_before = get_process_rss_mib(srv.pid)
        per_proc = total // procs
        children = []
        t0 = time.perf_counter()
        for _ in range(procs):
            p = subprocess.Popen(
                [str(CONN10K), addr, proto, str(per_proc), str(active_each), str(queries), "1500"],
                cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            children.append(p)
        peak_rss = rss_before
        results = []
        opened = 0
        open_errs = 0
        q_ok = 0
        q_err = 0
        # Sample RSS while all 10k connections are held open
        while any(p.poll() is None for p in children):
            cur_rss = get_process_rss_mib(srv.pid)
            if cur_rss > peak_rss:
                peak_rss = cur_rss
            time.sleep(0.5)
        for p in children:
            out, err = p.communicate(timeout=180)
            m = re.search(
                r"CONN10K_RESULT proto=(\w+) target=(\d+) opened=(\d+) open_errs=(\d+) open_ms=(\d+) q_ok=(\d+) q_err=(\d+) query_ms=(\d+)",
                out or "",
            )
            if m:
                opened += int(m.group(3))
                open_errs += int(m.group(4))
                q_ok += int(m.group(6))
                q_err += int(m.group(7))
                results.append(m.group(0))
            else:
                open_errs += per_proc
                results.append((out + err)[-200:])
        elapsed = round(time.perf_counter() - t0, 2)
        return {
            "proto": proto, "target": total, "opened": opened, "open_errs": open_errs,
            "q_ok": q_ok, "q_err": q_err, "elapsed_s": elapsed,
            "rss_before_mib": rss_before, "rss_peak_mib": peak_rss,
            "ok": (opened == total and open_errs == 0 and q_err == 0),
            "details": results,
        }
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()


def main() -> int:
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    tests = [
        ("phase2_wire_and_wal", ROOT / "tests" / "test_phase2_wire_and_wal.matrix"),
        ("mux", ROOT / "tests" / "test_mux.matrix"),
        ("copy_recovery", ROOT / "tests" / "test_copy_recovery.matrix"),
        ("resp_protocol", ROOT / "tests" / "test_resp_protocol.matrix"),
        ("resp_server", ROOT / "tests" / "test_resp_server.matrix"),
        ("pgwire_db_driver", ROOT / "tests" / "test_pgwire_db_driver.matrix"),
        ("storage_durability", ROOT / "tests" / "test_storage_durability.matrix"),
    ]
    test_results = []
    for name, src in tests:
        tr = run_test(name, src)
        test_results.append(tr)
        print(f"[p2-test] {name}: ok={tr['ok']} -> {tr['tail']}", flush=True)
        if not tr["ok"]:
            print(f"  STDERR: {tr['stderr']}", flush=True)

    # Check RESP 10k connections (2 x 5,000) and pgwire 10k connections (2 x 5,000)
    build_bin(ROOT / "benchmarks" / "conn10k_client.matrix", CONN10K)
    conn_resp = run_conn_scale("resp", total=10000, procs=2, active_each=200, queries=3)
    print(f"[p2-10k-resp] ok={conn_resp['ok']} opened={conn_resp.get('opened')} open_errs={conn_resp.get('open_errs')} q_ok={conn_resp.get('q_ok')} q_err={conn_resp.get('q_err')} rss={conn_resp.get('rss_before_mib')}->{conn_resp.get('rss_peak_mib')}MiB elapsed={conn_resp.get('elapsed_s')}s", flush=True)
    conn_pg = run_conn_scale("pg", total=10000, procs=2, active_each=200, queries=3)
    print(f"[p2-10k-pg] ok={conn_pg['ok']} opened={conn_pg.get('opened')} open_errs={conn_pg.get('open_errs')} q_ok={conn_pg.get('q_ok')} q_err={conn_pg.get('q_err')} rss={conn_pg.get('rss_before_mib')}->{conn_pg.get('rss_peak_mib')}MiB elapsed={conn_pg.get('elapsed_s')}s", flush=True)

    all_ok = all(t["ok"] for t in test_results) and conn_resp["ok"] and conn_pg["ok"]
    doc = {
        "schema": "ysbase.phase2_gate/1",
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "status": "PASS" if all_ok else "FAIL",
        "tests": test_results,
        "conn10k_resp": conn_resp,
        "conn10k_pg": conn_pg,
    }
    OUT_JSON.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print(f"[p2-gate] report={OUT_JSON}")
    if all_ok:
        print("PHASE2_GATE_OK")
        return 0
    print("PHASE2_GATE_FAIL")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
