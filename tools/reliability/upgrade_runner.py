#!/usr/bin/env python3
"""M5-T6 on-disk format upgrade test from the prior release (tag v0.1.0-baseline).

Builds the prior-release engine (tag v0.1.0-baseline tree, commit 2b4303f) and the
current engine from source, then exercises the upgrade contract end to end:

  1. baseline_build          prior-release ysbased + fixture tool built from the tag tree
  2. fixture_v1              prior-release binary creates a data dir (MANIFEST v1 + segments + WAL)
  3. current_reads_v1        current binary reads/verifies v1 (format 1), refuses read-write open,
                             refuses promote until upgraded
  4. upgrade_in_place        `ysbased upgrade` 1 -> 2: rollback manifest + UPGRADE.json, both slots v2,
                             verify OK, row count + table checksum identical
  5. downgrade_guard         prior-release binary refuses the upgraded dir (verify/dump/fmt)
  6. idempotent_upgrade      second upgrade -> already_current, no new rollback snapshot
  7. rollback                post-upgrade writes -> rollback refused; --force restores the v1 dir,
                             prior-release binary reads it again with the original checksum
  8. sql_wal_v1_replay       sql.wal written by prior-release `serve` is replayed by the current
                             binary; current-appended sql.wal is replayed by the prior-release binary
  9. combined_dir            engine + sql.wal in one dir: upgrade, serve, rollback
 10. backup_restore          backup taken by prior-release binary restores + auto-upgrades to format 2;
                             current backup records backup_format_version 2 and prior-release restore refuses
 11. mixed_version_repl      real TCP WAL streaming: v1 primary -> v2 standby and v2 primary -> v1 standby

Writes docs/benchmarks/results/reliability/m5_t6_upgrade.json and prints M5_T6_UPGRADE_OK.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "tools"))
import soak_runner as soakrun  # noqa: E402
from ysbase_pgwire import PgConn  # noqa: E402

WORK = ROOT / "bench_tmp" / "m5_t6" / "run"
OUT = ROOT / "docs" / "benchmarks" / "results" / "reliability" / "m5_t6_upgrade.json"
FIXTURE_DIR = ROOT / "docs" / "benchmarks" / "results" / "reliability" / "upgrade_fixture_v1"
BASELINE_TAG = "v0.1.0-baseline"
CUR_EXE = ROOT / "build" / ("ysbased.exe" if os.name == "nt" else "ysbased")
CUR_TOOL = ROOT / "build" / "upgrade_engine_tool_cur.exe"
BASE_EXE = WORK / "ysbased_v0.1.0_baseline.exe"
BASE_TOOL = WORK / "m5_t6_tool_v010.exe"
TOOL_SRC = ROOT / "tools" / "reliability" / "upgrade_engine_tool.matrix"


class StepFail(Exception):
    pass


def rel(p: Path) -> str:
    try:
        return p.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(p)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def run(cmd: list[str], cwd: Path = ROOT, timeout: int = 90) -> dict:
    t0 = time.monotonic()
    try:
        r = subprocess.run([str(c) for c in cmd], cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
        return {"rc": r.returncode, "out": r.stdout, "err": r.stderr, "timed_out": False, "dur_s": round(time.monotonic() - t0, 3)}
    except subprocess.TimeoutExpired as e:
        return {"rc": -9, "out": (e.stdout or "") if isinstance(e.stdout, str) else "", "err": "timeout", "timed_out": True, "dur_s": round(time.monotonic() - t0, 3)}


def kv(text: str) -> dict:
    """Parse 'KEY k=v k2=v2' lines and '  key: value' lines into a flat dict."""
    out: dict[str, str] = {}
    for ln in text.splitlines():
        ln = ln.strip()
        if not ln:
            continue
        parts = ln.split()
        if len(parts) >= 2 and parts[0].isupper() and "=" in ln:
            out["_line_" + parts[0]] = ln
            for tok in parts[1:]:
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    out[k] = v
        elif ":" in ln:
            k, v = ln.split(":", 1)
            out[k.strip()] = v.strip()
    return out


def must(cond: bool, msg: str) -> None:
    if not cond:
        raise StepFail(msg)


def clean_dir(p: Path) -> None:
    if p.exists():
        shutil.rmtree(p)
    p.mkdir(parents=True, exist_ok=True)


def copy_dir(src: Path, dst: Path) -> None:
    clean_dir(dst)
    for f in sorted(src.iterdir()):
        if f.is_file():
            shutil.copy2(f, dst / f.name)


def dir_files(p: Path) -> dict:
    out = {}
    for f in sorted(p.iterdir()):
        if f.is_file():
            out[f.name] = {"size": f.stat().st_size, "sha256": sha256_file(f)}
    return out


def start_serve(exe: Path, data_dir: Path, timeout: float = 15.0):
    proc = subprocess.Popen([str(exe), "serve", "--listen", "127.0.0.1:0", "--data-dir", str(data_dir)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
    t0 = time.monotonic()
    addr = None
    while time.monotonic() - t0 < timeout:
        ln = proc.stdout.readline() if proc.stdout else ""
        if not ln:
            break
        if ln.startswith("YSBASE_LISTENING "):
            addr = ln.split(" ", 1)[1].strip()
            break
    if addr is None:
        err = proc.stderr.read() if proc.stderr else ""
        proc.kill()
        raise StepFail(f"serve failed to start for {exe.name}: {err[:400]}")
    host, port = addr.rsplit(":", 1)
    return proc, host, int(port)


def stop_serve(proc: subprocess.Popen) -> None:
    try:
        proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=10)
    except Exception:  # noqa: BLE001
        pass


def pg_rows(host: str, port: int, sql: str) -> list:
    c = PgConn(host, port, timeout=20.0)
    try:
        return c.query_rows(sql)
    finally:
        c.close()


def pg_exec(host: str, port: int, sql: str) -> None:
    c = PgConn(host, port, timeout=20.0)
    try:
        c.query(sql)
    finally:
        c.close()


def build_all(steps: list, spid3r: Path) -> dict:
    info: dict = {}
    # current engine + tool
    soakrun.ensure_binary(spid3r, ROOT / "src" / "main.matrix", CUR_EXE)
    soakrun.ensure_binary(spid3r, TOOL_SRC, CUR_TOOL)
    ver_cur = run([CUR_EXE, "version"])
    info["current"] = {"binary": rel(CUR_EXE), "sha256": sha256_file(CUR_EXE), "version": ver_cur["out"].strip(),
                       "tool_sha256": sha256_file(CUR_TOOL)}

    # baseline tag tree
    v010 = WORK / "v010"
    if v010.exists():
        shutil.rmtree(v010)
    v010.mkdir(parents=True, exist_ok=True)
    arc = subprocess.run(["git", "archive", BASELINE_TAG], cwd=str(ROOT), capture_output=True, timeout=120)
    must(arc.returncode == 0, f"git archive {BASELINE_TAG} failed: {arc.stderr.decode(errors='replace')[:300]}")
    with tarfile.open(fileobj=io.BytesIO(arc.stdout)) as tf:
        tf.extractall(v010, filter="data")
    commit = subprocess.run(["git", "rev-parse", f"{BASELINE_TAG}^{{commit}}"], cwd=str(ROOT), capture_output=True, text=True).stdout.strip()
    # fixture tool source is shared (driver code only, not engine code)
    (v010 / "tools").mkdir(parents=True, exist_ok=True)
    shutil.copy2(TOOL_SRC, v010 / "tools" / TOOL_SRC.name)

    rb = run([spid3r, "build", "src/main.matrix", "--release", "-o", BASE_EXE], cwd=v010, timeout=600)
    must(rb["rc"] == 0 and BASE_EXE.is_file(), f"baseline engine build failed: {rb['out'][-300:]} {rb['err'][-300:]}")
    rt = run([spid3r, "build", "tools/reliability/upgrade_engine_tool.matrix", "--release", "-o", BASE_TOOL], cwd=v010, timeout=600)
    must(rt["rc"] == 0 and BASE_TOOL.is_file(), f"baseline tool build failed: {rt['out'][-300:]} {rt['err'][-300:]}")
    ver_base = run([BASE_EXE, "version"])
    info["baseline"] = {
        "tag": BASELINE_TAG, "commit": commit, "tree_files": sum(1 for _ in v010.rglob("*") if _.is_file()),
        "binary": rel(BASE_EXE), "binary_sha256": sha256_file(BASE_EXE), "version": ver_base["out"].strip(),
        "tool_sha256": sha256_file(BASE_TOOL), "tool_source": rel(TOOL_SRC),
        "note": "prior-release engine built from the tagged tree; fixture tool is the shared driver compiled against it",
    }
    steps.append({"id": "baseline_build", "ok": True,
                  "detail": f"baseline {commit[:12]} {ver_base['out'].strip()} sha={info['baseline']['binary_sha256'][:16]} | current sha={info['current']['sha256'][:16]}"})
    return info


def scenario_engine(steps: list, state: dict) -> None:
    fixture = WORK / "fixture_v1"
    clean_dir(fixture)
    r = run([BASE_TOOL, "make", fixture, "60"])
    must(r["rc"] == 0 and "MAKE_OK" in r["out"], f"baseline make failed: {r['out']} {r['err']}")
    m = kv(r["out"])
    rows = int(m["rows"]); checksum = m["checksum"]; gen = int(m["gen"]); segs = int(m["segments"])
    files0 = dir_files(fixture)
    state["fixture"] = {"rows": rows, "checksum": checksum, "gen": gen, "segments": segs, "files": files0}
    v = run([BASE_EXE, "verify", fixture])
    must(v["rc"] == 0 and "result: OK" in v["out"], f"baseline verify of fixture failed: {v['out'][-300:]}")
    f0 = kv(run([BASE_TOOL, "fmt", fixture])["out"])
    must(f0.get("data_format") == "1" and f0.get("manifest_version") == "1", f"fixture not format 1: {f0}")
    # archive the prior-release fixture (small: MANIFEST + segments + WAL) with provenance
    copy_dir(fixture, FIXTURE_DIR)
    (FIXTURE_DIR / "FIXTURE.json").write_text(json.dumps({
        "schema": "ysbase.m5_t6_fixture/1",
        "produced_by": "tag v0.1.0-baseline engine (tools/reliability/upgrade_engine_tool.matrix make 60)",
        "rows": rows, "checksum": checksum, "generation": gen, "segments": segs,
        "files": files0,
    }, indent=2) + "\n", encoding="utf-8")
    steps.append({"id": "fixture_v1", "ok": True,
                  "detail": f"baseline tool: rows={rows} checksum={checksum[:16]} gen={gen} segments={segs}; files={','.join(sorted(files0))}; MANIFEST sha={files0['MANIFEST']['sha256'][:16]}; archived {rel(FIXTURE_DIR)}"})

    # ---- current binary reads v1 (read-only), refuses read-write paths
    fi = run([CUR_EXE, "format", fixture])
    fm = kv(fi["out"])
    must(fi["rc"] == 0 and fm.get("format_version") == "1" and fm.get("status") == "upgrade_available", f"current format on v1: {fi['out']}")
    cv = run([CUR_EXE, "verify", fixture])
    cvm = kv(cv["out"])
    must(cv["rc"] == 0 and "result: OK" in cv["out"] and cvm.get("format_version", "").startswith("1"), f"current verify on v1 failed: {cv['out'][-300:]}")
    must("format_1_upgrade_available" in cv["out"], "verify must flag upgrade available")
    op = run([CUR_TOOL, "open", fixture])
    must(op["rc"] != 0 and "format_upgrade_required" in op["out"], f"read-write open on v1 must be refused: {op['out']}")
    pr = run([CUR_EXE, "promote", "--data-dir", fixture, "--epoch", "2"])
    must(pr["rc"] != 0 and "format_upgrade_required" in pr["out"], f"promote on v1 must be refused: {pr['out']}")
    steps.append({"id": "current_reads_v1", "ok": True,
                  "detail": "format=1 upgrade_available; verify OK + WARN; read-write open refused (format_upgrade_required); promote refused (format_upgrade_required)"})

    # ---- upgrade in place
    engine_a = WORK / "engine_a"
    copy_dir(fixture, engine_a)
    rb_a = WORK / "engine_a_rollback"
    if rb_a.exists():
        shutil.rmtree(rb_a)
    up = run([CUR_EXE, "upgrade", "--data-dir", engine_a, "--rollback-dir", rb_a])
    um = kv(up["out"])
    must(up["rc"] == 0 and um.get("result") == "upgraded" and um.get("from_format") == "1" and um.get("to_format") == "2", f"upgrade failed: {up['out']}")
    uid = um.get("upgrade_id", "")
    must(len(uid) == 16, f"upgrade_id: {uid}")
    must((engine_a / "UPGRADE.json").is_file(), "UPGRADE.json missing")
    must((rb_a / "ROLLBACK.json").is_file(), "ROLLBACK.json missing")
    must(sha256_file(rb_a / "ROLLBACK.json") == um.get("rollback_sha256"), "rollback manifest sha mismatch")
    up_rec = json.loads((engine_a / "UPGRADE.json").read_text(encoding="utf-8"))
    rb_rec = json.loads((rb_a / "ROLLBACK.json").read_text(encoding="utf-8"))
    must(up_rec["schema"] == "ysbase.upgrade_record/1" and rb_rec["schema"] == "ysbase.rollback_manifest/1", "record schemas")
    must(up_rec["upgrade_id"] == uid and rb_rec["upgrade_id"] == uid, "upgrade_id mismatch in records")
    # every fixture file is in the rollback manifest with the same sha256
    rb_by_name = {f["name"]: f for f in rb_rec["files"]}
    for nm, meta in files0.items():
        must(nm in rb_by_name and rb_by_name[nm]["sha256"] == meta["sha256"], f"rollback manifest entry mismatch: {nm}")
    v2 = run([CUR_EXE, "verify", engine_a])
    v2m = kv(v2["out"])
    must(v2["rc"] == 0 and v2m.get("format_version", "").startswith("2") and "upgraded_from=1" in v2["out"] and uid in v2["out"], f"verify after upgrade: {v2['out'][-400:]}")
    fmt2 = kv(run([CUR_EXE, "format", engine_a])["out"])
    must(fmt2.get("format_version") == "2" and fmt2.get("status") == "current" and fmt2.get("upgraded_from") == "1" and fmt2.get("slots") == "slot0=ok slot1=ok", f"format after upgrade: {fmt2}")
    dp = run([CUR_TOOL, "dump", engine_a])
    dm = kv(dp["out"])
    must(dp["rc"] == 0 and int(dm["rows"]) == rows and dm["checksum"] == checksum, f"data mismatch after upgrade: {dp['out']}")
    tf = kv(run([CUR_TOOL, "fmt", engine_a])["out"])
    must(tf.get("data_format") == "2" and tf.get("manifest_version") == "2" and tf.get("upgraded_from") == "1", f"tool fmt after upgrade: {tf}")
    steps.append({"id": "upgrade_in_place", "ok": True,
                  "detail": f"upgrade_id={uid} gen {gen}->{um.get('manifest_generation')} rollback_files={len(rb_rec['files'])} rollback_sha={um.get('rollback_sha256', '')[:16]}; verify OK format=2 upgraded_from=1; rows={rows} checksum equal"})

    # ---- downgrade guard: prior-release binary refuses the upgraded dir
    bv = run([BASE_EXE, "verify", engine_a])
    must(bv["rc"] != 0 and "manifest_corrupt" in bv["out"], f"baseline verify must refuse v2 dir: {bv['out'][-300:]}")
    bd = run([BASE_TOOL, "dump", engine_a])
    must(bd["rc"] != 0 and "manifest_corrupt" in bd["out"], f"baseline dump must refuse v2 dir: {bd['out']}")
    bf = run([BASE_TOOL, "fmt", engine_a])
    must(bf["rc"] != 0 and "manifest_corrupt" in bf["out"], f"baseline fmt must refuse v2 dir: {bf['out']}")
    steps.append({"id": "downgrade_guard", "ok": True,
                  "detail": "prior-release verify: manifest_error manifest_corrupt; prior-release dump/fmt: manifest_corrupt (both MANIFEST slots v2)"})

    # ---- idempotent upgrade
    rb_idem = WORK / "engine_a_idem"
    if rb_idem.exists():
        shutil.rmtree(rb_idem)
    up2 = run([CUR_EXE, "upgrade", "--data-dir", engine_a, "--rollback-dir", rb_idem])
    u2m = kv(up2["out"])
    must(up2["rc"] == 0 and u2m.get("result") == "already_current", f"second upgrade: {up2['out']}")
    must(not (rb_idem / "ROLLBACK.json").exists(), "already_current must not write a rollback snapshot")
    steps.append({"id": "idempotent_upgrade", "ok": True, "detail": "second upgrade -> already_current, no new rollback snapshot"})

    # ---- post-upgrade writes: rollback refused, --force restores v1
    put = run([CUR_TOOL, "put", engine_a, "5"])
    pm = kv(put["out"])
    must(put["rc"] == 0 and int(pm["rows"]) == rows + 5, f"put after upgrade failed: {put['out']}")
    rr = run([CUR_EXE, "rollback", "--data-dir", engine_a, "--rollback-dir", rb_a])
    must(rr["rc"] != 0 and "rollback_refused_data_changed" in rr["out"], f"rollback without force must refuse: {rr['out']}")
    rf = run([CUR_EXE, "rollback", "--data-dir", engine_a, "--rollback-dir", rb_a, "--force"])
    rfm = kv(rf["out"])
    must(rf["rc"] == 0 and rfm.get("result") == "rolled_back" and rfm.get("forced") == "yes", f"forced rollback failed: {rf['out']}")
    must(not (engine_a / "UPGRADE.json").exists(), "UPGRADE.json must be removed by rollback")
    bd2 = run([BASE_TOOL, "dump", engine_a])
    bm2 = kv(bd2["out"])
    must(bd2["rc"] == 0 and int(bm2["rows"]) == rows and bm2["checksum"] == checksum, f"baseline dump after rollback: {bd2['out']}")
    bv2 = run([BASE_EXE, "verify", engine_a])
    must(bv2["rc"] == 0 and "result: OK" in bv2["out"], f"baseline verify after rollback: {bv2['out'][-300:]}")
    cv3 = run([CUR_EXE, "verify", engine_a])
    must(cv3["rc"] == 0 and "format_version:      1 " in cv3["out"], f"current verify after rollback: {cv3['out'][-300:]}")
    steps.append({"id": "rollback", "ok": True,
                  "detail": f"put 5 rows -> rollback refused (rollback_refused_data_changed) -> --force rolled_back -> prior-release dump rows={rows} checksum equal, prior-release verify OK, format 1"})

    # ---- upgrade again, leave at format 2
    rb_b = WORK / "engine_a_rollback2"
    if rb_b.exists():
        shutil.rmtree(rb_b)
    up3 = run([CUR_EXE, "upgrade", "--data-dir", engine_a, "--rollback-dir", rb_b])
    must(up3["rc"] == 0 and kv(up3["out"]).get("result") == "upgraded", f"re-upgrade failed: {up3['out']}")
    state["engine_v2"] = engine_a


def scenario_sql(steps: list, state: dict) -> None:
    sql_dir = WORK / "sql_dir"
    clean_dir(sql_dir)
    proc, host, port = start_serve(BASE_EXE, sql_dir)
    try:
        pg_exec(host, port, "CREATE TABLE t1 (id INT8 PRIMARY KEY, name TEXT, total INT8) MODE STRICT")
        pg_exec(host, port, "CREATE TABLE t2 (id INT8 PRIMARY KEY, v TEXT) MODE TURBO")
        for i in range(1, 7):
            pg_exec(host, port, f"INSERT INTO t1 (id, name, total) VALUES ({i}, 'row-{i}', {i * 100})")
        for i in range(1, 4):
            pg_exec(host, port, f"INSERT INTO t2 (id, v) VALUES ({i}, 'turbo-{i}')")
        pg_exec(host, port, "UPDATE t1 SET total = 999 WHERE id = 2")
        pg_exec(host, port, "DELETE FROM t1 WHERE id = 6")
        rows_before = pg_rows(host, port, "SELECT id, name, total FROM t1 ORDER BY id")
    finally:
        stop_serve(proc)
    must(len(rows_before) == 5, f"baseline rows: {len(rows_before)}")
    wal = sql_dir / "sql.wal"
    must(wal.is_file() and wal.stat().st_size > 0, "sql.wal missing after baseline serve")
    wal_sha0 = sha256_file(wal)
    wal_size0 = wal.stat().st_size

    # current binary: format/upgrade info, replay, append
    fi = kv(run([CUR_EXE, "format", sql_dir])["out"])
    must(fi.get("source") == "sql_wal" and fi.get("format_version") == "1" and fi.get("status") == "current", f"format sql-only: {fi}")
    up = run([CUR_EXE, "upgrade", "--data-dir", sql_dir])
    must(up["rc"] == 0 and kv(up["out"]).get("result") == "already_current" and "sql.wal-only" in up["out"], f"upgrade sql-only: {up['out']}")
    proc, host, port = start_serve(CUR_EXE, sql_dir)
    try:
        rows_cur = pg_rows(host, port, "SELECT id, name, total FROM t1 ORDER BY id")
        must(rows_cur == rows_before, f"v2 replay mismatch: {rows_cur} != {rows_before}")
        pg_exec(host, port, "INSERT INTO t1 (id, name, total) VALUES (7, 'row-7', 700)")
        pg_exec(host, port, "INSERT INTO t1 (id, name, total) VALUES (8, 'row-8', 800)")
        rows_after = pg_rows(host, port, "SELECT id, name, total FROM t1 ORDER BY id")
    finally:
        stop_serve(proc)
    must(len(rows_after) == 7, f"rows after v2 append: {len(rows_after)}")

    # prior-release binary replays the sql.wal that the current binary appended to
    proc, host, port = start_serve(BASE_EXE, sql_dir)
    try:
        rows_base = pg_rows(host, port, "SELECT id, name, total FROM t1 ORDER BY id")
    finally:
        stop_serve(proc)
    must(rows_base == rows_after, f"baseline replay of v2-appended sql.wal mismatch: {rows_base}")
    steps.append({"id": "sql_wal_v1_replay", "ok": True,
                  "detail": f"baseline sql.wal {wal_size0} B sha={wal_sha0[:16]}; v2 replay rows={len(rows_before)} equal; v2 appended 2 rows -> baseline replay rows={len(rows_base)} equal; format=sql_wal/1/current, upgrade=already_current"})
    state["sql_dir"] = sql_dir
    state["sql_rows"] = rows_after
    shutil.copy2(sql_dir / "sql.wal", FIXTURE_DIR / "sql.wal")


def scenario_combined(steps: list, state: dict) -> None:
    combo = WORK / "combo"
    copy_dir(WORK / "fixture_v1", combo)
    shutil.copy2(state["sql_dir"] / "sql.wal", combo / "sql.wal")
    wal_sha = sha256_file(combo / "sql.wal")
    rb = WORK / "combo_rb"
    if rb.exists():
        shutil.rmtree(rb)
    up = run([CUR_EXE, "upgrade", "--data-dir", combo, "--rollback-dir", rb])
    must(up["rc"] == 0 and kv(up["out"]).get("result") == "upgraded", f"combo upgrade: {up['out']}")
    must(sha256_file(combo / "sql.wal") == wal_sha, "upgrade must not modify sql.wal")
    v = run([CUR_EXE, "verify", combo])
    must(v["rc"] == 0 and "result: OK" in v["out"] and "format_version:      2 " in v["out"], f"combo verify: {v['out'][-300:]}")
    dm = kv(run([CUR_TOOL, "dump", combo])["out"])
    fx = state["fixture"]
    must(int(dm["rows"]) == fx["rows"] and dm["checksum"] == fx["checksum"], f"combo engine data: {dm}")
    proc, host, port = start_serve(CUR_EXE, combo)
    try:
        rows = pg_rows(host, port, "SELECT id, name, total FROM t1 ORDER BY id")
    finally:
        stop_serve(proc)
    must(rows == state["sql_rows"], f"combo sql rows mismatch: {rows}")
    bv = run([BASE_EXE, "verify", combo])
    must(bv["rc"] != 0 and "manifest_corrupt" in bv["out"], f"baseline must refuse upgraded combo: {bv['out'][-200:]}")
    rbk = run([CUR_EXE, "rollback", "--data-dir", combo, "--rollback-dir", rb])
    must(rbk["rc"] == 0 and kv(rbk["out"]).get("result") == "rolled_back", f"combo rollback: {rbk['out']}")
    bv2 = run([BASE_EXE, "verify", combo])
    must(bv2["rc"] == 0 and "result: OK" in bv2["out"], f"baseline verify after combo rollback: {bv2['out'][-300:]}")
    proc, host, port = start_serve(BASE_EXE, combo)
    try:
        rows2 = pg_rows(host, port, "SELECT id, name, total FROM t1 ORDER BY id")
    finally:
        stop_serve(proc)
    must(rows2 == state["sql_rows"], f"baseline sql rows after combo rollback: {rows2}")
    steps.append({"id": "combined_dir", "ok": True,
                  "detail": f"engine+sql.wal dir upgraded (sql.wal untouched sha={wal_sha[:16]}); verify OK; engine rows={fx['rows']} checksum equal; serve rows={len(rows)}; baseline refuses; rollback -> baseline verify OK + serve rows={len(rows2)}"})


def scenario_backup(steps: list, state: dict) -> None:
    fixture = WORK / "fixture_v1"
    fx = state["fixture"]
    keyf = WORK / "key.bin"
    if keyf.exists():
        keyf.unlink()
    keyf.write_bytes(os.urandom(32))
    bdir = WORK / "bk_v1"
    if bdir.exists():
        shutil.rmtree(bdir)
    bk = run([BASE_EXE, "backup", "--data-dir", fixture, "--out", bdir, "--key-file", keyf, "--id", "full1"])
    must(bk["rc"] == 0 and "YSBASE_BACKUP_OK" in bk["out"], f"baseline backup failed: {bk['out']} {bk['err']}")
    man1 = json.loads((bdir / "full1" / "backup_manifest.json").read_text(encoding="utf-8"))
    must("backup_format_version" not in man1 and "data_format" not in man1, "baseline backup manifest must be the prior-release (unversioned) schema")
    restored = WORK / "restored_v1"
    if restored.exists():
        shutil.rmtree(restored)
    rs = run([CUR_EXE, "restore", "--backup-dir", bdir, "--backup-id", "full1", "--to-dir", restored, "--key-file", keyf])
    must(rs["rc"] == 0 and "YSBASE_RESTORE_OK" in rs["out"], f"restore of prior-release backup failed: {rs['out']} {rs['err']}")
    rm = kv(rs["out"])
    must(int(rm["rows"]) == fx["rows"] and rm["checksum"] == fx["checksum"], f"restore checksum: {rs['out']}")
    rv = run([CUR_EXE, "verify", restored])
    must(rv["rc"] == 0 and "format_version:      2 " in rv["out"] and "upgraded_from=1" in rv["out"], f"restored dir not upgraded: {rv['out'][-400:]}")
    up_rec = json.loads((restored / "UPGRADE.json").read_text(encoding="utf-8"))
    must(up_rec.get("provenance") == "restore:full1", f"restore provenance: {up_rec.get('provenance')}")
    dm = kv(run([CUR_TOOL, "dump", restored])["out"])
    must(dm["checksum"] == fx["checksum"] and int(dm["rows"]) == fx["rows"], f"restored dump: {dm}")

    # current backup -> versioned manifest; prior-release restore refuses it
    bdir2 = WORK / "bk_v2"
    if bdir2.exists():
        shutil.rmtree(bdir2)
    bk2 = run([CUR_EXE, "backup", "--data-dir", state["engine_v2"], "--out", bdir2, "--key-file", keyf, "--id", "full2"])
    must(bk2["rc"] == 0 and "YSBASE_BACKUP_OK" in bk2["out"], f"current backup failed: {bk2['out']} {bk2['err']}")
    man2 = json.loads((bdir2 / "full2" / "backup_manifest.json").read_text(encoding="utf-8"))
    must(man2.get("backup_format_version") == 2 and man2.get("data_format") == 2, f"current backup manifest fields: {man2.get('backup_format_version')} {man2.get('data_format')}")
    restored2 = WORK / "restored_v2_by_base"
    if restored2.exists():
        shutil.rmtree(restored2)
    br = run([BASE_EXE, "restore", "--backup-dir", bdir2, "--backup-id", "full2", "--to-dir", restored2, "--key-file", keyf])
    must(br["rc"] != 0, f"prior-release restore of a format-2 backup must fail: {br['out']}")
    steps.append({"id": "backup_restore", "ok": True,
                  "detail": f"prior-release backup (unversioned manifest, {len(man1['files'])} files) -> current restore auto-upgrades to format 2 (upgraded_from=1, provenance restore:full1), rows={fx['rows']} checksum equal; current backup manifest backup_format_version=2 data_format=2; prior-release restore refuses format-2 backup ({br['out'].strip().splitlines()[0][:90]})"})


def repl_pair(pri_exe: Path, stb_exe: Path, tag: str, n_rows: int = 40) -> dict:
    pd = WORK / f"repl_{tag}_primary"
    sd = WORK / f"repl_{tag}_standby"
    clean_dir(pd)
    clean_dir(sd)
    p = subprocess.Popen([str(pri_exe), "repl-primary", str(pd), str(n_rows)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
    addr = None
    t0 = time.monotonic()
    while time.monotonic() - t0 < 20:
        ln = p.stdout.readline() if p.stdout else ""
        if not ln:
            break
        if ln.startswith("PRIMARY_LISTENING "):
            addr = ln.split(" ", 1)[1].strip()
            break
    if addr is None:
        try:
            p.kill()
        except OSError:
            pass
        err = p.stderr.read() if p.stderr else ""
        raise StepFail(f"{tag}: primary did not print PRIMARY_LISTENING ({pri_exe.name}: {err[:200]})")
    s = subprocess.run([str(stb_exe), "repl-standby", str(sd), addr, str(n_rows)], capture_output=True, text=True, timeout=60)
    # collect the primary's WROTE line
    wrote = ""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        ln = p.stdout.readline() if p.stdout else ""
        if not ln:
            break
        if ln.startswith("PRIMARY_WROTE "):
            wrote = ln.strip()
            break
    try:
        p.kill()
    except OSError:
        pass
    try:
        p.wait(timeout=10)
    except Exception:  # noqa: BLE001
        pass
    sm = kv(s.stdout)
    wm = kv(wrote)
    must("STANDBY_DONE" in s.stdout, f"{tag}: standby failed: {s.stdout[:300]} {s.stderr[:200]}")
    must(wrote != "", f"{tag}: primary did not report PRIMARY_WROTE (stdout tail: {p.stdout.read()[:300] if p.stdout else ''})")
    must(int(sm["rows"]) == n_rows and int(wm["rows"]) == n_rows, f"{tag}: rows primary={wm.get('rows')} standby={sm.get('rows')}")
    must(sm["checksum"] == wm["checksum"], f"{tag}: checksum mismatch primary={wm['checksum']} standby={sm['checksum']}")
    return {"tag": tag, "rows": n_rows, "checksum": sm["checksum"], "applied_lsn": int(sm["applied_lsn"]), "primary_lsn": int(wm["lsn"]),
            "primary_exe": pri_exe.name, "standby_exe": stb_exe.name, "standby_tries": int(sm["tries"])}


def scenario_replication(steps: list, state: dict) -> None:
    a = repl_pair(BASE_TOOL, CUR_TOOL, "v1pri_v2stb")
    b = repl_pair(CUR_TOOL, BASE_TOOL, "v2pri_v1stb")
    must(a["applied_lsn"] == a["primary_lsn"], f"v1pri->v2stb lsn mismatch: {a}")
    must(b["applied_lsn"] == b["primary_lsn"], f"v2pri->v1stb lsn mismatch: {b}")
    state["repl"] = [a, b]
    steps.append({"id": "mixed_version_repl", "ok": True,
                  "detail": f"v1 primary -> v2 standby: rows={a['rows']} checksum={a['checksum'][:16]} lsn={a['applied_lsn']}; v2 primary -> v1 standby: rows={b['rows']} checksum={b['checksum'][:16]} lsn={b['applied_lsn']}; both equal"})


def main() -> int:
    spid3r = soakrun.find_spid3r()
    clean_dir(WORK)
    steps: list[dict] = []
    state: dict = {}
    info: dict = {}
    err = ""
    try:
        info = build_all(steps, spid3r)
        scenario_engine(steps, state)
        scenario_sql(steps, state)
        scenario_combined(steps, state)
        scenario_backup(steps, state)
        scenario_replication(steps, state)
        verdict = "PASS"
    except StepFail as e:
        err = str(e)
        verdict = "FAIL"
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
        verdict = "FAIL"
    evidence = {
        "schema": "ysbase.m5_t6_upgrade/1",
        "generated_at_utc": soakrun.utc_now(),
        "host": soakrun.host_info(),
        "engine": info.get("current"),
        "baseline": info.get("baseline"),
        "fixture": state.get("fixture"),
        "fixture_dir": rel(FIXTURE_DIR),
        "replication": state.get("repl"),
        "steps": steps,
        "checks": len(steps),
        "failed_step": err,
        "verdict": verdict,
        "ok": verdict == "PASS",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(evidence, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for s in steps:
        print(f"[m5-t6] PASS {s['id']}: {s['detail']}")
    if verdict == "PASS":
        print(f"[m5-t6] evidence: {OUT}")
        print("M5_T6_UPGRADE_OK")
        return 0
    print(f"[m5-t6] FAILED: {err}")
    print(f"[m5-t6] evidence: {OUT}")
    print("M5_T6_UPGRADE_FAIL")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
