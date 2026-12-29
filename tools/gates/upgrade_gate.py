#!/usr/bin/env python3
"""M5-T6 gate check: on-disk format versioning and upgrade contract.

Verifies:
  1. AOT suite tests/test_format_upgrade.matrix passes (prints M5_T6_TESTS_OK).
  2. Upgrade evidence docs/benchmarks/results/reliability/m5_t6_upgrade.json:
     verdict PASS, all 11 required steps present and ok, prior-release baseline
     (tag v0.1.0-baseline) binary + commit recorded, fixture and replication
     checksums consistent.
  3. Archived prior-release fixture docs/benchmarks/results/reliability/upgrade_fixture_v1:
     every file listed in FIXTURE.json exists with matching size + sha256.
  4. Live re-check on a copy of the archived fixture with the current binary:
     format -> 1/upgrade_available, upgrade -> upgraded, verify -> OK format 2
     upgraded_from=1, rollback -> rolled_back, verify -> OK format 1.
  5. Docs: docs/operations/UPGRADE_CONTRACT.md and the M5-T6 report exist and
     the contract covers the registry, forward-compatibility rules, rolling
     upgrade procedure and the rollback manifest.

Writes docs/benchmarks/results/reliability/m5_t6_gate.json (M5_T6_GATE_OK / M5_T6_GATE_FAIL).
"""
from __future__ import annotations

import os
import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tools" / "reliability"))
import soak_runner as soakrun  # noqa: E402

HARNESS = ROOT / "docs" / "benchmarks" / "results" / "reliability"
EVIDENCE = HARNESS / "m5_t6_upgrade.json"
FIXTURE = HARNESS / "upgrade_fixture_v1"
CONTRACT = ROOT / "docs" / "operations" / "UPGRADE_CONTRACT.md"
REPORT = ROOT / "docs" / "benchmarks" / "format_upgrade.md"
REQUIRED_STEPS = [
    "baseline_build", "fixture_v1", "current_reads_v1", "upgrade_in_place", "downgrade_guard",
    "idempotent_upgrade", "rollback", "sql_wal_v1_replay", "combined_dir", "backup_restore", "mixed_version_repl",
]


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(p: Path):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def run(cmd: list[str], timeout: int = 120) -> dict:
    r = subprocess.run([str(c) for c in cmd], cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)
    return {"rc": r.returncode, "out": r.stdout + r.stderr}


def kv(text: str) -> dict:
    out = {}
    for ln in text.splitlines():
        if ":" in ln:
            k, v = ln.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def ensure_test_binary(spid3r: Path) -> Path:
    src = ROOT / "tests" / "test_format_upgrade.matrix"
    exe = ROOT / "build" / "ci" / "test_format_upgrade.exe"
    need = not exe.is_file()
    if not need:
        em = exe.stat().st_mtime
        if src.stat().st_mtime > em:
            need = True
        for p in list((ROOT / "src").rglob("*.matrix")) + list((ROOT / "tools").glob("*.matrix")):
            if p.stat().st_mtime > em:
                need = True
                break
    if need:
        exe.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run([str(spid3r), "build", str(src), "--release", "-o", str(exe)], cwd=str(ROOT), capture_output=True, text=True, timeout=600)
        if r.returncode != 0 or not exe.is_file():
            raise RuntimeError(f"build failed: {r.stdout[-300:]} {r.stderr[-300:]}")
    return exe


