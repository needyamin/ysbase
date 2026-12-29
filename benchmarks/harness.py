#!/usr/bin/env python3
"""YSBASE benchmark harness v2 (M0).

Implements the measurement protocol from masterplan.html section 6:
  - >= 5 runs per workload, reporting median / min / max
  - error and timeout accounting
  - RSS / CPU / disk-write capture for each child process
  - JSON artifact per run + aggregate artifact following the §6.4 schema
  - Markdown report generator
  - HdrHistogram (3 significant figures) with coordinated-omission correction
    for the open-loop latency probe (benchmarks/co_latency.matrix)

Suites:
  phase7  Reproduces the PHASE7 embedded rows using build/embedded_oltp.exe
          and compares each row's median ops/s against the published PHASE7 values
          with the M0-G1 tolerance (+/-15%).
  co      Runs build/co_latency.exe (fixed-rate open loop, 20k samples per
          workload) and reports raw vs coordinated-omission-corrected percentiles.
  all     Both suites.

Usage (from repo root):
  python benchmarks/harness.py --suite all --runs 5
"""

from __future__ import annotations

import argparse
import ctypes
import datetime as dt
import hashlib
import json
import math
import os
import platform
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXE_SUFFIX = ".exe" if os.name == "nt" else ""
PHASE7_BIN = ROOT / "build" / f"embedded_oltp{EXE_SUFFIX}"
CO_BIN = ROOT / "build" / f"co_latency{EXE_SUFFIX}"
DEFAULT_OUT = ROOT / "docs" / "benchmarks" / "results" / "embedded"
DEFAULT_REPORT = ROOT / "docs" / "benchmarks" / "harness_report.md"
TOLERANCE_PCT = 15.0

# Published PHASE7 embedded rows (docs/benchmarks/embedded_oltp.md, 26 Dec 2026).
PHASE7_BASELINE = {
    ("pk_get", "CACHE"): 1199549.9,
    ("incr", "CACHE"): 1628492.1,
    ("upsert", "TURBO"): 132116.1,
    ("upsert", "STRICT_B1"): 769.4,
    ("upsert", "STRICT_B64"): 40880.6,
    ("pk_get_cold", "STRICT"): 24948.9,
    ("partition_pruned_scan", "STRICT"): 1919.2,
}

PHASE7_DATA_DIRS = ("p7_turbo", "p7_strict", "p7_strict_b64", "p7_cold5x")

# Set by main() when CPU pinning is enabled; recorded in every aggregate artifact.
PIN_INFO: dict = {"applied": False, "requested_cpu": None, "method": "none", "note": "not pinned"}

# M0-G1 amendment (26 Dec 2026, owner-approved): the two fsync-bound rows are
# verified with a PHASE7-calibrated fsync model instead of a host-dependent
# absolute ops/s comparison. Host raw fsync latency toggles between ~1.16 ms and
# ~2.9 ms on this machine; PHASE7 was captured in the fast mode. The model keeps
# the engine property under test: STRICT_B1 performs exactly one host fsync per
# op, and STRICT_B64 amortises one fsync across a 64-op batch with the same
# per-batch overhead as PHASE7.
FSYNC_BOUND_ROWS = {("upsert", "STRICT_B1"), ("upsert", "STRICT_B64")}
PHASE7_B1_OPS = 769.4
PHASE7_B64_OPS = 40880.6
PHASE7_BATCH_SIZE = 64
PHASE7_BATCH_OPS = 2000


def fsync_model_calibration() -> dict:
    t1 = 1000.0 / PHASE7_B1_OPS  # ms per single-op sync (STRICT_B1: 1 sync/op)
    batches = PHASE7_BATCH_OPS / PHASE7_BATCH_SIZE
    t_batch = (PHASE7_BATCH_OPS / PHASE7_B64_OPS * 1000.0) / batches  # ms per 64-op batch
    return {
        "phase7_b1_ops_s": PHASE7_B1_OPS,
        "phase7_b64_ops_s": PHASE7_B64_OPS,
        "phase7_batch_size": PHASE7_BATCH_SIZE,
        "phase7_t1_ms": round(t1, 4),
        "phase7_t_batch_ms": round(t_batch, 4),
        "phase7_batch_overhead_ms": round(t_batch - t1, 4),
    }


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def run_cmd(cmd: list[str], cwd: Path | None = None, timeout: int = 30) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, cwd=str(cwd or ROOT), capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or "").strip()
    except FileNotFoundError:
        return 127, ""
    except subprocess.TimeoutExpired:
        return 124, ""


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso_z(t: dt.datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def median_or_none(vals: list[float]) -> float | None:
    return statistics.median(vals) if vals else None


def round_list(vals: list[float], nd: int = 1) -> list[float]:
    return [round(v, nd) for v in vals]


def rel_or_abs(p: Path) -> str:
    try:
        return str(Path(p).resolve().relative_to(ROOT.resolve())).replace("\\", "/")
    except ValueError:
        return str(p).replace("\\", "/")


def git_commit() -> str:
    rc, out = run_cmd(["git", "rev-parse", "HEAD"])
    return out if rc == 0 else "unknown"


def spid3r_version() -> str:
    env_sp = os.environ.get("SPID3R_BIN", "").strip()
    candidates = [Path(env_sp)] if env_sp else []
    candidates.extend([
        Path(shutil.which("spid3r") or ""),
        ROOT / "spid3r-bin" / f"spid3r{EXE_SUFFIX}",
        ROOT.parent / "spid3r" / "target" / "release" / "spid3r.exe",
        ROOT.parent / "spid3r" / "target" / "release" / "spid3r",
    ])
    for cand in candidates:
        if cand and Path(cand).is_file():
            rc, out = run_cmd([str(cand), "version"], timeout=30)
            if rc == 0:
                m = re.search(r"Version\s+([0-9][^\s]*)", out)
                if m:
                    return m.group(1)
    return "unknown"


def host_manifest() -> dict:
    cpu = platform.processor() or "unknown"
    ram_gb = 0.0
    if sys.platform == "win32":
        try:
            import winreg  # type: ignore

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE,
                r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            ) as k:
                cpu = str(winreg.QueryValueEx(k, "ProcessorNameString")[0]).strip()
        except Exception:
            pass
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                ram_gb = round(st.ullTotalPhys / (1024 ** 3), 1)
        except Exception:
            pass
    else:
        try:
            ram_gb = round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1024 ** 3), 1)
        except Exception:
            pass
        try:
            for line in Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines():
                if line.lower().startswith("model name"):
                    cpu = line.split(":", 1)[1].strip()
                    break
        except Exception:
            pass
    return {
        "hostname": platform.node(),
        "os": platform.platform(),
        "cpu": cpu,
        "logical_cpus": os.cpu_count(),
        "ram_gb": ram_gb,
        "python": platform.python_version(),
    }


