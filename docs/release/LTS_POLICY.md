# YSBASE Long-Term Support (LTS) Release & Compatibility Policy

## 1. Release Track Lifecycle

| Track | Branch | Active Support | Security Backports | Total Lifetime |
| :--- | :--- | :--- | :--- | :--- |
| **1.8-LTS** | `release/1.8-lts` | 3 years | +2 years (Critical/High CVEs) | **5 years** |

## 2. Reproducible & Signed Builds

- Every LTS release builds deterministically from pinned source commit and
  pinned `spid3r` toolchain version (`spid3r v1.7.5` / LLVM 23).
- `tools/release/lts_release.py --build --verify` produces and independently
  verifies:
  - `artifacts/release/lts_manifest.json` (version, track, EOL date, wire/disk
    compatibility matrix, binary SHA-256, source Merkle SHA-256)
  - `artifacts/release/lts_manifest.sig` (detached signature over canonical manifest)
  - `artifacts/release/cve_advisories.json` (automated dependency & CVE report)
  - CycloneDX 1.5 SBOM + SLSA v1.0 provenance (`tools/security/sbom_slsa.py --verify`)
- Production releases replace the local CI HMAC signing key with an offline
  HSM / Ed25519 signing-key ceremony.

## 3. Long-Term Compatibility Promises

- **Wire protocols:** `pgwire v3` and `RESP3` remain backward compatible for the
  full 5-year LTS window (additive fields only; no breaking tag removals).
- **On-disk formats:** Readers accept `v1..v3` manifests, segments, and WAL
  records with N-1 / N-2 mixed-version rolling upgrades and two-phase format
  activation (`src/ops/upgrade.matrix`).

## 4. Automated CVE Tracking & Backport SLA

| Severity | Triage SLA | Backport Patch SLA |
| :--- | :--- | :--- |
| **Critical** | 24 hours | 72 hours |
| **High** | 72 hours | 14 days |
| **Medium** | 14 days | Next scheduled LTS minor |