def check_evidence() -> dict:
    ev = load_json(EVIDENCE)
    out = {"ok": False, "problems": [], "steps": 0, "baseline": None}
    if ev is None:
        out["problems"].append("evidence missing or unreadable")
        return out
    if ev.get("schema") != "ysbase.m5_t6_upgrade/1":
        out["problems"].append("bad schema")
    if ev.get("verdict") != "PASS" or ev.get("ok") is not True:
        out["problems"].append(f"verdict={ev.get('verdict')} failed_step={ev.get('failed_step')}")
    steps = {s["id"]: s for s in ev.get("steps", [])}
    for sid in REQUIRED_STEPS:
        if sid not in steps or not steps[sid].get("ok"):
            out["problems"].append(f"step missing or failed: {sid}")
    out["steps"] = len(steps)
    base = ev.get("baseline") or {}
    if base.get("tag") != "v0.1.0-baseline":
        out["problems"].append(f"baseline tag: {base.get('tag')}")
    if len(str(base.get("commit", ""))) != 40:
        out["problems"].append("baseline commit not recorded")
    if len(str(base.get("binary_sha256", ""))) != 64:
        out["problems"].append("baseline binary sha not recorded")
    out["baseline"] = {"tag": base.get("tag"), "commit": base.get("commit"), "binary_sha256": base.get("binary_sha256")}
    fx = ev.get("fixture") or {}
    if int(fx.get("rows", 0)) <= 0 or len(str(fx.get("checksum", ""))) != 64:
        out["problems"].append("fixture summary missing")
    repl = ev.get("replication") or []
    if len(repl) != 2:
        out["problems"].append("replication rows missing")
    else:
        for r in repl:
            if r.get("applied_lsn") != r.get("primary_lsn") or not r.get("checksum"):
                out["problems"].append(f"replication mismatch: {r.get('tag')}")
    out["ok"] = len(out["problems"]) == 0
    return out


def check_fixture() -> dict:
    out = {"ok": False, "problems": [], "files": 0, "bytes": 0}
    fj = load_json(FIXTURE / "FIXTURE.json")
    if fj is None:
        out["problems"].append("FIXTURE.json missing")
        return out
    for nm, meta in (fj.get("files") or {}).items():
        fp = FIXTURE / nm
        if not fp.is_file():
            out["problems"].append(f"missing {nm}")
            continue
        if fp.stat().st_size != int(meta["size"]):
            out["problems"].append(f"size mismatch {nm}")
            continue
        if sha256_file(fp) != meta["sha256"]:
            out["problems"].append(f"sha256 mismatch {nm}")
            continue
        out["files"] += 1
        out["bytes"] += int(meta["size"])
    # the archived sql.wal (from the prior-release serve) must exist too
    if not (FIXTURE / "sql.wal").is_file():
        out["problems"].append("sql.wal missing")
    out["ok"] = len(out["problems"]) == 0 and out["files"] >= 4
    return out


def live_recheck() -> dict:
    out = {"ok": False, "problems": [], "detail": ""}
    exe = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")
    if not exe.is_file():
        out["problems"].append("build/ysbased.exe missing")
        return out
    work = ROOT / "bench_tmp" / "m5_t6" / "gate"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)
    d = work / "dir"
    d.mkdir()
    for f in FIXTURE.iterdir():
        if f.is_file() and f.name != "FIXTURE.json" and f.name != "sql.wal":
            shutil.copy2(f, d / f.name)
    rb = work / "rb"
    f0 = run([exe, "format", d])
    m0 = kv(f0["out"])
    if f0["rc"] != 0 or m0.get("format_version") != "1" or m0.get("status") != "upgrade_available":
        out["problems"].append(f"format on fixture: {m0.get('format_version')} {m0.get('status')}")
    up = run([exe, "upgrade", "--data-dir", d, "--rollback-dir", rb])
    mu = kv(up["out"])
    if up["rc"] != 0 or mu.get("result") != "upgraded":
        out["problems"].append(f"upgrade: {up['out'][-200:]}")
    v1 = run([exe, "verify", d])
    if v1["rc"] != 0 or "format_version:      2 " not in v1["out"] or "upgraded_from=1" not in v1["out"]:
        out["problems"].append("verify after upgrade")
    rbk = run([exe, "rollback", "--data-dir", d, "--rollback-dir", rb])
    mr = kv(rbk["out"])
    if rbk["rc"] != 0 or mr.get("result") != "rolled_back":
        out["problems"].append(f"rollback: {rbk['out'][-200:]}")
    v2 = run([exe, "verify", d])
    if v2["rc"] != 0 or "format_version:      1 " not in v2["out"]:
        out["problems"].append("verify after rollback")
    out["ok"] = len(out["problems"]) == 0
    out["detail"] = "archived prior-release fixture: format 1 -> upgrade -> verify format 2 upgraded_from=1 -> rollback -> verify format 1"
    return out


