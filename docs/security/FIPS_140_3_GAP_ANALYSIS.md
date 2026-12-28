# YSBASE — FIPS 140-3 Gap Analysis (M6-T7)

- **Document ID:** YS-SEC-FIPS-001 · **Version:** 1.0 · **Date:** 2026-12-28 · **Owner:** Security Lead

> **[NON-CLAIM — MANDATORY NOTICE]:** YSBASE is **NOT** FIPS 140-3 validated, **does NOT** use a CMVP-validated cryptographic module on Stage 1, and **must NEVER** be marketed as "FIPS compliant", "FIPS validated", or "FIPS certified" unless an accredited CST lab issues an active NIST CMVP certificate covering the exact binary, OS, and hardware configuration.

## 1. Cryptographic Algorithm Inventory vs FIPS 140-3 / Approved Standards

| Algorithm / Primitive | Where Used in YSBASE | Underlying Implementation | FIPS-Approved Family? | Module / Lab Validation Gap |
| :--- | :--- | :--- | :---: | :--- |
| **AES-256-GCM** | Page/WAL/backup encryption, envelope fields, KMS wrap | Spid3r `aead_aes256_gcm_{seal,open}` (OS/vetted TLS lib) | Yes (SP 800-38D) | Not linked to a CMVP-validated boundary; no power-on KAT self-test |
| **SHA-256** | Audit chain, Merkle trees, manifest/backup digests | Spid3r `sha256` | Yes (FIPS 180-4) | No CAVP certificate for Spid3r runtime |
| **HMAC-SHA-256** | Blind indexes, SCRAM-SHA-256 | Spid3r `hmac_sha256` | Yes (FIPS 198-1) | No CAVP certificate for Spid3r runtime |
| **HKDF-SHA-256** | Storage DEK & blind-index derivation | Spid3r `hkdf_sha256_bytes` | Yes (SP 800-56C / SP 800-108 context) | Verify KDF approval scope for target profile; no CAVP cert |
| **Ed25519** | Audit checkpoints, `SEC-B` / release signing | Spid3r `ed25519_{sign,verify}` (in-tree, **un-audited** per `spid3r/AGENTS.md`) | Yes (FIPS 186-5) | **Major gap:** in-tree implementation lacks external side-channel audit & CAVP cert |
| **SCRAM-SHA-256** | `pgwire v3` password authentication | `src/auth/scram.matrix` | Derived from FIPS hashes | Protocol layer; relies on PBKDF2/HMAC — no CMVP cert |
| **TLS 1.3** | Network transport | Stage 1: OS `native-tls`; Stage 2: YamOS `mbedTLS` | Yes (SP 800-52r2) | Stage 1 OS stack may include non-FIPS `ChaCha20-Poly1305` unless restricted at OS/proxy |
| **CSPRNG** | Keys, nonces, salts | OS entropy via `platform.csprng_bytes` | OS-dependent | No SP 800-90B entropy-source validation report for target builds |
| **CRC-32C / CRC-32** | Integrity checksums (WAL/pages/repl) | Castagnoli / IEEE 802.3 | N/A (non-cryptographic) | Used strictly for bit-rot detection, never security authenticity |

## 2. FIPS 140-3 Module Requirements Gap Matrix

| FIPS 140-3 Area | Current YSBASE State | Gap to Level 1 Validation |
| :--- | :--- | :--- |
| **Cryptographic Module Boundary** | Crypto spread across `src/crypto/`, `src/auth/`, `src/audit/`, and Spid3r runtime | Must isolate all crypto inside a single documented, compiled, checksum-verified module boundary |
| **Power-On Self-Tests (CAST/KAT)** | Unit tests run at CI time (`test_m6_security`, `test_phase5_crypto_audit`), not at daemon startup | Must implement mandatory startup Known-Answer Tests (AES-GCM, SHA-256, HMAC, Ed25519) + fail-closed halt on failure |
| **Conditional Pairwise Consistency Tests (PCT)** | Not executed on every runtime keygen | Required on Ed25519/symmetric key generation in FIPS mode |
| **Zeroization of SSPs** | GC/heap-managed byte buffers in Spid3r runtime (`Value::Bytes`) | **Major gap:** managed runtime cannot guarantee deterministic memory scrubbing of sensitive security parameters (KEK/DEK/Ed25519 sk) |
| **Approved-Only Mode Indicator** | No runtime `--fips-mode` flag or approved-only cipher lock | Must block non-approved ciphers (e.g. `ChaCha20-Poly1305`) and expose active mode indicator |
| **CAVP / CMVP Lab Testing** | None performed | Requires accredited CST lab contract, fees, submission, and NIST CMVP listing |
| **External Side-Channel / Source Audit** | Spid3r Ed25519 (`src/pkg/ed25519.rs`) un-audited (`R12.1` open in `spid3r`) | Must replace with audited/validated crypto library inside module boundary |

## 3. Recommended Path If FIPS 140-3 Is Required by a Customer

1. **Short term (Stage 1):** Terminate TLS 1.3 / mTLS at a FIPS-mode OS/proxy using a CMVP-validated OpenSSL FIPS provider (e.g., restricted to `TLS_AES_256_GCM_SHA384` / `TLS_AES_128_GCM_SHA256`), and document clearly that in-engine at-rest encryption is **not** CMVP-validated.
2. **Medium term:** Route `aead_*`, `sha256`, `hmac`, `hkdf`, and `ed25519` behind a single FFI provider (`extern fn`) backed by a CMVP-validated library (e.g., OpenSSL FIPS 3.x / BoringCrypto / hardware HSM) with explicit SSP zeroization and startup KATs.
3. **Long term:** Engage an accredited CST lab for CAVP + CMVP Level 1 evaluation; do **not** remove this `[NON-CLAIM]` notice until the certificate number is published by NIST.
