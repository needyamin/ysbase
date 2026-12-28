# YSBASE 0.1.0 — Reproducible Build & Verification Instructions

- **Commit:** `2b4303f97605e966d697a57a036272b302d6539d` · **Spid3r:** `1.7.5` · **rustc:** `1.99.1` (`x86_64-pc-windows-msvc`)
- **Generated (UTC):** `2026-12-26T17:50:51Z`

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

- **Not bit-reproducible at baseline.** Two from-source AOT rebuilds of `build/ysbased.exe` produced identical size (9,631,744 B) but different SHA-256 (`5cea5bae…` baseline vs `babf72d0…` rebuild).
- Tracked as **OBS-001** in `C:\Users\needyamin\OneDrive\Desktop\spid3r\bugs.html` and as an M1 backlog item.
- Current verification path: rebuild from source, compare behaviour via the full 15/15 AOT suite + driver matrix + harness gate, and pin per-build SHA-256 in `docs/release/SHA256SUMS.txt`.

## Files

| File | Purpose |
| :--- | :--- |
| `SHA256SUMS.txt` | SHA-256 of every release binary |
| `SOURCE_SHA256SUMS.txt` | SHA-256 of source / docs / gate inputs used for this manifest |
| `ysbase-0.1.0.spdx.json` | SPDX 2.3 SBOM |
| `PROVENANCE.json` | in-toto/SLSA-style provenance statement |
| `SHA256SUMS.txt.sig` + `dev_signing_pub.pem` | Ed25519 signature by ephemeral DEV key + public key |
| `SIGNING.md` | signing steps and trust caveat |
