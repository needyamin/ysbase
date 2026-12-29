#!/usr/bin/env python3
"""M5-T4 soak-ladder runner.

Builds tools/reliability/soak_worker.matrix and tools/reliability/soak_gate_worker.matrix
(Spid3r AOT) and drives the soak ladder:

  calibrate  closed-loop run of the declared soak mix (durable STRICT
             StorageEngine puts/gets, SQL FORCE-RLS SELECT, time-based
             checkpoint + compact) measuring the peak service rate P on this
             host. The ladder's offered load is 2 x P.
  rung       open-loop paced run at 2 x P. The worker schedules slots at
             1/(2P) and sheds slots it cannot start on schedule (counted,
             never queued); OS sampling every --sample-s records RSS, handles
             (fds), threads and data-dir bytes; per-window worker stats record
             served ops, shed slots, coordinated-omission-corrected and
             service latency percentiles, GC counters and max STW pause. At
             the end the worker checkpoints, verifies the data directory,
             reopens fresh and checks every written key. The evidence JSON is
             evaluated by the AOT gate evaluator (src/ops/soak.matrix).
  gate       see tools/gates/soak_gate.py (ladder verdict over the four rungs).

Rungs: smoke (120 s harness check, not part of the ladder) and the ladder
rungs 24h / 72h / 7d / 30d.

Usage:
  python tools/reliability/soak_runner.py calibrate [--duration-s 30]
  python tools/reliability/soak_runner.py rung --stage smoke [--duration-s 120]
  python tools/reliability/soak_runner.py rung --stage 24h
"""

from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

if os.name == "nt":
    import ctypes.wintypes as wt
else:
    wt = None

ROOT = Path(__file__).resolve().parent.parent.parent
EXE_SUFFIX = ".exe" if os.name == "nt" else ""
OUT_DIR = ROOT / "docs" / "benchmarks" / "results" / "reliability"
SOAK_DIR = OUT_DIR / "soak"
WORKER_SRC = ROOT / "tools" / "reliability" / "soak_worker.matrix"
WORKER_EXE = ROOT / "build" / f"soak_worker{EXE_SUFFIX}"
GATE_SRC = ROOT / "tools" / "reliability" / "soak_gate_worker.matrix"
GATE_EXE = ROOT / "build" / f"soak_gate_worker{EXE_SUFFIX}"
CALIB_PATH = OUT_DIR / "m5_t4_calibration.json"
WORK_ROOT = ROOT / "bench_tmp" / "m5_soak"

STAGES = {
    "smoke": {"required_s": 240, "ladder": False},
    "24h": {"required_s": 86400, "ladder": True},
    "72h": {"required_s": 259200, "ladder": True},
    "7d": {"required_s": 604800, "ladder": True},
    "30d": {"required_s": 2592000, "ladder": True},
}

THRESHOLDS = {
    "rss_drift_pct": 1.0,
    "gc_pause_budget_ms": 50.0,
    "fd_delta_max": 2.0,
    "thread_delta_max": 2.0,
    "disk_drift_pct": 1.0,
    "p99_regression_pct": 10.0,
    "throughput_regression_pct": 10.0,
}


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def host_info() -> dict:
    return {
        "os": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "python": platform.python_version(),
        "logical_cpus": os.cpu_count(),
    }


# ------------------------------------------------------------------ build helpers