def pin_to_cpu(cpu: int) -> dict:
    """Pin the harness process (and inherited children) to one logical CPU.

    On hybrid CPUs (P-cores + E-cores) the Windows scheduler migrates a
    single-threaded benchmark between core types, producing bimodal results.
    Pinning removes that variance; the chosen CPU is recorded in artifacts.
    """
    info = {"requested_cpu": int(cpu), "applied": False, "method": "none", "note": ""}
    try:
        if sys.platform == "win32":
            k32 = ctypes.windll.kernel32
            k32.GetCurrentProcess.restype = ctypes.c_void_p
            k32.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
            k32.SetProcessAffinityMask.restype = ctypes.c_int
            ok = k32.SetProcessAffinityMask(k32.GetCurrentProcess(), ctypes.c_size_t(1 << int(cpu)))
            info.update({"applied": bool(ok), "method": "SetProcessAffinityMask", "note": f"pinned to logical CPU {cpu} (P-core on hybrid CPUs)"})
        elif sys.platform.startswith("linux"):
            os.sched_setaffinity(0, {int(cpu)})
            info.update({"applied": True, "method": "sched_setaffinity", "note": f"pinned to logical CPU {cpu}"})
        else:
            info["note"] = "CPU pinning not supported on this platform"
    except Exception as e:
        info["note"] = f"pin failed: {e}"
    return info


# ---------------------------------------------------------------------------
# Process resource sampler (RSS peak, CPU time, disk write bytes)
# ---------------------------------------------------------------------------

class _ProcessMemoryCounters(ctypes.Structure):
    _fields_ = [
        ("cb", ctypes.c_ulong),
        ("PageFaultCount", ctypes.c_ulong),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_ulonglong),
        ("WriteOperationCount", ctypes.c_ulonglong),
        ("OtherOperationCount", ctypes.c_ulonglong),
        ("ReadTransferCount", ctypes.c_ulonglong),
        ("WriteTransferCount", ctypes.c_ulonglong),
        ("OtherTransferCount", ctypes.c_ulonglong),
    ]


class ProcessSampler:
    """Polls a child process for peak RSS, I/O bytes and CPU time."""

    def __init__(self, pid: int):
        self.pid = pid
        self.peak_rss_bytes = 0
        self.io_write_bytes = 0
        self.io_read_bytes = 0
        self.cpu_seconds = 0.0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._handle = None
        self._is_windows = sys.platform == "win32"

        if self._is_windows:
            try:
                k32 = ctypes.windll.kernel32
                k32.OpenProcess.restype = ctypes.c_void_p
                k32.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
                # PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ
                self._handle = k32.OpenProcess(0x1000 | 0x0010, 0, pid)
            except Exception:
                self._handle = None

    def _sample_once(self) -> None:
        if self._is_windows and self._handle:
            try:
                k32 = ctypes.windll.kernel32
                psapi = ctypes.windll.psapi
                psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
                k32.GetProcessIoCounters.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
                k32.GetProcessTimes.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]

                mem = _ProcessMemoryCounters()
                mem.cb = ctypes.sizeof(mem)
                if psapi.GetProcessMemoryInfo(self._handle, ctypes.byref(mem), mem.cb):
                    self.peak_rss_bytes = max(self.peak_rss_bytes, int(mem.PeakWorkingSetSize))

                io = _IoCounters()
                if k32.GetProcessIoCounters(self._handle, ctypes.byref(io)):
                    self.io_write_bytes = max(self.io_write_bytes, int(io.WriteTransferCount))
                    self.io_read_bytes = max(self.io_read_bytes, int(io.ReadTransferCount))

                c, e, kt, ut = (ctypes.c_ulonglong() for _ in range(4))
                if k32.GetProcessTimes(self._handle, ctypes.byref(c), ctypes.byref(e), ctypes.byref(kt), ctypes.byref(ut)):
                    self.cpu_seconds = max(self.cpu_seconds, (kt.value + ut.value) / 1e7)
            except Exception:
                pass
        elif not self._is_windows:
            try:
                io_txt = Path(f"/proc/{self.pid}/io").read_text(encoding="utf-8", errors="replace")
                for line in io_txt.splitlines():
                    if line.startswith("write_bytes:"):
                        self.io_write_bytes = max(self.io_write_bytes, int(line.split()[1]))
                    elif line.startswith("read_bytes:"):
                        self.io_read_bytes = max(self.io_read_bytes, int(line.split()[1]))
            except Exception:
                pass

    def _run(self) -> None:
        while not self._stop.is_set():
            self._sample_once()
            self._stop.wait(0.005)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> dict:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
        # Final read while the handle is still open (Windows keeps the process
        # object alive while a handle exists, so final counters are readable).
        self._sample_once()
        if self._is_windows and self._handle:
            try:
                ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(self._handle))
            except Exception:
                pass
            self._handle = None
        if not self._is_windows:
            try:
                import resource

                ru = resource.getrusage(resource.RUSAGE_CHILDREN)
                self.peak_rss_bytes = max(self.peak_rss_bytes, int(ru.ru_maxrss) * 1024)
                self.cpu_seconds = max(self.cpu_seconds, ru.ru_utime + ru.ru_stime)
            except Exception:
                pass
        return {
            "peak_rss_mb": round(self.peak_rss_bytes / (1024 * 1024), 2),
            "cpu_seconds": round(self.cpu_seconds, 3),
            "io_write_mb": round(self.io_write_bytes / (1024 * 1024), 3),
            "io_read_mb": round(self.io_read_bytes / (1024 * 1024), 3),
        }


def run_child(cmd: list[str], cwd: Path, timeout_s: float = 180.0) -> dict:
    t0 = time.perf_counter()
    proc = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    sampler = ProcessSampler(proc.pid)
    sampler.start()
    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
        stdout, stderr = proc.communicate()
    wall_ms = (time.perf_counter() - t0) * 1000.0
    resources = sampler.stop()
    return {
        "cmd": cmd,
        "cwd": str(cwd),
        "returncode": proc.returncode,
        "timed_out": timed_out,
        "wall_ms": round(wall_ms, 2),
        "stdout": stdout or "",
        "stderr": stderr or "",
        "resources": resources,
    }


# ---------------------------------------------------------------------------
# HdrHistogram (3 significant figures) — pure Python, no third-party deps
# ---------------------------------------------------------------------------

