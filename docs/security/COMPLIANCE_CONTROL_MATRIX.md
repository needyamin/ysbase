# YSBASE — Compliance Control Matrix (ISO/IEC 27001 / 27017 / 27018 / 27701 / 27040)

- **Document ID:** YS-SEC-COMP-001 · **Version:** 1.0 · **Date:** 2026-12-28
- **Status:** Mapped with local engineering evidence · **Sign-off:** `PENDING OWNER REVIEW`

> **[NON-CLAIM — CRITICAL]:** Mapping engineering controls to ISO/IEC standards is **not** certification or compliance attestation. YSBASE does **not** claim ISO/IEC 27001, 27017, 27018, 27701, or 27040 certification. Accredited certification requires an independent audit body operating under ISO/IEC 17021-1:2015.

Status vocabulary: `VERIFIED` (local automated test/evidence in repo) · `PARTIAL` (technical subset implemented, operational/external gap named) · `GAP` (not yet implemented) · `NON-CLAIM` (external org/certification control outside engine scope).

## 1. ISO/IEC 27001:2022 Annex A

| Control | Title | YSBASE Implementation | Evidence | Owner | Status |
| :--- | :--- | :--- | :--- | :--- | :---: |
| **A.5.15** | Access control | Default-deny RBAC, `PUBLIC` revoked, least-privilege roles (`ys_admin`/`ys_editor`/`ys_readonly`), owner login blocked on Console | `src/auth/rbac.matrix`, `tests/test_security_rls.matrix` | Security Lead | `VERIFIED` |
| **A.5.17** | Authentication information | RFC 7677 SCRAM-SHA-256 verifier-only storage (`28P01`), Console lockout, bearer token `constant_time_eq` | `src/auth/scram.matrix`, `src/backup/receiver.matrix` | Security Lead | `VERIFIED` |
| **A.5.24** | Information security incident management | Coordinated disclosure policy, CVE workflow, patch SLAs | `SECURITY.md`, `.well-known/security.txt` | Security Lead | `PARTIAL` *(org on-call pending)* |
| **A.5.30** | ICT readiness for business continuity | Sync standby RPO `0`, `promote`/`rebuild`, encrypted backup + PITR + quarterly Game Day drill | `docs/operations/BACKUP_DR_GAMEDAY_REPORT.md`, `m5_t7_gate.json` | SRE / DR Lead | `VERIFIED` |
| **A.8.3** | Information access restriction | `ENABLE/FORCE ROW LEVEL SECURITY` across SELECT/FastPath/JOIN/views/UPDATE/DELETE/partitions | `src/exec/executor.matrix`, `tests/test_security_rls.matrix` | Engine Lead | `VERIFIED` |
| **A.8.9** | Configuration management | Frozen baseline manifest, upgrade contract, format registry, version/feature gates | `docs/operations/UPGRADE_CONTRACT.md`, `m5_t6_gate.json` | Release Lead | `VERIFIED` |
| **A.8.15** | Logging | Fingerprinted SQL audit log, SHA-256 chain, Ed25519 Merkle checkpoints, SIEM RFC 5424 & OTLP/JSON export, external anchor | `src/audit/chain.matrix`, `src/audit/siem.matrix`, `tests/test_enterprise_security.matrix` | Security Lead | `VERIFIED` |
| **A.8.16** | Monitoring activities | Scrape-only `/metrics`, `/alerts` (70%/85% watermarks), `/slow-queries` fingerprints | `src/ops/metrics.matrix`, `tools/gates/security_assessment.py` | SRE Lead | `VERIFIED` |
| **A.8.20** | Networks security | TLS 1.3 required non-loopback (`28000`), receiver TLS fail-closed, metrics non-loopback fail-closed, mTLS proxy template | `src/auth/tls.matrix`, `src/auth/mtls.matrix`, `deploy/mtls/nginx-mtls.conf` | Infra Lead | `PARTIAL` *(Stage-1 native mTLS OBS-002)* |
| **A.8.24** | Use of cryptography | AES-256-GCM at rest, HKDF-SHA256, Ed25519, online key rotation, KMS/TPM sealing interface | `src/crypto/`, `docs/security/KEY_HIERARCHY_AND_KMS.md`, `tests/test_enterprise_security.matrix` | Security Lead | `VERIFIED` |
| **A.8.25** | Secure development life cycle | Platform boundary lint, CI gate (`10/10`), static complexity gate, 6-target fuzzing | `tools/ci_gate.py`, `docs/benchmarks/ci/2026-12-28-m5-final/` | Eng Lead | `VERIFIED` |
| **A.8.28** | Secure coding | Hardened UTF-8, `1 MiB` frame caps, parameterized SQL, CSP-strict Console, SBOM/secret scan | `tools/gates/sbom_scan.py`, `tests/test_fuzz_corpus.matrix` | Eng Lead | `VERIFIED` |
| **A.8.29** | Security testing in development | Internal automated security assessment + fuzzing + chaos matrix | `docs/security/internal_security_assessment.json`, `m5_t3_gate.json` | Security Lead | `PARTIAL` *(3rd-party pen test pending)* |
| **A.5.1–A.5.37** | Organizational/HR/physical policies | Outside software repository scope | Organizational ISMS required | Management | `NON-CLAIM` |

