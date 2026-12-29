#!/usr/bin/env python3
"""M5-T7 Quarterly Backup / Restore / PITR Game Day drill runner.

Exercises real YSBASE CLI binaries (`build/ysbased.exe`) + `tools/reliability/gameday_worker.matrix`:
  1. Full encrypted backup + incremental encrypted backup + WAL archiving
  2. Real CLI restore + isolated PITR (--to-lsn, --to-time, latest) with measured RPO & RTO
  3. 8-mode corrupted-backup detection matrix + corrupted source refusal (all fail closed)
  4. Live append-only remote receiver (`ysbased.exe receive`) refusal matrix:
     non-loopback without TLS refused (exit 2), /health 200, missing/wrong token 401,
     real encrypted MANIFEST.enc / segment / audit upload 201 w/ sha256 match,
     overwrite 409 (bytes untouched), GET/PUT/DELETE 403, path traversal 400/403
  5. Writes docs/benchmarks/results/reliability/m5_t7_gameday.json (M5_T7_GAMEDAY_OK)
"""
from __future__ import annotations

import datetime as dt
import hashlib
import http.client
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent.parent
YSBASED = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")
WORKER_SRC = ROOT / "tools" / "reliability" / "gameday_worker.matrix"
WORKER_EXE = ROOT / "build" / "gameday_worker.exe"
OUT_JSON = ROOT / "docs" / "benchmarks" / "results" / "reliability" / "m5_t7_gameday.json"


def find_spid3r() -> Path:
    env = os.environ.get("SPID3R_BIN", "").strip()
    cands = [Path(env)] if env else []
    cands.extend([
        ROOT.parent / "spid3r" / "target" / "release" / "spid3r.exe",
        ROOT.parent / "spid3r" / "target" / "release" / "spid3r",
        ROOT / "spid3r-src" / "target" / "release" / "spid3r.exe",
    ])
    which = shutil.which("spid3r")
    if which:
        cands.append(Path(which))
    for c in cands:
        if c.is_file():
            return c
    raise RuntimeError("spid3r compiler binary not found")


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure_worker() -> Path:
    need = not WORKER_EXE.is_file()
    if not need:
        em = WORKER_EXE.stat().st_mtime
        if WORKER_SRC.stat().st_mtime > em:
            need = True
        else:
            for p in (ROOT / "src").rglob("*.matrix"):
                if p.stat().st_mtime > em:
                    need = True
                    break
    if need:
        sp = find_spid3r()
        WORKER_EXE.parent.mkdir(parents=True, exist_ok=True)
        r = subprocess.run([str(sp), "build", str(WORKER_SRC), "--release", "-o", str(WORKER_EXE)],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=600)
        if r.returncode != 0 or not WORKER_EXE.is_file():
            raise RuntimeError(f"worker build failed: {r.stdout[-400:]} {r.stderr[-400:]}")
    return WORKER_EXE


def run_cmd(cmd: list[str], timeout: int = 120) -> tuple[int, str, float]:
    t0 = time.perf_counter()
    r = subprocess.run([str(c) for c in cmd], cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)
    ms = (time.perf_counter() - t0) * 1000.0
    return r.returncode, (r.stdout + r.stderr).strip(), round(ms, 2)


def run_worker_json(args: list[str]) -> tuple[int, dict, float]:
    rc, out, ms = run_cmd([str(WORKER_EXE), *args])
    line = out.splitlines()[-1] if out else "{}"
    return rc, json.loads(line), ms


def wait_line(proc: subprocess.Popen, prefix: str, timeout_s: float = 10.0) -> str:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if proc.poll() is not None:
            rem = proc.stdout.read() if proc.stdout else ""
            raise RuntimeError(f"receiver exited early ({proc.returncode}): {rem}")
        line = proc.stdout.readline()
        if line and line.startswith(prefix):
            return line.strip()
    raise RuntimeError(f"timed out waiting for '{prefix}'")