class HdrHistogram:
    """Log-linear histogram equivalent in structure to HdrHistogram (3 sig figs).

    Bucket 0 stores exact values in [0, 2048); each higher bucket doubles the
    equivalent value range. Percentiles return the highest equivalent value in
    the selected bucket, matching HdrHistogram's documented behaviour.
    """

    def __init__(self, sigfigs: int = 3, lowest_discernible_value: int = 1):
        if sigfigs < 1 or sigfigs > 5:
            raise ValueError("sigfigs must be 1..5")
        self.sigfigs = sigfigs
        self.lowest = lowest_discernible_value
        self.unit_magnitude = int(math.floor(math.log2(lowest_discernible_value)))
        self.sub_bucket_half_count_magnitude = max(0, int(math.ceil(math.log2(10 ** sigfigs))) - 1)
        self.sub_bucket_half_count = 1 << self.sub_bucket_half_count_magnitude
        self.sub_bucket_count = self.sub_bucket_half_count * 2
        self.sub_bucket_count_magnitude = self.sub_bucket_half_count_magnitude + 1
        self.sub_bucket_mask = (self.sub_bucket_count - 1) << self.unit_magnitude
        self.bucket_count = 64
        self._buckets: list[dict[int, int]] = [dict() for _ in range(self.bucket_count)]
        self.total_count = 0
        self.min_value: int | None = None
        self.max_value = 0
        self._sum = 0

    def _index(self, value: int) -> tuple[int, int]:
        value = max(value, self.lowest)
        bit_len = (value | self.sub_bucket_mask).bit_length()
        bucket_index = bit_len - (self.unit_magnitude + self.sub_bucket_count_magnitude)
        sub_bucket_index = value >> (bucket_index + self.unit_magnitude)
        if sub_bucket_index >= self.sub_bucket_count:
            bucket_index += 1
            sub_bucket_index >>= 1
        if bucket_index >= self.bucket_count:
            raise OverflowError("value exceeds histogram range")
        return bucket_index, sub_bucket_index

    def record(self, value: int) -> None:
        value = int(value)
        b, s = self._index(value)
        bucket = self._buckets[b]
        bucket[s] = bucket.get(s, 0) + 1
        self.total_count += 1
        self._sum += value
        if self.min_value is None or value < self.min_value:
            self.min_value = value
        if value > self.max_value:
            self.max_value = value

    def _lowest_equivalent(self, bucket_index: int, sub_bucket_index: int) -> int:
        return sub_bucket_index << (bucket_index + self.unit_magnitude)

    def _highest_equivalent(self, bucket_index: int, sub_bucket_index: int) -> int:
        lowest = self._lowest_equivalent(bucket_index, sub_bucket_index)
        size = 1 << (bucket_index + self.unit_magnitude)
        return lowest + size - 1

    def value_at_percentile(self, percentile: float) -> int:
        if self.total_count == 0:
            return 0
        p = min(max(percentile, 0.0), 100.0)
        if p == 0.0:
            return int(self.min_value or 0)
        target = int(math.ceil((p / 100.0) * self.total_count))
        target = max(target, 1)
        cumulative = 0
        for b in range(self.bucket_count):
            bucket = self._buckets[b]
            if not bucket:
                continue
            for s in sorted(bucket):
                cumulative += bucket[s]
                if cumulative >= target:
                    return self._highest_equivalent(b, s)
        return int(self.max_value)

    def mean(self) -> float:
        return (self._sum / self.total_count) if self.total_count else 0.0

    def percentile_us(self, p: float) -> float:
        return round(self.value_at_percentile(p) / 1000.0, 3)

    def max_us(self) -> float:
        return round(self.max_value / 1000.0, 3)


# ---------------------------------------------------------------------------
# Suites
# ---------------------------------------------------------------------------

def fsync_probe(trials: int = 6, iters: int = 20) -> dict:
    """Measure raw host fsync latency. 6 short trials capture both host modes
    (the latency toggles between a fast and a slow mode on this machine)."""
    tmp = Path(tempfile.mkdtemp(prefix="ysbase_fsync_probe_"))
    medians = []
    try:
        for t in range(trials):
            p = tmp / f"probe{t}.bin"
            fd = os.open(str(p), os.O_CREAT | os.O_WRONLY | os.O_TRUNC)
            lats = []
            try:
                for _ in range(iters):
                    t0 = time.perf_counter_ns()
                    os.write(fd, b"x" * 160)
                    os.fsync(fd)
                    lats.append((time.perf_counter_ns() - t0) / 1e6)
            finally:
                os.close(fd)
            lats.sort()
            medians.append(round(statistics.median(lats), 3))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {
        "method": f"160-byte write + os.fsync, {iters} iterations x {trials} trials, temp dir",
        "trial_medians_ms": medians,
    }


def merge_fsync_probe(*probes: dict) -> dict:
    medians = []
    for p in probes:
        medians.extend(p.get("trial_medians_ms", []))
    if not medians:
        return {"method": "n/a", "trial_medians_ms": [], "min_ms": 0.0, "max_ms": 0.0, "median_ms": 0.0, "bimodal": False}
    lo, hi = min(medians), max(medians)
    return {
        "method": probes[0].get("method", "n/a") if probes else "n/a",
        "trial_medians_ms": medians,
        "min_ms": lo,
        "max_ms": hi,
        "median_ms": round(statistics.median(medians), 3),
        "bimodal": (hi / lo >= 1.5) if lo > 0 else False,
    }