## 2. ISO/IEC 27017:2015 (Cloud Security Controls)

| Control | Focus | YSBASE Mapping & Evidence | Owner | Status |
| :--- | :--- | :--- | :--- | :---: |
| **CLD.6.3.1** | Shared responsibility | Documented boundary: YSBASE engine vs host OS/KMS/proxy/network (`docs/security/TLS_POLICY.md`, `deploy/mtls/nginx-mtls.conf`) | Cloud Arch | `PARTIAL` |
| **CLD.8.1.5** | Removal of cloud service customer assets | `TenantKeyVault.crypto_shred_tenant` renders tenant ciphertext & blind indexes permanently undecryptable (`test_enterprise_security.matrix`) | Security Lead | `VERIFIED` |
| **CLD.9.5.1** | Segregation in virtual computing environments | Per-tenant `FORCE RLS` + HASH partitioning + AAD-bound tenant DEKs (`<tenant_id>:<field>`) | Engine Lead | `VERIFIED` |
| **CLD.12.1.5** | Administrator's operational security | Separate operator credentials, no owner Console login (`403`), append-only write-only backup receiver (`401`/`403`/`409`) | SRE Lead | `VERIFIED` |
| **CLD.12.4.5** | Monitoring of cloud services | Scrape-only `/metrics` + `/alerts` + SIEM export (`src/audit/siem.matrix`) | SRE Lead | `VERIFIED` |

## 3. ISO/IEC 27018:2019 (PII Protection in Public Clouds)

| Control | Focus | YSBASE Mapping & Evidence | Owner | Status |
| :--- | :--- | :--- | :--- | :---: |
| **A.3.1** | Purpose limitation / minimization | Zero raw PII/parameter values in audit logs (`fingerprint_sql`) or slow-query logs | Security Lead | `VERIFIED` |
| **A.10.1** | Temporary files / deletion | Crypto-shredding deletes tenant DEK; backups retain ciphertext useless without DEK (`test_enterprise_security.matrix`) | Privacy / Sec Lead | `VERIFIED` |
| **A.11.1** | Confidentiality of PII | AES-256-GCM field envelopes + TLS 1.3 transport + `FORCE RLS` isolation | Security Lead | `VERIFIED` |
| **A.11.13** | Use of encryption on transfer | TLS 1.3 policy (`28000` on plaintext non-loopback); Stage-1 mTLS via proxy (`OBS-002`) | Infra Lead | `PARTIAL` |
| **A.6.1 / A.7.1** | Consent / data-subject legal process | Application/controller responsibility outside DB engine | Legal / DPO | `NON-CLAIM` |

## 4. ISO/IEC 27701:2025 (Privacy Information Management)

| Control | Focus | YSBASE Mapping & Evidence | Owner | Status |
| :--- | :--- | :--- | :--- | :---: |
| **7.4.5 / 8.4.2** | PII deletion & de-identification | Per-tenant crypto-shredding + HMAC blind-index subkey invalidation (`src/crypto/envelope.matrix`) | Privacy Lead | `VERIFIED` |
| **7.4.8** | Encryption & pseudonymization | AES-256-GCM per-field envelopes + keyed HMAC-SHA256 blind indexes | Security Lead | `VERIFIED` |
| **8.5.3** | Audit logging of PII access | Fingerprinted access logs with tenant ID, role, outcome, Ed25519 checkpoint (`src/audit/chain.matrix`) | Security Lead | `VERIFIED` |
| **5.x–6.x** | PIMS governance / DPIA / legal basis | Organizational privacy program outside DB engine | DPO / Legal | `NON-CLAIM` |

## 5. ISO/IEC 27040:2024 (Storage Security)

| Control | Focus | YSBASE Mapping & Evidence | Owner | Status |
| :--- | :--- | :--- | :--- | :---: |
| **6.3** | Data-at-rest encryption | AES-256-GCM per-page/WAL/backup encryption with `key_version` header & online rotation (`src/crypto/page_enc.matrix`) | Storage Lead | `VERIFIED` |
| **6.4** | Key management | 5-tier key hierarchy, KMS/HSM/TPM 2.0 sealing (`src/crypto/kms.matrix`, `KEY_HIERARCHY_AND_KMS.md`) | Security Lead | `VERIFIED` |
| **6.5** | Media sanitization / crypto erasure | Verified irreversible tenant crypto-shredding (`group_crypto_shredding`); physical SSD sanitize is host/OS responsibility | Storage Lead | `PARTIAL` |
| **6.6** | Backup & archive security | Encrypted full/incremental backups, SHA-256 manifest, append-only remote receiver (`409`/`403`), Game Day `9/9` tamper checks (`m5_t7_gate.json`) | DR Lead | `VERIFIED` |
| **6.7** | Data integrity & tamper detection | Castagnoli `crc32c` on WAL/pages/repl frames, dual-slot MANIFEST, `ysbased verify` catches 1-bit flips | Storage Lead | `VERIFIED` |

## 6. Sign-off Block

- **Technical verification:** `tools/gates/security_gate.py` (local automated evidence)
- **Security Lead sign-off:** ______________________ (Date: ____________)
- **Privacy / DPO sign-off:** ______________________ (Date: ____________)
- **Executive sponsor:** ______________________ (Date: ____________)
