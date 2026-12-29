# YSBASE 0.1.0 — Reproducible Build & Verification Instructions

- **Commit:** `9d85ca916a0e9b37cf6e1e6d4f28c55e91fe659c` · **Spid3r:** `1.7.5` · **rustc:** `1.99.1` (`x86_64-pc-windows-msvc`)
- **Generated (UTC):** `2026-12-29T03:16:54Z`

## Build from source

```powershell
# Requires Spid3r v1.7.5 on PATH (or ..\spid3r\target\release\spid3r.exe)
spid3r build src/main.matrix --release -o build/ysbased.exe
spid3r build src/console/main.matrix --release -o build/ysbase-console.exe
spid3r build tests/test_memtier_and_indexes.matrix --release -o build/test_memtier_and_indexes.exe
```

## Verify the release candidate

```powershell
python tools/check_platform_boundary.py          # 0 violations
python tools/ci_gate.py --build --artifacts-dir docs/benchmarks/ci/local
python tools/static_gate.py                       # gate=PASS
python tools/coverage_report.py                   # gate=PASS
python benchmarks/harness.py --suite all --runs 5   # M0-G1 7/7 PASS
python tools/release_supply_chain.py              # regenerates this folder
```

## Bit-reproducibility status

- **Bit-reproducible (fixed in Spid3r v1.7.5, `OBS-001`).** Two independent from-source AOT release builds of `src/main.matrix` to `ysbased.exe` produced identical size (`19,454,464` B) and SHA-256 (`da924a6438f8b1123a393ec3c99bc6e4f05c850cd40b5e32011e1edda2f4b2d9`).
- Note: Windows `VERSIONINFO` embeds `OriginalFilename`/`InternalName`, so reproducible hash comparison must use the same output basename.

## Files

| File | Purpose |
| :--- | :--- |
| `SHA256SUMS.txt` | SHA-256 of every release binary |
| `SOURCE_SHA256SUMS.txt` | SHA-256 of source / docs / gate inputs used for this manifest |
| `ysbase-0.1.0.spdx.json` | SPDX 2.3 SBOM |
| `PROVENANCE.json` | in-toto/SLSA-style provenance statement |
| `SHA256SUMS.txt.sig` + `dev_signing_pub.pem` | Ed25519 signature by ephemeral DEV key + public key |
| `SIGNING.md` | signing steps and trust caveat |