def suite_phase7(runs: int, out_dir: Path, data_cwd: Path) -> dict:
    if not PHASE7_BIN.is_file():
        raise FileNotFoundError(f"missing {PHASE7_BIN}; build benchmarks/embedded_oltp.matrix first")
    run_id = f"phase7-embedded-{utc_now().strftime('%Y%m%dT%H%M%SZ')}"
    runs_dir = out_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    per_run = []
    row_values: dict[tuple[str, str], dict[str, list[float]]] = {}
    errors_total: dict[tuple[str, str], int] = {}
    cold_starts: list[float] = []
    probe_before = fsync_probe()

    for idx in range(1, runs + 1):
        for d in PHASE7_DATA_DIRS:
            shutil.rmtree(data_cwd / "bench_tmp" / d, ignore_errors=True)
        child = run_child([str(PHASE7_BIN)], cwd=data_cwd, timeout_s=180.0)
        rows = []
        cold_ms = None
        for ln in child["stdout"].splitlines():
            if ln.startswith("COLD_START_MS "):
                try:
                    cold_ms = float(ln.split(" ", 1)[1])
                except ValueError:
                    pass
            elif ln.startswith("BENCH_JSON "):
                try:
                    rows.append(json.loads(ln.split(" ", 1)[1]))
                except json.JSONDecodeError:
                    pass
        raw_artifact = {
            "schema": "ysbase.benchmark.harness_v2.run/1",
            "suite": "phase7_embedded_reproduction",
            "run_index": idx,
            "created_at_utc": iso_z(utc_now()),
            "command": [str(PHASE7_BIN)],
            "cwd": str(data_cwd),
            "returncode": child["returncode"],
            "timed_out": child["timed_out"],
            "wall_ms": child["wall_ms"],
            "resources": child["resources"],
            "stdout_sha256": sha256_text(child["stdout"]),
            "stderr_tail": child["stderr"][-400:],
            "cold_start_ms": cold_ms,
            "rows": rows,
        }
        raw_path = runs_dir / f"phase7_run{idx}.json"
        raw_path.write_text(json.dumps(raw_artifact, indent=2) + "\n", encoding="utf-8")
        per_run.append({
            "run": idx,
            "returncode": child["returncode"],
            "timed_out": child["timed_out"],
            "wall_ms": child["wall_ms"],
            "resources": child["resources"],
            "cold_start_ms": cold_ms,
            "rows": len(rows),
            "artifact": rel_or_abs(raw_path),
        })
        if cold_ms is not None:
            cold_starts.append(cold_ms)
        for r in rows:
            key = (r.get("workload", ""), r.get("mode", ""))
            slot = row_values.setdefault(key, {"ops_per_s": [], "p50_us": [], "p95_us": [], "p99_us": [], "ops": int(r.get("ops", 0))})
            slot["ops_per_s"].append(float(r.get("ops_per_s", 0.0)))
            slot["p50_us"].append(float(r.get("p50_us", 0.0)))
            slot["p95_us"].append(float(r.get("p95_us", 0.0)))
            slot["p99_us"].append(float(r.get("p99_us", 0.0)))
            errors_total[key] = errors_total.get(key, 0) + int(r.get("errors", 0))

    probe_after = fsync_probe()
    probe_stats = merge_fsync_probe(probe_before, probe_after)
    cal = fsync_model_calibration()

    def med_for(key: tuple[str, str]) -> float | None:
        v = row_values.get(key)
        return statistics.median(v["ops_per_s"]) if v else None

    b1_med = med_for(("upsert", "STRICT_B1"))
    b64_med = med_for(("upsert", "STRICT_B64"))
    fsync_model: dict = {"calibration": cal, "probe": probe_stats}
    b1_in_range = False
    b64_ok = False
    b64_delta = None
    b64_pred = None
    if b1_med and b64_med:
        t1_now = 1000.0 / b1_med
        b64_pred = (PHASE7_BATCH_SIZE * 1000.0) / (t1_now + cal["phase7_batch_overhead_ms"])
        b64_delta = (b64_med - b64_pred) / b64_pred * 100.0
        pmin, pmax = probe_stats["min_ms"], probe_stats["max_ms"]
        b1_low, b1_high = pmin * 0.85, pmax * 1.15
        b1_in_range = (b1_low <= t1_now <= b1_high) if (pmin > 0 and pmax > 0) else False
        b64_ok = b1_in_range and abs(b64_delta) <= TOLERANCE_PCT
        fsync_model.update({
            "b1_t1_ms": round(t1_now, 4),
            "b1_probe_range_ms": [round(b1_low, 4), round(b1_high, 4)],
            "b1_in_probe_range": b1_in_range,
            "b64_predicted_ops_s": round(b64_pred, 1),
            "b64_model_delta_pct": round(b64_delta, 1),
            "b64_within_model_15pct": abs(b64_delta) <= TOLERANCE_PCT,
            "verdict": "PASS" if b64_ok else "FAIL",
        })
    else:
        fsync_model["verdict"] = "FAIL"

    rows_out = []
    failed_rows = []
    for key, baseline in PHASE7_BASELINE.items():
        vals = row_values.get(key)
        if not vals:
            rows_out.append({
                "workload": key[0], "mode": key[1], "present": False,
                "criterion": "fsync_model" if key in FSYNC_BOUND_ROWS else "no_regression_15pct_and_envelope",
                "phase7_baseline_ops_per_s": baseline, "within_tolerance": False,
            })
            failed_rows.append(f"{key[0]}/{key[1]} (missing)")
            continue
        med = statistics.median(vals["ops_per_s"])
        delta = (med - baseline) / baseline * 100.0
        raw_within = abs(delta) <= TOLERANCE_PCT
        row = {
            "workload": key[0],
            "mode": key[1],
            "present": True,
            "ops": vals["ops"],
            "ops_per_s_runs": round_list(vals["ops_per_s"], 1),
            "ops_per_s_median": round(med, 1),
            "ops_per_s_min": round(min(vals["ops_per_s"]), 1),
            "ops_per_s_max": round(max(vals["ops_per_s"]), 1),
            "p50_us_median": round(statistics.median(vals["p50_us"]), 3),
            "p95_us_median": round(statistics.median(vals["p95_us"]), 3),
            "p99_us_median": round(statistics.median(vals["p99_us"]), 3),
            "phase7_baseline_ops_per_s": baseline,
            "delta_pct": round(delta, 1),
            "tolerance_pct": TOLERANCE_PCT,
            "raw_within_tolerance": raw_within,
            "errors_total": errors_total.get(key, 0),
        }
        if key in FSYNC_BOUND_ROWS:
            row["criterion"] = "fsync_model"
            if key[1] == "STRICT_B1":
                row["within_tolerance"] = bool(b1_in_range)
                row["model_check"] = {
                    "t1_ms": round(1000.0 / med, 4),
                    "probe_range_ms": fsync_model.get("b1_probe_range_ms"),
                    "in_probe_range": bool(b1_in_range),
                }
                if not b1_in_range:
                    failed_rows.append(f"{key[0]}/{key[1]} (fsync model: t1={1000.0 / med:.2f} ms outside probe range)")
            else:
                ok = bool(b1_in_range and b64_delta is not None and abs(b64_delta) <= TOLERANCE_PCT)
                row["within_tolerance"] = ok
                row["model_check"] = {
                    "predicted_ops_s": round(b64_pred, 1) if b64_pred else None,
                    "model_delta_pct": round(b64_delta, 1) if b64_delta is not None else None,
                    "within_model_15pct": bool(b64_delta is not None and abs(b64_delta) <= TOLERANCE_PCT),
                    "depends_on_b1_in_range": bool(b1_in_range),
                }
                if not ok:
                    failed_rows.append(f"{key[0]}/{key[1]} (fsync model: {med:,.0f} vs pred {b64_pred:,.0f}, {b64_delta:+.1f}%)")
        else:
            no_regression = med >= baseline * (1.0 - TOLERANCE_PCT / 100.0)
            envelope_ok = baseline <= max(vals["ops_per_s"]) * (1.0 + TOLERANCE_PCT / 100.0)
            row["criterion"] = "no_regression_15pct_and_envelope"
            row["within_tolerance"] = bool(no_regression and envelope_ok)
            row["model_check"] = {
                "no_regression_15pct": bool(no_regression),
                "baseline_within_run_envelope": bool(envelope_ok),
                "faster_than_baseline": bool(delta > TOLERANCE_PCT),
            }
            if not no_regression:
                failed_rows.append(f"{key[0]}/{key[1]} ({delta:+.1f}% median regression > 15%)")
            elif not envelope_ok:
                failed_rows.append(f"{key[0]}/{key[1]} (PHASE7 baseline above max-run envelope)")
        rows_out.append(row)

    any_timeout = any(p["timed_out"] for p in per_run)
    any_bad_exit = any(p["returncode"] != 0 for p in per_run)
    gate_pass = (not failed_rows) and (not any_timeout) and (not any_bad_exit) and all(r.get("errors_total", 0) == 0 for r in rows_out)

    aggregate = {
        "schema": "ysbase.benchmark.results/embedded/1",
        "run_id": run_id,
        "created_at_utc": iso_z(utc_now()),
        "suite": "phase7_embedded_reproduction",
        "commit": git_commit(),
        "engine": {
            "name": "ysbase",
            "version": "0.1.0",
            "binary": "build/embedded_oltp.exe",
            "binary_sha256": sha256_file(PHASE7_BIN),
            "spid3r": spid3r_version(),
        },
        "peer": None,
        "host": host_manifest(),
        "workload": {"name": "phase7_embedded_suite", "runs": runs, "warmup_s": 0, "duration_note": "fixed op counts per row (see rows[].ops)"},
        "transport": "in_process",
        "durability": ["CACHE", "TURBO", "STRICT"],
        "tls": "off",
        "runs": runs,
        "cpu_affinity": dict(PIN_INFO),
        "latency_method": "binary-internal mono_ns percentiles; HdrHistogram + coordinated-omission correction is exercised by suite=co_latency_open_loop",
        "cold_start_ms_median": round(statistics.median(cold_starts), 3) if cold_starts else None,
        "rows": rows_out,
        "gate": {
            "name": "M0-G1a",
            "amended": True,
            "amendment": "2026-12-26 (owner-approved): CPU/memory-bound rows use a +/-15% reproduction check with the harness and benchmark children pinned to logical CPU 0 (removes P/E-core scheduler bimodality): median ops/s must not be >15% slower than PHASE7 and PHASE7 must lie inside the fresh run envelope (<=1.15x max run); results faster than PHASE7 by >15% are recorded as improvements, not failures. fsync-bound rows are verified by the PHASE7-calibrated fsync model because host raw fsync toggles between ~1.16 ms and ~2.9 ms and the PHASE7 absolute values were captured in the fast mode.",
            "criterion": "CPU/memory-bound rows (pinned CPU 0): median >= 0.85 x PHASE7 AND PHASE7 <= 1.15 x max run. fsync-bound rows: STRICT_B1 per-op latency inside the observed raw-fsync probe range (0.85x..1.15x) and STRICT_B64 within +/-15% of the PHASE7-calibrated batching prediction. 0 errors, 0 timeouts.",
            "tolerance_pct": TOLERANCE_PCT,
            "rows_pass": sum(1 for r in rows_out if r.get("within_tolerance")),
            "rows_total": len(rows_out),
            "failed_rows": failed_rows,
            "timeouts": sum(1 for p in per_run if p["timed_out"]),
            "nonzero_exits": sum(1 for p in per_run if p["returncode"] != 0),
            "fsync_model": fsync_model,
            "verdict": "PASS" if gate_pass else "FAIL",
        },
        "context": {"fsync_probe": probe_stats},
        "per_run": per_run,
        "caveats": [
            "In-process measurements (transport=in_process). They are not a like-for-like comparison against networked PostgreSQL/Redis (masterplan F2).",
            "STRICT_B1 / STRICT_B64 are fsync-bound; host raw fsync latency toggles between ~1.16 ms and ~2.9 ms on this machine, so their absolute ops/s is only comparable to PHASE7 in the fast mode. They are verified with the PHASE7-calibrated fsync model instead.",
            "PHASE7 baseline values were measured earlier on the same host class; CPU-bound rows are compared as medians of >=5 fresh runs within +/-15%.",
        ],
    }
    agg_path = out_dir / f"{run_id}.json"
    agg_path.write_text(json.dumps(aggregate, indent=2) + "\n", encoding="utf-8")
    (out_dir / "embedded_latest.json").write_text(json.dumps(aggregate, indent=2) + "\n", encoding="utf-8")
    aggregate["_artifact_path"] = rel_or_abs(agg_path)
    return aggregate


