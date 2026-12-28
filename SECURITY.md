# Security Policy — YSBASE

> **[NON-CLAIM]:** YSBASE makes **no** claim of ISO/IEC 27001 certification, FIPS 140-3 module validation, Common Criteria evaluation, or third-party penetration-test completion unless an accredited report/certificate is linked explicitly.

## Supported Versions

| Version | Security Fixes |
| :--- | :---: |
| `0.1.x` (current Stage 1 / Stage 2) | Supported |
| `< 0.1.0` | End of life |

## Reporting a Vulnerability (Coordinated Disclosure)

1. **Do not** open a public issue for security vulnerabilities.
2. Report privately via the contact listed in [`.well-known/security.txt`](.well-known/security.txt) *(owner: replace placeholder email before public launch)*.
3. Include: affected version/binary SHA-256, reproduction steps or PoC, impact assessment, and desired disclosure credit.
4. **Acknowledgement SLA:** within **48 hours**.

## CVE Handling Process

1. **Triage (0–24 h):** Reproduce in an isolated environment; classify severity (`P0`–`P3`) using CVSS v3.1 + YSBASE threat model.
2. **Embargo & Fix:** Develop patch + regression test in a private branch; verify full CI gate (`tools/ci_gate.py`) and security suites.
3. **Advisory & CVE ID:** Request CVE via CNA (e.g., GitHub Security Advisories); publish fix release, updated SPDX SBOM (`docs/release/ysbase-*.spdx.json`), signed `SHA256SUMS.txt.sig`, and remediation notes.
4. **Disclosure:** Coordinated public disclosure once fixed release is available (default 90-day embargo cap, shortened for active exploitation).

## Patch SLAs by Severity

| Severity | Examples | Target Fix & Release SLA |
| :--- | :--- | :--- |
| **Critical (`P0`)** | Auth bypass, RCE, cross-tenant RLS leak, silent data loss/corruption | **24–72 hours** |
| **High (`P1`)** | Remote DoS/crash, crypto downgrade, backup tamper bypass, privilege escalation | **7 days** |
| **Medium (`P2`)** | Local-only DoS, non-default config weakness, incomplete audit metadata | **30 days** |
| **Low (`P3`)** | Hardening improvement, informational leak without secret exposure | **90 days** |

## SBOM & Supply-Chain Verification

- SPDX 2.3 SBOM: [`docs/release/ysbase-0.1.0.spdx.json`](docs/release/ysbase-0.1.0.spdx.json)
- Local SBOM & secret scanner: `python tools/gates/sbom_scan.py` → `docs/security/sbom_scan_report.json`
- Signature verification guide: [`docs/release/SIGNING.md`](docs/release/SIGNING.md) *(dev signing key caveat documented — production ceremony pending owner key).*
- FIPS 140-3 status: [`docs/security/FIPS_140_3_GAP_ANALYSIS.md`](docs/security/FIPS_140_3_GAP_ANALYSIS.md) *(**no** validated cryptographic module claimed).*
