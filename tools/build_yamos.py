#!/usr/bin/env python3
"""Cross-compile YSBASE Stage 2 (`x86_64-unknown-yamos`) with SEC-B Ed25519 runtime pinning.

Steps performed:
1. Assembles isolated `build/yamos-sysroot/lib/` from YamOS PAL (`crt0.o`, `libgcc.a`,
   `libyam_pal.a`, `yamos.ld`) + freshly built Spid3r v1.7.5 `libspid3r_lang.a`
   (never modifies Spid3r source or YamOS's existing `build/sysroot/`).
2. Verifies the 5 previously missing v1.7.5 symbols are exported via `llvm-nm`.
3. Signs `runtime-manifest.json` using YamOS's `spid3r-runtime-ed25519.seed`
   (matching `YAMOS_BUILD_PINNED_ED25519_PUBKEY` inside `yamkernel.iso`).
4. Temporarily swaps ONLY line 6 of `src/platform/mod.matrix`
   (`platform/host` -> `platform/yamos_adapter`), always restored in `finally:`.
5. Cross-compiles `build/ysbased.elf` and Stage-2 parity test ELFs in `build/yamos_tests/`.
6. Runs a SEC-B negative tamper test (expects exit code 4 on 1-byte signature flip).
7. Verifies ELF64 x86-64 headers on every output binary.
"""
from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

YSBASE_ROOT = Path(r"C:\Users\needyamin\OneDrive\Desktop\YSBASE")
YAMOS_ROOT = Path(r"C:\Users\needyamin\OneDrive\Desktop\YamOS")
SPID3R_BIN = Path(r"C:\Users\needyamin\OneDrive\Desktop\spid3r\target\release\spid3r.exe")
LLVM_BIN = Path(r"C:\LLVM-23\bin")
LLVM_NM = LLVM_BIN / "llvm-nm.exe"
LLVM_PROGRAMS = Path(r"C:\Users\needyamin\AppData\Local\Programs\Spid3r")

BUILT_RT_LIB = (
    YSBASE_ROOT
    / "build"
    / "spid3r_yamos_rt"
    / "x86_64-unknown-linux-gnu"
    / "release"
    / "libspid3r_lang.a"
)
YAMOS_SYSROOT_SRC = YAMOS_ROOT / "build" / "sysroot" / "lib"
SEED_FILE = YAMOS_ROOT / "build" / "keys" / "spid3r-runtime-ed25519.seed"
SIGN_SCRIPT = YAMOS_ROOT / "scripts" / "sign_runtime_manifest.py"
OUT_SYSROOT = YSBASE_ROOT / "build" / "yamos-sysroot"
OUT_SYSROOT_LIB = OUT_SYSROOT / "lib"
OUT_ELF = YSBASE_ROOT / "build" / "ysbased.elf"
OUT_TEST_DIR = YSBASE_ROOT / "build" / "yamos_tests"
MOD_MATRIX = YSBASE_ROOT / "src" / "platform" / "mod.matrix"

REQUIRED_SYMBOLS = [
    "spid3r_iobuf_read_u32_le",
    "spid3r_iobuf_write_u32_le",
    "spid3r_iobuf_read_i64_le",
    "spid3r_iobuf_write_i64_le",
    "spid3r_ulist_i64_free",
]

TEST_TARGETS = [
    ("tests/test_platform_host.matrix", "p0_plat.elf"),
    ("tests/test_robin_hood.matrix", "p0_rh.elf"),
    ("tests/test_memtier_and_indexes.matrix", "p1_mem.elf"),
    ("tests/test_mvcc_and_shards.matrix", "p1_mvcc.elf"),
    ("tests/test_storage_durability.matrix", "p1_stor.elf"),
    ("tests/test_storage_verify.matrix", "p1_ver.elf"),
    ("tests/test_sql_engine.matrix", "p2_sql.elf"),
    ("tests/test_pgwire_db_driver.matrix", "p3_wire.elf"),
    ("tests/test_phase5_crypto_audit.matrix", "p5_crypt.elf"),
    ("tests/test_phase5_security_rls.matrix", "p5_rls.elf"),
    ("tests/test_phase6_backup_pitr.matrix", "p6_bak.elf"),
    ("tests/test_phase6_ha_failover.matrix", "p6_ha.elf"),
    ("tests/test_phase7_partition_ops.matrix", "p7_ops.elf"),
    ("tests/test_phase7_fuzz.matrix", "p7_fuzz.elf"),
    ("tests/test_phase8_yamos_contracts.matrix", "p8_yamos.elf"),
    ("benchmarks/bench_phase3_fastpath.matrix", "bench_fp.elf"),
]