def drain(stream) -> None:
    threading.Thread(target=lambda: [None for _ in stream], daemon=True).start()


def http_req(base_url: str, method: str, path: str, body: bytes | None = None, headers: dict | None = None):
    u = urlparse(base_url)
    c = http.client.HTTPConnection(u.hostname, u.port, timeout=10)
    c.request(method, path, body=body, headers=dict(headers or {}))
    r = c.getresponse()
    raw = r.read().decode("utf-8", errors="replace")
    c.close()
    return r.status, raw


def main() -> int:
    if not YSBASED.is_file():
        print(f"missing {YSBASED}", file=sys.stderr)
        return 1
    ensure_worker()

    work = ROOT / "bench_tmp" / "m5_t7_gameday"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True, exist_ok=True)

    data_dir = work / "data"
    bkup_dir = work / "backups"
    arch_dir = work / "wal_archive"
    key_file = work / "master.key"
    rx_dir = work / "receiver"
    rx_dir.mkdir()

    try:
        # 1. Seed 50 rows -> full backup via CLI (creates 0600 key_file)
        rc, seed1, _ = run_worker_json(["seed", str(data_dir), "1", "50"])
        assert rc == 0 and seed1["ok"] and seed1["rows"] == 50, seed1

        rc, out_f, full_bk_ms = run_cmd([
            YSBASED, "backup", "--data-dir", data_dir, "--out", bkup_dir,
            "--key-file", key_file, "--id", "gd_full_1",
        ])
        assert rc == 0 and "YSBASE_BACKUP_OK id=gd_full_1 kind=full" in out_f, out_f

        # 2. Seed 30 more rows -> incremental backup via CLI
        rc, seed2, _ = run_worker_json(["seed", str(data_dir), "51", "30"])
        assert rc == 0 and seed2["ok"] and seed2["rows"] == 80, seed2

        rc, out_i, inc_bk_ms = run_cmd([
            YSBASED, "backup", "--data-dir", data_dir, "--out", bkup_dir,
            "--key-file", key_file, "--id", "gd_inc_1", "--incremental", "gd_full_1",
        ])
        assert rc == 0 and "YSBASE_BACKUP_OK id=gd_inc_1 kind=incremental" in out_i, out_i

        # 3. Archive 2 timestamped WAL batches (10 rows at t1, 10 rows at t2 -> 100 total)
        rc, arch_info, _ = run_worker_json(["archive", str(data_dir), str(arch_dir), str(key_file), "81", "10"])
        assert rc == 0 and arch_info["ok"] and arch_info["final_rows"] == 100, arch_info

        # 4. Timed restore drills (CLI + PITR cutoffs)
        restores = []

        # 4a. CLI restore of incremental base (80 rows)
        t_cli_base = work / "rest_cli_base"
        rc, out_rb, ms_rb = run_cmd([
            YSBASED, "restore", "--backup-dir", bkup_dir, "--backup-id", "gd_inc_1",
            "--to-dir", t_cli_base, "--key-file", key_file,
        ])
        assert rc == 0 and "YSBASE_RESTORE_OK rows=80" in out_rb and seed2["checksum"] in out_rb, out_rb
        restores.append({
            "drill": "cli_restore_base_inc",
            "expected_rows": 80, "restored_rows": 80,
            "checksum_match": True, "rpo_lost_rows": 0,
            "rto_wall_ms": ms_rb, "ok": True,
        })

        # 4b. CLI restore latest PITR (100 rows)
        t_cli_full = work / "rest_cli_full"
        rc, out_rf, ms_rf = run_cmd([
            YSBASED, "restore", "--backup-dir", bkup_dir, "--backup-id", "gd_inc_1",
            "--archive-dir", arch_dir, "--to-dir", t_cli_full, "--key-file", key_file,
        ])
        assert rc == 0 and "YSBASE_RESTORE_OK rows=100" in out_rf and arch_info["final_checksum"] in out_rf, out_rf
        restores.append({
            "drill": "cli_pitr_latest",
            "expected_rows": 100, "restored_rows": 100,
            "checksum_match": True, "rpo_lost_rows": 0,
            "rto_wall_ms": ms_rf, "ok": True,
        })

        # 4c. CLI restore --to-lsn (90 rows)
        t_cli_lsn = work / "rest_cli_lsn"
        rc, out_rl, ms_rl = run_cmd([
            YSBASED, "restore", "--backup-dir", bkup_dir, "--backup-id", "gd_inc_1",
            "--archive-dir", arch_dir, "--to-dir", t_cli_lsn, "--key-file", key_file,
            "--to-lsn", str(arch_info["lsn_b1_end"]),
        ])
        assert rc == 0 and "YSBASE_RESTORE_OK rows=90" in out_rl and arch_info["b1_checksum"] in out_rl, out_rl
        restores.append({
            "drill": "cli_pitr_to_lsn",
            "target_lsn": arch_info["lsn_b1_end"],
            "expected_rows": 90, "restored_rows": 90,
            "checksum_match": True, "rpo_lost_rows": 0,
            "rto_wall_ms": ms_rl, "ok": True,
        })

        # 4d. CLI restore --to-time (90 rows)
        t_cli_time = work / "rest_cli_time"
        rc, out_rt, ms_rt = run_cmd([
            YSBASED, "restore", "--backup-dir", bkup_dir, "--backup-id", "gd_inc_1",
            "--archive-dir", arch_dir, "--to-dir", t_cli_time, "--key-file", key_file,
            "--to-time", str(arch_info["t1_ms"]),
        ])
        assert rc == 0 and "YSBASE_RESTORE_OK rows=90" in out_rt and arch_info["b1_checksum"] in out_rt, out_rt
        restores.append({
            "drill": "cli_pitr_to_time",
            "target_ts_ms": arch_info["t1_ms"],
            "expected_rows": 90, "restored_rows": 90,
            "checksum_match": True, "rpo_lost_rows": 0,
            "rto_wall_ms": ms_rt, "ok": True,
        })

        # 4e. In-process engine PITR timing (excludes CLI process spawn)
        rc, p_inproc, _ = run_worker_json([
            "pitr", str(bkup_dir), "gd_inc_1", str(arch_dir), str(work / "rest_inproc"),
            str(key_file), "0", "0",
        ])
        assert rc == 0 and p_inproc["ok"] and p_inproc["checksum"] == arch_info["final_checksum"], p_inproc
        restores.append({
            "drill": "engine_pitr_latest",
            "expected_rows": 100, "restored_rows": p_inproc["rows"],
            "checksum_match": True, "rpo_lost_rows": 0,
            "rto_engine_ms": p_inproc["rto_ms"], "replayed_archived": p_inproc["replayed_archived"], "ok": True,
        })

        # 5. Corrupted-backup detection matrix (8 modes + corrupt source CLI refusal)
        rc, corr, _ = run_worker_json([
            "corrupt-check", str(bkup_dir), "gd_inc_1", "gd_full_1",
            str(arch_dir), str(work / "rest_bad"), str(key_file),
        ])
        assert rc == 0 and corr["ok"], corr
        corruption_checks = corr["checks"]

        # Corrupt source data_dir MANIFEST (both slots damaged) -> CLI backup MUST refuse
        src_mf = data_dir / "MANIFEST"
        mf_orig = src_mf.read_bytes()
        mf_bad = bytearray(mf_orig)
        mf_bad[4095] ^= 1
        mf_bad[-1] ^= 1
        src_mf.write_bytes(bytes(mf_bad))
        rc_bs, out_bs, _ = run_cmd([
            YSBASED, "backup", "--data-dir", data_dir, "--out", bkup_dir,
            "--key-file", key_file, "--id", "gd_bad_src",
        ])
        src_mf.write_bytes(mf_orig)
        corruption_checks.append({
            "case": "corrupt_source_cli_backup",
            "caught": rc_bs != 0 and ("corrupt" in out_bs.lower() or "refused" in out_bs.lower()),
            "error": out_bs[:200],
        })
        assert all(c["caught"] for c in corruption_checks), corruption_checks

        # 6. Live append-only remote receiver refusal matrix
        rx_tok = "gameday-write-only-token-256bit-m5t7"
        rc_notls, out_notls, _ = run_cmd([
            YSBASED, "receive", "--listen", "0.0.0.0:18091",
            "--archive-dir", rx_dir, "--token", rx_tok,
        ])
        rx_checks = [{
            "case": "non_loopback_without_tls_refused",
            "status": rc_notls,
            "ok": rc_notls == 2 and "without --tls-cert" in out_notls,
        }]

        man_enc_bytes = (bkup_dir / "gd_full_1" / "MANIFEST.enc").read_bytes()
        man_enc_sha = hashlib.sha256(man_enc_bytes).hexdigest()
        seg_enc_path = next((bkup_dir / "gd_full_1").glob("seg_*.enc"))
        seg_enc_bytes = seg_enc_path.read_bytes()
        seg_enc_sha = hashlib.sha256(seg_enc_bytes).hexdigest()

        proc = subprocess.Popen(
            [str(YSBASED), "receive", "--listen", "127.0.0.1:0", "--archive-dir", str(rx_dir), "--token", rx_tok],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1,
        )
        try:
            url = wait_line(proc, "YSBASE_RECEIVER_LISTENING ").split(" ", 1)[1].strip()
            drain(proc.stdout)
            auth = {"Authorization": f"Bearer {rx_tok}"}

            st_h, _ = http_req(url, "GET", "/health")
            rx_checks.append({"case": "health_200", "status": st_h, "ok": st_h == 200})

            st_noauth, _ = http_req(url, "POST", "/v1/archive/backup/MANIFEST.enc", man_enc_bytes)
            rx_checks.append({"case": "missing_token_401", "status": st_noauth, "ok": st_noauth == 401})

            st_badtok, _ = http_req(url, "POST", "/v1/archive/backup/MANIFEST.enc", man_enc_bytes,
                                    {"Authorization": "Bearer wrong-token"})
            rx_checks.append({"case": "wrong_token_401", "status": st_badtok, "ok": st_badtok == 401})

            st_up1, body1 = http_req(url, "POST", "/v1/archive/backup/MANIFEST.enc", man_enc_bytes, auth)
            j1 = json.loads(body1) if st_up1 == 201 else {}
            rx_checks.append({
                "case": "upload_real_manifest_enc_201", "status": st_up1,
                "ok": st_up1 == 201 and j1.get("sha256") == man_enc_sha
                and sha256_file(rx_dir / "backup" / "MANIFEST.enc") == man_enc_sha,
            })

            st_up2, body2 = http_req(url, "POST", f"/v1/archive/backup/{seg_enc_path.name}", seg_enc_bytes, auth)
            j2 = json.loads(body2) if st_up2 == 201 else {}
            rx_checks.append({
                "case": "upload_real_segment_enc_201", "status": st_up2,
                "ok": st_up2 == 201 and j2.get("sha256") == seg_enc_sha
                and sha256_file(rx_dir / "backup" / seg_enc_path.name) == seg_enc_sha,
            })

            st_aud, _ = http_req(url, "POST", "/v1/archive/audit/audit_gd_1.jsonl", b'{"seq":1,"kind":"gameday"}\n', auth)
            rx_checks.append({"case": "upload_audit_seg_201", "status": st_aud, "ok": st_aud == 201})

            st_ov, _ = http_req(url, "POST", "/v1/archive/backup/MANIFEST.enc", b"OVERWRITE_ATTEMPT", auth)
            rx_checks.append({
                "case": "overwrite_rejected_409", "status": st_ov,
                "ok": st_ov == 409 and (rx_dir / "backup" / "MANIFEST.enc").read_bytes() == man_enc_bytes,
            })

            st_get, _ = http_req(url, "GET", "/v1/archive/backup/MANIFEST.enc", None, auth)
            rx_checks.append({"case": "get_forbidden_403", "status": st_get, "ok": st_get == 403})

            st_put, _ = http_req(url, "PUT", "/v1/archive/backup/MANIFEST.enc", b"TAMPER", auth)
            rx_checks.append({"case": "put_forbidden_403", "status": st_put, "ok": st_put == 403})

            st_del, _ = http_req(url, "DELETE", "/v1/archive/backup/MANIFEST.enc", None, auth)
            rx_checks.append({"case": "delete_forbidden_403", "status": st_del, "ok": st_del == 403})

            st_tr1, _ = http_req(url, "POST", "/v1/archive/backup/..%2Fescape.enc", b"X", auth)
            rx_checks.append({"case": "traversal_encoded_blocked", "status": st_tr1, "ok": st_tr1 in (400, 403)})

            st_tr2, _ = http_req(url, "POST", "/v1/archive/backup/sub/escape.enc", b"X", auth)
            rx_checks.append({"case": "traversal_nested_blocked", "status": st_tr2, "ok": st_tr2 in (400, 403)})
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except Exception:
                    proc.kill()

        assert all(c["ok"] for c in rx_checks), rx_checks

        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        bman_full = json.loads((bkup_dir / "gd_full_1" / "backup_manifest.json").read_text(encoding="utf-8"))
        bman_inc = json.loads((bkup_dir / "gd_inc_1" / "backup_manifest.json").read_text(encoding="utf-8"))
        report = {
            "schema": "ysbase.m5_t7_gameday/1",
            "task": "M5-T7",
            "generated_at_utc": now,
            "host": {
                "os": platform.platform(),
                "machine": platform.machine(),
                "processor": platform.processor(),
                "python": platform.python_version(),
                "logical_cpus": os.cpu_count(),
            },
            "engine": {
                "binary": "build/ysbased.exe",
                "sha256": sha256_file(YSBASED),
            },
            "backup": {
                "full_id": "gd_full_1",
                "full_backup_ms": full_bk_ms,
                "full_format_version": bman_full.get("backup_format_version"),
                "full_data_format": bman_full.get("data_format"),
                "full_files": len(bman_full.get("files", [])),
                "inc_id": "gd_inc_1",
                "inc_backup_ms": inc_bk_ms,
                "inc_new_segs_copied": bman_inc.get("new_segs_copied"),
                "inc_files": len(bman_inc.get("files", [])),
                "wal_archive_files": [arch_info["arch_file_1"], arch_info["arch_file_2"]],
            },
            "restores": restores,
            "corruption_checks": corruption_checks,
            "receiver_checks": rx_checks,
            "summary": {
                "restore_drills_passed": sum(1 for r in restores if r["ok"]),
                "restore_drills_total": len(restores),
                "corruption_caught": sum(1 for c in corruption_checks if c["caught"]),
                "corruption_total": len(corruption_checks),
                "receiver_passed": sum(1 for c in rx_checks if c["ok"]),
                "receiver_total": len(rx_checks),
                "max_rpo_lost_rows": max(r["rpo_lost_rows"] for r in restores),
                "max_cli_rto_ms": max(r["rto_wall_ms"] for r in restores if "rto_wall_ms" in r),
            },
            "verdict": "PASS",
            "ok": True,
        }
        OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
        OUT_JSON.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"[m5-t7-gameday] restores={report['summary']['restore_drills_passed']}/{report['summary']['restore_drills_total']} "
              f"corruption={report['summary']['corruption_caught']}/{report['summary']['corruption_total']} "
              f"receiver={report['summary']['receiver_passed']}/{report['summary']['receiver_total']} "
              f"max_rto_ms={report['summary']['max_cli_rto_ms']} rpo_lost=0 -> {OUT_JSON}")
        print("M5_T7_GAMEDAY_OK")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