def find_spid3r() -> Path:
    exe = "spid3r.exe" if os.name == "nt" else "spid3r"
    cands = []
    env = os.environ.get("SPID3R_BIN", "").strip()
    if env:
        cands.append(Path(env))
    cands.extend([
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


def ensure_binary(spid3r: Path, src: Path, exe: Path) -> None:
    need = not exe.is_file()
    if not need:
        exe_m = exe.stat().st_mtime
        if src.stat().st_mtime > exe_m:
            need = True
        for p in list((ROOT / "src").rglob("*.matrix")) + list((ROOT / "tools").glob("*.matrix")):
            if p.stat().st_mtime > exe_m:
                need = True
                break
    if not need:
        return
    exe.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        [str(spid3r), "build", str(src), "--release", "-o", str(exe)],
        cwd=str(ROOT), capture_output=True, text=True, timeout=600,
    )
    if r.returncode != 0 or not exe.is_file():
        raise RuntimeError(f"build failed for {src.name}:\n{r.stdout}\n{r.stderr}")


# ------------------------------------------------------------------ OS sampling

class ProcSampler:
    """Samples RSS (KiB), handle/fd count and thread count of one process."""

    def __init__(self) -> None:
        self._win = os.name == "nt"
        if self._win:
            self._k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._psapi = ctypes.WinDLL("psapi", use_last_error=True)
            self._k32.OpenProcess.restype = wt.HANDLE
            self._k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
            self._k32.CloseHandle.argtypes = [wt.HANDLE]
            self._k32.GetProcessHandleCount.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
            self._k32.CreateToolhelp32Snapshot.restype = wt.HANDLE
            self._k32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
            self._psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.c_void_p, wt.DWORD]

            class PMC(ctypes.Structure):
                _fields_ = [
                    ("cb", wt.DWORD), ("PageFaultCount", wt.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                    ("PrivateUsage", ctypes.c_size_t),
                ]

            class TE32(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wt.DWORD), ("cntUsage", wt.DWORD), ("th32ThreadID", wt.DWORD),
                    ("th32OwnerProcessID", wt.DWORD), ("tpBasePri", wt.LONG),
                    ("tpDeltaPri", wt.LONG), ("dwFlags", wt.DWORD),
                ]

            self._PMC = PMC
            self._TE32 = TE32
            self._pmc = PMC()
            self._pmc.cb = ctypes.sizeof(PMC)

    def sample(self, pid: int) -> dict | None:
        if self._win:
            return self._sample_win(pid)
        return self._sample_linux(pid)

    def _sample_win(self, pid: int) -> dict | None:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        PROCESS_VM_READ = 0x0010
        TH32CS_SNAPTHREAD = 0x00000004
        h = self._k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid)
        if not h:
            return None
        try:
            if not self._psapi.GetProcessMemoryInfo(h, ctypes.byref(self._pmc), self._pmc.cb):
                return None
            hc = wt.DWORD(0)
            fds = 0
            if self._k32.GetProcessHandleCount(h, ctypes.byref(hc)):
                fds = int(hc.value)
        finally:
            self._k32.CloseHandle(h)
        threads = 0
        snap = self._k32.CreateToolhelp32Snapshot(TH32CS_SNAPTHREAD, 0)
        if snap and snap != wt.HANDLE(-1).value:
            try:
                te = self._TE32()
                te.dwSize = ctypes.sizeof(self._TE32)
                ok = self._k32.Thread32First(snap, ctypes.byref(te))
                while ok:
                    if te.th32OwnerProcessID == pid:
                        threads += 1
                    ok = self._k32.Thread32Next(snap, ctypes.byref(te))
            finally:
                self._k32.CloseHandle(snap)
        return {"rss_kib": int(self._pmc.WorkingSetSize // 1024), "fds": fds, "threads": threads}

    def _sample_linux(self, pid: int) -> dict | None:
        try:
            rss_kib = 0
            threads = 0
            with open(f"/proc/{pid}/status", "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        rss_kib = int(line.split()[1])
                    elif line.startswith("Threads:"):
                        threads = int(line.split()[1])
            fds = len(os.listdir(f"/proc/{pid}/fd"))
            return {"rss_kib": rss_kib, "fds": fds, "threads": threads}
        except OSError:
            return None


def dir_bytes(path: Path) -> int:
    total = 0
    try:
        for root, _dirs, files in os.walk(path):
            for fn in files:
                try:
                    total += os.path.getsize(os.path.join(root, fn))
                except OSError:
                    pass
    except OSError:
        pass
    return total


def rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


# ------------------------------------------------------------------ calibrate

def run_calibrate(spid3r: Path, duration_s: int, keyspace: int, ckpt_ms: int, compact_bytes: int, out_path: Path) -> dict:
    ensure_binary(spid3r, WORKER_SRC, WORKER_EXE)
    ensure_binary(spid3r, GATE_SRC, GATE_EXE)
    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    data_dir = WORK_ROOT / "calib"
    run_json = WORK_ROOT / "calib_run.json"
    if data_dir.exists():
        shutil.rmtree(data_dir)
    if run_json.exists():
        run_json.unlink()
    cmd = [
        str(WORKER_EXE), "calibrate", rel(data_dir), rel(run_json),
        str(duration_s), str(keyspace), str(ckpt_ms), str(compact_bytes),
    ]
    t0 = time.time()
    r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=duration_s + 180)
    elapsed = time.time() - t0
    out_tail = (r.stdout + r.stderr).strip().splitlines()[-3:]
    if r.returncode != 0 or not run_json.is_file():
        raise RuntimeError(f"calibration failed rc={r.returncode}: {' | '.join(out_tail)}")
    m = json.loads(run_json.read_text(encoding="utf-8"))
    verify = m.get("verify", {})
    if int(m.get("errors", 1)) != 0 or not verify.get("verify_ok") or int(verify.get("lost_strict", 1)) != 0:
        raise RuntimeError(f"calibration durability check failed: errors={m.get('errors')} verify={verify}")
    peak = float(m["ops_per_s"])
    if peak <= 0.0:
        raise RuntimeError("calibration measured a non-positive peak rate")
    doc = {
        "schema": "ysbase.m5_t4_calibration/1",
        "generated_at_utc": utc_now(),
        "host": host_info(),
        "workload": "m5_soak_oltp_v1",
        "definition": (
            "Reference peak P = measured closed-loop peak service rate of the declared soak mix "
            "(80% durable STRICT StorageEngine put, 19% verified get, 1% SQL FORCE-RLS SELECT, "
            "time-based checkpoint + compact) on this host. The soak ladder runs at 2 x P offered "
            "load: slots are scheduled at 1/(2P); slots the single in-flight worker cannot start "
            "on schedule are shed and counted (never queued), latency is measured from the "
            "scheduled slot (coordinated-omission corrected)."
        ),
        "params": {
            "duration_s": duration_s, "keyspace": keyspace, "ckpt_ms": ckpt_ms,
            "compact_bytes": compact_bytes,
        },
        "measurement": m,
        "reference_peak_ops_s": peak,
        "offered_multiplier": 2.0,
        "offered_ops_s": peak * 2.0,
        "wall_s": round(elapsed, 2),
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(
        f"M5_T4_CALIBRATION_OK peak_ops_s={peak:.2f} offered_ops_s={peak * 2.0:.2f} "
        f"p50_us={m['p50_us']} p99_us={m['p99_us']} p999_us={m['p999_us']} "
        f"ops={m['ops']} ckpts={m.get('ckpts_done')} compacts={m.get('compacts_done')}"
    )
    return doc


# ------------------------------------------------------------------ rung

def evaluate_rung(ev: dict) -> dict:
    tmp = WORK_ROOT / f"{ev['stage']}_gate_input.json"
    tmp.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(json.dumps(ev), encoding="utf-8")
    r = subprocess.run([str(GATE_EXE), "rung", rel(tmp)], cwd=str(ROOT), capture_output=True, text=True, timeout=120)
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError(f"gate evaluator failed rc={r.returncode}: {r.stderr.strip()[:300]}")
    return json.loads(r.stdout.strip().splitlines()[-1])


def run_rung(spid3r: Path, stage: str, args) -> int:
    if stage not in STAGES:
        print(f"unknown stage {stage}; expected one of {', '.join(STAGES)}")
        return 2
    required_s = STAGES[stage]["required_s"]
    duration_s = int(args.duration_s) if args.duration_s else required_s
    window_ms = int(args.window_ms) if args.window_ms else (2000 if stage == "smoke" else 60000)
    sample_s = float(args.sample_s) if args.sample_s else (2.0 if stage == "smoke" else 30.0)
    ckpt_ms = int(args.ckpt_ms) if args.ckpt_ms else (2000 if stage == "smoke" else 10000)
    keyspace = int(args.keyspace)
    compact_bytes = int(args.compact_bytes)

    calib_path = Path(args.calibration)
    if not calib_path.is_file():
        print(f"[soak] calibration missing ({calib_path}); running calibrate first")
        run_calibrate(spid3r, args.calib_s, keyspace, ckpt_ms, compact_bytes, calib_path)
    calib = json.loads(calib_path.read_text(encoding="utf-8"))
    peak = float(calib["reference_peak_ops_s"])
    offered = float(args.offered_ops_s) if args.offered_ops_s else peak * float(calib.get("offered_multiplier", 2.0))

    ensure_binary(spid3r, WORKER_SRC, WORKER_EXE)
    ensure_binary(spid3r, GATE_SRC, GATE_EXE)
    WORK_ROOT.mkdir(parents=True, exist_ok=True)
    SOAK_DIR.mkdir(parents=True, exist_ok=True)

    data_dir = WORK_ROOT / stage
    stats_path = WORK_ROOT / f"{stage}_stats.jsonl"
    final_path = WORK_ROOT / f"{stage}_final.json"
    samples_path = SOAK_DIR / f"{stage}_samples.jsonl"
    if data_dir.exists():
        shutil.rmtree(data_dir)
    for p in (stats_path, final_path, samples_path):
        if p.exists():
            p.unlink()

    cmd = [
        str(WORKER_EXE), "soak", rel(data_dir), rel(stats_path), rel(final_path),
        str(duration_s), f"{offered:.4f}", str(window_ms), str(keyspace), str(ckpt_ms), str(compact_bytes),
    ]
    sampler = ProcSampler()
    started_utc = utc_now()
    t0 = time.monotonic()
    proc = subprocess.Popen(cmd, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    samples = []
    sample_next = t0
    with open(samples_path, "w", encoding="utf-8") as sf:
        while proc.poll() is None:
            now = time.monotonic()
            elapsed = now - t0
            if elapsed >= duration_s + 0.25:
                time.sleep(0.1)
                continue
            if now >= sample_next:
                ps = sampler.sample(proc.pid)
                if ps is not None:
                    s = {
                        "t_ms": int(elapsed * 1000),
                        "rss_kib": ps["rss_kib"],
                        "fds": ps["fds"],
                        "threads": ps["threads"],
                        "disk_bytes": dir_bytes(data_dir),
                    }
                    samples.append(s)
                    sf.write(json.dumps(s) + "\n")
                    sf.flush()
                    print(
                        f"[soak {stage}] t={elapsed:7.1f}s rss={ps['rss_kib'] / 1024.0:7.1f}MiB "
                        f"fds={ps['fds']:4d} thr={ps['threads']:2d} disk={s['disk_bytes'] / 1048576.0:6.2f}MiB",
                        flush=True,
                    )
                sample_next = now + sample_s
            time.sleep(0.05)
        out = proc.stdout.read() if proc.stdout else ""
    wall_s = time.monotonic() - t0
    ended_utc = utc_now()
    rc = proc.returncode
    out_tail = [ln for ln in out.strip().splitlines()[-5:]]

    windows = []
    if stats_path.is_file():
        for ln in stats_path.read_text(encoding="utf-8").splitlines():
            ln = ln.strip()
            if ln:
                try:
                    w = json.loads(ln)
                except json.JSONDecodeError:
                    continue
                if w.get("type") == "window":
                    windows.append(w)
    final = None
    if final_path.is_file():
        try:
            final = json.loads(final_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            final = None

    verify = (final or {}).get("verify", {})
    verify_ok = bool(verify.get("verify_ok") and verify.get("reopen_ok") and verify.get("final_ckpt_ok")) if final else False
    crc_errors = int(verify.get("verify_errors", 1)) if final else 1
    lost_strict = int(verify.get("lost_strict", 1)) if final else 1
    errors = int(final.get("errors", 1)) if final else 1
    panics = 0 if final is not None else 1
    measured_s = (float(final["duration_ms"]) / 1000.0) if final else round(wall_s, 3)

    ev = {
        "schema": "ysbase.m5_t4_soak_rung/1",
        "stage": stage,
        "ladder": bool(STAGES[stage]["ladder"]),
        "required_s": required_s,
        "duration_s": round(measured_s, 3),
        "contiguous": final is not None,
        "worker_exit": rc,
        "started_utc": started_utc,
        "ended_utc": ended_utc,
        "wall_s": round(wall_s, 2),
        "host": host_info(),
        "calibration": {
            "reference_peak_ops_s": peak,
            "offered_multiplier": float(calib.get("offered_multiplier", 2.0)),
            "offered_ops_s": offered,
            "calibrated_at_utc": calib.get("generated_at_utc"),
            "calibration_path": rel(calib_path) if calib_path.is_relative_to(ROOT) else str(calib_path),
        },
        "params": {
            "window_ms": window_ms, "sample_s": sample_s, "ckpt_ms": ckpt_ms,
            "keyspace": keyspace, "compact_bytes": compact_bytes,
        },
        "samples": samples,
        "windows": windows,
        "ckpts": (final or {}).get("ckpts", []),
        "deciles": (final or {}).get("deciles", []),
        "errors": errors,
        "crc_errors": crc_errors,
        "lost_strict": lost_strict,
        "panics": panics,
        "verify_ok": verify_ok,
        "thresholds": dict(THRESHOLDS),
        "worker_stdout_tail": out_tail,
        "summary": {
            "ops_served": (final or {}).get("ops_served", 0),
            "ops_shed": (final or {}).get("ops_shed", 0),
            "puts": (final or {}).get("puts", 0),
            "gets": (final or {}).get("gets", 0),
            "sql_checks": (final or {}).get("sql_checks", 0),
            "ckpts_done": (final or {}).get("ckpts_done", 0),
            "compacts_done": (final or {}).get("compacts_done", 0),
            "windows": len(windows),
            "samples": len(samples),
            "ckpts": len((final or {}).get("ckpts", [])),
            "verify": verify,
            "gc_final": (final or {}).get("gc_final", {}),
        },
    }
    gate_res = evaluate_rung(ev)
    ev["gates"] = gate_res["gates"]
    ev["derived"] = gate_res["derived"]
    ev["failed_gates"] = gate_res["failed_gates"]
    ev["all_pass"] = bool(gate_res["all_pass"])
    ev["verdict"] = gate_res["verdict"]

    out_path = Path(args.out) if args.out else (SOAK_DIR / f"{stage}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(ev, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    g = ev["gates"]
    d = ev["derived"]
    print(
        f"[soak {stage}] verdict={ev['verdict']} served={ev['summary']['ops_served']} shed={ev['summary']['ops_shed']} "
        f"shed_pct={d['shed_pct']:.1f}% errors={errors} crc={crc_errors} lost={lost_strict} verify={verify_ok} "
        f"duration_s={ev['duration_s']}"
    )
    print(
        f"[soak {stage}] rss {g['rss_drift']['baseline_kib'] / 1024.0:.1f}->{g['rss_drift']['final_kib'] / 1024.0:.1f} MiB "
        f"drift={g['rss_drift']['drift_pct']:+.3f}% (<= {THRESHOLDS['rss_drift_pct']}%) | "
        f"gc max_stw={g['gc_pause']['max_stw_ms']:.2f} ms (<= {THRESHOLDS['gc_pause_budget_ms']} ms, "
        f"minor={g['gc_pause']['minor_collections']} full={g['gc_pause']['full_collections']}) | "
        f"fds {g['fd_threads']['fd_baseline']:.0f}->{g['fd_threads']['fd_final']:.0f} "
        f"threads {g['fd_threads']['thread_baseline']:.0f}->{g['fd_threads']['thread_final']:.0f}"
    )
    print(
        f"[soak {stage}] disk {g['disk_growth']['baseline_bytes'] / 1048576.0:.2f}->{g['disk_growth']['final_bytes'] / 1048576.0:.2f} MiB "
        f"drift={g['disk_growth']['drift_pct']:+.3f}% (<= {THRESHOLDS['disk_drift_pct']}%) | "
        f"p99 {g['tail_latency']['p99_baseline_us']:.0f}->{g['tail_latency']['p99_final_us']:.0f} us "
        f"reg={g['tail_latency']['p99_regression_pct']:+.2f}% (<= {THRESHOLDS['p99_regression_pct']}%) | "
        f"rate {g['throughput']['rate_baseline']:.1f}->{g['throughput']['rate_final']:.1f} ops/s "
        f"reg={g['throughput']['regression_pct']:+.2f}% (<= {THRESHOLDS['throughput_regression_pct']}%)"
    )
    if ev["failed_gates"]:
        print(f"[soak {stage}] FAILED GATES: {', '.join(ev['failed_gates'])}")
    print(f"[soak {stage}] evidence: {out_path}")
    print(f"M5_T4_{stage.upper()}_{'PASS' if ev['all_pass'] else 'FAIL'}")
    return 0 if ev["all_pass"] else 1


def main() -> int:
    ap = argparse.ArgumentParser(description="M5-T4 soak-ladder runner")
    sub = ap.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("calibrate", help="measure the reference peak rate P and derive 2x P")
    c.add_argument("--duration-s", type=int, default=30)
    c.add_argument("--keyspace", type=int, default=4096)
    c.add_argument("--ckpt-ms", type=int, default=10000)
    c.add_argument("--compact-bytes", type=int, default=8388608)
    c.add_argument("--out", default=str(CALIB_PATH))

    r = sub.add_parser("rung", help="run one soak rung")
    r.add_argument("--stage", required=True, choices=list(STAGES))
    r.add_argument("--duration-s", type=int, default=0, help="override duration (evidence keeps the stage requirement)")
    r.add_argument("--window-ms", type=int, default=0)
    r.add_argument("--sample-s", type=float, default=0.0)
    r.add_argument("--ckpt-ms", type=int, default=0)
    r.add_argument("--keyspace", type=int, default=4096)
    r.add_argument("--compact-bytes", type=int, default=8388608)
    r.add_argument("--calibration", default=str(CALIB_PATH))
    r.add_argument("--calib-s", type=int, default=30, help="calibration duration if calibration is missing")
    r.add_argument("--offered-ops-s", type=float, default=0.0, help="override offered rate (recorded in evidence)")
    r.add_argument("--out", default="")

    args = ap.parse_args()
    spid3r = find_spid3r()
    if args.cmd == "calibrate":
        run_calibrate(spid3r, args.duration_s, args.keyspace, args.ckpt_ms, args.compact_bytes, Path(args.out))
        return 0
    if args.cmd == "rung":
        return run_rung(spid3r, args.stage, args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