def verify_elf64_x86_64(path: Path) -> None:
    data = path.read_bytes()
    if len(data) < 64:
        raise RuntimeError(f"{path}: too small ({len(data)} bytes) to be ELF64")
    if data[:4] != b"\x7fELF":
        raise RuntimeError(f"{path}: bad ELF magic {data[:4]!r}")
    ei_class = data[4]
    ei_data = data[5]
    e_type, e_machine = struct.unpack_from("<HH", data, 16)
    if ei_class != 2 or ei_data != 1 or e_machine != 0x3E:
        raise RuntimeError(
            f"{path}: unexpected ELF header class={ei_class} data={ei_data} type={e_type} machine=0x{e_machine:x}"
        )


def check_required_symbols(archive: Path) -> None:
    proc = subprocess.run(
        [str(LLVM_NM), "--defined-only", str(archive)],
        capture_output=True,
        text=True,
        check=True,
    )
    out = proc.stdout
    missing = [s for s in REQUIRED_SYMBOLS if s not in out]
    if missing:
        raise RuntimeError(f"Missing required symbols in {archive}: {missing}")
    print(f"[SYSROOT] Verified {len(REQUIRED_SYMBOLS)}/{len(REQUIRED_SYMBOLS)} required v1.7.5 symbols in {archive.name}")


def assemble_and_sign_sysroot() -> str:
    if not BUILT_RT_LIB.is_file():
        raise FileNotFoundError(f"Missing built runtime archive: {BUILT_RT_LIB}")
    check_required_symbols(BUILT_RT_LIB)

    OUT_SYSROOT_LIB.mkdir(parents=True, exist_ok=True)
    for fname in ("crt0.o", "libgcc.a", "libyam_pal.a", "yamos.ld"):
        shutil.copy2(YAMOS_SYSROOT_SRC / fname, OUT_SYSROOT_LIB / fname)
    shutil.copy2(BUILT_RT_LIB, OUT_SYSROOT_LIB / "libspid3r_lang.a")

    manifest_out = OUT_SYSROOT_LIB / "runtime-manifest.json"
    subprocess.run(
        [
            sys.executable,
            str(SIGN_SCRIPT),
            "--seed-file",
            str(SEED_FILE),
            "--staticlib",
            str(OUT_SYSROOT_LIB / "libspid3r_lang.a"),
            "--manifest-out",
            str(manifest_out),
        ],
        check=True,
    )
    manifest = json.loads(manifest_out.read_text(encoding="utf-8"))
    pub_hex = manifest["sec_b"]["pubkey_hex"]
    print(f"[SEC-B] Signed runtime-manifest.json (pubkey={pub_hex[:16]}...)")
    return pub_hex


def make_env(pub_hex: str) -> dict[str, str]:
    env = os.environ.copy()
    env["SPID3R_PATH"] = f"{YSBASE_ROOT / 'src'};{YAMOS_ROOT / 'stdlib'}"
    env["SPID3R_RUNTIME_REQUIRE_PIN"] = "1"
    env["SPID3R_RUNTIME_TRUST_PK"] = pub_hex
    if LLVM_PROGRAMS.is_dir():
        env["SPID3R_LLVM_BIN_DIR"] = str(LLVM_PROGRAMS)
        env["SPID3R_LLVM_LIB_DIR"] = str(LLVM_PROGRAMS)
    env["SPID3R_YAM_LINKER"] = str(LLVM_BIN / "ld.lld.exe")
    env["PATH"] = f"{LLVM_BIN};{env.get('PATH', '')}"
    return env


