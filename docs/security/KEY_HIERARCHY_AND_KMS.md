# YSBASE — Key Hierarchy, KMS / HSM / TPM 2.0 Sealing & Crypto-Shredding (M6-T2)

- **Document ID:** YS-SEC-KMS-001 · **Date:** 2026-12-28 · **Owner:** Security Lead / Storage Lead
- **Modules:** `src/crypto/keystore.matrix`, `src/crypto/kms.matrix`, `src/crypto/page_enc.matrix`, `src/crypto/envelope.matrix`, `src/platform/sec_anchors.matrix`
- **Verification:** `tests/test_enterprise_security.matrix` (`M6_SECURITY_TESTS_OK`), `tests/test_crypto_audit.matrix` (`PHASE5_CRYPTO_AUDIT_TESTS_OK`)

> **[NON-CLAIM]:** This design aligns algorithm choices with NIST SP 800-38D and RFC 5869; YSBASE does **not** claim FIPS 140-3 module validation or Common Criteria certification.

## 1. Five-Tier Key Hierarchy

| Tier | Key Name | Algorithm / Derivation | Rotation Policy | Storage Location |
| :---: | :--- | :--- | :--- | :--- |
| **1** | **Root KEK** | 256-bit random secret sealed via `file_0600`, `external_kms`, `hsm_pkcs11`, or `tpm2_pcr` | Ceremony / KMS rotation schedule | External KMS / HSM / TPM 2.0 PCR-sealed envelope / `0600` key file |
| **2** | **Versioned Storage DEKs** | `HKDF-SHA256(KEK, "ysbase-dek-salt-v1", "ysbase-dek-vN", 32)` | Online zero-downtime (`v1 → v2 → vN`); old versions retained until re-encrypt completes | In-memory `KeyRing` only; `key_version` header persisted on pages/WAL/backups |
| **3** | **Tenant Envelope DEKs** | 256-bit CSPRNG DEK wrapped under Root KEK via AES-256-GCM (AAD: `tenant-dek:<tid>`) | Per-tenant re-wrap or irreversible delete (**crypto-shredding**) | `TenantKeyVault` wrapped envelope |
| **4** | **Blind-Index Subkeys** | `HKDF-SHA256(tenant_DEK, "ysbase-blind-idx", field_name, 32)` | Tied automatically to tenant DEK lifecycle | Derived in memory only (never stored) |
| **5** | **Audit Checkpoint Key** | Ed25519 (RFC 8032) | Explicit key ceremony with previous public key archived | `audit_pubkey.hex` + external anchor log |

## 2. Master-Key Sealing Providers (`src/crypto/kms.matrix`)

- **`file_0600` (Stage-1 default):** Enforces strict owner-only ACLs (`check_key_file_acl` on POSIX; documented Windows ACL caveat in `ADR-004`).
- **`external_kms` / `hsm_pkcs11`:** AES-256-GCM wrapped envelope (`schema: ysbase.kms_envelope/1`) with AAD binding `ysbase-kms|<provider>|<key_id>|<key_version>|none`. Tampering with `key_id`, `provider`, `key_version`, nonce, or ciphertext fails closed (`kms_unseal_failed`).
- **`tpm2_pcr` (Stage-2 YamOS / TPM 2.0 hardware):** Uses `sec_anchors.tpm_seal_policy` with boot PCR mask **`133`** (`PCR 0, 2, 7`). `fallback_allowed` is hardcoded to `false`. Missing or mismatched PCR measurements fail closed (`tpm2_unseal_refused`).

## 3. Online Key Rotation Under Write Load

- Calling `KeyRing.rotate_key()` increments `active_version` (`v1 → v2 → v3`) under mutex without halting reads or writes.
- Every encrypted page, WAL frame, and backup header stores its `key_version`; readers select the matching DEK transparently.
- Tested in `tests/test_enterprise_security.matrix` (`group_rotation_under_load`: `30` encrypted pages spanning `v1`, `v2`, `v3`, all decrypting cleanly) and `tests/test_backup_dr_gameday.matrix` (`group_key_rotation`: full `v1` + incremental `v2` backup chain restores cleanly with `{v1, v2}` and fails closed once `v1` is retired).

## 4. Crypto-Shredding Verification

- `TenantKeyVault.crypto_shred_tenant(tenant_id)` removes the wrapped tenant DEK atomically.
- Verified in `tests/test_enterprise_security.matrix` (`group_crypto_shredding`): after shredding `acme`, both `field_decrypt("acme", ...)` and `blind_index("acme", ...)` fail permanently while `globex`'s encrypted fields remain readable. Cross-tenant decrypt attempts fail closed due to AAD binding (`<tenant_id>:<field_name>`).

## 5. Production Operational Requirements

1. Never commit master keys or `.p12` private keys into version control.
2. Back up Root KEK material off-host in HSM/KMS escrow; loss of Root KEK makes all encrypted backups permanently unrecoverable.
3. For Stage-2 bare-metal YamOS deployments, bind `tpm2_pcr` to measured Secure Boot PCRs (`0, 2, 7`) and verify TPM unseal after every firmware update.