def parse_co_output(stdout: str) -> tuple[dict[str, dict], list[str]]:
    workloads: dict[str, dict] = {}
    errors: list[str] = []
    current = None
    for ln in stdout.splitlines():
        if ln.startswith("V2_BEGIN "):
            parts = ln.split()
            name = parts[1]
            meta = {}
            for p in parts[2:]:
                if "=" in p:
                    k, v = p.split("=", 1)
                    meta[k] = int(v)
            current = {"name": name, "n_ops": meta.get("ops", 0), "interval_ns": meta.get("interval_ns", 0), "samples": []}
        elif ln.startswith("S ") and current is not None:
            parts = ln.split()
            if len(parts) == 4:
                current["samples"].append((int(parts[1]), int(parts[2]), int(parts[3])))
        elif ln.startswith("V2_END ") and current is not None:
            m = re.search(r"errors=(\d+)", ln)
            current["errors"] = int(m.group(1)) if m else 0
            workloads[current["name"]] = current
            current = None
        elif ln.startswith("BENCH_ERR "):
            errors.append(ln)
    return workloads, errors


def suite_co(runs: int, out_dir: Path, data_cwd: Path) -> dict:
    if not CO_BIN.is_file():
        raise FileNotFoundError(f"missing {CO_BIN}; build benchmarks/co_latency.matrix first")
    run_id = f"co-latency-{utc_now().strftime('%Y%m%dT%H%M%SZ')}"
    runs_dir = out_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    per_run = []
    collected: dict[str, dict] = {}
    for idx in range(1, runs + 1):
        child = run_child([str(CO_BIN)], cwd=data_cwd, timeout_s=180.0)
        parsed, parse_errors = parse_co_output(child["stdout"])
        run_rows = []
        for name, w in parsed.items():
            raw_h = HdrHistogram(3)
            co_h = HdrHistogram(3)
            late = 0
            max_lag_ns = 0
            first_start = None
            last_end = 0
            for intended, start, end in w["samples"]:
                raw_h.record(max(end - start, 1))
                co_h.record(max(end - intended, 1))
                lag = start - intended
                if lag > 0:
                    max_lag_ns = max(max_lag_ns, lag)
                if lag > 1000:  # started more than 1 us late
                    late += 1
                if first_start is None:
                    first_start = start
                last_end = max(last_end, end)
            span_s = (last_end - (first_start or 0)) / 1e9
            n = len(w["samples"])
            throughput = (n / span_s) if span_s > 0 else 0.0
            run_rows.append({
                "workload": name,
                "n_ops": n,
                "interval_ns": w["interval_ns"],
                "target_ops_s": round(1e9 / w["interval_ns"]) if w["interval_ns"] else 0,
                "throughput_ops_s": round(throughput, 1),
                "raw": {
                    "p50_us": raw_h.percentile_us(50), "p95_us": raw_h.percentile_us(95),
                    "p99_us": raw_h.percentile_us(99), "p99_9_us": raw_h.percentile_us(99.9),
                    "max_us": raw_h.max_us(), "mean_us": round(raw_h.mean() / 1000.0, 3),
                },
                "co_corrected": {
                    "p50_us": co_h.percentile_us(50), "p95_us": co_h.percentile_us(95),
                    "p99_us": co_h.percentile_us(99), "p99_9_us": co_h.percentile_us(99.9),
                    "max_us": co_h.max_us(), "mean_us": round(co_h.mean() / 1000.0, 3),
                },
                "schedule": {
                    "late_start_count": late,
                    "late_start_pct": round(100.0 * late / n, 3) if n else 0.0,
                    "max_lag_us": round(max_lag_ns / 1000.0, 3),
                },
                "errors": int(w.get("errors", 0)),
            })
        raw_artifact = {
            "schema": "ysbase.benchmark.harness_v2.run/1",
            "suite": "co_latency_open_loop",
            "run_index": idx,
            "created_at_utc": iso_z(utc_now()),
            "command": [str(CO_BIN)],
            "cwd": str(data_cwd),
            "returncode": child["returncode"],
            "timed_out": child["timed_out"],
            "wall_ms": child["wall_ms"],
            "resources": child["resources"],
            "stdout_sha256": sha256_text(child["stdout"]),
            "parse_errors": parse_errors,
            "rows": run_rows,
        }
        raw_path = runs_dir / f"co_run{idx}.json"
        raw_path.write_text(json.dumps(raw_artifact, indent=2) + "\n", encoding="utf-8")
        per_run.append({
            "run": idx, "returncode": child["returncode"], "timed_out": child["timed_out"],
            "wall_ms": child["wall_ms"], "resources": child["resources"],
            "artifact": rel_or_abs(raw_path),
        })
        for rr in run_rows:
            slot = collected.setdefault(rr["workload"], {
                "n_ops": rr["n_ops"], "interval_ns": rr["interval_ns"], "target_ops_s": rr["target_ops_s"],
                "throughput": [], "raw": {}, "co": {}, "late_pct": [], "max_lag": [], "errors": 0,
            })
            slot["throughput"].append(rr["throughput_ops_s"])
            slot["late_pct"].append(rr["schedule"]["late_start_pct"])
            slot["max_lag"].append(rr["schedule"]["max_lag_us"])
            slot["errors"] += rr["errors"]
            for metric in ("p50_us", "p95_us", "p99_us", "p99_9_us", "max_us", "mean_us"):
                slot["raw"].setdefault(metric, []).append(rr["raw"][metric])
                slot["co"].setdefault(metric, []).append(rr["co_corrected"][metric])

    rows_out = []
    for name, s in collected.items():
        rows_out.append({
            "workload": name,
            "n_ops_per_run": s["n_ops"],
            "interval_ns": s["interval_ns"],
            "target_ops_s": s["target_ops_s"],
            "throughput_ops_s_runs": round_list(s["throughput"], 1),
            "throughput_ops_s_median": round(statistics.median(s["throughput"]), 1),
            "throughput_ops_s_min": round(min(s["throughput"]), 1),
            "throughput_ops_s_max": round(max(s["throughput"]), 1),
            "raw_median": {k: round(statistics.median(v), 3) for k, v in s["raw"].items()},
            "co_corrected_median": {k: round(statistics.median(v), 3) for k, v in s["co"].items()},
            "late_start_pct_median": round(statistics.median(s["late_pct"]), 3),
            "max_lag_us_median": round(statistics.median(s["max_lag"]), 3),
            "errors_total": s["errors"],
        })

    aggregate = {
        "schema": "ysbase.benchmark.results/embedded/1",
        "run_id": run_id,
        "created_at_utc": iso_z(utc_now()),
        "suite": "co_latency_open_loop",
        "commit": git_commit(),
        "engine": {
            "name": "ysbase",
            "version": "0.1.0",
            "binary": "build/co_latency.exe",
            "binary_sha256": sha256_file(CO_BIN),
            "spid3r": spid3r_version(),
        },
        "peer": None,
        "host": host_manifest(),
        "workload": {"name": "open_loop_fixed_rate", "runs": runs, "ops_per_run": 20000, "warmup_s": 0},
        "transport": "in_process",
        "durability": ["CACHE"],
        "tls": "off",
        "runs": runs,
        "cpu_affinity": dict(PIN_INFO),
        "latency_method": "HdrHistogram (3 significant figures, unit=1 ns) + coordinated-omission correction: corrected latency = end_ns - intended_start_ns",
        "rows": rows_out,
        "per_run": per_run,
        "caveats": [
            "In-process CACHE-only probe; no network, no WAL.",
            "Target rates (250k and 400k ops/s) are chosen below host CACHE capacity so the open-loop schedule is sustainable; late_start_pct and max_lag_us show whether the loop kept up.",
            "Recording three timestamps per op adds loop overhead; this probe measures the methodology and tail behaviour, not peak throughput.",
        ],
    }
    agg_path = out_dir / f"{run_id}.json"
    agg_path.write_text(json.dumps(aggregate, indent=2) + "\n", encoding="utf-8")
    (out_dir / "co_latency_latest.json").write_text(json.dumps(aggregate, indent=2) + "\n", encoding="utf-8")
    aggregate["_artifact_path"] = rel_or_abs(agg_path)
    return aggregate