def run_sec_b_tamper_test(env: dict[str, str]) -> None:
    with tempfile.TemporaryDirectory(prefix="ysbase_secb_tamper_") as td:
        tmp_sr = Path(td) / "sysroot"
        shutil.copytree(OUT_SYSROOT, tmp_sr)
        mp = tmp_sr / "lib" / "runtime-manifest.json"
        data = json.loads(mp.read_text(encoding="utf-8"))
        sig = data["sec_b"]["sig_hex"]
        flipped = ("00" if sig[:2].lower() != "00" else "ff") + sig[2:]
        data["sec_b"]["sig_hex"] = flipped
        mp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

        tmp_out = Path(td) / "tampered.elf"
        proc = subprocess.run(
            [
                str(SPID3R_BIN),
                "build",
                str(YSBASE_ROOT / "tests" / "test_phase8_yamos_contracts.matrix"),
                "--target",
                "x86_64-unknown-yamos",
                "--sysroot",
                str(tmp_sr),
                "--release",
                "-o",
                str(tmp_out),
            ],
            env=env,
            capture_output=True,
            text=True,
            cwd=str(YSBASE_ROOT),
        )
        if proc.returncode != 4:
            raise RuntimeError(
                f"SEC-B negative tamper test expected exit 4, got {proc.returncode}\n"
                f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
            )
        if tmp_out.exists():
            raise RuntimeError("SEC-B negative tamper test unexpectedly emitted an ELF!")
        print("[SEC-B] Negative tamper test PASS (1-byte sig flip -> exit 4, no ELF emitted)")


def build_one(src_rel: str, out_path: Path, env: dict[str, str]) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()
    cmd = [
        str(SPID3R_BIN),
        "build",
        str(YSBASE_ROOT / src_rel),
        "--target",
        "x86_64-unknown-yamos",
        "--sysroot",
        str(OUT_SYSROOT),
        "--release",
        "-o",
        str(out_path),
    ]
    print(f"[BUILD] {src_rel} -> {out_path.relative_to(YSBASE_ROOT)}")
    proc = subprocess.run(cmd, env=env, cwd=str(YSBASE_ROOT), capture_output=True, text=True)
    if proc.returncode != 0:
        print(proc.stdout)
        print(proc.stderr, file=sys.stderr)
        raise RuntimeError(f"Failed to build {src_rel} (exit {proc.returncode})")
    verify_elf64_x86_64(out_path)
    print(f"        OK ({out_path.stat().st_size:,} bytes, ELF64 x86-64)")


def main() -> int:
    pub_hex = assemble_and_sign_sysroot()
    env = make_env(pub_hex)

    orig_mod = MOD_MATRIX.read_text(encoding="utf-8")
    host_import = 'import "platform/host" as backend;'
    yamos_import = 'import "platform/yamos_adapter" as backend;'
    if host_import not in orig_mod:
        raise RuntimeError(f"Expected '{host_import}' in {MOD_MATRIX}")
    swapped_mod = orig_mod.replace(host_import, yamos_import, 1)

    try:
        MOD_MATRIX.write_text(swapped_mod, encoding="utf-8", newline="\n")
        print("[SWAP] src/platform/mod.matrix -> platform/yamos_adapter")
        build_one("src/main.matrix", OUT_ELF, env)

        skip_tests = "--no-tests" in sys.argv
        if not skip_tests:
            OUT_TEST_DIR.mkdir(parents=True, exist_ok=True)
            for src_rel, elf_name in TEST_TARGETS:
                build_one(src_rel, OUT_TEST_DIR / elf_name, env)

        run_sec_b_tamper_test(env)
    finally:
        MOD_MATRIX.write_text(orig_mod, encoding="utf-8", newline="\n")
        print("[RESTORE] src/platform/mod.matrix -> platform/host")

    # Verify boundary check stays 0 violations
    subprocess.run(
        [sys.executable, str(YSBASE_ROOT / "tools" / "check_platform_boundary.py")],
        check=True,
        cwd=str(YSBASE_ROOT),
    )
    print("[DONE] YSBASE Stage 2 cross-compilation complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