def check_docs() -> dict:
    out = {"ok": False, "problems": []}
    if not CONTRACT.is_file():
        out["problems"].append("docs/operations/UPGRADE_CONTRACT.md missing")
    else:
        txt = CONTRACT.read_text(encoding="utf-8")
        for token in ["manifest", "segment", "wal_record", "sql_wal_record", "backup_manifest",
                      "format_newer_than_supported", "format_too_old", "format_unsupported_feature",
                      "format_upgrade_required", "Forward-compatibility", "Rolling-upgrade", "Rollback manifest",
                      "ROLLBACK.json", "UPGRADE.json", "ysbased upgrade", "ysbased rollback"]:
            if token not in txt:
                out["problems"].append(f"contract missing: {token}")
    if not REPORT.is_file():
        out["problems"].append("format_upgrade.md missing")
    out["ok"] = len(out["problems"]) == 0
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HARNESS / "m5_t6_gate.json"))
    args = ap.parse_args()
    checks: list[dict] = []
    spid3r = soakrun.find_spid3r()

    # 1. AOT suite
    test_ok = False
    test_detail = ""
    try:
        exe = ensure_test_binary(spid3r)
        r = subprocess.run([str(exe)], cwd=str(ROOT), capture_output=True, text=True, timeout=300)
        txt = (r.stdout or "") + "\n" + (r.stderr or "")
        test_ok = r.returncode == 0 and "M5_T6_TESTS_OK" in txt and "M5_T6_GROUP_FAIL" not in txt
        test_detail = " | ".join(txt.strip().splitlines()[-2:])[:200]
    except Exception as exc:  # noqa: BLE001
        test_detail = f"run failed: {exc}"
    checks.append({"name": "aot_test_m5_t6", "pass": test_ok, "detail": test_detail})

    ev = check_evidence()
    checks.append({"name": "upgrade_evidence", "pass": ev["ok"],
                   "detail": f"steps={ev['steps']}/{len(REQUIRED_STEPS)} baseline={ev['baseline']}" + ("" if ev["ok"] else " problems=" + "; ".join(ev["problems"]))})
    fx = check_fixture()
    checks.append({"name": "fixture_integrity", "pass": fx["ok"],
                   "detail": f"files={fx['files']} bytes={fx['bytes']}" + ("" if fx["ok"] else " problems=" + "; ".join(fx["problems"]))})
    lr = live_recheck()
    checks.append({"name": "live_upgrade_recheck", "pass": lr["ok"], "detail": lr["detail"] + ("" if lr["ok"] else " problems=" + "; ".join(lr["problems"]))})
    docs = check_docs()
    checks.append({"name": "docs_contract", "pass": docs["ok"], "detail": "contract + report present" + ("" if docs["ok"] else " problems=" + "; ".join(docs["problems"]))})

    ok = all(c["pass"] for c in checks)
    report = {
        "schema": "ysbase.m5_t6_gate/1",
        "gate": "M5-T6",
        "generated_at_utc": soakrun.utc_now(),
        "criteria": [
            "AOT suite tests/test_format_upgrade.matrix passes (format registry, manifest v1/v2, refusal, upgrade, rollback, incomplete upgrade, sql.wal-only/corrupt)",
            "Upgrade evidence m5_t6_upgrade.json PASS with all 11 steps incl. prior-release baseline (tag v0.1.0-baseline) build, fixture, upgrade, downgrade guard, rollback, backup/restore auto-upgrade, mixed-version replication both directions",
            "Archived prior-release fixture integrity (size + sha256 for every file)",
            "Live upgrade/rollback re-check on the archived fixture with the current build/ysbased.exe",
            "Upgrade contract doc (registry, forward-compat rules, rolling-upgrade procedure, rollback manifest) + M5-T6 report",
        ],
        "verdict": "OK" if ok else "FAIL",
        "ok": ok,
        "checks": checks,
        "artifacts": {
            "evidence": "docs/benchmarks/results/reliability/m5_t6_upgrade.json",
            "fixture": "docs/benchmarks/results/reliability/upgrade_fixture_v1/",
            "contract": "docs/operations/UPGRADE_CONTRACT.md",
            "report": "docs/benchmarks/format_upgrade.md",
            "aot_test": "tests/test_format_upgrade.matrix",
        },
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for c in checks:
        print(f"[m5-t6-gate] {'PASS' if c['pass'] else 'FAIL'} {c['name']}: {c['detail']}")
    print(f"[m5-t6-gate] overall={report['verdict']} -> {out}")
    if ok:
        print("M5_T6_GATE_OK")
        return 0
    print("M5_T6_GATE_FAIL")
    return 1


if __name__ == "__main__":
    sys.exit(main())
