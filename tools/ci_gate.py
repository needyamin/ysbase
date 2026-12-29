#!/usr/bin/env python3
"""YSBASE CI gate runner (M0).

Runs the mandatory release gates locally or in GitHub Actions and retains
machine-readable + human-readable artifacts:

  1. platform boundary lint (tools/check_platform_boundary.py)
  2. engine AOT build (src/main.matrix -> build/ysbased.exe)
  3. all tests/test_*.matrix built AOT and executed from the repo root
  4. fuzz smoke (tests/test_protocol_fuzz.matrix binary with iterations/duration)
  5. benchmark harness v2 smoke (1 run, schema + artifacts validated)
  6. static-analysis gate (spid3r check/lints, complexity, secret scan, deps)
  7. core-module line coverage with thresholds (VM --coverage)
  8. SQL logic/conformance corpus (tests/sql_corpus/*.slt, pass/fail by area)
  9. 6-driver matrix over pgwire v3 + TLS 1.3 (requires Docker; skipped if absent)
 10. M5 continuous-fuzzing smoke (6 real-decoder targets + corpus replay via
     tools/reliability/fuzz_runner.py, short budget; the 24 h release rung is separate)

Artifacts:
  <artifacts-dir>/ci_gate_report.json
  <artifacts-dir>/ci_gate_report.md
  <artifacts-dir>/logs/<step>.log
  <artifacts-dir>/harness_smoke/...

Usage:
  python tools/ci_gate.py --build --artifacts-dir docs/benchmarks/ci/20261226
  python tools/ci_gate.py --no-build --skip-drivers
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXE_SUFFIX = ".exe" if os.name == "nt" else ""


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


def iso_z(t: dt.datetime) -> str:
    return t.isoformat().replace("+00:00", "Z")


def find_spid3r(explicit: str | None = None) -> Path:
    cands: list[Path] = []
    if explicit:
        cands.append(Path(explicit))
    env = os.environ.get("SPID3R_BIN", "").strip()
    if env:
        cands.append(Path(env))
    which = shutil.which("spid3r")
    if which:
        cands.append(Path(which))
    cands.extend([
        ROOT / "spid3r-bin" / f"spid3r{EXE_SUFFIX}",
        ROOT.parent / "spid3r" / "target" / "release" / f"spid3r{EXE_SUFFIX}",
        ROOT / "spid3r-src" / "target" / "release" / f"spid3r{EXE_SUFFIX}",
        ROOT / "spid3r" / "target" / "release" / f"spid3r{EXE_SUFFIX}",
    ])
    for c in cands:
        if c.is_file():
            return c
    raise FileNotFoundError("spid3r binary not found; pass --spid3r or set SPID3R_BIN")


def docker_available() -> bool:
    if not shutil.which("docker"):
        return False
    try:
        r = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], capture_output=True, text=True, timeout=15)
        if r.returncode != 0 or not r.stdout.strip():
            return False
        o = subprocess.run(["docker", "info", "--format", "{{.OSType}}"], capture_output=True, text=True, timeout=15)
        return o.returncode == 0 and o.stdout.strip().lower() == "linux"
    except Exception:
        return False


class GateRunner:
    def __init__(self, artifacts_dir: Path, build: bool, spid3r: Path | None):
        self.artifacts = artifacts_dir
        self.logs = artifacts_dir / "logs"
        self.logs.mkdir(parents=True, exist_ok=True)
        self.build = build
        self.spid3r = spid3r
        self.steps: list[dict] = []
        self.started = utc_now()

    def run_cmd(self, name: str, cmd: list[str], timeout: int = 600, cwd: Path | None = None, env: dict | None = None) -> dict:
        t0 = time.perf_counter()
        timed_out = False
        try:
            p = subprocess.run(cmd, cwd=str(cwd or ROOT), capture_output=True, text=True, timeout=timeout, env=env)
            rc, out, err = p.returncode, p.stdout or "", p.stderr or ""
        except subprocess.TimeoutExpired as e:
            timed_out = True
            rc = 124
            out = (e.stdout or "") if isinstance(e.stdout, str) else (e.stdout or b"").decode("utf-8", "replace")
            err = (e.stderr or "") if isinstance(e.stderr, str) else (e.stderr or b"").decode("utf-8", "replace")
        except FileNotFoundError as e:
            rc, out, err = 127, "", str(e)
        dur = round(time.perf_counter() - t0, 2)
        log_path = self.logs / f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', name)}.log"
        log_path.write_text(
            f"$ {' '.join(cmd)}\n(cwd={cwd or ROOT})\nexit={rc} timed_out={timed_out} duration_s={dur}\n\n--- stdout ---\n{out}\n--- stderr ---\n{err}\n",
            encoding="utf-8",
        )
        return {
            "rc": rc, "out": out, "err": err, "timed_out": timed_out,
            "duration_s": dur, "log": str(log_path.relative_to(self.artifacts)).replace("\\", "/"),
            "cmd": cmd,
        }

    def add(self, name: str, status: str, detail: str, res: dict | None = None, extra: dict | None = None) -> None:
        step = {"name": name, "status": status, "detail": detail}
        if res is not None:
            step.update({
                "exit_code": res["rc"], "timed_out": res["timed_out"],
                "duration_s": res["duration_s"], "log": res["log"], "command": res["cmd"],
            })
        if extra:
            step.update(extra)
        self.steps.append(step)
        print(f"[{status}] {name}: {detail} ({step.get('duration_s', 0)}s)", flush=True)
        if status == "FAIL" and os.environ.get("GITHUB_ACTIONS") == "true":
            clean_detail = detail.replace("\r", " ").replace("\n", " ")[:300]
            print(f"::error title=ci_gate::{name} FAILED: {clean_detail}", flush=True)
            if res is not None:
                combined = ((res.get("out") or "") + "\n" + (res.get("err") or "")).strip()
                if combined:
                    tail = " | ".join(ln.strip() for ln in combined.splitlines()[-4:] if ln.strip())[:400]
                    if tail:
                        print(f"::error title=ci_gate_tail::{name}: {tail}", flush=True)

    # -- individual gates ---------------------------------------------------

    def gate_boundary(self) -> None:
        res = self.run_cmd("boundary", [sys.executable, "tools/check_platform_boundary.py"], timeout=60)
        ok = res["rc"] == 0 and "PASSED" in res["out"] and "0 violations" in res["out"]
        self.add("platform_boundary", "PASS" if ok else "FAIL", res["out"].strip().splitlines()[-1] if res["out"].strip() else "no output", res)

    def gate_engine_build(self) -> None:
        ysbased = ROOT / "build" / f"ysbased{EXE_SUFFIX}"
        if not self.build:
            exists = ysbased.is_file()
            self.add("engine_build", "SKIPPED" if exists else "FAIL", f"reusing existing {ysbased.name}" if exists else f"{ysbased.name} missing and --no-build set")
            return
        res = self.run_cmd(
            "engine_build",
            [str(self.spid3r), "build", "src/main.matrix", "--release", "-o", str(ysbased)],
            timeout=300,
        )
        ok = res["rc"] == 0 and ysbased.is_file()
        self.add("engine_build", "PASS" if ok else "FAIL", (res["out"].strip().splitlines()[-1] if res["out"].strip() else res["err"][-200:]), res)

    def gate_aot_tests(self) -> None:
        t0 = time.perf_counter()
        tests = sorted((ROOT / "tests").glob("test_*.matrix"))
        if not tests:
            self.add("aot_tests", "FAIL", "no tests/test_*.matrix found")
            return
        ci_bin = ROOT / "build" / "ci"
        ci_bin.mkdir(parents=True, exist_ok=True)
        passed = 0
        failed_names: list[str] = []
        details: list[str] = []
        for t in tests:
            name = t.stem
            exe = (ci_bin / f"{name}{EXE_SUFFIX}") if self.build else (ROOT / "build" / f"{name}{EXE_SUFFIX}")
            if self.build:
                bres = self.run_cmd(f"build_{name}", [str(self.spid3r), "build", str(t), "--release", "-o", str(exe)], timeout=180)
                if bres["rc"] != 0 or not exe.is_file():
                    failed_names.append(name)
                    details.append(f"{name}: build failed")
                    continue
            elif not exe.is_file():
                failed_names.append(name)
                details.append(f"{name}: missing binary {exe.name}")
                continue
            rres = self.run_cmd(f"run_{name}", [str(exe)], timeout=180)
            combined = rres["out"] + "\n" + rres["err"]
            ok = (
                rres["rc"] == 0
                and not rres["timed_out"]
                and "assertion failed" not in combined.lower()
                and "error[runtime]" not in combined.lower()
                and ("_OK" in combined or "TESTS_OK" in combined)
            )
            if ok:
                passed += 1
                details.append(f"{name}: PASS")
            else:
                failed_names.append(name)
                tail = " | ".join(x for x in combined.strip().splitlines()[-2:])
                details.append(f"{name}: FAIL ({tail[:180]})")
        total = len(tests)
        status = "PASS" if passed == total else "FAIL"
        self.add(
            "aot_tests", status,
            f"{passed}/{total} AOT suites passed" + (f"; failed: {', '.join(failed_names)}" if failed_names else ""),
            extra={"passed": passed, "total": total, "failed": failed_names, "cases": details, "duration_s": round(time.perf_counter() - t0, 2)},
        )

    def gate_fuzz_smoke(self, iterations: int, duration_s: int) -> None:
        exe = ROOT / "build" / "ci" / f"test_protocol_fuzz{EXE_SUFFIX}"
        if not exe.is_file():
            exe = ROOT / "build" / f"test_protocol_fuzz{EXE_SUFFIX}"
        if not exe.is_file():
            self.add("fuzz_smoke", "FAIL", "test_protocol_fuzz binary not found")
            return
        res = self.run_cmd("fuzz_smoke", [str(exe), str(iterations), str(duration_s)], timeout=300)
        combined = res["out"] + "\n" + res["err"]
        ok = res["rc"] == 0 and not res["timed_out"] and "PHASE7_FUZZ_OK" in combined
        tail = combined.strip().splitlines()[-1] if combined.strip() else "no output"
        self.add("fuzz_smoke", "PASS" if ok else "FAIL", f"iterations={iterations} duration_s={duration_s} -> {tail[:160]}", res)

    def gate_fuzz_m5(self) -> None:
        out_dir = self.artifacts / "fuzz_m5"
        out_dir.mkdir(parents=True, exist_ok=True)
        res = self.run_cmd(
            "fuzz_m5",
            [sys.executable, "tools/reliability/fuzz_runner.py", "run", "--stage", "smoke", "--duration-s", "2",
             "--max-iters", "60", "--seed", "1", "--max-new", "8",
             "--evolved-dir", str(out_dir / "corpus"), "--work-root", str(out_dir / "work"),
             "--out", str(out_dir / "smoke.json")],
            timeout=300,
        )
        combined = res["out"] + "\n" + res["err"]
        ok = res["rc"] == 0 and not res["timed_out"] and "M5_T5_SMOKE_PASS" in combined
        tail = ""
        for ln in combined.strip().splitlines():
            if ln.startswith("[fuzz smoke] totals:") or ln.startswith("M5_T5_SMOKE"):
                tail = ln
        if not tail and combined.strip():
            tail = combined.strip().splitlines()[-1]
        self.add("fuzz_m5", "PASS" if ok else "FAIL", tail[:200], res)

    def gate_harness_smoke(self) -> None:
        out_dir = self.artifacts / "harness_smoke"
        report = out_dir / "HARNESS_V2_SMOKE.md"
        if self.build and self.spid3r:
            for src_rel, bin_stem in (("benchmarks/embedded_oltp.matrix", "embedded_oltp"), ("benchmarks/co_latency.matrix", "co_latency")):
                target_bin = ROOT / "build" / f"{bin_stem}{EXE_SUFFIX}"
                if not target_bin.is_file():
                    target_bin.parent.mkdir(parents=True, exist_ok=True)
                    bres = self.run_cmd(f"build_{bin_stem}", [str(self.spid3r), "build", src_rel, "--release", "-o", str(target_bin)], timeout=300)
                    if bres["rc"] != 0 or not target_bin.is_file():
                        self.add("harness_smoke", "FAIL", f"failed to build {src_rel}", bres)
                        return
        res = self.run_cmd(
            "harness_smoke",
            [sys.executable, "benchmarks/harness.py", "--suite", "all", "--runs", "1",
             "--allow-gate-fail", "--out", str(out_dir), "--report", str(report)],
            timeout=300,
        )
        ok = res["rc"] == 0
        detail = "1-run smoke completed" if ok else f"exit={res['rc']}"
        if ok:
            try:
                p7 = json.loads((out_dir / "embedded_latest.json").read_text(encoding="utf-8"))
                co = json.loads((out_dir / "co_latency_latest.json").read_text(encoding="utf-8"))
                ok = len(p7.get("rows", [])) == 7 and len(co.get("rows", [])) == 2 and bool(p7.get("host")) and bool(p7.get("engine", {}).get("binary_sha256"))
                detail = f"phase7 rows={len(p7.get('rows', []))}, co rows={len(co.get('rows', []))}, artifacts validated"
            except Exception as e:
                ok = False
                detail = f"artifact validation failed: {e}"
        self.add("harness_smoke", "PASS" if ok else "FAIL", detail, res, extra={"artifacts": str(out_dir.relative_to(ROOT)).replace("\\", "/")})

    def gate_static(self) -> None:
        res = self.run_cmd("static_gate", [sys.executable, "tools/static_gate.py"], timeout=240)
        ok = res["rc"] == 0 and "gate=PASS" in res["out"]
        last = res["out"].strip().splitlines()[-1] if res["out"].strip() else "no output"
        self.add("static_gate", "PASS" if ok else "FAIL", last[:200], res)

    def gate_coverage(self) -> None:
        res = self.run_cmd("coverage_report", [sys.executable, "tools/coverage_report.py"], timeout=1800)
        ok = res["rc"] == 0 and "gate=PASS" in res["out"]
        summary = ""
        for ln in res["out"].splitlines():
            if ln.startswith("[coverage] suites"):
                summary = ln.strip()
                break
        self.add("coverage", "PASS" if ok else "FAIL", summary[:200] or "no coverage summary", res)

    def gate_sql_corpus(self) -> None:
        cmd = [sys.executable, "tools/sql_corpus_runner.py"]
        if self.spid3r:
            cmd.extend(["--spid3r", str(self.spid3r)])
        res = self.run_cmd("sql_corpus", cmd, timeout=600)
        ok = res["rc"] == 0 and "[corpus] gate=PASS" in res["out"]
        summary = ""
        for ln in res["out"].splitlines():
            if ln.startswith("[corpus] cases="):
                summary = ln.replace("[corpus] ", "").strip()
                break
        self.add("sql_corpus", "PASS" if ok else "FAIL", summary[:200] or "no corpus summary", res)

    def gate_drivers(self, skip: bool, require: bool) -> None:
        if skip:
            self.add("driver_matrix", "SKIPPED", "skipped by --skip-drivers")
            return
        if not docker_available():
            self.add("driver_matrix", "FAIL" if require else "SKIPPED", "docker not available" + (" (required)" if require else ""))
            return
        res = self.run_cmd("driver_matrix", [sys.executable, "tools/run_driver_matrix.py"], timeout=900)
        combined = res["out"] + "\n" + res["err"]
        pass_count = len(re.findall(r":\s*PASS\b", combined))
        fail_lines = [ln.strip() for ln in combined.splitlines() if ": FAIL" in ln or "Traceback" in ln]
        ok = res["rc"] == 0 and not fail_lines and pass_count >= 6
        detail = f"{pass_count} driver checks PASS" + (f"; failures: {'; '.join(ln[:80] for ln in fail_lines[:6])}" if fail_lines else "")
        self.add("driver_matrix", "PASS" if ok else "FAIL", detail[:500], res, extra={"pass_count": pass_count})

    # -- report -------------------------------------------------------------

    def finalize(self) -> int:
        finished = utc_now()
        passed = sum(1 for s in self.steps if s["status"] == "PASS")
        failed = sum(1 for s in self.steps if s["status"] == "FAIL")
        skipped = sum(1 for s in self.steps if s["status"] == "SKIPPED")
        overall = "PASS" if failed == 0 else "FAIL"
        rc_commit, commit = (lambda r: (r.returncode, r.stdout.strip()))(subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(ROOT), capture_output=True, text=True))
        report = {
            "schema": "ysbase.ci_gate/1",
            "run_id": f"ci-gate-{self.started.strftime('%Y%m%dT%H%M%SZ')}",
            "started_at_utc": iso_z(self.started),
            "finished_at_utc": iso_z(finished),
            "commit": commit if rc_commit == 0 else "unknown",
            "spid3r_binary": str(self.spid3r) if self.spid3r else "not used (--no-build)",
            "host": {
                "os": platform.platform(),
                "machine": platform.machine(),
                "python": platform.python_version(),
                "logical_cpus": os.cpu_count(),
            },
            "build_from_source": self.build,
            "overall": overall,
            "summary": {"passed": passed, "failed": failed, "skipped": skipped, "total": len(self.steps)},
            "steps": self.steps,
        }
        json_path = self.artifacts / "ci_gate_report.json"
        md_path = self.artifacts / "ci_gate_report.md"
        json_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

        lines = [
            "# YSBASE CI Gate Report",
            "",
            f"- **Run ID:** `{report['run_id']}`",
            f"- **Commit:** `{report['commit']}`",
            f"- **Host:** {report['host']['os']} · {report['host']['logical_cpus']} logical CPUs · Python {report['host']['python']}",
            f"- **Build from source:** {str(self.build).lower()}",
            f"- **Overall:** **{overall}** ({passed} PASS / {failed} FAIL / {skipped} SKIPPED)",
            "",
            "| Gate | Status | Detail | Duration (s) | Log |",
            "| :--- | :---: | :--- | ---: | :--- |",
        ]
        for s in self.steps:
            detail = str(s.get("detail", "")).replace("|", "\\|")
            lines.append(f"| `{s['name']}` | **{s['status']}** | {detail} | {s.get('duration_s', 0)} | `{s.get('log', '')}` |")
        lines.extend([
            "",
            "> Gates are mandatory: any FAIL makes the overall result FAIL. SKIPPED gates are reported explicitly and are never counted as PASS.",
            "",
        ])
        md_path.write_text("\n".join(lines), encoding="utf-8")
        print(f"\n[CI GATE] overall={overall} pass={passed} fail={failed} skipped={skipped}")
        print(f"[CI GATE] report: {md_path}")
        return 0 if overall == "PASS" else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--artifacts-dir", default=str(ROOT / "docs" / "benchmarks" / "ci" / utc_now().strftime("%Y%m%dT%H%M%SZ")))
    ap.add_argument("--build", action=argparse.BooleanOptionalAction, default=True, help="build engine + tests from source with Spid3r AOT (default: true)")
    ap.add_argument("--spid3r", default=None, help="path to spid3r binary (default: auto-detect)")
    ap.add_argument("--skip-drivers", action="store_true")
    ap.add_argument("--require-drivers", action="store_true", help="fail instead of skip when Docker is unavailable")
    ap.add_argument("--fuzz-iterations", type=int, default=300)
    ap.add_argument("--fuzz-duration-s", type=int, default=2)
    ap.add_argument("--only", default="", help="comma-separated subset of gates: boundary,engine,tests,fuzz,fuzz_m5,harness,static,coverage,corpus,drivers")
    args = ap.parse_args()

    artifacts = Path(args.artifacts_dir)
    if not artifacts.is_absolute():
        artifacts = ROOT / artifacts
    artifacts.mkdir(parents=True, exist_ok=True)
    only = {x.strip() for x in args.only.split(",") if x.strip()}

    def want(name: str) -> bool:
        return (not only) or (name in only)

    spid3r = None
    if args.build:
        try:
            spid3r = find_spid3r(args.spid3r)
        except FileNotFoundError as e:
            print(f"ERROR: {e}")
            return 2

    runner = GateRunner(artifacts, args.build, spid3r)
    if want("boundary"):
        runner.gate_boundary()
    if want("engine"):
        runner.gate_engine_build()
    if want("tests"):
        runner.gate_aot_tests()
    if want("fuzz"):
        runner.gate_fuzz_smoke(args.fuzz_iterations, args.fuzz_duration_s)
    if want("fuzz") or want("fuzz_m5"):
        runner.gate_fuzz_m5()
    if want("harness"):
        runner.gate_harness_smoke()
    if want("static"):
        runner.gate_static()
    if want("coverage"):
        runner.gate_coverage()
    if want("corpus"):
        runner.gate_sql_corpus()
    if want("drivers"):
        runner.gate_drivers(args.skip_drivers, args.require_drivers)
    return runner.finalize()


if __name__ == "__main__":
    raise SystemExit(main())