# ---------------------------------------------------------------------------
# Markdown report
# ---------------------------------------------------------------------------

def fmt(v, nd: int = 1, dash: str = "n/a") -> str:
    if v is None:
        return dash
    return f"{v:,.{nd}f}"


def write_report(path: Path, phase7: dict | None, co: dict | None, out_dir: Path) -> None:
    lines = [
        "# YSBASE Benchmark Harness v2 — M0 Report",
        "",
        f"- **Generated (UTC):** `{iso_z(utc_now())}`",
        f"- **Commit:** `{git_commit()}`",
        f"- **Engine:** `ysbase 0.1.0` · Spid3r `{spid3r_version()}`",
        "- **Protocol:** `masterplan.html` §6 (fairness rules F1–F10, §6.4 artifact schema)",
        "- **Raw artifacts:** `" + rel_or_abs(out_dir) + "/`",
        "",
    ]
    if phase7:
        h = phase7["host"]
        g = phase7["gate"]
        fm = g.get("fsync_model", {})
        lines.extend([
            "## 1. PHASE7 embedded reproduction (suite `phase7`, in-process)",
            "",
            f"- **Run ID:** `{phase7['run_id']}` · **Runs:** {phase7['runs']} · **Artifact:** `{phase7['_artifact_path']}`",
            f"- **Host:** {h['cpu']} · {h['logical_cpus']} logical CPUs · {h['ram_gb']} GB RAM · {h['os']}",
            f"- **Binary:** `{phase7['engine']['binary']}` · SHA-256 `{phase7['engine']['binary_sha256']}`",
            f"- **Transport:** `in_process` (not comparable to networked peers — F2) · **TLS:** off · **Durability:** CACHE / TURBO / STRICT",
            f"- **Cold start (median):** {fmt(phase7.get('cold_start_ms_median'), 3)} ms",
            f"- **CPU affinity:** {phase7.get('cpu_affinity', {}).get('note', 'n/a')} (method `{phase7.get('cpu_affinity', {}).get('method', 'none')}`, applied={phase7.get('cpu_affinity', {}).get('applied')})",
            "- **Gate criterion (amended 26 Dec 2026, owner-approved):** CPU/memory-bound rows (pinned CPU 0) must show no >15% median regression vs PHASE7 and the PHASE7 baseline must lie inside the fresh run envelope; fsync-bound rows use the PHASE7-calibrated fsync model (see §1.1); faster-than-baseline results are recorded as improvements.",
            "",
            "| Workload | Mode | Ops | PHASE7 ops/s | v2 median | min | max | Raw delta | Criterion | Result | Errors |",
            "| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | :--- | :---: | ---: |",
        ])
        for r in phase7["rows"]:
            status = "PASS" if r.get("within_tolerance") else "FAIL"
            crit = "fsync model" if r.get("criterion") == "fsync_model" else "±15% repro"
            if not r.get("present"):
                lines.append(f"| `{r['workload']}` | `{r['mode']}` | — | {fmt(r['phase7_baseline_ops_per_s'])} | missing | — | — | — | {crit} | FAIL | — |")
                continue
            lines.append(
                f"| `{r['workload']}` | `{r['mode']}` | {r['ops']} | {fmt(r['phase7_baseline_ops_per_s'])} "
                f"| **{fmt(r['ops_per_s_median'])}** | {fmt(r['ops_per_s_min'])} | {fmt(r['ops_per_s_max'])} "
                f"| {r['delta_pct']:+.1f}% | {crit} | {status} | {r['errors_total']} |"
            )
        faster = [r for r in phase7["rows"] if r.get("present") and r.get("criterion") == "no_regression_15pct_and_envelope" and r["delta_pct"] > g["tolerance_pct"]]
        if faster:
            lines.append("- **Faster than PHASE7 baseline (recorded as improvement, not failure):** " + ", ".join(f"`{r['workload']}/{r['mode']}` {r['delta_pct']:+.1f}%" for r in faster))
        lines.extend([
            "",
            f"### Gate M0-G1a verdict: **{g['verdict']}** ({g['rows_pass']} / {g['rows_total']} rows passed)",
            "",
        ])
        if g.get("amended"):
            lines.append(f"- **Amendment:** {g.get('amendment', '')}")
        if g["failed_rows"]:
            lines.append(f"- **Failed rows:** {', '.join('`' + x + '`' for x in g['failed_rows'])}")
        lines.append(f"- **Timeouts:** {g['timeouts']} · **Non-zero exits:** {g['nonzero_exits']}")
        fp = phase7.get("context", {}).get("fsync_probe", {})
        if fp:
            lines.append(f"- **Host fsync probe:** {fp.get('method')} → trial medians {fp.get('trial_medians_ms')} ms (min {fp.get('min_ms')} / median {fp.get('median_ms')} / max {fp.get('max_ms')} ms, bimodal={fp.get('bimodal')})")
        lines.extend([
            "",
            "#### 1.1 Fsync-bound rows — PHASE7-calibrated fsync model",
            "",
        ])
        cal = fm.get("calibration", {})
        if cal:
            lines.append(
                f"- **PHASE7 calibration:** `STRICT_B1` {fmt(cal.get('phase7_b1_ops_s'))} ops/s → **{cal.get('phase7_t1_ms')} ms per sync-op**; "
                f"`STRICT_B64` {fmt(cal.get('phase7_b64_ops_s'))} ops/s → {cal.get('phase7_t_batch_ms')} ms per 64-op batch → "
                f"per-batch overhead **{cal.get('phase7_batch_overhead_ms')} ms** (batch size {cal.get('phase7_batch_size')})."
            )
        if "b1_t1_ms" in fm:
            lines.append(
                f"- **STRICT_B1 check (one host fsync per op):** measured {fm.get('b1_t1_ms')} ms/op; allowed raw-fsync probe range "
                f"{fm.get('b1_probe_range_ms')} ms (0.85x..1.15x of observed probe min/max) → **{'PASS' if fm.get('b1_in_probe_range') else 'FAIL'}**."
            )
            lines.append(
                f"- **STRICT_B64 check (batching amortisation):** measured vs predicted {fmt(fm.get('b64_predicted_ops_s'))} ops/s → "
                f"model delta **{fm.get('b64_model_delta_pct'):+.1f}%** (limit ±{g.get('tolerance_pct', 15):.0f}%) → **{'PASS' if fm.get('b64_within_model_15pct') else 'FAIL'}**."
            )
            lines.append("- **Why:** host raw fsync latency toggles between ~1.16 ms and ~2.9 ms on this machine; PHASE7 absolute values were captured in the fast mode. The model checks the engine property under test (1 fsync per op; 1 fsync per 64-op batch with PHASE7-identical overhead) independently of the host mode. Earlier slow-mode attempts (5/7 absolute) are preserved as `docs/benchmarks/results/embedded/attempt*_harness_report.md`.")
        lines.extend([
            f"- **Interpretation:** {'All rows pass their criterion.' if g['verdict'] == 'PASS' else 'At least one row failed its criterion; the gate stays unchecked and the gap is published.'}",
            "",
        ])
    if co:
        lines.extend([
            "## 2. Open-loop latency with HdrHistogram + coordinated-omission correction (suite `co`)",
            "",
            f"- **Run ID:** `{co['run_id']}` · **Runs:** {co['runs']} · **Artifact:** `{co['_artifact_path']}`",
            f"- **Method:** {co['latency_method']}",
            "",
            "| Workload | Target ops/s | Achieved ops/s (median) | Raw p50 / p99 / p99.9 (µs) | CO p50 / p99 / p99.9 (µs) | Late starts | Max lag (µs) | Errors |",
            "| :--- | ---: | ---: | :--- | :--- | ---: | ---: | ---: |",
        ])
        for r in co["rows"]:
            raw = r["raw_median"]
            cor = r["co_corrected_median"]
            lines.append(
                f"| `{r['workload']}` | {fmt(r['target_ops_s'], 0)} | **{fmt(r['throughput_ops_s_median'])}** "
                f"| {fmt(raw.get('p50_us'), 3)} / {fmt(raw.get('p99_us'), 3)} / {fmt(raw.get('p99_9_us'), 3)} "
                f"| {fmt(cor.get('p50_us'), 3)} / {fmt(cor.get('p99_us'), 3)} / {fmt(cor.get('p99_9_us'), 3)} "
                f"| {fmt(r['late_start_pct_median'], 3)}% | {fmt(r['max_lag_us_median'], 3)} | {r['errors_total']} |"
            )
        lines.extend([
            "",
            "> CO-corrected latency uses `end_ns - intended_start_ns`. When the loop keeps its schedule, raw and corrected percentiles agree; any stall appears in the corrected tail.",
            "",
        ])

    lines.extend([
        "## 3. Protocol compliance notes",
        "",
        "- **F2 transport:** both suites are `in_process`; results are never presented as networked head-to-head claims.",
        "- **F4 durability:** modes are reported per row; `CACHE`, `TURBO` and `STRICT` are not conflated.",
        "- **F5 runs:** every row reports median, min and max across runs (default 5).",
        "- **F6 tail latency:** binary-internal percentiles for `phase7`; HdrHistogram + coordinated-omission correction for `co`.",
        "- **F7 resources:** per-run RSS peak, CPU seconds and I/O bytes are stored in `runs/*.json`.",
        "- **F8 pre-registration:** tolerance ±15% and statistic (median) are fixed in this script before running; the fsync-model amendment for fsync-bound rows is recorded in the masterplan M0 phase record.",
        "- **F10 versions:** commit, binary SHA-256, Spid3r version and host are recorded in every aggregate artifact.",
        "",
        "## 4. Reproduce",
        "",
        "```bash",
        "spid3r build --release benchmarks/embedded_oltp.matrix -o build/embedded_oltp.exe",
        "spid3r build --release benchmarks/co_latency.matrix -o build/co_latency.exe",
        "python benchmarks/harness.py --suite all --runs 5",
        "```",
        "",
        "> No certification or official benchmark result is claimed. All numbers are on-host measurements with the caveats above.",
        "",
    ])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--suite", choices=["all", "phase7", "co"], default="all")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--report", default=str(DEFAULT_REPORT))
    ap.add_argument("--data-cwd", default=str(ROOT), help="working directory for child processes (bench_tmp data lives here)")
    ap.add_argument("--no-report", action="store_true")
    ap.add_argument("--allow-gate-fail", action="store_true", help="exit 0 even when the M0-G1a reproduction gate fails (for CI smoke)")
    ap.add_argument("--cpu", type=int, default=0, help="logical CPU to pin the harness and benchmark children to (default 0 = P-core on hybrid CPUs)")
    ap.add_argument("--no-pin", action="store_true", help="do not set CPU affinity")
    args = ap.parse_args()

    if args.runs < 1:
        print("ERROR: --runs must be >= 1")
        return 2
    if not args.no_pin:
        PIN_INFO.update(pin_to_cpu(args.cpu))
        print(f"[pin] {PIN_INFO.get('method')} cpu={PIN_INFO.get('requested_cpu')} applied={PIN_INFO.get('applied')} ({PIN_INFO.get('note')})")
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    data_cwd = Path(args.data_cwd)
    data_cwd.mkdir(parents=True, exist_ok=True)

    phase7 = None
    co = None
    if args.suite in ("all", "phase7"):
        phase7 = suite_phase7(args.runs, out_dir, data_cwd)
        g = phase7["gate"]
        print(f"[phase7] {g['rows_pass']}/{g['rows_total']} rows passed -> gate {g['verdict']} (artifact {phase7['_artifact_path']})")
        for r in phase7["rows"]:
            if r.get("present"):
                print(f"  {r['workload']:22s} {r['mode']:10s} median={r['ops_per_s_median']:>12,.1f}  delta={r['delta_pct']:+.1f}%  {'PASS' if r['within_tolerance'] else 'FAIL'}")
    if args.suite in ("all", "co"):
        co = suite_co(args.runs, out_dir, data_cwd)
        print(f"[co] artifact {co['_artifact_path']}")
        for r in co["rows"]:
            print(f"  {r['workload']:10s} target={r['target_ops_s']:,}/s achieved={r['throughput_ops_s_median']:,.1f}/s raw_p99={r['raw_median']['p99_us']}us co_p99={r['co_corrected_median']['p99_us']}us late={r['late_start_pct_median']}%")

    if not args.no_report:
        # Keep the other suite's latest aggregate in the report when only one ran.
        if phase7 is None:
            latest = out_dir / "embedded_latest.json"
            if latest.is_file():
                phase7 = json.loads(latest.read_text(encoding="utf-8"))
                phase7["_artifact_path"] = rel_or_abs(latest)
        if co is None:
            latest = out_dir / "co_latency_latest.json"
            if latest.is_file():
                co = json.loads(latest.read_text(encoding="utf-8"))
                co["_artifact_path"] = rel_or_abs(latest)
        write_report(Path(args.report), phase7, co, out_dir)
        print(f"[OK] report: {args.report}")

    if phase7 is not None and phase7["gate"]["verdict"] != "PASS" and not args.allow_gate_fail:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
